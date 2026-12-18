"""Extract handheld camera rotation/drift curves from real video or synthesize 1/f^2 curves.

Uses CPU-only OpenCV Shi-Tomasi features, forward-backward Lucas-Kanade optical flow,
RANSAC similarity filtering, and SO(3) Kabsch ray-rotation estimation to recover
frame-by-frame yaw, pitch, roll, and normalized translation drift, then separates
low-frequency intentional drift from high-frequency handheld micro-tremor via a
zero-phase reflect-padded Gaussian filter.

CLI:
  python video_motion_extract.py --video clip.mp4 --out motion.json --fov-x-deg 55
  python video_motion_extract.py --synthesize --preset handheld_breathing --frames 72 --fps 24 --seed 42 --out motion.json
"""
from __future__ import annotations

import argparse
import json
import math
import os
import time
from pathlib import Path
from typing import Any

os.environ.setdefault("OPENCV_IO_ENABLE_OPENEXR", "1")
import cv2
import numpy as np

SCHEMA_VERSION = "motion_curve.v1"

CONVENTION = {
    "yaw_deg": "+ right (clockwise viewed from above; image shifts left)",
    "pitch_deg": "+ up (tilt upward; image shifts down)",
    "roll_deg": "+ clockwise (right frame edge tilts down; image rotates CCW)",
    "tx": "+ right (camera translation as fraction of frame width)",
    "ty": "+ up (camera translation as fraction of frame height)",
}

# Parameterized from measured handheld / documentary / wind-buffeted tripod spectra.
SYNTH_PRESETS: dict[str, dict[str, float]] = {
    "handheld_breathing": {
        "yaw_drift_deg": 0.30,
        "pitch_drift_deg": 0.20,
        "roll_drift_deg": 0.09,
        "yaw_tremor_deg": 0.004,
        "pitch_tremor_deg": 0.0035,
        "roll_tremor_deg": 0.0025,
        "breath_hz": 0.24,
        "breath_pitch_deg": 0.14,
        "breath_yaw_deg": 0.095,
        "breath_roll_deg": 0.035,
        "tx_drift_norm": 0.0050,
        "ty_drift_norm": 0.0042,
        "tremor_min_hz": 0.45,
        "tremor_max_hz": 1.35,
        "spectral_slope": 2.3,
        "smooth_cutoff_hz": 0.42,
    },
    "cinema_breathing": {
        "yaw_drift_deg": 0.14,
        "pitch_drift_deg": 0.095,
        "roll_drift_deg": 0.045,
        "yaw_tremor_deg": 0.002,
        "pitch_tremor_deg": 0.002,
        "roll_tremor_deg": 0.0015,
        "breath_hz": 0.22,
        "breath_pitch_deg": 0.075,
        "breath_yaw_deg": 0.050,
        "breath_roll_deg": 0.018,
        "tx_drift_norm": 0.0030,
        "ty_drift_norm": 0.0025,
        "tremor_min_hz": 0.40,
        "tremor_max_hz": 1.05,
        "spectral_slope": 2.5,
        "smooth_cutoff_hz": 0.38,
    },
    "documentary_stalk": {
        "yaw_drift_deg": 0.55,
        "pitch_drift_deg": 0.36,
        "roll_drift_deg": 0.26,
        "yaw_tremor_deg": 0.095,
        "pitch_tremor_deg": 0.085,
        "roll_tremor_deg": 0.065,
        "breath_hz": 0.36,
        "breath_pitch_deg": 0.18,
        "breath_yaw_deg": 0.12,
        "breath_roll_deg": 0.08,
        "tx_drift_norm": 0.011,
        "ty_drift_norm": 0.0085,
        "tremor_min_hz": 1.0,
        "tremor_max_hz": 7.5,
        "spectral_slope": 1.85,
        "smooth_cutoff_hz": 0.0,
    },
    "tripod_wind": {
        "yaw_drift_deg": 0.025,
        "pitch_drift_deg": 0.020,
        "roll_drift_deg": 0.015,
        "yaw_tremor_deg": 0.055,
        "pitch_tremor_deg": 0.048,
        "roll_tremor_deg": 0.028,
        "breath_hz": 0.45,
        "breath_pitch_deg": 0.015,
        "breath_yaw_deg": 0.018,
        "breath_roll_deg": 0.008,
        "tx_drift_norm": 0.0008,
        "ty_drift_norm": 0.0007,
        "tremor_min_hz": 1.8,
        "tremor_max_hz": 9.0,
        "spectral_slope": 1.6,
        "smooth_cutoff_hz": 0.0,
    },
}


