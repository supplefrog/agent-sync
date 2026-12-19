#!/usr/bin/env python3
"""ref2layout: Fast single-image reference -> metric depth, normals, VP camera, and 3D blocking mesh.

Usage:
    python ref2layout.py --image <ref.png> --out <dir> [--blend]
"""

from __future__ import annotations

import argparse
import glob
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Optional

import cv2
import numpy as np

THIS_DIR = Path(__file__).resolve().parent
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

from camera_vp import estimate_camera_from_vps, estimate_ground_plane_and_pose
from depth_estimator import DEFAULT_MODEL, estimate_metric_depth
from geometry_export import compute_camera_normals, export_blocking_obj
from space_calibration import (
    calibrate_metric_scale,
    emit_ref_scale_spec,
    measure_reference_space,
    render_metric_plan,
)


def find_blender(explicit: Optional[str] = None) -> Optional[Path]:
    """Locate Blender executable from explicit path, PATH, or standard Windows install."""
    if explicit:
        p = Path(explicit)
        if p.is_file():
            return p
        raise FileNotFoundError(f"Specified Blender executable not found: {explicit}")
    which = shutil.which("blender")
    if which:
        return Path(which)
    candidates = sorted(
        glob.glob(r"C:\Program Files\Blender Foundation\Blender *\blender.exe"),
        reverse=True,
    )
    for c in candidates:
        p = Path(c)
        if p.is_file():
            return p
    return None


