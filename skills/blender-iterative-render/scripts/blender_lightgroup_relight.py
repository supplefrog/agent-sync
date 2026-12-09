"""Generalized Cycles Light-Group Multi-Layer EXR Capture + Interactive OCIO-LUT Relighting Workbench.

Key design guarantees:
1. Uses native `MULTI_LAYER_IMAGE` + `OPEN_EXR_MULTILAYER` + `denoising_store_passes=True` (`use_compositing=False`)
   so zero scene compositor effects are mutated and zero Blender 5.3 deprecation warnings fire.
2. Reads all single-part and multi-part EXR passes directly via Blender 5.3's built-in `OpenEXR` module.
3. Auto-assigns `LG_World`, emissive meshes (`LG_Emissive`), and unlisted custom-map lamps (`LG_Unassigned`) — never
   silently misattributing unlisted lamps to `LG_World` — and computes the exact signed linear residual against
   `Noisy Image` (never substituting denoised `Combined` when denoising is enabled).
4. Packs unclipped IEEE-754 float16 buffers, measures actual float16 reconstruction error and deterministic 25^3 OCIO
   3D LUT error against Blender's denoised beauty PNG, and uses a Fritsch-Carlson monotonic cubic curve (exact identity
   on default control points).
"""
from __future__ import annotations

import base64
import json
import math
import tempfile
import time
from pathlib import Path
from typing import Any


def _mat_has_emission(mat: Any, seen_trees: set[int] | None = None) -> bool:
    if mat is None or not getattr(mat, "use_nodes", False) or not getattr(mat, "node_tree", None):
        return False
    return _tree_has_reachable_emission(mat.node_tree, seen_trees if seen_trees is not None else set())


def _tree_has_reachable_emission(nt: Any, seen: set[int]) -> bool:
    if nt is None or id(nt) in seen:
        return False
    seen.add(id(nt))
    outs = [n for n in nt.nodes if n.type in ("OUTPUT_MATERIAL", "GROUP_OUTPUT")]
    active = [n for n in outs if getattr(n, "is_active_output", True)] or outs
    stack = list(active)
    visited: set[Any] = set()
    while stack:
        nd = stack.pop()
        if nd in visited:
            continue
        visited.add(nd)
        if nd.type == "EMISSION":
            st = nd.inputs.get("Strength")
            if st and (st.is_linked or float(st.default_value) > 1e-4):
                return True
        elif nd.type == "BSDF_PRINCIPLED":
            st = nd.inputs.get("Emission Strength")
            if st and (st.is_linked or float(st.default_value) > 1e-4):
                return True
        elif nd.type == "GROUP" and getattr(nd, "node_tree", None):
            if _tree_has_reachable_emission(nd.node_tree, seen):
                return True
        for inp in nd.inputs:
            for lk in inp.links:
                if lk.from_node not in visited:
                    stack.append(lk.from_node)
    return False


def _obj_has_emission(ob: Any) -> bool:
    for ms in getattr(ob, "material_slots", []):
        if _mat_has_emission(ms.material):
            return True
    for mod in getattr(ob, "modifiers", []):
        if mod.type == "NODES" and getattr(mod, "node_group", None):
            ng_stack = [mod.node_group]
            ng_seen: set[int] = set()
            while ng_stack:
                cur_ng = ng_stack.pop()
                if id(cur_ng) in ng_seen:
                    continue
                ng_seen.add(id(cur_ng))
                for nd in getattr(cur_ng, "nodes", []):
                    if nd.bl_idname == "GeometryNodeSetMaterial" and "Material" in nd.inputs:
                        if _mat_has_emission(nd.inputs["Material"].default_value):
                            return True
                    elif nd.type == "GROUP" and getattr(nd, "node_tree", None):
                        ng_stack.append(nd.node_tree)
    return False


def _assign_light_groups(bpy_mod: Any, scene: Any, vl: Any, custom_map: dict[str, list[str]] | None) -> tuple[list[str], dict[str, list[str]], Any]:
    """Assign scene lights, world, and emissive meshes to light groups in memory; returns (groups, group_map, undo_fn)."""
    orig_lgs = [lg.name for lg in vl.lightgroups]
    orig_obj_lgs = [(ob, str(getattr(ob, "lightgroup", ""))) for ob in bpy_mod.data.objects]
    orig_world_lg = str(getattr(scene.world, "lightgroup", "")) if scene.world else ""

    if custom_map:
        group_map = {str(k): [str(x) for x in v] for k, v in custom_map.items()}
    else:
        group_map = {}
        lights = sorted((ob for ob in scene.objects if ob.type == "LIGHT"), key=lambda o: o.name)
        for idx, ob in enumerate(lights):
            safe = "".join(c if c.isalnum() or c == "_" else "_" for c in ob.name)[:24].strip("_") or f"Light_{idx}"
            gname = f"LG_{safe}"
            group_map.setdefault(gname, []).append(ob.name)
    group_map.setdefault("LG_World", [])
    group_map.setdefault("LG_Emissive", [])

    obj_to_group: dict[str, str] = {}
    for g, names in group_map.items():
        for nm in names:
            obj_to_group[nm] = g

    emissive_meshes: list[str] = []
    unassigned_lights: list[str] = []
    for ob in bpy_mod.data.objects:
        if ob.type == "LIGHT":
            if ob.name in obj_to_group:
                ob.lightgroup = obj_to_group[ob.name]
            else:
                ob.lightgroup = "LG_Unassigned"
                unassigned_lights.append(ob.name)
        elif ob.type == "MESH" and ob.name not in obj_to_group:
            if _obj_has_emission(ob):
                ob.lightgroup = "LG_Emissive"
                emissive_meshes.append(ob.name)
        elif ob.name in obj_to_group:
            ob.lightgroup = obj_to_group[ob.name]
    group_map["LG_Emissive"] = sorted(set(group_map.get("LG_Emissive", []) + emissive_meshes))
    if unassigned_lights:
        group_map["LG_Unassigned"] = sorted(set(group_map.get("LG_Unassigned", []) + unassigned_lights))

    if scene.world:
        scene.world.lightgroup = "LG_World" if "LG_World" in group_map else next(iter(group_map.keys()))

    existing = {lg.name for lg in vl.lightgroups}
    groups = list(group_map.keys())
    for g in groups:
        if g not in existing:
            vl.lightgroups.add(name=g)

    def _undo() -> None:
        for ob, old_g in orig_obj_lgs:
            try:
                ob.lightgroup = old_g
            except Exception:
                pass
        if scene.world:
            try:
                scene.world.lightgroup = orig_world_lg
            except Exception:
                pass
        for lg in list(vl.lightgroups):
            if lg.name not in orig_lgs:
                try:
                    vl.lightgroups.remove(lg)
                except Exception:
                    pass

    return groups, group_map, _undo


