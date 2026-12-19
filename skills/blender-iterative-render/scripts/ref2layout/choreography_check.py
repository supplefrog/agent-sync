#!/usr/bin/env python3
"""Stage-0 Reference-to-Scene Choreography & Spatial Lock Gate (zero-overfit, scene-agnostic).

Compares a Blender clay blockout or shaded scene directly against a reference plate +
ref2layout output BEFORE committing hours to lookdev:
  1. 50% Ghost Blend (ref vs scene camera view)
  2. Dual-Color Silhouette Edge Overlay (Cyan=Ref, Magenta=Scene, White=Overlap + Horizon)
  3. Scale-Invariant Inverse-Depth Diff Heatmap + Top-3 Mismatch Regions with Object Names
  4. Elevated 3/4 Orbit / Alt Spatial Honesty View (catches cardboard/cramped tricks)

Strictly read-only on --blend (verifies full SHA-256 unchanged).

Usage:
    python -B choreography_check.py --blend <scene.blend> --ref-dir <ref2layout_dir> --out <out_dir> \
        [--camera CAM_Hero] [--alt-camera CAM_Alt] [--render <existing.png>] [--mode clay|eevee] [--strict]

    # Pure 2D image-only quick check (no Blender launch):
    python -B choreography_check.py --render <render.png> --ref <ref.png> --out <out_dir>
"""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

THIS_DIR = Path(__file__).resolve().parent
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))


def _in_blender() -> bool:
    try:
        import bpy  # type: ignore  # noqa: F401
        return True
    except ImportError:
        return False


def _cli_args(argv: list[str]) -> list[str]:
    return argv[argv.index("--") + 1 :] if "--" in argv else argv[1:]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(4 * 1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def _rankdata(arr: Any) -> Any:
    import numpy as np

    flat = np.asarray(arr, dtype=np.float64).ravel()
    order = np.argsort(flat, kind="mergesort")
    ranks = np.empty_like(flat)
    ranks[order] = np.arange(len(flat), dtype=np.float64)
    # Average ties cleanly
    sorted_vals = flat[order]
    i = 0
    n = len(sorted_vals)
    while i < n:
        j = i + 1
        while j < n and sorted_vals[j] == sorted_vals[i]:
            j += 1
        if j - i > 1:
            avg = 0.5 * (i + j - 1)
            ranks[order[i:j]] = avg
        i = j
    return ranks


def spearman_corr(a: Any, b: Any) -> float:
    import numpy as np

    ra = _rankdata(a)
    rb = _rankdata(b)
    ra -= ra.mean()
    rb -= rb.mean()
    denom = float(np.linalg.norm(ra) * np.linalg.norm(rb))
    return float(np.dot(ra, rb) / denom) if denom > 1e-12 else 0.0


def normalize_inv_depth(depth: Any, sky_depth: float = 120.0) -> Any:
    import numpy as np

    d = np.asarray(depth, dtype=np.float32)
    inv = np.where(np.isfinite(d) & (d > 0.05) & (d < sky_depth), 1.0 / np.clip(d, 0.05, sky_depth), 0.0)
    valid = inv[inv > 0.0]
    if valid.size < 16:
        return np.zeros_like(inv, dtype=np.float32)
    lo = float(np.percentile(valid, 2.0))
    hi = float(np.percentile(valid, 98.0))
    return np.clip((inv - lo) / max(hi - lo, 1e-6), 0.0, 1.0).astype(np.float32)


def compute_edge_alignment(ref_bgr: Any, scene_bgr: Any, tol_frac: float = 0.018) -> Tuple[Dict[str, float], Any]:
    """Compute bidirectional dilated Canny silhouette F1 + dual-color overlay (Cyan=Ref, Magenta=Scene)."""
    import cv2
    import numpy as np

    H, W = ref_bgr.shape[:2]
    sc_r = cv2.resize(scene_bgr, (W, H), interpolation=cv2.INTER_AREA)

    # Edge-preserving bilateral pre-filter suppresses brick/asphalt micro-texture so only structural silhouettes drive edges
    g_ref = cv2.bilateralFilter(cv2.cvtColor(ref_bgr, cv2.COLOR_BGR2GRAY), d=9, sigmaColor=55.0, sigmaSpace=7.0)
    g_sc = cv2.bilateralFilter(cv2.cvtColor(sc_r, cv2.COLOR_BGR2GRAY), d=9, sigmaColor=55.0, sigmaSpace=7.0)

    def _auto_canny(g: Any) -> Any:
        med = float(np.median(g))
        lo = int(max(28, 0.70 * med))
        hi = int(min(235, max(lo + 48, 1.65 * med)))
        return cv2.Canny(g, lo, hi) > 0

    e_ref = _auto_canny(g_ref)
    e_sc = _auto_canny(g_sc)

    rad = max(2, int(round(tol_frac * W)))
    kern = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * rad + 1, 2 * rad + 1))
    d_ref = cv2.dilate(e_ref.astype(np.uint8), kern) > 0
    d_sc = cv2.dilate(e_sc.astype(np.uint8), kern) > 0

    ref_cnt = max(1, int(e_ref.sum()))
    sc_cnt = max(1, int(e_sc.sum()))
    recall = float((e_ref & d_sc).sum() / ref_cnt)
    precision = float((e_sc & d_ref).sum() / sc_cnt)
    f1 = (2.0 * precision * recall / max(precision + recall, 1e-9)) if (precision + recall) > 0 else 0.0

    # Visual overlay: darkened ref background + bright Cyan (ref edges), Magenta (scene edges), White (overlap)
    base = (ref_bgr.astype(np.float32) * 0.32 + sc_r.astype(np.float32) * 0.22).astype(np.uint8)
    k_vis = np.ones((2, 2), dtype=np.uint8)
    er_v = cv2.dilate(e_ref.astype(np.uint8), k_vis) > 0
    es_v = cv2.dilate(e_sc.astype(np.uint8), k_vis) > 0
    both = (er_v & d_sc) | (es_v & d_ref)
    overlay = base.copy()
    overlay[er_v] = (245, 225, 40)      # Cyan (BGR) = Ref
    overlay[es_v] = (225, 65, 245)      # Magenta (BGR) = Scene
    overlay[both & (er_v | es_v)] = (250, 252, 255)  # White = Locked match

    metrics = {
        "edge_recall": round(recall, 4),
        "edge_precision": round(precision, 4),
        "edge_alignment_f1": round(f1, 4),
        "edge_tolerance_px": rad,
    }
    return metrics, overlay


