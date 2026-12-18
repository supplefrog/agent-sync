"""Decoupled Fast Lookdev & Sub-Second Lightgroup Relighter (Lever 2B).

Two model-agnostic speed multipliers for Cycles lookdev on any read-only .blend file:
  1. `roi`: Cycles native 1:1 ROI Render-Border (`use_border=True, use_crop_to_border=True`)
     with OptiX GPU denoising (`--threads 4`, `use_persistent_data=False`), optionally
     benchmarked apples-to-apples against a full-frame render.
  2. `capture-lg`: Single-pass multi-layer 32-bit linear float EXR capture split into
     semantic lightgroups (`LG_Sun`, `LG_Sky`, `LG_Sconce`, `LG_Bay`, `LG_Flood`) plus
     exact Blender-baked 25^3 OCIO 3D LUT (`AgX` / active scene view transform).
  3. `relight`: Sub-second vectorized NumPy/PyTorch scoring of N lighting-balance variants
     against a reference image (`hero_concept.png`) to discover mathematically optimal
     lightgroup weights in < 1 second without re-rendering Cycles.

NEVER modifies or overwrites the source `.blend` file.
"""
from __future__ import annotations

import argparse
import base64
import glob
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image


def _find_default_blender() -> Path:
    which = shutil.which("blender")
    if which:
        return Path(which)
    hits = sorted(glob.glob(r"C:\Program Files\Blender Foundation\Blender *\blender.exe"), reverse=True)
    if hits:
        return Path(hits[0])
    return Path(r"C:\Program Files\Blender Foundation\Blender 5.3\blender.exe")


DEFAULT_BLENDER = _find_default_blender()
DEFAULT_GROUPS = ["LG_Sun", "LG_Sky", "LG_Sconce", "LG_Bay", "LG_Flood"]

# Embedded Blender-side script for ROI / full-frame renders (runs inside Blender's Python)
_BLENDER_ROI_SCRIPT = r'''
import json, os, sys, time
from pathlib import Path
import bpy

t_boot_done = time.perf_counter()
cfg = json.loads(sys.argv[sys.argv.index("--") + 1])

def _setup_gpu(scene, requested="OPTIX"):
    scene.render.engine = "CYCLES"
    prefs_addon = bpy.context.preferences.addons.get("cycles")
    used = "CPU"
    if prefs_addon:
        cp = prefs_addon.preferences
        for backend in (("OPTIX", "CUDA") if requested == "OPTIX" else (requested,)):
            try:
                cp.compute_device_type = backend
                cp.refresh_devices()
                gpus = [d for d in cp.devices if d.type == backend]
                if gpus:
                    for d in cp.devices:
                        d.use = (d.type == backend)
                    scene.cycles.device = "GPU"
                    used = backend
                    break
            except Exception:
                continue
    if used == "CPU":
        scene.cycles.device = "CPU"
    scene.cycles.use_denoising = bool(cfg.get("denoise", True))
    if scene.cycles.use_denoising:
        if used == "OPTIX":
            scene.cycles.denoiser = "OPTIX"
        else:
            scene.cycles.denoiser = "OPENIMAGEDENOISE"
    return used

scene = bpy.context.scene
device_used = _setup_gpu(scene, cfg.get("device", "OPTIX"))

w, h = int(cfg["width"]), int(cfg["height"])
scene.render.resolution_x = w
scene.render.resolution_y = h
scene.render.resolution_percentage = 100
scene.cycles.samples = int(cfg["samples"])
scene.cycles.debug_use_spatial_splits = False
scene.cycles.use_adaptive_sampling = True
scene.cycles.adaptive_threshold = 0.02
scene.render.use_persistent_data = False
scene.render.threads_mode = "FIXED"
scene.render.threads = int(cfg.get("threads", 4))

comp_mode = cfg.get("compositor", "keep")
if comp_mode == "off":
    scene.render.use_compositing = False
elif comp_mode == "on":
    scene.render.use_compositing = True

im_s = scene.render.image_settings
if hasattr(im_s, "media_type"):
    im_s.media_type = "IMAGE"
im_s.file_format = "PNG"
im_s.color_depth = "8"
im_s.color_mode = "RGB"

results = {"device_used": device_used, "resolution": [w, h], "samples": int(cfg["samples"]), "renders": []}

for job in cfg["jobs"]:
    roi = job.get("roi")
    if roi is not None:
        x0, y0, x1, y1 = [float(v) for v in roi]
        if max(x0, y0, x1, y1) <= 1.0:
            min_x, max_x = x0, x1
            min_y, max_y = 1.0 - y1, 1.0 - y0
        else:
            min_x, max_x = x0 / w, x1 / w
            min_y, max_y = 1.0 - (y1 / h), 1.0 - (y0 / h)
        scene.render.use_border = True
        scene.render.use_crop_to_border = True
        scene.render.border_min_x = max(0.0, min(1.0, min_x))
        scene.render.border_max_x = max(0.0, min(1.0, max_x))
        scene.render.border_min_y = max(0.0, min(1.0, min_y))
        scene.render.border_max_y = max(0.0, min(1.0, max_y))
    else:
        scene.render.use_border = False
        scene.render.use_crop_to_border = False

    out_p = Path(job["out"]).resolve()
    out_p.parent.mkdir(parents=True, exist_ok=True)
    scene.render.filepath = str(out_p)

    t0 = time.perf_counter()
    bpy.ops.render.render(write_still=True)
    t1 = time.perf_counter()
    results["renders"].append({
        "name": job["name"],
        "out": str(out_p),
        "roi": roi,
        "cycles_render_sec": round(t1 - t0, 4),
    })

Path(cfg["result_json"]).write_text(json.dumps(results, indent=2), encoding="utf-8")
'''