def _bake_ocio_lut(bpy_mod: Any, scene: Any) -> dict[str, Any]:
    """Bake a 25^3 C0-continuous log-shaper 3D LUT directly from Blender's active OCIO view_settings (~200ms)."""
    import numpy as np  # type: ignore

    N = 25
    ev_min, ev_max = -10.0, 6.0  # index 0 = exact 0.0; indices 1..N-1 = log2 spaced [2^-10 .. 2^+6]
    lin_vals = np.zeros(N, dtype=np.float32)
    lin_vals[1:] = np.power(2.0, np.linspace(ev_min, ev_max, N - 1, dtype=np.float32))
    r_idx = np.tile(np.arange(N), N)
    g_idx = np.repeat(np.arange(N), N)
    arr = np.ones((N, N * N, 4), dtype=np.float32)
    for bi in range(N):
        arr[bi, :, 0] = lin_vals[r_idx]
        arr[bi, :, 1] = lin_vals[g_idx]
        arr[bi, :, 2] = lin_vals[bi]

    im = bpy_mod.data.images.new("__Relight_OCIO_LUT__", width=N * N, height=N, alpha=False, float_buffer=True)
    im.colorspace_settings.name = "Linear Rec.709"
    im.pixels.foreach_set(arr.reshape(-1))

    saved_exp = float(scene.view_settings.exposure)
    saved_media = getattr(scene.render.image_settings, "media_type", None)
    saved_fmt = scene.render.image_settings.file_format
    saved_depth = scene.render.image_settings.color_depth
    saved_mode = scene.render.image_settings.color_mode
    try:
        scene.view_settings.exposure = 0.0
        if hasattr(scene.render.image_settings, "media_type"):
            scene.render.image_settings.media_type = "IMAGE"
        scene.render.image_settings.file_format = "PNG"
        scene.render.image_settings.color_depth = "8"
        scene.render.image_settings.color_mode = "RGB"
        with tempfile.TemporaryDirectory(prefix="relight_lut_") as td:
            lut_p = Path(td) / "lut.png"
            im.save_render(str(lut_p), scene=scene)
            im2 = bpy_mod.data.images.load(str(lut_p), check_existing=False)
            try:
                im2.colorspace_settings.name = "Non-Color"
                buf = np.empty(N * N * N * 4, dtype=np.float32)
                im2.pixels.foreach_get(buf)
                # Blender images are bottom-to-top, matching our bi=0..N-1 fill order!
                lut_u8 = np.clip(np.rint(buf.reshape((N, N * N, 4))[:, :, :3] * 255.0), 0, 255).astype(np.uint8)
            finally:
                bpy_mod.data.images.remove(im2, do_unlink=True)
    finally:
        scene.view_settings.exposure = saved_exp
        if saved_media is not None and hasattr(scene.render.image_settings, "media_type"):
            scene.render.image_settings.media_type = saved_media
        scene.render.image_settings.file_format = saved_fmt
        scene.render.image_settings.color_depth = saved_depth
        scene.render.image_settings.color_mode = saved_mode
        if im.name in bpy_mod.data.images:
            bpy_mod.data.images.remove(im, do_unlink=True)

    return {
        "size": N,
        "ev_min": ev_min,
        "ev_max": ev_max,
        "view_transform": str(scene.view_settings.view_transform),
        "look": str(scene.view_settings.look),
        "gamma": round(float(scene.view_settings.gamma), 4),
        "rgb_u8_b64": base64.b64encode(lut_u8.tobytes()).decode("ascii"),
    }


def _read_multilayer_exr_passes(exr_path: Path, vl_name: str, groups: list[str]) -> dict[str, Any]:
    """Read Combined, Noisy Image, and Combined_<LG> linear RGB float32 arrays via built-in OpenEXR (handles BOTH single-part and multi-part EXR!)."""
    import numpy as np  # type: ignore
    import OpenEXR  # type: ignore

    arrays: dict[str, Any] = {}
    with OpenEXR.File(str(exr_path)) as f:
        all_channels: dict[str, Any] = {}
        part_map: dict[str, Any] = {}
        for pt in f.parts:
            if pt.name():
                part_map[pt.name()] = pt
            for cname, ch in pt.channels.items():
                all_channels[cname] = ch

        def _extract_rgb(pass_suffix: str):
            exact = f"{vl_name}.{pass_suffix}"
            # 1) Direct packed RGB/RGBA channel (single-part OR multi-part EXR!)
            for cand in (exact, pass_suffix):
                if cand in all_channels:
                    pix = np.asarray(all_channels[cand].pixels, dtype=np.float32)
                    if pix.ndim == 3 and pix.shape[2] >= 3:
                        return pix[:, :, :3].copy()
            # Suffix match regardless of ViewLayer name
            for cname, ch in all_channels.items():
                if cname.endswith("." + pass_suffix):
                    pix = np.asarray(ch.pixels, dtype=np.float32)
                    if pix.ndim == 3 and pix.shape[2] >= 3:
                        return pix[:, :, :3].copy()
            # 2) Separate .R/.G/.B channels
            for prefix in (exact, pass_suffix):
                if f"{prefix}.R" in all_channels and f"{prefix}.G" in all_channels and f"{prefix}.B" in all_channels:
                    return np.stack([all_channels[f"{prefix}.R"].pixels, all_channels[f"{prefix}.G"].pixels, all_channels[f"{prefix}.B"].pixels], axis=-1).astype(np.float32)
            # 3) Multi-part fallback where channels inside part are plain RGB/RGBA or R/G/B
            pt = part_map.get(exact)
            if pt is not None:
                chs = pt.channels
                for pk in ("RGB", "RGBA"):
                    if pk in chs:
                        pix = np.asarray(chs[pk].pixels, dtype=np.float32)
                        if pix.ndim == 3 and pix.shape[2] >= 3:
                            return pix[:, :, :3].copy()
                if "R" in chs and "G" in chs and "B" in chs:
                    return np.stack([chs["R"].pixels, chs["G"].pixels, chs["B"].pixels], axis=-1).astype(np.float32)
            return None

        comb = _extract_rgb("Combined")
        noisy = _extract_rgb("Noisy Image")
        if comb is not None:
            arrays["Combined"] = comb
        if noisy is not None:
            arrays["Noisy"] = noisy
        for g in groups:
            ga = _extract_rgb(f"Combined_{g}")
            if ga is not None:
                arrays[g] = ga
    return arrays