def compare_depth_choreography(
    ref_depth: Any,
    scene_depth: Any,
    scene_objs: Optional[List[List[str]]] = None,
    ref_sky_mask: Optional[Any] = None,
    scene_sky_depth: float = 180.0,
) -> Tuple[Dict[str, Any], Any]:
    """Compare scale-invariant inverse-depth choreography on a 9x16 grid & locate Top-3 mismatch cells."""
    import cv2
    import numpy as np

    # Normalize inverse depths to [0, 1] independently so global scale differences don't mask choreography
    ref_inv_full = normalize_inv_depth(ref_depth, sky_depth=float(np.percentile(ref_depth, 99.5)) * 1.1 + 1.0)
    sc_inv_full = normalize_inv_depth(scene_depth, sky_depth=scene_sky_depth)

    ref_g = cv2.resize(ref_inv_full, (16, 9), interpolation=cv2.INTER_AREA)
    sc_g = cv2.resize(sc_inv_full, (16, 9), interpolation=cv2.INTER_AREA)

    diff_g = sc_g - ref_g  # + = scene CLOSER than ref, - = scene FARTHER/EMPTIER than ref
    mae = float(np.abs(diff_g).mean())
    corr = spearman_corr(ref_g, sc_g)

    # Sky / distant background fraction comparison
    if ref_sky_mask is not None:
        ref_sky_frac = float(np.mean(ref_sky_mask))
    else:
        r_p96 = float(np.percentile(ref_depth, 96.0))
        rh = ref_depth.shape[0]
        v_grid = np.linspace(0.0, 1.0, rh)[:, None]
        ref_sky_frac = float(np.mean((ref_depth >= max(0.84 * r_p96, 18.0)) & (v_grid < 0.66)))

    sh = scene_depth.shape[0]
    sv_grid = np.linspace(0.0, 1.0, sh)[:, None]
    sc_sky_frac = float(np.mean(((~np.isfinite(scene_depth)) | (scene_depth >= scene_sky_depth)) & (sv_grid < 0.72)))
    sky_delta = sc_sky_frac - ref_sky_frac

    # 3x3 region attribution (universal across all scenes, zero hardcoded layout slices)
    row_names = ("top", "mid", "bottom")
    col_names = ("left", "center", "right")
    cells: List[Dict[str, Any]] = []
    for r in range(3):
        for c in range(3):
            r0, r1 = r * 3, (r + 1) * 3
            c0, c1 = int(round(c * 16 / 3)), int(round((c + 1) * 16 / 3))
            signed = float(diff_g[r0:r1, c0:c1].mean())
            abs_err = float(np.abs(diff_g[r0:r1, c0:c1]).mean())
            objs: List[str] = []
            if scene_objs is not None:
                oh, ow = len(scene_objs), len(scene_objs[0])
                or0, or1 = int(round(r * oh / 3)), int(round((r + 1) * oh / 3))
                oc0, oc1 = int(round(c * ow / 3)), int(round((c + 1) * ow / 3))
                cnt: Counter[str] = Counter()
                for yy in range(or0, or1):
                    for xx in range(oc0, oc1):
                        nm = scene_objs[yy][xx]
                        if nm:
                            cnt[nm] += 1
                objs = [k for k, _ in cnt.most_common(3)]
            direction = "CLOSER/DENSER than ref" if signed > 0.04 else ("FARTHER/EMPTIER than ref" if signed < -0.04 else "aligned")
            cells.append(
                {
                    "region": f"{row_names[r]}-{col_names[c]}",
                    "grid_rc": [r, c],
                    "signed_inv_depth_delta": round(signed, 4),
                    "abs_inv_depth_err": round(abs_err, 4),
                    "diagnosis": direction,
                    "top_objects": objs,
                }
            )
    cells.sort(key=lambda x: x["abs_inv_depth_err"], reverse=True)

    # Signed diverging heatmap: Blue = scene farther/emptier, Red/Orange = scene closer/looming, Dark = aligned
    diff_vis_small = cv2.resize(diff_g, (320, 180), interpolation=cv2.INTER_LINEAR)
    norm_u8 = np.clip((diff_vis_small * 1.8 + 0.5) * 255.0, 0, 255).astype(np.uint8)
    heat = cv2.applyColorMap(norm_u8, cv2.COLORMAP_TURBO)
    # Attenuate small residuals near zero so only genuine choreography mismatches glow brightly
    mag = np.clip(np.abs(diff_vis_small) / 0.28, 0.0, 1.0)[..., None]
    heat_bgr = (heat.astype(np.float32) * (0.22 + 0.78 * mag)).astype(np.uint8)

    metrics = {
        "depth_rank_corr": round(corr, 4),
        "inv_depth_mae": round(mae, 4),
        "ref_sky_fraction": round(ref_sky_frac, 4),
        "scene_sky_fraction": round(sc_sky_frac, 4),
        "sky_fraction_delta": round(sky_delta, 4),
        "top_mismatch_regions": cells[:3],
        "all_regions_3x3": cells,
    }
    return metrics, heat_bgr