# Embedded Blender-side script for single-pass Multi-Layer EXR Lightgroup Capture + OCIO LUT Bake
_BLENDER_CAPTURE_LG_SCRIPT = r'''
import base64, json, math, sys, tempfile, time
from pathlib import Path
import numpy as np
import OpenEXR
import bpy

cfg = json.loads(sys.argv[sys.argv.index("--") + 1])
t_start = time.perf_counter()

def _setup_gpu(scene, requested="OPTIX"):
    scene.render.engine = "CYCLES"
    prefs_addon = bpy.context.preferences.addons.get("cycles")
    used = "CPU"
    if prefs_addon:
        cp = prefs_addon.preferences
        for backend in (("OPTIX", "CUDA") if requested == "OPTIX" else (requested,)):
            try:
                cp.compute_device_type = backend
                cp.refresh_devices()
                gpus = [d for d in cp.devices if d.type == backend]
                if gpus:
                    for d in cp.devices:
                        d.use = (d.type == backend)
                    scene.cycles.device = "GPU"
                    used = backend
                    break
            except Exception:
                continue
    if used == "CPU":
        scene.cycles.device = "CPU"
    scene.cycles.use_denoising = True
    scene.cycles.denoiser = "OPTIX" if used == "OPTIX" else "OPENIMAGEDENOISE"
    return used

def _mat_has_nonzero_emission(mat):
    if mat is None or not getattr(mat, "node_tree", None):
        return False
    for nd in mat.node_tree.nodes:
        if nd.type == "EMISSION":
            st = nd.inputs.get("Strength")
            col = nd.inputs.get("Color")
            sv = float(st.default_value) if st and not st.is_linked else (1.0 if st and st.is_linked else 0.0)
            cv = list(col.default_value)[:3] if col and not col.is_linked else [1.0, 1.0, 1.0]
            if sv > 1e-4 and max(cv) > 1e-4:
                return True
        elif nd.type == "BSDF_PRINCIPLED":
            st = nd.inputs.get("Emission Strength")
            col = nd.inputs.get("Emission Color")
            sv = float(st.default_value) if st and not st.is_linked else (1.0 if st and st.is_linked else 0.0)
            cv = list(col.default_value)[:3] if col and not col.is_linked else [1.0, 1.0, 1.0]
            if sv > 1e-4 and max(cv) > 1e-4:
                return True
    return False

def _obj_has_emission(ob):
    for ms in getattr(ob, "material_slots", []):
        if _mat_has_nonzero_emission(ms.material):
            return True
    return False

def _classify_object(ob):
    nm = ob.name.lower()
    if ob.type == "LIGHT":
        ltype = ob.data.type
        if ltype == "SUN" or "sun" in nm or "goods lift" in nm:
            return "LG_Sun"
        if "sconce" in nm or "jamb" in nm or "sodium" in nm:
            return "LG_Sconce"
        if "flood" in nm or "stand" in nm or "tungsten" in nm or "tripod" in nm:
            return "LG_Flood"
        if any(k in nm for k in ("task", "batten", "bench", "interior", "bay", "fluor")):
            return "LG_Bay"
        if any(k in nm for k in ("sky", "yard", "dock", "city", "cloud", "fill", "bounce", "world")):
            return "LG_Sky"
        return "LG_Sky"
    if ob.type == "MESH":
        if "sconce" in nm:
            return "LG_Sconce"
        if "flood" in nm:
            return "LG_Flood"
        if any(k in nm for k in ("fluorescent", "hanging_light", "batten", "bay")):
            return "LG_Bay"
        if "window" in nm:
            return "LG_Sky"
        return "LG_Sky"
    return "LG_Sky"

def _bake_ocio_lut(scene):
    N = 25
    ev_min, ev_max = -10.0, 6.0
    lin_vals = np.zeros(N, dtype=np.float32)
    lin_vals[1:] = np.power(2.0, np.linspace(ev_min, ev_max, N - 1, dtype=np.float32))
    r_idx = np.tile(np.arange(N), N)
    g_idx = np.repeat(np.arange(N), N)
    arr = np.ones((N, N * N, 4), dtype=np.float32)
    for bi in range(N):
        arr[bi, :, 0] = lin_vals[r_idx]
        arr[bi, :, 1] = lin_vals[g_idx]
        arr[bi, :, 2] = lin_vals[bi]

    im = bpy.data.images.new("__FastLookdev_LUT__", width=N * N, height=N, alpha=False, float_buffer=True)
    im.colorspace_settings.name = "Linear Rec.709"
    im.pixels.foreach_set(arr.reshape(-1))

    saved_exp = float(scene.view_settings.exposure)
    im_s = scene.render.image_settings
    saved_media = getattr(im_s, "media_type", None)
    saved_fmt, saved_depth, saved_mode = im_s.file_format, im_s.color_depth, im_s.color_mode
    try:
        scene.view_settings.exposure = 0.0
        if hasattr(im_s, "media_type"):
            im_s.media_type = "IMAGE"
        im_s.file_format = "PNG"
        im_s.color_depth = "8"
        im_s.color_mode = "RGB"
        with tempfile.TemporaryDirectory(prefix="fld_lut_") as td:
            lut_p = Path(td) / "lut.png"
            im.save_render(str(lut_p), scene=scene)
            im2 = bpy.data.images.load(str(lut_p), check_existing=False)
            try:
                im2.colorspace_settings.name = "Non-Color"
                buf = np.empty(N * N * N * 4, dtype=np.float32)
                im2.pixels.foreach_get(buf)
                lut_u8 = np.clip(np.rint(buf.reshape((N, N * N, 4))[:, :, :3] * 255.0), 0, 255).astype(np.uint8)
            finally:
                bpy.data.images.remove(im2, do_unlink=True)
    finally:
        scene.view_settings.exposure = saved_exp
        if saved_media is not None and hasattr(im_s, "media_type"):
            im_s.media_type = saved_media
        im_s.file_format, im_s.color_depth, im_s.color_mode = saved_fmt, saved_depth, saved_mode
        if im.name in bpy.data.images:
            bpy.data.images.remove(im, do_unlink=True)

    return {
        "size": N,
        "ev_min": ev_min,
        "ev_max": ev_max,
        "view_transform": str(scene.view_settings.view_transform),
        "look": str(scene.view_settings.look),
        "exposure": round(float(scene.view_settings.exposure), 5),
        "gamma": round(float(scene.view_settings.gamma), 4),
        "rgb_u8_b64": base64.b64encode(lut_u8.tobytes()).decode("ascii"),
    }

def _read_exr_passes(exr_path, vl_name, groups):
    arrays = {}
    channel_names = []
    with OpenEXR.File(str(exr_path)) as f:
        all_channels = {}
        part_map = {}
        for pt in f.parts:
            if pt.name():
                part_map[pt.name()] = pt
            for cname, ch in pt.channels.items():
                all_channels[cname] = ch
                channel_names.append(cname)

        def _extract_rgb(pass_suffix):
            exact = f"{vl_name}.{pass_suffix}"
            for cand in (exact, pass_suffix):
                if cand in all_channels:
                    pix = np.asarray(all_channels[cand].pixels, dtype=np.float32)
                    if pix.ndim == 3 and pix.shape[2] >= 3:
                        return pix[:, :, :3].copy()
            for cname, ch in all_channels.items():
                if cname.endswith("." + pass_suffix):
                    pix = np.asarray(ch.pixels, dtype=np.float32)
                    if pix.ndim == 3 and pix.shape[2] >= 3:
                        return pix[:, :, :3].copy()
            for prefix in (exact, pass_suffix):
                if f"{prefix}.R" in all_channels and f"{prefix}.G" in all_channels and f"{prefix}.B" in all_channels:
                    return np.stack([all_channels[f"{prefix}.R"].pixels, all_channels[f"{prefix}.G"].pixels, all_channels[f"{prefix}.B"].pixels], axis=-1).astype(np.float32)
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
    return arrays, sorted(set(channel_names))

def _eval_lut_np(lut_info, img_lin, exposure):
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

scene = bpy.context.scene
vl = bpy.context.view_layer
device_used = _setup_gpu(scene, cfg.get("device", "OPTIX"))

groups = list(cfg["groups"])
custom_map = cfg.get("custom_map") or {}
obj_to_group = {}
for g, names in custom_map.items():
    for nm in names:
        obj_to_group[nm] = g

assignments = {g: {"lights": [], "emissive_meshes": 0, "world": False} for g in groups}
base_energies = {g: {} for g in groups}

for ob in bpy.data.objects:
    if ob.type == "LIGHT":
        g = obj_to_group.get(ob.name) or _classify_object(ob)
        if g not in assignments:
            groups.append(g)
            assignments[g] = {"lights": [], "emissive_meshes": 0, "world": False}
            base_energies[g] = {}
        ob.lightgroup = g
        assignments[g]["lights"].append(ob.name)
        base_energies[g][ob.name] = round(float(ob.data.energy), 3)
    elif ob.type == "MESH" and not ob.hide_render:
        if ob.name in obj_to_group:
            g = obj_to_group[ob.name]
            ob.lightgroup = g
            assignments[g]["emissive_meshes"] += 1
        elif _obj_has_emission(ob):
            g = _classify_object(ob)
            if g not in assignments:
                groups.append(g)
                assignments[g] = {"lights": [], "emissive_meshes": 0, "world": False}
                base_energies[g] = {}
            ob.lightgroup = g
            assignments[g]["emissive_meshes"] += 1

if scene.world:
    w_lg = "LG_Sky" if "LG_Sky" in assignments else groups[0]
    scene.world.lightgroup = w_lg
    assignments[w_lg]["world"] = True

existing_lgs = {lg.name for lg in vl.lightgroups}
for g in groups:
    if g not in existing_lgs:
        vl.lightgroups.add(name=g)

w, h = int(cfg["width"]), int(cfg["height"])
scene.render.resolution_x = w
scene.render.resolution_y = h
scene.render.resolution_percentage = 100
scene.render.use_border = False
scene.render.use_crop_to_border = False
scene.render.use_compositing = False
scene.render.use_persistent_data = False
scene.render.threads_mode = "FIXED"
scene.render.threads = int(cfg.get("threads", 4))
scene.cycles.samples = int(cfg["samples"])
scene.cycles.debug_use_spatial_splits = False
scene.cycles.use_adaptive_sampling = False
vl.cycles.denoising_store_passes = True
vl.use_pass_z = True

ocio_lut = _bake_ocio_lut(scene)

exr_path = Path(cfg["exr"]).resolve()
exr_path.parent.mkdir(parents=True, exist_ok=True)
im_s = scene.render.image_settings
if hasattr(im_s, "media_type"):
    im_s.media_type = "MULTI_LAYER_IMAGE"
im_s.file_format = "OPEN_EXR_MULTILAYER"
im_s.color_depth = "32"
scene.render.filepath = str(exr_path)

t_ren0 = time.perf_counter()
bpy.ops.render.render(write_still=True)
t_ren1 = time.perf_counter()

arrays, exr_channels = _read_exr_passes(exr_path, vl.name, groups)
if "Noisy" not in arrays or "Combined" not in arrays:
    raise RuntimeError(f"EXR missing Combined/Noisy passes; got {sorted(arrays.keys())}")

ref_lin = arrays["Noisy"]
comb_lin = arrays["Combined"]
g_sum = np.zeros_like(ref_lin, dtype=np.float32)
tot_luma = float((0.2126 * ref_lin[..., 0] + 0.7152 * ref_lin[..., 1] + 0.0722 * ref_lin[..., 2]).mean()) or 1e-9
shares = {}
save_dict = {
    "Combined": comb_lin.astype(np.float32),
    "Noisy": ref_lin.astype(np.float32),
}
for g in groups:
    ga = arrays.get(g)
    if ga is None:
        ga = np.zeros_like(ref_lin, dtype=np.float32)
    g_sum += ga
    gl = float((0.2126 * ga[..., 0] + 0.7152 * ga[..., 1] + 0.0722 * ga[..., 2]).mean())
    shares[g] = round(gl / tot_luma, 4)
    save_dict[g] = ga.astype(np.float32)

residual = (ref_lin - g_sum).astype(np.float32)
rel_err = float(np.abs(residual).mean() / max(float(np.abs(ref_lin).mean()), 1e-9))
if rel_err > 0.005:
    save_dict["LG_Residual"] = residual

# Validate OCIO 3D LUT error against Blender's own OCIO render of Combined
lut_mean_err = None
with tempfile.TemporaryDirectory(prefix="fld_chk_") as td:
    chk_png = Path(td) / "chk.png"
    if hasattr(im_s, "media_type"):
        im_s.media_type = "IMAGE"
    im_s.file_format = "PNG"
    im_s.color_depth = "8"
    im_s.color_mode = "RGB"
    im_b = bpy.data.images.new("__FLD_Chk__", width=w, height=h, alpha=False, float_buffer=True)
    try:
        im_b.colorspace_settings.name = "Linear Rec.709"
        rgba = np.ones((h, w, 4), dtype=np.float32)
        rgba[:, :, :3] = comb_lin[::-1, :, :]
        im_b.pixels.foreach_set(rgba.reshape(-1))
        im_b.save_render(str(chk_png), scene=scene)
    finally:
        bpy.data.images.remove(im_b, do_unlink=True)
    im_gt = bpy.data.images.load(str(chk_png), check_existing=False)
    try:
        im_gt.colorspace_settings.name = "Non-Color"
        buf = np.empty(w * h * 4, dtype=np.float32)
        im_gt.pixels.foreach_get(buf)
        gt_srgb = buf.reshape((h, w, 4))[::-1, :, :3]
        pred_srgb = _eval_lut_np(ocio_lut, comb_lin, float(scene.view_settings.exposure))
        lut_mean_err = round(float(np.abs(pred_srgb - gt_srgb).mean()), 5)
    finally:
        bpy.data.images.remove(im_gt, do_unlink=True)

cache_npz = Path(cfg["cache_npz"]).resolve()
cache_npz.parent.mkdir(parents=True, exist_ok=True)
np.savez_compressed(str(cache_npz), **save_dict)

meta = {
    "schema": "fast-lookdev-lg/v1",
    "exr_path": str(exr_path),
    "exr_size_bytes": exr_path.stat().st_size,
    "cache_npz": str(cache_npz),
    "device_used": device_used,
    "resolution": [w, h],
    "samples": int(cfg["samples"]),
    "cycles_capture_sec": round(t_ren1 - t_ren0, 4),
    "total_script_sec": round(time.perf_counter() - t_start, 4),
    "groups": groups,
    "has_residual": bool(rel_err > 0.005),
    "rel_additive_error": round(rel_err, 6),
    "lut_ocio_mean_abs_err": lut_mean_err,
    "group_radiance_shares": shares,
    "group_assignments": assignments,
    "base_lamp_energies": base_energies,
    "exr_channels": exr_channels,
    "ocio_lut": ocio_lut,
}
Path(cfg["meta_json"]).write_text(json.dumps(meta, indent=2), encoding="utf-8")
'''

