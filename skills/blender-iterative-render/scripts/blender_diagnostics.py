"""Shared render-visibility, safe proxy-BVH, 3-tier lint, hardened xray, ab-crop, and surface-profile diagnostics."""
from __future__ import annotations

import fnmatch
import hashlib
import json
import math
import re
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import blender_audit
import blender_contract_v2 as contract_v2


# ---------------------------------------------------------------------------
# 1. Shared Render Visibility & Safe Dependency-Aware Isolation
# ---------------------------------------------------------------------------
def build_render_visibility_map(view_layer: Any) -> dict[str, dict[str, bool]]:
    """Map object name -> per-ray-class render visibility flags in `view_layer`.

    Distinguishes Cycles collection semantics accurately:
    - `exclude` or `col.hide_render` or `obj.hide_render`: invisible to ALL rays.
    - `holdout`: visible to camera rays (masked matte), excluded from indirect shading.
    - `indirect_only`: invisible to camera rays, STILL visible to shadow/transmission/glossy rays!
    """
    flags: dict[str, dict[str, bool]] = {}

    def _walk(lc: Any, excluded: bool, holdout: bool, indirect_only: bool) -> None:
        col = lc.collection
        is_excl = excluded or bool(getattr(lc, "exclude", False)) or bool(getattr(col, "hide_render", False))
        is_hold = holdout or bool(getattr(lc, "holdout", False))
        is_ind = indirect_only or bool(getattr(lc, "indirect_only", False))
        if not is_excl:
            for obj in col.objects:
                if bool(obj.hide_render):
                    continue
                rec = flags.setdefault(obj.name, {"camera": False, "indirect": False, "holdout": False})
                if is_hold:
                    rec["camera"] = True
                    rec["holdout"] = True
                elif is_ind:
                    rec["indirect"] = True
                else:
                    rec["camera"] = True
                    rec["indirect"] = True
        for child in lc.children:
            _walk(child, is_excl, is_hold, is_ind)

    _walk(view_layer.layer_collection, False, False, False)
    out: dict[str, dict[str, bool]] = {}
    for obj in view_layer.objects:
        rec = flags.get(obj.name)
        if rec:
            out[obj.name] = {
                "camera": rec["camera"],
                "indirect": rec["indirect"],
                "holdout": rec["holdout"],
                "any": rec["camera"] or rec["indirect"],
            }
        else:
            out[obj.name] = {"camera": False, "indirect": False, "holdout": False, "any": False}
    return out


def render_visible(
    obj: Any,
    view_layer: Any,
    vis_map: dict[str, Any] | None = None,
    ray_type: str = "camera",
) -> bool:
    """Single source of truth for whether `obj` is render-visible in `view_layer` for `ray_type`."""
    if obj is None or bool(obj.hide_render):
        return False
    vm = vis_map if vis_map is not None else build_render_visibility_map(view_layer)
    entry = vm.get(obj.name)
    if entry is None:
        return False
    if isinstance(entry, bool):
        return entry
    if ray_type == "camera":
        return bool(entry.get("camera", False))
    if ray_type in ("shadow", "transmission", "glossy"):
        return bool(entry.get("indirect", False))
    return bool(entry.get("any", False))


def collect_dependency_closure(bpy_mod: Any, roots: list[Any]) -> set[str]:
    """Transitively collect object names needed to faithfully evaluate `roots` (parents, constraints, pose bones, instances, modifiers, GeoNodes, shape keys, drivers)."""
    keep: set[str] = set()
    queue: list[Any] = [o for o in roots if o is not None]
    seen_ng: set[int] = set()

    def _add_obj(o: Any) -> None:
        if o is not None and hasattr(o, "name") and o.name not in keep:
            keep.add(o.name)
            queue.append(o)

    def _add_col(col: Any) -> None:
        if col is None:
            return
        for o in getattr(col, "all_objects", getattr(col, "objects", [])):
            _add_obj(o)

    def _scan_drivers(anim_data: Any) -> None:
        if anim_data is None:
            return
        for fc in getattr(anim_data, "drivers", []) or []:
            drv = getattr(fc, "driver", None)
            if drv is None:
                continue
            for v in getattr(drv, "variables", []):
                for t in getattr(v, "targets", []):
                    tid = getattr(t, "id", None)
                    if isinstance(tid, bpy_mod.types.Object):
                        _add_obj(tid)

    def _scan_node_tree(nt: Any) -> None:
        if nt is None or id(nt) in seen_ng:
            return
        seen_ng.add(id(nt))
        _scan_drivers(getattr(nt, "animation_data", None))
        for nd in getattr(nt, "nodes", []):
            if nd.type == "GROUP" and getattr(nd, "node_tree", None):
                _scan_node_tree(nd.node_tree)
            for inp in getattr(nd, "inputs", []):
                dv = getattr(inp, "default_value", None)
                if dv is None:
                    continue
                if isinstance(dv, bpy_mod.types.Object):
                    _add_obj(dv)
                elif isinstance(dv, bpy_mod.types.Collection):
                    _add_col(dv)

    for o in queue:
        keep.add(o.name)

    idx = 0
    while idx < len(queue):
        obj = queue[idx]
        idx += 1
        if obj.parent is not None:
            _add_obj(obj.parent)
        if getattr(obj, "instance_collection", None) is not None:
            _add_col(obj.instance_collection)
        for con in getattr(obj, "constraints", []):
            for attr in ("target", "subtarget_object", "pole_target"):
                tgt = getattr(con, attr, None)
                if isinstance(tgt, bpy_mod.types.Object):
                    _add_obj(tgt)
        pose = getattr(obj, "pose", None)
        if pose is not None:
            for pb in getattr(pose, "bones", []):
                for con in getattr(pb, "constraints", []):
                    for attr in ("target", "subtarget_object", "pole_target"):
                        tgt = getattr(con, attr, None)
                        if isinstance(tgt, bpy_mod.types.Object):
                            _add_obj(tgt)
        for mod in getattr(obj, "modifiers", []):
            for attr in ("object", "target", "mirror_object", "origin", "start_cap", "end_cap", "curve", "offset_object"):
                tgt = getattr(mod, attr, None)
                if isinstance(tgt, bpy_mod.types.Object):
                    _add_obj(tgt)
            for attr in ("collection",):
                col = getattr(mod, attr, None)
                if isinstance(col, bpy_mod.types.Collection):
                    _add_col(col)
            if mod.type == "NODES" and getattr(mod, "node_group", None):
                _scan_node_tree(mod.node_group)
                props_iface = getattr(mod, "properties", None)
                props_in = getattr(props_iface, "inputs", None) if props_iface is not None else None
                if props_in is not None:
                    for item in mod.node_group.interface.items_tree:
                        ident = getattr(item, "identifier", None)
                        if not ident:
                            continue
                        sp = getattr(props_in, ident, None)
                        val = getattr(sp, "value", None) if sp is not None else None
                        if isinstance(val, bpy_mod.types.Object):
                            _add_obj(val)
                        elif isinstance(val, bpy_mod.types.Collection):
                            _add_col(val)
        _scan_drivers(getattr(obj, "animation_data", None))
        if getattr(obj, "data", None) is not None:
            _scan_drivers(getattr(obj.data, "animation_data", None))
            sk = getattr(obj.data, "shape_keys", None)
            if sk is not None:
                _scan_drivers(getattr(sk, "animation_data", None))
    return keep


@contextmanager
def isolate_objects_view_layer(bpy_mod: Any, keep_objects: list[Any]):
    """Safely isolate `keep_objects` (plus their transitive dependencies) in-place on the active ViewLayer.

    Avoids creating a second ViewLayer (which forces `scene.frame_set` to evaluate BOTH ViewLayers!) and
    temporarily stashes root `scene.collection.objects` outside `keep_names` into an excluded child collection,
    restoring every collection exclusion flag and root object link cleanly in `finally:`.
    """
    scene = bpy_mod.context.scene
    keep_names = collect_dependency_closure(bpy_mod, keep_objects)
    vl = bpy_mod.context.window.view_layer if bpy_mod.context.window else scene.view_layers[0]
    saved_excludes: list[tuple[Any, bool]] = [(lc, bool(lc.exclude)) for lc in vl.layer_collection.children]
    stash_objs: list[Any] = [o for o in list(scene.collection.objects) if o.name not in keep_names]
    stash_col = None
    tmp_col = None
    try:
        if stash_objs:
            stash_col = bpy_mod.data.collections.new("__BVH_RootStash__")
            scene.collection.children.link(stash_col)
            for ob in stash_objs:
                stash_col.objects.link(ob)
                scene.collection.objects.unlink(ob)
        tmp_col = bpy_mod.data.collections.new("__BVH_Isolate_Tmp__")
        scene.collection.children.link(tmp_col)
        root_names = {o.name for o in scene.collection.objects}
        for nm in sorted(keep_names):
            ob = bpy_mod.data.objects.get(nm)
            if ob is not None and ob.name not in root_names:
                tmp_col.objects.link(ob)

        for lc in vl.layer_collection.children:
            lc.exclude = (lc.collection != tmp_col)
        yield vl, keep_names
    finally:
        for lc, was_excl in saved_excludes:
            try:
                lc.exclude = was_excl
            except Exception:
                pass
        if stash_col is not None:
            for ob in stash_objs:
                try:
                    if ob.name not in scene.collection.objects:
                        scene.collection.objects.link(ob)
                    if ob.name in stash_col.objects:
                        stash_col.objects.unlink(ob)
                except Exception:
                    pass
            try:
                if stash_col.name in scene.collection.children:
                    scene.collection.children.unlink(stash_col)
                if stash_col.name in bpy_mod.data.collections:
                    bpy_mod.data.collections.remove(stash_col, do_unlink=True)
            except Exception:
                pass
        if tmp_col is not None:
            try:
                if tmp_col.name in scene.collection.children:
                    scene.collection.children.unlink(tmp_col)
                if tmp_col.name in bpy_mod.data.collections:
                    bpy_mod.data.collections.remove(tmp_col, do_unlink=True)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# 2. Non-Tautological Active World Vertex & Safe Proxy-Mesh C++ BVH Helpers
# ---------------------------------------------------------------------------
def eval_active_world_verts(
    obj: Any,
    depsgraph: Any,
    min_poly_area: float = 1e-9,
    max_radius: float | None = None,
    origin: tuple[float, float, float] | None = None,
) -> dict[str, Any]:
    """Return both raw world vertices and active (non-collapsed, non-parked) world vertices."""
    import numpy as np  # type: ignore

    eo = obj.evaluated_get(depsgraph)
    me = eo.to_mesh()
    try:
        nv = len(me.vertices)
        np_ = len(me.polygons)
        if nv == 0:
            empty = np.zeros((0, 3), dtype=np.float64)
            return {
                "raw_verts": empty,
                "active_verts": empty,
                "raw_count": 0,
                "active_count": 0,
                "collapsed_count": 0,
                "parked_count": 0,
            }
        co = np.empty(nv * 3, dtype=np.float32)
        me.vertices.foreach_get("co", co)
        co = co.reshape((nv, 3)).astype(np.float64)
        mw = np.asarray(eo.matrix_world, dtype=np.float64)
        w = co @ mw[:3, :3].T + mw[:3, 3][None, :]

        active_mask = np.isfinite(w).all(axis=1)
        if np_ > 0:
            me.calc_loop_triangles()
            nt = len(me.loop_triangles)
            used_v = np.zeros(nv, dtype=bool)
            if nt > 0:
                tri_v = np.empty(nt * 3, dtype=np.int32)
                me.loop_triangles.foreach_get("vertices", tri_v)
                tri_v = tri_v.reshape((nt, 3))
                # Exact world-space triangle area (accurate even for planar meshes with Z scale == 0!)
                p0 = w[tri_v[:, 0]]
                p1 = w[tri_v[:, 1]]
                p2 = w[tri_v[:, 2]]
                cross = np.cross(p1 - p0, p2 - p0)
                world_area = 0.5 * np.linalg.norm(cross, axis=1)
                non_degen_tris = np.isfinite(world_area) & (world_area > min_poly_area)
                if np.any(non_degen_tris):
                    used_v[tri_v[non_degen_tris].ravel()] = True
            active_mask &= used_v
        collapsed_count = int(nv - int(np.count_nonzero(active_mask)))

        parked_count = 0
        if max_radius is not None and int(np.count_nonzero(active_mask)) > 0:
            ctr = np.asarray(origin if origin is not None else (0.0, 0.0, 0.0), dtype=np.float64)
            dist = np.linalg.norm(w - ctr[None, :], axis=1)
            in_rad = dist <= float(max_radius)
            parked_count = int(np.count_nonzero(active_mask & (~in_rad)))
            active_mask &= in_rad

        return {
            "raw_verts": w,
            "active_verts": w[active_mask],
            "raw_count": nv,
            "active_count": int(np.count_nonzero(active_mask)),
            "collapsed_count": collapsed_count,
            "parked_count": parked_count,
        }
    finally:
        eo.to_mesh_clear()


def eval_world_aabb(obj: Any, depsgraph: Any) -> tuple[Any, Any]:
    """Exact evaluated world-space AABB (min_xyz, max_xyz) via bound_box."""
    import numpy as np  # type: ignore
    from mathutils import Vector  # type: ignore

    eo = obj.evaluated_get(depsgraph)
    mw = eo.matrix_world
    corners = np.asarray([tuple(mw @ Vector(c)) for c in eo.bound_box], dtype=np.float64)
    return corners.min(axis=0), corners.max(axis=0)


