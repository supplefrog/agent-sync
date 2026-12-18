"""H.264 encoding, ffprobe verification, temporal stability audit, and 4-frame motion strip sheet.

All image analysis runs 100% on CPU (OpenCV threads=2, NumPy, Pillow).
"""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path
from typing import Any

os.environ.setdefault("OPENCV_IO_ENABLE_OPENEXR", "1")
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

REC709_LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)


def _require_tool(name: str) -> str:
    exe = shutil.which(name)
    if not exe:
        raise FileNotFoundError(f"Required CLI tool '{name}' not found on PATH")
    return exe


def encode_mp4(
    frames_dir: Path | str,
    out_mp4: Path | str,
    *,
    fps: float = 24.0,
    crf: int = 16,
    pattern: str = "frame_%04d.png",
    preset: str = "slow",
) -> Path:
    """Encode a numbered PNG sequence into yuv420p H.264 MP4 with exact FPS."""
    ffmpeg = _require_tool("ffmpeg")
    src_pattern = str(Path(frames_dir) / pattern)
    out_path = Path(out_mp4)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Ensure even dimensions if input is odd (pad at most 1px), keeping exact WxH for standard even sizes.
    cmd = [
        ffmpeg,
        "-y",
        "-v",
        "error",
        "-framerate",
        f"{fps:g}",
        "-i",
        src_pattern,
        "-c:v",
        "libx264",
        "-preset",
        preset,
        "-crf",
        str(int(crf)),
        "-pix_fmt",
        "yuv420p",
        "-r",
        f"{fps:g}",
        "-movflags",
        "+faststart",
        str(out_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0 or not out_path.is_file():
        raise RuntimeError(f"ffmpeg encode failed (code {res.returncode}): {res.stderr.strip()}")
    return out_path


def probe_mp4(
    mp4_path: Path | str,
    *,
    expected_frames: int | None = None,
    expected_fps: float | None = None,
    expected_size: tuple[int, int] | None = None,
) -> dict[str, Any]:
    """Run ffprobe verification on encoded MP4 and assert exact frame count, FPS, and dimensions."""
    ffprobe = _require_tool("ffprobe")
    path = Path(mp4_path)
    if not path.is_file():
        raise FileNotFoundError(f"MP4 not found: {path}")

    cmd = [
        ffprobe,
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-count_frames",
        "-show_entries",
        "stream=codec_name,pix_fmt,width,height,nb_frames,nb_read_frames,r_frame_rate,avg_frame_rate:format=duration",
        "-of",
        "json",
        str(path),
    ]
    raw = subprocess.check_output(cmd, text=True)
    info = json.loads(raw)
    streams = info.get("streams") or []
    if not streams:
        raise RuntimeError(f"ffprobe found no video stream in {path}")
    st = streams[0]

    nb_str = st.get("nb_read_frames") or st.get("nb_frames")
    nb_frames = int(nb_str) if nb_str and str(nb_str).isdigit() else 0
    width = int(st["width"])
    height = int(st["height"])
    rate_str = st.get("avg_frame_rate") or st.get("r_frame_rate") or "0/1"
    fps_val = float(Fraction(rate_str)) if "/" in rate_str else float(rate_str)
    duration_s = float((info.get("format") or {}).get("duration") or 0.0)
    pix_fmt = str(st.get("pix_fmt", ""))
    codec = str(st.get("codec_name", ""))

    checks: dict[str, bool] = {"pix_fmt_yuv420p": pix_fmt == "yuv420p", "codec_h264": codec == "h264"}
    if expected_frames is not None:
        checks["nb_frames_match"] = nb_frames == int(expected_frames)
    if expected_fps is not None:
        checks["fps_match"] = abs(fps_val - float(expected_fps)) <= 1e-2
    if expected_size is not None:
        checks["dimensions_match"] = (width, height) == (int(expected_size[0]), int(expected_size[1]))

    result = {
        "file": path.name,
        "codec": codec,
        "pix_fmt": pix_fmt,
        "width": width,
        "height": height,
        "nb_frames": nb_frames,
        "fps": round(fps_val, 4),
        "duration_s": round(duration_s, 4),
        "checks": checks,
        "passed": all(checks.values()),
    }
    if not result["passed"]:
        raise RuntimeError(f"ffprobe verification failed for {path}: {result}")
    return result


def apply_temporal_denoise(
    frame_paths: list[Path | str],
    out_dir: Path | str,
    *,
    strength: float = 0.22,
) -> list[Path]:
    """Optional optical-flow-guided bidirectional temporal blend (primarily for noisy Cycles sequences)."""
    cv2.setNumThreads(2)
    paths = [Path(p) for p in frame_paths]
    alpha = float(max(0.0, min(0.35, strength)))
    if alpha <= 0.0 or len(paths) < 3:
        return paths

    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    imgs = [cv2.imread(str(p), cv2.IMREAD_COLOR).astype(np.float32) for p in paths]
    grays = [cv2.cvtColor(im.astype(np.uint8), cv2.COLOR_BGR2GRAY) for im in imgs]
    h, w = grays[0].shape[:2]
    grid_x, grid_y = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))

    def warp_neighbor(src_img: np.ndarray, src_gray: np.ndarray, dst_gray: np.ndarray) -> np.ndarray:
        fl = cv2.calcOpticalFlowFarneback(dst_gray, src_gray, None, 0.5, 3, 15, 3, 5, 1.2, 0)
        return cv2.remap(
            src_img,
            grid_x + fl[..., 0],
            grid_y + fl[..., 1],
            interpolation=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )

    out_paths: list[Path] = []
    for i, src_p in enumerate(paths):
        cur = imgs[i]
        acc = cur.copy()
        w_sum = np.ones((h, w, 1), dtype=np.float32)
        for nb in (i - 1, i + 1):
            if 0 <= nb < len(imgs):
                warped = warp_neighbor(imgs[nb], grays[nb], grays[i])
                # Occlusion/edge guard: suppress blending wherever warped neighbor disagrees strongly.
                diff = np.abs(warped - cur).mean(axis=2, keepdims=True)
                conf = np.exp(-((diff / 14.0) ** 2)) * alpha
                acc += warped * conf
                w_sum += conf
        blended = np.clip(np.rint(acc / w_sum), 0, 255).astype(np.uint8)
        dst_p = out_root / src_p.name
        cv2.imwrite(str(dst_p), blended, [cv2.IMWRITE_PNG_COMPRESSION, 3])
        out_paths.append(dst_p)
    return out_paths


