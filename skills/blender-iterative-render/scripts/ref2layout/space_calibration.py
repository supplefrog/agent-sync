"""Anchor-based metric scale calibration, VP-aligned space measurement, and 1m CAD plan export for ref2layout.

Replaces hardcoded scene-dimension presets with calibrated 3D geometry measured directly
from the reference plate. Pure NumPy + OpenCV (fast, zero external ML dependencies).
"""

from __future__ import annotations

import copy
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np


def parse_anchor_spec(spec: str, width: int, height: int) -> Dict[str, Any]:
    """Parse '--anchor u,v_top,v_bot,height_m[:label]' into normalized [0..1] image coords."""
    label = ""
    raw = spec.strip()
    if ":" in raw:
        raw, label = raw.rsplit(":", 1)
        label = label.strip()
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) != 4:
        raise ValueError(
            f"Invalid --anchor {spec!r}; expected 'u,v_top,v_bot,height_m[:label]' "
            "(normalized 0..1 or pixel coordinates)."
        )
    u, v_top, v_bot, real_h = (float(x) for x in parts)
    if real_h <= 0.0:
        raise ValueError(f"Anchor height_m must be > 0, got {real_h}")

    # Auto-detect pixel coords vs normalized [0..1]
    if u > 1.0 or v_top > 1.0 or v_bot > 1.0:
        u /= float(width)
        v_top /= float(height)
        v_bot /= float(height)
    if v_bot < v_top:
        v_top, v_bot = v_bot, v_top
    if not (0.0 <= u <= 1.0 and 0.0 <= v_top < v_bot <= 1.0):
        raise ValueError(f"Anchor coords out of image bounds: u={u:.3f}, v=[{v_top:.3f},{v_bot:.3f}]")

    return {
        "u": u,
        "v_top": v_top,
        "v_bot": v_bot,
        "height_m": real_h,
        "label": label or f"anchor_{real_h:.2f}m",
    }


