"""Vanishing-point perspective camera estimator and 3D ground-plane aligner.

Pure NumPy + OpenCV implementation:
1. LSD architectural line detection (verticals + non-verticals).
2. Sequential RANSAC vanishing-point discovery with unit-sphere (S^2)
   geometric Gauss-Newton refinement (singularity-free at infinity).
3. Orthogonal VP focal-length recovery (36mm full-frame sensor) with
   bootstrap uncertainty, explicit confidence score, and clean 33.5mm fallback.
4. 3D ground-plane RANSAC from metric depth + camera normals to level the scene
   to Blender World (X-right, Y-forward, Z-up, floor at Z=0) and recover eye height.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np

SENSOR_WIDTH_MM = 36.0
FALLBACK_FOCAL_MM = 33.5
MIN_VALID_FOCAL_MM = 15.0
MAX_VALID_FOCAL_MM = 125.0


def _detect_lsd_segments(gray: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Detect architectural line segments using OpenCV LSD."""
    H, W = gray.shape
    min_len = max(14.0, 0.022 * min(W, H))

    lsd = cv2.createLineSegmentDetector(cv2.LSD_REFINE_STD)
    raw, _, _, _ = lsd.detect(gray)
    if raw is None or len(raw) < 40:
        clahe = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8))
        raw, _, _, _ = lsd.detect(clahe.apply(gray))

    if raw is None or len(raw) == 0:
        return np.zeros((0, 4), dtype=np.float64), np.zeros((0,), dtype=np.float64), np.zeros((0,), dtype=np.float64)

    segs = raw.reshape(-1, 4).astype(np.float64)
    dx = segs[:, 2] - segs[:, 0]
    dy = segs[:, 3] - segs[:, 1]
    lengths = np.hypot(dx, dy)
    keep = lengths >= min_len
    segs = segs[keep]
    lengths = lengths[keep]
    angles = np.degrees(np.arctan2(segs[:, 3] - segs[:, 1], segs[:, 2] - segs[:, 0])) % 180.0
    return segs, lengths, angles


def _vp_angular_errors_deg(segs: np.ndarray, vp_s2: np.ndarray, cx: float, cy: float, scale: float) -> np.ndarray:
    """Angular error (degrees) between each segment and ray from its midpoint to VP on S^2."""
    mx = (0.5 * (segs[:, 0] + segs[:, 2]) - cx) / scale
    my = (0.5 * (segs[:, 1] + segs[:, 3]) - cy) / scale
    # Vector from midpoint to VP in projective space: (vx - vw*mx, vy - vw*my)
    vx = vp_s2[0] - vp_s2[2] * mx
    vy = vp_s2[1] - vp_s2[2] * my
    vn = np.hypot(vx, vy) + 1e-12
    sx = segs[:, 2] - segs[:, 0]
    sy = segs[:, 3] - segs[:, 1]
    sn = np.hypot(sx, sy) + 1e-12
    sin_t = np.abs(sx * vy - sy * vx) / (sn * vn)
    return np.degrees(np.arcsin(np.clip(sin_t, 0.0, 1.0)))


def _endpoint_residuals(segs_n: np.ndarray, mid_n: np.ndarray, vp_s2: np.ndarray) -> np.ndarray:
    """Signed perpendicular distance from segment endpoint 1 to line(midpoint, VP)."""
    # r = mid_n x vp_s2 (homogeneous line through midpoint and VP)
    rx = mid_n[:, 1] * vp_s2[2] - vp_s2[1]
    ry = vp_s2[0] - mid_n[:, 0] * vp_s2[2]
    rz = mid_n[:, 0] * vp_s2[1] - mid_n[:, 1] * vp_s2[0]
    norm = np.hypot(rx, ry) + 1e-12
    return (segs_n[:, 0] * rx + segs_n[:, 1] * ry + rz) / norm