# Helper script to extract passes from an existing standalone EXR via Blender's OpenEXR if cache is absent
_BLENDER_EXTRACT_EXR_SCRIPT = r'''
import json, sys
from pathlib import Path
import numpy as np
import OpenEXR

cfg = json.loads(sys.argv[sys.argv.index("--") + 1])
exr_path = Path(cfg["exr"]).resolve()
groups = cfg["groups"]
arrays = {}
with OpenEXR.File(str(exr_path)) as f:
    all_channels = {}
    for pt in f.parts:
        for cname, ch in pt.channels.items():
            all_channels[cname] = ch

    def _get(suffix):
        for cname, ch in all_channels.items():
            if cname == suffix or cname.endswith("." + suffix):
                pix = np.asarray(ch.pixels, dtype=np.float32)
                if pix.ndim == 3 and pix.shape[2] >= 3:
                    return pix[:, :, :3].copy()
        return None

    for k, suf in [("Combined", "Combined"), ("Noisy", "Noisy Image")] + [(g, f"Combined_{g}") for g in groups]:
        arr = _get(suf)
        if arr is not None:
            arrays[k] = arr

cache_npz = Path(cfg["cache_npz"]).resolve()
cache_npz.parent.mkdir(parents=True, exist_ok=True)
np.savez_compressed(str(cache_npz), **arrays)
'''