def calibrate_metric_scale(
    depth_metric: np.ndarray,
    camera: Dict[str, Any],
    pose: Dict[str, Any],
    anchors: Optional[List[str]] = None,
    eye_height_m: Optional[float] = None,
) -> Tuple[np.ndarray, Dict[str, Any], Dict[str, Any]]:
    """Calibrate global monocular depth scale via known-height vertical anchors or explicit eye height.

    Leaves camera intrinsics and image reprojection rays strictly invariant (uniform similarity scale).
    Returns (depth_calibrated, pose_calibrated, calibration_report).
    """
    H, W = depth_metric.shape
    fx = float(camera["focal_length_px"])
    fy = fx
    cx, cy = float(camera["principal_point_px"][0]), float(camera["principal_point_px"][1])
    M = np.array(pose["cam_to_world_4x4"], dtype=np.float64)
    R = M[:3, :3]
    raw_eye = float(pose["eye_height_m"])

    anchor_results: List[Dict[str, Any]] = []
    scale = 1.0
    method = "uncalibrated_raw_depth"
    calibrated = False
    warnings: List[str] = []

    if anchors:
        scales: List[float] = []
        for raw_spec in anchors:
            a = parse_anchor_spec(raw_spec, W, H)
            u_px = float(np.clip(a["u"] * W, 1.0, W - 2.0))
            vt_px = float(np.clip(a["v_top"] * H, 0.0, H - 2.0))
            vb_px = float(np.clip(a["v_bot"] * H, vt_px + 1.0, H - 1.0))

            # Sample object interior vertical band (middle 70%) to avoid rim depth bleed into background
            v_lo = int(round(vt_px + 0.15 * (vb_px - vt_px)))
            v_hi = max(v_lo + 1, int(round(vb_px - 0.15 * (vb_px - vt_px))))
            u_lo = max(0, int(round(u_px)) - 3)
            u_hi = min(W, int(round(u_px)) + 4)
            patch = depth_metric[v_lo:v_hi, u_lo:u_hi]
            # Lower 35th percentile inside band biases cleanly toward front surface over background bleed
            z_obj = float(np.percentile(patch, 35.0))

            p_top_c = np.array([(u_px + 0.5 - cx) * z_obj / fx, -(vt_px + 0.5 - cy) * z_obj / fy, -z_obj])
            p_bot_c = np.array([(u_px + 0.5 - cx) * z_obj / fx, -(vb_px + 0.5 - cy) * z_obj / fy, -z_obj])
            dz_raw = float((R @ (p_top_c - p_bot_c))[2])
            if dz_raw <= 1e-4:
                continue
            s_i = a["height_m"] / dz_raw
            scales.append(s_i)
            anchor_results.append(
                {
                    "label": a["label"],
                    "u": round(a["u"], 4),
                    "v_top": round(a["v_top"], 4),
                    "v_bot": round(a["v_bot"], 4),
                    "target_height_m": a["height_m"],
                    "raw_height_m": round(dz_raw, 4),
                    "raw_depth_m": round(z_obj, 3),
                    "scale_factor": round(s_i, 4),
                    "implied_eye_height_m": round(raw_eye * s_i, 3),
                }
            )
        if not scales:
            raise ValueError("No valid anchor height measurements could be extracted from --anchor specs.")
        scale = float(np.median(scales))
        method = "anchor_calibrated"
        calibrated = True
        if len(scales) >= 2:
            cv_spread = float(np.std(scales) / max(np.mean(scales), 1e-6))
            if cv_spread > 0.20:
                warnings.append(
                    f"Anchor scale spread is elevated ({cv_spread*100:.1f}% CV across {len(scales)} anchors); "
                    "verify anchor v_top/v_bot endpoints and object heights."
                )
    elif eye_height_m is not None:
        if eye_height_m <= 0.05:
            raise ValueError(f"--eye-height must be > 0.05m, got {eye_height_m}")
        scale = float(eye_height_m) / max(raw_eye, 1e-4)
        method = "eye_height_calibrated"
        calibrated = True
    else:
        if raw_eye > 2.25 or raw_eye < 0.55:
            warnings.append(
                f"Uncalibrated monocular depth estimates camera eye_height={raw_eye:.2f}m "
                "(outside typical 0.55-2.25m range). Pass --anchor 'u,v_top,v_bot,height_m' "
                "or --eye-height <m> to lock real-world meters."
            )

    depth_cal = (depth_metric.astype(np.float32) * np.float32(scale)).astype(np.float32)
    pose_cal = copy.deepcopy(pose)
    pose_cal["raw_eye_height_m"] = round(raw_eye, 4)
    pose_cal["eye_height_m"] = round(raw_eye * scale, 4)
    pose_cal["ground_rmse_m"] = round(float(pose.get("ground_rmse_m", 0.0)) * scale, 4)
    pose_cal["cam_location_world"] = [0.0, 0.0, round(raw_eye * scale, 4)]
    M_cal = M.copy()
    M_cal[:3, 3] = M[:3, 3] * scale
    pose_cal["cam_to_world_4x4"] = [[round(float(x), 6) for x in row] for row in M_cal]

    spread_cv = (
        round(float(np.std([a["scale_factor"] for a in anchor_results]) / max(np.mean([a["scale_factor"] for a in anchor_results]), 1e-6)), 4)
        if len(anchor_results) >= 2
        else 0.0
    )
    cal_report = {
        "calibrated": calibrated,
        "method": method,
        "scale_factor": round(scale, 5),
        "raw_eye_height_m": round(raw_eye, 4),
        "calibrated_eye_height_m": round(raw_eye * scale, 4),
        "anchor_count": len(anchor_results),
        "anchor_spread_cv": spread_cv,
        "anchors": anchor_results,
        "warnings": warnings,
    }
    return depth_cal, pose_cal, cal_report


def _select_primary_vp(camera: Dict[str, Any]) -> Tuple[Optional[Tuple[float, float]], float]:
    """Return dominant in-frame horizontal vanishing point (u_norm, v_norm) and camera yaw (rad)."""
    W = float(camera["image_width"])
    fx = float(camera["focal_length_px"])
    cx = float(camera["principal_point_px"][0])
    v_hor = float(camera.get("v_horizon_norm", 0.5))

    best_uv: Optional[Tuple[float, float]] = None
    best_dist = 1e9
    for vp in camera.get("vanishing_points", []):
        uv = vp.get("norm_uv")
        if not uv:
            continue
        u, v = float(uv[0]), float(uv[1])
        if 0.05 <= u <= 0.95 and abs(v - v_hor) <= 0.22:
            d = abs(u - 0.5)
            if d < best_dist:
                best_dist = d
                best_uv = (u, v)

    if best_uv is None:
        return None, 0.0
    yaw_rad = math.atan2((best_uv[0] * W) - cx, fx)
    return best_uv, yaw_rad