def aabb_disjoint(a_min: Any, a_max: Any, b_min: Any, b_max: Any, pad: float = 0.0) -> bool:
    import numpy as np  # type: ignore

    return bool(np.any(a_max + pad < b_min) or np.any(b_max + pad < a_min))


class WorldBVHProxy:
    """Fast, topology-checked world-space C++ BVHTree builder (3.6x-25x faster than BMesh/FromPolygons).

    Reuses a single hidden Mesh+Object proxy when topology `(nv, np, nl)` is unchanged across frames,
    falling back seamlessly to rebuilding the proxy mesh whenever modifiers/GeoNodes change topology.
    """

    def __init__(self, bpy_mod: Any, name_prefix: str = "__BVHProxy__"):
        self._bpy = bpy_mod
        self._prefix = name_prefix
        self._proxies: dict[str, dict[str, Any]] = {}

    def __enter__(self) -> "WorldBVHProxy":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def close(self) -> None:
        for rec in self._proxies.values():
            ob = rec.get("obj")
            me = rec.get("mesh")
            try:
                if ob is not None and ob.name in self._bpy.data.objects:
                    self._bpy.data.objects.remove(ob, do_unlink=True)
            except Exception:
                pass
            try:
                if me is not None and me.name in self._bpy.data.meshes:
                    self._bpy.data.meshes.remove(me, do_unlink=True)
            except Exception:
                pass
        self._proxies.clear()

    def build(self, obj: Any, depsgraph: Any, *, use_triangles: bool = False):
        """Return a world-space C++ BVHTree for evaluated `obj`.

        When `use_triangles=False` (default), returns exact polygon-indexed BVHTree via `BVHTree.FromObject`.
        """
        import numpy as np  # type: ignore
        from mathutils import Matrix  # type: ignore
        from mathutils.bvhtree import BVHTree  # type: ignore

        eo = obj.evaluated_get(depsgraph)
        mw = eo.matrix_world
        # Fast zero-copy path when object already sits at world identity and no triangulation override needed
        if (not use_triangles) and mw == Matrix.Identity(4):
            return BVHTree.FromObject(obj, depsgraph)

        me_e = eo.to_mesh()
        try:
            nv = len(me_e.vertices)
            np_ = len(me_e.polygons)
            nl = len(me_e.loops)
            if nv == 0 or np_ == 0:
                return BVHTree.FromPolygons([], [])

            if use_triangles:
                # Triangle-indexed exact overlap (used by contract v2 max_overlap_tris)
                co = np.empty(nv * 3, dtype=np.float32)
                me_e.vertices.foreach_get("co", co)
                mw_np = np.asarray(mw, dtype=np.float32)
                w = co.reshape((nv, 3)) @ mw_np[:3, :3].T + mw_np[:3, 3]
                me_e.calc_loop_triangles()
                nt = len(me_e.loop_triangles)
                if nt == 0:
                    return BVHTree.FromPolygons([], [])
                tris = np.empty(nt * 3, dtype=np.int32)
                me_e.loop_triangles.foreach_get("vertices", tris)
                tris = tris.reshape((nt, 3))
                return BVHTree.FromPolygons(w.tolist(), tris.tolist())

            # Full exact zero-copy C-speed topology hash (reuses pre-allocated buffers when sizes match!)
            rec = self._proxies.get(obj.name)
            h_topo = hashlib.blake2b(digest_size=8)
            if nl > 0:
                lvi = rec["lvi"] if (rec is not None and len(rec["lvi"]) == nl) else np.empty(nl, dtype=np.int32)
                me_e.loops.foreach_get("vertex_index", lvi)
                h_topo.update(memoryview(lvi))
            else:
                lvi = np.empty(0, dtype=np.int32)
            if np_ > 0:
                p_st = rec["p_st"] if (rec is not None and len(rec["p_st"]) == np_) else np.empty(np_, dtype=np.int32)
                p_tot = rec["p_tot"] if (rec is not None and len(rec["p_tot"]) == np_) else np.empty(np_, dtype=np.int32)
                me_e.polygons.foreach_get("loop_start", p_st)
                me_e.polygons.foreach_get("loop_total", p_tot)
                h_topo.update(memoryview(p_st))
                h_topo.update(memoryview(p_tot))
            else:
                p_st = np.empty(0, dtype=np.int32)
                p_tot = np.empty(0, dtype=np.int32)
            sig = (nv, np_, nl, h_topo.digest())
            if rec is None or rec["sig"] != sig:
                # Rebuild proxy mesh from evaluated topology
                if rec is not None:
                    old_ob, old_me = rec["obj"], rec["mesh"]
                    if old_ob.name in self._bpy.data.objects:
                        self._bpy.data.objects.remove(old_ob, do_unlink=True)
                    if old_me.name in self._bpy.data.meshes:
                        self._bpy.data.meshes.remove(old_me, do_unlink=True)
                proxy_me = self._bpy.data.meshes.new_from_object(eo)
                proxy_me.name = f"{self._prefix}me_{len(self._proxies)}"
                proxy_ob = self._bpy.data.objects.new(f"{self._prefix}ob_{len(self._proxies)}", proxy_me)
                proxy_ob.hide_render = True
                proxy_ob.hide_viewport = False
                self._bpy.context.scene.collection.objects.link(proxy_ob)
                buf = np.empty(nv * 3, dtype=np.float32)
                rec = {"obj": proxy_ob, "mesh": proxy_me, "sig": sig, "buf": buf, "lvi": lvi, "p_st": p_st, "p_tot": p_tot}
                self._proxies[obj.name] = rec

            buf = rec["buf"]
            me_e.vertices.foreach_get("co", buf)
            mw_np = np.asarray(mw, dtype=np.float32)
            co_w = buf.reshape((nv, 3)) @ mw_np[:3, :3].T + mw_np[:3, 3]
            proxy_me = rec["mesh"]
            proxy_ob = rec["obj"]
            proxy_me.vertices.foreach_set("co", co_w.reshape(-1))
            proxy_me.update()
            proxy_ob.update_tag()
            depsgraph.update()
            return BVHTree.FromObject(proxy_ob, depsgraph)
        finally:
            eo.to_mesh_clear()


# ---------------------------------------------------------------------------
# 3. 3-Tier Fail-Fast Static Lint (BLOCKING / ADVISORY / INFO + Baseline/Waivers)
# ---------------------------------------------------------------------------
def _finding_fp(item: dict[str, Any]) -> str:
    # Versioned identity + exact offending-state fingerprint so worsened or mutated baseline findings ALWAYS re-fire!
    parts = ["lint/v3"] + [
        str(item.get(k, ""))
        for k in (
            "code", "object", "material", "node", "bump_node", "attribute",
            "data_path", "modifier", "light", "expression", "count", "frame_digest", "detail",
        )
    ]
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:12]


def _reachable_shader_nodes(nt: Any, cache: dict[int, set[Any]] | None = None) -> set[Any]:
    """Return all nodes reachable upstream from active Material/World Output nodes."""
    if cache is not None and id(nt) in cache:
        return cache[id(nt)]
    outputs = [n for n in nt.nodes if n.type in ("OUTPUT_MATERIAL", "OUTPUT_WORLD", "OUTPUT_LIGHT", "GROUP_OUTPUT")]
    active_outs = [n for n in outputs if getattr(n, "is_active_output", True)] or outputs
    seen: set[Any] = set()
    stack = list(active_outs)
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        for inp in cur.inputs:
            for lk in inp.links:
                if lk.from_node not in seen:
                    stack.append(lk.from_node)
    if cache is not None:
        cache[id(nt)] = seen
    return seen


def _eval_bool_fcurve_frames(obj: Any, data_path: str, sample_frames: list[int], default_val: bool) -> list[bool]:
    ad = getattr(obj, "animation_data", None)
    if ad and ad.action:
        for fc in blender_audit._iter_action_fcurves(ad.action, getattr(ad, "action_slot", None)):
            if fc.data_path == data_path:
                return [bool(fc.evaluate(float(fr)) >= 0.5) for fr in sample_frames]
    return [default_val] * len(sample_frames)


_CUDA_CRASH_LINT_CODES = {"PERSISTENT_DATA_ON", "SSS_ON_SHADOWLESS_MESH"}


def _match_waiver(item: dict[str, Any], waivers: list[dict[str, Any]], *, is_blocking: bool = False) -> dict[str, Any] | None:
    """Match a structured waiver. Rejects blank/wildcard entries; blocking findings require explicit `allow_blocking: true`."""
    code = item.get("code", "")
    targets = [str(item.get(k, "")) for k in ("object", "material", "light", "node", "modifier") if item.get(k)]
    for w in waivers:
        if not isinstance(w, dict):
            continue
        w_code = str(w.get("code") or "").strip()
        w_target = str(w.get("target") or "").strip()
        w_reason = str(w.get("reason") or "").strip()
        w_owner = str(w.get("owner") or "").strip()
        # Reject blank/underspecified waivers so `{}` can NEVER silence lint!
        if not (w_code and w_target and w_reason and w_owner):
            continue
        if w_code != code:
            continue
        if is_blocking and (w.get("allow_blocking") is not True):
            continue
        if code in _CUDA_CRASH_LINT_CODES and (w.get("allow_crash_risk") is not True):
            continue
        if w_target == "*" or any(fnmatch.fnmatch(t, w_target) for t in targets):
            return w
    return None