def _refine_vp_s2(
    segs: np.ndarray,
    lengths: np.ndarray,
    vp_init: np.ndarray,
    cx: float,
    cy: float,
    scale: float,
    n_iters: int = 12,
) -> np.ndarray:
    """Levenberg-Marquardt refinement of a vanishing point on unit sphere S^2."""
    v = vp_init.astype(np.float64)
    v /= np.linalg.norm(v) + 1e-12

    segs_n = np.empty((len(segs), 2), dtype=np.float64)
    segs_n[:, 0] = (segs[:, 0] - cx) / scale
    segs_n[:, 1] = (segs[:, 1] - cy) / scale
    mid_n = np.empty((len(segs), 2), dtype=np.float64)
    mid_n[:, 0] = (0.5 * (segs[:, 0] + segs[:, 2]) - cx) / scale
    mid_n[:, 1] = (0.5 * (segs[:, 1] + segs[:, 3]) - cy) / scale

    w = np.sqrt(lengths)
    lam = 1e-3
    eps = 1e-6

    for _ in range(n_iters):
        # Tangent basis (t1, t2) orthogonal to v
        ref = np.array([1.0, 0.0, 0.0]) if abs(v[0]) < 0.8 else np.array([0.0, 1.0, 0.0])
        t1 = np.cross(v, ref)
        t1 /= np.linalg.norm(t1)
        t2 = np.cross(v, t1)

        r0 = _endpoint_residuals(segs_n, mid_n, v)
        # Huber-like reweighting for robustness
        abs_r = np.abs(r0)
        huber = np.where(abs_r < 0.008, 1.0, np.sqrt(0.008 / (abs_r + 1e-9)))
        wt = w * huber

        v1 = v + eps * t1
        v1 /= np.linalg.norm(v1)
        v2 = v + eps * t2
        v2 /= np.linalg.norm(v2)

        j1 = (_endpoint_residuals(segs_n, mid_n, v1) - r0) / eps
        j2 = (_endpoint_residuals(segs_n, mid_n, v2) - r0) / eps
        J = np.stack([j1 * wt, j2 * wt], axis=1)
        rw = r0 * wt

        H = J.T @ J + lam * np.eye(2)
        g = J.T @ rw
        try:
            delta = -np.linalg.solve(H, g)
        except np.linalg.LinAlgError:
            break

        v_new = v + delta[0] * t1 + delta[1] * t2
        v_new /= np.linalg.norm(v_new) + 1e-12
        r_new = _endpoint_residuals(segs_n, mid_n, v_new)
        if np.sum((r_new * wt) ** 2) < np.sum(rw ** 2):
            v = v_new
            lam = max(lam * 0.5, 1e-6)
            if np.linalg.norm(delta) < 1e-7:
                break
        else:
            lam = min(lam * 5.0, 1e3)
    return v


def _ransac_vp_s2(
    segs: np.ndarray,
    lengths: np.ndarray,
    cx: float,
    cy: float,
    scale: float,
    thresh_deg: float = 1.75,
    n_iter: int = 4000,
    seed: int = 42,
) -> Tuple[Optional[np.ndarray], np.ndarray, float]:
    """Find dominant vanishing point on S^2 via length-weighted MSAC RANSAC + LM refinement."""
    N = len(segs)
    if N < 4:
        return None, np.zeros(N, dtype=bool), 0.0

    # Normalized homogeneous line equations L_i = p1 x p2
    p1 = np.stack([(segs[:, 0] - cx) / scale, (segs[:, 1] - cy) / scale, np.ones(N)], axis=1)
    p2 = np.stack([(segs[:, 2] - cx) / scale, (segs[:, 3] - cy) / scale, np.ones(N)], axis=1)
    L = np.cross(p1, p2)

    rng = np.random.default_rng(seed)
    probs = lengths / (lengths.sum() + 1e-12)
    idx1 = rng.choice(N, size=n_iter, p=probs)
    idx2 = rng.choice(N, size=n_iter, p=probs)

    best_score = -1.0
    best_v: Optional[np.ndarray] = None
    best_inl = np.zeros(N, dtype=bool)

    for i1, i2 in zip(idx1, idx2):
        if i1 == i2:
            continue
        v = np.cross(L[i1], L[i2])
        vn = np.linalg.norm(v)
        if vn < 1e-10:
            continue
        v /= vn
        if v[2] < 0:
            v = -v
        err = _vp_angular_errors_deg(segs, v, cx, cy, scale)
        inl = err < thresh_deg
        if not np.any(inl):
            continue
        score = float(np.sum(lengths[inl] * (1.0 - (err[inl] / thresh_deg) ** 2)))
        if score > best_score:
            best_score = score
            best_v = v
            best_inl = inl

    if best_v is None or int(best_inl.sum()) < 4:
        return None, np.zeros(N, dtype=bool), 0.0

    # Refine geometrically on S^2
    v_ref = _refine_vp_s2(segs[best_inl], lengths[best_inl], best_v, cx, cy, scale)
    if v_ref[2] < 0:
        v_ref = -v_ref
    err_ref = _vp_angular_errors_deg(segs, v_ref, cx, cy, scale)
    inl_ref = err_ref < thresh_deg
    score_ref = float(np.sum(lengths[inl_ref] * (1.0 - (err_ref[inl_ref] / thresh_deg) ** 2)))
    if score_ref >= best_score * 0.9:
        return v_ref, inl_ref, score_ref
    return best_v, best_inl, best_score


