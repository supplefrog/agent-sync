"""Deep scene inspection, structural snapshotting, and 3-way anti-regression diff-audit for Blender."""
from __future__ import annotations

import csv
import hashlib
import json
import math
import subprocess
import sys
from pathlib import Path
from typing import Any

import blender_contract_v2 as contract_v2


KEY_SHADER_NODE_TYPES = {
    "BSDF_PRINCIPLED",
    "BSDF_GLOSSY",
    "EMISSION",
    "MIX_SHADER",
    "SUBSURFACE_SCATTERING",
    "BSDF_GLASS",
    "BSDF_TRANSLUCENT",
    "BSDF_TRANSPARENT",
    "VALTORGB",
    "CURVE_RGB",
    "HUE_SAT",
    "BRIGHTCONTRAST",
    "GAMMA",
    "MAPPING",
    "MAP_RANGE",
    "MATH",
    "MIX",
    "MIX_RGB",
    "VALUE",
    "BUMP",
    "NORMAL_MAP",
    "TEX_IMAGE",
}

KEY_COMP_NODE_TYPES = {
    "EXPOSURE",
    "COLORBALANCE",
    "CURVE_RGB",
    "HUE_SAT",
    "BRIGHTCONTRAST",
    "GAMMA",
    "GLARE",
    "BLUR",
    "LENSDIST",
    "MIX",
    "MIX_RGB",
    "TONEMAP",
    "DENOISE",
}


def _round_num(val: float, digits: int = 5) -> float:
    if not math.isfinite(val):
        return 0.0
    r = round(float(val), digits)
    return 0.0 if r == 0.0 else r


def _safe_val(val: Any, digits: int = 5) -> Any:
    if val is None or isinstance(val, (bool, int)):
        return val
    if isinstance(val, float):
        return _round_num(val, digits)
    if isinstance(val, str):
        return val
    # Blender ID datablocks (Object, Material, Mesh, Image, Collection, etc.)
    if hasattr(val, "name") and hasattr(val, "bl_rna"):
        return {"id_type": type(val).__name__, "name": str(val.name)}
    if hasattr(val, "__len__") and not isinstance(val, (bytes, bytearray)):
        try:
            seq = list(val)
            if len(seq) <= 16:
                return [_safe_val(x, digits) for x in seq]
            return f"<{type(val).__name__} len={len(seq)}>"
        except Exception:
            return str(val)[:120]
    return str(val)[:120]


def _file_fingerprint(path: Path | None, full_hash: bool = False) -> dict[str, Any]:
    if not path or not path.is_file():
        return {"path": str(path) if path else "", "size_mb": 0.0, "mtime_ns": 0, "head_sha256": "", "sha256": ""}
    st = path.stat()
    h = hashlib.sha256()
    with path.open("rb") as fh:
        # Fast deterministic fingerprint: first 1 MB + last 1 MB + size
        h.update(fh.read(1_048_576))
        if st.st_size > 2_097_152:
            fh.seek(-1_048_576, 2)
            h.update(fh.read(1_048_576))
        h.update(str(st.st_size).encode("ascii"))
    out = {
        "path": str(path),
        "size_mb": round(st.st_size / 1_048_576, 2),
        "mtime_ns": st.st_mtime_ns,
        "head_sha256": h.hexdigest()[:16],
    }
    if full_hash:
        out["sha256"] = contract_v2.full_file_sha256(path)
    return out


def _iter_action_fcurves(action: Any, slot: Any = None) -> list[Any]:
    """Read F-Curves across both Blender 5.0+ slotted actions (channelbags) and legacy Blender 4.x."""
    if action is None:
        return []
    # Blender 4.4+/5.0+ layered / slotted action API
    if hasattr(action, "layers"):
        out: list[Any] = []
        slot_handle = getattr(slot, "handle", None) if slot is not None else None
        for layer in action.layers:
            for strip in getattr(layer, "strips", []):
                if not hasattr(strip, "channelbags"):
                    continue
                matched = []
                all_cbs = list(strip.channelbags)
                if slot_handle is not None:
                    matched = [cb for cb in all_cbs if getattr(cb, "slot_handle", None) == slot_handle]
                for cb in (matched or all_cbs):
                    out.extend(list(getattr(cb, "fcurves", [])))
        if out or not hasattr(action, "fcurves"):
            return out
    if hasattr(action, "fcurves"):
        return list(action.fcurves)
    return []


def _get_compositor_trees(scene: Any) -> list[tuple[str, Any]]:
    """Collect active compositor node trees without triggering Blender 5.3+ deprecation warnings."""
    trees: list[tuple[str, Any]] = []
    seen: set[int] = set()
    # Blender 5.3+: scene.compositor_effects
    effects = getattr(scene, "compositor_effects", None)
    if effects is not None:
        for eff in effects:
            ng = getattr(eff, "node_group", None)
            if ng is not None and id(ng) not in seen:
                seen.add(id(ng))
                trees.append((getattr(eff, "name", ng.name), ng))
    if trees:
        return trees
    # Blender 5.0-5.2 fallback (only if compositor_effects wasn't available/populated)
    if hasattr(scene, "compositing_node_group") and effects is None:
        ng = scene.compositing_node_group
        if ng is not None:
            trees.append((ng.name, ng))
            return trees
    # Blender 4.x fallback
    if hasattr(scene, "node_tree") and scene.node_tree is not None:
        trees.append((scene.node_tree.name or "Compositor", scene.node_tree))
    return trees


def _read_geonodes_inputs(mod: Any, blender_version: tuple[int, ...]) -> list[dict[str, Any]]:
    """Read Geometry Nodes modifier interface inputs cleanly on Blender 5.3+ and 4.x."""
    ng = getattr(mod, "node_group", None)
    if ng is None or not hasattr(ng, "interface"):
        return []
    inputs_out: list[dict[str, Any]] = []
    props_iface = getattr(mod, "properties", None)
    props_inputs = getattr(props_iface, "inputs", None) if props_iface is not None else None
    use_v5_props = props_inputs is not None

    for item in ng.interface.items_tree:
        if getattr(item, "in_out", None) != "INPUT":
            continue
        ident = getattr(item, "identifier", None)
        sock_type = getattr(item, "socket_type", "")
        if not ident or sock_type == "NodeSocketGeometry":
            continue
        entry: dict[str, Any] = {
            "name": item.name,
            "id": ident,
            "socket_type": sock_type,
        }
        val: Any = None
        attr_name: str | None = None
        input_mode: str | None = None
        if use_v5_props:
            sock_prop = getattr(props_inputs, ident, None)
            if sock_prop is not None:
                input_mode = getattr(sock_prop, "type", None)
                if hasattr(sock_prop, "attribute_name") and sock_prop.attribute_name:
                    attr_name = str(sock_prop.attribute_name)
                if hasattr(sock_prop, "value"):
                    try:
                        val = _safe_val(sock_prop.value)
                    except Exception:
                        val = None
            entry["access"] = f"modifiers[{mod.name!r}].properties.inputs.{ident}.value"
        else:
            try:
                val = _safe_val(mod[ident])
            except Exception:
                val = None
            try:
                if f"{ident}_use_attribute" in mod and mod[f"{ident}_use_attribute"]:
                    input_mode = "ATTRIBUTE"
                    attr_name = str(mod.get(f"{ident}_attribute_name", ""))
            except Exception:
                pass
            entry["access"] = f"modifiers[{mod.name!r}][{ident!r}]"

        if input_mode is not None:
            entry["input_type"] = str(input_mode)
        if attr_name:
            entry["attribute_name"] = attr_name
        entry["value"] = val
        if hasattr(item, "min_value") and hasattr(item, "max_value"):
            try:
                lo, hi = float(item.min_value), float(item.max_value)
                if abs(lo) < 1e9 and abs(hi) < 1e9:
                    entry["range"] = [_round_num(lo, 4), _round_num(hi, 4)]
            except Exception:
                pass
        inputs_out.append(entry)
    return inputs_out


def _summarize_modifier(mod: Any, index: int, blender_version: tuple[int, ...]) -> dict[str, Any]:
    info: dict[str, Any] = {
        "index": index,
        "name": mod.name,
        "type": mod.type,
        "show_render": bool(mod.show_render),
        "show_viewport": bool(mod.show_viewport),
    }
    if mod.type == "NODES":
        info["node_group"] = mod.node_group.name if mod.node_group else None
        inputs = _read_geonodes_inputs(mod, blender_version)
        if inputs:
            info["inputs"] = inputs
    else:
        params: dict[str, Any] = {}
        for attr in (
            "levels",
            "render_levels",
            "thickness",
            "offset",
            "factor",
            "iterations",
            "strength",
            "mid_level",
            "object",
            "target",
            "vertex_group",
            "deform_method",
            "angle",
            "deform_axis",
            "operation",
            "solver",
            "width",
            "segments",
        ):
            if hasattr(mod, attr):
                v = getattr(mod, attr)
                if v is not None and v != "":
                    params[attr] = _safe_val(v)
        if params:
            info["params"] = params
    return info


def _summarize_node_tree(nt: Any, key_types: set[str]) -> dict[str, Any]:
    nodes_summary: list[dict[str, Any]] = []
    images_used: list[dict[str, Any]] = []
    for node in sorted(nt.nodes, key=lambda n: (n.type, n.name)):
        if node.type == "TEX_IMAGE" and getattr(node, "image", None):
            img = node.image
            images_used.append({
                "node": node.name,
                "image": img.name,
                "filepath": img.filepath,
                "packed": img.packed_file is not None,
            })
        if node.type not in key_types:
            continue
        ins: dict[str, Any] = {}
        for inp in node.inputs:
            if inp.is_linked:
                lnk = inp.links[0]
                ins[inp.name] = f"<- {lnk.from_node.name}.{lnk.from_socket.name}"
            elif hasattr(inp, "default_value"):
                ins[inp.name] = _safe_val(inp.default_value, 4)
        extra: dict[str, Any] = {}
        if node.type == "COLORBALANCE":
            for attr in ("correction_method", "lift", "gamma", "gain", "offset", "power", "slope"):
                if hasattr(node, attr):
                    extra[attr] = _safe_val(getattr(node, attr), 4)
        elif node.type == "GLARE":
            for attr in ("glare_type", "quality", "threshold", "mix", "size"):
                if hasattr(node, attr):
                    extra[attr] = _safe_val(getattr(node, attr), 4)
        elif node.type == "VALTORGB" and hasattr(node, "color_ramp"):
            extra["stops"] = [
                {"pos": _round_num(el.position, 4), "color": _safe_val(el.color, 4)}
                for el in node.color_ramp.elements[:8]
            ]
        elif node.type == "CURVE_RGB" and hasattr(node, "mapping"):
            extra["curves"] = [
                [[_round_num(pt.location.x, 4), _round_num(pt.location.y, 4)] for pt in curve.points[:8]]
                for curve in node.mapping.curves[:4]
            ]
        entry: dict[str, Any] = {
            "name": node.name,
            "type": node.type,
            "mute": bool(node.mute),
            "inputs": ins,
        }
        if extra:
            entry["props"] = extra
        nodes_summary.append(entry)
    out: dict[str, Any] = {
        "node_count": len(nt.nodes),
        "link_count": len(nt.links),
        "key_nodes": nodes_summary,
    }
    if images_used:
        out["images"] = images_used
    return out


def _full_node_tree_digest(nt: Any, seen: set[int] | None = None) -> str:
    """Recursive exact digest of ALL nodes (every type, socket default, mute, ColorRamp, enum props) and ALL links."""
    if nt is None:
        return ""
    anc = seen if seen is not None else set()
    if id(nt) in anc:
        return f"cycle:{nt.name}"
    child_anc = anc | {id(nt)}
    h = hashlib.blake2b(digest_size=12)
    h.update(f"tree:{getattr(nt, 'type', '')}:{len(nt.nodes)}:{len(nt.links)}|".encode("utf-8"))
    for nd in sorted(nt.nodes, key=lambda n: n.name):
        h.update(f"N:{nd.name}:{nd.bl_idname}:{bool(nd.mute)}|".encode("utf-8"))
        for prop in ("operation", "blend_type", "interpolation_type", "data_type", "noise_type", "noise_dimensions", "attribute_name", "attribute_type", "invert", "clamp", "use_clamp", "clamp_result", "distribution", "subsurface_method"):
            if hasattr(nd, prop):
                h.update(f"{prop}={getattr(nd, prop)}|".encode("utf-8"))
        if nd.type == "VALTORGB" and getattr(nd, "color_ramp", None):
            cr = nd.color_ramp
            h.update(f"CR:{cr.color_mode}:{cr.interpolation}:".encode("utf-8"))
            for el in cr.elements:
                h.update(f"{round(float(el.position), 4)}:{tuple(round(float(c), 4) for c in el.color)};".encode("utf-8"))
        elif nd.type == "GROUP" and getattr(nd, "node_tree", None):
            h.update(f"GRP:{nd.node_tree.name}:{_full_node_tree_digest(nd.node_tree, child_anc)}|".encode("utf-8"))
        for idx, inp in enumerate(nd.inputs):
            if not inp.is_linked and hasattr(inp, "default_value"):
                val = _safe_val(inp.default_value, 4)
                h.update(f"I{idx}:{inp.name}={json.dumps(val, sort_keys=True, default=str)}|".encode("utf-8"))
    links_sorted = sorted(
        f"{lk.from_node.name}:{lk.from_socket.name}->{lk.to_node.name}:{lk.to_socket.name}:{bool(lk.is_muted)}"
        for lk in nt.links
    )
    h.update(("L:" + "|".join(links_sorted)).encode("utf-8"))
    return h.hexdigest()