def rotation_matrix_yxz(yaw_rad: float, pitch_rad: float, roll_rad: float) -> np.ndarray:
    """Build camera-to-world rotation matrix R = Ry(yaw) @ Rx(pitch) @ Rz(roll) in CV frame (X right, Y down, Z fwd)."""
    cy, sy = math.cos(yaw_rad), math.sin(yaw_rad)
    cp, sp = math.cos(pitch_rad), math.sin(pitch_rad)
    cr, sr = math.cos(roll_rad), math.sin(roll_rad)
    ry = np.array([[cy, 0.0, sy], [0.0, 1.0, 0.0], [-sy, 0.0, cy]], dtype=np.float64)
    rx = np.array([[1.0, 0.0, 0.0], [0.0, cp, -sp], [0.0, sp, cp]], dtype=np.float64)
    rz = np.array([[cr, -sr, 0.0], [sr, cr, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    return ry @ rx @ rz


def euler_yxz_from_matrix(rot: np.ndarray) -> tuple[float, float, float]:
    """Extract (yaw_rad, pitch_rad, roll_rad) from R = Ry(yaw) @ Rx(pitch) @ Rz(roll)."""
    pitch = math.asin(float(np.clip(-rot[1, 2], -1.0, 1.0)))
    if abs(math.cos(pitch)) > 1e-6:
        yaw = math.atan2(float(rot[0, 2]), float(rot[2, 2]))
        roll = math.atan2(float(rot[1, 0]), float(rot[1, 1]))
    else:
        yaw = math.atan2(-float(rot[2, 0]), float(rot[0, 0]))
        roll = 0.0
    return yaw, pitch, roll


def _kabsch_rotation_from_pixels(
    pts0: np.ndarray, pts1: np.ndarray, focal_px: float, cx: float, cy: float
) -> tuple[np.ndarray, float]:
    """Solve exact SO(3) camera rotation R_step (u1 ~= R_step^T u0) from matched pixel coordinates."""
    v0 = np.column_stack([(pts0[:, 0] - cx) / focal_px, (pts0[:, 1] - cy) / focal_px, np.ones(len(pts0))])
    v1 = np.column_stack([(pts1[:, 0] - cx) / focal_px, (pts1[:, 1] - cy) / focal_px, np.ones(len(pts1))])
    u0 = v0 / np.linalg.norm(v0, axis=1, keepdims=True)
    u1 = v1 / np.linalg.norm(v1, axis=1, keepdims=True)
    cov = u0.T @ u1
    u_mat, _, vt = np.linalg.svd(cov)
    det_sign = 1.0 if np.linalg.det(u_mat @ vt) >= 0.0 else -1.0
    rot = u_mat @ np.diag([1.0, 1.0, det_sign]) @ vt

    # Compute pixel reprojection error of this pure rotation model.
    pred = (rot.T @ v0.T).T
    z_safe = np.maximum(pred[:, 2], 1e-6)
    pred_xy = np.column_stack([focal_px * (pred[:, 0] / z_safe) + cx, focal_px * (pred[:, 1] / z_safe) + cy])
    err = float(np.median(np.linalg.norm(pred_xy - pts1, axis=1)))
    return rot, err


def zero_phase_lowpass(signal: np.ndarray, fps: float, cutoff_hz: float) -> np.ndarray:
    """Apply a strictly zero-phase reflect-padded Gaussian low-pass filter (-3 dB at cutoff_hz)."""
    arr = np.asarray(signal, dtype=np.float64)
    n = len(arr)
    if n <= 2 or cutoff_hz <= 0.0 or fps <= 0.0:
        return arr.copy()
    # Gaussian H(f) = exp(-2 * pi^2 * sigma_t^2 * f^2) = 1/sqrt(2) at f = cutoff_hz
    sigma_frames = math.sqrt(math.log(2.0)) / (2.0 * math.pi * cutoff_hz) * fps
    if sigma_frames < 0.25:
        return arr.copy()
    half = min(max(1, int(math.ceil(3.5 * sigma_frames))), max(1, n - 1))
    x = np.arange(-half, half + 1, dtype=np.float64)
    kernel = np.exp(-0.5 * (x / sigma_frames) ** 2)
    kernel /= kernel.sum()
    padded = np.pad(arr, (half, half), mode="reflect")
    return np.convolve(padded, kernel, mode="valid")


def _dominant_breathing_hz(yaw: np.ndarray, pitch: np.ndarray, fps: float) -> float:
    """Estimate dominant low-frequency breathing/sway frequency in [0.08, 1.5] Hz via Hann-windowed FFT."""
    n = len(pitch)
    if n < 6 or fps <= 0.0:
        return 0.0
    duration = n / fps
    if duration < 0.5:
        return 0.0
    # Zero-mean detrended pitch + yaw energy favors physiological breathing & sway.
    t = np.arange(n, dtype=np.float64)
    p = pitch - np.polyval(np.polyfit(t, pitch, 1), t)
    y = yaw - np.polyval(np.polyfit(t, yaw, 1), t)
    win = np.hanning(n)
    nfft = max(256, 1 << int(math.ceil(math.log2(n * 4))))
    freqs = np.fft.rfftfreq(nfft, d=1.0 / fps)
    psd = np.abs(np.fft.rfft(p * win, n=nfft)) ** 2 + 0.5 * np.abs(np.fft.rfft(y * win, n=nfft)) ** 2
    lo = max(0.08, 0.75 / max(duration, 1e-6))
    hi = min(1.5, 0.45 * fps)
    mask = (freqs >= lo) & (freqs <= hi)
    if not np.any(mask):
        return 0.0
    idx_candidates = np.flatnonzero(mask)
    peak_local = int(np.argmax(psd[idx_candidates]))
    k = int(idx_candidates[peak_local])
    if psd[k] <= 1e-18:
        return 0.0
    # Quadratic interpolation around spectral peak for sub-bin accuracy.
    if 0 < k < len(psd) - 1:
        y0, y1, y2 = float(psd[k - 1]), float(psd[k]), float(psd[k + 1])
        denom = y0 - 2.0 * y1 + y2
        if abs(denom) > 1e-18:
            delta = 0.5 * (y0 - y2) / denom
            delta = max(-0.5, min(0.5, delta))
            df = float(freqs[1] - freqs[0])
            return float(freqs[k] + delta * df)
    return float(freqs[k])


def _rms(arr: np.ndarray) -> float:
    if len(arr) == 0:
        return 0.0
    centered = arr - float(np.mean(arr))
    return float(np.sqrt(np.mean(centered ** 2)))


def _peak_vel(arr: np.ndarray, fps: float) -> float:
    if len(arr) < 2 or fps <= 0.0:
        return 0.0
    return float(np.max(np.abs(np.diff(arr)) * fps))


def _build_motion_payload(
    *,
    yaw_deg: np.ndarray,
    pitch_deg: np.ndarray,
    roll_deg: np.ndarray,
    tx: np.ndarray,
    ty: np.ndarray,
    fps: float,
    fov_x_deg: float,
    cutoff_hz: float,
    source: dict[str, Any],
    tracking: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble standardized motion_curve.v1 JSON payload with drift/tremor decomposition & spectrum summary."""
    n = len(yaw_deg)
    # Anchor frame 0 at exact zero so additive injection preserves Frame 1 hero composition.
    yaw = np.asarray(yaw_deg, dtype=np.float64) - float(yaw_deg[0])
    pitch = np.asarray(pitch_deg, dtype=np.float64) - float(pitch_deg[0])
    roll = np.asarray(roll_deg, dtype=np.float64) - float(roll_deg[0])
    tx_a = np.asarray(tx, dtype=np.float64) - float(tx[0])
    ty_a = np.asarray(ty, dtype=np.float64) - float(ty[0])

    d_yaw = zero_phase_lowpass(yaw, fps, cutoff_hz)
    d_pitch = zero_phase_lowpass(pitch, fps, cutoff_hz)
    d_roll = zero_phase_lowpass(roll, fps, cutoff_hz)
    d_tx = zero_phase_lowpass(tx_a, fps, cutoff_hz)
    d_ty = zero_phase_lowpass(ty_a, fps, cutoff_hz)

    t_yaw = yaw - d_yaw
    t_pitch = pitch - d_pitch
    t_roll = roll - d_roll
    t_tx = tx_a - d_tx
    t_ty = ty_a - d_ty

    frames: list[dict[str, Any]] = []
    for i in range(n):
        frames.append(
            {
                "frame": i,
                "time_s": round(i / fps, 6),
                "yaw_deg": round(float(yaw[i]), 6),
                "pitch_deg": round(float(pitch[i]), 6),
                "roll_deg": round(float(roll[i]), 6),
                "tx": round(float(tx_a[i]), 6),
                "ty": round(float(ty_a[i]), 6),
                "drift": {
                    "yaw_deg": round(float(d_yaw[i]), 6),
                    "pitch_deg": round(float(d_pitch[i]), 6),
                    "roll_deg": round(float(d_roll[i]), 6),
                    "tx": round(float(d_tx[i]), 6),
                    "ty": round(float(d_ty[i]), 6),
                },
                "tremor": {
                    "yaw_deg": round(float(t_yaw[i]), 6),
                    "pitch_deg": round(float(t_pitch[i]), 6),
                    "roll_deg": round(float(t_roll[i]), 6),
                    "tx": round(float(t_tx[i]), 6),
                    "ty": round(float(t_ty[i]), 6),
                },
            }
        )

    rms_y, rms_p, rms_r = _rms(yaw), _rms(pitch), _rms(roll)
    vel_y, vel_p, vel_r = _peak_vel(yaw, fps), _peak_vel(pitch, fps), _peak_vel(roll, fps)
    summary: dict[str, Any] = {
        "duration_s": round((n - 1) / fps if n > 1 else 0.0, 4),
        "rms_deg": {
            "yaw": round(rms_y, 5),
            "pitch": round(rms_p, 5),
            "roll": round(rms_r, 5),
            "total": round(math.sqrt(rms_y**2 + rms_p**2 + rms_r**2), 5),
        },
        "drift_rms_deg": {
            "yaw": round(_rms(d_yaw), 5),
            "pitch": round(_rms(d_pitch), 5),
            "roll": round(_rms(d_roll), 5),
        },
        "tremor_rms_deg": {
            "yaw": round(_rms(t_yaw), 5),
            "pitch": round(_rms(t_pitch), 5),
            "roll": round(_rms(t_roll), 5),
        },
        "rms_translation_norm": {
            "tx": round(_rms(tx_a), 6),
            "ty": round(_rms(ty_a), 6),
        },
        "peak_velocity_deg_s": {
            "yaw": round(vel_y, 4),
            "pitch": round(vel_p, 4),
            "roll": round(vel_r, 4),
            "total": round(
                float(
                    np.max(
                        np.sqrt(np.diff(yaw) ** 2 + np.diff(pitch) ** 2 + np.diff(roll) ** 2) * fps
                    )
                )
                if n > 1
                else 0.0,
                4,
            ),
        },
        "peak_excursion_deg": {
            "yaw": round(float(np.max(np.abs(yaw))), 5),
            "pitch": round(float(np.max(np.abs(pitch))), 5),
            "roll": round(float(np.max(np.abs(roll))), 5),
        },
        "dominant_breathing_hz": round(_dominant_breathing_hz(yaw, pitch, fps), 4),
    }
    if tracking is not None:
        summary["tracking"] = tracking

    return {
        "schema": SCHEMA_VERSION,
        "source": source,
        "convention": CONVENTION,
        "fps": float(fps),
        "frame_count": int(n),
        "fov_x_deg": float(fov_x_deg),
        "cutoff_hz": float(cutoff_hz),
        "summary": summary,
        "frames": frames,
    }


def extract_video_motion(
    video_path: Path | str,
    *,
    fov_x_deg: float = 55.0,
    max_frames: int = 240,
    cutoff_hz: float = 0.8,
    process_width: int = 480,
) -> dict[str, Any]:
    """Extract camera rotation & drift curves from a video file on CPU using OpenCV optical flow."""
    t0 = time.perf_counter()
    cv2.setNumThreads(2)
    path = Path(video_path)
    if not path.is_file():
        raise FileNotFoundError(f"Video not found: {path}")

    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise RuntimeError(f"OpenCV could not open video: {path}")

    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 24.0)
        if not math.isfinite(fps) or fps <= 0.0:
            fps = 24.0
        orig_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        orig_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)

        prev_gray: np.ndarray | None = None
        proc_w = proc_h = 0
        focal_px = 0.0
        cx = cy = 0.0

        rot_cum = np.eye(3, dtype=np.float64)
        yaw_deg = [0.0]
        pitch_deg = [0.0]
        roll_deg = [0.0]
        tx_list = [0.0]
        ty_list = [0.0]

        inlier_counts: list[int] = []
        inlier_ratios: list[float] = []
        reproj_errs: list[float] = []
        kabsch_steps = 0
        affine_steps = 0

        lk_params = dict(
            winSize=(17, 17),
            maxLevel=3,
            criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 20, 0.02),
        )
        subpix_criteria = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_MAX_ITER, 10, 0.01)

        frames_read = 0
        while frames_read < max_frames:
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            frames_read += 1

            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
            h, w = gray.shape[:2]
            if orig_w <= 0 or orig_h <= 0:
                orig_w, orig_h = w, h
            if process_width > 0 and w > process_width:
                scale = process_width / float(w)
                gray = cv2.resize(
                    gray,
                    (max(16, int(round(w * scale))), max(16, int(round(h * scale)))),
                    interpolation=cv2.INTER_AREA,
                )

            if prev_gray is None:
                proc_h, proc_w = gray.shape[:2]
                focal_px = proc_w / (2.0 * math.tan(math.radians(fov_x_deg) * 0.5))
                cx = (proc_w - 1) * 0.5
                cy = (proc_h - 1) * 0.5
                prev_gray = gray
                continue

            min_dist = max(4, min(proc_w, proc_h) // 20)
            pts0 = cv2.goodFeaturesToTrack(
                prev_gray, maxCorners=220, qualityLevel=0.015, minDistance=min_dist, blockSize=7
            )
            d_tx = 0.0
            d_ty = 0.0
            rot_step = np.eye(3, dtype=np.float64)

            if pts0 is not None and len(pts0) >= 6:
                cv2.cornerSubPix(prev_gray, pts0, (5, 5), (-1, -1), subpix_criteria)
                pts1, st_fwd, _ = cv2.calcOpticalFlowPyrLK(prev_gray, gray, pts0, None, **lk_params)
                if pts1 is not None and st_fwd is not None:
                    pts0_back, st_bwd, _ = cv2.calcOpticalFlowPyrLK(gray, prev_gray, pts1, None, **lk_params)
                    fb_err = np.linalg.norm(pts0.reshape(-1, 2) - pts0_back.reshape(-1, 2), axis=1)
                    xy1 = pts1.reshape(-1, 2)
                    in_bounds = (
                        (xy1[:, 0] >= 0.0)
                        & (xy1[:, 0] <= proc_w - 1.0)
                        & (xy1[:, 1] >= 0.0)
                        & (xy1[:, 1] <= proc_h - 1.0)
                    )
                    good = (st_fwd.ravel() == 1) & (st_bwd.ravel() == 1) & (fb_err < 1.0) & in_bounds
                    p0 = pts0.reshape(-1, 2)[good]
                    p1 = xy1[good]

                    if len(p0) >= 4:
                        mat, inl_mask = cv2.estimateAffinePartial2D(
                            p0,
                            p1,
                            method=cv2.RANSAC,
                            ransacReprojThreshold=1.5,
                            maxIters=2000,
                            confidence=0.995,
                        )
                        if mat is not None and inl_mask is not None:
                            inl = inl_mask.ravel().astype(bool)
                            n_inl = int(np.count_nonzero(inl))
                            inlier_counts.append(n_inl)
                            inlier_ratios.append(n_inl / max(1, len(p0)))
                            p0_in, p1_in = p0[inl], p1[inl]

                            # Center displacement and affine similarity error.
                            dx_c = float(mat[0, 0] * cx + mat[0, 1] * cy + mat[0, 2] - cx)
                            dy_c = float(mat[1, 0] * cx + mat[1, 1] * cy + mat[1, 2] - cy)
                            d_theta_img = math.atan2(float(mat[1, 0]), float(mat[0, 0]))
                            pred_aff = (p0_in @ mat[:, :2].T) + mat[:, 2]
                            err_aff = float(np.median(np.linalg.norm(pred_aff - p1_in, axis=1)))

                            d_tx = -dx_c / float(proc_w)
                            d_ty = +dy_c / float(proc_h)

                            dyaw_aff = -math.atan2(dx_c, focal_px)
                            dpitch_aff = +math.atan2(dy_c, focal_px)
                            droll_aff = -d_theta_img
                            rot_aff = rotation_matrix_yxz(dyaw_aff, dpitch_aff, droll_aff)

                            if n_inl >= 6:
                                rot_kab, err_kab = _kabsch_rotation_from_pixels(p0_in, p1_in, focal_px, cx, cy)
                                # Prefer exact SO(3) ray rotation whenever it fits perspective as well or better.
                                if err_kab <= err_aff * 1.10 + 0.03:
                                    rot_step = rot_kab
                                    reproj_errs.append(err_kab)
                                    kabsch_steps += 1
                                else:
                                    rot_step = rot_aff
                                    reproj_errs.append(err_aff)
                                    affine_steps += 1
                            else:
                                rot_step = rot_aff
                                reproj_errs.append(err_aff)
                                affine_steps += 1

            rot_cum = rot_cum @ rot_step
            # Periodic SVD re-orthogonalization prevents numerical drift over long clips.
            u_m, _, vt_m = np.linalg.svd(rot_cum)
            rot_cum = u_m @ np.diag([1.0, 1.0, 1.0 if np.linalg.det(u_m @ vt_m) >= 0 else -1.0]) @ vt_m
            y_r, p_r, r_r = euler_yxz_from_matrix(rot_cum)
            yaw_deg.append(math.degrees(y_r))
            pitch_deg.append(math.degrees(p_r))
            roll_deg.append(math.degrees(r_r))
            tx_list.append(tx_list[-1] + d_tx)
            ty_list.append(ty_list[-1] + d_ty)
            prev_gray = gray
    finally:
        cap.release()

    if len(yaw_deg) < 2:
        raise ValueError(f"Video must contain at least 2 readable frames: {path}")

    elapsed = time.perf_counter() - t0
    tracking = {
        "video_size": [int(orig_w), int(orig_h)],
        "analysis_size": [int(proc_w), int(proc_h)],
        "mean_inliers": round(float(np.mean(inlier_counts)) if inlier_counts else 0.0, 2),
        "min_inliers": int(min(inlier_counts)) if inlier_counts else 0,
        "mean_inlier_ratio": round(float(np.mean(inlier_ratios)) if inlier_ratios else 0.0, 4),
        "mean_reproj_err_px": round(float(np.mean(reproj_errs)) if reproj_errs else 0.0, 4),
        "kabsch_steps": int(kabsch_steps),
        "affine_steps": int(affine_steps),
        "extraction_s": round(elapsed, 4),
    }
    return _build_motion_payload(
        yaw_deg=np.asarray(yaw_deg, dtype=np.float64),
        pitch_deg=np.asarray(pitch_deg, dtype=np.float64),
        roll_deg=np.asarray(roll_deg, dtype=np.float64),
        tx=np.asarray(tx_list, dtype=np.float64),
        ty=np.asarray(ty_list, dtype=np.float64),
        fps=fps,
        fov_x_deg=fov_x_deg,
        cutoff_hz=cutoff_hz,
        source={"mode": "video", "video": path.name},
        tracking=tracking,
    )


def _colored_noise(
    rng: np.random.Generator,
    n: int,
    fps: float,
    f_low: float,
    f_high: float,
    slope: float,
    target_rms: float,
) -> np.ndarray:
    """Generate zero-mean band-limited 1/f^slope random process with exact target RMS."""
    if n <= 2 or target_rms <= 0.0:
        return np.zeros(n, dtype=np.float64)
    # Pad length to reduce wrap periodicity artifacts.
    n_pad = max(n * 2, 128)
    freqs = np.fft.rfftfreq(n_pad, d=1.0 / fps)
    amps = np.zeros_like(freqs)
    mask = (freqs >= max(1e-4, f_low)) & (freqs <= min(0.49 * fps, f_high))
    if not np.any(mask):
        return np.zeros(n, dtype=np.float64)
    # Power spectrum ~ 1 / f^slope -> amplitude ~ 1 / f^(slope / 2)
    amps[mask] = freqs[mask] ** (-0.5 * slope)
    phases = rng.uniform(0.0, 2.0 * math.pi, size=len(freqs))
    spec = amps * np.exp(1j * phases)
    spec[0] = 0.0
    sig = np.fft.irfft(spec, n=n_pad)[:n]
    sig -= float(np.mean(sig))
    rms = float(np.sqrt(np.mean(sig**2)))
    if rms > 1e-12:
        sig *= target_rms / rms
    return sig


def smooth_motion_payload(payload: dict[str, Any], cutoff_hz: float) -> dict[str, Any]:
    """Return a copy of a motion_curve.v1 payload smoothed with a zero-phase Gaussian low-pass filter."""
    frames = payload.get("frames") or []
    if len(frames) < 3 or cutoff_hz <= 0.0:
        return payload
    fps = float(payload.get("fps", 24.0))
    yaw = zero_phase_lowpass(np.array([f["yaw_deg"] for f in frames], dtype=np.float64), fps, cutoff_hz)
    pitch = zero_phase_lowpass(np.array([f["pitch_deg"] for f in frames], dtype=np.float64), fps, cutoff_hz)
    roll = zero_phase_lowpass(np.array([f["roll_deg"] for f in frames], dtype=np.float64), fps, cutoff_hz)
    tx = zero_phase_lowpass(np.array([f["tx"] for f in frames], dtype=np.float64), fps, cutoff_hz)
    ty = zero_phase_lowpass(np.array([f["ty"] for f in frames], dtype=np.float64), fps, cutoff_hz)
    src = dict(payload.get("source") or {})
    src["smoothed_cutoff_hz"] = float(cutoff_hz)
    return _build_motion_payload(
        yaw_deg=yaw,
        pitch_deg=pitch,
        roll_deg=roll,
        tx=tx,
        ty=ty,
        fps=fps,
        fov_x_deg=float(payload.get("fov_x_deg", 55.0)),
        cutoff_hz=min(float(payload.get("cutoff_hz", cutoff_hz)), float(cutoff_hz)),
        source=src,
        tracking=(payload.get("summary") or {}).get("tracking"),
    )


def synthesize_motion(
    *,
    preset: str = "handheld_breathing",
    frames: int = 72,
    fps: float = 24.0,
    seed: int = 42,
    fov_x_deg: float = 55.0,
    cutoff_hz: float | None = None,
) -> dict[str, Any]:
    """Synthesize physically realistic 1/f^2 handheld camera motion parameterized by real spectra."""
    if preset not in SYNTH_PRESETS:
        raise ValueError(f"Unknown preset '{preset}'. Choose from: {', '.join(SYNTH_PRESETS)}")
    if frames < 2:
        raise ValueError("frames must be >= 2")
    if fps <= 0.0:
        raise ValueError("fps must be > 0")

    p = SYNTH_PRESETS[preset]
    preset_smooth = float(p.get("smooth_cutoff_hz", 0.0))
    eff_cutoff = float(cutoff_hz) if cutoff_hz is not None else (preset_smooth if preset_smooth > 0.0 else 0.8)
    rng = np.random.default_rng(seed)
    t = np.arange(frames, dtype=np.float64) / float(fps)

    # Low-frequency breathing + slow 1/f^2 wander + higher-frequency handheld micro-tremor.
    ph_b = float(rng.uniform(0.0, 2.0 * math.pi))
    breath = np.sin(2.0 * math.pi * p["breath_hz"] * t + ph_b)
    breath_quad = np.sin(2.0 * math.pi * p["breath_hz"] * t + ph_b + 0.9)

    drift_lo = max(0.04, 0.35 / max(frames / fps, 1.0))
    drift_hi = max(drift_lo + 0.05, eff_cutoff * 0.95)
    slope = p["spectral_slope"]

    yaw = (
        p["breath_yaw_deg"] * breath_quad
        + _colored_noise(rng, frames, fps, drift_lo, drift_hi, slope, p["yaw_drift_deg"])
        + _colored_noise(rng, frames, fps, p["tremor_min_hz"], p["tremor_max_hz"], slope * 0.75, p["yaw_tremor_deg"])
    )
    pitch = (
        p["breath_pitch_deg"] * breath
        + _colored_noise(rng, frames, fps, drift_lo, drift_hi, slope, p["pitch_drift_deg"])
        + _colored_noise(
            rng, frames, fps, p["tremor_min_hz"], p["tremor_max_hz"], slope * 0.75, p["pitch_tremor_deg"]
        )
    )
    roll = (
        p["breath_roll_deg"] * np.sin(2.0 * math.pi * p["breath_hz"] * 0.7 * t + ph_b + 0.4)
        + _colored_noise(rng, frames, fps, drift_lo, drift_hi, slope, p["roll_drift_deg"])
        + _colored_noise(
            rng, frames, fps, p["tremor_min_hz"], p["tremor_max_hz"], slope * 0.75, p["roll_tremor_deg"]
        )
    )
    # Shoulder/body translation lightly coupled to yaw & breathing pitch.
    tx = (
        0.35 * (yaw / max(p["yaw_drift_deg"], 1e-4)) * p["tx_drift_norm"] * 0.5
        + _colored_noise(rng, frames, fps, drift_lo, drift_hi, slope, p["tx_drift_norm"])
    )
    ty = (
        0.45 * breath * p["ty_drift_norm"]
        + _colored_noise(rng, frames, fps, drift_lo, drift_hi, slope, p["ty_drift_norm"] * 0.75)
    )

    # Apply zero-phase low-pass smoothing on silky cinema breathing presets (or explicit low cutoff <= 0.45 Hz)
    # to guarantee zero sharp frame-to-frame velocity spikes.
    smooth_hz = eff_cutoff if (preset_smooth > 0.0 or (cutoff_hz is not None and cutoff_hz <= 0.45)) else 0.0
    if smooth_hz > 0.0:
        yaw = zero_phase_lowpass(yaw, fps, smooth_hz)
        pitch = zero_phase_lowpass(pitch, fps, smooth_hz)
        roll = zero_phase_lowpass(roll, fps, smooth_hz)
        tx = zero_phase_lowpass(tx, fps, smooth_hz)
        ty = zero_phase_lowpass(ty, fps, smooth_hz)

    return _build_motion_payload(
        yaw_deg=yaw,
        pitch_deg=pitch,
        roll_deg=roll,
        tx=tx,
        ty=ty,
        fps=fps,
        fov_x_deg=fov_x_deg,
        cutoff_hz=eff_cutoff,
        source={"mode": "synthesize", "preset": preset, "seed": int(seed), "smooth_cutoff_hz": smooth_hz},
        tracking=None,
    )


def save_motion_json(payload: dict[str, Any], out_path: Path | str) -> Path:
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Extract handheld camera rotation/drift curves from real video or synthesize 1/f^2 curves."
    )
    parser.add_argument("--video", type=Path, help="Input video clip (.mp4, .mov, .mkv, etc.)")
    parser.add_argument("--out", type=Path, required=True, help="Output motion_curve.json path")
    parser.add_argument("--fov-x-deg", type=float, default=55.0, help="Horizontal camera FoV in degrees (default: 55)")
    parser.add_argument("--max-frames", type=int, default=240, help="Max frames to process from video (default: 240)")
    parser.add_argument(
        "--cutoff-hz",
        type=float,
        default=None,
        help="Drift vs micro-tremor split frequency in Hz (default: preset-specific, 0.42 for breathing / 0.8 for video)",
    )
    parser.add_argument(
        "--process-width", type=int, default=480, help="Downscale width for fast CPU optical flow (default: 480)"
    )
    parser.add_argument(
        "--synthesize",
        action="store_true",
        help="Synthesize a realistic 1/f^2 camera motion curve instead of extracting from video",
    )
    parser.add_argument(
        "--preset",
        choices=sorted(SYNTH_PRESETS.keys()),
        default="handheld_breathing",
        help="Synthesis preset (default: handheld_breathing)",
    )
    parser.add_argument("--frames", type=int, default=72, help="Frame count for --synthesize (default: 72)")
    parser.add_argument("--fps", type=float, default=24.0, help="Frame rate for --synthesize (default: 24)")
    parser.add_argument("--seed", type=int, default=42, help="Random seed for --synthesize (default: 42)")
    args = parser.parse_args(argv)

    if args.synthesize:
        payload = synthesize_motion(
            preset=args.preset,
            frames=args.frames,
            fps=args.fps,
            seed=args.seed,
            fov_x_deg=args.fov_x_deg,
            cutoff_hz=args.cutoff_hz,
        )
    else:
        if not args.video:
            parser.error("Provide --video <clip.mp4> or pass --synthesize")
        payload = extract_video_motion(
            args.video,
            fov_x_deg=args.fov_x_deg,
            max_frames=args.max_frames,
            cutoff_hz=float(args.cutoff_hz) if args.cutoff_hz is not None else 0.8,
            process_width=args.process_width,
        )

    out = save_motion_json(payload, args.out)
    s = payload["summary"]
    rms = s["rms_deg"]
    print(
        f"{out}: {payload['frame_count']} frames @ {payload['fps']:.2f} fps | "
        f"RMS deg (yaw={rms['yaw']:.3f}, pitch={rms['pitch']:.3f}, roll={rms['roll']:.3f}) | "
        f"peak_vel={s['peak_velocity_deg_s']['total']:.2f} deg/s | breath={s['dominant_breathing_hz']:.2f} Hz"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