def compute_inv_depth_grid(depth: np.ndarray, rows: int = 9, cols: int = 16) -> np.ndarray:
    """Scale-invariant normalized inverse-depth signature on a (rows, cols) grid in [0, 1]."""
    inv_d = 1.0 / np.clip(depth.astype(np.float32), 0.05, None)
    lo = float(np.percentile(inv_d, 2.0))
    hi = float(np.percentile(inv_d, 98.0))
    norm = np.clip((inv_d - lo) / max(hi - lo, 1e-6), 0.0, 1.0)
    grid = cv2.resize(norm, (cols, rows), interpolation=cv2.INTER_AREA)
    return grid.astype(np.float32)


def measure_reference_space(
    depth_cal: np.ndarray,
    depth_raw: np.ndarray,
    normals_cam: np.ndarray,
    camera: Dict[str, Any],
    pose_cal: Dict[str, Any],
    raw_max_depth_m: float = 80.0,
) -> Dict[str, Any]:
    """Measure VP-aligned architectural width/depth/height, sky fraction, and depth-layer choreography."""
    H, W = depth_cal.shape
    fx = float(camera["focal_length_px"])
    cx, cy = float(camera["principal_point_px"][0]), float(camera["principal_point_px"][1])
    M = np.array(pose_cal["cam_to_world_4x4"], dtype=np.float64)
    R, t = M[:3, :3], M[:3, 3]

    vp1_uv, yaw_rad = _select_primary_vp(camera)

    # Subsample 160x90 grid cleanly for fast spatial statistics
    gw = min(160, W)
    gh = max(36, int(round(gw * H / W)))
    us = np.round(np.linspace(0, W - 1, gw)).astype(np.int32)
    vs = np.round(np.linspace(0, H - 1, gh)).astype(np.int32)
    uu, vv = np.meshgrid(us, vs)

    z_c = depth_cal[vv, uu].astype(np.float64)
    z_raw = depth_raw[vv, uu].astype(np.float64)
    n_c = normals_cam[vv, uu].astype(np.float64)
    v_norm = (vv.astype(np.float64) + 0.5) / float(H)

    u_px = uu.astype(np.float64) + 0.5
    v_px = vv.astype(np.float64) + 0.5
    P_c = np.stack([(u_px - cx) * z_c / fx, -(v_px - cy) * z_c / fx, -z_c], axis=-1)
    P_w = P_c @ R.T + t[None, None, :]
    N_w = n_c @ R.T

    # Rotate horizontal XY into VP1-aligned architectural frame:
    # +Y_arch points toward primary vanishing point, +X_arch is perpendicular cross-corridor axis
    cyaw, syaw = math.cos(yaw_rad), math.sin(yaw_rad)
    X_arch = P_w[..., 0] * cyaw - P_w[..., 1] * syaw
    Y_arch = P_w[..., 0] * syaw + P_w[..., 1] * cyaw
    Z_w = P_w[..., 2]

    # Scene-agnostic distant/sky mask (upper frame pixels near far depth ceiling)
    raw_p96 = float(np.percentile(z_raw, 96.0))
    far_raw_cut = min(0.68 * raw_max_depth_m, max(0.84 * raw_p96, 18.0))
    sky_or_far = (z_raw >= far_raw_cut) & (v_norm < 0.66)
    sky_fraction = float(sky_or_far.mean())

    # Sky/far vertical lower boundary (median bottom-most sky row across columns that contain sky)
    sky_bot_rows = []
    for col in range(gw):
        ys_sky = np.where(sky_or_far[:, col])[0]
        if len(ys_sky) >= 2:
            sky_bot_rows.append(float(ys_sky.max()) / max(gh - 1, 1))
    sky_lower_v = float(np.median(sky_bot_rows)) if sky_bot_rows else float(camera.get("v_horizon_norm", 0.5))

    # Walkable floor points (near Z=0, upward world normal, non-sky)
    floor_mask = (np.abs(Z_w) <= 0.30) & (N_w[..., 2] >= 0.70) & (~sky_or_far) & (Y_arch > 0.3)
    struct_mask = (Z_w >= 0.45) & (Z_w <= 16.0) & (~sky_or_far) & (Y_arch > 0.3)

    if int(floor_mask.sum()) >= 40:
        fy_pts = Y_arch[floor_mask]
        fx_pts = X_arch[floor_mask]
        y_near = float(np.percentile(fy_pts, 2.0))
        y_far = float(np.percentile(fy_pts, 98.0))
        arch_depth_m = max(1.0, y_far - y_near)
        mid_floor = floor_mask & (Y_arch >= y_near + 0.15 * arch_depth_m) & (Y_arch <= y_near + 0.85 * arch_depth_m)
        if int(mid_floor.sum()) >= 20:
            floor_clear_width_m = float(np.percentile(X_arch[mid_floor], 96.0) - np.percentile(X_arch[mid_floor], 4.0))
        else:
            floor_clear_width_m = float(np.percentile(fx_pts, 96.0) - np.percentile(fx_pts, 4.0))
    else:
        non_sky_y = Y_arch[~sky_or_far]
        y_near = float(np.percentile(non_sky_y, 3.0)) if len(non_sky_y) else 2.0
        y_far = float(np.percentile(non_sky_y, 92.0)) if len(non_sky_y) else 20.0
        arch_depth_m = max(1.0, y_far - y_near)
        floor_clear_width_m = None

    # Lateral architectural width across mid-depth structural boundaries (walls / fences / columns)
    mid_struct = struct_mask & (Y_arch >= y_near + 0.10 * arch_depth_m) & (Y_arch <= y_near + 0.85 * arch_depth_m)
    if int(mid_struct.sum()) >= 30:
        sx_mid = X_arch[mid_struct]
        x_left = float(np.percentile(sx_mid, 5.0))
        x_right = float(np.percentile(sx_mid, 95.0))
        arch_width_m = max(1.0, x_right - x_left)
        facade_height_m = float(np.percentile(Z_w[mid_struct], 98.0))
    else:
        x_left, x_right, arch_width_m = -4.0, 4.0, floor_clear_width_m or 8.0
        facade_height_m = float(np.percentile(Z_w[struct_mask], 98.0)) if struct_mask.any() else 6.0

    # Relative depth bands (scale-invariant percentages of frame)
    near_cut = y_near + 0.22 * arch_depth_m
    mid_cut = y_near + 0.65 * arch_depth_m
    far_cut = y_far * 1.15
    near_pct = float(np.mean((~sky_or_far) & (Y_arch <= near_cut)))
    mid_pct = float(np.mean((~sky_or_far) & (Y_arch > near_cut) & (Y_arch <= mid_cut)))
    far_stage_pct = float(np.mean((~sky_or_far) & (Y_arch > mid_cut) & (Y_arch <= far_cut)))
    distant_pct = float(np.mean(sky_or_far | (Y_arch > far_cut)))

    inv_grid = compute_inv_depth_grid(depth_cal, rows=9, cols=16)

    return {
        "vp1_norm_uv": [round(vp1_uv[0], 4), round(vp1_uv[1], 4)] if vp1_uv else None,
        "camera_yaw_to_vp1_deg": round(math.degrees(yaw_rad), 2),
        "camera_eye_height_m": round(float(pose_cal["eye_height_m"]), 3),
        "camera_focal_mm": round(float(camera["focal_length_mm"]), 2),
        "camera_hfov_deg": round(float(camera["fov_x_deg"]), 2),
        "horizon_v_norm": round(float(camera["v_horizon_norm"]), 4),
        "arch_width_m": round(arch_width_m, 2),
        "arch_x_bounds_m": [round(x_left, 2), round(x_right, 2)],
        "floor_clear_width_m": round(floor_clear_width_m, 2) if floor_clear_width_m is not None else None,
        "arch_depth_m": round(arch_depth_m, 2),
        "floor_y_range_m": [round(y_near, 2), round(y_far, 2)],
        "width_to_depth_ratio": round(arch_width_m / max(arch_depth_m, 0.5), 3),
        "facade_height_m": round(facade_height_m, 2),
        "sky_or_far_fraction": round(sky_fraction, 4),
        "sky_lower_boundary_v_norm": round(sky_lower_v, 4),
        "depth_bands_fraction": {
            "near": round(near_pct, 3),
            "mid": round(mid_pct, 3),
            "far_stage": round(far_stage_pct, 3),
            "distant_sky": round(distant_pct, 3),
        },
        "inv_depth_grid_9x16": [[round(float(v), 4) for v in row] for row in inv_grid],
        "_plan_arrays": {
            "X_arch": X_arch,
            "Y_arch": Y_arch,
            "Z_w": Z_w,
            "floor_mask": floor_mask,
            "struct_mask": struct_mask,
            "sky_or_far": sky_or_far,
            "yaw_rad": yaw_rad,
        },
    }