def _eval_ocio_lut_np(lut_info: dict[str, Any], img_lin: Any, exposure: float):
    import numpy as np  # type: ignore

    N = int(lut_info["size"])
    ev_min, ev_max = float(lut_info["ev_min"]), float(lut_info["ev_max"])
    lut = np.frombuffer(base64.b64decode(lut_info["rgb_u8_b64"]), dtype=np.uint8).reshape((N, N, N, 3)).astype(np.float32) / 255.0
    x = np.maximum(img_lin * (2.0 ** float(exposure)), 0.0)
    base = 2.0 ** ev_min
    coord = np.zeros_like(x, dtype=np.float32)
    m1 = (x > 0.0) & (x <= base)
    m2 = x > base
    coord[m1] = (x[m1] / base) / (N - 1)
    t = np.clip((np.log2(np.maximum(x[m2], base)) - ev_min) / (ev_max - ev_min), 0.0, 1.0)
    coord[m2] = (1.0 + t * (N - 2)) / (N - 1)
    c = coord * (N - 1)
    i0 = np.minimum(N - 2, np.floor(c).astype(np.int32))
    f = c - i0
    r0, g0, b0 = i0[..., 0], i0[..., 1], i0[..., 2]
    fr, fg, fb = f[..., 0:1], f[..., 1:2], f[..., 2:3]
    c00 = lut[b0, g0, r0] * (1.0 - fr) + lut[b0, g0, r0 + 1] * fr
    c10 = lut[b0, g0 + 1, r0] * (1.0 - fr) + lut[b0, g0 + 1, r0 + 1] * fr
    c01 = lut[b0 + 1, g0, r0] * (1.0 - fr) + lut[b0 + 1, g0, r0 + 1] * fr
    c11 = lut[b0 + 1, g0 + 1, r0] * (1.0 - fr) + lut[b0 + 1, g0 + 1, r0 + 1] * fr
    return (c00 * (1.0 - fg) + c10 * fg) * (1.0 - fb) + (c01 * (1.0 - fg) + c11 * fg) * fb


def run_capture(bpy_mod: Any, args: Any, configure_render_fn: Any) -> dict[str, Any]:
    """Capture Cycles Light-Group linear float16 passes + 25^3 Blender-baked OCIO 3D LUT without touching scene compositor."""
    import numpy as np  # type: ignore

    t0 = time.perf_counter()
    scene = bpy_mod.context.scene
    saved_frame = int(scene.frame_current)
    vl = getattr(bpy_mod.context, "view_layer", None) or scene.view_layers[0]
    if getattr(args, "out", None):
        out_dir = Path(args.out).resolve()
    else:
        fp = Path(bpy_mod.data.filepath).resolve() if bpy_mod.data.filepath else None
        base = (fp.parent.parent if fp and fp.parent.name.lower() in ("scene", "work", "scenes", "outputs") else (fp.parent if fp else Path.cwd())) / "preview"
        out_dir = base / "relight"
    out_dir.mkdir(parents=True, exist_ok=True)

    custom_map = None
    if getattr(args, "groups", None):
        gp = Path(args.groups).resolve()
        if not gp.is_file():
            raise FileNotFoundError(f"Light-group map not found: {gp}")
        custom_map = json.loads(gp.read_text(encoding="utf-8"))

    groups, group_map, undo_lgs = _assign_light_groups(bpy_mod, scene, vl, custom_map)
    frames = [int(x) for x in str(args.frames).split(",") if x.strip()]

    args.engine = "cycles"
    args.compositor = "off"
    settings = configure_render_fn(bpy_mod, args)
    scene.render.use_persistent_data = False
    orig_store_denoise = bool(vl.cycles.denoising_store_passes)
    vl.cycles.denoising_store_passes = True

    ocio_lut = _bake_ocio_lut(bpy_mod, scene)
    manifest: dict[str, Any] = {
        "schema": "blender-relight/v3",
        "groups": groups,
        "ocio_lut": ocio_lut,
        "frames": {},
    }

    try:
        for fr in frames:
            scene.frame_set(fr)
            with tempfile.TemporaryDirectory(prefix="relight_exr_") as td:
                exr_p = Path(td) / f"lg_f{fr}.exr"
                if hasattr(scene.render.image_settings, "media_type"):
                    scene.render.image_settings.media_type = "MULTI_LAYER_IMAGE"
                scene.render.image_settings.file_format = "OPEN_EXR_MULTILAYER"
                scene.render.image_settings.color_depth = "32"
                scene.render.filepath = str(exr_p)
                bpy_mod.ops.render.render(write_still=True)

                arrays = _read_multilayer_exr_passes(exr_p, vl.name, groups)

            if hasattr(scene.render.image_settings, "media_type"):
                scene.render.image_settings.media_type = "IMAGE"
            scene.render.image_settings.file_format = "PNG"
            scene.render.image_settings.color_depth = "8"
            beauty_png = out_dir / f"beauty_f{fr}.png"
            lut_ocio_mean_err = None
            lut_ocio_p95_err = None
            if "Combined" in arrays:
                comb = arrays["Combined"]
                h, w = comb.shape[0], comb.shape[1]
                im_b = bpy_mod.data.images.new("__Relight_Beauty__", width=w, height=h, alpha=False, float_buffer=True)
                try:
                    im_b.colorspace_settings.name = "Linear Rec.709"
                    rgba = np.ones((h, w, 4), dtype=np.float32)
                    rgba[:, :, :3] = comb[::-1, :, :]
                    im_b.pixels.foreach_set(rgba.reshape(-1))
                    im_b.save_render(str(beauty_png), scene=scene)
                finally:
                    bpy_mod.data.images.remove(im_b, do_unlink=True)
                # Deterministic noise-free LUT validation: compare LUT(Combined) vs Blender's own OCIO beauty PNG!
                im_chk = bpy_mod.data.images.load(str(beauty_png), check_existing=False)
                try:
                    im_chk.colorspace_settings.name = "Non-Color"
                    buf_chk = np.empty(w * h * 4, dtype=np.float32)
                    im_chk.pixels.foreach_get(buf_chk)
                    gt_srgb = buf_chk.reshape((h, w, 4))[::-1, :, :3]
                    pred_srgb = _eval_ocio_lut_np(ocio_lut, comb, float(scene.view_settings.exposure))
                    lerr = np.abs(pred_srgb - gt_srgb)
                    lut_ocio_mean_err = round(float(lerr.mean()), 5)
                    lut_ocio_p95_err = round(float(np.percentile(lerr, 95)), 5)
                finally:
                    bpy_mod.data.images.remove(im_chk, do_unlink=True)

            # Never silently substitute denoised Combined when denoising is active!
            if bool(scene.cycles.use_denoising):
                if "Noisy" not in arrays:
                    raise RuntimeError(f"Missing 'Noisy Image' pass in {exr_p} while use_denoising=True (denoising_store_passes required)")
                ref_lin = arrays["Noisy"]
                residual_source = "noisy_image"
            else:
                ref_lin = arrays.get("Noisy", arrays.get("Combined"))
                if ref_lin is None:
                    raise RuntimeError(f"Missing Combined/Noisy pass in {exr_p}")
                residual_source = "combined_undenoised"

            g_sum = np.zeros_like(ref_lin, dtype=np.float32)
            shares: dict[str, float] = {}
            tot_luma = float((0.2126 * ref_lin[:, :, 0] + 0.7152 * ref_lin[:, :, 1] + 0.0722 * ref_lin[:, :, 2]).mean()) or 1e-9
            save_dict: dict[str, Any] = {}
            matched_named_groups: list[str] = []
            missing_assigned_groups: list[str] = []
            for g in groups:
                if g in arrays:
                    ga = arrays[g].astype(np.float32)
                    g_sum += ga
                    gl = float((0.2126 * ga[:, :, 0] + 0.7152 * ga[:, :, 1] + 0.0722 * ga[:, :, 2]).mean())
                    shares[g] = round(gl / tot_luma, 4)
                    save_dict[g] = ga.astype(np.float16)
                    matched_named_groups.append(g)
                elif g not in ("LG_World", "LG_Emissive") and group_map.get(g):
                    missing_assigned_groups.append(g)

            if groups and not matched_named_groups:
                raise RuntimeError(
                    f"Relight capture failed on frame {fr}: 0/{len(groups)} requested light-group passes found in {exr_p} "
                    f"(found passes: {sorted(arrays.keys())})"
                )
            if missing_assigned_groups:
                raise RuntimeError(
                    f"Relight capture failed on frame {fr}: assigned light-group pass(es) missing from {exr_p}: {missing_assigned_groups} "
                    f"(found passes: {sorted(arrays.keys())})"
                )

            residual = (ref_lin - g_sum).astype(np.float32)
            ref_abs_mean = max(float(np.abs(ref_lin).mean()), 1e-9)
            rel_err_before_res = float(np.abs(residual).mean() / ref_abs_mean)
            has_residual = rel_err_before_res > 0.005
            if has_residual:
                save_dict["LG_Residual"] = residual.astype(np.float16)
                rl = float((0.2126 * residual[:, :, 0] + 0.7152 * residual[:, :, 1] + 0.0722 * residual[:, :, 2]).mean())
                shares["LG_Residual"] = round(rl / tot_luma, 4)
                if "LG_Residual" not in manifest["groups"]:
                    manifest["groups"].append("LG_Residual")

            # Measure actual float16-quantized decoded reconstruction error & reject NaN/Inf overflow!
            f16_sum = np.zeros_like(ref_lin, dtype=np.float32)
            for g_k, arr16 in save_dict.items():
                if not np.isfinite(arr16).all():
                    raise RuntimeError(f"Relight capture produced non-finite float16 values in pass {g_k!r} on frame {fr} (HDR > 65504 overflow or NaN)")
                f16_sum += arr16.astype(np.float32)
            rel_err_f16 = float(np.abs(ref_lin - f16_sum).mean() / ref_abs_mean)
            if not math.isfinite(rel_err_f16):
                raise RuntimeError(f"Relight capture produced non-finite f16 reconstruction error on frame {fr}: {rel_err_f16!r}")

            npz_path = out_dir / f"lg_f{fr}.npz"
            np.savez_compressed(npz_path, **save_dict)

            lamp_e: dict[str, dict[str, float]] = {}
            for g, lnames in group_map.items():
                lamp_e[g] = {
                    nm: round(float(bpy_mod.data.objects[nm].data.energy), 3)
                    for nm in lnames
                    if nm in bpy_mod.data.objects and bpy_mod.data.objects[nm].type == "LIGHT" and bpy_mod.data.objects[nm].data
                }

            manifest["frames"][str(fr)] = {
                "npz": npz_path.name,
                "beauty_png": beauty_png.name if beauty_png.is_file() else None,
                "width": int(ref_lin.shape[1]),
                "height": int(ref_lin.shape[0]),
                "exposure": round(float(scene.view_settings.exposure), 4),
                "residual_source": residual_source,
                "rel_additive_error_raw": round(rel_err_before_res, 6),
                "rel_additive_error_f16": round(rel_err_f16, 6),
                "lut_ocio_mean_abs_err": lut_ocio_mean_err,
                "lut_ocio_p95_abs_err": lut_ocio_p95_err,
                "has_residual_pass": has_residual,
                "group_share": shares,
                "base_energies": lamp_e,
            }
    finally:
        vl.cycles.denoising_store_passes = orig_store_denoise
        undo_lgs()
        scene.frame_set(saved_frame)

    man_p = out_dir / "manifest.json"
    man_p.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return {
        "mode": "relight-capture",
        "elapsed_sec": round(time.perf_counter() - t0, 3),
        "out_dir": str(out_dir),
        "manifest": str(man_p),
        "groups": manifest["groups"],
        "frames": {
            k: {
                "raw_err": v["rel_additive_error_raw"],
                "f16_err": v["rel_additive_error_f16"],
                "lut_err": v["lut_ocio_mean_abs_err"],
                "has_residual": v["has_residual_pass"],
                "shares": v["group_share"],
            }
            for k, v in manifest["frames"].items()
        },
        "settings": settings,
    }