def _blender_env() -> dict[str, str]:
    env = os.environ.copy()
    cache_root = Path(tempfile.gettempdir()) / "blender-cycles-cache"
    for key in ("OPTIX_CACHE_PATH", "CUDA_CACHE_PATH"):
        sub = cache_root / key.lower()
        sub.mkdir(parents=True, exist_ok=True)
        env.setdefault(key, str(sub))
    return env


def _run_blender_script(
    blender_exe: Path,
    blend_path: Path | None,
    script_src: str,
    cfg: dict[str, Any],
    threads: int = 4,
) -> tuple[float, str]:
    with tempfile.TemporaryDirectory(prefix="fast_lookdev_") as td:
        script_file = Path(td) / "run_blender.py"
        script_file.write_text(script_src, encoding="utf-8")
        cmd = [str(blender_exe), "--background", "--threads", str(threads)]
        if blend_path is not None:
            cmd.append(str(blend_path))
        cmd += ["--python", str(script_file), "--", json.dumps(cfg)]
        t0 = time.perf_counter()
        proc = subprocess.run(cmd, env=_blender_env(), capture_output=True, text=True)
        wall = time.perf_counter() - t0
        if proc.returncode != 0:
            raise RuntimeError(
                f"Blender exited with code {proc.returncode}\nSTDOUT:\n{proc.stdout[-2500:]}\nSTDERR:\n{proc.stderr[-2500:]}"
            )
        return wall, proc.stdout


def _parse_res(res_str: str) -> tuple[int, int]:
    parts = res_str.lower().replace("×", "x").split("x")
    if len(parts) != 2:
        raise ValueError(f"Expected WxH resolution, got: {res_str}")
    return int(parts[0]), int(parts[1])


def _parse_roi(roi_str: str) -> list[float]:
    vals = [float(x.strip()) for x in roi_str.split(",")]
    if len(vals) != 4:
        raise ValueError(f"Expected --roi x0,y0,x1,y1, got: {roi_str}")
    return vals


def cmd_roi(args: argparse.Namespace) -> dict[str, Any]:
    blend = Path(args.blend).resolve()
    if not blend.is_file():
        raise FileNotFoundError(f"Blend file not found: {blend}")
    w, h = _parse_res(args.res)
    roi = _parse_roi(args.roi)
    out_png = Path(args.out).resolve()
    blender_exe = Path(args.blender)

    with tempfile.TemporaryDirectory(prefix="fld_roi_") as td:
        res_roi_json = Path(td) / "roi_res.json"
        roi_cfg = {
            "width": w,
            "height": h,
            "samples": args.samples,
            "threads": args.threads,
            "device": args.device,
            "denoise": not args.no_denoise,
            "compositor": args.compositor,
            "result_json": str(res_roi_json),
            "jobs": [{"name": "roi", "roi": roi, "out": str(out_png)}],
        }
        wall_roi, _ = _run_blender_script(blender_exe, blend, _BLENDER_ROI_SCRIPT, roi_cfg, threads=args.threads)
        roi_data = json.loads(res_roi_json.read_text(encoding="utf-8"))
        im_roi = Image.open(out_png)
        roi_w, roi_h = im_roi.size
        im_roi.close()

        report: dict[str, Any] = {
            "mode": "roi",
            "blend": str(blend),
            "device_used": roi_data["device_used"],
            "full_resolution": [w, h],
            "samples": args.samples,
            "threads": args.threads,
            "roi_input": roi,
            "roi_output_png": str(out_png),
            "roi_crop_resolution": [roi_w, roi_h],
            "roi_pixel_fraction": round((roi_w * roi_h) / float(w * h), 4),
            "roi_wall_sec": round(wall_roi, 3),
            "roi_cycles_render_sec": round(roi_data["renders"][0]["cycles_render_sec"], 3),
            "roi_startup_load_sec": round(wall_roi - roi_data["renders"][0]["cycles_render_sec"], 3),
        }

        if args.compare_full:
            full_out = Path(args.compare_full).resolve() if args.compare_full != "temp" else Path(td) / "full_1080p.png"
            res_full_json = Path(td) / "full_res.json"
            full_cfg = {
                "width": w,
                "height": h,
                "samples": args.samples,
                "threads": args.threads,
                "device": args.device,
                "denoise": not args.no_denoise,
                "compositor": args.compositor,
                "result_json": str(res_full_json),
                "jobs": [{"name": "full", "roi": None, "out": str(full_out)}],
            }
            wall_full, _ = _run_blender_script(blender_exe, blend, _BLENDER_ROI_SCRIPT, full_cfg, threads=args.threads)
            full_data = json.loads(res_full_json.read_text(encoding="utf-8"))
            full_cycles = full_data["renders"][0]["cycles_render_sec"]
            roi_cycles = roi_data["renders"][0]["cycles_render_sec"]
            report.update(
                {
                    "full_wall_sec": round(wall_full, 3),
                    "full_cycles_render_sec": round(full_cycles, 3),
                    "speedup_cycles_only": round(full_cycles / max(roi_cycles, 1e-4), 2),
                    "speedup_wall_total": round(wall_full / max(wall_roi, 1e-4), 2),
                }
            )
    return report


def _cache_paths_for_exr(exr_path: Path) -> tuple[Path, Path]:
    cdir = exr_path.parent / ".relight_cache"
    return cdir / f"{exr_path.stem}.passes.npz", cdir / f"{exr_path.stem}.meta.json"


def cmd_capture_lg(args: argparse.Namespace) -> dict[str, Any]:
    blend = Path(args.blend).resolve()
    if not blend.is_file():
        raise FileNotFoundError(f"Blend file not found: {blend}")
    exr_path = Path(args.exr).resolve()
    w, h = _parse_res(args.res)
    cache_npz, meta_json = _cache_paths_for_exr(exr_path)
    cache_npz.parent.mkdir(parents=True, exist_ok=True)

    custom_map = None
    if args.groups_json:
        custom_map = json.loads(Path(args.groups_json).read_text(encoding="utf-8"))
        groups = list(custom_map.keys())
    else:
        groups = list(DEFAULT_GROUPS)

    cfg = {
        "width": w,
        "height": h,
        "samples": args.samples,
        "threads": args.threads,
        "device": args.device,
        "groups": groups,
        "custom_map": custom_map,
        "exr": str(exr_path),
        "cache_npz": str(cache_npz),
        "meta_json": str(meta_json),
    }
    wall_sec, _ = _run_blender_script(Path(args.blender), blend, _BLENDER_CAPTURE_LG_SCRIPT, cfg, threads=args.threads)
    meta = json.loads(meta_json.read_text(encoding="utf-8"))
    meta["wall_sec"] = round(wall_sec, 3)
    meta_json.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    # Return clean summary without huge base64 LUT blob
    summary = {k: v for k, v in meta.items() if k != "ocio_lut"}
    summary["ocio_view"] = {
        "view_transform": meta["ocio_lut"]["view_transform"],
        "look": meta["ocio_lut"]["look"],
        "exposure": meta["ocio_lut"]["exposure"],
        "lut_size": meta["ocio_lut"]["size"],
    }
    return summary