def emit_ref_scale_spec(space_metrics: Dict[str, Any], cal_report: Dict[str, Any]) -> Dict[str, Any]:
    """Generate a ref-derived scale_spec.json compatible with blender_scale_audit.py --spec."""
    w = float(space_metrics["arch_width_m"])
    d = float(space_metrics["arch_depth_m"])
    eye = float(space_metrics["camera_eye_height_m"])
    sky = float(space_metrics["sky_or_far_fraction"])
    f_mm = float(space_metrics["camera_focal_mm"])

    return {
        "schema": "ref2layout-scale-spec/v1",
        "source": "ref2layout",
        "calibrated": bool(cal_report["calibrated"]),
        "calibration_method": cal_report["method"],
        "notes": (
            "Derived directly from reference plate geometry (not a hardcoded scene preset). "
            "Allows natural architectural latitude while blocking severe scale collapse or X/Y blowout."
        ),
        "reference_measured": {
            "arch_width_m": w,
            "arch_depth_m": d,
            "camera_eye_height_m": eye,
            "camera_focal_mm": f_mm,
            "sky_or_far_fraction": sky,
            "camera_yaw_to_vp1_deg": space_metrics["camera_yaw_to_vp1_deg"],
        },
        "thresholds": {
            "corridor_width_m": {"min": round(max(1.5, w * 0.72), 2), "max": round(w * 1.35, 2)},
            "yard_depth_m": {"min": round(max(3.0, d * 0.72), 2)},
            "camera_eye_height_m": {"min": round(max(0.35, eye - 0.40), 2), "max": round(eye + 0.55, 2)},
            "sky_open_fraction": {"min": round(max(0.02, sky - 0.14), 3), "max": round(min(0.85, sky + 0.16), 3)},
        },
    }