def _s2_to_pixel_xy(v: np.ndarray, cx: float, cy: float, scale: float) -> Optional[Tuple[float, float]]:
    if abs(v[2]) < 1e-7:
        return None
    return (float(v[0] / v[2] * scale + cx), float(v[1] / v[2] * scale + cy))


def _s2_to_centered_xy(v: np.ndarray, scale: float) -> Optional[Tuple[float, float]]:
    if abs(v[2]) < 1e-7:
        return None
    return (float(v[0] / v[2] * scale), float(v[1] / v[2] * scale))


def _estimate_vertical_stats(
    v_segs: np.ndarray, v_lens: np.ndarray, v_angles: np.ndarray, cx: float, cy: float, W: int
) -> Dict[str, Any]:
    """Estimate camera roll and vertical convergence from near-vertical line segments."""
    if len(v_segs) < 8:
        return {"count": int(len(v_segs)), "roll_deg": 0.0, "slope": 0.0, "vp_z_y_centered": None, "reliable": False}

    # Tilt deviation from exact vertical (90 deg); positive means top leans right
    tilt_rad = np.radians(v_angles - 90.0)
    tan_t = np.tan(tilt_rad)
    mx_c = 0.5 * (v_segs[:, 0] + v_segs[:, 2]) - cx

    # Robust RANSAC linear fit: tan(tilt) = slope * x_c + intercept
    rng = np.random.default_rng(123)
    N = len(v_segs)
    probs = v_lens / (v_lens.sum() + 1e-12)
    best_inl = np.zeros(N, dtype=bool)
    best_w = -1.0
    for _ in range(400):
        i1, i2 = rng.choice(N, 2, p=probs)
        dx = mx_c[i2] - mx_c[i1]
        if abs(dx) < 0.08 * W:
            continue
        slope = (tan_t[i2] - tan_t[i1]) / dx
        inter = tan_t[i1] - slope * mx_c[i1]
        res = np.abs(tan_t - (slope * mx_c + inter))
        inl = res < math.tan(math.radians(2.0))
        wsum = float(v_lens[inl].sum())
        if wsum > best_w:
            best_w = wsum
            best_inl = inl

    if best_inl.sum() >= 6:
        slope, inter = np.polyfit(mx_c[best_inl], tan_t[best_inl], 1, w=np.sqrt(v_lens[best_inl]))
    else:
        slope = 0.0
        inter = float(np.average(tan_t, weights=v_lens))

    roll_deg = math.degrees(math.atan(inter))
    vp_z_y = float(-1.0 / slope) if abs(slope) > 1e-6 else None
    return {
        "count": int(len(v_segs)),
        "inliers": int(best_inl.sum()),
        "total_len_px": round(float(v_lens[best_inl].sum()) if best_inl.any() else float(v_lens.sum()), 1),
        "roll_deg": round(roll_deg, 3),
        "slope": float(slope),
        "vp_z_y_centered": round(vp_z_y, 1) if vp_z_y is not None else None,
        "reliable": bool(best_inl.sum() >= 12),
    }