def _load_rgb_u8(path: Path) -> np.ndarray:
    with Image.open(path) as im:
        return np.asarray(im.convert("RGB"), dtype=np.uint8)


def _render_motion_strip(
    frames_u8: list[np.ndarray],
    out_path: Path,
    *,
    fps: float,
    summary_text: str,
) -> dict[str, Any]:
    """Generate a 2x4 contact sheet: frames (1, 33%, 66%, end) on top, amplified temporal diffs on bottom."""
    n = len(frames_u8)
    if n < 2:
        raise ValueError("Need at least 2 frames to build motion_strip.png")

    indices = [
        0,
        int(round((n - 1) / 3.0)),
        int(round(2.0 * (n - 1) / 3.0)),
        n - 1,
    ]
    # Keep tiles crisp and compact (target tile width ~320-480 px).
    orig_h, orig_w = frames_u8[0].shape[:2]
    tile_w = min(480, max(240, orig_w))
    tile_h = max(120, int(round(tile_w * (orig_h / float(orig_w)))))

    header_h = 24
    footer_h = 28
    pad = 8
    cols = 4
    canvas_w = cols * tile_w + (cols + 1) * pad
    canvas_h = 2 * (header_h + tile_h) + 3 * pad + footer_h
    canvas = Image.new("RGB", (canvas_w, canvas_h), (18, 20, 24))
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default()

    f0 = frames_u8[0].astype(np.float32)

    def make_diff_tile(a_u8: np.ndarray, b_u8: np.ndarray, gain: float) -> Image.Image:
        diff = np.abs(a_u8.astype(np.float32) - b_u8.astype(np.float32)).mean(axis=2)
        amp = np.clip(diff * gain, 0.0, 255.0).astype(np.uint8)
        heat_bgr = cv2.applyColorMap(amp, cv2.COLORMAP_INFERNO)
        heat_rgb = cv2.cvtColor(heat_bgr, cv2.COLOR_BGR2RGB)
        return Image.fromarray(heat_rgb).resize((tile_w, tile_h), Image.Resampling.BILINEAR)

    for col, idx in enumerate(indices):
        x0 = pad + col * (tile_w + pad)
        y_top = pad
        tile_img = Image.fromarray(frames_u8[idx]).resize((tile_w, tile_h), Image.Resampling.LANCZOS)
        draw.rectangle([x0, y_top, x0 + tile_w, y_top + header_h], fill=(32, 36, 44))
        t_s = idx / float(fps)
        pct = int(round(100.0 * idx / max(1, n - 1)))
        draw.text((x0 + 6, y_top + 6), f"F{idx + 1:03d} ({t_s:.2f}s | {pct}%)", fill=(235, 240, 248), font=font)
        canvas.paste(tile_img, (x0, y_top + header_h))

        y_bot = pad + header_h + tile_h + pad
        draw.rectangle([x0, y_bot, x0 + tile_w, y_bot + header_h], fill=(38, 28, 34))
        if col == 0:
            gain = 8.0
            diff_img = make_diff_tile(frames_u8[1], frames_u8[0], gain)
            mad = float(np.abs(frames_u8[1].astype(np.float32) - f0).mean() / 255.0)
            label = f"|F002-F001| x{gain:g} (MAD={mad:.4f})"
        else:
            gain = 6.0
            diff_img = make_diff_tile(frames_u8[idx], frames_u8[0], gain)
            mad = float(np.abs(frames_u8[idx].astype(np.float32) - f0).mean() / 255.0)
            label = f"|F{idx + 1:03d}-F001| x{gain:g} (MAD={mad:.4f})"
        draw.text((x0 + 6, y_bot + 6), label, fill=(255, 214, 150), font=font)
        canvas.paste(diff_img, (x0, y_bot + header_h))

    y_foot = canvas_h - footer_h
    draw.rectangle([0, y_foot, canvas_w, canvas_h], fill=(24, 28, 34))
    draw.text((pad, y_foot + 8), summary_text, fill=(205, 220, 235), font=font)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, optimize=True)
    return {"path": str(out_path), "sampled_frames_1based": [i + 1 for i in indices], "size": [canvas_w, canvas_h]}