def render_metric_plan(
    space_metrics: Dict[str, Any],
    cal_report: Dict[str, Any],
    camera: Dict[str, Any],
    out_png: Path,
) -> Path:
    """Render a crisp 1m metric top-down CAD plan of the calibrated reference layout."""
    arr = space_metrics["_plan_arrays"]
    X = arr["X_arch"]
    Y = arr["Y_arch"]
    Z = arr["Z_w"]
    floor_m = arr["floor_mask"]
    struct_m = arr["struct_mask"]
    yaw_rad = float(arr["yaw_rad"])

    y_near, y_far = space_metrics["floor_y_range_m"]
    x_left, x_right = space_metrics["arch_x_bounds_m"]

    pad_x = max(2.5, 0.25 * (x_right - x_left))
    x_min = min(x_left - pad_x, -2.5)
    x_max = max(x_right + pad_x, 2.5)
    y_min = -2.0
    y_max = max(y_far * 1.18, 12.0)

    canvas_w, canvas_h = 1080, 860
    header_h = 74
    margin = 54
    plot_w = canvas_w - 2 * margin
    plot_h = canvas_h - header_h - 2 * margin

    scale_px = min(plot_w / max(x_max - x_min, 1.0), plot_h / max(y_max - y_min, 1.0))
    cx_off = margin + 0.5 * (plot_w - (x_max - x_min) * scale_px)
    cy_off = header_h + margin + 0.5 * (plot_h - (y_max - y_min) * scale_px)

    def to_px(xm: float, ym: float) -> Tuple[int, int]:
        px = int(round(cx_off + (xm - x_min) * scale_px))
        py = int(round(cy_off + (y_max - ym) * scale_px))
        return px, py

    img = np.full((canvas_h, canvas_w, 3), (18, 22, 30), dtype=np.uint8)

    # 1m and 5m grid lines
    gx0, gx1 = int(math.floor(x_min)), int(math.ceil(x_max))
    gy0, gy1 = int(math.floor(y_min)), int(math.ceil(y_max))
    for gx in range(gx0, gx1 + 1):
        p0, p1 = to_px(gx, y_min), to_px(gx, y_max)
        col = (52, 64, 82) if gx % 5 == 0 else (30, 38, 50)
        cv2.line(img, p0, p1, col, 2 if gx == 0 else 1)
        if gx % 5 == 0:
            cv2.putText(img, f"{gx:+d}m", (p0[0] - 14, canvas_h - 18), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (150, 165, 185), 1, cv2.LINE_AA)
    for gy in range(gy0, gy1 + 1):
        p0, p1 = to_px(x_min, gy), to_px(x_max, gy)
        col = (52, 64, 82) if gy % 5 == 0 else (30, 38, 50)
        cv2.line(img, p0, p1, col, 2 if gy == 0 else 1)
        if gy % 5 == 0:
            cv2.putText(img, f"{gy}m", (8, p0[1] + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (150, 165, 185), 1, cv2.LINE_AA)

    # Plot walkable floor points (slate green-teal)
    valid_xy = (X >= x_min) & (X <= x_max) & (Y >= y_min) & (Y <= y_max)
    fm = floor_m & valid_xy
    for xm, ym in zip(X[fm], Y[fm]):
        px, py = to_px(float(xm), float(ym))
        cv2.circle(img, (px, py), 2, (82, 165, 130), -1)

    # Plot elevated structures colored by Z height (low props = warm amber, walls/crane = cyan-violet)
    sm = struct_m & valid_xy
    for xm, ym, zm in zip(X[sm], Y[sm], Z[sm]):
        px, py = to_px(float(xm), float(ym))
        if zm < 1.3:
            col = (70, 180, 245)  # amber (BGR) - barrels, barriers, crates
        elif zm < 4.0:
            col = (235, 195, 65)  # cyan - walls, fences, stairs
        else:
            col = (225, 115, 235)  # magenta - high facade / crane
        cv2.circle(img, (px, py), 2, col, -1)

    # Draw measured X_arch bounds & Y_arch depth callout box
    b_tl = to_px(x_left, y_far)
    b_br = to_px(x_right, y_near)
    cv2.rectangle(img, b_tl, b_br, (100, 220, 255), 1, cv2.LINE_AA)

    # Width dimension bar at y_near - 0.8m
    dy_bar = max(y_min + 0.6, y_near - 0.8)
    w_p0, w_p1 = to_px(x_left, dy_bar), to_px(x_right, dy_bar)
    cv2.arrowedLine(img, w_p0, w_p1, (80, 235, 255), 2, tipLength=0.04)
    cv2.arrowedLine(img, w_p1, w_p0, (80, 235, 255), 2, tipLength=0.04)
    cv2.putText(
        img,
        f"X width = {space_metrics['arch_width_m']:.2f}m",
        ((w_p0[0] + w_p1[0]) // 2 - 70, w_p0[1] + 20),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.52,
        (120, 240, 255),
        1,
        cv2.LINE_AA,
    )

    # Depth dimension bar at x_right + 0.9m
    dx_bar = min(x_max - 0.7, x_right + 0.9)
    d_p0, d_p1 = to_px(dx_bar, y_near), to_px(dx_bar, y_far)
    cv2.arrowedLine(img, d_p0, d_p1, (110, 245, 150), 2, tipLength=0.03)
    cv2.arrowedLine(img, d_p1, d_p0, (110, 245, 150), 2, tipLength=0.03)
    cv2.putText(
        img,
        f"Y depth = {space_metrics['arch_depth_m']:.1f}m",
        (min(canvas_w - 175, d_p0[0] + 10), (d_p0[1] + d_p1[1]) // 2),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.50,
        (130, 245, 165),
        1,
        cv2.LINE_AA,
    )

    # Camera origin & FOV frustum (camera look direction is rotated -yaw_rad relative to +Y_arch)
    cam_px = to_px(0.0, 0.0)
    hfov_rad = math.radians(float(camera["fov_x_deg"]))
    ray_len = min(y_far * 0.85, 14.0)
    for ang, col, thick in [
        (-yaw_rad - 0.5 * hfov_rad, (60, 150, 255), 2),
        (-yaw_rad + 0.5 * hfov_rad, (60, 150, 255), 2),
        (-yaw_rad, (80, 210, 255), 1),
    ]:
        end_px = to_px(ray_len * math.sin(ang), ray_len * math.cos(ang))
        cv2.line(img, cam_px, end_px, col, thick, cv2.LINE_AA)
    cv2.circle(img, cam_px, 7, (50, 160, 255), -1, cv2.LINE_AA)
    cv2.circle(img, cam_px, 9, (255, 255, 255), 1, cv2.LINE_AA)
    cv2.putText(
        img,
        f"CAM (Z={space_metrics['camera_eye_height_m']:.2f}m, {space_metrics['camera_focal_mm']:.1f}mm, yaw={space_metrics['camera_yaw_to_vp1_deg']:+.1f}deg)",
        (max(12, cam_px[0] - 120), min(canvas_h - 34, cam_px[1] + 24)),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.44,
        (120, 215, 255),
        1,
        cv2.LINE_AA,
    )

    # Header bar + calibration badge
    cv2.rectangle(img, (0, 0), (canvas_w, header_h), (14, 18, 26), -1)
    cv2.line(img, (0, header_h - 1), (canvas_w, header_h - 1), (50, 62, 82), 2)
    cal_tag = (
        f"CALIBRATED ({cal_report['method']}, scale={cal_report['scale_factor']:.3f}x)"
        if cal_report["calibrated"]
        else "UNCALIBRATED RAW DEPTH (pass --anchor or --eye-height)"
    )
    badge_col = (40, 175, 95) if cal_report["calibrated"] else (45, 130, 235)
    cv2.putText(
        img,
        "REF2LAYOUT TOP-DOWN 1m METRIC PLAN (VP-Aligned Architectural Frame)",
        (16, 28),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.64,
        (240, 245, 250),
        1,
        cv2.LINE_AA,
    )
    cv2.putText(
        img,
        f"{cal_tag}  |  X={space_metrics['arch_width_m']:.2f}m x Y={space_metrics['arch_depth_m']:.1f}m (W/D={space_metrics['width_to_depth_ratio']:.2f})  |  Sky={space_metrics['sky_or_far_fraction']*100:.1f}%",
        (16, 56),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.46,
        badge_col,
        1,
        cv2.LINE_AA,
    )

    # Compact legend in top-right of plot
    lx, ly = canvas_w - 230, header_h + 16
    cv2.rectangle(img, (lx - 10, ly - 10), (canvas_w - 14, ly + 88), (16, 20, 28), -1)
    cv2.rectangle(img, (lx - 10, ly - 10), (canvas_w - 14, ly + 88), (55, 68, 88), 1)
    for idx, (col, txt) in enumerate(
        [
            ((82, 165, 130), "Floor (Z ~ 0m)"),
            ((70, 180, 245), "Low props (0.45-1.3m)"),
            ((235, 195, 65), "Walls / Fence (1.3-4m)"),
            ((225, 115, 235), "High / Overhead (>4m)"),
        ]
    ):
        cy_i = ly + 8 + idx * 21
        cv2.circle(img, (lx + 4, cy_i), 4, col, -1)
        cv2.putText(img, txt, (lx + 16, cy_i + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (215, 222, 232), 1, cv2.LINE_AA)

    cv2.imwrite(str(out_png), img)
    return out_png