def _summarize_animation(anim_data: Any) -> dict[str, Any] | None:
    if anim_data is None or anim_data.action is None:
        return None
    action = anim_data.action
    slot = getattr(anim_data, "action_slot", None)
    fcurves = sorted(_iter_action_fcurves(action, slot), key=lambda fc: (fc.data_path, int(fc.array_index)))
    fc_digests: list[dict[str, Any]] = []
    for fc in fcurves:
        kps = list(fc.keyframe_points)
        if not kps:
            continue
        frames = [float(kp.co[0]) for kp in kps]
        vals = [float(kp.co[1]) for kp in kps]
        interps = sorted({str(kp.interpolation) for kp in kps})
        kh = hashlib.blake2b(digest_size=8)
        for kp in kps:
            hl = getattr(kp, "handle_left", (0.0, 0.0))
            hr = getattr(kp, "handle_right", (0.0, 0.0))
            kh.update(
                f"{round(float(kp.co[0]), 3)}:{round(float(kp.co[1]), 4)}:{kp.interpolation}:{getattr(kp, 'easing', '')}"
                f":{getattr(kp, 'handle_left_type', '')}:{round(float(hl[0]), 3)},{round(float(hl[1]), 4)}"
                f":{getattr(kp, 'handle_right_type', '')}:{round(float(hr[0]), 3)},{round(float(hr[1]), 4)};".encode("ascii")
            )
        fmods = list(getattr(fc, "modifiers", []) or [])
        for fm in fmods:
            m_bits = [str(getattr(fm, "type", "")), str(bool(getattr(fm, "mute", False))), str(bool(getattr(fm, "active", False)))]
            for attr_m in (
                "use_restricted_range", "frame_start", "frame_end", "blend_in", "blend_out",
                "strength", "scale", "phase", "offset", "depth", "blend_type", "mode",
                "poly_order", "coefficients", "additive",
            ):
                if hasattr(fm, attr_m):
                    m_bits.append(f"{attr_m}={_safe_val(getattr(fm, attr_m), 4)}")
            kh.update(("M:" + "|".join(m_bits) + ";").encode("utf-8"))
        fc_digests.append({
            "data_path": fc.data_path,
            "index": int(fc.array_index),
            "keys": len(kps),
            "modifiers": len(fmods),
            "interps": interps,
            "keys_sha1": kh.hexdigest(),
            "frame_range": [_round_num(min(frames), 2), _round_num(max(frames), 2)],
            "val_range": [_round_num(min(vals), 4), _round_num(max(vals), 4)],
            "start_val": _round_num(vals[0], 4),
            "end_val": _round_num(vals[-1], 4),
        })
    return {
        "action": action.name,
        "slot": getattr(slot, "name_display", getattr(slot, "identifier", None)) if slot else None,
        "fcurve_count": len(fcurves),
        "fcurves": fc_digests,
    }


def _collect_all_drivers(bpy_mod: Any) -> list[dict[str, Any]]:
    drivers_out: list[dict[str, Any]] = []

    def _extract(owner_type: str, owner_name: str, anim_data: Any) -> None:
        if anim_data is None or not getattr(anim_data, "drivers", None):
            return
        for fc in anim_data.drivers:
            drv = fc.driver
            vars_info = []
            for v in drv.variables:
                targets = []
                for t in v.targets:
                    targets.append({
                        "id": t.id.name if t.id else None,
                        "data_path": t.data_path or None,
                        "bone": t.bone_target or None,
                        "transform_type": t.transform_type if v.type == "TRANSFORMS" else None,
                    })
                vars_info.append({"name": v.name, "type": v.type, "targets": targets})
            drivers_out.append({
                "owner_type": owner_type,
                "owner": owner_name,
                "data_path": fc.data_path,
                "index": int(fc.array_index),
                "expression": drv.expression,
                "variables": vars_info,
            })

    for coll_name in ("objects", "meshes", "shape_keys", "materials", "lights", "cameras", "node_groups", "scenes", "worlds"):
        for item in getattr(bpy_mod.data, coll_name, []):
            _extract(coll_name, item.name, getattr(item, "animation_data", None))
            nt = getattr(item, "node_tree", None)
            if nt is not None:
                _extract(f"{coll_name}.node_tree", item.name, getattr(nt, "animation_data", None))
    drivers_out.sort(key=lambda d: (d["owner_type"], d["owner"], d["data_path"], d["index"]))
    return drivers_out


def _world_bbox_from_object(obj_eval: Any) -> dict[str, Any]:
    from mathutils import Vector  # type: ignore

    mw = obj_eval.matrix_world
    corners = [mw @ Vector(c) for c in obj_eval.bound_box]
    xs = [c.x for c in corners]
    ys = [c.y for c in corners]
    zs = [c.z for c in corners]
    mn = [min(xs), min(ys), min(zs)]
    mx = [max(xs), max(ys), max(zs)]
    sz = [mx[i] - mn[i] for i in range(3)]
    ctr = [(mn[i] + mx[i]) * 0.5 for i in range(3)]
    diag = math.sqrt(sz[0] * sz[0] + sz[1] * sz[1] + sz[2] * sz[2])
    return {
        "min": [_round_num(v, 5) for v in mn],
        "max": [_round_num(v, 5) for v in mx],
        "size": [_round_num(v, 5) for v in sz],
        "center": [_round_num(v, 5) for v in ctr],
        "diag": _round_num(diag, 5),
    }


def _collect_color_management(scene: Any) -> dict[str, Any]:
    vs = scene.view_settings
    return {
        "view_transform": vs.view_transform,
        "look": vs.look,
        "exposure": _round_num(vs.exposure, 5),
        "gamma": _round_num(vs.gamma, 5),
        "use_curve_mapping": bool(vs.use_curve_mapping),
    }


def collect_deep_inspect(
    bpy_mod: Any,
    frame: int | None = None,
    object_filter: str | None = None,
    max_objects: int = 200,
) -> dict[str, Any]:
    """Build complete zero-ambiguity scene blueprint metadata in one Blender invocation."""
    scene = bpy_mod.context.scene
    orig_frame = int(scene.frame_current)
    try:
        if frame is not None:
            scene.frame_set(int(frame))
        return _collect_deep_inspect_body(bpy_mod, scene, object_filter, max_objects)
    finally:
        if frame is not None:
            scene.frame_set(orig_frame)


def _collect_deep_inspect_body(
    bpy_mod: Any,
    scene: Any,
    object_filter: str | None = None,
    max_objects: int = 200,
) -> dict[str, Any]:
    depsgraph = bpy_mod.context.evaluated_depsgraph_get()
    ver = tuple(int(x) for x in bpy_mod.app.version)
    fp = Path(bpy_mod.data.filepath) if bpy_mod.data.filepath else None

    filters = [s.strip().lower() for s in object_filter.split(",") if s.strip()] if object_filter else []

    api_notes = [
        "Set scene.render.image_settings.media_type = 'IMAGE' before file_format = 'PNG' on Blender 5.x.",
        "Keep bpy.context.preferences.filepaths.save_version = 0 to prevent .blend1 backups.",
    ]
    if ver >= (5, 0):
        api_notes.append("Slotted Actions (5.0+): use bpy_extras.anim_utils.action_get_channelbag_for_slot(action, slot).fcurves (action.fcurves was removed).")
        api_notes.append("Compositor (5.3+): read/edit via scene.compositor_effects[*].node_group (scene.node_tree was removed; scene.compositing_node_group is deprecated).")
        api_notes.append("Geometry Nodes modifier inputs (5.3+): access mod.properties.inputs.<Socket_ID>.value (NodesModifier no longer supports IDProperties mod['Socket_2']).")
        api_notes.append("EEVEE engine identifier on Blender 5.x is 'BLENDER_EEVEE'.")

    # Shared datablock coupling maps
    ng_users: dict[str, list[str]] = {}
    mat_users: dict[str, list[str]] = {}
    act_users: dict[str, list[str]] = {}
    used_materials: dict[str, Any] = {}

    objects_out: list[dict[str, Any]] = []
    for obj in sorted(scene.objects, key=lambda o: o.name):
        for m in obj.modifiers:
            if m.type == "NODES" and m.node_group:
                ng_users.setdefault(m.node_group.name, []).append(f"{obj.name}::{m.name}")
        if hasattr(obj, "material_slots"):
            for slot in obj.material_slots:
                if slot.material:
                    mat_users.setdefault(slot.material.name, []).append(obj.name)
                    used_materials[slot.material.name] = slot.material
        if obj.animation_data and obj.animation_data.action:
            act_users.setdefault(obj.animation_data.action.name, []).append(f"object:{obj.name}")
        if obj.data and getattr(obj.data, "animation_data", None) and obj.data.animation_data.action:
            act_users.setdefault(obj.data.animation_data.action.name, []).append(f"data:{obj.name}")

        if filters and not any(tok in obj.name.lower() for tok in filters):
            continue
        if len(objects_out) >= max_objects:
            continue

        obj_eval = obj.evaluated_get(depsgraph)
        entry: dict[str, Any] = {
            "name": obj.name,
            "type": obj.type,
            "parent": obj.parent.name if obj.parent else None,
            "collections": [c.name for c in obj.users_collection],
            "hide_render": bool(obj.hide_render),
            "hide_viewport": bool(obj.hide_viewport),
            "location": _safe_val(obj_eval.location, 5),
            "rotation_deg": [_round_num(math.degrees(a), 3) for a in obj_eval.rotation_euler],
            "scale": _safe_val(obj_eval.scale, 5),
            "world_bbox": _world_bbox_from_object(obj_eval),
        }
        if obj.type == "MESH" and obj.data is not None:
            mesh = obj.data
            entry["mesh"] = {
                "name": mesh.name,
                "verts": len(mesh.vertices),
                "edges": len(mesh.edges),
                "polys": len(mesh.polygons),
                "vertex_groups": [vg.name for vg in list(obj.vertex_groups)[:20]],
                "shape_keys": (
                    [{"name": kb.name, "value": _round_num(kb.value, 4)} for kb in mesh.shape_keys.key_blocks[:20]]
                    if mesh.shape_keys
                    else []
                ),
                "attributes": [
                    {"name": a.name, "domain": a.domain, "data_type": a.data_type}
                    for a in mesh.attributes
                    if not a.name.startswith(".")
                ][:25],
            }
        elif obj.type == "CAMERA" and obj.data is not None:
            cam = obj.data
            entry["camera"] = {
                "lens": _round_num(cam.lens, 3),
                "sensor_width": _round_num(cam.sensor_width, 3),
                "clip_start": _round_num(cam.clip_start, 5),
                "clip_end": _round_num(cam.clip_end, 3),
                "use_dof": bool(cam.dof.use_dof),
                "focus_distance": _round_num(cam.dof.focus_distance, 4),
                "aperture_fstop": _round_num(cam.dof.aperture_fstop, 3),
            }
        elif obj.type == "LIGHT" and obj.data is not None:
            lt = obj.data
            l_info: dict[str, Any] = {
                "light_type": lt.type,
                "energy": _round_num(lt.energy, 4),
                "color": _safe_val(lt.color, 4),
            }
            if hasattr(lt, "shadow_soft_size"):
                l_info["shadow_soft_size"] = _round_num(lt.shadow_soft_size, 4)
            if lt.type == "SPOT":
                l_info["spot_size_deg"] = _round_num(math.degrees(lt.spot_size), 3)
                l_info["spot_blend"] = _round_num(lt.spot_blend, 4)
            entry["light"] = l_info

        if hasattr(obj, "material_slots"):
            mats = [s.material.name for s in obj.material_slots if s.material]
            if mats:
                entry["materials"] = mats

        if obj.modifiers:
            entry["modifiers"] = [_summarize_modifier(m, i, ver) for i, m in enumerate(obj.modifiers)]

        anim_obj = _summarize_animation(obj.animation_data)
        if anim_obj:
            entry["animation"] = anim_obj
        if obj.data is not None:
            anim_data = _summarize_animation(getattr(obj.data, "animation_data", None))
            if anim_data:
                entry["data_animation"] = anim_data

        objects_out.append(entry)

    # Materials
    materials_out: dict[str, Any] = {}
    for m_name, mat in sorted(used_materials.items()):
        m_info: dict[str, Any] = {"users": len(mat_users.get(m_name, []))}
        if getattr(mat, "node_tree", None) is not None:
            m_info.update(_summarize_node_tree(mat.node_tree, KEY_SHADER_NODE_TYPES))
            mat_anim = _summarize_animation(getattr(mat.node_tree, "animation_data", None))
            if mat_anim:
                m_info["animation"] = mat_anim
        materials_out[m_name] = m_info

    # Compositor
    comp_out: list[dict[str, Any]] = []
    for cname, ctree in _get_compositor_trees(scene):
        c_info = {"name": cname, **_summarize_node_tree(ctree, KEY_COMP_NODE_TYPES)}
        c_anim = _summarize_animation(getattr(ctree, "animation_data", None))
        if c_anim:
            c_info["animation"] = c_anim
        comp_out.append(c_info)

    # World
    world_info = None
    if scene.world is not None:
        world_info = {"name": scene.world.name}
        if getattr(scene.world, "node_tree", None) is not None:
            world_info.update(_summarize_node_tree(scene.world.node_tree, {"BACKGROUND", "EMISSION", "TEX_ENVIRONMENT", "MAPPING", "MIX", "MIX_RGB"}))

    # Node-group animations (often drive GeoNodes parameters over time!)
    ng_animations: dict[str, Any] = {}
    for ng in sorted(bpy_mod.data.node_groups, key=lambda g: g.name):
        a = _summarize_animation(getattr(ng, "animation_data", None))
        if a:
            ng_animations[ng.name] = a

    unpacked_images = [
        {"name": img.name, "filepath": img.filepath}
        for img in bpy_mod.data.images
        if not img.packed_file and img.source == "FILE"
    ]
    unpacked_sounds = [
        {"name": snd.name, "filepath": snd.filepath}
        for snd in bpy_mod.data.sounds
        if not snd.packed_file
    ]

    return {
        "mode": "inspect-deep",
        "blender_version": bpy_mod.app.version_string,
        "api_notes": api_notes,
        "file": _file_fingerprint(fp),
        "scene": {
            "name": scene.name,
            "engine": scene.render.engine,
            "resolution": [scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage],
            "fps": round(scene.render.fps / scene.render.fps_base, 4),
            "frame_range": [int(scene.frame_start), int(scene.frame_end), int(scene.frame_current)],
            "cycles_samples": int(scene.cycles.samples) if scene.render.engine == "CYCLES" else None,
            "cycles_device": getattr(scene.cycles, "device", None),
            "cycles_denoiser": getattr(scene.cycles, "denoiser", None),
            "use_persistent_data": bool(scene.render.use_persistent_data),
            "use_compositing": bool(scene.render.use_compositing),
            "color_management": _collect_color_management(scene),
            "active_camera": scene.camera.name if scene.camera else None,
            "object_count": len(scene.objects),
            "evaluated_frame": int(scene.frame_current),
        },
        "world": world_info,
        "compositor": comp_out,
        "objects": objects_out,
        "materials": materials_out,
        "drivers": _collect_all_drivers(bpy_mod),
        "node_group_animations": ng_animations,
        "shared_dependencies": {
            "node_groups": {k: v for k, v in sorted(ng_users.items()) if len(v) > 1},
            "materials": {k: sorted(set(v)) for k, v in sorted(mat_users.items()) if len(set(v)) > 1},
            "actions": {k: v for k, v in sorted(act_users.items()) if len(v) > 1},
        },
        "assets": {
            "images": {
                "total": len(bpy_mod.data.images),
                "packed": sum(1 for i in bpy_mod.data.images if i.packed_file is not None),
                "unpacked": unpacked_images,
            },
            "sounds": {
                "total": len(bpy_mod.data.sounds),
                "packed": sum(1 for s in bpy_mod.data.sounds if s.packed_file is not None),
                "unpacked": unpacked_sounds,
            },
            "libraries": [lib.filepath for lib in bpy_mod.data.libraries],
        },
    }