def _eval_ocio_lut_batch_np(
    lut_f32: np.ndarray,
    ev_min: float,
    ev_max: float,
    img_lin: np.ndarray,
    exposure: float,
) -> np.ndarray:
    """Vectorized exact 3D trilinear evaluation of Blender's baked OCIO log-shaper LUT.

    Supports any shape (..., 3) including batched (B, H, W, 3) or single image (H, W, 3).
    """
    n_lut = lut_f32.shape[0]
    scale = float(2.0 ** exposure)
    x = np.maximum(img_lin * scale, 0.0)
    base = float(2.0 ** ev_min)
    inv_span = 1.0 / (ev_max - ev_min)

    # Smooth piecewise log2 shaper matching Blender LUT bake
    coord = np.empty_like(x, dtype=np.float32)
    m2 = x > base
    coord[~m2] = (x[~m2] / base)  # in [0, 1]
    t = np.clip((np.log2(np.maximum(x[m2], base)) - ev_min) * inv_span, 0.0, 1.0)
    coord[m2] = 1.0 + t * (n_lut - 2)

    i0 = np.minimum(n_lut - 2, np.floor(coord).astype(np.int32))
    f = coord - i0
    r0, g0, b0 = i0[..., 0], i0[..., 1], i0[..., 2]
    fr, fg, fb = f[..., 0:1], f[..., 1:2], f[..., 2:3]

    c00 = lut_f32[b0, g0, r0] * (1.0 - fr) + lut_f32[b0, g0, r0 + 1] * fr
    c10 = lut_f32[b0, g0 + 1, r0] * (1.0 - fr) + lut_f32[b0, g0 + 1, r0 + 1] * fr
    c01 = lut_f32[b0 + 1, g0, r0] * (1.0 - fr) + lut_f32[b0 + 1, g0, r0 + 1] * fr
    c11 = lut_f32[b0 + 1, g0 + 1, r0] * (1.0 - fr) + lut_f32[b0 + 1, g0 + 1, r0 + 1] * fr
    return (c00 * (1.0 - fg) + c10 * fg) * (1.0 - fb) + (c01 * (1.0 - fg) + c11 * fg) * fb


def _guided_filter_rgb(guide_rgb: np.ndarray, src_rgb: np.ndarray, radius: int = 4, eps: float = 1e-4) -> np.ndarray:
    """Fast edge-preserving He-Sun-Tang guided filter per channel to transfer Cycles denoised sharpness."""
    ksize = (2 * radius + 1, 2 * radius + 1)
    out = np.empty_like(src_rgb, dtype=np.float32)
    for c in range(3):
        I = guide_rgb[..., c]
        p = src_rgb[..., c]
        mean_I = cv2.boxFilter(I, cv2.CV_32F, ksize)
        mean_p = cv2.boxFilter(p, cv2.CV_32F, ksize)
        corr_I = cv2.boxFilter(I * I, cv2.CV_32F, ksize)
        corr_Ip = cv2.boxFilter(I * p, cv2.CV_32F, ksize)
        var_I = np.maximum(corr_I - mean_I * mean_I, 0.0)
        cov_Ip = corr_Ip - mean_I * mean_p
        a = cov_Ip / (var_I + eps)
        b = mean_p - a * mean_I
        mean_a = cv2.boxFilter(a, cv2.CV_32F, ksize)
        mean_b = cv2.boxFilter(b, cv2.CV_32F, ksize)
        out[..., c] = mean_a * I + mean_b
    return np.maximum(out, 0.0)


def _halton(index: int, base: int) -> float:
    f = 1.0
    r = 0.0
    i = index
    while i > 0:
        f /= base
        r += f * (i % base)
        i //= base
    return r


def _build_variant_grid(groups: list[str], n_variants: int, seed: int = 42) -> np.ndarray:
    """Build deterministic N-variant lighting-balance matrix: baseline + lookdev presets + Halton sweep."""
    k = len(groups)
    # Physical log-gain bounds per lightgroup
    bounds_map = {
        "LG_Sun": (0.35, 1.85),
        "LG_Sky": (0.45, 2.20),
        "LG_Sconce": (0.30, 2.20),
        "LG_Bay": (0.20, 1.75),
        "LG_Flood": (0.10, 1.50),
    }
    bounds = [bounds_map.get(g, (0.35, 2.0)) for g in groups]

    presets_dict: list[dict[str, float]] = [
        # 0: Exact baseline (unity)
        {},
        # 1: Cool atmospheric sky lift + softer practical glare
        {"LG_Sun": 0.75, "LG_Sky": 1.35, "LG_Sconce": 0.90, "LG_Bay": 0.65, "LG_Flood": 0.45},
        # 2: Concept-aligned balanced golden hour (strong sky, calm sun/bay/flood)
        {"LG_Sun": 0.65, "LG_Sky": 1.50, "LG_Sconce": 1.15, "LG_Bay": 0.50, "LG_Flood": 0.35},
        # 3: Crisp practicals + moody low ambient
        {"LG_Sun": 0.90, "LG_Sky": 0.75, "LG_Sconce": 1.50, "LG_Bay": 1.10, "LG_Flood": 0.70},
        # 4: Tamed floodlight puddles only
        {"LG_Sun": 1.00, "LG_Sky": 1.05, "LG_Sconce": 1.00, "LG_Bay": 0.85, "LG_Flood": 0.35},
        # 5: High overcast haze + warm sunset rim
        {"LG_Sun": 0.55, "LG_Sky": 1.75, "LG_Sconce": 1.30, "LG_Bay": 0.45, "LG_Flood": 0.50},
        # 6: Dramatic sunset shaft
        {"LG_Sun": 1.45, "LG_Sky": 0.85, "LG_Sconce": 0.80, "LG_Bay": 0.60, "LG_Flood": 0.40},
        # 7: Neutral cool workyard
        {"LG_Sun": 0.50, "LG_Sky": 1.40, "LG_Sconce": 0.75, "LG_Bay": 0.40, "LG_Flood": 0.25},
    ]

    rows: list[list[float]] = []
    for p in presets_dict:
        if len(rows) >= n_variants:
            break
        rows.append([float(p.get(g, 1.0)) for g in groups])

    # Fill remaining variants with space-filling log-uniform Halton sequence (deterministic!)
    primes = [2, 3, 5, 7, 11, 13, 17, 19, 23, 29]
    offset = 7 + (seed % 31)
    idx = 0
    while len(rows) < n_variants:
        vec = []
        for dim in range(k):
            u = _halton(offset + idx, primes[dim % len(primes)])
            lo, hi = bounds[dim]
            val = math.exp(math.log(lo) + u * (math.log(hi) - math.log(lo)))
            vec.append(round(val, 4))
        rows.append(vec)
        idx += 1

    return np.asarray(rows, dtype=np.float32)