def _bootstrap_focal_uncertainty(
    segs_a: np.ndarray,
    lens_a: np.ndarray,
    vp_a: np.ndarray,
    segs_b: np.ndarray,
    lens_b: np.ndarray,
    vp_b: np.ndarray,
    cx: float,
    cy: float,
    scale: float,
    W: int,
    n_boot: int = 36,
) -> Tuple[float, float]:
    """Bootstrap standard deviation of orthogonal VP focal length (mm)."""
    rng = np.random.default_rng(77)
    f_samples: List[float] = []
    na, nb = len(segs_a), len(segs_b)
    for _ in range(n_boot):
        ia = rng.integers(0, na, size=na)
        ib = rng.integers(0, nb, size=nb)
        va = _refine_vp_s2(segs_a[ia], lens_a[ia], vp_a, cx, cy, scale, n_iters=6)
        vb = _refine_vp_s2(segs_b[ib], lens_b[ib], vp_b, cx, cy, scale, n_iters=6)
        pa = _s2_to_centered_xy(va, scale)
        pb = _s2_to_centered_xy(vb, scale)
        if pa is None or pb is None:
            continue
        dot = pa[0] * pb[0] + pa[1] * pb[1]
        if dot < 0:
            f_mm = math.sqrt(-dot) * SENSOR_WIDTH_MM / W
            if 8.0 <= f_mm <= 200.0:
                f_samples.append(f_mm)
    if len(f_samples) < 8:
        return 99.0, 0.0
    arr = np.array(f_samples, dtype=np.float64)
    return float(np.std(arr)), float(len(f_samples) / n_boot)