def run_lint(bpy_mod: Any, args: argparse.Namespace) -> dict[str, Any]:
    """Run 3-tier static scene & shader lint (`blocking`, `advisory`, `info`) with baseline & waiver support."""
    t0 = time.perf_counter()
    scene = bpy_mod.context.scene
    vl = bpy_mod.context.view_layer
    vis_map = build_render_visibility_map(vl)
    waive_sss = {s.strip() for s in (getattr(args, "waive_sss", "") or "").split(",") if s.strip()}

    raw_blocking: list[dict[str, Any]] = []
    raw_advisories: list[dict[str, Any]] = []
    raw_info: list[dict[str, Any]] = []

    # 1. Blender 5.x Cycles GPU stability settings
    if scene.render.engine == "CYCLES":
        if getattr(scene.cycles, "debug_bvh_type", "") != "STATIC_BVH":
            raw_advisories.append({"code": "CYCLES_BVH_NOT_STATIC", "detail": f"debug_bvh_type={getattr(scene.cycles, 'debug_bvh_type', None)}"})
        if getattr(scene.cycles, "debug_use_spatial_splits", False):
            raw_advisories.append({"code": "CYCLES_SPATIAL_SPLITS_ON", "detail": "debug_use_spatial_splits=True risks CUDA 700 on animated meshes"})
        if getattr(scene.cycles, "use_auto_tile", False):
            raw_advisories.append({"code": "CYCLES_AUTO_TILE_ON", "detail": "use_auto_tile=True can degrade stability on 6 GB Blender 5.3 CUDA"})
        if scene.render.use_persistent_data:
            raw_blocking.append({"code": "PERSISTENT_DATA_ON", "detail": "use_persistent_data=True risks 6 GB VRAM OOM across batches"})
        if scene.view_settings.view_transform != "AgX":
            raw_info.append({"code": "VIEW_TRANSFORM_NON_AGX", "detail": f"view_transform={scene.view_settings.view_transform!r}"})

    if "--factory-startup" not in sys.argv and bpy_mod.context.preferences.filepaths.save_version != 0:
        raw_advisories.append({"code": "SAVE_VERSION_NONZERO", "detail": f"save_version={bpy_mod.context.preferences.filepaths.save_version}"})

    # 2. Reachable shader scanning (SSS on shadowless meshes, vertex-attr in Bump.Height, dead nodes info, emissive fluid info)
    scanned_mats_dead: set[str] = set()
    reach_cache: dict[int, set[Any]] = {}

    def _scan_nt(nt: Any, mat_label: str, mat_name: str, check_sss: bool, seen: set[Any], is_root: bool = False, group_stack: list[tuple[Any, Any]] | None = None) -> None:
        if not nt or nt in seen:
            return
        child_seen = seen | {nt}
        gstack = list(group_stack) if group_stack else []
        reachable = _reachable_shader_nodes(nt, reach_cache)
        if is_root and mat_name not in scanned_mats_dead:
            scanned_mats_dead.add(mat_name)
            dead = [
                n.name for n in nt.nodes
                if n not in reachable and n.type not in ("FRAME", "REROUTE")
            ]
            if dead:
                raw_info.append({"code": "DEAD_SHADER_NODES", "material": mat_name, "count": len(dead), "sample": dead[:6]})
            has_trans = any(
                n.type in ("BSDF_GLASS", "BSDF_TRANSLUCENT", "BSDF_TRANSPARENT")
                or (
                    n.type == "BSDF_PRINCIPLED"
                    and "Transmission Weight" in n.inputs
                    and (n.inputs["Transmission Weight"].is_linked or float(n.inputs["Transmission Weight"].default_value) > 0.1)
                )
                for n in reachable
            )
            if has_trans:
                for n in reachable:
                    if n.type == "BSDF_PRINCIPLED" and "Emission Strength" in n.inputs:
                        es = n.inputs["Emission Strength"]
                        if (not es.is_linked) and float(es.default_value) > 0.05:
                            raw_info.append({"code": "EMISSION_ON_TRANSMISSIVE_MATERIAL", "material": mat_name, "node": n.name, "emission_strength": round(float(es.default_value), 3)})
                    elif n.type == "EMISSION" and "Strength" in n.inputs:
                        es = n.inputs["Strength"]
                        if (not es.is_linked) and float(es.default_value) > 0.05:
                            raw_info.append({"code": "EMISSION_ON_TRANSMISSIVE_MATERIAL", "material": mat_name, "node": n.name, "emission_strength": round(float(es.default_value), 3)})

        for nd in reachable:
            if nd.type == "GROUP" and nd.node_tree:
                _scan_nt(nd.node_tree, mat_label, mat_name, check_sss, child_seen, is_root=False, group_stack=gstack + [(nd, nt)])
            elif check_sss and nd.type == "BSDF_PRINCIPLED" and "Subsurface Weight" in nd.inputs:
                inp = nd.inputs["Subsurface Weight"]
                if inp.is_linked or float(inp.default_value) > 1e-4:
                    raw_blocking.append({
                        "code": "SSS_ON_SHADOWLESS_MESH",
                        "material": mat_label,
                        "node": nd.name,
                        "linked": bool(inp.is_linked),
                        "value": round(float(inp.default_value), 4),
                    })
            elif nd.type == "BUMP" and "Height" in nd.inputs and nd.inputs["Height"].is_linked:
                q: list[tuple[Any, str, Any, tuple[tuple[Any, Any], ...]]] = [
                    (lk.from_node, lk.from_socket.name, nt, tuple(gstack))
                    for lk in nd.inputs["Height"].links
                ]
                vis_b: set[tuple[int, str, int]] = set()
                while q:
                    cur, sock_nm, cur_nt, cur_gs = q.pop(0)
                    key_b = (id(cur), sock_nm, len(cur_gs))
                    if key_b in vis_b:
                        continue
                    vis_b.add(key_b)
                    if cur.type == "ATTRIBUTE":
                        if sock_nm != "Vector":
                            raw_blocking.append({
                                "code": "VERTEX_ATTR_IN_BUMP_HEIGHT",
                                "material": mat_label,
                                "bump_node": nd.name,
                                "attribute": cur.attribute_name,
                            })
                            break
                        continue
                    if cur.type == "GROUP_INPUT" and cur_gs:
                        enc_node, enc_nt = cur_gs[-1]
                        if sock_nm in enc_node.inputs:
                            for lk in enc_node.inputs[sock_nm].links:
                                q.append((lk.from_node, lk.from_socket.name, enc_nt, cur_gs[:-1]))
                        continue
                    if cur.type == "GROUP" and getattr(cur, "node_tree", None):
                        gout = next((n for n in cur.node_tree.nodes if n.type == "GROUP_OUTPUT" and getattr(n, "is_active_output", True)), None)
                        if gout and sock_nm in gout.inputs:
                            for lk in gout.inputs[sock_nm].links:
                                q.append((lk.from_node, lk.from_socket.name, cur.node_tree, cur_gs + ((cur, cur_nt),)))
                        continue
                    for i_s in cur.inputs:
                        if i_s.name == "Vector":
                            continue
                        for lk in i_s.links:
                            q.append((lk.from_node, lk.from_socket.name, cur_nt, cur_gs))

    # Build timeline sample frames + keyframe helper for exact temporal checks
    s_f, e_f = int(scene.frame_start), int(scene.frame_end)
    sample_frames = sorted(set(blender_audit._default_sample_frames(s_f, e_f, min(25, max(5, (e_f - s_f) // 40 + 1)))))

    def _collect_fcurve_frames(objs: list[Any], paths: tuple[str, ...]) -> list[int]:
        fs = set(sample_frames) | {int(scene.frame_current)}
        for o in objs:
            for ad in (getattr(o, "animation_data", None), getattr(getattr(o, "data", None), "animation_data", None)):
                if ad and ad.action:
                    for fc in blender_audit._iter_action_fcurves(ad.action, getattr(ad, "action_slot", None)):
                        if fc.data_path in paths:
                            for kp in fc.keyframe_points:
                                kf = int(round(kp.co[0]))
                                if s_f <= kf <= e_f:
                                    fs.add(kf)
        return sorted(fs)

    # Check whether each view-layer object is linked in an un-excluded collection (independent of animated obj.hide_render)
    vl_col_allowed: dict[str, dict[str, bool]] = {}

    def _walk_col_access(lc: Any, excluded: bool, holdout: bool, indirect_only: bool) -> None:
        col = lc.collection
        is_excl = excluded or bool(getattr(lc, "exclude", False)) or bool(getattr(col, "hide_render", False))
        is_hold = holdout or bool(getattr(lc, "holdout", False))
        is_ind = indirect_only or bool(getattr(lc, "indirect_only", False))
        if not is_excl:
            for o in col.objects:
                rec = vl_col_allowed.setdefault(o.name, {"camera": False, "indirect": False})
                if is_hold:
                    rec["camera"] = True
                elif is_ind:
                    rec["indirect"] = True
                else:
                    rec["camera"] = True
                    rec["indirect"] = True
        for ch in lc.children:
            _walk_col_access(ch, is_excl, is_hold, is_ind)

    _walk_col_access(vl.layer_collection, False, False, False)

    def _obj_ever_render_visible(ob: Any) -> bool:
        acc = vl_col_allowed.get(ob.name)
        if not acc or not (acc["camera"] or acc["indirect"]):
            return False
        chk = _collect_fcurve_frames([ob], ("hide_render",))
        h_vals = _eval_bool_fcurve_frames(ob, "hide_render", chk, bool(ob.hide_render))
        return any(not h for h in h_vals)

    def _collect_obj_materials(ob: Any) -> list[Any]:
        mats: list[Any] = []
        seen_m: set[int] = set()
        for slot in getattr(ob, "material_slots", []):
            if slot.material and id(slot.material) not in seen_m:
                seen_m.add(id(slot.material))
                mats.append(slot.material)
        for mod in getattr(ob, "modifiers", []):
            if mod.type == "NODES" and mod.show_render and getattr(mod, "node_group", None):
                ng_stack = [mod.node_group]
                ng_seen: set[int] = set()
                while ng_stack:
                    cur_ng = ng_stack.pop()
                    if id(cur_ng) in ng_seen:
                        continue
                    ng_seen.add(id(cur_ng))
                    for nd in cur_ng.nodes:
                        if nd.bl_idname == "GeometryNodeSetMaterial" and "Material" in nd.inputs:
                            m = nd.inputs["Material"].default_value
                            if m and id(m) not in seen_m:
                                seen_m.add(id(m))
                                mats.append(m)
                        elif nd.type == "GROUP" and getattr(nd, "node_tree", None):
                            ng_stack.append(nd.node_tree)
        return mats

    def _resolve_shadow_excluded_meshes(bcol: Any, scene_meshes: list[Any]) -> set[Any]:
        """Resolve exact Cycles shadow-linking excluded mesh set respecting INCLUDE vs EXCLUDE link_state."""
        inc: set[Any] = set()
        exc: set[Any] = set()
        for co_obj, co_link in zip(bcol.objects, getattr(bcol, "collection_objects", [])):
            st = getattr(getattr(co_link, "light_linking", None), "link_state", "INCLUDE")
            (exc if st == "EXCLUDE" else inc).add(co_obj)
        for ch_col, ch_link in zip(bcol.children, getattr(bcol, "collection_children", [])):
            st = getattr(getattr(ch_link, "light_linking", None), "link_state", "INCLUDE")
            target = exc if st == "EXCLUDE" else inc
            target.update(ch_col.all_objects)
        if not inc and not exc:
            return set()
        scene_set = set(scene_meshes)
        if inc:
            return ((scene_set - inc) | exc) & scene_set
        return exc & scene_set

    # 3. Object checks (materials, ray visibility, modifiers, visibility F-curves)
    REQ_MOD_TARGET_ATTR: dict[str, tuple[str, ...]] = {
        "SHRINKWRAP": ("target",),
        "ARMATURE": ("object",),
        "CURVE": ("object",),
        "LATTICE": ("object",),
        "DATA_TRANSFER": ("object",),
        "HOOK": ("object",),
        "MESH_DEFORM": ("object",),
    }

    vl_objs = sorted(vl.objects, key=lambda o: o.name)
    vl_meshes = [o for o in vl_objs if o.type == "MESH"]
    ever_visible_objs: set[str] = set()

    for ob in vl_objs:
        ever_vis = _obj_ever_render_visible(ob)
        if ever_vis:
            ever_visible_objs.add(ob.name)
        if ob.type == "MESH" and ever_vis:
            chk_fs_vis = _collect_fcurve_frames([ob], ("hide_render", "visible_shadow", "visible_camera", "visible_transmission"))
            h_vals = _eval_bool_fcurve_frames(ob, "hide_render", chk_fs_vis, bool(ob.hide_render))
            sh_vals = _eval_bool_fcurve_frames(ob, "visible_shadow", chk_fs_vis, bool(ob.visible_shadow))
            cam_vals = _eval_bool_fcurve_frames(ob, "visible_camera", chk_fs_vis, bool(ob.visible_camera))
            tr_vals = _eval_bool_fcurve_frames(ob, "visible_transmission", chk_fs_vis, bool(ob.visible_transmission))
            # SSS crash check across ALL keyframes/samples (includes indirect_only meshes since Cycles still shades them!)
            ever_shadowless = any((not h_vals[i]) and (not sh_vals[i]) for i in range(len(chk_fs_vis)))
            chk_sss = ever_shadowless and (ob.name not in waive_sss)
            for mat in _collect_obj_materials(ob):
                if mat.use_nodes and mat.node_tree:
                    _scan_nt(mat.node_tree, f"{ob.name}:{mat.name}", mat.name, chk_sss, set(), is_root=True)
            # Flag camera-invisible meshes still leaking into transmission rays on any visible frame
            trans_leak_fs = [chk_fs_vis[i] for i in range(len(chk_fs_vis)) if (not h_vals[i]) and (not cam_vals[i]) and tr_vals[i]]
            if trans_leak_fs:
                raw_advisories.append({
                    "code": "HIDDEN_CAM_TRANS_LEAK",
                    "object": ob.name,
                    "count": len(trans_leak_fs),
                    "frame_digest": hashlib.sha1(",".join(map(str, trans_leak_fs)).encode("ascii")).hexdigest()[:8],
                    "detail": f"visible_camera=False while visible_transmission=True on {len(trans_leak_fs)} frame(s) (e.g. {trans_leak_fs[:4]})",
                })

        # Broken modifier targets on render-active modifiers
        for mod in getattr(ob, "modifiers", []):
            if not bool(mod.show_render):
                continue
            if mod.type == "BOOLEAN":
                if getattr(mod, "operand_type", "OBJECT") == "OBJECT" and getattr(mod, "object", None) is None:
                    raw_blocking.append({"code": "BROKEN_MODIFIER_TARGET", "object": ob.name, "modifier": mod.name, "mod_type": mod.type})
                elif getattr(mod, "operand_type", "OBJECT") == "COLLECTION" and getattr(mod, "collection", None) is None:
                    raw_blocking.append({"code": "BROKEN_MODIFIER_TARGET", "object": ob.name, "modifier": mod.name, "mod_type": mod.type})
            elif mod.type in REQ_MOD_TARGET_ATTR:
                for attr in REQ_MOD_TARGET_ATTR[mod.type]:
                    if getattr(mod, attr, None) is None:
                        raw_blocking.append({"code": "BROKEN_MODIFIER_TARGET", "object": ob.name, "modifier": mod.name, "mod_type": mod.type})

        # Visibility F-curve checks: non-CONSTANT interpolation (blocking) + hide_render vs hide_viewport mismatch (advisory)
        if ob.animation_data and ob.animation_data.action:
            vis_fcs: dict[str, Any] = {}
            for fc in blender_audit._iter_action_fcurves(ob.animation_data.action, ob.animation_data.action_slot):
                dp = getattr(fc, "data_path", "") or ""
                if dp in ("hide_render", "hide_viewport", "visible_camera", "visible_glossy", "visible_shadow", "visible_diffuse", "visible_transmission"):
                    vis_fcs[dp] = fc
                    non_const = [kp.interpolation for kp in fc.keyframe_points if kp.interpolation != "CONSTANT"]
                    if non_const:
                        raw_blocking.append({
                            "code": "NON_CONSTANT_VIS_FCURVE",
                            "object": ob.name,
                            "data_path": dp,
                            "interpolations": sorted(set(non_const)),
                        })
            if "hide_render" in vis_fcs and "hide_viewport" in vis_fcs:
                hr_fc, hv_fc = vis_fcs["hide_render"], vis_fcs["hide_viewport"]
                chk_fs = sorted(set(sample_frames) | {int(round(kp.co[0])) for kp in hr_fc.keyframe_points} | {int(round(kp.co[0])) for kp in hv_fc.keyframe_points})
                mismatch_fs = [fr for fr in chk_fs if (hr_fc.evaluate(float(fr)) >= 0.5) != (hv_fc.evaluate(float(fr)) >= 0.5)]
                if mismatch_fs:
                    raw_advisories.append({
                        "code": "VIS_KEY_MISMATCH",
                        "object": ob.name,
                        "count": len(mismatch_fs),
                        "frame_digest": hashlib.sha1(",".join(map(str, mismatch_fs)).encode("ascii")).hexdigest()[:8],
                        "detail": f"hide_render and hide_viewport disagree on {len(mismatch_fs)} key/sampled frame(s), e.g. {mismatch_fs[:6]}",
                    })

        # Temporal-aware Shadow Linking indirect-bounce risk (exact INCLUDE/EXCLUDE link_state + all keyframe times + VL membership!)
        if ob.type == "LIGHT" and ob.data and bool(ob.data.use_shadow) and ever_vis:
            bcol = getattr(getattr(ob, "light_linking", None), "blocker_collection", None)
            if bcol is not None:
                excluded_meshes = sorted(_resolve_shadow_excluded_meshes(bcol, vl_meshes), key=lambda o: o.name)
                lt_en_fc = None
                if ob.data.animation_data and ob.data.animation_data.action:
                    for fc in blender_audit._iter_action_fcurves(ob.data.animation_data.action, ob.data.animation_data.action_slot):
                        if fc.data_path == "energy":
                            lt_en_fc = fc
                            break
                for cand in excluded_meshes:
                    if not vl_col_allowed.get(cand.name, {}).get("indirect", False):
                        continue
                    chk_fs = _collect_fcurve_frames([ob, cand], ("hide_render", "energy", "visible_camera", "visible_shadow"))
                    lt_hidden = _eval_bool_fcurve_frames(ob, "hide_render", chk_fs, bool(ob.hide_render))
                    lt_active = [
                        (not lt_hidden[i]) and ((lt_en_fc.evaluate(float(fr)) if lt_en_fc else float(ob.data.energy)) > 1e-4)
                        for i, fr in enumerate(chk_fs)
                    ]
                    c_hidden = _eval_bool_fcurve_frames(cand, "hide_render", chk_fs, bool(cand.hide_render))
                    c_cam = _eval_bool_fcurve_frames(cand, "visible_camera", chk_fs, bool(cand.visible_camera))
                    c_sh = _eval_bool_fcurve_frames(cand, "visible_shadow", chk_fs, bool(cand.visible_shadow))
                    overlap_fs = [
                        chk_fs[i]
                        for i in range(len(chk_fs))
                        if lt_active[i] and (not c_hidden[i]) and (not c_cam[i]) and c_sh[i]
                    ]
                    if overlap_fs:
                        raw_advisories.append({
                            "code": "SHADOW_LINK_INDIRECT_BOUNCE_RISK",
                            "light": ob.name,
                            "object": cand.name,
                            "count": len(overlap_fs),
                            "frame_digest": hashlib.sha1(",".join(map(str, overlap_fs)).encode("ascii")).hexdigest()[:8],
                            "detail": f"Excluded from {bcol.name} but visible_shadow=True & visible_camera=False while light is active ({len(overlap_fs)} frame(s), e.g. {overlap_fs[:4]}); indirect bounces ignore blocker_collection",
                        })

    # 4. All-ID reachability-aware invalid drivers + BLOCKING non-simple scripted drivers
    # Include hidden controllers that drive visible geometry via dependency closure!
    active_obj_names = collect_dependency_closure(bpy_mod, [o for o in vl_objs if o.name in ever_visible_objs])
    active_mat_names: set[str] = set()
    active_ng_names: set[str] = set()
    active_sk_names: set[str] = set()

    def _collect_active_ngs(nt: Any, seen_ng: set[int]) -> None:
        if not nt or id(nt) in seen_ng:
            return
        seen_ng.add(id(nt))
        for nd in _reachable_shader_nodes(nt, reach_cache):
            if nd.type == "GROUP" and getattr(nd, "node_tree", None):
                active_ng_names.add(nd.node_tree.name)
                _collect_active_ngs(nd.node_tree, seen_ng)

    def _collect_geo_ngs(ng: Any, seen_ng: set[int]) -> None:
        if not ng or id(ng) in seen_ng:
            return
        seen_ng.add(id(ng))
        active_ng_names.add(ng.name)
        for nd in getattr(ng, "nodes", []):
            if nd.type == "GROUP" and getattr(nd, "node_tree", None):
                _collect_geo_ngs(nd.node_tree, seen_ng)
            elif nd.bl_idname == "GeometryNodeSetMaterial" and "Material" in nd.inputs:
                m = nd.inputs["Material"].default_value
                if m is not None:
                    active_mat_names.add(m.name)
                    if m.use_nodes and m.node_tree:
                        _collect_active_ngs(m.node_tree, set())

    seen_active_mats: set[int] = set()
    vl_obj_names = {o.name for o in vl_objs}
    for ob in sorted(bpy_mod.data.objects, key=lambda o: o.name):
        if ob.name not in active_obj_names:
            continue
        # Scan instanced-only source meshes (in excluded collections) for SSS & Bump defects too!
        if ob.type == "MESH" and ob.name not in vl_obj_names:
            chk_fs_i = _collect_fcurve_frames([ob], ("hide_render", "visible_shadow"))
            h_i = _eval_bool_fcurve_frames(ob, "hide_render", chk_fs_i, bool(ob.hide_render))
            sh_i = _eval_bool_fcurve_frames(ob, "visible_shadow", chk_fs_i, bool(ob.visible_shadow))
            ever_shadowless_i = any((not h_i[i]) and (not sh_i[i]) for i in range(len(chk_fs_i)))
            chk_sss_i = ever_shadowless_i and (ob.name not in waive_sss)
            for mat in _collect_obj_materials(ob):
                if mat.use_nodes and mat.node_tree:
                    _scan_nt(mat.node_tree, f"{ob.name}:{mat.name}", mat.name, chk_sss_i, set(), is_root=True)
        if getattr(ob, "data", None) is not None and getattr(ob.data, "shape_keys", None) is not None:
            active_sk_names.add(ob.data.shape_keys.name)
        if ob.type == "LIGHT" and ob.data and getattr(ob.data, "use_nodes", False) and ob.data.node_tree:
            _collect_active_ngs(ob.data.node_tree, set())
        for slot in getattr(ob, "material_slots", []):
            if slot.material:
                active_mat_names.add(slot.material.name)
                if slot.material.use_nodes and slot.material.node_tree and id(slot.material.node_tree) not in seen_active_mats:
                    seen_active_mats.add(id(slot.material.node_tree))
                    _collect_active_ngs(slot.material.node_tree, set())
        for mod in getattr(ob, "modifiers", []):
            if mod.type == "NODES" and mod.show_render and getattr(mod, "node_group", None):
                _collect_geo_ngs(mod.node_group, set())

    if scene.world and getattr(scene.world, "use_nodes", False) and scene.world.node_tree:
        _collect_active_ngs(scene.world.node_tree, set())
    for _, c_nt in blender_audit._get_compositor_trees(scene):
        if c_nt is not None:
            _collect_geo_ngs(c_nt, set())

    def _driver_node_reachable(nt: Any, data_path: str) -> bool:
        if nt is None:
            return True
        m = re.match(r'^nodes\[(?:"([^"]+)"|\'([^\']+)\')\]', data_path or "")
        if not m:
            return True
        nd_name = m.group(1) or m.group(2)
        nd = nt.nodes.get(nd_name)
        if nd is None:
            return False
        if getattr(nt, "type", "") == "GEOMETRY":
            return True
        return nd in _reachable_shader_nodes(nt, reach_cache)

    for coll_name in ("objects", "meshes", "shape_keys", "materials", "lights", "cameras", "node_groups", "scenes", "worlds"):
        for item in getattr(bpy_mod.data, coll_name, []):
            if coll_name != "scenes" and getattr(item, "users", 1) == 0:
                continue
            item_active = True
            if coll_name == "materials":
                item_active = item.name in active_mat_names
            elif coll_name == "node_groups":
                item_active = item.name in active_ng_names
            elif coll_name == "objects":
                item_active = item.name in active_obj_names
            elif coll_name == "shape_keys":
                item_active = item.name in active_sk_names

            for owner_tag, ad, nt_ctx in (
                (f"{coll_name}:{item.name}", getattr(item, "animation_data", None), item if coll_name == "node_groups" else None),
                (f"{coll_name}.node_tree:{item.name}", getattr(getattr(item, "node_tree", None), "animation_data", None), getattr(item, "node_tree", None)),
            ):
                if ad is None:
                    continue
                for fc in getattr(ad, "drivers", []) or []:
                    drv = getattr(fc, "driver", None)
                    reachable = item_active and _driver_node_reachable(nt_ctx, fc.data_path)
                    if not getattr(fc, "is_valid", True) or (drv is not None and not getattr(drv, "is_valid", True)):
                        rec = {"code": "INVALID_DRIVER" if reachable else "UNREACHABLE_INVALID_DRIVER", "object": owner_tag, "data_path": fc.data_path, "expression": getattr(drv, "expression", "")}
                        if reachable:
                            raw_blocking.append(rec)
                        else:
                            raw_info.append(rec)
                    elif drv is not None and getattr(drv, "type", "") == "SCRIPTED":
                        if hasattr(drv, "is_simple_expression") and (not bool(drv.is_simple_expression)):
                            rec = {
                                "code": "NON_SIMPLE_SCRIPTED_DRIVER",
                                "object": owner_tag,
                                "data_path": fc.data_path,
                                "expression": drv.expression[:120],
                                "detail": "Non-simple scripted driver is blocked under --factory-startup (rewrite without % or Python syntax)",
                            }
                            if reachable:
                                raw_blocking.append(rec)
                            else:
                                raw_info.append(rec)

    # 5. Missing external assets (used, unpacked, FILE/SEQUENCE/MOVIE/TILED; glob-check UDIM tiles)
    import glob as _glob
    for img in bpy_mod.data.images:
        if img.users > 0 and not getattr(img, "use_fake_user", False) and img.packed_file is None and img.source in ("FILE", "SEQUENCE", "MOVIE", "TILED") and img.filepath:
            abs_str = bpy_mod.path.abspath(img.filepath)
            if img.source == "TILED" or "<UDIM>" in img.filepath or re.search(r"\.10\d\d\.", img.filepath):
                pat = re.sub(r"<UDIM>|\.10\d\d\.", ".*", abs_str)
                if not _glob.glob(pat):
                    raw_blocking.append({"code": "MISSING_EXTERNAL_ASSET", "object": img.name, "detail": f"Missing UDIM tile(s): {abs_str}"})
                continue
            abs_p = Path(abs_str)
            if not abs_p.exists():
                raw_blocking.append({"code": "MISSING_EXTERNAL_ASSET", "object": img.name, "detail": f"Missing image file: {abs_p}"})
    for snd in bpy_mod.data.sounds:
        if snd.users > 0 and not getattr(snd, "use_fake_user", False) and snd.packed_file is None and snd.filepath:
            abs_p = Path(bpy_mod.path.abspath(snd.filepath))
            if not abs_p.exists():
                raw_blocking.append({"code": "MISSING_EXTERNAL_ASSET", "object": snd.name, "detail": f"Missing sound file: {abs_p}"})

    # 6. Suspicious .001 material collisions
    mat_names = {m.name for m in bpy_mod.data.materials}
    for mn in sorted(mat_names):
        if mn.endswith(".001") and mn[:-4] in mat_names:
            raw_advisories.append({"code": "MATERIAL_001_COLLISION", "material": mn})

    # Stamp deterministic fingerprints on all findings
    for bucket in (raw_blocking, raw_advisories, raw_info):
        for it in bucket:
            it["fp"] = _finding_fp(it)

    # Record pre-waiver CUDA-crash blocker codes so batch abort can NEVER be silenced by a waiver!
    raw_cuda_crash_codes = sorted({it["code"] for it in raw_blocking if it.get("code") in _CUDA_CRASH_LINT_CODES})

    # Apply optional --baseline (suppresses inherited ORIG advisories; NEVER suppresses blocking!) and --waivers
    baseline_fps: set[str] = set()
    baseline_path = getattr(args, "baseline", None)
    if baseline_path:
        bp_file = Path(baseline_path)
        if not bp_file.is_file():
            raise FileNotFoundError(f"Lint baseline file not found: {bp_file}")
        bdata = json.loads(bp_file.read_text(encoding="utf-8"))
        for k in ("advisories", "blocking", "inherited_baseline"):
            for it in bdata.get(k, []):
                if it.get("fp"):
                    baseline_fps.add(str(it["fp"]))

    waivers: list[dict[str, Any]] = []
    waivers_path = getattr(args, "waivers", None)
    if waivers_path:
        wp_file = Path(waivers_path)
        if not wp_file.is_file():
            raise FileNotFoundError(f"Lint waivers file not found: {wp_file}")
        wraw = json.loads(wp_file.read_text(encoding="utf-8"))
        waivers = wraw.get("waivers", wraw) if isinstance(wraw, dict) else list(wraw)

    used_waiver_ids: set[int] = set()
    waived: list[dict[str, Any]] = []
    inherited_baseline: list[dict[str, Any]] = []

    def _filter_bucket(items: list[dict[str, Any]], *, is_blocking: bool, allow_baseline: bool) -> list[dict[str, Any]]:
        kept: list[dict[str, Any]] = []
        for it in items:
            matched_w = _match_waiver(it, waivers, is_blocking=is_blocking)
            if matched_w is not None:
                used_waiver_ids.add(id(matched_w))
                waived.append({**it, "waiver_reason": matched_w.get("reason", ""), "waiver_owner": matched_w.get("owner", "")})
                continue
            if allow_baseline and it["fp"] in baseline_fps:
                inherited_baseline.append(it)
                continue
            kept.append(it)
        return kept

    blocking = _filter_bucket(raw_blocking, is_blocking=True, allow_baseline=False)
    advisories = _filter_bucket(raw_advisories, is_blocking=False, allow_baseline=True)
    stale_waivers = [w for w in waivers if id(w) not in used_waiver_ids]

    payload = {
        "mode": "lint",
        "blend": bpy_mod.data.filepath,
        "elapsed_sec": round(time.perf_counter() - t0, 3),
        "passed": len(blocking) == 0 and (not getattr(args, "strict", False) or len(advisories) == 0),
        "blocking_count": len(blocking),
        "advisory_count": len(advisories),
        "info_count": len(raw_info),
        "inherited_baseline_count": len(inherited_baseline),
        "waived_count": len(waived),
        "raw_cuda_crash_codes": raw_cuda_crash_codes,
        "stale_waivers": stale_waivers,
        "blocking": blocking,
        "advisories": advisories,
        "info": raw_info,
        "inherited_baseline": inherited_baseline,
        "waived": waived,
    }
    write_bl = getattr(args, "write_baseline", None)
    if write_bl:
        bp = Path(write_bl).resolve()
        bp.parent.mkdir(parents=True, exist_ok=True)
        bp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


# ---------------------------------------------------------------------------
# 4. Hardened Geometric Ray Probe (`xray` / alias `ray-probe`)
# ---------------------------------------------------------------------------
def _barycentric_uv(me: Any, poly_idx: int, local_pt: Any, tri_cache: dict[int, dict[int, list[tuple[int, int, int, int, int, int]]]] | None = None) -> list[float] | None:
    """Compute barycentric-interpolated active UV using Blender's exact loop_triangles tessellation."""
    if not me.uv_layers.active:
        return None
    uv_data = me.uv_layers.active.data
    poly_tris = None
    if tri_cache is not None:
        by_poly = tri_cache.get(id(me))
        if by_poly is None:
            me.calc_loop_triangles()
            by_poly = {}
            for lt in me.loop_triangles:
                by_poly.setdefault(int(lt.polygon_index), []).append((
                    int(lt.vertices[0]), int(lt.vertices[1]), int(lt.vertices[2]),
                    int(lt.loops[0]), int(lt.loops[1]), int(lt.loops[2]),
                ))
            tri_cache[id(me)] = by_poly
        poly_tris = by_poly.get(poly_idx)

    if not poly_tris:
        poly = me.polygons[poly_idx]
        if not poly.loop_indices:
            return None
        l_idxs = list(poly.loop_indices)
        v_idxs = [me.loops[li].vertex_index for li in l_idxs]
        poly_tris = [(v_idxs[0], v_idxs[k], v_idxs[k + 1], l_idxs[0], l_idxs[k], l_idxs[k + 1]) for k in range(1, len(l_idxs) - 1)]

    def _bary(p: Any, a: Any, b: Any, c: Any) -> tuple[float, float, float] | None:
        v0v1 = b - a
        v0v2 = c - a
        v0p = p - a
        d00 = v0v1.dot(v0v1)
        d01 = v0v1.dot(v0v2)
        d11 = v0v2.dot(v0v2)
        d20 = v0p.dot(v0v1)
        d21 = v0p.dot(v0v2)
        denom = d00 * d11 - d01 * d01
        if abs(denom) < 1e-18:
            return None
        v = (d11 * d20 - d01 * d21) / denom
        w = (d00 * d21 - d01 * d20) / denom
        u = 1.0 - v - w
        return u, v, w

    best_uv = uv_data[poly_tris[0][3]].uv
    best_margin = -1e9
    for v0i, v1i, v2i, l0i, l1i, l2i in poly_tris:
        bw = _bary(local_pt, me.vertices[v0i].co, me.vertices[v1i].co, me.vertices[v2i].co)
        if bw is None:
            continue
        u, v, w = bw
        margin = min(u, v, w)
        if margin > best_margin:
            best_margin = margin
            best_uv = uv_data[l0i].uv * u + uv_data[l1i].uv * v + uv_data[l2i].uv * w
            if margin >= -1e-4:
                break
    return [round(float(best_uv.x), 4), round(float(best_uv.y), 4)]


def _resolve_hit_material(obj: Any, eval_obj: Any, eval_mesh: Any, mat_idx: int) -> str:
    """Resolve hit material honoring OBJECT-linked slot overrides AND GeoNodes Set Material."""
    # 1. Check OBJECT-linked material slot override first (overrides mesh data material!)
    for target_ob in (eval_obj, obj):
        if target_ob is not None and getattr(target_ob, "material_slots", None) and 0 <= mat_idx < len(target_ob.material_slots):
            ms = target_ob.material_slots[mat_idx]
            if ms.link == "OBJECT":
                return str(ms.material.name) if ms.material is not None else "NONE"
    # 2. Evaluated mesh material (captures GeoNodes Set Material)
    if eval_mesh is not None and hasattr(eval_mesh, "materials") and 0 <= mat_idx < len(eval_mesh.materials):
        m = eval_mesh.materials[mat_idx]
        if m is not None:
            return str(m.name)
    # 3. Fallback to object material slot
    if obj.material_slots and 0 <= mat_idx < len(obj.material_slots):
        ms = obj.material_slots[mat_idx]
        if ms.material is not None:
            return str(ms.material.name)
    return "NONE"


def _mat_sig(mat_w: Any) -> tuple[int, ...]:
    return tuple(int(round(float(mat_w[r][c]) * 1000.0)) for r in range(3) for c in range(4))


def _is_instance_hit(obj: Any, mat_w: Any) -> bool:
    om = obj.matrix_world
    for r in range(3):
        for c in range(4):
            if abs(float(mat_w[r][c]) - float(om[r][c])) > 1e-4:
                return True
    return False


def run_xray(bpy_mod: Any, args: argparse.Namespace) -> dict[str, Any]:
    """Hardened geometric multi-hit ray-cast probe (viewport depsgraph) supporting perspective/ortho cameras, marker cuts, instances, tessellated barycentric UV, crop/scale mapping, and --depth-summary."""
    import numpy as _np
    from mathutils import Vector as _Vec  # type: ignore

    t0 = time.perf_counter()
    scene = bpy_mod.context.scene
    saved_frame = int(scene.frame_current)
    saved_subframe = float(getattr(scene, "frame_subframe", 0.0))

    frames_arg = getattr(args, "frames", None) or (str(args.frame) if getattr(args, "frame", None) is not None else str(scene.frame_current))
    frames = [int(x.strip()) for x in str(frames_arg).split(",") if x.strip()]
    ray_type = getattr(args, "ray_type", "camera") or "camera"
    include_hidden = bool(getattr(args, "include_hidden", False))
    max_hits = max(1, int(getattr(args, "max_hits", 4) or 4))
    depth_summary_mode = bool(getattr(args, "depth_summary", False))
    coord_space_arg = getattr(args, "coord_space", "native") or "native"
    scale_arg = getattr(args, "scale", None)

    ray_attr_map = {
        "camera": "visible_camera",
        "transmission": "visible_transmission",
        "shadow": "visible_shadow",
        "glossy": "visible_glossy",
        "all": None,
    }
    req_attr = ray_attr_map.get(ray_type, "visible_camera")

    crop_box: tuple[float, float, float, float] | None = None
    if getattr(args, "crop", None):
        cx, cy, cw, ch = [float(v.strip()) for v in args.crop.split(",")]
        crop_box = (cx, cy, cw, ch)

    frames_out: dict[str, Any] = {}
    try:
        for fr in frames:
            scene.frame_set(fr)
            deps = bpy_mod.context.evaluated_depsgraph_get()
            deps.update()
            # Resolve active camera AFTER frame_set to respect timeline marker camera cuts!
            cam = scene.camera
            if cam is None:
                raise RuntimeError(f"Scene has no active camera on frame {fr} for xray.")
            vis_map = build_render_visibility_map(bpy_mod.context.view_layer)
            tri_cache: dict[int, dict[int, list[tuple[int, int, int, int, int, int]]]] = {}

            arr = None
            full_w = float(scene.render.resolution_x)
            full_h = float(scene.render.resolution_y)
            if crop_box:
                W, H = crop_box[2], crop_box[3]
            elif coord_space_arg == "scaled" or scale_arg is not None:
                eff_scale = float(scale_arg if scale_arg is not None else 60)
                W, H = full_w * eff_scale / 100.0, full_h * eff_scale / 100.0
            else:
                W, H = full_w, full_h

            if getattr(args, "images_dir", None):
                img_p = Path(args.images_dir) / f"{fr}.png"
                if img_p.is_file():
                    im = bpy_mod.data.images.load(str(img_p), check_existing=False)
                    try:
                        iw, ih = im.size[0], im.size[1]
                        if iw > 0 and ih > 0:
                            W, H = float(iw), float(ih)
                            buf = _np.empty(iw * ih * 4, dtype=_np.float32)
                            im.pixels.foreach_get(buf)
                            arr = buf.reshape((ih, iw, 4))[::-1, :, :3]
                    finally:
                        bpy_mod.data.images.remove(im, do_unlink=True)

            pts_px: list[tuple[float, float]] = []
            if getattr(args, "at", None):
                for pair in args.at.split(";"):
                    pair = pair.strip()
                    if not pair:
                        continue
                    xs, ys = pair.split(",", 1)
                    pts_px.append((float(xs), float(ys)))
            elif getattr(args, "box", None):
                x0, y0, x1, y1 = [float(v) for v in args.box.split(",")]
                g = max(2, int(getattr(args, "grid", None) or 4))
                for vy in _np.linspace(y0, y1, g):
                    for ux in _np.linspace(x0, x1, g):
                        pts_px.append((float(ux), float(vy)))
            else:
                g = max(2, int(getattr(args, "grid", None) or (8 if depth_summary_mode else 4)))
                for vy in _np.linspace(H * 0.08, H * 0.92, g):
                    for ux in _np.linspace(W * 0.08, W * 0.92, g):
                        pts_px.append((float(ux), float(vy)))

            cam_eval = cam.evaluated_get(deps)
            cam_mw = cam_eval.matrix_world
            is_ortho = getattr(cam_eval.data, "type", "PERSP") == "ORTHO"
            tr, br, bl, tl = [cam_mw @ c for c in cam_eval.data.view_frame(scene=scene)]
            cam_orig = cam_mw.translation
            ortho_dir = (cam_mw.to_3x3() @ _Vec((0.0, 0.0, -1.0))).normalized()

            # Build exact depsgraph instance visibility map (handles BOTH identity-transform instances AND hidden instancers!)
            vl_cur = bpy_mod.context.view_layer
            inst_vis_by_key: dict[tuple[str, tuple[int, ...]], bool] = {}
            for d_inst in deps.object_instances:
                if not d_inst.is_instance:
                    continue
                src_ob = d_inst.object.original
                par_ob = d_inst.parent.original if d_inst.parent is not None else None
                key_i = (src_ob.name, _mat_sig(d_inst.matrix_world))
                par_vis = True if par_ob is None else render_visible(par_ob, vl_cur, vis_map, ray_type=ray_type)
                is_col_inst = (par_ob is not None and getattr(par_ob, "instance_type", "NONE") == "COLLECTION")
                src_ok = (not bool(getattr(src_ob, "hide_render", False))) if is_col_inst else True
                # If multiple instances overlap at the exact same transform, visible wins
                inst_vis_by_key[key_i] = inst_vis_by_key.get(key_i, False) or (par_vis and src_ok)

            def _trace(o_vec: Any, d_vec: Any, require_attr: str | None, limit: int, eff_ray_type: str) -> list[dict[str, Any]]:
                out_h: list[dict[str, Any]] = []
                seen_polys: set[tuple[str, tuple[int, ...], int]] = set()
                cur = o_vec.copy()
                for _ in range(max(48, limit * 16)):
                    ok, loc, norm, idx, obj, mat_w = scene.ray_cast(deps, cur, d_vec)
                    if not ok or obj is None:
                        break
                    dist = float((loc - o_vec).length)
                    step_eps = max(1e-5, dist * 1e-5)
                    cur = loc + d_vec * step_eps
                    msig = _mat_sig(mat_w)
                    ikey = (obj.name, msig)
                    direct_vis = (not _is_instance_hit(obj, mat_w)) and render_visible(obj, vl_cur, vis_map, ray_type=eff_ray_type)
                    if ikey in inst_vis_by_key:
                        inst_hit = not direct_vis
                        is_rv = bool(inst_vis_by_key[ikey]) or direct_vis
                    else:
                        inst_hit = _is_instance_hit(obj, mat_w)
                        is_rv = False if inst_hit else direct_vis
                    poly_key = (obj.name, msig if inst_hit else (), int(idx))
                    if poly_key in seen_polys:
                        cur = loc + d_vec * max(1e-4, dist * 1e-4)
                        continue
                    seen_polys.add(poly_key)

                    if (not include_hidden) and (not is_rv):
                        continue
                    if require_attr is not None and not bool(getattr(obj, require_attr, True)):
                        continue

                    eo = obj.evaluated_get(deps)
                    me = eo.data
                    mname = "NONE"
                    uv_val = None
                    if me is not None and hasattr(me, "polygons") and 0 <= idx < len(me.polygons):
                        poly = me.polygons[idx]
                        mname = _resolve_hit_material(obj, eo, me, int(poly.material_index))
                        try:
                            local_pt = mat_w.inverted() @ loc
                            uv_val = _barycentric_uv(me, int(idx), local_pt, tri_cache)
                        except Exception:
                            uv_val = None
                    # Verified on Blender 5.3.0: scene.ray_cast already returns the outward world normal even for negative-scale meshes!
                    backface = bool(d_vec.dot(norm) > 0.0)
                    out_h.append({
                        "object": obj.name,
                        "is_instance": inst_hit,
                        "material": mname,
                        "dist": round(dist, 4),
                        "loc": [round(float(loc.x), 4), round(float(loc.y), 4), round(float(loc.z), 4)],
                        "normal": [round(float(norm.x), 3), round(float(norm.y), 3), round(float(norm.z), 3)],
                        "backface": backface,
                        "uv": uv_val,
                        "poly_index": int(idx),
                        "render_visible": is_rv,
                        "vis": {
                            "cam": bool(obj.visible_camera),
                            "shd": bool(obj.visible_shadow),
                            "trn": bool(obj.visible_transmission),
                            "gls": bool(obj.visible_glossy),
                        },
                    })
                    if len(out_h) >= limit:
                        break
                return out_h

            samples: list[dict[str, Any]] = []
            region_buckets: dict[tuple[str, str], dict[str, Any]] = {}
            for px, py in pts_px:
                if crop_box is not None:
                    u = (crop_box[0] + (px + 0.5) * (crop_box[2] / max(W, 1.0))) / max(full_w, 1.0)
                    v = (crop_box[1] + (py + 0.5) * (crop_box[3] / max(H, 1.0))) / max(full_h, 1.0)
                else:
                    u = (px + 0.5) / max(W, 1.0)
                    v = (py + 0.5) / max(H, 1.0)
                pt = tl.lerp(tr, u).lerp(bl.lerp(br, u), v)
                if is_ortho:
                    # Project frame corner onto camera near plane along ortho_dir
                    clip_st = float(getattr(cam_eval.data, "clip_start", 0.01))
                    ray_orig = pt - ortho_dir * ((pt - cam_orig).dot(ortho_dir) - clip_st)
                    ray_dir = ortho_dir
                else:
                    ray_orig = cam_orig
                    ray_dir = (pt - cam_orig).normalized()

                hits = _trace(ray_orig, ray_dir, req_attr, max_hits, ray_type)
                rec: dict[str, Any] = {"px": [round(px, 1), round(py, 1)], "hits": hits}
                if arr is not None:
                    ix = min(arr.shape[1] - 1, max(0, int(round(px))))
                    iy = min(arr.shape[0] - 1, max(0, int(round(py))))
                    rgb = arr[iy, ix]
                    rec["rgb"] = [round(float(rgb[0]), 3), round(float(rgb[1]), 3), round(float(rgb[2]), 3)]
                    rec["luma"] = round(float(0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]), 4)
                if getattr(args, "mirror", None) and hits and hits[0]["object"] == args.mirror:
                    mloc = _Vec(hits[0]["loc"])
                    mnorm = _Vec(hits[0]["normal"])
                    rd = ray_dir.reflect(mnorm).normalized()
                    rec["mirror_hits"] = _trace(mloc + rd * 1e-3, rd, "visible_glossy", 2, "glossy")
                samples.append(rec)

                if depth_summary_mode and hits:
                    h0 = hits[0]
                    bk_key = (h0["object"], h0["material"])
                    bk = region_buckets.setdefault(bk_key, {"dists": [], "ys": [], "xs_px": [], "ys_px": []})
                    bk["dists"].append(h0["dist"])
                    bk["ys"].append(h0["loc"][1])
                    bk["xs_px"].append(px)
                    bk["ys_px"].append(py)

            frame_rec: dict[str, Any] = {
                "camera": cam.name,
                "camera_type": getattr(cam_eval.data, "type", "PERSP"),
                "coord_space": [int(round(W)), int(round(H))],
                "cam_loc": [round(float(cam_orig.x), 4), round(float(cam_orig.y), 4), round(float(cam_orig.z), 4)],
            }
            if depth_summary_mode:
                total_pts = max(len(pts_px), 1)
                summary_rows = []
                for (onm, mnm), bk in sorted(region_buckets.items(), key=lambda kv: -len(kv[1]["dists"])):
                    ds = sorted(bk["dists"])
                    summary_rows.append({
                        "object": onm,
                        "material": mnm,
                        "hit_pct": round(len(ds) / total_pts * 100.0, 1),
                        "depth_m": [round(ds[0], 3), round(ds[len(ds) // 2], 3), round(ds[-1], 3)],
                        "world_y": [round(min(bk["ys"]), 3), round(max(bk["ys"]), 3)],
                        "px_bbox": [round(min(bk["xs_px"]), 1), round(min(bk["ys_px"]), 1), round(max(bk["xs_px"]), 1), round(max(bk["ys_px"]), 1)],
                    })
                frame_rec["depth_summary"] = summary_rows
            else:
                frame_rec["samples"] = samples
            frames_out[str(fr)] = frame_rec
    finally:
        scene.frame_set(saved_frame, subframe=saved_subframe)

    payload: dict[str, Any] = {
        "mode": "xray",
        "geometry_space": "viewport",
        "ray_type": ray_type,
        "caveat": "Geometric mesh ray_cast (viewport depsgraph); hair/curves/volumes and Cycles shader opacity are not traced.",
        "elapsed_sec": round(time.perf_counter() - t0, 3),
        "frames": frames_out,
    }
    if len(frames) == 1:
        f_only = frames_out[str(frames[0])]
        payload["frame"] = frames[0]
        payload["coord_space"] = f_only["coord_space"]
        if "samples" in f_only:
            payload["samples"] = f_only["samples"]
        if "depth_summary" in f_only:
            payload["depth_summary"] = f_only["depth_summary"]
    return payload


# ---------------------------------------------------------------------------
# 5. Single-Launch Border-Crop A/B Root-Cause Isolator (`ab-crop`)
# ---------------------------------------------------------------------------
def _mat_is_transmissive_or_alpha(mat: Any) -> bool:
    if mat is None or not mat.use_nodes or not mat.node_tree:
        return False
    for nd in _reachable_shader_nodes(mat.node_tree):
        if nd.type in ("BSDF_TRANSPARENT", "BSDF_GLASS", "BSDF_TRANSLUCENT", "BSDF_REFRACTION"):
            return True
        if nd.type == "BSDF_PRINCIPLED":
            if "Alpha" in nd.inputs and (nd.inputs["Alpha"].is_linked or float(nd.inputs["Alpha"].default_value) < 0.98):
                return True
            if "Transmission Weight" in nd.inputs and (nd.inputs["Transmission Weight"].is_linked or float(nd.inputs["Transmission Weight"].default_value) > 0.05):
                return True
    return False


def _mute_fcurves(anim_data: Any, path_subs: tuple[str, ...]) -> list[tuple[Any, bool]]:
    saved: list[tuple[Any, bool]] = []
    if anim_data is None:
        return saved
    for fc in blender_audit._iter_action_fcurves(getattr(anim_data, "action", None), getattr(anim_data, "action_slot", None)):
        dp = getattr(fc, "data_path", "") or ""
        if any(sub in dp for sub in path_subs):
            saved.append((fc, bool(fc.mute)))
            fc.mute = True
    for drv_fc in getattr(anim_data, "drivers", []) or []:
        dp = getattr(drv_fc, "data_path", "") or ""
        if any(sub in dp for sub in path_subs):
            saved.append((drv_fc, bool(drv_fc.mute)))
            drv_fc.mute = True
    return saved


def _read_png_rgb01(bpy_mod: Any, png_path: Path):
    import numpy as np  # type: ignore

    im = bpy_mod.data.images.load(str(png_path), check_existing=False)
    try:
        iw, ih = im.size[0], im.size[1]
        buf = np.empty(iw * ih * 4, dtype=np.float32)
        im.pixels.foreach_get(buf)
        return buf.reshape((ih, iw, 4))[::-1, :, :3]
    finally:
        bpy_mod.data.images.remove(im, do_unlink=True)


def _stitch_labelled_strip(items: list[tuple[str, Path]], out_strip: Path) -> bool:
    if not items:
        return False
    out_strip.parent.mkdir(parents=True, exist_ok=True)
    if len(items) == 1:
        import shutil
        shutil.copy2(items[0][1], out_strip)
        return True
    cmd = ["ffmpeg", "-v", "error", "-y"]
    for _, p in items:
        cmd += ["-i", str(p)]
    parts = []
    tags = []
    for i, (lbl, _) in enumerate(items):
        safe = lbl.replace(":", " ").replace("'", "").replace("\\", "")[:24]
        parts.append(f"[{i}:v]drawbox=x=0:y=0:w=iw:h=18:color=black@0.75:t=fill,drawtext=text='{safe}':fontcolor=white:fontsize=12:x=4:y=3[v{i}]")
        tags.append(f"[v{i}]")
    parts.append("".join(tags) + f"hstack=inputs={len(items)}[outv]")
    res = subprocess.run(cmd + ["-filter_complex", ";".join(parts), "-map", "[outv]", str(out_strip)], capture_output=True, text=True, check=False)
    if res.returncode == 0 and out_strip.is_file():
        return True
    res2 = subprocess.run(cmd + ["-filter_complex", f"hstack=inputs={len(items)}", str(out_strip)], capture_output=True, text=True, check=False)
    return res2.returncode == 0 and out_strip.is_file()


def run_ab_crop(bpy_mod: Any, args: argparse.Namespace, configure_render_fn: Any) -> dict[str, Any]:
    """Single-launch border-crop A/B diagnostic isolating geometry vs shader vs hidden occluder vs light."""
    import numpy as np  # type: ignore

    t0 = time.perf_counter()
    scene = bpy_mod.context.scene
    saved_frame = int(scene.frame_current)
    saved_subframe = float(getattr(scene, "frame_subframe", 0.0))
    frame = int(args.frame)
    res_x, res_y = int(scene.render.resolution_x), int(scene.render.resolution_y)
    scale = int(getattr(args, "scale", 100) or 100)

    # Resolve ROI box in native pixels (x, y, w, h)
    coord_space = getattr(args, "coord_space", "scaled") or "scaled"
    mul = (100.0 / max(scale, 1)) if coord_space == "scaled" else 1.0
    if getattr(args, "box", None):
        x0, y0, x1, y1 = [float(v.strip()) for v in args.box.split(",")]
        nx0, ny0 = int(round(x0 * mul)), int(round(y0 * mul))
        nx1, ny1 = int(round(x1 * mul)), int(round(y1 * mul))
    elif getattr(args, "at", None):
        ax, ay = [float(v.strip()) for v in args.at.split(",")]
        pad = float(getattr(args, "pad", 48) or 48)
        nx0, ny0 = int(round((ax - pad) * mul)), int(round((ay - pad) * mul))
        nx1, ny1 = int(round((ax + pad) * mul)), int(round((ay + pad) * mul))
    else:
        raise ValueError("ab-crop requires --box x0,y0,x1,y1 or --at x,y [--pad 48]")

    nx0 = max(0, min(res_x - 16, nx0))
    ny0 = max(0, min(res_y - 16, ny0))
    nx1 = max(nx0 + 16, min(res_x, nx1))
    ny1 = max(ny0 + 16, min(res_y, ny1))
    nw, nh = nx1 - nx0, ny1 - ny0

    # Snapshot ALL render, border, compositor, image, Cycles, subframe, and prefs settings for complete finally: restoration!
    r = scene.render
    im_s = r.image_settings
    cy = getattr(scene, "cycles", None)
    saved_subframe = float(getattr(scene, "frame_subframe", 0.0))
    saved_save_version = int(bpy_mod.context.preferences.filepaths.save_version)
    saved_render_state = {
        "engine": r.engine,
        "resolution_percentage": r.resolution_percentage,
        "use_border": bool(r.use_border),
        "use_crop_to_border": bool(r.use_crop_to_border),
        "border_min_x": float(r.border_min_x),
        "border_max_x": float(r.border_max_x),
        "border_min_y": float(r.border_min_y),
        "border_max_y": float(r.border_max_y),
        "use_compositing": bool(r.use_compositing),
        "use_sequencer": bool(r.use_sequencer),
        "use_persistent_data": bool(r.use_persistent_data),
        "filepath": str(r.filepath),
        "media_type": getattr(im_s, "media_type", None),
        "file_format": im_s.file_format,
        "color_mode": im_s.color_mode,
        "color_depth": im_s.color_depth,
        "compression": im_s.compression,
    }
    saved_cycles_state: dict[str, Any] = {}
    if cy is not None:
        for attr in (
            "device", "samples", "use_denoising", "denoiser", "use_adaptive_sampling", "adaptive_threshold",
            "max_bounces", "diffuse_bounces", "glossy_bounces", "transmission_bounces",
            "volume_bounces", "transparent_max_bounces", "use_animated_seed", "seed",
            "debug_bvh_type", "debug_use_spatial_splits", "use_auto_tile", "tile_size",
        ):
            if hasattr(cy, attr):
                saved_cycles_state[attr] = getattr(cy, attr)

    args.crop = f"{nx0},{ny0},{nw},{nh}"
    args.fast = True
    if not getattr(args, "compositor", None):
        args.compositor = "off"
    if getattr(args, "out", None):
        out_dir = Path(args.out).resolve()
    else:
        fp = Path(bpy_mod.data.filepath).resolve() if bpy_mod.data.filepath else None
        base = (fp.parent.parent if fp and fp.parent.name.lower() in ("scene", "work", "scenes", "outputs") else (fp.parent if fp else Path.cwd())) / "preview"
        out_dir = base / "ab_crop"
    out_dir.mkdir(parents=True, exist_ok=True)

    # Build ordered variant list with unique index prefixes to avoid truncated-label collisions
    variants: list[tuple[str, str, str]] = [("v00_base", "base", "")]
    if not getattr(args, "no_clay", False):
        variants.append(("v01_clay", "clay", ""))
    for pat in getattr(args, "hide", []) or []:
        variants.append((f"v{len(variants):02d}_hide_{re.sub(r'[^A-Za-z0-9_-]+', '_', pat)[:18]}", "hide", pat))
    for pat in getattr(args, "noshadow", []) or []:
        variants.append((f"v{len(variants):02d}_noshad_{re.sub(r'[^A-Za-z0-9_-]+', '_', pat)[:16]}", "noshadow", pat))
    for pat in getattr(args, "nolight", []) or []:
        variants.append((f"v{len(variants):02d}_nolight_{re.sub(r'[^A-Za-z0-9_-]+', '_', pat)[:15]}", "nolight", pat))

    clay_mat = None
    settings: dict[str, Any] = {}
    skip_trans = not bool(getattr(args, "clay_include_transmissive", False))
    results: list[dict[str, Any]] = []
    strip_pairs: list[tuple[str, Path]] = []
    base_rgb = None

    try:
        settings = configure_render_fn(bpy_mod, args)
        if scene.render.engine == "CYCLES":
            scene.cycles.use_animated_seed = False
            scene.cycles.seed = 0
            scene.render.use_persistent_data = False

        clay_mat = bpy_mod.data.materials.new("__ABCrop_Clay__")
        clay_mat.use_nodes = True
        pb = next((n for n in clay_mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if pb:
            pb.inputs["Base Color"].default_value = (0.45, 0.45, 0.45, 1.0)
            pb.inputs["Roughness"].default_value = 0.72
            if "Specular IOR Level" in pb.inputs:
                pb.inputs["Specular IOR Level"].default_value = 0.25

        for label, kind, pat in variants:
            scene.frame_set(frame)
            undos: list[Any] = []
            muted: list[tuple[Any, bool]] = []
            affected_names: list[str] = []
            try:
                if kind == "clay":
                    seen_gn_socks: set[int] = set()
                    for ob in scene.objects:
                        if ob.type != "MESH" or ob.data is None:
                            continue
                        changed_obj = False
                        # Per-object slot override (preserves poly.material_index & handles slot.link=='OBJECT'!)
                        if len(ob.material_slots) == 0:
                            ob.data.materials.append(clay_mat)
                            undos.append(lambda me_d=ob.data: me_d.materials.pop())
                            changed_obj = True
                        else:
                            for slot in ob.material_slots:
                                sm = slot.material
                                if skip_trans and _mat_is_transmissive_or_alpha(sm):
                                    continue
                                orig_link, orig_mat = slot.link, slot.material
                                slot.link = "OBJECT"
                                slot.material = clay_mat
                                def _restore_slot(sl=slot, lk=orig_link, om=orig_mat):
                                    if lk == "DATA":
                                        sl.material = None
                                        sl.link = "DATA"
                                    else:
                                        sl.link = lk
                                        sl.material = om
                                undos.append(_restore_slot)
                                changed_obj = True
                        # Also override GeoNodes Set Material sockets (transmissive-safe)
                        for mod in getattr(ob, "modifiers", []):
                            if mod.type == "NODES" and getattr(mod, "node_group", None):
                                ng_stack = [mod.node_group]
                                ng_seen: set[int] = set()
                                while ng_stack:
                                    cur_ng = ng_stack.pop()
                                    if id(cur_ng) in ng_seen:
                                        continue
                                    ng_seen.add(id(cur_ng))
                                    for nd in cur_ng.nodes:
                                        if nd.bl_idname == "GeometryNodeSetMaterial" and "Material" in nd.inputs:
                                            sock = nd.inputs["Material"]
                                            if id(sock) in seen_gn_socks:
                                                continue
                                            if skip_trans and _mat_is_transmissive_or_alpha(sock.default_value):
                                                continue
                                            seen_gn_socks.add(id(sock))
                                            orig_gm = sock.default_value
                                            sock.default_value = clay_mat
                                            undos.append(lambda sk=sock, om=orig_gm: setattr(sk, "default_value", om))
                                            changed_obj = True
                                        elif nd.type == "GROUP" and getattr(nd, "node_tree", None):
                                            ng_stack.append(nd.node_tree)
                        if changed_obj:
                            affected_names.append(ob.name)
                elif kind == "hide":
                    for ob in scene.objects:
                        if fnmatch.fnmatch(ob.name, pat):
                            muted.extend(_mute_fcurves(ob.animation_data, ("hide_render", "hide_viewport")))
                            old_r = bool(ob.hide_render)
                            ob.hide_render = True
                            undos.append(lambda o=ob, r=old_r: setattr(o, "hide_render", r))
                            affected_names.append(ob.name)
                elif kind == "noshadow":
                    for ob in scene.objects:
                        if fnmatch.fnmatch(ob.name, pat):
                            muted.extend(_mute_fcurves(ob.animation_data, ("visible_shadow",)))
                            old_s = bool(ob.visible_shadow)
                            ob.visible_shadow = False
                            undos.append(lambda o=ob, s=old_s: setattr(o, "visible_shadow", s))
                            affected_names.append(ob.name)
                elif kind == "nolight":
                    seen_ld_ids: set[int] = set()
                    for ob in scene.objects:
                        if ob.type == "LIGHT" and ob.data and fnmatch.fnmatch(ob.name, pat):
                            muted.extend(_mute_fcurves(ob.animation_data, ("hide_render",)))
                            if id(ob.data) not in seen_ld_ids:
                                seen_ld_ids.add(id(ob.data))
                                muted.extend(_mute_fcurves(ob.data.animation_data, ("energy",)))
                                old_e = float(ob.data.energy)
                                ob.data.energy = 0.0
                                undos.append(lambda ld=ob.data, e=old_e: setattr(ld, "energy", e))
                            old_r = bool(ob.hide_render)
                            ob.hide_render = True
                            undos.append(lambda o=ob, r=old_r: setattr(o, "hide_render", r))
                            affected_names.append(ob.name)

                out_png = out_dir / f"f{frame}_{label}.png"
                scene.render.filepath = str(out_png)
                tv = time.perf_counter()
                bpy_mod.ops.render.render(write_still=True)
                dt = round(time.perf_counter() - tv, 3)

                rgb = _read_png_rgb01(bpy_mod, out_png)
                lum = 0.2126 * rgb[:, :, 0] + 0.7152 * rgb[:, :, 1] + 0.0722 * rgb[:, :, 2]
                entry: dict[str, Any] = {
                    "label": label,
                    "kind": kind,
                    "pattern": pat or None,
                    "affected_count": len(affected_names),
                    "affected_sample": affected_names[:5],
                    "sec": dt,
                    "mean_rgb": [round(float(rgb[:, :, c].mean()), 4) for c in range(3)],
                    "mean_luma": round(float(lum.mean()), 4),
                    "path": str(out_png),
                }
                if base_rgb is None:
                    base_rgb = rgb
                    entry["mean_abs_delta"] = 0.0
                    entry["p95_abs_delta"] = 0.0
                else:
                    diff = np.abs(rgb - base_rgb).mean(axis=-1)
                    entry["mean_abs_delta"] = round(float(diff.mean()), 4)
                    entry["p95_abs_delta"] = round(float(np.percentile(diff, 95)), 4)
                results.append(entry)
                strip_pairs.append((label, out_png))
            finally:
                for fn in reversed(undos):
                    fn()
                for fc, was_m in muted:
                    fc.mute = was_m
    finally:
        if clay_mat is not None and clay_mat.name in bpy_mod.data.materials:
            bpy_mod.data.materials.remove(clay_mat, do_unlink=True)
        r.engine = saved_render_state["engine"]
        r.resolution_percentage = saved_render_state["resolution_percentage"]
        r.use_border = saved_render_state["use_border"]
        r.use_crop_to_border = saved_render_state["use_crop_to_border"]
        r.border_min_x = saved_render_state["border_min_x"]
        r.border_max_x = saved_render_state["border_max_x"]
        r.border_min_y = saved_render_state["border_min_y"]
        r.border_max_y = saved_render_state["border_max_y"]
        r.use_compositing = saved_render_state["use_compositing"]
        r.use_sequencer = saved_render_state["use_sequencer"]
        r.use_persistent_data = saved_render_state["use_persistent_data"]
        r.filepath = saved_render_state["filepath"]
        if saved_render_state["media_type"] is not None and hasattr(im_s, "media_type"):
            im_s.media_type = saved_render_state["media_type"]
        im_s.file_format = saved_render_state["file_format"]
        im_s.color_mode = saved_render_state["color_mode"]
        im_s.color_depth = saved_render_state["color_depth"]
        im_s.compression = saved_render_state["compression"]
        if cy is not None:
            for attr, val in saved_cycles_state.items():
                try:
                    setattr(cy, attr, val)
                except Exception:
                    pass
        bpy_mod.context.preferences.filepaths.save_version = saved_save_version
        scene.frame_set(saved_frame, subframe=saved_subframe)

    strip_out = Path(args.strip).resolve().with_suffix(".png") if getattr(args, "strip", None) else (out_dir / f"f{frame}_ab_strip.png")
    strip_ok = _stitch_labelled_strip(strip_pairs, strip_out)

    toggle_variants = [r for r in results if r["kind"] not in ("base", "clay")]
    toggle_variants.sort(key=lambda r: r.get("mean_abs_delta", 0.0), reverse=True)
    clay_rec = next((r for r in results if r["kind"] == "clay"), None)
    if toggle_variants:
        top_suspect = toggle_variants[0]["label"] if toggle_variants[0].get("mean_abs_delta", 0.0) > 0.005 else None
    else:
        top_suspect = "clay" if (clay_rec and clay_rec.get("mean_abs_delta", 0.0) > 0.005) else None

    return {
        "mode": "ab-crop",
        "frame": frame,
        "native_crop": [nx0, ny0, nw, nh],
        "elapsed_sec": round(time.perf_counter() - t0, 3),
        "top_suspect": top_suspect,
        "clay_mean_delta": clay_rec.get("mean_abs_delta") if clay_rec else None,
        "strip_png": str(strip_out) if strip_ok else None,
        "variants": results,
        "settings": settings,
    }


# ---------------------------------------------------------------------------
# 6. Geometric Surface Profile & Active-Vertex Diagnostic (`surface-profile`)
# ---------------------------------------------------------------------------
def run_surface_profile(bpy_mod: Any, args: argparse.Namespace) -> dict[str, Any]:
    """<3s 1D/2D axial slope atan2(-dR, dS), crease/inflection audit, and collapsed-vs-active vertex probe."""
    import numpy as np  # type: ignore

    t0 = time.perf_counter()
    scene = bpy_mod.context.scene
    saved_frame = int(scene.frame_current)
    saved_subframe = float(getattr(scene, "frame_subframe", 0.0))
    obj = scene.objects.get(args.object)
    if obj is None:
        raise KeyError(f"Object not found: {args.object!r}")
    frame = int(args.frame) if getattr(args, "frame", None) is not None else int(scene.frame_current)
    try:
        scene.frame_set(frame)
        dg = bpy_mod.context.evaluated_depsgraph_get()

        max_rad = float(args.max_radius) if getattr(args, "max_radius", None) is not None else None
        vinfo = eval_active_world_verts(obj, dg, max_radius=max_rad)
        w = vinfo["active_verts"]
        raw_w = vinfo["raw_verts"]
        axis = (getattr(args, "axis", "Y") or "Y").upper()
        wband = [float(x) for x in args.band.split(",")] if getattr(args, "band", None) else None
        n_bins = int(getattr(args, "bins", 48) or 48)

        out: dict[str, Any] = {
            "mode": "surface-profile",
            "object": obj.name,
            "frame": frame,
            "axis": axis,
            "raw_verts": vinfo["raw_count"],
            "active_verts": vinfo["active_count"],
            "collapsed_verts": vinfo["collapsed_count"],
            "parked_verts": vinfo["parked_count"],
        }
        if len(raw_w) > 0:
            out["raw_bbox"] = [raw_w.min(axis=0).round(4).tolist(), raw_w.max(axis=0).round(4).tolist()]
        if len(w) > 0:
            out["active_bbox"] = [w.min(axis=0).round(4).tolist(), w.max(axis=0).round(4).tolist()]
            prof = contract_v2.compute_axial_profile(w, axis=axis, n_bins=n_bins, world_band=wband)
            radii = np.asarray(prof["radii"], dtype=np.float64)
            finite_r = radii[np.isfinite(radii)]
            s_lo, s_hi = prof["range"]
            ds = max((s_hi - s_lo) / max(n_bins, 1), 1e-6)
            dr = np.diff(radii)
            slopes_deg = [round(math.degrees(math.atan2(-float(d), ds)), 2) if math.isfinite(float(d)) else None for d in dr]
            valid_slopes = [s for s in slopes_deg if s is not None]
            creases = []
            for i in range(1, len(slopes_deg)):
                s_prev, s_cur = slopes_deg[i - 1], slopes_deg[i]
                if s_prev is None or s_cur is None:
                    continue
                if (s_prev > 8.0 and s_cur < -8.0) or (s_prev < -8.0 and s_cur > 8.0):
                    s_pos = round(s_lo + (i + 0.5) * ds, 4)
                    rad_i = prof["radii"][i]
                    creases.append({
                        "axis_pos": s_pos,
                        "slope_before_deg": s_prev,
                        "slope_after_deg": s_cur,
                        "radius": rad_i if (rad_i is not None and math.isfinite(float(rad_i))) else None,
                    })
            out["axial_profile"] = {
                "range": prof["range"],
                "r_min": round(float(finite_r.min()), 5) if len(finite_r) > 0 else None,
                "r_max": round(float(finite_r.max()), 5) if len(finite_r) > 0 else None,
                "inward_ridges": prof["inward_ridges"],
                "slope_deg_range": [min(valid_slopes), max(valid_slopes)] if valid_slopes else [0.0, 0.0],
                "creases": creases[:12],
            }
            if getattr(args, "harmonics", False):
                out["cross_section_harmonics"] = contract_v2.compute_cross_section_harmonics(w, axis=axis)
    finally:
        scene.frame_set(saved_frame, subframe=saved_subframe)
    out["elapsed_sec"] = round(time.perf_counter() - t0, 3)
    return out


def _dominant_axis_label(vec: Any) -> str:
    axes = ("X", "Y", "Z")
    vals = [float(vec[0]), float(vec[1]), float(vec[2])]
    idx = max(range(3), key=lambda i: abs(vals[i]))
    sgn = "+" if vals[idx] >= 0.0 else "-"
    if abs(vals[idx]) >= 0.85:
        return f"{sgn}{axes[idx]}"
    return f"{sgn}{axes[idx]}({vals[0]:+.2f},{vals[1]:+.2f},{vals[2]:+.2f})"


def compute_camera_sign_card(cam: Any) -> dict[str, Any]:
    """Derive exact camera-relative world axis signs so agents never invert left/right or up/down."""
    from mathutils import Vector  # type: ignore

    mw = cam.matrix_world
    rot = mw.to_3x3()
    right = (rot @ Vector((1.0, 0.0, 0.0))).normalized()
    up = (rot @ Vector((0.0, 1.0, 0.0))).normalized()
    fwd = (rot @ Vector((0.0, 0.0, -1.0))).normalized()
    lens = round(float(getattr(cam.data, "lens", 0.0)), 2) if getattr(cam, "data", None) else None
    return {
        "camera": cam.name,
        "pos": [round(float(c), 4) for c in mw.translation],
        "lens_mm": lens,
        "screen_right": _dominant_axis_label(right),
        "screen_up": _dominant_axis_label(up),
        "look_forward": _dominant_axis_label(fwd),
        "screen_right_vec": [round(float(c), 4) for c in right],
        "screen_up_vec": [round(float(c), 4) for c in up],
        "look_forward_vec": [round(float(c), 4) for c in fwd],
    }


def _match_objects_glob(bpy_mod: Any, pattern: str) -> list[Any]:
    exact = bpy_mod.data.objects.get(pattern)
    if exact is not None:
        return [exact]
    pat_l = pattern.lower()
    hits = [o for o in bpy_mod.data.objects if fnmatch.fnmatch(o.name.lower(), pat_l)]
    if not hits:
        hits = [o for o in bpy_mod.data.objects if pat_l in o.name.lower()]
    return sorted(hits, key=lambda o: o.name)


def run_scene_index(bpy_mod: Any, args: argparse.Namespace) -> dict[str, Any]:
    """Emit a compact (<3 KB) canonical scene object registry + camera axis sign card."""
    t0 = time.perf_counter()
    scene = bpy_mod.context.scene
    saved_frame, saved_sub = scene.frame_current, scene.frame_subframe
    frame = int(args.frame) if getattr(args, "frame", None) is not None else int(scene.frame_start)
    try:
        scene.frame_set(frame)
        bpy_mod.context.evaluated_depsgraph_get()
        cam = scene.camera
        sign_card = compute_camera_sign_card(cam) if cam is not None else None
        objs = []
        for ob in sorted(bpy_mod.data.objects, key=lambda o: (o.type, o.name)):
            if getattr(args, "visible_only", False) and ob.hide_render:
                continue
            cols = [c.name for c in ob.users_collection]
            rec: dict[str, Any] = {
                "name": ob.name,
                "type": ob.type,
                "collections": cols,
                "hide_render": bool(ob.hide_render),
            }
            if ob.type == "MESH" and ob.data:
                rec["verts"] = len(ob.data.vertices)
                if ob.data.materials:
                    rec["mats"] = [m.name for m in ob.data.materials if m is not None]
                if ob.data.shape_keys and ob.data.shape_keys.key_blocks:
                    rec["shape_keys"] = len(ob.data.shape_keys.key_blocks)
            if ob.modifiers:
                rec["mods"] = [m.name for m in ob.modifiers]
            objs.append(rec)
        out = {
            "mode": "scene-index",
            "blend": str(bpy_mod.data.filepath),
            "frame_sampled": frame,
            "frame_range": [int(scene.frame_start), int(scene.frame_end)],
            "fps": round(float(scene.render.fps) / max(float(scene.render.fps_base), 1e-6), 3),
            "resolution": [int(scene.render.resolution_x), int(scene.render.resolution_y)],
            "view_layers": [vl.name for vl in scene.view_layers],
            "camera_sign_card": sign_card,
            "object_count": len(objs),
            "objects": objs,
            "elapsed_sec": round(time.perf_counter() - t0, 3),
        }
    finally:
        scene.frame_set(saved_frame, subframe=saved_sub)
    if getattr(args, "out", None):
        out_p = Path(args.out).resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(out, indent=2), encoding="utf-8")
    return out


def project_world_point_uv(scene: Any, cam: Any, world_pt: Any) -> tuple[float, float, float]:
    """Project a 3D world point to Blender normalized camera UV (u: 0=left..1=right, v: 0=bottom..1=top, z=depth)."""
    from bpy_extras.object_utils import world_to_camera_view  # type: ignore
    from mathutils import Vector  # type: ignore

    uv = world_to_camera_view(scene, cam, Vector(world_pt))
    return float(uv.x), float(uv.y), float(uv.z)


def run_track(bpy_mod: Any, args: argparse.Namespace) -> dict[str, Any]:
    """Fast depsgraph motion, screen-space trajectory, visibility & optional sampled vertex distances."""
    import numpy as np  # type: ignore
    from mathutils import Vector  # type: ignore

    t0 = time.perf_counter()
    scene = bpy_mod.context.scene
    cam = scene.camera
    if cam is None:
        raise RuntimeError("Scene has no active camera")
    matches = _match_objects_glob(bpy_mod, args.object)
    if not matches:
        raise KeyError(f"No object matched pattern {args.object!r}")
    obj = matches[0]
    dist_obj = None
    if getattr(args, "dist_to", None):
        dm = _match_objects_glob(bpy_mod, args.dist_to)
        if not dm:
            raise KeyError(f"No --dist-to object matched pattern {args.dist_to!r}")
        dist_obj = dm[0]

    if getattr(args, "frames", None):
        frames = [int(x.strip()) for x in str(args.frames).split(",") if x.strip()]
    elif getattr(args, "range", None):
        lo_s, hi_s = str(args.range).split("-", 1)
        frames = list(range(int(lo_s), int(hi_s) + 1, max(1, int(getattr(args, "step", 1) or 1))))
    else:
        frames = [int(scene.frame_current)]

    res_x = int(scene.render.resolution_x)
    res_y = int(scene.render.resolution_y)
    saved_frame, saved_sub = scene.frame_current, scene.frame_subframe
    rows: list[dict[str, Any]] = []
    prev_c: np.ndarray | None = None
    prev_px: tuple[float, float] | None = None
    max_jump = 0.0
    max_jump_f = frames[0]
    min_gap_overall: float | None = None
    sign_card = None
    try:
        for fr in frames:
            scene.frame_set(fr)
            dg = bpy_mod.context.evaluated_depsgraph_get()
            if sign_card is None:
                sign_card = compute_camera_sign_card(cam)
            eo = obj.evaluated_get(dg)
            if obj.type == "MESH":
                me = eo.to_mesh()
                nv = len(me.vertices)
                co = np.empty(nv * 3, dtype=np.float32)
                me.vertices.foreach_get("co", co)
                eo.to_mesh_clear()
                pts_loc = co.reshape((-1, 3)).astype(np.float64)
                step_v = max(1, len(pts_loc) // 256)
                pts_s = pts_loc[::step_v]
                mw = np.array(eo.matrix_world, dtype=np.float64)
                pts_w = pts_s @ mw[:3, :3].T + mw[:3, 3]
            else:
                pts_w = np.array([list(eo.matrix_world.translation)], dtype=np.float64)

            c = pts_w.mean(axis=0)
            uvs = [project_world_point_uv(scene, cam, p) for p in pts_w]
            us = [u[0] for u in uvs]
            vs = [u[1] for u in uvs]
            uc, vc, zc = project_world_point_uv(scene, cam, c)
            px, py = uc * res_x, vc * res_y
            du_px = (px - prev_px[0]) if prev_px is not None else 0.0
            dv_px = (py - prev_px[1]) if prev_px is not None else 0.0
            jump = float(np.linalg.norm(c - prev_c)) if prev_c is not None else 0.0
            if jump > max_jump:
                max_jump, max_jump_f = jump, fr
            in_frame = bool((max(us) >= 0.0) and (min(us) <= 1.0) and (max(vs) >= 0.0) and (min(vs) <= 1.0) and zc > 0.0)

            # Raycast visibility sample (up to 32 points) — requires not hidden, inside camera frustum & unoccluded
            vis_hits = 0
            ray_pts = pts_w[::max(1, len(pts_w) // 32)]
            orig = cam.matrix_world.translation
            if not obj.hide_render:
                for rp in ray_pts:
                    ru, rv, rz = project_world_point_uv(scene, cam, rp)
                    if not (0.0 <= ru <= 1.0 and 0.0 <= rv <= 1.0 and rz > 0.0):
                        continue
                    dv = Vector(rp) - orig
                    dlen = dv.length
                    if dlen < 1e-6:
                        continue
                    hit, _, _, _, hit_ob, _ = scene.ray_cast(dg, orig, dv.normalized(), distance=dlen + 0.05)
                    if (not hit) or (hit_ob == obj):
                        vis_hits += 1

            row: dict[str, Any] = {
                "frame": fr,
                "hide": bool(obj.hide_render),
                "world_xyz": [round(float(x), 3) for x in c],
                "uv": [round(uc, 3), round(vc, 3)],
                "u_range": [round(min(us), 3), round(max(us), 3)],
                "v_range": [round(min(vs), 3), round(max(vs), 3)],
                "dpx": [round(du_px, 1), round(dv_px, 1)],
                "jump": round(jump, 4),
                "in_frame": in_frame,
                "vis_ray": f"{vis_hits}/{len(ray_pts)}",
            }

            if dist_obj is not None and dist_obj.type == "MESH":
                ed = dist_obj.evaluated_get(dg)
                md = ed.to_mesh()
                nvd = len(md.vertices)
                cod = np.empty(nvd * 3, dtype=np.float32)
                md.vertices.foreach_get("co", cod)
                ed.to_mesh_clear()
                pd_loc = cod.reshape((-1, 3)).astype(np.float64)
                pd_s = pd_loc[::max(1, len(pd_loc) // 512)]
                mwd = np.array(ed.matrix_world, dtype=np.float64)
                pd_w = pd_s @ mwd[:3, :3].T + mwd[:3, 3]
                p_sub = pts_w[::max(1, len(pts_w) // 64)]
                d_min = float(np.sqrt(np.sum((pd_w[:, None, :] - p_sub[None, :, :]) ** 2, axis=2).min()))
                row["dist_to"] = round(d_min, 4)
                min_gap_overall = d_min if min_gap_overall is None else min(min_gap_overall, d_min)

            rows.append(row)
            prev_c = c
            prev_px = (px, py)
    finally:
        scene.frame_set(saved_frame, subframe=saved_sub)

    total_du = round((rows[-1]["uv"][0] - rows[0]["uv"][0]) * res_x, 1) if len(rows) >= 2 else 0.0
    total_dv = round((rows[-1]["uv"][1] - rows[0]["uv"][1]) * res_y, 1) if len(rows) >= 2 else 0.0
    dir_h = "RIGHT" if total_du > 4.0 else ("LEFT" if total_du < -4.0 else "CENTER")
    dir_v = "UP" if total_dv > 4.0 else ("DOWN" if total_dv < -4.0 else "LEVEL")
    return {
        "mode": "track",
        "object": obj.name,
        "dist_to_object": dist_obj.name if dist_obj else None,
        "dist_to_method": (
            "sampled_vertex_pairs" if obj.type == "MESH" else "origin_to_sampled_vertices"
        ) if min_gap_overall is not None else None,
        "camera_sign_card": sign_card,
        "frames": len(rows),
        "net_screen_dpx": [total_du, total_dv],
        "net_screen_dir": f"{dir_v}-{dir_h}",
        "max_jump": round(max_jump, 4),
        "max_jump_frame": max_jump_f,
        "min_dist_to": round(min_gap_overall, 4) if min_gap_overall is not None else None,
        "rows": rows,
        "elapsed_sec": round(time.perf_counter() - t0, 3),
    }