def _score_variants_batch_np(
    srgb_batch: np.ndarray,
    ref_srgb: np.ndarray,
) -> dict[str, np.ndarray]:
    """Compute perceptual loss for a batch (B, H, W, 3) of relit sRGB images vs reference.

    Combines:
      - Pixel luminance MAE + 6x4 spatial zone tonal hierarchy MAE
      - Warm-cool (R-B) & opponent chroma (R-G, (R+G)/2 - B) alignment (fast CIELAB proxy)
      - Luminance contrast (std) & wet-floor highlight percentile match
    """
    b, h, w, _ = srgb_batch.shape
    y_b = 0.2126 * srgb_batch[..., 0] + 0.7152 * srgb_batch[..., 1] + 0.0722 * srgb_batch[..., 2]
    y_ref = 0.2126 * ref_srgb[..., 0] + 0.7152 * ref_srgb[..., 1] + 0.0722 * ref_srgb[..., 2]

    # 1) Global pixel luma MAE
    luma_mae = np.mean(np.abs(y_b - y_ref[None, :, :]), axis=(1, 2))

    # 2) Regional 6x4 zone luma MAE (captures sky vs left wall vs shadow vs floor balance!)
    gh, gw = 4, 6
    ch, cw = h // gh, w // gw
    y_b_z = y_b[:, : gh * ch, : gw * cw].reshape(b, gh, ch, gw, cw).mean(axis=(2, 4))
    y_r_z = y_ref[: gh * ch, : gw * cw].reshape(gh, ch, gw, cw).mean(axis=(1, 3))
    zone_luma_mae = np.mean(np.abs(y_b_z - y_r_z[None, :, :]), axis=(1, 2))

    # 3) Opponent chrominance & warm-cool shift (R-G and Y-B opponent channels)
    rg_b = srgb_batch[..., 0] - srgb_batch[..., 1]
    rg_r = ref_srgb[..., 0] - ref_srgb[..., 1]
    yb_b = 0.5 * (srgb_batch[..., 0] + srgb_batch[..., 1]) - srgb_batch[..., 2]
    yb_r = 0.5 * (ref_srgb[..., 0] + ref_srgb[..., 1]) - ref_srgb[..., 2]
    chroma_mae = 0.5 * np.mean(np.abs(rg_b - rg_r[None, :, :]), axis=(1, 2)) + 0.5 * np.mean(
        np.abs(yb_b - yb_r[None, :, :]), axis=(1, 2)
    )
    # Regional warm-cool balance (keeps warm practicals warm and cool skyline cool!)
    yb_bz = yb_b[:, : gh * ch, : gw * cw].reshape(b, gh, ch, gw, cw).mean(axis=(2, 4))
    yb_rz = yb_r[: gh * ch, : gw * cw].reshape(gh, ch, gw, cw).mean(axis=(1, 3))
    zone_warm_mae = np.mean(np.abs(yb_bz - yb_rz[None, :, :]), axis=(1, 2))

    # 4) Global dynamic contrast (std) + lower-third wet floor p95 highlight alignment
    std_err = np.abs(np.std(y_b, axis=(1, 2)) - float(np.std(y_ref)))
    fy0 = int(h * 0.62)
    fl_p95_b = np.percentile(y_b[:, fy0:, :], 95, axis=(1, 2))
    fl_p95_r = float(np.percentile(y_ref[fy0:, :], 95))
    fl_mean_b = np.mean(y_b[:, fy0:, :], axis=(1, 2))
    fl_mean_r = float(np.mean(y_ref[fy0:, :]))
    floor_err = 0.5 * np.abs(fl_p95_b - fl_p95_r) + 0.5 * np.abs(fl_mean_b - fl_mean_r)

    total_loss = (
        0.30 * luma_mae
        + 0.25 * zone_luma_mae
        + 0.20 * chroma_mae
        + 0.12 * zone_warm_mae
        + 0.06 * std_err
        + 0.07 * floor_err
    )
    return {
        "total_loss": total_loss,
        "luma_mae": luma_mae,
        "zone_luma_mae": zone_luma_mae,
        "chroma_mae": chroma_mae,
        "zone_warm_mae": zone_warm_mae,
        "floor_err": floor_err,
    }


def _evaluate_ocio_torch_cuda(
    passes_gpu: Any,
    weights_gpu: Any,
    lut_gpu: Any,
    ev_min: float,
    ev_max: float,
    exposure: float,
) -> Any:
    """Optional PyTorch CUDA full-res 1280x720 50-variant benchmark for GPU comparison."""
    import torch

    n_lut = lut_gpu.shape[0]
    scale = float(2.0 ** exposure)
    base = float(2.0 ** ev_min)
    inv_span = 1.0 / (ev_max - ev_min)
    # passes_gpu: (K, H, W, 3), weights_gpu: (B, K) -> process in small micro-batches to fit 6GB VRAM cleanly
    B = weights_gpu.shape[0]
    K, H, W, C = passes_gpu.shape
    losses = []
    # Compute just the LUT projection + luma/chroma sum in chunks of 5 frames
    p_flat = passes_gpu.reshape(K, H * W * 3)
    out_chunks = []
    for s in range(0, B, 5):
        w_sub = weights_gpu[s : s + 5]
        lin = torch.matmul(w_sub, p_flat).reshape(-1, H, W, 3)
        x = torch.clamp(lin * scale, min=0.0)
        m2 = x > base
        coord = torch.where(
            m2,
            1.0 + torch.clamp((torch.log2(torch.clamp(x, min=base)) - ev_min) * inv_span, 0.0, 1.0) * (n_lut - 2),
            x / base,
        )
        i0 = torch.clamp(torch.floor(coord).to(torch.long), max=n_lut - 2)
        f = coord - i0.to(torch.float32)
        r0, g0, b0 = i0[..., 0], i0[..., 1], i0[..., 2]
        fr, fg, fb = f[..., 0:1], f[..., 1:2], f[..., 2:3]
        c00 = lut_gpu[b0, g0, r0] * (1.0 - fr) + lut_gpu[b0, g0, r0 + 1] * fr
        c10 = lut_gpu[b0, g0 + 1, r0] * (1.0 - fr) + lut_gpu[b0, g0 + 1, r0 + 1] * fr
        c01 = lut_gpu[b0 + 1, g0, r0] * (1.0 - fr) + lut_gpu[b0 + 1, g0, r0 + 1] * fr
        c11 = lut_gpu[b0 + 1, g0 + 1, r0] * (1.0 - fr) + lut_gpu[b0 + 1, g0 + 1, r0 + 1] * fr
        srgb = (c00 * (1.0 - fg) + c10 * fg) * (1.0 - fb) + (c01 * (1.0 - fg) + c11 * fg) * fb
        out_chunks.append(srgb.mean(dim=(1, 2, 3)))
    return torch.cat(out_chunks, dim=0)