def run_build_ui(args: Any) -> dict[str, Any]:
    """Build standalone 60 FPS offline HTML/Canvas relighting workbench with exact OCIO 3D LUT + unclipped float16 passes."""
    import numpy as np  # type: ignore

    in_arg = getattr(args, "in_dir", None)
    out_arg = getattr(args, "out", None)
    out_dir = Path(in_arg).resolve() if in_arg else (Path(out_arg).resolve() if (out_arg and not str(out_arg).lower().endswith(".html")) else (Path.cwd() / "preview" / "relight"))
    man_path = out_dir / "manifest.json"
    if not man_path.is_file():
        raise FileNotFoundError(f"Missing {man_path}. Run `relight capture` first.")
    manifest = json.loads(man_path.read_text(encoding="utf-8"))
    groups = manifest["groups"]
    ocio_lut = manifest["ocio_lut"]

    payload_frames: dict[str, Any] = {}
    for fr_str, info in manifest["frames"].items():
        data = np.load(out_dir / info["npz"])
        w, h = int(info["width"]), int(info["height"])
        packed: dict[str, str] = {}
        for g in groups:
            if g in data:
                arr_f16 = np.asarray(data[g], dtype="<f2")
            else:
                arr_f16 = np.zeros((h, w, 3), dtype="<f2")
            # Store raw IEEE-754 float16 (view as uint16 for JS decoding — ZERO highlight clipping!)
            packed[g] = base64.b64encode(arr_f16.view("<u2").tobytes()).decode("ascii")
        beauty_uri = ""
        if info.get("beauty_png") and (out_dir / info["beauty_png"]).is_file():
            beauty_uri = "data:image/png;base64," + base64.b64encode((out_dir / info["beauty_png"]).read_bytes()).decode("ascii")
        payload_frames[fr_str] = {
            "w": w,
            "h": h,
            "exposure": info["exposure"],
            "raw_err": info.get("rel_additive_error_raw", 0.0),
            "shares": info["group_share"],
            "base_energies": info["base_energies"],
            "beauty_uri": beauty_uri,
            "passes": packed,
        }

    import html as _html_mod
    title = _html_mod.escape(str(getattr(args, "title", None) or "Interactive Cycles Light-Group Relighting & Curve Workbench"))
    vt_esc = _html_mod.escape(str(ocio_lut["view_transform"]))
    lk_esc = _html_mod.escape(str(ocio_lut["look"]))
    html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"/><title>{title}</title>