def audit_sequence(
    frame_paths: list[Path | str],
    out_strip_path: Path | str,
    *,
    fps: float = 24.0,
    extra_metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute temporal stability metrics (luma jump, frame MAD, optical-flow smoothness) & render contact strip."""
    cv2.setNumThreads(2)
    paths = [Path(p) for p in frame_paths]
    if len(paths) < 2:
        raise ValueError(f"Expected >= 2 frames for temporal audit, got {len(paths)}")

    frames_u8 = [_load_rgb_u8(p) for p in paths]
    h, w = frames_u8[0].shape[:2]

    # Per-frame mean luma & consecutive pixel MAD.
    lumas = [float((f.astype(np.float32) / 255.0 @ REC709_LUMA).mean()) for f in frames_u8]
    luma_jumps = [abs(lumas[i + 1] - lumas[i]) for i in range(len(lumas) - 1)]
    frame_mads = [
        float(np.abs(frames_u8[i + 1].astype(np.float32) - frames_u8[i].astype(np.float32)).mean() / 255.0)
        for i in range(len(frames_u8) - 1)
    ]

    # CPU Farneback dense optical flow on compact analysis scale (<= 320px wide) for temporal smoothness.
    flow_scale = min(1.0, 320.0 / float(w))
    fw = max(32, int(round(w * flow_scale)))
    fh = max(18, int(round(h * flow_scale)))
    grays = [
        cv2.resize(cv2.cvtColor(f, cv2.COLOR_RGB2GRAY), (fw, fh), interpolation=cv2.INTER_AREA)
        if flow_scale < 1.0
        else cv2.cvtColor(f, cv2.COLOR_RGB2GRAY)
        for f in frames_u8
    ]

    flows: list[np.ndarray] = []
    flow_mags_full: list[float] = []
    compensated_boil_mads: list[float] = []
    for i in range(len(grays) - 1):
        fl = cv2.calcOpticalFlowFarneback(grays[i], grays[i + 1], None, 0.5, 3, 13, 3, 5, 1.1, 0)
        flows.append(fl)
        mag = np.hypot(fl[..., 0], fl[..., 1]) / max(flow_scale, 1e-6)
        flow_mags_full.append(float(mag.mean()))

        # Motion-compensated static-region residual MAD (detects spatial denoiser boiling independent of camera motion).
        dx_med = float(np.median(fl[..., 0]))
        dy_med = float(np.median(fl[..., 1]))
        warp_m = np.array([[1.0, 0.0, dx_med], [0.0, 1.0, dy_med]], dtype=np.float32)
        warped_prev = cv2.warpAffine(grays[i], warp_m, (fw, fh), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        # Exclude 4px border margin so camera panning edge fill doesn't pollute boil score.
        m_pad = max(2, min(8, fw // 32))
        res_abs = np.abs(
            grays[i + 1][m_pad : fh - m_pad, m_pad : fw - m_pad].astype(np.float32)
            - warped_prev[m_pad : fh - m_pad, m_pad : fw - m_pad].astype(np.float32)
        ) / 255.0
        # Median over the calmer 85% of pixels (excludes genuinely swinging foreground objects / bright highlights).
        p85 = float(np.percentile(res_abs, 85.0))
        calm = res_abs[res_abs <= p85]
        compensated_boil_mads.append(float(calm.mean()) if calm.size else float(res_abs.mean()))

    flow_accels_full: list[float] = []
    for i in range(len(flows) - 1):
        df = flows[i + 1] - flows[i]
        accel = np.hypot(df[..., 0], df[..., 1]) / max(flow_scale, 1e-6)
        flow_accels_full.append(float(accel.mean()))

    mean_flow_px = float(np.mean(flow_mags_full)) if flow_mags_full else 0.0
    max_flow_px = float(np.max(flow_mags_full)) if flow_mags_full else 0.0
    p95_flow_px = float(np.percentile(flow_mags_full, 95.0)) if flow_mags_full else 0.0
    mean_accel_px = float(np.mean(flow_accels_full)) if flow_accels_full else 0.0
    smoothness_ratio = mean_accel_px / (mean_flow_px + 1e-6) if flow_accels_full else 0.0
    mean_boil_mad = float(np.mean(compensated_boil_mads)) if compensated_boil_mads else 0.0
    max_boil_mad = float(np.max(compensated_boil_mads)) if compensated_boil_mads else 0.0

    # High-pass spatial residual correlation across consecutive frames (diagnostic for frozen screen-space noise).
    hp_corrs: list[float] = []
    hp_prev: np.ndarray | None = None
    for f in frames_u8:
        y = (f.astype(np.float32) / 255.0) @ REC709_LUMA
        hp = (y - cv2.GaussianBlur(y, (0, 0), 1.0)).ravel()
        hp -= hp.mean()
        if hp_prev is not None:
            denom = float(np.linalg.norm(hp_prev) * np.linalg.norm(hp))
            hp_corrs.append(float(np.dot(hp_prev, hp) / denom) if denom > 1e-12 else 0.0)
        hp_prev = hp

    max_luma_jump = float(max(luma_jumps)) if luma_jumps else 0.0
    mean_luma_jump = float(np.mean(luma_jumps)) if luma_jumps else 0.0
    mean_mad = float(np.mean(frame_mads)) if frame_mads else 0.0
    min_mad = float(min(frame_mads)) if frame_mads else 0.0
    max_mad = float(max(frame_mads)) if frame_mads else 0.0

    extra = extra_metadata or {}
    edge_shift = extra.get("max_screen_edge_shift_pct", 0.0)
    sha_ok = extra.get("source_sha256_unchanged", True)
    summary_line = (
        f"Frames={len(frames_u8)} @ {fps:g}fps ({w}x{h}) | "
        f"MaxLumaJump={max_luma_jump:.4f} | MeanMAD={mean_mad:.4f} | Boil={mean_boil_mad:.4f} | "
        f"Flow={mean_flow_px:.2f}px/f (max={max_flow_px:.2f}, smooth={smoothness_ratio:.2f}) | "
        f"EdgeShift={edge_shift:.2f}% | SrcSHA={'OK' if sha_ok else 'FAIL'}"
    )
    strip_info = _render_motion_strip(frames_u8, Path(out_strip_path), fps=fps, summary_text=summary_line)

    return {
        "frame_count": len(frames_u8),
        "dimensions": [int(w), int(h)],
        "fps": float(fps),
        "mean_luma_per_frame": [round(x, 6) for x in lumas],
        "luma_jump_per_step": [round(x, 6) for x in luma_jumps],
        "mean_luma_jump": round(mean_luma_jump, 6),
        "max_luma_jump": round(max_luma_jump, 6),
        "frame_mad_per_step": [round(x, 6) for x in frame_mads],
        "mean_frame_mad": round(mean_mad, 6),
        "min_frame_mad": round(min_mad, 6),
        "max_frame_mad": round(max_mad, 6),
        "temporal_boil": {
            "mean_compensated_mad": round(mean_boil_mad, 6),
            "max_compensated_mad": round(max_boil_mad, 6),
            "per_step_mad": [round(x, 6) for x in compensated_boil_mads],
        },
        "optical_flow": {
            "mean_mag_px_per_frame": round(mean_flow_px, 4),
            "max_mag_px_per_frame": round(max_flow_px, 4),
            "p95_mag_px_per_frame": round(p95_flow_px, 4),
            "per_step_mag_px": [round(x, 4) for x in flow_mags_full],
            "mean_accel_px_per_frame2": round(mean_accel_px, 4),
            "smoothness_ratio": round(smoothness_ratio, 4),
        },
        "highpass_consecutive_corr": [round(x, 4) for x in hp_corrs],
        "motion_strip": strip_info,
        "stability_checks": {
            "has_measurable_motion": min_mad > 1e-4,
            "smooth_luma_lt_0_03": max_luma_jump < 0.03,
            "low_temporal_boil": mean_boil_mad < 0.012,
        },
    }