def _default_sample_frames(start: int, end: int, count: int) -> list[int]:
    if end <= start or count <= 1:
        return [start]
    if end - start + 1 <= count:
        return list(range(start, end + 1))
    out: list[int] = []
    for i in range(count):
        f = int(round(start + (end - start) * (i / (count - 1))))
        if not out or f != out[-1]:
            out.append(f)
    return out


def _mesh_numpy_metrics(mesh: Any, world_matrix: Any, prev_sub_world: Any = None, dt_frames: int = 1) -> tuple[dict[str, Any], Any]:
    """Compute fast NumPy mesh sanity, shape contour, bend, edge spike, and frame-jump metrics."""
    import numpy as np  # type: ignore

    n_verts = len(mesh.vertices)
    n_polys = len(mesh.polygons)
    n_edges = len(mesh.edges)
    metrics: dict[str, Any] = {
        "verts": n_verts,
        "polys": n_polys,
        "edges": n_edges,
    }
    if n_verts == 0:
        return metrics, None

    # Skip gigantic hidden/point-cloud meshes > 250k verts to stay sub-5s
    if n_verts > 250_000 or n_polys == 0:
        metrics["detail_skipped"] = True
        return metrics, None

    co = np.empty(n_verts * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", co)
    co = co.reshape((n_verts, 3))

    finite_mask = np.isfinite(co).all(axis=1)
    nan_inf = int(n_verts - int(np.count_nonzero(finite_mask)))
    metrics["nan_inf_verts"] = nan_inf
    valid_co = co[finite_mask] if nan_inf > 0 else co
    if len(valid_co) == 0:
        return metrics, None

    # Transform to world coordinates via 4x4 matrix
    mat = np.asarray(world_matrix, dtype=np.float32)
    world_co = valid_co @ mat[:3, :3].T + mat[:3, 3]

    wmin = world_co.min(axis=0)
    wmax = world_co.max(axis=0)
    wsz = wmax - wmin
    wctr = world_co.mean(axis=0)
    wdiag = float(np.linalg.norm(wsz))
    metrics["world_min"] = [_round_num(float(x), 5) for x in wmin]
    metrics["world_max"] = [_round_num(float(x), 5) for x in wmax]
    metrics["world_size"] = [_round_num(float(x), 5) for x in wsz]
    metrics["world_center"] = [_round_num(float(x), 5) for x in wctr]
    metrics["world_diag"] = _round_num(wdiag, 5)
    # Fast C-speed quantized vertex + polygon material_index + face-connectivity digests catch interior/topology/slot edits!
    metrics["verts_sha1"] = hashlib.blake2b(np.rint(world_co * 1000.0).astype(np.int32).tobytes(), digest_size=8).hexdigest()
    if n_polys > 0:
        mi = np.empty(n_polys, dtype=np.int32)
        mesh.polygons.foreach_get("material_index", mi)
        metrics["mat_idx_sha1"] = hashlib.blake2b(mi.tobytes(), digest_size=8).hexdigest()
        nl = len(mesh.loops)
        th = hashlib.blake2b(digest_size=8)
        if nl > 0:
            lvi = np.empty(nl, dtype=np.int32)
            mesh.loops.foreach_get("vertex_index", lvi)
            th.update(lvi.tobytes())
        ls = np.empty(n_polys, dtype=np.int32)
        lt = np.empty(n_polys, dtype=np.int32)
        mesh.polygons.foreach_get("loop_start", ls)
        mesh.polygons.foreach_get("loop_total", lt)
        th.update(ls.tobytes())
        th.update(lt.tobytes())
        metrics["topo_sha1"] = th.hexdigest()

    # Degenerate faces (only meaningful when object is not collapsed to a point on an inactive frame)
    if n_polys > 0 and wdiag > 1e-4:
        areas = np.empty(n_polys, dtype=np.float32)
        mesh.polygons.foreach_get("area", areas)
        degen = int(np.count_nonzero((~np.isfinite(areas)) | (areas < 1e-10)))
        metrics["degenerate_faces"] = degen
        metrics["degenerate_frac"] = _round_num(degen / n_polys, 6)

    # Edge length distribution & spike proxy (catches localized fold/kink/exploded vertex)
    if 0 < n_edges <= 400_000 and nan_inf == 0:
        ev = np.empty(n_edges * 2, dtype=np.int32)
        mesh.edges.foreach_get("vertices", ev)
        ev = ev.reshape((n_edges, 2))
        diffs = world_co[ev[:, 1]] - world_co[ev[:, 0]]
        lens = np.linalg.norm(diffs, axis=1)
        if len(lens) > 0:
            p50 = float(np.median(lens))
            p99 = float(np.percentile(lens, 99.0))
            emax = float(lens.max())
            metrics["edge_p50"] = _round_num(p50, 5)
            metrics["edge_p99"] = _round_num(p99, 5)
            metrics["edge_max"] = _round_num(emax, 5)
            metrics["edge_spike_ratio"] = _round_num(emax / max(p99, 1e-6), 4)

    # Subsample up to 4096 vertices deterministically for shape signature & frame-to-frame jump
    stride = max(1, len(world_co) // 4096)
    sub = world_co[::stride]

    # Principal axis shape contour anisotropy & axial bend angle
    if len(sub) >= 32:
        centered = sub - sub.mean(axis=0)
        cov = (centered.T @ centered) / max(len(centered) - 1, 1)
        eigvals, eigvecs = np.linalg.eigh(cov)
        order = np.argsort(eigvals)[::-1]
        eigvals = np.maximum(eigvals[order], 0.0)
        eigvecs = eigvecs[:, order]
        spread = np.sqrt(eigvals)
        metrics["pca_spread"] = [_round_num(float(x), 5) for x in spread]

        proj = centered @ eigvecs  # col 0 = major axis, cols 1,2 = cross-section plane
        t_axis = proj[:, 0]
        q25, q75 = np.percentile(t_axis, [25.0, 75.0])
        mid = proj[(t_axis >= q25) & (t_axis <= q75)]
        if len(mid) >= 32:
            uv = mid[:, 1:3]
            rad = np.linalg.norm(uv, axis=1)
            mean_r = float(rad.mean())
            if mean_r > 1e-6:
                ang = np.arctan2(uv[:, 1], uv[:, 0])
                bins = np.floor(((ang + math.pi) / (2.0 * math.pi)) * 24).astype(np.int32)
                bins = np.clip(bins, 0, 23)
                bin_meds = [float(np.median(rad[bins == b])) for b in range(24) if np.any(bins == b)]
                if len(bin_meds) >= 8:
                    bm = np.asarray(bin_meds, dtype=np.float64)
                    metrics["radial_mean"] = _round_num(mean_r, 5)
                    metrics["radial_p90"] = _round_num(float(np.percentile(rad, 90.0)), 5)
                    metrics["radial_anisotropy"] = _round_num(float(bm.std() / max(bm.mean(), 1e-6)), 5)

        # Axial bend proxy along major axis (only for clearly elongated meshes, catches shaft snake bend)
        if spread[0] > 1e-4 and spread[0] > 2.0 * max(float(spread[1]), 1e-6):
            edges_q = np.percentile(t_axis, [10.0, 26.0, 42.0, 58.0, 74.0, 90.0])
            slice_ctrs = []
            for k in range(5):
                mask = (t_axis >= edges_q[k]) & (t_axis <= edges_q[k + 1])
                if np.count_nonzero(mask) >= 4:
                    slice_ctrs.append(proj[mask].mean(axis=0))
            if len(slice_ctrs) >= 3:
                vecs = [slice_ctrs[k + 1] - slice_ctrs[k] for k in range(len(slice_ctrs) - 1)]
                max_ang = 0.0
                for a, b in zip(vecs, vecs[1:]):
                    na, nb = float(np.linalg.norm(a)), float(np.linalg.norm(b))
                    if na > 1e-6 and nb > 1e-6:
                        cos_v = max(-1.0, min(1.0, float(np.dot(a, b) / (na * nb))))
                        max_ang = max(max_ang, math.degrees(math.acos(cos_v)))
                metrics["axis_bend_deg"] = _round_num(max_ang, 3)

    # Frame-to-frame evaluated vertex jump (normalized per frame step)
    if prev_sub_world is not None and prev_sub_world.shape == sub.shape:
        step = max(1, int(dt_frames))
        disp = np.linalg.norm(sub - prev_sub_world, axis=1)
        metrics["vert_jump_rms_per_frame"] = _round_num(float(np.sqrt(np.mean(disp * disp))) / step, 5)
        metrics["vert_jump_p99_per_frame"] = _round_num(float(np.percentile(disp, 99.0)) / step, 5)
        metrics["vert_jump_max_per_frame"] = _round_num(float(disp.max()) / step, 5)

    return metrics, sub


def _evaluate_custom_contract_in_blender(bpy_mod: Any, contract: dict[str, Any]) -> dict[str, Any]:
    """Evaluate user-declared custom numeric metrics inside Blender (optional contract)."""
    results: dict[str, Any] = {}
    metrics_spec = contract.get("metrics", [])
    if not metrics_spec:
        return results

    scene = bpy_mod.context.scene
    depsgraph = bpy_mod.context.evaluated_depsgraph_get()

    for spec in metrics_spec:
        name = spec.get("name")
        if not name:
            continue
        kind = spec.get("type", "property")
        try:
            if kind == "csv":
                csv_path = Path(spec["path"])
                col = spec["column"]
                agg = spec.get("agg", "max")
                if not csv_path.is_file():
                    results[name] = {"error": f"CSV not found: {csv_path}"}
                    continue
                vals = []
                frame_min = spec.get("frame_min")
                frame_max = spec.get("frame_max")
                with csv_path.open("r", encoding="utf-8", newline="") as fh:
                    for row in csv.DictReader(fh):
                        if frame_min is not None or frame_max is not None:
                            fr = int(float(row.get("frame", 0)))
                            if frame_min is not None and fr < frame_min:
                                continue
                            if frame_max is not None and fr > frame_max:
                                continue
                        raw = row.get(col)
                        if raw not in (None, ""):
                            vals.append(float(raw))
                if not vals:
                    results[name] = {"error": f"No values for column {col!r}"}
                else:
                    val = min(vals) if agg == "min" else (sum(vals) / len(vals) if agg == "mean" else (vals[-1] if agg == "last" else max(vals)))
                    if not math.isfinite(float(val)):
                        results[name] = {"error": "non-finite"}
                    else:
                        results[name] = {"value": _round_num(val, 6)}
            elif kind == "object_bbox":
                obj = scene.objects.get(spec["object"])
                if obj is None:
                    results[name] = {"error": f"Object not found: {spec['object']}"}
                    continue
                if "frame" in spec:
                    scene.frame_set(int(spec["frame"]))
                    depsgraph = bpy_mod.context.evaluated_depsgraph_get()
                bb = _world_bbox_from_object(obj.evaluated_get(depsgraph))
                field = spec.get("field", "diag")
                idx = spec.get("index")
                raw_v = bb[field][idx] if idx is not None else bb[field]
                if not math.isfinite(float(raw_v)):
                    results[name] = {"error": "non-finite"}
                else:
                    results[name] = {"value": _round_num(float(raw_v), 6)}
            elif kind == "expr":
                # User-supplied local Blender expression (restricted namespace to bpy/scene/math/depsgraph)
                if "frame" in spec:
                    scene.frame_set(int(spec["frame"]))
                    depsgraph = bpy_mod.context.evaluated_depsgraph_get()
                ns = {"bpy": bpy_mod, "scene": scene, "depsgraph": depsgraph, "math": math, "abs": abs, "min": min, "max": max, "len": len, "sum": sum}
                val = eval(spec["expr"], {"__builtins__": {}}, ns)  # noqa: S307
                fval = float(val)
                if not math.isfinite(fval):
                    results[name] = {"error": "non-finite"}
                else:
                    results[name] = {"value": _round_num(fval, 6)}
        except Exception as exc:
            results[name] = {"error": repr(exc)}
    return results


def collect_snapshot(
    bpy_mod: Any,
    frames: list[int] | None = None,
    sample_count: int = 9,
    contract_path: str | None = None,
    full_hash: bool = False,
    orig_snap: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Capture structural, animated envelope, material, light, camera, and mesh-sanity snapshot."""
    scene = bpy_mod.context.scene
    ver = tuple(int(x) for x in bpy_mod.app.version)
    fp = Path(bpy_mod.data.filepath) if bpy_mod.data.filepath else None

    start_f, end_f = int(scene.frame_start), int(scene.frame_end)
    sampled = sorted(set(frames)) if frames else _default_sample_frames(start_f, end_f, sample_count)
    orig_frame = int(scene.frame_current)

    # Static scene & datablock inventory
    modifiers_static: dict[str, list[dict[str, Any]]] = {}
    objects_static: dict[str, dict[str, Any]] = {}
    lights_static: dict[str, dict[str, Any]] = {}
    fcurve_signatures: dict[str, list[dict[str, Any]]] = {}
    used_mats: dict[str, Any] = {}

    def _ll_members(col: Any) -> list[list[str]] | None:
        if col is None:
            return None
        rows: list[list[str]] = []
        for co_o, co_l in zip(col.objects, getattr(col, "collection_objects", [])):
            st = getattr(getattr(co_l, "light_linking", None), "link_state", "INCLUDE")
            rows.append(["obj", co_o.name, str(st)])
        for ch_c, ch_l in zip(col.children, getattr(col, "collection_children", [])):
            st = getattr(getattr(ch_l, "light_linking", None), "link_state", "INCLUDE")
            rows.append(["col", ch_c.name, str(st)])
        rows.sort()
        return rows

    import numpy as _np_a

    for obj in sorted(scene.objects, key=lambda o: o.name):
        base_mat_idx_sha = None
        base_verts_sha = None
        base_topo_sha = None
        if obj.type == "MESH" and obj.data:
            if len(obj.data.polygons) > 0:
                _mi = _np_a.empty(len(obj.data.polygons), dtype=_np_a.int32)
                obj.data.polygons.foreach_get("material_index", _mi)
                base_mat_idx_sha = hashlib.blake2b(_mi.tobytes(), digest_size=8).hexdigest()
                _th = hashlib.blake2b(digest_size=8)
                _nl = len(obj.data.loops)
                if _nl > 0:
                    _lvi = _np_a.empty(_nl, dtype=_np_a.int32)
                    obj.data.loops.foreach_get("vertex_index", _lvi)
                    _th.update(_lvi.tobytes())
                _ls = _np_a.empty(len(obj.data.polygons), dtype=_np_a.int32)
                _lt = _np_a.empty(len(obj.data.polygons), dtype=_np_a.int32)
                obj.data.polygons.foreach_get("loop_start", _ls)
                obj.data.polygons.foreach_get("loop_total", _lt)
                _th.update(_ls.tobytes())
                _th.update(_lt.tobytes())
                base_topo_sha = _th.hexdigest()
            if len(obj.data.vertices) > 0:
                _bv = _np_a.empty(len(obj.data.vertices) * 3, dtype=_np_a.float32)
                obj.data.vertices.foreach_get("co", _bv)
                _bv_q = _np_a.round(_bv.astype(_np_a.float64) * 1e4).astype(_np_a.int64)
                base_verts_sha = hashlib.blake2b(_bv_q.tobytes(), digest_size=8).hexdigest()
        objects_static[obj.name] = {
            "type": obj.type,
            "parent": obj.parent.name if obj.parent else None,
            "collections": sorted(c.name for c in getattr(obj, "users_collection", [])),
            "hide_render": bool(obj.hide_render),
            "hide_viewport": bool(obj.hide_viewport),
            "visible_camera": bool(getattr(obj, "visible_camera", True)),
            "visible_diffuse": bool(getattr(obj, "visible_diffuse", True)),
            "visible_glossy": bool(getattr(obj, "visible_glossy", True)),
            "visible_transmission": bool(getattr(obj, "visible_transmission", True)),
            "visible_shadow": bool(getattr(obj, "visible_shadow", True)),
            "lightgroup": str(getattr(obj, "lightgroup", "")),
            "materials": [s.material.name for s in obj.material_slots if s.material] if hasattr(obj, "material_slots") else [],
            "material_slot_links": [str(s.link) for s in obj.material_slots] if hasattr(obj, "material_slots") else [],
            "base_verts": len(obj.data.vertices) if obj.type == "MESH" and obj.data else None,
            "base_polys": len(obj.data.polygons) if obj.type == "MESH" and obj.data else None,
            "base_verts_sha1": base_verts_sha,
            "base_topo_sha1": base_topo_sha,
            "base_mat_idx_sha1": base_mat_idx_sha,
        }
        if obj.type == "LIGHT" and obj.data is not None:
            ll = getattr(obj, "light_linking", None)
            lights_static[obj.name] = {
                "light_type": obj.data.type,
                "use_shadow": bool(obj.data.use_shadow),
                "receiver_collection": ll.receiver_collection.name if (ll and ll.receiver_collection) else None,
                "receiver_members": _ll_members(ll.receiver_collection) if (ll and ll.receiver_collection) else None,
                "blocker_collection": ll.blocker_collection.name if (ll and ll.blocker_collection) else None,
                "blocker_members": _ll_members(ll.blocker_collection) if (ll and ll.blocker_collection) else None,
                "lightgroup": str(getattr(obj, "lightgroup", "")),
            }
        anim_o = _summarize_animation(obj.animation_data)
        if anim_o and anim_o.get("fcurves"):
            fcurve_signatures[f"obj:{obj.name}"] = anim_o["fcurves"]
        if obj.data is not None:
            anim_d = _summarize_animation(getattr(obj.data, "animation_data", None))
            if anim_d and anim_d.get("fcurves"):
                fcurve_signatures[f"data:{obj.name}"] = anim_d["fcurves"]
            sk = getattr(obj.data, "shape_keys", None)
            if sk is not None:
                anim_sk = _summarize_animation(getattr(sk, "animation_data", None))
                if anim_sk and anim_sk.get("fcurves"):
                    fcurve_signatures[f"shape_keys:{obj.name}"] = anim_sk["fcurves"]
        if obj.modifiers:
            modifiers_static[obj.name] = [_summarize_modifier(m, i, ver) for i, m in enumerate(obj.modifiers)]
        if hasattr(obj, "material_slots"):
            for s in obj.material_slots:
                if s.material:
                    used_mats[s.material.name] = s.material

    anim_sc = _summarize_animation(scene.animation_data)
    if anim_sc and anim_sc.get("fcurves"):
        fcurve_signatures["scene"] = anim_sc["fcurves"]
    for mname, mat in sorted(used_mats.items()):
        if getattr(mat, "node_tree", None) is not None:
            am = _summarize_animation(getattr(mat.node_tree, "animation_data", None))
            if am and am.get("fcurves"):
                fcurve_signatures[f"mat:{mname}"] = am["fcurves"]
    for ng in sorted(bpy_mod.data.node_groups, key=lambda g: g.name):
        if getattr(ng, "users", 0) > 0:
            ang = _summarize_animation(getattr(ng, "animation_data", None))
            if ang and ang.get("fcurves"):
                fcurve_signatures[f"node_group:{ng.name}"] = ang["fcurves"]

    world_static: dict[str, Any] | None = None
    if scene.world is not None:
        w = scene.world
        w_nt = getattr(w, "node_tree", None) if getattr(w, "use_nodes", False) else None
        world_static = {
            "name": w.name,
            "lightgroup": str(getattr(w, "lightgroup", "")),
            "color": _safe_val(w.color, 4),
            "use_nodes": bool(getattr(w, "use_nodes", False)),
            "node_tree": _summarize_node_tree(w_nt, KEY_SHADER_NODE_TYPES) if w_nt else None,
            "full_graph_sha1": _full_node_tree_digest(w_nt) if w_nt else "",
        }
        aw = _summarize_animation(getattr(w, "animation_data", None))
        if aw and aw.get("fcurves"):
            fcurve_signatures[f"world:{w.name}"] = aw["fcurves"]
        if w_nt is not None:
            awnt = _summarize_animation(getattr(w_nt, "animation_data", None))
            if awnt and awnt.get("fcurves"):
                fcurve_signatures[f"world_nt:{w.name}"] = awnt["fcurves"]

    materials_static = {
        name: (
            {**_summarize_node_tree(mat.node_tree, KEY_SHADER_NODE_TYPES), "full_graph_sha1": _full_node_tree_digest(mat.node_tree)}
            if getattr(mat, "node_tree", None)
            else {"use_nodes": False}
        )
        for name, mat in sorted(used_mats.items())
    }
    geonodes_used: dict[str, Any] = {}
    for obj in scene.objects:
        for m in getattr(obj, "modifiers", []):
            if getattr(m, "type", "") == "NODES" and getattr(m, "node_group", None) is not None:
                geonodes_used[m.node_group.name] = m.node_group
    geonodes_static = {
        gname: {"full_graph_sha1": _full_node_tree_digest(ng), "node_count": len(ng.nodes)}
        for gname, ng in sorted(geonodes_used.items())
    }
    compositor_static = [
        {"name": cname, **_summarize_node_tree(ctree, KEY_COMP_NODE_TYPES), "full_graph_sha1": _full_node_tree_digest(ctree)}
        for cname, ctree in _get_compositor_trees(scene)
    ]
    scene_custom_props = {
        str(k): _safe_val(scene[k], 5)
        for k in sorted(scene.keys())
        if not str(k).startswith("_") and isinstance(scene[k], (int, float, bool, str))
    }

    # Per-frame sampled trajectory capture
    obj_series: dict[str, list[dict[str, Any]]] = {}
    prev_sub_cache: dict[str, tuple[int, Any]] = {}
    camera_series: list[dict[str, Any]] = []
    light_series: dict[str, list[dict[str, Any]]] = {}
    exposure_series: list[dict[str, Any]] = []

    try:
        for f in sampled:
            scene.frame_set(f)
            depsgraph = bpy_mod.context.evaluated_depsgraph_get()
            exposure_series.append({
                "frame": f,
                "exposure": _round_num(scene.view_settings.exposure, 5),
                "gamma": _round_num(scene.view_settings.gamma, 5),
            })

            if scene.camera is not None:
                cam_eval = scene.camera.evaluated_get(depsgraph)
                cam_d = cam_eval.data
                camera_series.append({
                    "frame": f,
                    "name": scene.camera.name,
                    "location": _safe_val(cam_eval.matrix_world.translation, 5),
                    "rotation_deg": [_round_num(math.degrees(a), 3) for a in cam_eval.matrix_world.to_euler()],
                    "lens": _round_num(cam_d.lens, 3),
                    "use_dof": bool(cam_d.dof.use_dof),
                    "focus_distance": _round_num(cam_d.dof.focus_distance, 4),
                    "aperture_fstop": _round_num(cam_d.dof.aperture_fstop, 3),
                })

            for obj in scene.objects:
                if obj.type == "LIGHT" and not obj.hide_render:
                    lt_eval = obj.evaluated_get(depsgraph)
                    lt_d = lt_eval.data
                    light_series.setdefault(obj.name, []).append({
                        "frame": f,
                        "light_type": lt_d.type,
                        "energy": _round_num(lt_d.energy, 4),
                        "color": _safe_val(lt_d.color, 4),
                        "location": _safe_val(lt_eval.matrix_world.translation, 5),
                    })

                if obj.hide_render:
                    continue

                obj_eval = obj.evaluated_get(depsgraph)
                bb = _world_bbox_from_object(obj_eval)
                rec: dict[str, Any] = {
                    "frame": f,
                    "bbox_size": bb["size"],
                    "bbox_center": bb["center"],
                    "bbox_diag": bb["diag"],
                    "scale": _safe_val(obj_eval.scale, 5),
                    "rotation_deg": [_round_num(math.degrees(a), 3) for a in obj_eval.matrix_world.to_euler()],
                }
                if obj.type == "MESH":
                    eval_mesh = None
                    try:
                        eval_mesh = obj_eval.to_mesh()
                        prev_f, prev_sub = prev_sub_cache.get(obj.name, (f, None))
                        m_stats, sub = _mesh_numpy_metrics(eval_mesh, obj_eval.matrix_world, prev_sub, dt_frames=max(1, f - prev_f))
                        m_stats["eval_materials"] = [m.name if m else None for m in getattr(eval_mesh, "materials", [])]
                        rec["mesh"] = m_stats
                        if sub is not None:
                            prev_sub_cache[obj.name] = (f, sub)
                    except Exception as exc:
                        rec["mesh_error"] = repr(exc)
                    finally:
                        if eval_mesh is not None:
                            obj_eval.to_mesh_clear()
                obj_series.setdefault(obj.name, []).append(rec)

        # Custom contract metrics (v1 metrics + v2 hard_user_rules / soft_assumptions)
        custom_metrics: dict[str, Any] = {}
        contract_v2_results: dict[str, Any] = {}
        if contract_path:
            c_file = Path(contract_path)
            if c_file.is_file():
                contract_data = json.loads(c_file.read_text(encoding="utf-8"))
                custom_metrics = _evaluate_custom_contract_in_blender(bpy_mod, contract_data)
                if contract_data.get("hard_user_rules") or contract_data.get("soft_assumptions"):
                    contract_v2_results = contract_v2.evaluate_v2_contract_in_blender(bpy_mod, contract_data, orig_snap=orig_snap)
    finally:
        scene.frame_set(orig_frame)

    # Aggregate envelopes & per-window (opening/middle/closing) motion digests per object
    objects_envelope: dict[str, dict[str, Any]] = {}
    n_samples = len(sampled)
    t1 = max(1, n_samples // 3)
    t2 = max(t1 + 1, (2 * n_samples) // 3) if n_samples >= 3 else n_samples

    def _window_stats(recs: list[dict[str, Any]]) -> dict[str, Any]:
        if not recs:
            return {}
        diags = [r["bbox_diag"] for r in recs]
        ctrs = [r["bbox_center"] for r in recs]
        sizes = [r["bbox_size"] for r in recs]
        scales = [r["scale"] for r in recs]
        # Motion spread of centroid across this window
        c_span = [
            max(c[i] for c in ctrs) - min(c[i] for c in ctrs)
            for i in range(3)
        ]
        centroid_range = math.sqrt(sum(v * v for v in c_span))
        # Per-axis size range (deformation/expansion amplitude)
        size_range = [
            max(s[i] for s in sizes) - min(s[i] for s in sizes)
            for i in range(3)
        ]
        diag_range = max(diags) - min(diags)
        jumps_rms = [r["mesh"]["vert_jump_rms_per_frame"] for r in recs if "mesh" in r and "vert_jump_rms_per_frame" in r["mesh"]]
        jumps_max = [r["mesh"]["vert_jump_max_per_frame"] for r in recs if "mesh" in r and "vert_jump_max_per_frame" in r["mesh"]]
        aniso = [r["mesh"]["radial_anisotropy"] for r in recs if "mesh" in r and "radial_anisotropy" in r["mesh"]]
        bends = [r["mesh"]["axis_bend_deg"] for r in recs if "mesh" in r and "axis_bend_deg" in r["mesh"]]
        edge_spikes = [r["mesh"]["edge_spike_ratio"] for r in recs if "mesh" in r and "edge_spike_ratio" in r["mesh"]]
        degen_fracs = [r["mesh"]["degenerate_frac"] for r in recs if "mesh" in r and "degenerate_frac" in r["mesh"]]
        nan_total = sum(r["mesh"].get("nan_inf_verts", 0) for r in recs if "mesh" in r)

        out_w: dict[str, Any] = {
            "frames": [recs[0]["frame"], recs[-1]["frame"]],
            "diag_min": _round_num(min(diags), 5),
            "diag_max": _round_num(max(diags), 5),
            "diag_mean": _round_num(sum(diags) / len(diags), 5),
            "diag_range": _round_num(diag_range, 5),
            "size_max": [_round_num(max(s[i] for s in sizes), 5) for i in range(3)],
            "size_min": [_round_num(min(s[i] for s in sizes), 5) for i in range(3)],
            "size_range": [_round_num(v, 5) for v in size_range],
            "scale_max": [_round_num(max(abs(s[i]) for s in scales), 5) for i in range(3)],
            "centroid_mean": [_round_num(sum(c[i] for c in ctrs) / len(ctrs), 5) for i in range(3)],
            "centroid_range": _round_num(centroid_range, 5),
            "nan_inf_verts": nan_total,
        }
        if jumps_rms:
            out_w["deform_rms_mean"] = _round_num(sum(jumps_rms) / len(jumps_rms), 5)
            out_w["deform_rms_max"] = _round_num(max(jumps_rms), 5)
        if jumps_max:
            out_w["vert_jump_max"] = _round_num(max(jumps_max), 5)
        if aniso:
            out_w["radial_anisotropy_min"] = _round_num(min(aniso), 5)
            out_w["radial_anisotropy_mean"] = _round_num(sum(aniso) / len(aniso), 5)
        if bends:
            out_w["axis_bend_deg_max"] = _round_num(max(bends), 3)
        if edge_spikes:
            out_w["edge_spike_ratio_max"] = _round_num(max(edge_spikes), 4)
        if degen_fracs:
            out_w["degenerate_frac_max"] = _round_num(max(degen_fracs), 6)
        return out_w

    for name, recs in sorted(obj_series.items()):
        env = _window_stats(recs)
        env["first_frame"] = recs[0]
        env["last_frame"] = recs[-1]
        if n_samples >= 6:
            env["windows"] = {
                "opening": _window_stats(recs[:t1]),
                "middle": _window_stats(recs[t1:t2]),
                "closing": _window_stats(recs[t2:]),
            }
        env["samples"] = [
            {
                "frame": r["frame"],
                "diag": r["bbox_diag"],
                "size": r["bbox_size"],
                "center": r["bbox_center"],
                "scale": r["scale"],
                "aniso": r.get("mesh", {}).get("radial_anisotropy"),
                "bend_deg": r.get("mesh", {}).get("axis_bend_deg"),
                "jump_max": r.get("mesh", {}).get("vert_jump_max_per_frame"),
                "verts_sha1": r.get("mesh", {}).get("verts_sha1"),
                "topo_sha1": r.get("mesh", {}).get("topo_sha1"),
                "mat_idx_sha1": r.get("mesh", {}).get("mat_idx_sha1"),
                "eval_materials": r.get("mesh", {}).get("eval_materials"),
            }
            for r in recs
        ]
        objects_envelope[name] = env

    return {
        "schema": "blender-audit-snapshot/v3",
        "blender_version": bpy_mod.app.version_string,
        "file": _file_fingerprint(fp, full_hash=full_hash),
        "sampled_frames": sampled,
        "scene": {
            "engine": scene.render.engine,
            "resolution": [scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage],
            "fps": round(scene.render.fps / scene.render.fps_base, 4),
            "frame_start": start_f,
            "frame_end": end_f,
            "samples": int(scene.cycles.samples) if scene.render.engine == "CYCLES" else None,
            "use_compositing": bool(scene.render.use_compositing),
            "color_management": _collect_color_management(scene),
            "active_camera": scene.camera.name if scene.camera else None,
        },
        "objects_static": objects_static,
        "lights_static": lights_static,
        "world_static": world_static,
        "fcurve_signatures": fcurve_signatures,
        "scene_custom_props": scene_custom_props,
        "modifiers": modifiers_static,
        "geonodes": geonodes_static,
        "materials": materials_static,
        "compositor": compositor_static,
        "drivers": _collect_all_drivers(bpy_mod),
        "camera_series": camera_series,
        "light_series": light_series,
        "exposure_series": exposure_series,
        "objects_envelope": objects_envelope,
        "custom_metrics": custom_metrics,
        "contract_v2": contract_v2_results,
    }


def _pct_delta(cur: float, ref: float, floor: float = 1e-5) -> float:
    denom = max(abs(ref), floor)
    return ((cur - ref) / denom) * 100.0


def _vec_dist(a: list[float], b: list[float]) -> float:
    return math.sqrt(sum((a[i] - b[i]) ** 2 for i in range(min(len(a), len(b)))))


def diff_snapshots(
    working: dict[str, Any],
    prev: dict[str, Any] | None = None,
    orig: dict[str, Any] | None = None,
    allowed_objects: set[str] | None = None,
    allowed_categories: set[str] | None = None,
    size_tol_pct: float = 3.0,
    pos_tol: float = 0.02,
    motion_flatten_pct: float = 40.0,
    contract: dict[str, Any] | None = None,
    contract_base_dir: Path | None = None,
) -> dict[str, Any]:
    """Compare working snapshot against prev and/or immutable orig baseline; emit Side-Effects Report."""
    allowed_objs = {s.strip().lower() for s in (allowed_objects or set()) if s.strip()}
    allowed_cats: set[str] = set()
    for c in (allowed_categories or set()):
        cl = c.strip().lower()
        if not cl:
            continue
        if cl == "lookdev":
            allowed_cats.update({"lighting", "materials", "compositor"})
        else:
            allowed_cats.add(cl)

    findings: list[dict[str, Any]] = []

    def _is_expected(category: str, obj_name: str | None = None) -> bool:
        cat_l = category.lower()
        if not allowed_objs and not allowed_cats:
            return False
        if allowed_cats and cat_l not in allowed_cats:
            return False
        if allowed_objs:
            if obj_name is None:
                return bool(allowed_cats and cat_l in allowed_cats)
            return obj_name.lower() in allowed_objs
        return cat_l in allowed_cats

    def _add(
        severity: str,
        code: str,
        category: str,
        baseline: str,
        message: str,
        obj: str | None = None,
        details: dict[str, Any] | None = None,
        force_unintended: bool = False,
    ) -> None:
        expected = False if force_unintended else _is_expected(category, obj)
        findings.append({
            "severity": severity,  # CRITICAL, WARNING, INFO
            "code": code,
            "category": category,
            "baseline": baseline,  # absolute, prev, orig, contract
            "object": obj,
            "expected": expected,
            "message": message,
            "details": details or {},
        })

    # 1. Absolute mesh sanity checks on working snapshot
    for obj_name, env in sorted(working.get("objects_envelope", {}).items()):
        if env.get("nan_inf_verts", 0) > 0:
            _add("CRITICAL", "MESH_NAN_INF", "mesh", "absolute",
                 f"{obj_name}: {env['nan_inf_verts']} non-finite (NaN/Inf) vertex coordinates detected",
                 obj=obj_name, details={"nan_inf_verts": env["nan_inf_verts"]}, force_unintended=True)
        # Flag degenerate faces absolutely only when no prev baseline exists (otherwise compare delta vs prev)
        if prev is None and env.get("degenerate_frac_max", 0.0) > 0.25 and env.get("diag_max", 0.0) > 1e-3:
            _add("WARNING", "MESH_DEGENERATE_FACES", "mesh", "absolute",
                 f"{obj_name}: high degenerate face ratio ({env['degenerate_frac_max'] * 100:.2f}%)",
                 obj=obj_name, details={"degenerate_frac_max": env["degenerate_frac_max"]}, force_unintended=True)

    # 2. Pairwise baseline comparison helper (runs against prev AND/OR orig)
    def _compare_against(ref: dict[str, Any], label: str) -> None:
        # Scene globals
        ws, rs = working.get("scene", {}), ref.get("scene", {})
        for key in ("frame_start", "frame_end", "fps", "resolution", "engine", "active_camera", "use_compositing"):
            if ws.get(key) != rs.get(key):
                _add("WARNING", "SCENE_GLOBAL_CHANGED", "scene", label,
                     f"Scene {key} changed vs {label}: {rs.get(key)} -> {ws.get(key)}",
                     details={"key": key, "before": rs.get(key), "after": ws.get(key)})
        wcm, rcm = ws.get("color_management", {}), rs.get("color_management", {})
        for key in ("view_transform", "look", "exposure", "gamma", "use_curve_mapping"):
            if wcm.get(key) != rcm.get(key):
                _add("INFO" if _is_expected("lookdev") or _is_expected("lighting") else "WARNING",
                     "COLOR_MGMT_CHANGED", "lighting", label,
                     f"Color management {key} changed vs {label}: {rcm.get(key)} -> {wcm.get(key)}",
                     details={"key": key, "before": rcm.get(key), "after": wcm.get(key)})

        # Object inventory & visibility
        w_stat = working.get("objects_static", {})
        r_stat = ref.get("objects_static", {})
        for added in sorted(set(w_stat) - set(r_stat)):
            _add("WARNING", "OBJECT_ADDED", "objects", label,
                 f"Object added vs {label}: {added} ({w_stat[added]['type']})", obj=added)
        for removed in sorted(set(r_stat) - set(w_stat)):
            _add("CRITICAL", "OBJECT_REMOVED", "objects", label,
                 f"Object removed vs {label}: {removed} ({r_stat[removed]['type']})", obj=removed)
        for obj_name in sorted(set(w_stat) & set(r_stat)):
            if w_stat[obj_name]["hide_render"] != r_stat[obj_name]["hide_render"]:
                sev_vis = "CRITICAL" if (w_stat[obj_name]["hide_render"] and not r_stat[obj_name]["hide_render"]) else "WARNING"
                _add(sev_vis, "VISIBILITY_CHANGED", "objects", label,
                     f"{obj_name}: hide_render changed vs {label}: {r_stat[obj_name]['hide_render']} -> {w_stat[obj_name]['hide_render']}",
                     obj=obj_name)
            if w_stat[obj_name].get("base_verts") != r_stat[obj_name].get("base_verts"):
                _add("WARNING", "TOPOLOGY_CHANGED", "mesh", label,
                     f"{obj_name}: base vertex count changed vs {label}: {r_stat[obj_name].get('base_verts')} -> {w_stat[obj_name].get('base_verts')}",
                     obj=obj_name)

        # Modifier stacks & GeoNodes inputs
        w_mods, r_mods = working.get("modifiers", {}), ref.get("modifiers", {})
        for obj_name in sorted(set(w_mods) | set(r_mods)):
            wm = w_mods.get(obj_name, [])
            rm = r_mods.get(obj_name, [])
            w_sig = [(m["name"], m["type"], m["show_render"], m.get("node_group")) for m in wm]
            r_sig = [(m["name"], m["type"], m["show_render"], m.get("node_group")) for m in rm]
            if w_sig != r_sig:
                _add("WARNING", "MODIFIER_STACK_CHANGED", "modifiers", label,
                     f"{obj_name}: modifier stack/order/visibility changed vs {label} ({len(rm)} -> {len(wm)} modifiers)",
                     obj=obj_name, details={"before": r_sig, "after": w_sig})
            else:
                # Same stack structure — check GeoNodes input value changes
                for m_w, m_r in zip(wm, rm):
                    in_w = {i["id"]: i.get("value") for i in m_w.get("inputs", [])}
                    in_r = {i["id"]: i.get("value") for i in m_r.get("inputs", [])}
                    diffs = {k: [in_r.get(k), in_w.get(k)] for k in set(in_w) | set(in_r) if in_w.get(k) != in_r.get(k)}
                    if diffs:
                        _add("WARNING", "MODIFIER_INPUTS_CHANGED", "modifiers", label,
                             f"{obj_name}::{m_w['name']}: GeoNodes inputs changed vs {label}: {list(diffs.keys())}",
                             obj=obj_name, details={"modifier": m_w["name"], "diffs": diffs})

        # Object geometric envelope, shape contour, bend, mesh jumps, and authored choreography preservation
        w_env = working.get("objects_envelope", {})
        r_env = ref.get("objects_envelope", {})
        for obj_name in sorted(set(w_env) & set(r_env)):
            we, re_ = w_env[obj_name], r_env[obj_name]
            ref_diag = max(float(re_.get("diag_max", 0.0)), 1e-5)

            # Bounding-box diagonal / size / scale drift
            diag_pct = _pct_delta(float(we["diag_max"]), float(re_["diag_max"]), floor=1e-4)
            axis_pcts = [
                _pct_delta(float(we["size_max"][i]), float(re_["size_max"][i]), floor=max(1e-4, 0.05 * ref_diag))
                for i in range(3)
            ]
            max_axis_pct = max(axis_pcts, key=abs)
            scale_pcts = [
                _pct_delta(float(we["scale_max"][i]), float(re_["scale_max"][i]), floor=1e-4)
                for i in range(3)
            ]
            max_scale_pct = max(scale_pcts, key=abs)

            if abs(diag_pct) > size_tol_pct or abs(max_axis_pct) > size_tol_pct or abs(max_scale_pct) > size_tol_pct:
                sev = "CRITICAL" if (not _is_expected("mesh", obj_name) and max(abs(diag_pct), abs(max_axis_pct), abs(max_scale_pct)) > max(15.0, size_tol_pct * 3)) else "WARNING"
                _add(sev, "OBJECT_SIZE_DRIFT", "mesh", label,
                     f"{obj_name}: size/scale drifted vs {label} (diag {diag_pct:+.1f}%, max-axis {max_axis_pct:+.1f}%, scale {max_scale_pct:+.1f}%)",
                     obj=obj_name,
                     details={
                         "diag_before": re_["diag_max"], "diag_after": we["diag_max"], "diag_pct": _round_num(diag_pct, 2),
                         "size_max_before": re_["size_max"], "size_max_after": we["size_max"],
                         "scale_max_before": re_["scale_max"], "scale_max_after": we["scale_max"],
                     })

            # Centroid drift
            ctr_dist = _vec_dist(we["centroid_mean"], re_["centroid_mean"])
            eff_pos_tol = max(pos_tol, 0.03 * ref_diag)
            if ctr_dist > eff_pos_tol:
                _add("WARNING", "OBJECT_POSITION_DRIFT", "mesh", label,
                     f"{obj_name}: mean centroid shifted by {ctr_dist:.4f} units vs {label} (tol {eff_pos_tol:.4f})",
                     obj=obj_name,
                     details={"before": re_["centroid_mean"], "after": we["centroid_mean"], "distance": _round_num(ctr_dist, 5)})

            # Shape contour anisotropy collapse (catches h3 triangular contour wiped to circular!)
            if "radial_anisotropy_min" in re_ and "radial_anisotropy_min" in we:
                r_a = float(re_["radial_anisotropy_min"])
                w_a = float(we["radial_anisotropy_min"])
                if r_a > 0.015 and w_a < r_a * 0.65:
                    _add("CRITICAL" if not _is_expected("mesh", obj_name) else "WARNING",
                         "SHAPE_CONTOUR_FLATTENED", "mesh", label,
                         f"{obj_name}: cross-section radial anisotropy collapsed vs {label} ({r_a:.4f} -> {w_a:.4f}, {((w_a - r_a) / r_a) * 100:+.1f}%)",
                         obj=obj_name, details={"before": r_a, "after": w_a})

            # Axial bend spike (catches unintended shaft snake bend!)
            if "axis_bend_deg_max" in re_ and "axis_bend_deg_max" in we:
                r_b = float(re_["axis_bend_deg_max"])
                w_b = float(we["axis_bend_deg_max"])
                if w_b - r_b > 6.0:
                    _add("CRITICAL" if (w_b - r_b > 12.0 and not _is_expected("mesh", obj_name)) else "WARNING",
                         "AXIS_BEND_SPIKE", "mesh", label,
                         f"{obj_name}: axial bend spiked vs {label} ({r_b:.1f}° -> {w_b:.1f}°)",
                         obj=obj_name, details={"before_deg": r_b, "after_deg": w_b})

            # Vertex jump / kink spike (catches cavity folds / ring kink explosions)
            if "vert_jump_max" in re_ and "vert_jump_max" in we:
                r_j = float(re_["vert_jump_max"])
                w_j = float(we["vert_jump_max"])
                if w_j > max(0.02, r_j * 2.5):
                    _add("CRITICAL", "MESH_JUMP_SPIKE", "mesh", label,
                         f"{obj_name}: frame-to-frame vertex jump spiked vs {label} ({r_j:.4f} -> {w_j:.4f} units/frame)",
                         obj=obj_name, details={"before": r_j, "after": w_j}, force_unintended=True)
            if "edge_spike_ratio_max" in re_ and "edge_spike_ratio_max" in we:
                r_e = float(re_["edge_spike_ratio_max"])
                w_e = float(we["edge_spike_ratio_max"])
                if w_e > max(2.5, r_e * 2.0):
                    _add("CRITICAL", "MESH_EDGE_KINK_SPIKE", "mesh", label,
                         f"{obj_name}: localized edge-length spike ratio jumped vs {label} ({r_e:.2f}x -> {w_e:.2f}x)",
                         obj=obj_name, details={"before": r_e, "after": w_e}, force_unintended=True)

            # Degenerate face regression relative to baseline
            r_dg = float(re_.get("degenerate_frac_max", 0.0))
            w_dg = float(we.get("degenerate_frac_max", 0.0))
            if w_dg - r_dg > 0.05 and we.get("diag_max", 0.0) > 1e-3:
                _add("WARNING", "MESH_DEGENERATE_INCREASED", "mesh", label,
                     f"{obj_name}: degenerate face ratio increased vs {label} ({r_dg * 100:.2f}% -> {w_dg * 100:.2f}%)",
                     obj=obj_name, details={"before": r_dg, "after": w_dg}, force_unintended=True)

            # Authored choreography window preservation (opening / middle / closing thirds)
            w_wins = we.get("windows", {})
            r_wins = re_.get("windows", {})
            for win_name in ("opening", "middle", "closing"):
                if win_name not in w_wins or win_name not in r_wins:
                    continue
                rw, ww = r_wins[win_name], w_wins[win_name]
                # Check centroid motion flattening
                r_cr = float(rw.get("centroid_range", 0.0))
                w_cr = float(ww.get("centroid_range", 0.0))
                if r_cr > max(0.03, 0.02 * ref_diag) and w_cr < r_cr * (1.0 - motion_flatten_pct / 100.0):
                    _add("CRITICAL" if label == "orig" else "WARNING",
                         "AUTHORED_MOTION_FLATTENED", "animation", label,
                         f"{obj_name}: {win_name} window ({rw['frames'][0]}-{rw['frames'][1]}) centroid motion flattened vs {label} ({r_cr:.4f} -> {w_cr:.4f})",
                         obj=obj_name, details={"window": win_name, "frames": rw["frames"], "before": r_cr, "after": w_cr})
                # Check deformation/expansion range flattening (e.g., closing aperture dilation wiped out!)
                r_dr = float(rw.get("diag_range", 0.0))
                w_dr = float(ww.get("diag_range", 0.0))
                if r_dr > max(0.02, 0.02 * ref_diag) and w_dr < r_dr * (1.0 - motion_flatten_pct / 100.0):
                    _add("CRITICAL" if label == "orig" else "WARNING",
                         "AUTHORED_DEFORM_FLATTENED", "animation", label,
                         f"{obj_name}: {win_name} window ({rw['frames'][0]}-{rw['frames'][1]}) shape/dilation envelope flattened vs {label} (diag_range {r_dr:.4f} -> {w_dr:.4f})",
                         obj=obj_name, details={"window": win_name, "frames": rw["frames"], "before": r_dr, "after": w_dr})
                r_def = float(rw.get("deform_rms_mean", 0.0))
                w_def = float(ww.get("deform_rms_mean", 0.0))
                if r_def > 0.005 and w_def < r_def * (1.0 - motion_flatten_pct / 100.0):
                    _add("CRITICAL" if label == "orig" else "WARNING",
                         "AUTHORED_VERTEX_MOTION_FLATTENED", "animation", label,
                         f"{obj_name}: {win_name} window ({rw['frames'][0]}-{rw['frames'][1]}) vertex deformation flattened vs {label} ({r_def:.5f} -> {w_def:.5f}/frame)",
                         obj=obj_name, details={"window": win_name, "frames": rw["frames"], "before": r_def, "after": w_def})

            # End-of-shot state preservation (catches closing frame aperture/pose erased vs orig!)
            w_last = we.get("last_frame")
            r_last = re_.get("last_frame")
            if w_last and r_last:
                last_diag_pct = _pct_delta(float(w_last["bbox_diag"]), float(r_last["bbox_diag"]), floor=1e-4)
                if abs(last_diag_pct) > max(size_tol_pct * 1.5, 5.0):
                    _add("WARNING", "END_OF_SHOT_DRIFT", "animation", label,
                         f"{obj_name}: end-of-shot frame {w_last['frame']} envelope drifted {last_diag_pct:+.1f}% vs {label}",
                         obj=obj_name, details={"frame": w_last["frame"], "before": r_last["bbox_diag"], "after": w_last["bbox_diag"]})

        # Camera curve drift
        w_cam = working.get("camera_series", [])
        r_cam = ref.get("camera_series", [])
        if w_cam and r_cam:
            w_by_f = {c["frame"]: c for c in w_cam}
            r_by_f = {c["frame"]: c for c in r_cam}
            common_f = sorted(set(w_by_f) & set(r_by_f))
            max_cam_pos = 0.0
            max_cam_rot = 0.0
            lens_changed = False
            dof_changed = False
            for f in common_f:
                wc, rc = w_by_f[f], r_by_f[f]
                max_cam_pos = max(max_cam_pos, _vec_dist(wc["location"], rc["location"]))
                max_cam_rot = max(max_cam_rot, max(abs(wc["rotation_deg"][i] - rc["rotation_deg"][i]) for i in range(3)))
                if abs(wc["lens"] - rc["lens"]) > 0.05:
                    lens_changed = True
                if wc["use_dof"] != rc["use_dof"] or abs(wc["aperture_fstop"] - rc["aperture_fstop"]) > 0.05:
                    dof_changed = True
            if max_cam_pos > pos_tol or max_cam_rot > 0.5 or lens_changed or dof_changed:
                _add("WARNING", "CAMERA_DRIFT", "camera", label,
                     f"Camera changed vs {label} (max pos Δ={max_cam_pos:.4f}, max rot Δ={max_cam_rot:.2f}°, lens_changed={lens_changed}, dof_changed={dof_changed})",
                     obj=w_cam[0]["name"],
                     details={"max_pos_delta": _round_num(max_cam_pos, 5), "max_rot_deg": _round_num(max_cam_rot, 3), "lens_changed": lens_changed, "dof_changed": dof_changed})

        # Lights & exposure curves
        w_lts, r_lts = working.get("light_series", {}), ref.get("light_series", {})
        for lname in sorted(set(w_lts) | set(r_lts)):
            if lname not in r_lts:
                _add("WARNING", "LIGHT_ADDED", "lighting", label, f"Light added vs {label}: {lname}", obj=lname)
            elif lname not in w_lts:
                _add("WARNING", "LIGHT_REMOVED", "lighting", label, f"Light removed vs {label}: {lname}", obj=lname)
            else:
                we_max = max(x["energy"] for x in w_lts[lname])
                re_max = max(x["energy"] for x in r_lts[lname])
                we_min = min(x["energy"] for x in w_lts[lname])
                re_min = min(x["energy"] for x in r_lts[lname])
                e_pct = max(abs(_pct_delta(we_max, re_max, floor=0.1)), abs(_pct_delta(we_min, re_min, floor=0.1)))
                col_diff = max(
                    _vec_dist(a["color"], b["color"])
                    for a, b in zip(w_lts[lname], r_lts[lname])
                ) if len(w_lts[lname]) == len(r_lts[lname]) else 0.0
                if e_pct > size_tol_pct or col_diff > 0.01:
                    _add("WARNING", "LIGHT_CURVE_CHANGED", "lighting", label,
                         f"Light {lname} changed vs {label}: energy [{re_min:.2f}..{re_max:.2f}] -> [{we_min:.2f}..{we_max:.2f}] (color Δ={col_diff:.3f})",
                         obj=lname, details={"before_energy": [re_min, re_max], "after_energy": [we_min, we_max], "color_delta": _round_num(col_diff, 4)})

        # Material socket changes
        w_mats, r_mats = working.get("materials", {}), ref.get("materials", {})
        for mname in sorted(set(w_mats) | set(r_mats)):
            if mname not in r_mats:
                _add("INFO", "MATERIAL_ADDED", "materials", label, f"Material added vs {label}: {mname}")
                continue
            if mname not in w_mats:
                _add("WARNING", "MATERIAL_REMOVED", "materials", label, f"Material removed vs {label}: {mname}")
                continue
            wn = {n["name"]: n for n in w_mats[mname].get("key_nodes", [])}
            rn = {n["name"]: n for n in r_mats[mname].get("key_nodes", [])}
            # Backwards-compat when comparing v3 snapshot against legacy v2 orig-snap.json (fewer node types)
            same_schema = (working.get("schema") == ref.get("schema"))
            r_types = {n.get("type") for n in rn.values()} if not same_schema else None
            sock_diffs = []
            for nname in sorted(set(wn) | set(rn)):
                if nname not in rn:
                    if r_types is not None and wn[nname].get("type") not in r_types:
                        continue
                    sock_diffs.append(f"node:{nname}")
                    continue
                if nname not in wn:
                    sock_diffs.append(f"node:{nname}")
                    continue
                wi, ri = wn[nname].get("inputs", {}), rn[nname].get("inputs", {})
                for sk in sorted(set(wi) | set(ri)):
                    if wi.get(sk) != ri.get(sk):
                        sock_diffs.append(f"{nname}.{sk}: {ri.get(sk)} -> {wi.get(sk)}")
            if sock_diffs:
                _add("WARNING", "MATERIAL_CHANGED", "materials", label,
                     f"Material {mname} changed vs {label} ({len(sock_diffs)} socket/node changes)",
                     details={"material": mname, "changes": sock_diffs[:15]})

        # Compositor changes
        if working.get("compositor") != ref.get("compositor"):
            _add("WARNING", "COMPOSITOR_CHANGED", "compositor", label,
                 f"Compositor node graph/parameters changed vs {label}")

    if prev is not None:
        _compare_against(prev, "prev")
    if orig is not None:
        _compare_against(orig, "orig")

    # 3. Custom numeric contract invariant checks
    contract_results: list[dict[str, Any]] = []
    if contract:
        w_cm = working.get("custom_metrics", {})
        p_cm = prev.get("custom_metrics", {}) if prev else {}
        o_cm = orig.get("custom_metrics", {}) if orig else {}
        for spec in contract.get("metrics", []):
            name = spec.get("name")
            if not name:
                continue
            measured = w_cm.get(name, {})
            if "error" in measured or "value" not in measured:
                err = measured.get("error", "Metric missing from snapshot")
                contract_results.append({"name": name, "passed": False, "error": err})
                _add("CRITICAL", "CONTRACT_METRIC_ERROR", "contract", "contract",
                     f"Contract metric {name!r} failed to evaluate: {err}", force_unintended=True)
                continue
            val = float(measured["value"])
            reasons: list[str] = []
            if "min" in spec and val < float(spec["min"]):
                reasons.append(f"{val} < min {spec['min']}")
            if "max" in spec and val > float(spec["max"]):
                reasons.append(f"{val} > max {spec['max']}")
            if "eq" in spec:
                tol = float(spec.get("tol", 1e-6))
                if abs(val - float(spec["eq"])) > tol:
                    reasons.append(f"|{val} - {spec['eq']}| > tol {tol}")
            if "max_delta_from_prev" in spec:
                if name not in p_cm or "value" not in p_cm[name]:
                    reasons.append("missing prev baseline metric for max_delta_from_prev")
                else:
                    delta = abs(val - float(p_cm[name]["value"]))
                    if delta > float(spec["max_delta_from_prev"]):
                        reasons.append(f"Δprev {delta:.5f} > {spec['max_delta_from_prev']}")
            if "max_delta_from_orig" in spec:
                if name not in o_cm or "value" not in o_cm[name]:
                    reasons.append("missing orig baseline metric for max_delta_from_orig")
                else:
                    delta = abs(val - float(o_cm[name]["value"]))
                    if delta > float(spec["max_delta_from_orig"]):
                        reasons.append(f"Δorig {delta:.5f} > {spec['max_delta_from_orig']}")
            passed = not reasons
            contract_results.append({"name": name, "tier": "hard", "value": val, "passed": passed, "reasons": reasons})
            if not passed:
                _add("CRITICAL", "CONTRACT_INVARIANT_FAILED", "contract", "contract",
                     f"Invariant {name!r} FAILED: {'; '.join(reasons)}",
                     details={"value": val, "spec": spec}, force_unintended=True)

        # 3b. Two-tier v2 contract rules: hard_user_rules (non-waivable!) vs soft_assumptions (advisory!)
        w_v2 = working.get("contract_v2", {})
        for tier, sev, force_block in (("hard_user_rules", "CRITICAL", True), ("soft_assumptions", "ADVISORY", False)):
            for rule in contract.get(tier, []):
                rid = rule.get("id") or rule.get("name")
                if not rid:
                    continue
                if tier == "hard_user_rules" and not str(rule.get("user_ref", "")).strip():
                    _add("WARNING", "CONTRACT_MISSING_USER_REF", "contract", "contract",
                         f"Hard rule {rid!r} is missing verbatim `user_ref` (do not promote agent assumptions to hard)",
                         force_unintended=True)
                if rule.get("type") in ("color_id_coverage", "json_metric", "csv"):
                    ev = contract_v2.evaluate_pure_python_rule(rule, base_dir=contract_base_dir)
                else:
                    ev = w_v2.get(tier, {}).get(rid)
                    if ev is None:
                        ev = {"passed": False, "error": "Observer skipped / not evaluated in Blender snapshot"}
                    elif ev.get("_rule_hash") != contract_v2.rule_spec_hash(rule):
                        ev = {"passed": False, "error": "Cached contract_v2 result is unhashed or stale (rule parameters/thresholds changed since snapshot)"}
                passed = bool(ev.get("passed", False))
                reasons_v2 = list(ev.get("reasons", []))
                if ev.get("error"):
                    reasons_v2.append(str(ev["error"]))
                contract_results.append({
                    "name": rid,
                    "tier": "hard_user" if tier == "hard_user_rules" else "soft_assumption",
                    "user_ref": rule.get("user_ref"),
                    "passed": passed,
                    "reasons": reasons_v2,
                    "details": ev,
                })
                if not passed:
                    code = "HARD_USER_RULE_FAILED" if tier == "hard_user_rules" else "SOFT_ASSUMPTION_FLEXED"
                    prefix = f"Hard user rule {rid!r} FAILED" if tier == "hard_user_rules" else f"Soft assumption {rid!r} flexed"
                    _add(sev, code, "contract", "contract",
                         f"{prefix}: {'; '.join(reasons_v2) or 'failed'}",
                         details={"rule": rule, "evaluation": ev},
                         force_unintended=force_block)

    critical_unintended = [f for f in findings if f["severity"] == "CRITICAL" and not f["expected"]]
    advisory_notes = [f for f in findings if f["severity"] == "ADVISORY"]
    warning_unintended = [f for f in findings if f["severity"] == "WARNING" and not f["expected"]]
    expected_changes = [f for f in findings if f["expected"]]

    hard_contract_items = [r for r in contract_results if r.get("tier") != "soft_assumption"]
    return {
        "schema": "blender-diff-audit/v2",
        "working_file": working.get("file", {}),
        "prev_file": prev.get("file", {}) if prev else None,
        "orig_file": orig.get("file", {}) if orig else None,
        "sampled_frames": working.get("sampled_frames", []),
        "allowed_objects": sorted(allowed_objs),
        "allowed_categories": sorted(allowed_cats),
        "summary": {
            "passed": len(critical_unintended) == 0,
            "critical_unintended": len(critical_unintended),
            "advisory_flexed": len(advisory_notes),
            "warning_unintended": len(warning_unintended),
            "expected_changes": len(expected_changes),
            "total_findings": len(findings),
            "contract_passed": all(r["passed"] for r in hard_contract_items) if hard_contract_items else None,
        },
        "contract_results": contract_results,
        "findings": findings,
    }


def format_diff_markdown(report: dict[str, Any]) -> str:
    """Render concise human-readable Side-Effects & Diff Report."""
    s = report["summary"]
    status = "PASS (no critical unintended drift)" if s["passed"] else f"FAIL ({s['critical_unintended']} critical unintended regression(s))"
    lines = [
        "# Side-Effects & Diff Report",
        f"- **Status:** {status}",
        f"- **Working:** `{report.get('working_file', {}).get('path', '')}`",
    ]
    if report.get("prev_file"):
        lines.append(f"- **Prev:** `{report['prev_file'].get('path', '')}`")
    if report.get("orig_file"):
        lines.append(f"- **Orig baseline:** `{report['orig_file'].get('path', '')}`")
    lines.append(f"- **Sampled frames:** `{report.get('sampled_frames', [])}`")
    if report.get("allowed_objects") or report.get("allowed_categories"):
        lines.append(f"- **Declared edit scope:** objects={report.get('allowed_objects')}, categories={report.get('allowed_categories')}")
    lines.append(
        f"- **Counts:** critical_unintended={s['critical_unintended']}, warning_unintended={s['warning_unintended']}, expected={s['expected_changes']}"
    )

    findings = report.get("findings", [])
    crit = [f for f in findings if f["severity"] == "CRITICAL" and not f["expected"]]
    adv = [f for f in findings if f["severity"] == "ADVISORY"]
    warn = [f for f in findings if f["severity"] == "WARNING" and not f["expected"]]
    exp = [f for f in findings if f["expected"]]

    # Separate this-pass regressions (absolute/contract/prev) from cumulative orig baseline drift
    crit_pass = [f for f in crit if f["baseline"] != "orig"]
    crit_orig = [f for f in crit if f["baseline"] == "orig"]
    warn_pass = [f for f in warn if f["baseline"] != "orig"]
    warn_orig = [f for f in warn if f["baseline"] == "orig"]

    if crit_pass:
        lines.append("\n## Blocking Failures (Hard User Rules & Unintended Critical Drift)")
        for f in crit_pass:
            lines.append(f"- **[{f['code']}]** ({f['baseline']}) {f['message']}")
    if crit_orig:
        lines.append("\n## Critical Cumulative Drift vs Immutable Orig Baseline")
        for f in crit_orig:
            lines.append(f"- **[{f['code']}]** (orig) {f['message']}")
    if adv:
        lines.append("\n## Soft Assumptions (Advisory — Flex Permitted With Note)")
        for f in adv:
            lines.append(f"- **[{f['code']}]** {f['message']}")
    if warn_pass:
        lines.append("\n## Unintended Side-Effects (This Pass vs Prev)")
        for f in warn_pass[:30]:
            lines.append(f"- **[{f['code']}]** ({f['baseline']}) {f['message']}")
        if len(warn_pass) > 30:
            lines.append(f"- _...and {len(warn_pass) - 30} more pass warnings (see JSON report)_")
    if warn_orig:
        lines.append("\n## Cumulative Side-Effects vs Orig Baseline")
        for f in warn_orig[:25]:
            lines.append(f"- **[{f['code']}]** (orig) {f['message']}")
        if len(warn_orig) > 25:
            lines.append(f"- _...and {len(warn_orig) - 25} more orig warnings (see JSON report)_")
    if report.get("contract_results"):
        lines.append("\n## Custom Contract Invariants")
        for r in report["contract_results"]:
            tag = "PASS" if r["passed"] else "FAIL"
            detail = f" ({'; '.join(r.get('reasons', []))})" if not r["passed"] else ""
            lines.append(f"- **{tag}** `{r['name']}` = `{r.get('value', r.get('error'))}`{detail}")
    if exp:
        lines.append("\n## Expected Changes (Inside Declared Scope)")
        for f in exp[:25]:
            lines.append(f"- [{f['code']}] ({f['baseline']}) {f['message']}")
        if len(exp) > 25:
            lines.append(f"- _...and {len(exp) - 25} more expected changes_")
    if not crit and not warn and not exp:
        lines.append("\nNo structural, geometric, animation, lighting, or material drift detected.")
    return "\n".join(lines) + "\n"


def _values_equal_tol(a: Any, b: Any, tol: float) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        fa, fb = float(a), float(b)
        if math.isnan(fa) or math.isnan(fb):
            return False
        if math.isinf(fa) or math.isinf(fb):
            return fa == fb
        return abs(fa - fb) <= tol
    if type(a) is not type(b):
        return False
    if isinstance(a, list):
        return len(a) == len(b) and all(_values_equal_tol(x, y, tol) for x, y in zip(a, b))
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_values_equal_tol(a[k], b[k], tol) for k in a)
    return a == b


def _diff_recursive(a: Any, b: Any, tol: float, prefix: str = "", out: list[str] | None = None, limit: int = 200) -> list[str]:
    if out is None:
        out = []
    if len(out) >= limit:
        return out
    if isinstance(a, bool) or isinstance(b, bool):
        if type(a) is not type(b) or a != b:
            out.append(f"~ {prefix}: {a!r} -> {b!r}")
        return out
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        fa, fb = float(a), float(b)
        if math.isnan(fa) or math.isnan(fb):
            out.append(f"~ {prefix}: NaN detected ({a!r} -> {b!r})")
        elif (math.isinf(fa) or math.isinf(fb)) and fa != fb:
            out.append(f"~ {prefix}: {a!r} -> {b!r}")
        elif abs(fa - fb) > tol:
            out.append(f"~ {prefix}: {a!r} -> {b!r}")
        return out
    if type(a) is not type(b):
        out.append(f"~ {prefix}: {a!r} -> {b!r}")
        return out
    if isinstance(a, dict):
        for k in sorted(set(a.keys()) | set(b.keys())):
            if len(out) >= limit:
                break
            p = f"{prefix}.{k}" if prefix else str(k)
            if k not in a:
                out.append(f"+ {p}: {b[k]!r}")
            elif k not in b:
                out.append(f"- {p}: {a[k]!r}")
            else:
                _diff_recursive(a[k], b[k], tol, p, out, limit)
    elif isinstance(a, list):
        if len(a) != len(b):
            out.append(f"~ {prefix}: len {len(a)} -> {len(b)}")
        else:
            for i, (x, y) in enumerate(zip(a, b)):
                if len(out) >= limit:
                    break
                _diff_recursive(x, y, tol, f"{prefix}[{i}]", out, limit)
    elif a != b:
        out.append(f"~ {prefix}: {a!r} -> {b!r}")
    return out


def diff_parity(snap_full: dict[str, Any], snap_patched: dict[str, Any], float_tol: float = 1e-4) -> dict[str, Any]:
    """Verify full-build vs fast-patch structural, graph, F-curve, vertex-digest, & numeric parity."""
    diffs: list[str] = []
    if (not snap_full.get("objects_static")) or (not snap_patched.get("objects_static")):
        diffs.append("INVALID_EMPTY_SNAPSHOT: one or both snapshots contain zero objects")
    for req_sec in ("scene", "objects_static", "objects_envelope", "materials"):
        if (req_sec not in snap_full) or (req_sec not in snap_patched):
            diffs.append(f"INCOMPLETE_SNAPSHOT: missing required section {req_sec!r}")
    sections = (
        "scene",
        "scene_custom_props",
        "world_static",
        "objects_static",
        "lights_static",
        "modifiers",
        "geonodes",
        "materials",
        "compositor",
        "drivers",
        "fcurve_signatures",
        "camera_series",
        "light_series",
        "exposure_series",
    )
    for sec in sections:
        _diff_recursive(snap_full.get(sec), snap_patched.get(sec), float_tol, prefix=sec, out=diffs, limit=200)
    # Check full per-frame samples (reading exact keys emitted by collect_snapshot!)
    def _env_view(snap: dict[str, Any]) -> dict[str, Any]:
        out_e: dict[str, Any] = {}
        for k, v in (snap.get("objects_envelope") or {}).items():
            samples_v = []
            for s in v.get("samples", []):
                m = s.get("mesh") or {}
                samples_v.append({
                    "frame": s.get("frame"),
                    "diag": s.get("diag") if "diag" in s else s.get("bbox_diag"),
                    "size": s.get("size") if "size" in s else s.get("bbox_size"),
                    "center": s.get("center") if "center" in s else s.get("bbox_center"),
                    "scale": s.get("scale"),
                    "verts_sha1": s.get("verts_sha1") if s.get("verts_sha1") is not None else m.get("verts_sha1"),
                    "topo_sha1": s.get("topo_sha1") if s.get("topo_sha1") is not None else m.get("topo_sha1"),
                    "mat_idx_sha1": s.get("mat_idx_sha1") if s.get("mat_idx_sha1") is not None else m.get("mat_idx_sha1"),
                    "eval_materials": s.get("eval_materials") if s.get("eval_materials") is not None else m.get("eval_materials"),
                })
            out_e[k] = {
                "diag_max": v.get("diag_max"),
                "centroid_mean": v.get("centroid_mean"),
                "size_max": v.get("size_max"),
                "samples": samples_v,
            }
        return out_e

    _diff_recursive(_env_view(snap_full), _env_view(snap_patched), max(float_tol, 1e-3), prefix="objects_envelope", out=diffs, limit=200)
    return {
        "schema": "blender-parity-audit/v2",
        "mode": "diff-parity",
        "passed": len(diffs) == 0,
        "float_tol": float_tol,
        "diff_count": len(diffs),
        "full_file": snap_full.get("file", {}),
        "patched_file": snap_patched.get("file", {}),
        "diffs": diffs,
    }


def compute_dirty_scope(prev_snap: dict[str, Any], cur_snap: dict[str, Any], float_tol: float = 1e-4) -> dict[str, Any]:
    """Conservatively derive which objects/global scopes changed between two snapshots."""
    global_reasons: list[str] = []
    for sec in ("scene", "world_static", "lights_static", "light_series", "exposure_series", "camera_series", "compositor"):
        if not _values_equal_tol(prev_snap.get(sec), cur_snap.get(sec), float_tol):
            global_reasons.append(sec)
    changed_mats: list[str] = []
    pm, cm = prev_snap.get("materials", {}), cur_snap.get("materials", {})
    for mn in sorted(set(pm) | set(cm)):
        if not _values_equal_tol(pm.get(mn), cm.get(mn), float_tol):
            changed_mats.append(mn)

    changed_objs: set[str] = set()
    po, co = prev_snap.get("objects_static", {}), cur_snap.get("objects_static", {})
    pmo, cmo = prev_snap.get("modifiers", {}), cur_snap.get("modifiers", {})
    pe, ce = prev_snap.get("objects_envelope", {}), cur_snap.get("objects_envelope", {})
    for on in sorted(set(po) | set(co)):
        if not _values_equal_tol(po.get(on), co.get(on), float_tol) or not _values_equal_tol(pmo.get(on), cmo.get(on), float_tol):
            changed_objs.add(on)
        elif not _values_equal_tol(pe.get(on), ce.get(on), max(float_tol, 1e-3)):
            changed_objs.add(on)
        elif any(m in changed_mats for m in (co.get(on, {}).get("materials") or [])):
            changed_objs.add(on)
    return {
        "all_frames_dirty": bool(global_reasons),
        "global_reasons": global_reasons,
        "changed_materials": changed_mats,
        "changed_objects": sorted(changed_objs),
    }