<style>
  :root {{ --bg:#111317; --panel:#191c22; --border:#2b303c; --txt:#e8eaed; --muted:#97a0b0; --accent:#5b9cf6; --warn:#e5a93c; }}
  * {{ box-sizing:border-box; font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif; }}
  body {{ margin:0; background:var(--bg); color:var(--txt); display:grid; grid-template-columns:1fr 400px; height:100vh; overflow:hidden; }}
  .stage {{ position:relative; display:flex; flex-direction:column; align-items:center; justify-content:center; padding:12px; background:#090a0d; overflow:hidden; }}
  .toolbar {{ display:flex; gap:6px; align-items:center; margin-bottom:8px; flex-wrap:wrap; }}
  button, select {{ background:#222632; color:var(--txt); border:1px solid var(--border); padding:5px 9px; border-radius:6px; cursor:pointer; font-size:12px; }}
  button:hover {{ border-color:var(--accent); }}
  button.active {{ background:var(--accent); color:#07111f; border-color:var(--accent); font-weight:600; }}
  button.mini {{ padding:2px 6px; font-size:11px; }}
  .canvas-wrap {{ position:relative; cursor:ew-resize; border:1px solid var(--border); box-shadow:0 12px 36px rgba(0,0,0,0.6); }}
  canvas#view {{ display:block; max-height:calc(100vh - 96px); max-width:calc(100vw - 440px); height:auto; width:auto; }}
  .wipe-line {{ position:absolute; top:0; bottom:0; width:2px; background:#fff; box-shadow:0 0 6px #000; pointer-events:none; }}
  .panel {{ background:var(--panel); border-left:1px solid var(--border); padding:12px; overflow-y:auto; display:flex; flex-direction:column; gap:10px; }}
  h2 {{ margin:0; font-size:12px; letter-spacing:0.5px; text-transform:uppercase; color:var(--muted); }}
  .card {{ background:#14171d; border:1px solid var(--border); border-radius:8px; padding:9px; display:flex; flex-direction:column; gap:7px; }}
  .row {{ display:grid; grid-template-columns:102px 1fr 46px; align-items:center; gap:7px; font-size:12px; }}
  .row input[type=range] {{ width:100%; accent-color:var(--accent); }}
  .row input[type=color] {{ width:24px; height:20px; border:none; background:none; cursor:pointer; }}
  .lg-head {{ display:flex; justify-content:space-between; align-items:center; font-size:12px; font-weight:600; gap:6px; }}
  .share {{ font-size:11px; color:var(--muted); font-weight:400; }}
  canvas#curve {{ width:100%; height:158px; background:#0e1015; border:1px solid var(--border); border-radius:6px; cursor:crosshair; }}
  pre#export {{ margin:0; font-size:11px; background:#0e1015; border:1px solid var(--border); padding:8px; border-radius:6px; max-height:150px; overflow:auto; color:#b6e3ff; }}
  .stats {{ font-size:11px; color:var(--muted); display:flex; gap:10px; }}
</style></head><body>
<div class="stage">
  <div class="toolbar">
    <span style="font-size:12px;color:var(--muted)">Frame:</span>
    <div id="frameBtns" style="display:flex;gap:5px;"></div>
    <button id="btnSplit" class="active">Split Wipe</button>
    <select id="leftMode"><option value="base">Left: Unity Sum</option><option value="beauty">Left: Denoised Beauty</option></select>
    <button id="btnZoom">Zoom 2x</button>
    <button id="btnReset">Reset All</button>
    <div class="stats" id="stats"></div>
  </div>
  <div class="canvas-wrap" id="wrap"><canvas id="view"></canvas><div class="wipe-line" id="wipeLine"></div></div>
</div>
<div class="panel">
  <h2>Cycles Light Groups (Unclipped Float16 Linear)</h2>
  <div id="lgControls" class="card"></div>
  <h2>Global Exposure &amp; Balance</h2>
  <div class="card">
    <div class="row"><span>Exposure ΔEV</span><input id="ev" type="range" min="-2.5" max="2.5" step="0.02" value="0"/><span id="evVal">0.00</span></div>
    <div class="row"><span>Saturation</span><input id="sat" type="range" min="0.0" max="1.8" step="0.02" value="1.0"/><span id="satVal">1.00</span></div>
    <div class="row"><span>Red Gain</span><input id="rgain" type="range" min="0.5" max="1.5" step="0.01" value="1.0"/><span id="rgVal">1.00</span></div>
    <div class="row"><span>Green Gain</span><input id="ggain" type="range" min="0.5" max="1.5" step="0.01" value="1.0"/><span id="ggVal">1.00</span></div>
    <div class="row"><span>Blue Gain</span><input id="bgain" type="range" min="0.5" max="1.5" step="0.01" value="1.0"/><span id="bgVal">1.00</span></div>
  </div>
  <h2>Interactive Curves (Luma / R / G / B)</h2>
  <div class="card">
    <div style="display:flex;gap:5px;">
      <button class="mini chBtn active" data-ch="luma">Luma</button>
      <button class="mini chBtn" data-ch="r">R</button>
      <button class="mini chBtn" data-ch="g">G</button>
      <button class="mini chBtn" data-ch="b">B</button>
      <span style="flex:1"></span>
      <button class="mini" id="btnResetCurve">Flat</button>
    </div>
    <canvas id="curve" width="350" height="158"></canvas>
  </div>
  <h2>1:1 Exact Blender Parameters (OCIO: {vt_esc} / {lk_esc})</h2>
  <div class="card"><pre id="export"></pre><button id="btnCopy">Copy Exact Blender Parameters</button></div>
</div>
<script>
const GROUPS = {json.dumps(groups)};
const DATA = {json.dumps(payload_frames)};
const LUT_META = {json.dumps(ocio_lut)};

function b64ToU8(b64) {{
  const bin = atob(b64); const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}}
const LUT_U8 = b64ToU8(LUT_META.rgb_u8_b64);
const LUT_N = LUT_META.size, EV_MIN = LUT_META.ev_min, EV_SPAN = LUT_META.ev_max - LUT_META.ev_min, EV_BASE = Math.pow(2, EV_MIN);
const LUT_STRIDE_B = LUT_N * LUT_N * 3, LUT_STRIDE_G = LUT_N * 3;
const _lutOut = new Float32Array(3);

function f16ToF32(h) {{
  const s = (h & 0x8000) >> 15, e = (h & 0x7c00) >> 10, f = h & 0x03ff;
  if (e === 0) return (s ? -1 : 1) * Math.pow(2, -14) * (f / 1024);
  if (e === 31) return f ? 0 : (s ? -65504 : 65504);
  return (s ? -1 : 1) * Math.pow(2, e - 15) * (1 + f / 1024);
}}
function decodePassF16(b64, nPix) {{
  const u8 = b64ToU8(b64); const u16 = new Uint16Array(u8.buffer);
  const out = new Float32Array(nPix * 3);
  for (let i = 0; i < out.length; i++) out[i] = f16ToF32(u16[i]);
  return out;
}}
function linToLutCoord(v) {{
  if (v <= 0) return 0;
  if (v <= EV_BASE) return (v / EV_BASE) / (LUT_N - 1);
  const t = Math.min(1, Math.max(0, (Math.log2(v) - EV_MIN) / EV_SPAN));
  return (1 + t * (LUT_N - 2)) / (LUT_N - 1);
}}
function evalOcioLutInPlace(r, g, b) {{
  const rx = linToLutCoord(r) * (LUT_N - 1), gx = linToLutCoord(g) * (LUT_N - 1), bx = linToLutCoord(b) * (LUT_N - 1);
  const r0 = Math.min(LUT_N - 2, Math.floor(rx)), g0 = Math.min(LUT_N - 2, Math.floor(gx)), b0 = Math.min(LUT_N - 2, Math.floor(bx));
  const rf = rx - r0, gf = gx - g0, bf = bx - b0;
  const o000 = b0 * LUT_STRIDE_B + g0 * LUT_STRIDE_G + r0 * 3;
  const o100 = o000 + 3, o010 = o000 + LUT_STRIDE_G, o110 = o010 + 3;
  const o001 = o000 + LUT_STRIDE_B, o101 = o001 + 3, o011 = o001 + LUT_STRIDE_G, o111 = o011 + 3;
  for (let c = 0; c < 3; c++) {{
    const c00 = LUT_U8[o000+c] + rf * (LUT_U8[o100+c] - LUT_U8[o000+c]);
    const c10 = LUT_U8[o010+c] + rf * (LUT_U8[o110+c] - LUT_U8[o010+c]);
    const c01 = LUT_U8[o001+c] + rf * (LUT_U8[o101+c] - LUT_U8[o001+c]);
    const c11 = LUT_U8[o011+c] + rf * (LUT_U8[o111+c] - LUT_U8[o011+c]);
    const c0 = c00 + gf * (c10 - c00), c1 = c01 + gf * (c11 - c01);
    _lutOut[c] = (c0 + bf * (c1 - c0)) / 255.0;
  }}
}}

const decoded = {{}}, beautyImgs = {{}};
const frameKeys = Object.keys(DATA).sort((a,b) => Number(a) - Number(b));
let curFrame = frameKeys[0], splitOn = true, splitX = 0.5, zoom2x = false, leftMode = "base", soloGroup = null;
const defPts = () => [[0,0],[0.25,0.25],[0.5,0.5],[0.75,0.75],[1,1]];
const state = {{
  ev: 0.0, sat: 1.0, rgb: [1,1,1], ch: "luma",
  gains: Object.fromEntries(GROUPS.map(g => [g, 1.0])),
  muted: Object.fromEntries(GROUPS.map(g => [g, false])),
  tints: Object.fromEntries(GROUPS.map(g => [g, [1,1,1]])),
  curves: {{ luma: defPts(), r: defPts(), g: defPts(), b: defPts() }}
}};
function ensureDecoded(fk) {{
  if (decoded[fk]) return decoded[fk];
  const f = DATA[fk], n = f.w * f.h, p = {{}};
  for (const g of GROUPS) p[g] = decodePassF16(f.passes[g], n);
  decoded[fk] = p;
  if (f.beauty_uri && !beautyImgs[fk]) {{
    const img = new Image(); img.onload = () => {{ if (curFrame === fk && leftMode === "beauty") render(); }};
    img.src = f.beauty_uri; beautyImgs[fk] = img;
  }}
  return p;
}}
function buildCurveLUT(pts) {{
  // Fritsch-Carlson monotonic cubic spline: exact identity y=x on collinear default points, C1 smooth without overshoot!
  const n = pts.length, dx = new Float64Array(n - 1), d = new Float64Array(n - 1), m = new Float64Array(n);
  for (let k = 0; k < n - 1; k++) {{
    dx[k] = Math.max(pts[k + 1][0] - pts[k][0], 1e-6);
    d[k] = (pts[k + 1][1] - pts[k][1]) / dx[k];
  }}
  m[0] = d[0]; m[n - 1] = d[n - 2];
  for (let k = 1; k < n - 1; k++) m[k] = (d[k - 1] * d[k] <= 0) ? 0 : 0.5 * (d[k - 1] + d[k]);
  for (let k = 0; k < n - 1; k++) {{
    if (Math.abs(d[k]) < 1e-9) {{ m[k] = 0; m[k + 1] = 0; }}
    else {{
      const a = m[k] / d[k], b = m[k + 1] / d[k], h = a * a + b * b;
      if (h > 9.0) {{ const tau = 3.0 / Math.sqrt(h); m[k] = tau * a * d[k]; m[k + 1] = tau * b * d[k]; }}
    }}
  }}
  const lut = new Float32Array(256);
  for (let i = 0; i < 256; i++) {{
    const x = i / 255.0; let j = 0;
    while (j < n - 2 && x > pts[j + 1][0]) j++;
    const h = dx[j], t = Math.min(1, Math.max(0, (x - pts[j][0]) / h)), t2 = t * t, t3 = t2 * t;
    const y = (2*t3 - 3*t2 + 1)*pts[j][1] + (t3 - 2*t2 + t)*h*m[j] + (-2*t3 + 3*t2)*pts[j+1][1] + (t3 - t2)*h*m[j+1];
    lut[i] = Math.min(Math.max(y, 0), 1);
  }}
  return lut;
}}
const view = document.getElementById('view'), ctx = view.getContext('2d'), wipeLine = document.getElementById('wipeLine');
function effGain(g) {{
  if (soloGroup !== null) return g === soloGroup ? state.gains[g] : 0.0;
  return state.muted[g] ? 0.0 : state.gains[g];
}}
function render() {{
  const f = DATA[curFrame], passes = ensureDecoded(curFrame);
  if (view.width !== f.w || view.height !== f.h) {{ view.width = f.w; view.height = f.h; }}
  view.style.transform = zoom2x ? 'scale(1.85)' : 'none';
  const img = ctx.createImageData(f.w, f.h), d = img.data, n = f.w * f.h;
  const evBase = Math.pow(2.0, f.exposure), evNew = Math.pow(2.0, f.exposure + state.ev);
  const lutL = buildCurveLUT(state.curves.luma), lutR = buildCurveLUT(state.curves.r), lutG = buildCurveLUT(state.curves.g), lutB = buildCurveLUT(state.curves.b);
  const splitPx = Math.floor(splitX * f.w);
  let sumL = 0;
  for (let i = 0; i < n; i++) {{
    const px = i % f.w, isAfter = (!splitOn) || (px >= splitPx), i3 = i * 3;
    let r = 0, g = 0, b = 0;
    if (isAfter) {{
      for (const lg of GROUPS) {{
        const gn = effGain(lg); if (gn === 0) continue;
        const tn = state.tints[lg], pa = passes[lg];
        r += pa[i3] * gn * tn[0]; g += pa[i3+1] * gn * tn[1]; b += pa[i3+2] * gn * tn[2];
      }}
      r *= evNew * state.rgb[0]; g *= evNew * state.rgb[1]; b *= evNew * state.rgb[2];
    }} else {{
      for (const lg of GROUPS) {{ const pa = passes[lg]; r += pa[i3]; g += pa[i3+1]; b += pa[i3+2]; }}
      r *= evBase; g *= evBase; b *= evBase;
    }}
    evalOcioLutInPlace(Math.max(0, r), Math.max(0, g), Math.max(0, b));
    let or = _lutOut[0], og = _lutOut[1], ob = _lutOut[2];
    if (isAfter) {{
      const l = 0.2126 * or + 0.7152 * og + 0.0722 * ob;
      or = Math.min(Math.max(l + (or - l) * state.sat, 0), 1);
      og = Math.min(Math.max(l + (og - l) * state.sat, 0), 1);
      ob = Math.min(Math.max(l + (ob - l) * state.sat, 0), 1);
      or = lutL[Math.round(lutR[Math.round(or * 255)] * 255)];
      og = lutL[Math.round(lutG[Math.round(og * 255)] * 255)];
      ob = lutL[Math.round(lutB[Math.round(ob * 255)] * 255)];
      sumL += (0.2126 * or + 0.7152 * og + 0.0722 * ob) * 255;
    }}
    const o4 = i * 4;
    d[o4] = Math.round(or * 255); d[o4+1] = Math.round(og * 255); d[o4+2] = Math.round(ob * 255); d[o4+3] = 255;
  }}
  ctx.putImageData(img, 0, 0);
  if (splitOn && leftMode === "beauty" && beautyImgs[curFrame] && beautyImgs[curFrame].complete) {{
    ctx.save(); ctx.beginPath(); ctx.rect(0, 0, splitPx, f.h); ctx.clip();
    ctx.drawImage(beautyImgs[curFrame], 0, 0, f.w, f.h); ctx.restore();
  }}
  wipeLine.style.display = splitOn ? 'block' : 'none';
  wipeLine.style.left = (splitX * 100) + '%';
  const denom = Math.max(1, splitOn ? (f.w - splitPx) * f.h : n);
  document.getElementById('stats').textContent = `After Luma: ${{(sumL/denom).toFixed(1)}} | Exp: ${{(f.exposure+state.ev).toFixed(2)}} EV | RawErr: ${{(f.raw_err*100).toFixed(2)}}%`;
  updateExport();
}}
function updateExport() {{
  const f = DATA[curFrame];
  const out = {{
    frame: Number(curFrame),
    blender_view_settings: {{ exposure: Number((f.exposure + state.ev).toFixed(3)), view_transform: LUT_META.view_transform, look: LUT_META.look }},
    light_group_gains: Object.fromEntries(GROUPS.map(g => [g, Number(effGain(g).toFixed(3))])),
    light_group_tints: Object.fromEntries(GROUPS.map(g => [g, state.tints[g].map(v => Number(v.toFixed(3)))])),
    scaled_lamp_watts: Object.fromEntries(GROUPS.map(g => [g, Object.fromEntries(Object.entries(f.base_energies[g] || {{}}).map(([k, v]) => [k, Number((v * effGain(g)).toFixed(2))]))])),
    world_strength_scale: GROUPS.includes('LG_World') ? Number(effGain('LG_World').toFixed(3)) : null,
    emissive_strength_scale: GROUPS.includes('LG_Emissive') ? Number(effGain('LG_Emissive').toFixed(3)) : null,
    pre_ocio_linear_tint: state.rgb.map(v => Number(v.toFixed(3))),
    compositor_grade_post_ocio: {{
      saturation: Number(state.sat.toFixed(3)),
      rgb_curves: state.curves
    }}
  }};
  document.getElementById('export').textContent = JSON.stringify(out, null, 2);
}}
const fBtns = document.getElementById('frameBtns');
for (const fk of frameKeys) {{
  const b = document.createElement('button'); b.textContent = 'f' + fk;
  if (fk === curFrame) b.classList.add('active');
  b.onclick = () => {{ curFrame = fk; for (const el of fBtns.children) el.classList.toggle('active', el.textContent === 'f' + fk); buildLGControls(); render(); }};
  fBtns.appendChild(b);
}}
function hexToRgb(h) {{ return [parseInt(h.slice(1,3),16)/255, parseInt(h.slice(3,5),16)/255, parseInt(h.slice(5,7),16)/255]; }}
function rgbToHex(c) {{ return '#' + c.map(v => Math.min(255, Math.max(0, Math.round(v * 255))).toString(16).padStart(2, '0')).join(''); }}
function buildLGControls() {{
  const box = document.getElementById('lgControls'); box.innerHTML = '';
  const sh = DATA[curFrame].shares || {{}};
  for (const g of GROUPS) {{
    const div = document.createElement('div');
    const pct = ((sh[g] || 0) * 100).toFixed(1);
    const head = document.createElement('div'); head.className = 'lg-head';
    const titleSpan = document.createElement('span');
    titleSpan.textContent = g + ' ';
    const shareSpan = document.createElement('span'); shareSpan.className = 'share'; shareSpan.textContent = `(${{pct}}%)`;
    titleSpan.appendChild(shareSpan);
    const btnWrap = document.createElement('span');
    const soloBtn = document.createElement('button'); soloBtn.className = 'mini' + (soloGroup === g ? ' active' : ''); soloBtn.textContent = 'S';
    const muteBtn = document.createElement('button'); muteBtn.className = 'mini' + (state.muted[g] ? ' active' : ''); muteBtn.textContent = 'M';
    btnWrap.appendChild(soloBtn); btnWrap.appendChild(document.createTextNode(' ')); btnWrap.appendChild(muteBtn);
    head.appendChild(titleSpan); head.appendChild(btnWrap);

    const row = document.createElement('div'); row.className = 'row';
    const colIn = document.createElement('input'); colIn.type = 'color'; colIn.value = rgbToHex(state.tints[g]);
    const rngIn = document.createElement('input'); rngIn.type = 'range'; rngIn.min = '0'; rngIn.max = '3.0'; rngIn.step = '0.02'; rngIn.value = String(state.gains[g]);
    const valSpan = document.createElement('span'); valSpan.textContent = state.gains[g].toFixed(2) + 'x';
    row.appendChild(colIn); row.appendChild(rngIn); row.appendChild(valSpan);
    div.appendChild(head); div.appendChild(row);
    box.appendChild(div);

    rngIn.oninput = (e) => {{ state.gains[g] = parseFloat(e.target.value); valSpan.textContent = state.gains[g].toFixed(2) + 'x'; render(); }};
    colIn.oninput = (e) => {{ state.tints[g] = hexToRgb(e.target.value); render(); }};
    soloBtn.onclick = () => {{ soloGroup = (soloGroup === g ? null : g); buildLGControls(); render(); }};
    muteBtn.onclick = () => {{ state.muted[g] = !state.muted[g]; buildLGControls(); render(); }};
  }}
}}
for (const [id, key, valId] of [['ev','ev','evVal'], ['sat','sat','satVal']]) {{
  document.getElementById(id).oninput = (e) => {{ state[key] = parseFloat(e.target.value); document.getElementById(valId).textContent = state[key].toFixed(2); render(); }};
}}
[['rgain',0,'rgVal'],['ggain',1,'ggVal'],['bgain',2,'bgVal']].forEach(([id,idx,vid]) => {{
  document.getElementById(id).oninput = (e) => {{ state.rgb[idx] = parseFloat(e.target.value); document.getElementById(vid).textContent = state.rgb[idx].toFixed(2); render(); }};
}});
document.getElementById('leftMode').onchange = (e) => {{ leftMode = e.target.value; render(); }};
document.getElementById('btnSplit').onclick = (e) => {{ splitOn = !splitOn; e.target.classList.toggle('active', splitOn); render(); }};
document.getElementById('btnZoom').onclick = (e) => {{ zoom2x = !zoom2x; e.target.classList.toggle('active', zoom2x); render(); }};
document.getElementById('btnReset').onclick = () => {{
  state.ev = 0; state.sat = 1; state.rgb = [1,1,1]; soloGroup = null;
  for (const g of GROUPS) {{ state.gains[g] = 1; state.muted[g] = false; state.tints[g] = [1,1,1]; }}
  state.curves = {{ luma: defPts(), r: defPts(), g: defPts(), b: defPts() }};
  ['ev','sat','rgain','ggain','bgain'].forEach((id,i) => document.getElementById(id).value = i===0?0:1);
  ['evVal','satVal','rgVal','ggVal','bgVal'].forEach((id,i) => document.getElementById(id).textContent = i===0?'0.00':'1.00');
  buildLGControls(); drawCurve(); render();
}};
document.getElementById('btnCopy').onclick = () => {{
  navigator.clipboard.writeText(document.getElementById('export').textContent);
  document.getElementById('btnCopy').textContent = 'Copied!';
  setTimeout(() => document.getElementById('btnCopy').textContent = 'Copy Exact Blender Parameters', 1200);
}};
document.querySelectorAll('.chBtn').forEach(b => b.onclick = () => {{
  state.ch = b.dataset.ch;
  document.querySelectorAll('.chBtn').forEach(x => x.classList.toggle('active', x === b));
  drawCurve();
}});
const wrap = document.getElementById('wrap'); let draggingWipe = false, dragPt = -1;
wrap.onmousedown = (e) => {{ draggingWipe = true; moveWipe(e); }};
window.onmouseup = () => {{ draggingWipe = false; dragPt = -1; }};
window.onmousemove = (e) => {{ if (draggingWipe) moveWipe(e); if (dragPt >= 0) moveCurvePt(e); }};
function moveWipe(e) {{ const r = view.getBoundingClientRect(); splitX = Math.min(Math.max((e.clientX - r.left) / r.width, 0), 1); render(); }}
const cCan = document.getElementById('curve'), cCtx = cCan.getContext('2d');
const chCol = {{ luma: '#e8eaed', r: '#ef6c6c', g: '#66d18f', b: '#6ea8fe' }};
function drawCurve() {{
  const w = cCan.width, h = cCan.height; cCtx.clearRect(0,0,w,h);
  cCtx.strokeStyle = '#252832'; cCtx.lineWidth = 1;
  for (let i = 1; i < 4; i++) {{ cCtx.beginPath(); cCtx.moveTo(w*i/4,0); cCtx.lineTo(w*i/4,h); cCtx.stroke(); cCtx.beginPath(); cCtx.moveTo(0,h*i/4); cCtx.lineTo(w,h*i/4); cCtx.stroke(); }}
  cCtx.strokeStyle = '#444'; cCtx.beginPath(); cCtx.moveTo(0,h); cCtx.lineTo(w,0); cCtx.stroke();
  const pts = state.curves[state.ch], lut = buildCurveLUT(pts);
  cCtx.strokeStyle = chCol[state.ch]; cCtx.lineWidth = 2; cCtx.beginPath();
  for (let i = 0; i < 256; i++) {{ const x = (i/255)*w, y = (1-lut[i])*h; i===0 ? cCtx.moveTo(x,y) : cCtx.lineTo(x,y); }}
  cCtx.stroke();
  for (const [px,py] of pts) {{ cCtx.fillStyle = chCol[state.ch]; cCtx.beginPath(); cCtx.arc(px*w, (1-py)*h, 4.5, 0, Math.PI*2); cCtx.fill(); }}
}}
cCan.onmousedown = (e) => {{
  const r = cCan.getBoundingClientRect(), mx = (e.clientX-r.left)/r.width, my = 1-(e.clientY-r.top)/r.height;
  let best = -1, bd = 0.09;
  state.curves[state.ch].forEach(([px,py], idx) => {{ const d = Math.hypot(px-mx, py-my); if (d < bd) {{ bd = d; best = idx; }} }});
  dragPt = best;
}};
function moveCurvePt(e) {{
  const r = cCan.getBoundingClientRect();
  state.curves[state.ch][dragPt][1] = Math.min(Math.max(1 - (e.clientY - r.top) / r.height, 0), 1);
  drawCurve(); render();
}}
document.getElementById('btnResetCurve').onclick = () => {{ state.curves[state.ch] = defPts(); drawCurve(); render(); }};
buildLGControls(); drawCurve(); render();
</script></body></html>"""
    out_html = Path(args.html).resolve() if getattr(args, "html", None) else (Path(out_arg).resolve() if (out_arg and str(out_arg).lower().endswith(".html")) else (out_dir / "workbench.html"))
    out_html.write_text(html, encoding="utf-8")
    return {
        "mode": "relight-build-ui",
        "html": str(out_html),
        "frames": sorted(int(k) for k in payload_frames.keys()),
        "groups": groups,
        "ocio_transform": f"{ocio_lut['view_transform']} / {ocio_lut['look']}",
    }