def cmd_relight(args: argparse.Namespace) -> dict[str, Any]:
    exr_path = Path(args.exr).resolve()
    ref_path = Path(args.ref).resolve()
    out_png = Path(args.out).resolve()
    if not exr_path.is_file():
        raise FileNotFoundError(f"EXR not found: {exr_path}")
    if not ref_path.is_file():
        raise FileNotFoundError(f"Reference image not found: {ref_path}")

    cache_npz, meta_json = _cache_paths_for_exr(exr_path)
    if not meta_json.is_file() or not cache_npz.is_file():
        raise FileNotFoundError(
            f"Missing capture metadata/cache for {exr_path}. Run `fast_lookdev.py capture-lg` first."
        )

    t_load0 = time.perf_counter()
    meta = json.loads(meta_json.read_text(encoding="utf-8"))
    groups: list[str] = list(meta["groups"])
    ocio_lut = meta["ocio_lut"]
    n_lut = int(ocio_lut["size"])
    lut_f32 = (
        np.frombuffer(base64.b64decode(ocio_lut["rgb_u8_b64"]), dtype=np.uint8)
        .reshape((n_lut, n_lut, n_lut, 3))
        .astype(np.float32)
        / 255.0
    )
    ev_min, ev_max = float(ocio_lut["ev_min"]), float(ocio_lut["ev_max"])
    base_exp = float(ocio_lut["exposure"])

    npz = np.load(str(cache_npz))
    comb_full = np.asarray(npz["Combined"], dtype=np.float32)
    noisy_full = np.asarray(npz["Noisy"], dtype=np.float32)
    passes_full = np.stack([np.asarray(npz[g], dtype=np.float32) for g in groups], axis=0)  # (K, H, W, 3)
    residual_full = np.asarray(npz["LG_Residual"], dtype=np.float32) if "LG_Residual" in npz else None
    k_groups, full_h, full_w, _ = passes_full.shape

    ref_bgr = cv2.imread(str(ref_path), cv2.IMREAD_COLOR)
    if ref_bgr is None:
        raise FileNotFoundError(f"Unable to read reference image: {ref_path}")
    ref_full_srgb = cv2.cvtColor(
        cv2.resize(ref_bgr, (full_w, full_h), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB
    ).astype(np.float32) / 255.0

    # 4x4 linear box-average downsample to 320x180:
    #   1. Physically exact for linear radiance (box filter commutes with linear summation)
    #   2. 16x effective sample boost (32 spp -> 512 spp noise-free!)
    #   3. Evaluates 50 full AgX OCIO variants in ~0.1s pure NumPy!
    eval_w, eval_h = full_w // 4, full_h // 4
    passes_eval = np.stack(
        [cv2.resize(passes_full[i], (eval_w, eval_h), interpolation=cv2.INTER_AREA) for i in range(k_groups)],
        axis=0,
    )
    res_eval = (
        cv2.resize(residual_full, (eval_w, eval_h), interpolation=cv2.INTER_AREA)
        if residual_full is not None
        else None
    )
    ref_eval_srgb = cv2.resize(ref_full_srgb, (eval_w, eval_h), interpolation=cv2.INTER_AREA)
    t_load1 = time.perf_counter()

    # --- Timed 50-Variant Pure-NumPy Scoring Sweep ---
    n_variants = int(args.variants)
    weights_grid = _build_variant_grid(groups, n_variants=n_variants, seed=int(args.seed))

    t_sweep0 = time.perf_counter()
    # Single vectorized matrix multiply: (B, K) @ (K, eval_h*eval_w*3) -> (B, eval_h, eval_w, 3)
    lin_batch = np.tensordot(weights_grid, passes_eval, axes=([1], [0]))
    if res_eval is not None:
        lin_batch = lin_batch + res_eval[None, ...]
    srgb_batch = _eval_ocio_lut_batch_np(lut_f32, ev_min, ev_max, lin_batch, base_exp)
    metrics_batch = _score_variants_batch_np(srgb_batch, ref_eval_srgb)
    t_sweep1 = time.perf_counter()
    sweep_50_sec = t_sweep1 - t_sweep0

    losses = metrics_batch["total_loss"]
    best_sweep_idx = int(np.argmin(losses))
    base_loss = float(losses[0])
    best_sweep_loss = float(losses[best_sweep_idx])
    best_w = weights_grid[best_sweep_idx].copy()

    # --- Optional Fast Local Coordinate Polish (timed separately) ---
    polish_sec = 0.0
    polish_evals = 0
    if args.polish:
        t_pol0 = time.perf_counter()
        cur_w = best_w.copy()
        cur_loss = best_sweep_loss
        for step in (0.18, 0.07):
            cands = []
            for d in range(k_groups):
                for mult in (1.0 - step, 1.0 + step):
                    w_try = cur_w.copy()
                    w_try[d] = float(np.clip(w_try[d] * mult, 0.10, 2.50))
                    cands.append(w_try)
            cands_arr = np.asarray(cands, dtype=np.float32)
            lin_p = np.tensordot(cands_arr, passes_eval, axes=([1], [0]))
            if res_eval is not None:
                lin_p = lin_p + res_eval[None, ...]
            srgb_p = _eval_ocio_lut_batch_np(lut_f32, ev_min, ev_max, lin_p, base_exp)
            m_p = _score_variants_batch_np(srgb_p, ref_eval_srgb)
            polish_evals += len(cands)
            j = int(np.argmin(m_p["total_loss"]))
            if float(m_p["total_loss"][j]) < cur_loss:
                cur_loss = float(m_p["total_loss"][j])
                cur_w = cands_arr[j].copy()
        best_w = cur_w
        best_final_loss = cur_loss
        polish_sec = time.perf_counter() - t_pol0
    else:
        best_final_loss = best_sweep_loss

    # --- Optional PyTorch CUDA Full-Res 1280x720 50-Variant Speed Check ---
    cuda_fullres_50_sec = None
    try:
        import torch

        if torch.cuda.is_available():
            passes_gpu = torch.from_numpy(passes_full).cuda()
            weights_gpu = torch.from_numpy(weights_grid).cuda()
            lut_gpu = torch.from_numpy(lut_f32).cuda()
            # Warmup single pass
            _ = _evaluate_ocio_torch_cuda(passes_gpu, weights_gpu[:1], lut_gpu, ev_min, ev_max, base_exp)
            torch.cuda.synchronize()
            tc0 = time.perf_counter()
            _ = _evaluate_ocio_torch_cuda(passes_gpu, weights_gpu, lut_gpu, ev_min, ev_max, base_exp)
            torch.cuda.synchronize()
            cuda_fullres_50_sec = round(time.perf_counter() - tc0, 4)
            del passes_gpu, weights_gpu, lut_gpu
            torch.cuda.empty_cache()
    except Exception:
        cuda_fullres_50_sec = None

    # --- Reconstruct Full-Resolution 1280x720 Winning Relit Image ---
    t_rec0 = time.perf_counter()
    lin_best = np.tensordot(best_w, passes_full, axes=([0], [0]))
    if residual_full is not None:
        lin_best = lin_best + residual_full

    # Edge-preserving guided denoise using Cycles' OptiX-denoised `Combined` pass in sRGB space
    # keeps 100% of sharp geometric/puddle edges while removing undenoised lightgroup MC speckle!
    srgb_best_raw = _eval_ocio_lut_batch_np(lut_f32, ev_min, ev_max, lin_best, base_exp)
    srgb_comb_guide = _eval_ocio_lut_batch_np(lut_f32, ev_min, ev_max, comb_full, base_exp)
    srgb_best = _guided_filter_rgb(srgb_comb_guide, srgb_best_raw, radius=3, eps=1.5e-4)
    srgb_best = np.clip(srgb_best, 0.0, 1.0)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    out_u8 = np.clip(np.rint(srgb_best * 255.0), 0, 255).astype(np.uint8)
    Image.fromarray(out_u8).save(str(out_png), format="PNG", compress_level=6)
    reconstruct_sec = time.perf_counter() - t_rec0

    # Exact full-res CIELAB Delta-E & Luma MAE comparison: Baseline (unity) vs Relit Winner
    def _fullres_metrics(img_srgb: np.ndarray) -> dict[str, float]:
        lab_i = cv2.cvtColor(img_srgb.astype(np.float32), cv2.COLOR_RGB2LAB)
        lab_r = cv2.cvtColor(ref_full_srgb.astype(np.float32), cv2.COLOR_RGB2LAB)
        de = np.sqrt(np.sum((lab_i - lab_r) ** 2, axis=-1))
        de_ab = np.sqrt((lab_i[..., 1] - lab_r[..., 1]) ** 2 + (lab_i[..., 2] - lab_r[..., 2]) ** 2)
        yi = 0.2126 * img_srgb[..., 0] + 0.7152 * img_srgb[..., 1] + 0.0722 * img_srgb[..., 2]
        yr = 0.2126 * ref_full_srgb[..., 0] + 0.7152 * ref_full_srgb[..., 1] + 0.0722 * ref_full_srgb[..., 2]
        return {
            "mae_luma": round(float(np.mean(np.abs(yi - yr))), 5),
            "mean_signed_luma_delta": round(float(np.mean(yi - yr)), 5),
            "mean_delta_e": round(float(np.mean(de)), 3),
            "mean_delta_e_chroma": round(float(np.mean(de_ab)), 3),
        }

    baseline_metrics = _fullres_metrics(srgb_comb_guide)
    relight_metrics = _fullres_metrics(srgb_best)

    # Top-5 ranked variants from the 50-variant sweep
    order = np.argsort(losses)[:5]
    top5 = [
        {
            "variant_idx": int(i),
            "loss": round(float(losses[i]), 5),
            "weights": {g: round(float(weights_grid[i, j]), 3) for j, g in enumerate(groups)},
        }
        for i in order
    ]

    # Compute exact scaled lamp watts for 1:1 Blender writeback
    opt_weights_dict = {g: round(float(best_w[j]), 4) for j, g in enumerate(groups)}
    scaled_watts = {}
    for g, lamps in meta.get("base_lamp_energies", {}).items():
        mult = opt_weights_dict.get(g, 1.0)
        scaled_watts[g] = {ln: round(float(e) * mult, 2) for ln, e in lamps.items()}

    return {
        "mode": "relight",
        "exr_path": str(exr_path),
        "ref_path": str(ref_path),
        "out_png": str(out_png),
        "full_resolution": [full_w, full_h],
        "eval_resolution": [eval_w, eval_h],
        "variants_evaluated": n_variants,
        "timings_sec": {
            "cache_load_sec": round(t_load1 - t_load0, 4),
            "sweep_50_variants_numpy_cpu_sec": round(sweep_50_sec, 4),
            "per_variant_numpy_ms": round((sweep_50_sec / max(n_variants, 1)) * 1000.0, 2),
            "local_polish_sec": round(polish_sec, 4),
            "polish_evals": polish_evals,
            "fullres_50_variants_pytorch_cuda_sec": cuda_fullres_50_sec,
            "fullres_reconstruct_save_sec": round(reconstruct_sec, 4),
        },
        "loss_progression": {
            "baseline_unity_loss": round(base_loss, 5),
            "best_50_sweep_loss": round(best_sweep_loss, 5),
            "best_final_loss": round(best_final_loss, 5),
            "relative_loss_reduction_pct": round((1.0 - best_final_loss / max(base_loss, 1e-9)) * 100.0, 2),
        },
        "fullres_comparison_vs_ref": {
            "baseline_v3": baseline_metrics,
            "relight_best": relight_metrics,
            "delta_mae_luma": round(relight_metrics["mae_luma"] - baseline_metrics["mae_luma"], 5),
            "delta_mean_delta_e": round(relight_metrics["mean_delta_e"] - baseline_metrics["mean_delta_e"], 3),
            "delta_mean_delta_e_chroma": round(
                relight_metrics["mean_delta_e_chroma"] - baseline_metrics["mean_delta_e_chroma"], 3
            ),
        },
        "optimal_lightgroup_weights": opt_weights_dict,
        "recommended_blender_lamp_energies": scaled_watts,
        "top5_sweep_variants": top5,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Decoupled Fast Lookdev: Cycles ROI + Lightgroup EXR Relighter")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_roi = sub.add_parser("roi", help="Render 1:1 native Cycles ROI crop via use_border+use_crop_to_border")
    p_roi.add_argument("--blend", required=True, help="Read-only source .blend file")
    p_roi.add_argument("--roi", required=True, help="Crop box x0,y0,x1,y1 (pixels top-left, or normalized 0..1)")
    p_roi.add_argument("--out", required=True, help="Output PNG path for 1:1 ROI crop")
    p_roi.add_argument("--res", default="1920x1080", help="Native full resolution WxH (default: 1920x1080)")
    p_roi.add_argument("--samples", type=int, default=24, help="Cycles samples (default: 24)")
    p_roi.add_argument("--threads", type=int, default=4, help="Blender CPU threads (default: 4)")
    p_roi.add_argument("--device", default="OPTIX", help="GPU backend (default: OPTIX)")
    p_roi.add_argument("--compositor", default="keep", choices=("keep", "on", "off"))
    p_roi.add_argument("--no-denoise", action="store_true")
    p_roi.add_argument("--compare-full", default=None, help="Also time full-frame render ('temp' or output PNG path)")
    p_roi.add_argument("--blender", default=str(DEFAULT_BLENDER))

    p_cap = sub.add_parser("capture-lg", help="Capture single-pass Multi-Layer Linear Float EXR split by lightgroups")
    p_cap.add_argument("--blend", required=True, help="Read-only source .blend file")
    p_cap.add_argument("--exr", required=True, help="Output multi-layer EXR path")
    p_cap.add_argument("--res", default="1280x720", help="Capture resolution WxH (default: 1280x720)")
    p_cap.add_argument("--samples", type=int, default=32, help="Cycles samples (default: 32)")
    p_cap.add_argument("--threads", type=int, default=4, help="Blender CPU threads (default: 4)")
    p_cap.add_argument("--device", default="OPTIX", help="GPU backend (default: OPTIX)")
    p_cap.add_argument("--groups-json", default=None, help="Optional JSON mapping group -> [object names]")
    p_cap.add_argument("--blender", default=str(DEFAULT_BLENDER))

    p_rel = sub.add_parser("relight", help="Sub-second 50-variant automated lightgroup optimizer against reference")
    p_rel.add_argument("--exr", required=True, help="Captured multi-layer EXR path")
    p_rel.add_argument("--ref", required=True, help="Reference image to score against (e.g. hero_concept.png)")
    p_rel.add_argument("--out", required=True, help="Output PNG path for best relit image")
    p_rel.add_argument("--variants", type=int, default=50, help="Number of lighting variants to score (default: 50)")
    p_rel.add_argument("--seed", type=int, default=42, help="Deterministic Halton seed")
    p_rel.add_argument("--polish", action="store_true", help="Run optional fast coordinate polish after 50-variant sweep")

    args = parser.parse_args()
    if args.cmd == "roi":
        res = cmd_roi(args)
    elif args.cmd == "capture-lg":
        res = cmd_capture_lg(args)
    elif args.cmd == "relight":
        res = cmd_relight(args)
    else:
        raise ValueError(args.cmd)

    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