def estimate_camera_from_vps(image_bgr: np.ndarray) -> Dict[str, Any]:
    """Estimate focal length, horizon, pitch, roll, and confidence via vanishing points."""
    H, W = image_bgr.shape[:2]
    cx, cy = W / 2.0, H / 2.0
    scale = max(W, H) / 2.0
    diag = math.hypot(W, H)

    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    segs, lengths, angles = _detect_lsd_segments(gray)

    vert_mask = np.abs(angles - 90.0) < 16.0
    non_vert_mask = ~vert_mask

    vert_stats = _estimate_vertical_stats(
        segs[vert_mask], lengths[vert_mask], angles[vert_mask], cx, cy, W
    )

    # Sequential RANSAC for up to 3 dominant non-vertical vanishing points
    rem = non_vert_mask.copy()
    clusters: List[Dict[str, Any]] = []
    for k in range(3):
        sub_segs = segs[rem]
        sub_lens = lengths[rem]
        vp_s2, inl_sub, score = _ransac_vp_s2(
            sub_segs, sub_lens, cx, cy, scale, thresh_deg=1.75, n_iter=4000, seed=42 + k
        )
        if vp_s2 is None or int(inl_sub.sum()) < 8:
            break
        global_idx = np.where(rem)[0][inl_sub]
        in_segs = segs[global_idx]
        in_lens = lengths[global_idx]
        px_xy = _s2_to_pixel_xy(vp_s2, cx, cy, scale)
        # Spatial spread across image (higher spread = more reliable intersection)
        mxs = 0.5 * (in_segs[:, 0] + in_segs[:, 2]) / W
        mys = 0.5 * (in_segs[:, 1] + in_segs[:, 3]) / H
        spread = float(math.hypot(np.std(mxs), np.std(mys)))
        clusters.append(
            {
                "index": k,
                "vp_s2": vp_s2,
                "pixel_xy": px_xy,
                "inlier_count": int(len(global_idx)),
                "total_len_px": float(in_lens.sum()),
                "score": score,
                "spread": spread,
                "segs": in_segs,
                "lens": in_lens,
            }
        )
        rem[global_idx] = False

    # Evaluate candidate orthogonal horizontal VP pairs
    best_pair: Optional[Dict[str, Any]] = None
    best_pair_score = -1.0

    for i in range(len(clusters)):
        for j in range(i + 1, len(clusters)):
            ca, cb = clusters[i], clusters[j]
            pa = _s2_to_centered_xy(ca["vp_s2"], scale)
            pb = _s2_to_centered_xy(cb["vp_s2"], scale)
            if pa is None or pb is None:
                continue
            dot = pa[0] * pb[0] + pa[1] * pb[1]
            if dot >= 0:
                continue
            f_px = math.sqrt(-dot)
            f_mm = f_px * SENSOR_WIDTH_MM / W
            if not (MIN_VALID_FOCAL_MM <= f_mm <= MAX_VALID_FOCAL_MM):
                continue

            # Horizon line connecting pa and pb in pixel space
            dx_h = pb[0] - pa[0]
            dy_h = pb[1] - pa[1]
            if abs(dx_h) < 1e-3:
                continue
            horizon_roll_deg = math.degrees(math.atan2(dy_h, dx_h))
            # Horizon should be roughly horizontal (within 15 deg)
            if abs(horizon_roll_deg) > 15.0:
                continue
            # Evaluate horizon y at u = cx (centered x = 0)
            t0 = -pa[0] / dx_h
            y_h_centered = pa[1] + t0 * dy_h
            v_h_px = y_h_centered + cy
            if not (-0.25 * H <= v_h_px <= 1.25 * H):
                continue

            sigma_mm, valid_frac = _bootstrap_focal_uncertainty(
                ca["segs"], ca["lens"], ca["vp_s2"],
                cb["segs"], cb["lens"], cb["vp_s2"],
                cx, cy, scale, W,
            )

            # Confidence factors
            support_a = min(1.0, ca["total_len_px"] / (2.5 * diag))
            support_b = min(1.0, cb["total_len_px"] / (2.5 * diag))
            support_score = math.sqrt(support_a * support_b)
            stability_score = math.exp(-sigma_mm / max(f_mm * 0.25, 1.0)) * valid_frac
            roll_agree = math.exp(-abs(horizon_roll_deg - vert_stats["roll_deg"]) / 6.0)
            # Penalize extreme 1-point leverage where one VP is very far away (|x| > 5*W)
            max_vp_dist_w = max(abs(pa[0]), abs(pb[0])) / W
            leverage_factor = 1.0 / (1.0 + max(0.0, max_vp_dist_w - 2.5) * 0.15)

            conf = float(np.clip(0.45 * support_score + 0.35 * stability_score + 0.20 * roll_agree, 0.0, 1.0) * leverage_factor)
            rank_score = conf * (ca["total_len_px"] + cb["total_len_px"])
            if rank_score > best_pair_score:
                best_pair_score = rank_score
                best_pair = {
                    "pair": (i, j),
                    "f_px": f_px,
                    "f_mm": f_mm,
                    "sigma_mm": sigma_mm,
                    "v_horizon_px": v_h_px,
                    "horizon_roll_deg": horizon_roll_deg,
                    "confidence": conf,
                    "vp_a": ca,
                    "vp_b": cb,
                }

    # Pick primary horizontal VP for reporting / single-VP horizon fallback
    in_frame_vps = [
        c for c in clusters
        if c["pixel_xy"] is not None
        and -0.5 * W <= c["pixel_xy"][0] <= 1.5 * W
        and -0.2 * H <= c["pixel_xy"][1] <= 1.2 * H
    ]
    primary_vp = in_frame_vps[0] if in_frame_vps else (clusters[0] if clusters else None)

    if best_pair is not None and best_pair["confidence"] >= 0.35:
        method = "orthogonal_vp"
        focal_mm = best_pair["f_mm"]
        focal_px = best_pair["f_px"]
        focal_sigma_mm = best_pair["sigma_mm"]
        v_horizon_px = best_pair["v_horizon_px"]
        confidence = best_pair["confidence"]
        roll_deg = (
            vert_stats["roll_deg"]
            if vert_stats["reliable"]
            else best_pair["horizon_roll_deg"]
        )
    else:
        method = "fallback_prior"
        focal_mm = FALLBACK_FOCAL_MM
        focal_px = W * focal_mm / SENSOR_WIDTH_MM
        focal_sigma_mm = best_pair["sigma_mm"] if best_pair is not None else None
        confidence = best_pair["confidence"] if best_pair is not None else (
            min(0.30, primary_vp["total_len_px"] / (4.0 * diag)) if primary_vp is not None else 0.05
        )
        if primary_vp is not None and primary_vp["pixel_xy"] is not None:
            v_horizon_px = float(np.clip(primary_vp["pixel_xy"][1], 0.05 * H, 0.95 * H))
        else:
            v_horizon_px = cy
        roll_deg = vert_stats["roll_deg"] if vert_stats["reliable"] else 0.0

    # Pitch: positive = looking UP (horizon drops below cy), negative = looking DOWN
    pitch_deg = math.degrees(math.atan((v_horizon_px - cy) / focal_px))
    fov_x_deg = math.degrees(2.0 * math.atan(W / (2.0 * focal_px)))
    fov_y_deg = math.degrees(2.0 * math.atan(H / (2.0 * focal_px)))

    vp_summary = []
    for c in clusters:
        vp_summary.append(
            {
                "pixel_xy": [round(c["pixel_xy"][0], 2), round(c["pixel_xy"][1], 2)] if c["pixel_xy"] else None,
                "norm_uv": [round(c["pixel_xy"][0] / W, 4), round(c["pixel_xy"][1] / H, 4)] if c["pixel_xy"] else None,
                "inlier_count": c["inlier_count"],
                "total_len_px": round(c["total_len_px"], 1),
                "spread": round(c["spread"], 3),
            }
        )

    return {
        "image_width": W,
        "image_height": H,
        "sensor_width_mm": SENSOR_WIDTH_MM,
        "focal_length_mm": round(focal_mm, 3),
        "focal_length_px": round(focal_px, 2),
        "focal_uncertainty_mm": round(focal_sigma_mm, 3) if focal_sigma_mm is not None else None,
        "fov_x_deg": round(fov_x_deg, 3),
        "fov_y_deg": round(fov_y_deg, 3),
        "principal_point_px": [round(cx, 2), round(cy, 2)],
        "v_horizon_px": round(v_horizon_px, 2),
        "v_horizon_norm": round(v_horizon_px / H, 5),
        "pitch_deg": round(pitch_deg, 3),
        "roll_deg": round(roll_deg, 3),
        "confidence": round(confidence, 3),
        "method": method,
        "lsd_segments_total": int(len(segs)),
        "vertical_analysis": vert_stats,
        "vanishing_points": vp_summary,
    }