def _draw_bar(img_bgr: Any, title: str, subtitle: str = "") -> Any:
    import cv2

    out = img_bgr.copy()
    bh = 34 if not subtitle else 50
    ov = out.copy()
    cv2.rectangle(ov, (0, 0), (out.shape[1], bh), (14, 18, 26), -1)
    cv2.addWeighted(ov, 0.80, out, 0.20, 0.0, out)
    cv2.putText(out, title, (12, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.56, (240, 244, 250), 1, cv2.LINE_AA)
    if subtitle:
        cv2.putText(out, subtitle, (12, 42), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (150, 220, 255), 1, cv2.LINE_AA)
    return out


# ---------------------------------------------------------------------------
# Blender Worker (strictly read-only — never saves the input .blend!)
# ---------------------------------------------------------------------------
def _run_blender_worker(args: argparse.Namespace) -> int:
    import bpy  # type: ignore
    import numpy as np
    from mathutils import Vector  # type: ignore

    out_dir = Path(args.worker_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    scene = bpy.context.scene
    cam = bpy.data.objects.get(args.camera) if args.camera else scene.camera
    if cam is None or cam.type != "CAMERA":
        cam = next((o for o in scene.objects if o.type == "CAMERA"), None)
    if cam is None:
        raise RuntimeError(f"Camera {args.camera!r} not found in scene")
    scene.camera = cam

    # Sync hide_viewport to hide_render ephemerally so BVH raycast matches render visibility 1:1
    for obj in scene.objects:
        if obj.type == "MESH":
            obj.hide_viewport = obj.hide_render
    bpy.context.view_layer.update()
    deps = bpy.context.evaluated_depsgraph_get()

    # Exact camera intrinsics & horizon line from world orientation
    W = int(args.width)
    H = int(args.height)
    scene.render.resolution_x = W
    scene.render.resolution_y = H
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"

    cd = cam.data
    sensor_w = float(cd.sensor_width)
    lens_mm = float(cd.lens)
    hfov_deg = math.degrees(2.0 * math.atan(sensor_w / (2.0 * max(lens_mm, 1e-4))))
    fx = W * lens_mm / max(sensor_w, 1e-4)
    cam_fwd = (cam.matrix_world.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized()
    pitch_rad = math.asin(max(-0.999, min(0.999, float(cam_fwd.z))))
    v_horizon_norm = 0.5 + (fx * math.tan(pitch_rad)) / max(float(H), 1.0)

    # Exact 160x90 BVH depth & object-attribution raycast (~0.08s, engine-independent!)
    gw, gh = 160, max(45, int(round(160 * H / max(W, 1))))
    frame_pts = [Vector(p) for p in cd.view_frame(scene=scene)]
    # Sort robustly into tl, tr, bl in camera-local XY (+X right, +Y up, -Z forward)
    top_pts = sorted(frame_pts, key=lambda p: p.y, reverse=True)[:2]
    bot_pts = sorted(frame_pts, key=lambda p: p.y)[:2]
    tl, tr = sorted(top_pts, key=lambda p: p.x)
    bl, _br = sorted(bot_pts, key=lambda p: p.x)

    cam_origin = cam.matrix_world.translation.copy()
    cam_rot = cam.matrix_world.to_3x3()

    depth_grid = np.full((gh, gw), 500.0, dtype=np.float32)
    obj_grid: List[List[str]] = [["" for _ in range(gw)] for _ in range(gh)]
    hit_points: List[Vector] = []

    for iy in range(gh):
        v = (iy + 0.5) / gh
        row_start = tl.lerp(bl, v)
        row_delta = tr - tl
        for ix in range(gw):
            u = (ix + 0.5) / gw
            p_loc = row_start + row_delta * u
            ray_d = (cam_rot @ p_loc).normalized()
            hit, loc, _nrm, _idx, hit_obj, _mat = scene.ray_cast(deps, cam_origin, ray_d, distance=450.0)
            if hit and hit_obj is not None:
                z_planar = float((loc - cam_origin).dot(cam_fwd))
                if z_planar > 0.05:
                    depth_grid[iy, ix] = z_planar
                    obj_grid[iy][ix] = hit_obj.name
                    if z_planar < 45.0:
                        hit_points.append(loc)

    np.save(out_dir / "scene_depth.npy", depth_grid)
    (out_dir / "scene_objects.json").write_text(json.dumps(obj_grid), encoding="utf-8")

    # Render fast hero view (unless user supplied an existing render)
    hero_png = out_dir / "scene_hero.png"
    orbit_png = out_dir / "scene_orbit.png"
    if not args.skip_hero_render:
        if args.mode == "clay":
            scene.render.engine = "BLENDER_WORKBENCH"
            scene.display.shading.light = "STUDIO"
            scene.display.shading.color_type = "MATERIAL"
            scene.display.shading.show_cavity = True
            scene.display.shading.cavity_type = "BOTH"
            scene.display.shading.show_shadows = True
        else:
            scene.render.engine = "BLENDER_EEVEE"
            scene.eevee.taa_render_samples = 8
        scene.render.filepath = str(hero_png)
        bpy.ops.render.render(write_still=True)

    # Render elevated 3/4 spatial-honesty view (uses CAM_Alt if present, else auto-placed 3/4 orbit)
    alt_cam = bpy.data.objects.get(args.alt_camera) if args.alt_camera else bpy.data.objects.get("CAM_Alt")
    if alt_cam is None or alt_cam.type != "CAMERA":
        if hit_points:
            xs = sorted(p.x for p in hit_points)
            ys = sorted(p.y for p in hit_points)
            zs = sorted(p.z for p in hit_points)
            mid = Vector((xs[len(xs) // 2], ys[len(ys) // 2], max(1.0, zs[len(zs) // 2])))
            span = max(8.0, min(26.0, (ys[int(0.85 * len(ys))] - ys[int(0.15 * len(ys))])))
        else:
            mid = cam_origin + cam_fwd * 10.0
            span = 14.0
        right_w = (cam_rot @ Vector((1.0, 0.0, 0.0))).normalized()
        orbit_loc = mid - cam_fwd * (span * 0.95) + right_w * (span * 0.65) + Vector((0.0, 0.0, max(6.5, span * 0.55)))
        od = bpy.data.cameras.new("_Choreo_OrbitCam")
        od.lens = 24.0
        od.sensor_width = 36.0
        od.clip_end = 500.0
        alt_cam = bpy.data.objects.new("_Choreo_OrbitCam", od)
        alt_cam.location = orbit_loc
        alt_cam.rotation_euler = (mid - orbit_loc).to_track_quat("-Z", "Y").to_euler()
        scene.collection.objects.link(alt_cam)

    scene.camera = alt_cam
    if args.mode == "clay":
        scene.render.engine = "BLENDER_WORKBENCH"
        scene.display.shading.light = "STUDIO"
        scene.display.shading.show_cavity = True
    else:
        scene.render.engine = "BLENDER_EEVEE"
        scene.eevee.taa_render_samples = 8
    scene.render.filepath = str(orbit_png)
    bpy.ops.render.render(write_still=True)

    cam_meta = {
        "camera_name": cam.name,
        "alt_camera_name": alt_cam.name,
        "lens_mm": round(lens_mm, 3),
        "sensor_width_mm": round(sensor_w, 3),
        "hfov_deg": round(hfov_deg, 2),
        "location_world": [round(float(v), 3) for v in cam_origin],
        "pitch_deg": round(math.degrees(pitch_rad), 2),
        "v_horizon_norm": round(v_horizon_norm, 4),
    }
    (out_dir / "camera_meta.json").write_text(json.dumps(cam_meta, indent=2), encoding="utf-8")
    return 0


# ---------------------------------------------------------------------------
# Host Coordinator & Sheet Composer
# ---------------------------------------------------------------------------
def _find_blender(explicit: Optional[str] = None) -> Path:
    from ref2layout import find_blender

    b = find_blender(explicit)
    if b is None:
        raise FileNotFoundError("Blender executable not found; pass --blender <path>")
    return b


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Stage-0 Reference-to-Scene Choreography & Spatial Lock Gate.")
    p.add_argument("--blend", default=None, help="Target .blend file (read-only, SHA-256 verified).")
    p.add_argument("--ref-dir", default=None, help="Output directory from ref2layout (contains report.json & depth_metric.npy).")
    p.add_argument("--ref", default=None, help="Reference image path (inferred automatically from --ref-dir if omitted).")
    p.add_argument("--render", default=None, help="Optional existing scene render PNG (used for 2D mode or to skip hero re-render).")
    p.add_argument("--out", required=True, help="Output directory for choreography_sheet.png and choreography_report.json.")
    p.add_argument("--camera", default="CAM_Hero", help="Hero camera name (default: CAM_Hero).")
    p.add_argument("--alt-camera", default="CAM_Alt", help="Optional Alt/Orbit camera name (auto-generated if absent).")
    p.add_argument("--mode", choices=("clay", "eevee"), default="clay", help="Fast Blender preview mode (default: clay).")
    p.add_argument("--width", type=int, default=860, help="Panel render width (default: 860).")
    p.add_argument("--min-depth-corr", type=float, default=0.72, help="Min Spearman inverse-depth correlation (default: 0.72).")
    p.add_argument("--max-depth-mae", type=float, default=0.16, help="Max normalized inverse-depth MAE (default: 0.16).")
    p.add_argument("--max-horizon-delta", type=float, default=0.08, help="Max horizon line delta fraction of frame height (default: 0.08).")
    p.add_argument("--max-sky-delta", type=float, default=0.16, help="Max sky/far-background fraction delta (default: 0.16).")
    p.add_argument("--strict", action="store_true", help="Exit non-zero if any blocking choreography gate fails.")
    p.add_argument("--blender", default=None, help="Explicit Blender executable path.")
    p.add_argument("--worker-dir", default=None, help=argparse.SUPPRESS)
    p.add_argument("--height", type=int, default=484, help=argparse.SUPPRESS)
    p.add_argument("--skip-hero-render", action="store_true", help=argparse.SUPPRESS)
    return p


def _run_host(args: argparse.Namespace) -> int:
    import cv2
    import numpy as np

    t0 = time.perf_counter()
    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    ref_report: Optional[Dict[str, Any]] = None
    ref_depth: Optional[np.ndarray] = None
    ref_path: Optional[Path] = Path(args.ref).resolve() if args.ref else None

    if args.ref_dir:
        rd = Path(args.ref_dir).resolve()
        rp = rd / "report.json"
        if rp.is_file():
            ref_report = json.loads(rp.read_text(encoding="utf-8"))
            if ref_path is None and ref_report.get("input_image"):
                ref_path = Path(ref_report["input_image"]).resolve()
        dp = rd / "depth_metric.npy"
        if dp.is_file():
            ref_depth = np.load(dp)

    if ref_path is None or not ref_path.is_file():
        raise FileNotFoundError(f"Reference image not found (pass --ref or --ref-dir): {ref_path}")

    ref_bgr = cv2.imread(str(ref_path), cv2.IMREAD_COLOR)
    if ref_bgr is None:
        raise RuntimeError(f"Failed to read reference image: {ref_path}")
    rH, rW = ref_bgr.shape[:2]
    pw = int(args.width)
    ph = max(2, int(round(pw * rH / max(rW, 1))))
    ref_small = cv2.resize(ref_bgr, (pw, ph), interpolation=cv2.INTER_AREA)

    sha_before: Optional[str] = None
    sha_after: Optional[str] = None
    cam_meta: Dict[str, Any] = {}
    scene_depth: Optional[np.ndarray] = None
    scene_objs: Optional[List[List[str]]] = None
    scene_hero_bgr: Optional[np.ndarray] = None
    orbit_bgr: Optional[np.ndarray] = None

    if args.render:
        render_p = Path(args.render).resolve()
        scene_hero_bgr = cv2.imread(str(render_p), cv2.IMREAD_COLOR)
        if scene_hero_bgr is None:
            raise FileNotFoundError(f"Failed to read --render image: {render_p}")

    if args.blend:
        blend_p = Path(args.blend).resolve()
        if not blend_p.is_file():
            raise FileNotFoundError(f"Blend file not found: {blend_p}")
        sha_before = _sha256(blend_p)
        blender_exe = _find_blender(args.blender)
        with tempfile.TemporaryDirectory(prefix="choreo_chk_") as td:
            cmd = [
                str(blender_exe),
                "-b",
                "--factory-startup",
                str(blend_p),
                "--python-exit-code",
                "1",
                "--python",
                str(Path(__file__).resolve()),
                "--",
                "--out",
                str(out_dir),
                "--worker-dir",
                td,
                "--camera",
                args.camera,
                "--alt-camera",
                args.alt_camera,
                "--mode",
                args.mode,
                "--width",
                str(pw),
                "--height",
                str(ph),
            ]
            if scene_hero_bgr is not None:
                cmd.append("--skip-hero-render")
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
            sha_after = _sha256(blend_p)
            if sha_before != sha_after:
                raise RuntimeError(f"READ-ONLY VIOLATION: {blend_p.name} SHA-256 mutated!")
            if proc.returncode != 0:
                raise RuntimeError(
                    f"Blender choreography worker failed (rc={proc.returncode}):\n"
                    f"{proc.stderr[-1500:]}\n{proc.stdout[-1500:]}"
                )
            td_p = Path(td)
            scene_depth = np.load(td_p / "scene_depth.npy")
            scene_objs = json.loads((td_p / "scene_objects.json").read_text(encoding="utf-8"))
            cam_meta = json.loads((td_p / "camera_meta.json").read_text(encoding="utf-8"))
            if scene_hero_bgr is None and (td_p / "scene_hero.png").is_file():
                scene_hero_bgr = cv2.imread(str(td_p / "scene_hero.png"), cv2.IMREAD_COLOR)
            if (td_p / "scene_orbit.png").is_file():
                orbit_bgr = cv2.imread(str(td_p / "scene_orbit.png"), cv2.IMREAD_COLOR)

    if scene_hero_bgr is None:
        raise ValueError("Provide --blend <scene.blend> and/or --render <render.png>")

    scene_small = cv2.resize(scene_hero_bgr, (pw, ph), interpolation=cv2.INTER_AREA)

    # 1. 50% Ghost Blend
    ghost = cv2.addWeighted(ref_small, 0.50, scene_small, 0.50, 0.0)

    # 2. Dual-color Silhouette Edge Overlay + Horizon lines
    edge_metrics, edge_vis = compute_edge_alignment(ref_small, scene_small)
    ref_v_hor = float(ref_report["camera_recovered"]["v_horizon_norm"]) if ref_report else None
    sc_v_hor = float(cam_meta["v_horizon_norm"]) if "v_horizon_norm" in cam_meta else None
    horizon_delta = abs(sc_v_hor - ref_v_hor) if (ref_v_hor is not None and sc_v_hor is not None) else None

    if ref_v_hor is not None:
        yv = int(np.clip(round(ref_v_hor * ph), 0, ph - 1))
        cv2.line(edge_vis, (0, yv), (pw - 1, yv), (245, 225, 40), 1, cv2.LINE_AA)
    if sc_v_hor is not None:
        yv = int(np.clip(round(sc_v_hor * ph), 0, ph - 1))
        cv2.line(edge_vis, (0, yv), (pw - 1, yv), (225, 65, 245), 1, cv2.LINE_AA)

    # 3. Depth-Layer Choreography Diff
    depth_metrics: Dict[str, Any] = {}
    if ref_depth is not None and scene_depth is not None:
        depth_metrics, heat_raw = compare_depth_choreography(ref_depth, scene_depth, scene_objs=scene_objs)
        heat_vis = cv2.resize(heat_raw, (pw, ph), interpolation=cv2.INTER_LINEAR)
        # Draw Top-3 mismatch boxes on heatmap
        for idx, reg in enumerate(depth_metrics["top_mismatch_regions"], start=1):
            rr, cc = reg["grid_rc"]
            x0, x1 = int(round(cc * pw / 3)), int(round((cc + 1) * pw / 3))
            y0, y1 = int(round(rr * ph / 3)), int(round((rr + 1) * ph / 3))
            col = (70, 120, 255) if reg["signed_inv_depth_delta"] > 0 else (255, 190, 70)
            cv2.rectangle(heat_vis, (x0 + 2, y0 + 2), (x1 - 2, y1 - 2), col, 2)
            tag = f"#{idx} {reg['region']} ({reg['signed_inv_depth_delta']:+.2f})"
            cv2.putText(heat_vis, tag, (x0 + 8, max(62, y0 + 24)), cv2.FONT_HERSHEY_SIMPLEX, 0.44, (255, 255, 255), 1, cv2.LINE_AA)
    else:
        heat_vis = cv2.absdiff(ref_small, scene_small)

    # 4. Orbit spatial honesty panel (or clean scene view in 2D-only mode)
    panel4 = cv2.resize(orbit_bgr, (pw, ph), interpolation=cv2.INTER_AREA) if orbit_bgr is not None else scene_small.copy()

    # Evaluate blocking gates (strictly reference-relative, zero scene presets)
    failures: List[Dict[str, Any]] = []
    if depth_metrics:
        if depth_metrics["depth_rank_corr"] < args.min_depth_corr:
            failures.append(
                {
                    "metric": "depth_rank_corr",
                    "measured": depth_metrics["depth_rank_corr"],
                    "required": f">= {args.min_depth_corr:.2f}",
                    "fix": "Match foreground/midground/background depth layers to ref2layout scaffold before lookdev.",
                }
            )
        if depth_metrics["inv_depth_mae"] > args.max_depth_mae:
            failures.append(
                {
                    "metric": "inv_depth_mae",
                    "measured": depth_metrics["inv_depth_mae"],
                    "required": f"<= {args.max_depth_mae:.2f}",
                    "fix": f"Fix top depth mismatch: {depth_metrics['top_mismatch_regions'][0]['region']} ({depth_metrics['top_mismatch_regions'][0]['diagnosis']}).",
                }
            )
        if abs(depth_metrics["sky_fraction_delta"]) > args.max_sky_delta:
            failures.append(
                {
                    "metric": "sky_fraction_delta",
                    "measured": depth_metrics["sky_fraction_delta"],
                    "required": f"|delta| <= {args.max_sky_delta:.2f}",
                    "fix": "Adjust camera framing/height/focal length or distant horizon elevation to match ref sky opening.",
                }
            )
    if horizon_delta is not None and horizon_delta > args.max_horizon_delta:
        failures.append(
            {
                "metric": "horizon_delta_norm",
                "measured": round(horizon_delta, 4),
                "required": f"<= {args.max_horizon_delta:.2f}",
                "fix": f"Adjust camera pitch/height (scene horizon v={sc_v_hor:.3f} vs ref v={ref_v_hor:.3f}).",
            }
        )

    passed = len(failures) == 0

    # Compose 2x2 diagnostic sheet
    cam_sub = (
        f"Scene: {cam_meta.get('lens_mm', '?')}mm (HFOV {cam_meta.get('hfov_deg', '?')} deg), Z={cam_meta.get('location_world', [0,0,0])[2]:.2f}m"
        if cam_meta
        else "2D Render vs Reference"
    )
    tl = _draw_bar(ghost, "1. 50% Ghost Blend (Ref + Scene)", cam_sub)
    hor_txt = f" | dHorizon={horizon_delta:.3f}" if horizon_delta is not None else ""
    tr = _draw_bar(
        edge_vis,
        "2. Silhouette Edges (Cyan=Ref, Magenta=Scene, White=Match)",
        f"Edge F1={edge_metrics['edge_alignment_f1']:.3f} (P={edge_metrics['edge_precision']:.2f}, R={edge_metrics['edge_recall']:.2f}){hor_txt}",
    )
    if depth_metrics:
        top0 = depth_metrics["top_mismatch_regions"][0]
        bl = _draw_bar(
            heat_vis,
            "3. Inverse-Depth Diff (Red=Closer/Looming, Blue=Farther/Emptier)",
            f"RankCorr={depth_metrics['depth_rank_corr']:.3f} | MAE={depth_metrics['inv_depth_mae']:.3f} | dSky={depth_metrics['sky_fraction_delta']:+.3f} | #1: {top0['region']}",
        )
    else:
        bl = _draw_bar(heat_vis, "3. Pixel AbsDiff (Supply --blend + --ref-dir for 3D Depth Diff)")
    br = _draw_bar(
        panel4,
        "4. Elevated 3/4 Spatial Honesty View" if orbit_bgr is not None else "4. Scene View",
        f"{'PASS' if passed else f'FAIL ({len(failures)} blockers)'} | Alt Cam: {cam_meta.get('alt_camera_name', 'N/A')}",
    )

    sep = 4
    sheet = np.full((ph * 2 + sep, pw * 2 + sep, 3), 20, dtype=np.uint8)
    sheet[0:ph, 0:pw] = tl
    sheet[0:ph, pw + sep :] = tr
    sheet[ph + sep :, 0:pw] = bl
    sheet[ph + sep :, pw + sep :] = br
    sheet_path = out_dir / "choreography_sheet.png"
    cv2.imwrite(str(sheet_path), sheet)

    report = {
        "schema": "choreography-check/v1",
        "blend": str(Path(args.blend).resolve()) if args.blend else None,
        "ref_image": str(ref_path),
        "ref_dir": str(Path(args.ref_dir).resolve()) if args.ref_dir else None,
        "sha256_unchanged": (sha_before == sha_after) if sha_before else True,
        "camera": cam_meta,
        "ref_camera": ref_report.get("camera_recovered") if ref_report else None,
        "horizon_delta_norm": round(horizon_delta, 4) if horizon_delta is not None else None,
        "edge_metrics": edge_metrics,
        "depth_metrics": depth_metrics,
        "passed": passed,
        "blocking_count": len(failures),
        "blocking_failures": failures,
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "outputs": {
            "choreography_sheet_png": str(sheet_path),
        },
    }
    report_path = out_dir / "choreography_report.json"
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    for bf in failures:
        print(f"BLOCK choreography {bf['metric']}: {bf['measured']} (req {bf['required']}) -> {bf['fix']}")
    corr_s = f"corr={depth_metrics['depth_rank_corr']:.3f} mae={depth_metrics['inv_depth_mae']:.3f} dSky={depth_metrics['sky_fraction_delta']:+.3f} " if depth_metrics else ""
    print(
        f"CHOREOGRAPHY CHECK {'PASS' if passed else 'FAIL'} "
        f"({corr_s}edgeF1={edge_metrics['edge_alignment_f1']:.3f} blockers={len(failures)} elapsed={report['elapsed_s']}s) -> {sheet_path}"
    )
    return 1 if (args.strict and not passed) else 0


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(_cli_args(sys.argv if argv is None else argv))
    return _run_blender_worker(args) if _in_blender() else _run_host(args)


if __name__ == "__main__":
    raise SystemExit(main())