def _draw_label_bar(img_bgr: np.ndarray, title: str, subtitle: str = "") -> np.ndarray:
    """Draw a clean dark translucent label strip along the top edge of a panel."""
    out = img_bgr.copy()
    bar_h = 34 if not subtitle else 50
    overlay = out.copy()
    cv2.rectangle(overlay, (0, 0), (out.shape[1], bar_h), (16, 18, 24), -1)
    cv2.addWeighted(overlay, 0.78, out, 0.22, 0.0, out)
    cv2.putText(out, title, (12, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.58, (240, 244, 248), 1, cv2.LINE_AA)
    if subtitle:
        cv2.putText(out, subtitle, (12, 42), cv2.FONT_HERSHEY_SIMPLEX, 0.44, (150, 220, 255), 1, cv2.LINE_AA)
    return out


def _draw_ref_vp_overlay(ref_bgr: np.ndarray, camera: Dict[str, Any], pose: Dict[str, Any]) -> np.ndarray:
    """Draw detected horizon line and primary vanishing point on the reference panel."""
    vis = ref_bgr.copy()
    H, W = vis.shape[:2]
    v_h = int(round(camera["v_horizon_norm"] * H))
    cv2.line(vis, (0, v_h), (W - 1, v_h), (0, 220, 255), 2, cv2.LINE_AA)
    cv2.putText(
        vis,
        f"VP Horizon v={camera['v_horizon_norm']:.3f}",
        (14, max(62, v_h - 8)),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.5,
        (0, 220, 255),
        1,
        cv2.LINE_AA,
    )

    if pose.get("v_horizon_ground_plane_norm") is not None:
        v_gp = int(round(pose["v_horizon_ground_plane_norm"] * H))
        cv2.line(vis, (0, v_gp), (W - 1, v_gp), (80, 255, 120), 1, cv2.LINE_AA)

    for vp in camera.get("vanishing_points", []):
        uv = vp.get("norm_uv")
        if uv and 0.0 <= uv[0] <= 1.0 and 0.0 <= uv[1] <= 1.0:
            px, py = int(round(uv[0] * W)), int(round(uv[1] * H))
            cv2.circle(vis, (px, py), 10, (0, 220, 255), 2, cv2.LINE_AA)
            cv2.drawMarker(vis, (px, py), (0, 220, 255), cv2.MARKER_CROSS, 18, 2, cv2.LINE_AA)
    return vis


def _compose_alignment_check(
    ref_bgr: np.ndarray,
    render_dir: Path,
    camera: Dict[str, Any],
    pose: Dict[str, Any],
    mesh_stats: Dict[str, Any],
    out_png: Path,
) -> Dict[str, Any]:
    """Assemble a 2x2 diagnostic alignment sheet and measure CAM_Ref reprojection fidelity."""
    p_reproj_raw = cv2.imread(str(render_dir / "panel_cam_reproj.png"), cv2.IMREAD_UNCHANGED)
    p_wire = cv2.imread(str(render_dir / "panel_cam_wire.png"), cv2.IMREAD_COLOR)
    p_orbit = cv2.imread(str(render_dir / "panel_orbit.png"), cv2.IMREAD_COLOR)
    if p_reproj_raw is None or p_wire is None or p_orbit is None:
        raise RuntimeError("Missing Blender rendered panels for alignment_check.png")

    ph, pw = p_reproj_raw.shape[:2]
    ref_small = cv2.resize(ref_bgr, (pw, ph), interpolation=cv2.INTER_AREA)

    # Exact geometric coverage mask from RGBA alpha channel
    if p_reproj_raw.ndim == 3 and p_reproj_raw.shape[2] == 4:
        alpha = p_reproj_raw[:, :, 3].astype(np.float32) / 255.0
        p_reproj_bgr = p_reproj_raw[:, :, :3]
        covered = alpha > 0.95
        bg_slate = np.full_like(p_reproj_bgr, (48, 42, 38))
        p_reproj = np.clip(
            p_reproj_bgr.astype(np.float32) * alpha[..., None]
            + bg_slate.astype(np.float32) * (1.0 - alpha[..., None]),
            0,
            255,
        ).astype(np.uint8)
    else:
        p_reproj = p_reproj_raw
        p_reproj_bgr = p_reproj_raw
        covered = np.ones((ph, pw), dtype=bool)

    coverage = float(covered.mean())
    if covered.sum() > 100:
        diff = np.abs(p_reproj_bgr[covered].astype(np.float32) - ref_small[covered].astype(np.float32))
        mae_255 = float(diff.mean())
        mse = float(np.mean(diff ** 2))
        psnr_db = float(10.0 * np.log10((255.0 ** 2) / max(mse, 1e-6)))
    else:
        mae_255, psnr_db = 999.0, 0.0

    # Build clean 4-panel sheet
    tl = _draw_ref_vp_overlay(ref_small, camera, pose)
    tl = _draw_label_bar(
        tl,
        "1. Reference Plate + VP Horizon",
        f"f={camera['focal_length_mm']:.1f}mm ({camera['method']}, conf={camera['confidence']:.2f}) | pitch={camera['pitch_deg']:+.2f} deg",
    )
    tr = _draw_label_bar(
        p_reproj,
        "2. Blender CAM_Ref Reprojection (Ref_Blocking_Mesh)",
        f"Coverage={coverage*100:.1f}% | MAE={mae_255:.1f}/255 | PSNR={psnr_db:.1f} dB",
    )
    bl = _draw_label_bar(
        p_wire,
        "3. CAM_Ref Wireframe + Z=0 Metric Ground Grid",
        f"{mesh_stats['triangles']:,} tris (pruned {mesh_stats['pruned_ratio']*100:.1f}% depth cliffs) | eye Z={pose['eye_height_m']:.2f}m",
    )
    br = _draw_label_bar(
        p_orbit,
        "4. CAM_Orbit 3/4 Metric 3D Scaffold (Y-fwd, Z-up)",
        f"Ground Z=0 (inliers={pose['ground_inlier_ratio']*100:.0f}%, RMSE={pose['ground_rmse_m']:.3f}m) | Orange=CAM_Ref",
    )

    sep = 4
    grid_h = ph * 2 + sep
    grid_w = pw * 2 + sep
    canvas = np.full((grid_h, grid_w, 3), 24, dtype=np.uint8)
    canvas[0:ph, 0:pw] = tl
    canvas[0:ph, pw + sep : pw * 2 + sep] = tr
    canvas[ph + sep : ph * 2 + sep, 0:pw] = bl
    canvas[ph + sep : ph * 2 + sep, pw + sep : pw * 2 + sep] = br

    cv2.imwrite(str(out_png), canvas)
    return {
        "mesh_screen_coverage": round(coverage, 4),
        "reproj_mae_rgb255": round(mae_255, 2),
        "reproj_psnr_db": round(psnr_db, 2),
        "alignment_check_path": str(out_png.resolve()),
    }


def run_pipeline(
    image_path: Path,
    out_dir: Path,
    model_id: str = DEFAULT_MODEL,
    device: str = "auto",
    use_fp16: bool = False,
    mesh_width: int = 320,
    discont_ratio: float = 1.08,
    max_depth_clip: Optional[float] = None,
    build_blend: bool = False,
    blender_exe: Optional[str] = None,
    anchors: Optional[list[str]] = None,
    eye_height_m: Optional[float] = None,
    write_plan: bool = True,
) -> Dict[str, Any]:
    """Run full ref2layout pipeline and write calibrated outputs, 1m plan, scale spec, and report.json."""
    t_total0 = time.perf_counter()
    image_path = image_path.resolve()
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    image_bgr = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
    if image_bgr is None:
        raise FileNotFoundError(f"Unable to load image: {image_path}")
    image_rgb = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB)
    H, W = image_bgr.shape[:2]

    # Stage 1: Metric depth estimation on CUDA
    depth_res = estimate_metric_depth(
        image_path=image_path,
        model_id=model_id,
        device=device,
        use_fp16=use_fp16,
    )
    depth_raw = depth_res.depth_metric

    # Stage 2: Vanishing-point / perspective camera estimation
    t_vp0 = time.perf_counter()
    camera = estimate_camera_from_vps(image_bgr)
    vp_s = time.perf_counter() - t_vp0

    # Stage 3: Camera-space surface normals from bilateral-smoothed metric XYZ
    t_norm0 = time.perf_counter()
    fx = float(camera["focal_length_px"])
    cx, cy = float(camera["principal_point_px"][0]), float(camera["principal_point_px"][1])
    normals_cam, normals_vis_bgr = compute_camera_normals(
        depth_metric=depth_raw,
        fx=fx,
        fy=fx,
        cx=cx,
        cy=cy,
    )
    normals_npy_path = out_dir / "normals.npy"
    normals_png_path = out_dir / "normals.png"
    np.save(normals_npy_path, normals_cam)
    cv2.imwrite(str(normals_png_path), normals_vis_bgr)
    normals_s = time.perf_counter() - t_norm0

    # Stage 4: 3D Ground-plane RANSAC (Z=0 leveling & eye height) + metric anchor calibration
    t_gp0 = time.perf_counter()
    pose_raw = estimate_ground_plane_and_pose(
        depth_metric=depth_raw,
        normals_cam=normals_cam,
        camera=camera,
    )
    depth_cal, pose, cal_report = calibrate_metric_scale(
        depth_metric=depth_raw,
        camera=camera,
        pose=pose_raw,
        anchors=anchors,
        eye_height_m=eye_height_m,
    )
    depth_npy_path = out_dir / "depth_metric.npy"
    depth_vis_path = out_dir / "depth_vis.png"
    np.save(depth_npy_path, depth_cal)
    cv2.imwrite(str(depth_vis_path), depth_res.depth_vis_bgr)

    space_metrics_full = measure_reference_space(
        depth_cal=depth_cal,
        depth_raw=depth_raw,
        normals_cam=normals_cam,
        camera=camera,
        pose_cal=pose,
        raw_max_depth_m=depth_res.max_depth_m,
    )
    plan_png_path: Optional[Path] = None
    if write_plan:
        plan_png_path = render_metric_plan(
            space_metrics=space_metrics_full,
            cal_report=cal_report,
            camera=camera,
            out_png=out_dir / "plan_from_ref.png",
        )
    space_metrics = {k: v for k, v in space_metrics_full.items() if k != "_plan_arrays"}
    scale_spec = emit_ref_scale_spec(space_metrics, cal_report)
    scale_spec_path = out_dir / "ref_scale_spec.json"
    scale_spec_path.write_text(json.dumps(scale_spec, indent=2) + "\n", encoding="utf-8")

    camera["pose"] = pose
    camera["calibration"] = cal_report
    camera["space_metrics"] = space_metrics
    camera_json_path = out_dir / "camera.json"
    camera_json_path.write_text(json.dumps(camera, indent=2) + "\n", encoding="utf-8")
    ground_s = time.perf_counter() - t_gp0

    # Stage 5: Discontinuity-filtered decimated 3D blocking mesh (blocking.obj + .mtl)
    t_mesh0 = time.perf_counter()
    blocking_obj_path = out_dir / "blocking.obj"
    mesh_stats = export_blocking_obj(
        depth_metric=depth_cal,
        image_rgb=image_rgb,
        image_path=image_path,
        camera=camera,
        pose=pose,
        out_obj=blocking_obj_path,
        mesh_width=mesh_width,
        discont_ratio=discont_ratio,
        max_depth_clip=max_depth_clip,
    )
    mesh_s = time.perf_counter() - t_mesh0

    # Stage 6 (optional --blend): Blender preview .blend + alignment_check.png
    blend_stats: Optional[Dict[str, Any]] = None
    blend_s = 0.0
    if build_blend:
        t_bl0 = time.perf_counter()
        blender_bin = find_blender(blender_exe)
        if blender_bin is None:
            raise RuntimeError("Blender executable not found; pass --blender <path>")
        out_blend_path = out_dir / "blocking_preview.blend"
        out_check_path = out_dir / "alignment_check.png"
        builder_script = THIS_DIR / "build_preview_blend.py"
        with tempfile.TemporaryDirectory(prefix="ref2layout_panels_") as tmp_dir:
            cmd = [
                str(blender_bin),
                "-b",
                "--factory-startup",
                "-P",
                str(builder_script),
                "--",
                "--image",
                str(image_path),
                "--obj",
                str(blocking_obj_path),
                "--camera-json",
                str(camera_json_path),
                "--out-blend",
                str(out_blend_path),
                "--render-dir",
                tmp_dir,
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            if proc.returncode != 0 or not out_blend_path.is_file():
                raise RuntimeError(
                    f"Blender preview build failed (code={proc.returncode}):\n"
                    f"STDOUT:\n{proc.stdout[-1500:]}\nSTDERR:\n{proc.stderr[-1500:]}"
                )
            align_metrics = _compose_alignment_check(
                ref_bgr=image_bgr,
                render_dir=Path(tmp_dir),
                camera=camera,
                pose=pose,
                mesh_stats=mesh_stats,
                out_png=out_check_path,
            )
        blend_s = time.perf_counter() - t_bl0
        blend_stats = {
            "blender_executable": str(blender_bin),
            "blend_path": str(out_blend_path),
            "wall_time_s": round(blend_s, 3),
            **align_metrics,
        }

    total_wall_s = time.perf_counter() - t_total0
    core_pipeline_s = depth_res.inference_s + vp_s + normals_s + ground_s + mesh_s

    report: Dict[str, Any] = {
        "input_image": str(image_path),
        "image_resolution": [W, H],
        "depth_model": {
            "model_id": depth_res.model_id,
            "device": depth_res.device,
            "max_depth_m": depth_res.max_depth_m,
            "min_pred_m": depth_res.min_depth_m,
            "median_pred_m": depth_res.median_depth_m,
            "max_pred_m": depth_res.max_pred_depth_m,
            "peak_vram_mb": depth_res.peak_vram_mb,
        },
        "camera_recovered": {
            "focal_length_mm": camera["focal_length_mm"],
            "focal_uncertainty_mm": camera["focal_uncertainty_mm"],
            "fov_x_deg": camera["fov_x_deg"],
            "fov_y_deg": camera["fov_y_deg"],
            "v_horizon_norm": camera["v_horizon_norm"],
            "v_horizon_ground_plane_norm": pose["v_horizon_ground_plane_norm"],
            "pitch_deg": camera["pitch_deg"],
            "pitch_ground_plane_deg": pose["pitch_ground_plane_deg"],
            "roll_deg": camera["roll_deg"],
            "eye_height_m": pose["eye_height_m"],
            "confidence": camera["confidence"],
            "method": camera["method"],
        },
        "calibration": cal_report,
        "space_metrics": space_metrics,
        "mesh": mesh_stats,
        "blender_preview": blend_stats,
        "timing_s": {
            "model_load_s": depth_res.model_load_s,
            "depth_inference_s": depth_res.inference_s,
            "vp_camera_s": round(vp_s, 4),
            "normals_s": round(normals_s, 4),
            "ground_plane_s": round(ground_s, 4),
            "mesh_export_s": round(mesh_s, 4),
            "core_compute_excl_load_s": round(core_pipeline_s, 4),
            "blender_preview_s": round(blend_s, 4),
            "total_wall_s": round(total_wall_s, 4),
        },
        "outputs": {
            "depth_metric_npy": str(depth_npy_path),
            "depth_vis_png": str(depth_vis_path),
            "normals_npy": str(normals_npy_path),
            "normals_png": str(normals_png_path),
            "camera_json": str(camera_json_path),
            "plan_from_ref_png": str(plan_png_path) if plan_png_path else None,
            "ref_scale_spec_json": str(scale_spec_path),
            "blocking_obj": str(blocking_obj_path),
            "blocking_preview_blend": blend_stats["blend_path"] if blend_stats else None,
            "alignment_check_png": blend_stats["alignment_check_path"] if blend_stats else None,
        },
    }

    report_path = out_dir / "report.json"
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def parse_cli() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="ref2layout: Single-image reference -> metric depth, normals, VP camera, and 3D blocking mesh."
    )
    p.add_argument("--image", required=True, help="Path to input reference photo / concept plate.")
    p.add_argument("--out", required=True, help="Output directory for artifacts.")
    p.add_argument("--model", default=DEFAULT_MODEL, help=f"HuggingFace metric depth model (default: {DEFAULT_MODEL}).")
    p.add_argument("--device", default="auto", choices=["auto", "cuda", "cpu"], help="Inference device.")
    p.add_argument("--fp16", action="store_true", help="Run depth inference in FP16 on CUDA.")
    p.add_argument("--mesh-width", type=int, default=320, help="Decimated mesh grid width (default: 320).")
    p.add_argument(
        "--discont-ratio",
        type=float,
        default=1.08,
        help="Max triangle depth ratio max(d)/min(d) before pruning occlusion webs (default: 1.08).",
    )
    p.add_argument("--max-depth", type=float, default=None, help="Optional hard max depth clip in meters for mesh export.")
    p.add_argument("--blend", action="store_true", help="Build blocking_preview.blend and render alignment_check.png.")
    p.add_argument("--blender", default=None, help="Optional path to blender executable.")
    p.add_argument(
        "--anchor",
        action="append",
        default=None,
        help="Repeatable vertical scale anchor 'u,v_top,v_bot,height_m[:label]' (0..1 or px) to calibrate meters.",
    )
    p.add_argument(
        "--eye-height",
        type=float,
        default=None,
        help="Optional explicit camera height above ground Z=0 in meters (used if --anchor not supplied).",
    )
    p.add_argument("--no-plan", action="store_true", help="Skip rendering plan_from_ref.png top-down 1m CAD plan.")
    return p.parse_args()