def estimate_ground_plane_and_pose(
    depth_metric: np.ndarray,
    normals_cam: np.ndarray,
    camera: Dict[str, Any],
    fallback_eye_height_m: float = 1.60,
) -> Dict[str, Any]:
    """Fit 3D ground plane via RANSAC in OpenGL/Blender camera space (X-right, Y-up, Z-back).

    Produces cam_to_world_4x4 mapping camera space to Blender World (X-right, Y-forward, Z-up)
    with the ground plane locked at Z = 0 and camera at (0, 0, eye_height_m).
    """
    H, W = depth_metric.shape
    fx = float(camera["focal_length_px"])
    fy = fx
    cx, cy = float(camera["principal_point_px"][0]), float(camera["principal_point_px"][1])
    v_h = float(camera["v_horizon_px"])

    # Candidate floor pixels: below horizon, upward-pointing normal, reasonable depth
    v_start = int(np.clip(max(v_h + 0.04 * H, 0.50 * H), 0, H - 10))
    v_end = int(0.985 * H)
    d_max_valid = float(np.percentile(depth_metric, 95.0)) * 0.85

    sub_d = depth_metric[v_start:v_end, :]
    sub_ny = normals_cam[v_start:v_end, :, 1]
    floor_mask = (sub_ny > 0.65) & (sub_d > 0.4) & (sub_d < min(45.0, d_max_valid))

    ys, xs = np.where(floor_mask)
    ys = ys + v_start

    ground_estimated = False
    n_floor = np.array([0.0, 1.0, 0.0], dtype=np.float64)
    eye_height_m = float(fallback_eye_height_m)
    inlier_ratio = 0.0
    rmse_m = 0.0
    v_horizon_gp_norm: Optional[float] = None
    pitch_gp_deg: Optional[float] = None
    roll_gp_deg: Optional[float] = None

    if len(xs) >= 500:
        # Uniform subsample up to 8000 points for fast deterministic RANSAC
        step = max(1, len(xs) // 8000)
        xs_s = xs[::step].astype(np.float64)
        ys_s = ys[::step].astype(np.float64)
        ds_s = depth_metric[ys[::step], xs[::step]].astype(np.float64)

        # Unproject to OpenGL/Blender camera space: X right, Y up, Z backward
        P = np.stack(
            [
                (xs_s - cx) * ds_s / fx,
                -(ys_s - cy) * ds_s / fy,
                -ds_s,
            ],
            axis=1,
        )
        tol = np.maximum(0.05, 0.015 * ds_s)
        rng = np.random.default_rng(2026)
        N = len(P)
        best_inl = np.zeros(N, dtype=bool)
        best_cnt = 0

        for _ in range(600):
            idx = rng.choice(N, 3, replace=False)
            p0, p1, p2 = P[idx[0]], P[idx[1]], P[idx[2]]
            n = np.cross(p1 - p0, p2 - p0)
            nn = np.linalg.norm(n)
            if nn < 1e-6:
                continue
            n /= nn
            if n[1] < 0:
                n = -n
            # Floor normal must be reasonably close to camera up (within 35 deg)
            if n[1] < 0.82:
                continue
            d_off = -float(np.dot(n, p0))
            if d_off < 0.25 or d_off > 12.0:
                continue
            dist = np.abs(P @ n + d_off)
            inl = dist < tol
            cnt = int(inl.sum())
            if cnt > best_cnt:
                best_cnt = cnt
                best_inl = inl

        if best_cnt >= max(250, int(0.18 * N)):
            P_in = P[best_inl]
            centroid = P_in.mean(axis=0)
            _, _, Vt = np.linalg.svd(P_in - centroid, full_matrices=False)
            n_ref = Vt[-1]
            if n_ref[1] < 0:
                n_ref = -n_ref
            d_ref = -float(np.dot(n_ref, centroid))
            res = P_in @ n_ref + d_ref
            rmse_m = float(np.sqrt(np.mean(res ** 2)))
            inlier_ratio = float(best_cnt / N)

            if d_ref > 0.25 and n_ref[1] > 0.82:
                n_floor = n_ref / np.linalg.norm(n_ref)
                eye_height_m = d_ref
                ground_estimated = True
                # Pitch & roll implied by ground plane
                pitch_gp_rad = math.asin(float(np.clip(-n_floor[2], -0.99, 0.99)))
                pitch_gp_deg = math.degrees(pitch_gp_rad)
                roll_gp_deg = math.degrees(math.atan2(n_floor[0], n_floor[1]))
                v_horizon_gp_px = cy + fy * math.tan(pitch_gp_rad)
                v_horizon_gp_norm = v_horizon_gp_px / H

    if not ground_estimated:
        # Fallback: derive floor normal from VP pitch and roll
        pitch_r = math.radians(float(camera["pitch_deg"]))
        roll_r = math.radians(float(camera["roll_deg"]))
        # World up in camera space when pitched by pitch_r and rolled by roll_r
        n_floor = np.array(
            [math.sin(roll_r) * math.cos(pitch_r), math.cos(roll_r) * math.cos(pitch_r), -math.sin(pitch_r)],
            dtype=np.float64,
        )
        n_floor /= np.linalg.norm(n_floor)

    # Build orthonormal R_cam2world mapping camera space -> Blender World (X-right, Y-forward, Z-up)
    z_w = n_floor / np.linalg.norm(n_floor)
    cam_fwd = np.array([0.0, 0.0, -1.0], dtype=np.float64)
    y_w = cam_fwd - float(np.dot(cam_fwd, z_w)) * z_w
    y_w /= np.linalg.norm(y_w) + 1e-12
    x_w = np.cross(y_w, z_w)
    x_w /= np.linalg.norm(x_w) + 1e-12

    R_cam2world = np.vstack([x_w, y_w, z_w])  # rows = world axes expressed in camera coords
    t_world = np.array([0.0, 0.0, eye_height_m], dtype=np.float64)

    M_cam_world = np.eye(4, dtype=np.float64)
    M_cam_world[:3, :3] = R_cam2world
    M_cam_world[:3, 3] = t_world

    return {
        "ground_plane_estimated": ground_estimated,
        "eye_height_m": round(eye_height_m, 4),
        "floor_normal_cam": [round(float(v), 5) for v in n_floor],
        "ground_inlier_ratio": round(inlier_ratio, 4),
        "ground_rmse_m": round(rmse_m, 4),
        "ground_candidate_pixels": int(len(xs)),
        "v_horizon_ground_plane_norm": round(v_horizon_gp_norm, 5) if v_horizon_gp_norm is not None else None,
        "pitch_ground_plane_deg": round(pitch_gp_deg, 3) if pitch_gp_deg is not None else None,
        "roll_ground_plane_deg": round(roll_gp_deg, 3) if roll_gp_deg is not None else None,
        "cam_location_world": [0.0, 0.0, round(eye_height_m, 4)],
        "cam_to_world_4x4": [[round(float(x), 6) for x in row] for row in M_cam_world],
    }