def main():
    args = parse_cli()
    report = run_pipeline(
        image_path=Path(args.image),
        out_dir=Path(args.out),
        model_id=args.model,
        device=args.device,
        use_fp16=args.fp16,
        mesh_width=args.mesh_width,
        discont_ratio=args.discont_ratio,
        max_depth_clip=args.max_depth,
        build_blend=args.blend,
        blender_exe=args.blender,
        anchors=args.anchor,
        eye_height_m=args.eye_height,
        write_plan=not args.no_plan,
    )
    cam = report["camera_recovered"]
    cal = report["calibration"]
    sp = report["space_metrics"]
    tm = report["timing_s"]
    print(
        f"[ref2layout] Done in {tm['total_wall_s']:.2f}s "
        f"(infer={tm['depth_inference_s']:.3f}s, core={tm['core_compute_excl_load_s']:.2f}s, "
        f"blend={tm['blender_preview_s']:.2f}s) | VRAM={report['depth_model']['peak_vram_mb']:.1f} MB | "
        f"f={cam['focal_length_mm']:.2f}mm ({cam['method']}, conf={cam['confidence']:.2f}) | "
        f"v_hor={cam['v_horizon_norm']:.4f} | eye_h={cam['eye_height_m']:.2f}m ({cal['method']}, {cal['scale_factor']:.3f}x) | "
        f"space={sp['arch_width_m']:.1f}m(X) x {sp['arch_depth_m']:.1f}m(Y)"
    )
    for w in cal.get("warnings", []):
        print(f"[ref2layout] WARNING: {w}")


if __name__ == "__main__":
    main()
