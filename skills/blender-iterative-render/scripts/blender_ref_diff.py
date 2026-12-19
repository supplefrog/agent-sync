"""Automated Reference-vs-Render Visual Diff & Gap Locator (Lever 2A).

Computes four complementary, physically grounded diagnostic channels between a
3D render and a reference image (concept art, photograph, or prior lookdev pass),
renders a labeled 2x2 diagnostic heatmap sheet with annotated Top-5 error regions,
and emits a machine-readable JSON report for automated lookdev iteration.

Usage:
    python ref_diff.py --render <render.png> --ref <ref.png> --out <dir>
                       [--tag v3] [--top-k 5]
"""
from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont


FAULT_COLORS_RGB: dict[str, tuple[int, int, int]] = {
    "TOO_DARK": (56, 189, 248),         # cyan-blue
    "TOO_BRIGHT": (248, 113, 113),      # coral-red
    "COLOR_SHIFT": (251, 191, 36),      # amber
    "LOW_MICRODETAIL": (232, 121, 249), # magenta-violet
    "MISSING_SPECULAR": (34, 211, 238), # bright aqua
}


def _load_font(size: int, bold: bool = False, mono: bool = False) -> ImageFont.ImageFont:
    candidates: list[str] = []
    if mono:
        candidates += [
            r"C:\Windows\Fonts\consolab.ttf" if bold else r"C:\Windows\Fonts\consola.ttf",
            r"C:\Windows\Fonts\lucon.ttf",
        ]
    elif bold:
        candidates += [
            r"C:\Windows\Fonts\segoeuib.ttf",
            r"C:\Windows\Fonts\arialbd.ttf",
            r"C:\Windows\Fonts\calibrib.ttf",
        ]
    else:
        candidates += [
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\arial.ttf",
            r"C:\Windows\Fonts\calibri.ttf",
        ]
    for fp in candidates:
        if Path(fp).is_file():
            try:
                return ImageFont.truetype(fp, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def _srgb_to_linear(rgb: np.ndarray) -> np.ndarray:
    return np.where(rgb <= 0.04045, rgb / 12.92, np.power(np.maximum(rgb + 0.055, 0.0) / 1.055, 2.4))


def _rec709_luma(rgb: np.ndarray) -> np.ndarray:
    return (0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]).astype(np.float32)


def _load_aligned_pair(render_path: Path, ref_path: Path) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    ren_bgr = cv2.imread(str(render_path), cv2.IMREAD_COLOR)
    if ren_bgr is None:
        raise FileNotFoundError(f"Unable to read render image: {render_path}")
    ref_bgr = cv2.imread(str(ref_path), cv2.IMREAD_COLOR)
    if ref_bgr is None:
        raise FileNotFoundError(f"Unable to read reference image: {ref_path}")

    rh, rw = ren_bgr.shape[:2]
    fh, fw = ref_bgr.shape[:2]
    if (fh, fw) != (rh, rw):
        interp = cv2.INTER_AREA if (fw > rw or fh > rh) else cv2.INTER_LANCZOS4
        ref_bgr = cv2.resize(ref_bgr, (rw, rh), interpolation=interp)

    ren_rgb = cv2.cvtColor(ren_bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    ref_rgb = cv2.cvtColor(ref_bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    meta = {
        "render_path": str(render_path),
        "ref_path": str(ref_path),
        "aligned_resolution": [int(rw), int(rh)],
        "ref_native_resolution": [int(fw), int(fh)],
    }
    return ren_rgb, ref_rgb, meta


def _compute_ssim_approx(y_ren: np.ndarray, y_ref: np.ndarray) -> tuple[float, float]:
    """Compute standard luminance SSIM (Wang et al.) and 3-scale MS-SSIM approximation."""
    def _single_scale(a: np.ndarray, b: np.ndarray) -> float:
        c1 = 0.01 ** 2
        c2 = 0.03 ** 2
        mu1 = cv2.GaussianBlur(a, (11, 11), 1.5)
        mu2 = cv2.GaussianBlur(b, (11, 11), 1.5)
        mu1_sq, mu2_sq, mu12 = mu1 * mu1, mu2 * mu2, mu1 * mu2
        s1_sq = np.maximum(cv2.GaussianBlur(a * a, (11, 11), 1.5) - mu1_sq, 0.0)
        s2_sq = np.maximum(cv2.GaussianBlur(b * b, (11, 11), 1.5) - mu2_sq, 0.0)
        s12 = cv2.GaussianBlur(a * b, (11, 11), 1.5) - mu12
        num = (2.0 * mu12 + c1) * (2.0 * s12 + c2)
        den = (mu1_sq + mu2_sq + c1) * (s1_sq + s2_sq + c2)
        return float(np.mean(num / np.maximum(den, 1e-8)))

    s0 = _single_scale(y_ren, y_ref)
    h, w = y_ren.shape
    s1 = _single_scale(
        cv2.resize(y_ren, (w // 2, h // 2), interpolation=cv2.INTER_AREA),
        cv2.resize(y_ref, (w // 2, h // 2), interpolation=cv2.INTER_AREA),
    )
    s2 = _single_scale(
        cv2.resize(y_ren, (w // 4, h // 4), interpolation=cv2.INTER_AREA),
        cv2.resize(y_ref, (w // 4, h // 4), interpolation=cv2.INTER_AREA),
    )
    ms = 0.45 * s0 + 0.35 * s1 + 0.20 * s2
    return s0, ms


def _compute_hf_energy(y: np.ndarray, scale_ref: float) -> np.ndarray:
    """Multi-scale local RMS Laplacian + directional gradient energy (shift-tolerant)."""
    sigma_win = max(8.0, 16.0 * scale_ref)
    l1 = cv2.Laplacian(y, cv2.CV_32F, ksize=3)
    y2 = cv2.GaussianBlur(y, (0, 0), 1.2 * scale_ref)
    l2 = cv2.Laplacian(y2, cv2.CV_32F, ksize=3)
    y3 = cv2.GaussianBlur(y, (0, 0), 2.5 * scale_ref)
    l3 = cv2.Laplacian(y3, cv2.CV_32F, ksize=3)
    # Include directional gradient energy so corrugated/slatted textures (shutters, ribs) register strongly
    gx = cv2.Sobel(y, cv2.CV_32F, 1, 0, ksize=3) * 0.25
    gy = cv2.Sobel(y, cv2.CV_32F, 0, 1, ksize=3) * 0.25
    g2 = gx * gx + gy * gy

    e_sq = (
        0.42 * cv2.GaussianBlur(l1 * l1, (0, 0), sigma_win)
        + 0.28 * cv2.GaussianBlur(l2 * l2, (0, 0), sigma_win)
        + 0.12 * cv2.GaussianBlur(l3 * l3, (0, 0), sigma_win)
        + 0.18 * cv2.GaussianBlur(g2, (0, 0), sigma_win)
    )
    return np.sqrt(np.maximum(e_sq, 0.0) + 1e-8).astype(np.float32)


def _compute_specular_response(y: np.ndarray, scale_ref: float) -> tuple[np.ndarray, np.ndarray]:
    """Detect localized surface/wet specular highlights while suppressing bright sky peeking through silhouettes.

    Uses a wide quarter-res median background filter: sky peeking through trusses/fences has
    high local median (>0.50) and low contrast above median, whereas wet puddle streaks and
    metallic/practical specular glints sit sharply above a darker surrounding surface median.
    """
    h, w = y.shape
    qw, qh = max(16, w // 4), max(16, h // 4)
    y_q = cv2.resize(y, (qw, qh), interpolation=cv2.INTER_AREA)
    # Odd kernel ~31 at 480x270 (~124px at 1080p) captures true regional surface tone, ignoring thin bars/streaks
    k_med = max(15, int(round(31 * scale_ref)) | 1)
    med_q = cv2.medianBlur(np.clip(np.rint(y_q * 255.0), 0, 255).astype(np.uint8), k_med).astype(np.float32) / 255.0
    bg_med = cv2.resize(med_q, (w, h), interpolation=cv2.INTER_LINEAR)
    bg_med = cv2.GaussianBlur(bg_med, (0, 0), max(4.0, 8.0 * scale_ref))

    bg_local = cv2.GaussianBlur(y, (0, 0), max(10.0, 26.0 * scale_ref))

    # Suppress sky regions where surrounding regional median luminance is already sky-bright
    surface_mask = np.clip((0.56 - bg_med) / 0.16, 0.0, 1.0)
    # Localized wet/metallic highlight: bright pixel jumping sharply above both regional median & local avg
    delta_med = np.clip((y - bg_med - 0.10) / 0.34, 0.0, 1.0)
    delta_loc = np.clip((y - bg_local - 0.05) / 0.28, 0.0, 1.0)
    luma_gate = np.clip((y - 0.44) / 0.44, 0.0, 1.0)
    loc_glint = luma_gate * np.maximum(delta_loc, 0.85 * delta_med)
    # Strong high-luma specular hotspots on non-sky surfaces (e.g. wet reflection streaks / bulb glints)
    peak_spec = np.clip((y - 0.72) / 0.28, 0.0, 1.0) * np.clip((y - bg_med - 0.06) / 0.22, 0.0, 1.0)

    spec_raw = (np.maximum(loc_glint, peak_spec) * surface_mask).astype(np.float32)
    spec_density = cv2.GaussianBlur(spec_raw, (0, 0), max(8.0, 20.0 * scale_ref)).astype(np.float32)
    return spec_raw, spec_density


def _interp_colormap(vals: np.ndarray, stops: list[tuple[float, tuple[int, int, int]]]) -> np.ndarray:
    """Piecewise-linear RGB colormap interpolation for values in [0, 1]."""
    v = np.clip(vals, 0.0, 1.0).astype(np.float32)
    out = np.zeros((*v.shape, 3), dtype=np.float32)
    for idx in range(len(stops) - 1):
        x0, c0 = stops[idx]
        x1, c1 = stops[idx + 1]
        if idx == len(stops) - 2:
            mask = (v >= x0) & (v <= x1)
        else:
            mask = (v >= x0) & (v < x1)
        if not np.any(mask):
            continue
        t = (v[mask] - x0) / max(x1 - x0, 1e-6)
        for c in range(3):
            out[..., c][mask] = c0[c] * (1.0 - t) + c1[c] * t
    return np.clip(np.rint(out), 0, 255).astype(np.uint8)


def _render_luma_heatmap(luma_delta: np.ndarray) -> np.ndarray:
    # Map [-0.45, +0.45] -> [0, 1] with neutral soft light-gray at 0.5
    t = np.clip((luma_delta / 0.45) * 0.5 + 0.5, 0.0, 1.0)
    stops = [
        (0.00, (12, 44, 132)),    # deep blue (render much too dark)
        (0.25, (56, 139, 245)),   # sky blue (render darker)
        (0.50, (230, 234, 240)),  # neutral match
        (0.75, (245, 118, 92)),   # coral (render brighter)
        (1.00, (165, 15, 21)),    # deep crimson (render much too bright)
    ]
    return _interp_colormap(t, stops)


def _render_chroma_heatmap(de_ab: np.ndarray, warm_shift: np.ndarray) -> np.ndarray:
    # Magnitude from CIELAB chroma error, signed direction from warm(+) vs cool(-)
    mag = np.clip(de_ab / 28.0, 0.0, 1.0)
    sgn = np.tanh(warm_shift * 3.0)  # [-1, +1]
    signed = 0.5 + 0.5 * mag * sgn
    base = _interp_colormap(
        signed,
        [
            (0.00, (14, 116, 214)),   # cool/blue shift
            (0.28, (56, 189, 248)),   # mild cool shift
            (0.50, (26, 30, 40)),     # neutral match
            (0.72, (251, 176, 59)),   # mild warm shift
            (1.00, (234, 67, 36)),    # strong warm/red shift
        ],
    ).astype(np.float32)
    # If chroma error is large with near-zero warm/cool bias (green/magenta shift), lift with magenta
    ortho = np.clip(mag * (1.0 - np.abs(sgn)), 0.0, 1.0)[..., None]
    magenta = np.array([217.0, 70.0, 239.0], dtype=np.float32)
    blended = base * (1.0 - 0.75 * ortho) + magenta * (0.75 * ortho)
    return np.clip(np.rint(blended), 0, 255).astype(np.uint8)


def _render_hf_heatmap(hf_log_ratio: np.ndarray, tex_weight: np.ndarray) -> np.ndarray:
    # Negative = render blurry/low detail (hot magenta/red); Positive = render sharper (teal)
    signed = np.clip(0.5 + 0.5 * np.clip((hf_log_ratio * tex_weight) / 1.35, -1.0, 1.0), 0.0, 1.0)
    stops = [
        (0.00, (244, 63, 94)),    # hot crimson-pink (severe blur/micro-detail loss)
        (0.22, (192, 68, 224)),   # violet-magenta (soft/smeared detail)
        (0.50, (26, 30, 40)),     # matched detail or flat area
        (0.78, (20, 150, 150)),   # sharper than ref
        (1.00, (52, 211, 153)),   # much higher micro-frequency
    ]
    return _interp_colormap(signed, stops)


def _render_specular_heatmap(spec_delta: np.ndarray) -> np.ndarray:
    # Negative = missing specular (cyan-blue); Positive = excess glare (gold-orange)
    signed = np.clip(0.5 + 0.5 * np.clip(spec_delta / 0.16, -1.0, 1.0), 0.0, 1.0)
    stops = [
        (0.00, (14, 165, 233)),   # electric cyan-blue (missing wet specular)
        (0.25, (37, 99, 235)),    # deep cobalt (weaker highlights)
        (0.50, (24, 28, 38)),     # matched specular density
        (0.75, (234, 138, 24)),   # excess warm specular
        (1.00, (254, 240, 138)),  # blown-out highlight overshoot
    ]
    return _interp_colormap(signed, stops)


def _box_iou(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    iw, ih = max(0, ix1 - ix0), max(0, iy1 - iy0)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    area_a = max(1, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / float(area_a + area_b - inter)


def _integral_box_means(field: np.ndarray, bw: int, bh: int, stride_x: int, stride_y: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compute box mean scores on a regular grid using OpenCV integral image."""
    h, w = field.shape
    ii = cv2.integral(field.astype(np.float64))
    xs = np.arange(0, max(1, w - bw + 1), stride_x, dtype=np.int32)
    ys = np.arange(0, max(1, h - bh + 1), stride_y, dtype=np.int32)
    if xs[-1] != w - bw:
        xs = np.append(xs, max(0, w - bw))
    if ys[-1] != h - bh:
        ys = np.append(ys, max(0, h - bh))
    yy, xx = np.meshgrid(ys, xs, indexing="ij")
    s = ii[yy + bh, xx + bw] - ii[yy, xx + bw] - ii[yy + bh, xx] + ii[yy, xx]
    means = s / float(bw * bh)
    return xs, ys, means


def _find_top_gap_regions(
    fault_maps: dict[str, np.ndarray],
    raw_fields: dict[str, np.ndarray],
    top_k: int = 5,
) -> list[dict[str, Any]]:
    """Find Top-K non-overlapping high-error ROI bounding boxes with dominant fault tags."""
    sample_map = next(iter(fault_maps.values()))
    h, w = sample_map.shape

    # Composite severity field across all 5 normalized fault maps
    weights = {
        "TOO_DARK": 1.00,
        "TOO_BRIGHT": 1.00,
        "COLOR_SHIFT": 0.95,
        "LOW_MICRODETAIL": 1.25,
        "MISSING_SPECULAR": 1.25,
    }
    fault_names = list(weights.keys())
    stack = np.stack([fault_maps[k] * weights[k] for k in fault_names], axis=0)
    composite = np.maximum(np.max(stack, axis=0), 0.55 * np.mean(stack, axis=0)).astype(np.float32)

    # Scan 3 realistic lookdev ROI sizes (~15%..23% of frame)
    box_specs = [
        (int(round(w * 0.15)), int(round(h * 0.22))),
        (int(round(w * 0.20)), int(round(h * 0.25))),
        (int(round(w * 0.24)), int(round(h * 0.19))),
    ]
    stride_x = max(8, w // 48)
    stride_y = max(8, h // 32)

    # Collect top candidate windows per fault channel AND composite map
    candidates: list[dict[str, Any]] = []
    for bw, bh in box_specs:
        # Precompute box means for all fault channels at this scale
        ch_means: dict[str, np.ndarray] = {}
        xs = ys = None
        for fk in fault_names:
            xs, ys, ch_means[fk] = _integral_box_means(fault_maps[fk], bw, bh, stride_x, stride_y)
        _, _, comp_means = _integral_box_means(composite, bw, bh, stride_x, stride_y)

        # Pull top-8 peaks from composite and top-5 peaks from each fault channel
        peak_coords: set[tuple[int, int]] = set()
        flat_c = np.argsort(comp_means.ravel())[::-1][:10]
        for idx in flat_c:
            iy, ix = divmod(int(idx), comp_means.shape[1])
            peak_coords.add((iy, ix))
        for fk in fault_names:
            flat_f = np.argsort(ch_means[fk].ravel())[::-1][:6]
            for idx in flat_f:
                iy, ix = divmod(int(idx), ch_means[fk].shape[1])
                peak_coords.add((iy, ix))

        for iy, ix in peak_coords:
            x0, y0 = int(xs[ix]), int(ys[iy])
            x1, y1 = min(w, x0 + bw), min(h, y0 + bh)
            scores = {fk: float(ch_means[fk][iy, ix]) for fk in fault_names}
            weighted_scores = {fk: scores[fk] * weights[fk] for fk in fault_names}
            dom = max(weighted_scores, key=lambda k: weighted_scores[k])
            comp_val = float(comp_means[iy, ix])
            # Combined ranking score balances peak single-fault severity and composite intensity
            rank_score = 0.60 * weighted_scores[dom] + 0.40 * comp_val
            candidates.append(
                {
                    "bbox": (x0, y0, x1, y1),
                    "dominant_fault": dom,
                    "rank_score": rank_score,
                    "composite_score": comp_val,
                    "fault_scores": scores,
                }
            )

    candidates.sort(key=lambda c: c["rank_score"], reverse=True)

    # Greedy selection with IoU NMS + gentle fault-type diversity so all genuine fault modes surface
    selected: list[dict[str, Any]] = []
    fault_counts: dict[str, int] = {}
    remaining = list(candidates)
    while len(selected) < top_k and remaining:
        best_idx = -1
        best_adj = -1.0
        for idx, cand in enumerate(remaining):
            if any(_box_iou(cand["bbox"], s["bbox"]) > 0.03 for s in selected):
                continue
            dom = cand["dominant_fault"]
            # Mild diversity decay (0.78^count) prevents duplicate boxes on one fault while staying severity-led
            adj = cand["rank_score"] * (0.78 ** fault_counts.get(dom, 0))
            if adj > best_adj:
                best_adj = adj
                best_idx = idx
        if best_idx < 0:
            break
        chosen = remaining.pop(best_idx)
        dom = chosen["dominant_fault"]
        fault_counts[dom] = fault_counts.get(dom, 0) + 1
        selected.append(chosen)

    # Sort final top-K strictly by true composite+dominant severity descending
    selected.sort(key=lambda c: c["rank_score"], reverse=True)

    results: list[dict[str, Any]] = []
    for rank, item in enumerate(selected, start=1):
        x0, y0, x1, y1 = item["bbox"]
        sl = (slice(y0, y1), slice(x0, x1))
        er_mean = float(np.mean(raw_fields["hf_ren"][sl]))
        ef_mean = float(np.mean(raw_fields["hf_ref"][sl]))
        results.append(
            {
                "rank": rank,
                "bbox": [int(x0), int(y0), int(x1), int(y1)],
                "bbox_norm": [
                    round(x0 / w, 4),
                    round(y0 / h, 4),
                    round(x1 / w, 4),
                    round(y1 / h, 4),
                ],
                "dominant_fault": item["dominant_fault"],
                "severity_score": round(float(item["rank_score"]), 4),
                "fault_scores": {k: round(float(v), 4) for k, v in item["fault_scores"].items()},
                "region_metrics": {
                    "mean_signed_luma_delta": round(float(np.mean(raw_fields["luma_delta"][sl])), 4),
                    "mean_delta_e": round(float(np.mean(raw_fields["delta_e"][sl])), 2),
                    "mean_delta_e_chroma": round(float(np.mean(raw_fields["delta_e_ab"][sl])), 2),
                    "mean_warm_shift": round(float(np.mean(raw_fields["warm_shift"][sl])), 4),
                    "hf_detail_ratio": round(er_mean / max(ef_mean, 1e-6), 4),
                    "mean_specular_delta": round(float(np.mean(raw_fields["spec_delta"][sl])), 4),
                },
            }
        )
    return results


def _draw_colorbar(
    draw: ImageDraw.ImageDraw,
    canvas: Image.Image,
    x: int,
    y: int,
    w: int,
    h: int,
    stops: list[tuple[float, tuple[int, int, int]]],
    left_lbl: str,
    mid_lbl: str,
    right_lbl: str,
    font: ImageFont.ImageFont,
) -> None:
    grad = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
    bar_rgb = _interp_colormap(np.repeat(grad, h, axis=0), stops)
    canvas.paste(Image.fromarray(bar_rgb), (x, y))
    draw.rectangle([x, y, x + w - 1, y + h - 1], outline=(90, 100, 118), width=1)
    ty = y + h + 2
    draw.text((x, ty), left_lbl, fill=(195, 205, 220), font=font)
    mb = draw.textbbox((0, 0), mid_lbl, font=font)
    draw.text((x + (w - (mb[2] - mb[0])) // 2, ty), mid_lbl, fill=(195, 205, 220), font=font)
    rb = draw.textbbox((0, 0), right_lbl, font=font)
    draw.text((x + w - (rb[2] - rb[0]), ty), right_lbl, fill=(195, 205, 220), font=font)


def _compose_diff_sheet(
    ren_rgb: np.ndarray,
    ref_rgb: np.ndarray,
    heatmaps: dict[str, np.ndarray],
    top_regions: list[dict[str, Any]],
    scores: dict[str, Any],
    meta: dict[str, Any],
    out_path: Path,
) -> None:
    """Compose a razor-clean visual diagnostic sheet: Top strip (Ref + Annotated Render) + 2x2 Heatmap Grid."""
    src_h, src_w = ren_rgb.shape[:2]
    aspect = src_w / float(src_h)

    pad = 18
    panel_w = 880
    panel_h = int(round(panel_w / aspect))  # 495 for 16:9
    hdr_h = 84
    panel_title_h = 34
    cbar_block_h = 34

    top_tile_w = panel_w
    top_tile_h = int(round(panel_h * 0.72))  # compact top strip for Ref + Annotated Render

    canvas_w = pad * 3 + panel_w * 2
    canvas_h = (
        hdr_h
        + pad
        + panel_title_h + top_tile_h
        + pad
        + (panel_title_h + panel_h + cbar_block_h + pad) * 2
    )

    canvas = Image.new("RGB", (canvas_w, canvas_h), (14, 17, 23))
    draw = ImageDraw.Draw(canvas)

    f_title = _load_font(24, bold=True)
    f_sub = _load_font(15, bold=False, mono=True)
    f_panel = _load_font(17, bold=True)
    f_small = _load_font(13, bold=False)
    f_badge = _load_font(14, bold=True)

    # Header bar
    draw.rectangle([0, 0, canvas_w, hdr_h], fill=(22, 27, 36))
    draw.line([0, hdr_h - 1, canvas_w, hdr_h - 1], fill=(52, 62, 80), width=1)
    ren_name = Path(meta["render_path"]).parent.name + "/" + Path(meta["render_path"]).name
    ref_name = Path(meta["ref_path"]).name
    draw.text(
        (pad, 14),
        f"REF-DIFF DIAGNOSTIC SHEET  |  Render: {ren_name}  vs  Ref: {ref_name}  ({src_w}x{src_h})",
        fill=(240, 244, 250),
        font=f_title,
    )
    metrics_line = (
        f"MAE Luma: {scores['mae_luma']:.4f}   |   "
        f"Mean Delta-E: {scores['mean_delta_e']:.2f} (Chroma {scores['mean_delta_e_chroma']:.2f})   |   "
        f"HF Detail Ratio: {scores['hf_detail_ratio']:.3f}   |   "
        f"Specular Ratio: {scores['specular_coverage_ratio']:.3f}   |   "
        f"SSIM: {scores['ssim_approx']:.4f} (MS {scores['ms_ssim_approx']:.4f})"
    )
    draw.text((pad, 50), metrics_line, fill=(147, 197, 253), font=f_sub)

    # --- Top Strip: Reference (Left) + Render with Top-5 Actionable Gap BBoxes (Right) ---
    y_top = hdr_h + pad
    ref_u8 = np.clip(np.rint(ref_rgb * 255.0), 0, 255).astype(np.uint8)
    ren_u8 = np.clip(np.rint(ren_rgb * 255.0), 0, 255).astype(np.uint8)
    ref_tile = Image.fromarray(ref_u8).resize((top_tile_w, top_tile_h), Image.Resampling.LANCZOS)
    ren_tile = Image.fromarray(ren_u8).resize((top_tile_w, top_tile_h), Image.Resampling.LANCZOS)

    x_left = pad
    x_right = pad * 2 + panel_w

    draw.text((x_left, y_top + 6), "REFERENCE TARGET (Aligned)", fill=(220, 228, 240), font=f_panel)
    canvas.paste(ref_tile, (x_left, y_top + panel_title_h))
    draw.rectangle([x_left, y_top + panel_title_h, x_left + top_tile_w - 1, y_top + panel_title_h + top_tile_h - 1], outline=(62, 74, 94), width=1)

    draw.text((x_right, y_top + 6), "RENDER + TOP-5 RANKED ACTIONABLE GAP REGIONS", fill=(250, 232, 160), font=f_panel)
    canvas.paste(ren_tile, (x_right, y_top + panel_title_h))
    draw.rectangle([x_right, y_top + panel_title_h, x_right + top_tile_w - 1, y_top + panel_title_h + top_tile_h - 1], outline=(62, 74, 94), width=1)

    sx_top = top_tile_w / float(src_w)
    sy_top = top_tile_h / float(src_h)
    for reg in top_regions:
        x0, y0, x1, y1 = reg["bbox"]
        col = FAULT_COLORS_RGB.get(reg["dominant_fault"], (255, 255, 255))
        bx0 = x_right + int(round(x0 * sx_top))
        by0 = y_top + panel_title_h + int(round(y0 * sy_top))
        bx1 = x_right + int(round(x1 * sx_top))
        by1 = y_top + panel_title_h + int(round(y1 * sy_top))
        draw.rectangle([bx0 - 1, by0 - 1, bx1 + 1, by1 + 1], outline=(10, 12, 16), width=5)
        draw.rectangle([bx0, by0, bx1, by1], outline=col, width=3)
        tag = f"#{reg['rank']} {reg['dominant_fault']} ({reg['severity_score']:.2f})"
        tb = draw.textbbox((0, 0), tag, font=f_badge)
        tw, th = tb[2] - tb[0] + 10, tb[3] - tb[1] + 6
        ly = by0 - th - 2 if by0 - th - 2 >= y_top + panel_title_h else by0 + 2
        lx = max(x_right + 2, min(bx0, x_right + top_tile_w - tw - 4))
        draw.rectangle([lx, ly, lx + tw, ly + th], fill=(12, 15, 22), outline=col, width=1)
        draw.text((lx + 5, ly + 2), tag, fill=col, font=f_badge)

    # --- 2x2 Diagnostic Heatmap Grid ---
    grid_y0 = y_top + panel_title_h + top_tile_h + pad
    panels = [
        (
            "1. LUMINANCE ERROR MAP  (Signed sRGB Luma Delta)",
            heatmaps["luma"],
            [(0.0, (12, 44, 132)), (0.25, (56, 139, 245)), (0.5, (230, 234, 240)), (0.75, (245, 118, 92)), (1.0, (165, 15, 21))],
            "-0.45 Render Too Dark",
            "0.00 Match",
            "+0.45 Render Too Bright",
        ),
        (
            "2. COLOR / WARM-COOL CHROMINANCE MAP  (CIELAB Delta-E + Temp Shift)",
            heatmaps["chroma"],
            [(0.0, (14, 116, 214)), (0.28, (56, 189, 248)), (0.5, (26, 30, 40)), (0.72, (251, 176, 59)), (1.0, (234, 67, 36))],
            "Cooler / Blue Shift",
            "Delta-E_ab = 0",
            "Warmer / Red-Amber Shift",
        ),
        (
            "3. HIGH-FREQUENCY MICRO-DETAIL GAP  (Multi-Scale Laplacian Ratio)",
            heatmaps["hf"],
            [(0.0, (244, 63, 94)), (0.22, (192, 68, 224)), (0.5, (26, 30, 40)), (0.78, (20, 150, 150)), (1.0, (52, 211, 153))],
            "Blurry / Low Micro-Detail",
            "1.0x Match",
            "Sharper Than Ref",
        ),
        (
            "4. SPECULAR / WET-HIGHLIGHT GAP  (Localized Non-Sky Highlight Density)",
            heatmaps["specular"],
            [(0.0, (14, 165, 233)), (0.25, (37, 99, 235)), (0.5, (24, 28, 38)), (0.75, (234, 138, 24)), (1.0, (254, 240, 138))],
            "Missing Wet Specular",
            "Matched Density",
            "Excess / Glare Overshoot",
        ),
    ]

    sx_p = panel_w / float(src_w)
    sy_p = panel_h / float(src_h)
    for idx, (title, hmap, stops, l_lbl, m_lbl, r_lbl) in enumerate(panels):
        row, col_i = divmod(idx, 2)
        px = pad + col_i * (panel_w + pad)
        py = grid_y0 + row * (panel_title_h + panel_h + cbar_block_h + pad)

        draw.text((px, py + 6), title, fill=(230, 236, 245), font=f_panel)
        img_y = py + panel_title_h
        im_p = Image.fromarray(hmap).resize((panel_w, panel_h), Image.Resampling.LANCZOS)
        canvas.paste(im_p, (px, img_y))
        draw.rectangle([px, img_y, px + panel_w - 1, img_y + panel_h - 1], outline=(62, 74, 94), width=1)

        # Draw crisp subtle numbered outlines of Top-5 bboxes on each diagnostic channel for cross-reference
        for reg in top_regions:
            x0, y0, x1, y1 = reg["bbox"]
            c_rgb = FAULT_COLORS_RGB.get(reg["dominant_fault"], (255, 255, 255))
            bx0 = px + int(round(x0 * sx_p))
            by0 = img_y + int(round(y0 * sy_p))
            bx1 = px + int(round(x1 * sx_p))
            by1 = img_y + int(round(y1 * sy_p))
            draw.rectangle([bx0, by0, bx1, by1], outline=c_rgb, width=2)
            num = f"#{reg['rank']}"
            nb = draw.textbbox((0, 0), num, font=f_small)
            nw, nh = nb[2] - nb[0] + 6, nb[3] - nb[1] + 4
            draw.rectangle([bx0, by0, bx0 + nw, by0 + nh], fill=(12, 15, 22), outline=c_rgb, width=1)
            draw.text((bx0 + 3, by0 + 1), num, fill=c_rgb, font=f_small)

        _draw_colorbar(draw, canvas, px, img_y + panel_h + 6, panel_w, 12, stops, l_lbl, m_lbl, r_lbl, f_small)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(str(out_path), format="PNG", compress_level=6)


def _compute_radiometry_audit(
    ren_rgb: np.ndarray,
    ref_rgb: np.ndarray,
    y_ren: np.ndarray,
    y_ref: np.ndarray,
    hf_ren: np.ndarray,
    hf_ref: np.ndarray,
) -> dict[str, Any]:
    """Scene-agnostic tonal, shadow color-temp, clipped sun-disc, and mirror-puddle radiometry audit."""
    h, w = y_ren.shape

    def _band_br(rgb: np.ndarray, luma: np.ndarray) -> dict[str, float]:
        p25, p75, p92 = np.percentile(luma, [25.0, 75.0, 92.0])
        sh = luma <= max(p25, 1e-4)
        mid = (luma > p25) & (luma <= p75)
        hi = luma >= p92
        def _ratio(mask: np.ndarray) -> float:
            if not np.any(mask):
                return 1.0
            return round(float(rgb[..., 2][mask].mean() / max(float(rgb[..., 0][mask].mean()), 1e-4)), 4)
        return {"shadow_br": _ratio(sh), "midtone_br": _ratio(mid), "highlight_br": _ratio(hi)}

    br_ren = _band_br(ren_rgb, y_ren)
    br_ref = _band_br(ref_rgb, y_ref)
    sh_br_ratio = br_ren["shadow_br"] / max(br_ref["shadow_br"], 1e-4)
    sh_br_delta = br_ren["shadow_br"] - br_ref["shadow_br"]

    p_ren = [round(float(v), 4) for v in np.percentile(y_ren, [5, 25, 50, 75, 95])]
    p_ref = [round(float(v), 4) for v in np.percentile(y_ref, [5, 25, 50, 75, 95])]

    # Hard clipped circular sun-disc detector in upper 62% of frame (pasted white disc vs soft Mie scatter)
    def _clipped_sky_disc_score(y: np.ndarray) -> dict[str, Any]:
        top = y[: int(0.62 * h), :]
        hot = (top > 0.965).astype(np.uint8)
        n_lbl, labels, stats, _ = cv2.connectedComponentsWithStats(hot, connectivity=8)
        best_score = 0.0
        best_area_pct = 0.0
        for idx in range(1, n_lbl):
            area = int(stats[idx, cv2.CC_STAT_AREA])
            area_pct = 100.0 * area / max(top.size, 1)
            if area < 18 or area_pct > 2.5:
                continue
            bw = max(1, int(stats[idx, cv2.CC_STAT_WIDTH]))
            bh = max(1, int(stats[idx, cv2.CC_STAT_HEIGHT]))
            aspect = min(bw, bh) / max(bw, bh)
            fill = area / float(bw * bh)
            if aspect < 0.65 or fill < 0.58:
                continue
            # Measure steep step dropoff immediately outside the blob perimeter (hard pasted disc vs smooth glow)
            comp = (labels == idx).astype(np.uint8)
            k3 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
            k9 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (19, 19))
            ring_in = (cv2.dilate(comp, k3) - comp) > 0
            ring_out = (cv2.dilate(comp, k9) - cv2.dilate(comp, k3)) > 0
            if np.any(ring_in) and np.any(ring_out):
                drop = float(top[comp > 0].mean() - top[ring_in].mean())
                if drop > best_score:
                    best_score = drop
                    best_area_pct = area_pct
        return {"sharp_disc_dropoff": round(best_score, 4), "disc_area_pct": round(best_area_pct, 4)}

    disc_ren = _clipped_sky_disc_score(y_ren)
    disc_ref = _clipped_sky_disc_score(y_ref)

    # Smooth flat mirror-blob puddle detector on lower 38% ground zone (cartoon mercury blobs vs grainy damp sheen)
    def _mirror_puddle_stats(y: np.ndarray) -> dict[str, float]:
        fy0 = int(0.62 * h)
        g_y = y[fy0:, :]
        gx = cv2.Sobel(g_y, cv2.CV_32F, 1, 0, ksize=3) * 0.25
        gy = cv2.Sobel(g_y, cv2.CV_32F, 0, 1, ksize=3) * 0.25
        g_grad = cv2.GaussianBlur(np.hypot(gx, gy), (5, 5), 1.0)
        thr_y = max(float(np.percentile(g_y, 84.0)), 0.42)
        smooth_bright = ((g_y >= thr_y) & (g_grad <= 0.022)).astype(np.uint8)
        n_lbl, _lbls, stats, _ = cv2.connectedComponentsWithStats(smooth_bright, connectivity=8)
        areas = [int(stats[i, cv2.CC_STAT_AREA]) for i in range(1, n_lbl) if int(stats[i, cv2.CC_STAT_AREA]) >= 40]
        total_pct = 100.0 * sum(areas) / max(g_y.size, 1)
        largest_pct = 100.0 * (max(areas) if areas else 0) / max(g_y.size, 1)
        return {"smooth_mirror_ground_pct": round(total_pct, 3), "largest_mirror_blob_pct": round(largest_pct, 3)}

    pud_ren = _mirror_puddle_stats(y_ren)
    pud_ref = _mirror_puddle_stats(y_ref)

    findings: list[str] = []
    if sh_br_ratio > 1.22 or sh_br_delta > 0.15:
        findings.append(
            f"COLD_SHADOWS: render shadow B/R={br_ren['shadow_br']:.3f} vs ref {br_ref['shadow_br']:.3f} "
            f"({sh_br_ratio:.2f}x) — remove cold blue fill lights/world tint or warm atmospheric bounce."
        )
    elif sh_br_ratio < 0.78 or sh_br_delta < -0.15:
        findings.append(
            f"WARM_SHADOWS: render shadow B/R={br_ren['shadow_br']:.3f} vs ref {br_ref['shadow_br']:.3f} "
            f"({sh_br_ratio:.2f}x) — shadows are overly warm/orange relative to reference."
        )
    if p_ren[0] < p_ref[0] * 0.60 and (p_ref[0] - p_ren[0]) > 0.02:
        findings.append(
            f"CRUSHED_BLACKS: render p05 luma={p_ren[0]:.3f} vs ref {p_ref[0]:.3f} — lift sky-dome ambient fill or atmospheric bounce."
        )
    if disc_ren["sharp_disc_dropoff"] > max(0.08, disc_ref["sharp_disc_dropoff"] * 2.0) or (
        disc_ren["sharp_disc_dropoff"] > 0.14 and disc_ren["disc_area_pct"] > max(0.03, disc_ref["disc_area_pct"] * 2.5)
    ):
        findings.append(
            f"CLIPPED_SUN_DISC: sharp clipped sky blob (area={disc_ren['disc_area_pct']:.3f}% vs ref {disc_ref['disc_area_pct']:.3f}%, dropoff={disc_ren['sharp_disc_dropoff']:.3f}) "
            "— replace pasted constant sun disc with physical HDRI/Nishita Mie glow."
        )
    if pud_ren["largest_mirror_blob_pct"] > max(0.45, pud_ref["largest_mirror_blob_pct"] * 2.2):
        findings.append(
            f"MERCURY_PUDDLE_BLOBS: smooth ground mirror blob={pud_ren['largest_mirror_blob_pct']:.2f}% vs ref {pud_ref['largest_mirror_blob_pct']:.2f}% "
            "— break hard mirror pools into continuous grainy damp roughness (0.15-0.42)."
        )

    return {
        "color_temp_render": br_ren,
        "color_temp_ref": br_ref,
        "shadow_br_ratio": round(sh_br_ratio, 4),
        "shadow_br_delta": round(sh_br_delta, 4),
        "luma_percentiles_p05_p25_p50_p75_p95_render": p_ren,
        "luma_percentiles_p05_p25_p50_p75_p95_ref": p_ref,
        "sky_disc_render": disc_ren,
        "sky_disc_ref": disc_ref,
        "ground_mirror_render": pud_ren,
        "ground_mirror_ref": pud_ref,
        "findings": findings,
    }


def _compose_hero_crops_sheet(
    ren_rgb: np.ndarray,
    ref_rgb: np.ndarray,
    top_regions: list[dict[str, Any]],
    out_path: Path,
    max_crops: int = 3,
) -> Path | None:
    """Emit a labeled 1:1 native-pixel REF-vs-RENDER strip for the Top-K highest-gap regions."""
    if not top_regions:
        return None
    h, w = ren_rgb.shape[:2]
    ren_u8 = np.clip(np.rint(ren_rgb * 255.0), 0, 255).astype(np.uint8)
    ref_u8 = np.clip(np.rint(ref_rgb * 255.0), 0, 255).astype(np.uint8)

    crops = top_regions[:max_crops]
    tile_w, tile_h = 520, 260
    pad, hdr = 10, 26
    canvas = Image.new("RGB", (tile_w * 2 + pad * 3, (tile_h + hdr + pad) * len(crops) + pad), (14, 18, 26))
    draw = ImageDraw.Draw(canvas)
    f_hdr = _load_font(14, bold=True)

    for idx, reg in enumerate(crops):
        x0, y0, x1, y1 = reg["bbox"]
        # Expand tiny boxes to at least 260x130 native pixels centered on the fault so 1:1 surface morphology reads clearly
        cx_b, cy_b = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
        bw = max(x1 - x0, min(w, 320))
        bh = max(y1 - y0, min(h, 160))
        bx0 = int(max(0, min(w - bw, round(cx_b - 0.5 * bw))))
        by0 = int(max(0, min(h - bh, round(cy_b - 0.5 * bh))))
        bx1 = int(min(w, bx0 + bw))
        by1 = int(min(h, by0 + bh))

        c_ref = Image.fromarray(ref_u8[by0:by1, bx0:bx1]).resize((tile_w, tile_h), Image.Resampling.BICUBIC)
        c_ren = Image.fromarray(ren_u8[by0:by1, bx0:bx1]).resize((tile_w, tile_h), Image.Resampling.BICUBIC)

        ry = pad + idx * (tile_h + hdr + pad)
        c_col = FAULT_COLORS_RGB.get(reg["dominant_fault"], (235, 240, 248))
        draw.rectangle([pad, ry, pad + tile_w, ry + hdr], fill=(22, 28, 38))
        draw.text((pad + 8, ry + 5), f"REF #{reg['rank']}  [{bx0}:{bx1}, {by0}:{by1}]", fill=(220, 230, 242), font=f_hdr)
        canvas.paste(c_ref, (pad, ry + hdr))

        rx2 = pad * 2 + tile_w
        draw.rectangle([rx2, ry, rx2 + tile_w, ry + hdr], fill=(22, 28, 38))
        draw.text((rx2 + 8, ry + 5), f"RENDER #{reg['rank']}  {reg['dominant_fault']} (score={reg['severity_score']:.2f})", fill=c_col, font=f_hdr)
        canvas.paste(c_ren, (rx2, ry + hdr))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(str(out_path), format="PNG", compress_level=6)
    return out_path


def analyze_diff(
    render_path: Path,
    ref_path: Path,
    out_dir: Path,
    tag: str | None = None,
    top_k: int = 5,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    ren_rgb, ref_rgb, meta = _load_aligned_pair(render_path, ref_path)
    h, w = ren_rgb.shape[:2]
    scale_ref = math.sqrt((w * h) / (1920.0 * 1080.0))

    # --- Channel 1: Luminance Error ---
    y_ren = _rec709_luma(ren_rgb)
    y_ref = _rec709_luma(ref_rgb)
    y_ren_lin = _rec709_luma(_srgb_to_linear(ren_rgb))
    y_ref_lin = _rec709_luma(_srgb_to_linear(ref_rgb))
    luma_delta_raw = y_ren - y_ref
    luma_delta_s = cv2.GaussianBlur(luma_delta_raw, (0, 0), max(2.0, 4.5 * scale_ref))

    # --- Channel 2: CIELAB Color + Warm-Cool Chrominance Error ---
    lab_ren = cv2.cvtColor(ren_rgb, cv2.COLOR_RGB2LAB)
    lab_ref = cv2.cvtColor(ref_rgb, cv2.COLOR_RGB2LAB)
    d_lab = lab_ren - lab_ref
    delta_e = np.sqrt(np.sum(d_lab * d_lab, axis=-1)).astype(np.float32)
    delta_e_ab = np.sqrt(d_lab[..., 1] ** 2 + d_lab[..., 2] ** 2).astype(np.float32)
    delta_e_ab_s = cv2.GaussianBlur(delta_e_ab, (0, 0), max(2.0, 4.5 * scale_ref))
    warm_rb_shift = (ren_rgb[..., 0] - ren_rgb[..., 2]) - (ref_rgb[..., 0] - ref_rgb[..., 2])
    warm_shift = (0.60 * (d_lab[..., 2] / 32.0) + 0.40 * warm_rb_shift).astype(np.float32)
    warm_shift_s = cv2.GaussianBlur(warm_shift, (0, 0), max(2.0, 4.5 * scale_ref))

    # --- Channel 3: Multi-Scale High-Frequency Micro-Detail / Sharpness Gap ---
    hf_ren = _compute_hf_energy(y_ren, scale_ref)
    hf_ref = _compute_hf_energy(y_ref, scale_ref)
    hf_log_ratio = np.log2((hf_ren + 0.008) / (hf_ref + 0.008)).astype(np.float32)
    tex_weight = np.clip((hf_ref - 0.014) / 0.055, 0.0, 1.0).astype(np.float32)
    tex_mask = hf_ref > 0.025

    # --- Channel 4: Specular / Wet-Highlight Gap ---
    spec_ren_raw, spec_ren_den = _compute_specular_response(y_ren, scale_ref)
    spec_ref_raw, spec_ref_den = _compute_specular_response(y_ref, scale_ref)
    spec_delta = (spec_ren_den - spec_ref_den).astype(np.float32)

    # Lower ground/puddle zone metrics (bottom 38% of frame)
    fy0 = int(round(h * 0.62))
    fl_ren_s = spec_ren_raw[fy0:, :]
    fl_ref_s = spec_ref_raw[fy0:, :]
    fl_ren_d = spec_ren_den[fy0:, :]
    fl_ref_d = spec_ref_den[fy0:, :]
    fl_hf_ren = float(np.mean(hf_ren[fy0:, :]))
    fl_hf_ref = float(np.mean(hf_ref[fy0:, :]))

    # --- Global Quantitative Scores ---
    ssim_val, ms_ssim_val = _compute_ssim_approx(y_ren, y_ref)
    hf_ratio_global = float(np.mean(hf_ren[tex_mask]) / max(float(np.mean(hf_ref[tex_mask])), 1e-6)) if np.any(tex_mask) else 1.0
    hf_deficit_frac = float(np.mean((hf_ren[tex_mask] / np.maximum(hf_ref[tex_mask], 1e-6)) < 0.72)) if np.any(tex_mask) else 0.0
    spec_cov_ren = float(np.mean(spec_ren_raw > 0.22))
    spec_cov_ref = float(np.mean(spec_ref_raw > 0.22))
    spec_mean_ren = float(np.mean(spec_ren_raw))
    spec_mean_ref = float(np.mean(spec_ref_raw))

    # Left foreground wet puddle region (bottom-left quarter of floor) + overall floor
    fl_left_ren = y_ren[int(h * 0.68):, int(w * 0.18):int(w * 0.42)]
    fl_left_ref = y_ref[int(h * 0.68):, int(w * 0.18):int(w * 0.42)]

    global_scores: dict[str, Any] = {
        "mae_luma": round(float(np.mean(np.abs(luma_delta_raw))), 5),
        "mae_luma_linear": round(float(np.mean(np.abs(y_ren_lin - y_ref_lin))), 5),
        "mean_signed_luma_delta": round(float(np.mean(luma_delta_raw)), 5),
        "mean_delta_e": round(float(np.mean(delta_e)), 3),
        "p90_delta_e": round(float(np.percentile(delta_e, 90)), 3),
        "mean_delta_e_chroma": round(float(np.mean(delta_e_ab)), 3),
        "mean_warm_cool_shift": round(float(np.mean(warm_shift)), 5),
        "hf_detail_ratio": round(hf_ratio_global, 4),
        "hf_deficit_fraction": round(hf_deficit_frac, 4),
        "specular_coverage_ratio": round(spec_cov_ren / max(spec_cov_ref, 1e-6), 4),
        "specular_energy_ratio": round(spec_mean_ren / max(spec_mean_ref, 1e-6), 4),
        "specular_coverage_render": round(spec_cov_ren, 5),
        "specular_coverage_ref": round(spec_cov_ref, 5),
        "specular_density_mae": round(float(np.mean(np.abs(spec_delta))), 5),
        "ssim_approx": round(ssim_val, 5),
        "ms_ssim_approx": round(ms_ssim_val, 5),
        "ground_zone_diagnostics": {
            "floor_hf_detail_ratio": round(fl_hf_ren / max(fl_hf_ref, 1e-6), 4),
            "floor_specular_coverage_render": round(float(np.mean(fl_ren_s > 0.22)), 5),
            "floor_specular_coverage_ref": round(float(np.mean(fl_ref_s > 0.22)), 5),
            "floor_specular_coverage_ratio": round(float(np.mean(fl_ren_s > 0.22)) / max(float(np.mean(fl_ref_s > 0.22)), 1e-6), 4),
            "floor_specular_density_mae": round(float(np.mean(np.abs(fl_ren_d - fl_ref_d))), 5),
            "floor_left_puddle_p99_render": round(float(np.percentile(fl_left_ren, 99)), 4),
            "floor_left_puddle_p99_ref": round(float(np.percentile(fl_left_ref, 99)), 4),
            "floor_left_puddle_hi70_ratio": round(
                float(np.mean(fl_left_ren > 0.70)) / max(float(np.mean(fl_left_ref > 0.70)), 1e-6), 4
            ),
        },
    }

    # --- Radiometry, Atmosphere & Puddle Morphology Audit (scene-agnostic) ---
    radiometry = _compute_radiometry_audit(ren_rgb, ref_rgb, y_ren, y_ref, hf_ren, hf_ref)
    global_scores["radiometry_audit"] = radiometry

    # --- Fault Fields for Top-5 Actionable Gap Locator ---
    fault_maps = {
        "TOO_DARK": np.clip((-luma_delta_s - 0.04) / 0.34, 0.0, 1.0).astype(np.float32),
        "TOO_BRIGHT": np.clip((luma_delta_s - 0.04) / 0.34, 0.0, 1.0).astype(np.float32),
        "COLOR_SHIFT": np.clip((delta_e_ab_s - 6.0) / 26.0, 0.0, 1.0).astype(np.float32),
        "LOW_MICRODETAIL": (np.clip((-hf_log_ratio - 0.20) / 1.05, 0.0, 1.0) * tex_weight).astype(np.float32),
        "MISSING_SPECULAR": np.clip((-spec_delta - 0.012) / 0.13, 0.0, 1.0).astype(np.float32),
    }
    raw_fields = {
        "luma_delta": luma_delta_raw,
        "delta_e": delta_e,
        "delta_e_ab": delta_e_ab,
        "warm_shift": warm_shift,
        "hf_ren": hf_ren,
        "hf_ref": hf_ref,
        "spec_delta": spec_delta,
    }
    top_regions = _find_top_gap_regions(fault_maps, raw_fields, top_k=top_k)

    # --- Render Visual Heatmaps + Sheet ---
    heatmaps = {
        "luma": _render_luma_heatmap(luma_delta_s),
        "chroma": _render_chroma_heatmap(delta_e_ab_s, warm_shift_s),
        "hf": _render_hf_heatmap(hf_log_ratio, tex_weight),
        "specular": _render_specular_heatmap(spec_delta),
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    suffix = f"_{tag}" if tag else ""
    sheet_path = out_dir / f"diff_sheet{suffix}.png"
    crops_path = out_dir / f"hero_crops{suffix}.png"
    report_path = out_dir / f"diff_report{suffix}.json"

    _compose_diff_sheet(ren_rgb, ref_rgb, heatmaps, top_regions, global_scores, meta, sheet_path)
    crops_out = _compose_hero_crops_sheet(ren_rgb, ref_rgb, top_regions, crops_path, max_crops=3)

    elapsed = round(time.perf_counter() - t0, 3)
    report = {
        "schema": "ref-diff/v2",
        "elapsed_sec": elapsed,
        "inputs": meta,
        "outputs": {
            "diff_sheet": str(sheet_path),
            "hero_crops": str(crops_out) if crops_out else None,
            "diff_report": str(report_path),
        },
        "global_scores": global_scores,
        "radiometry_audit": radiometry,
        "top_gap_regions": top_regions,
    }
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Reference-vs-Render 4-channel Visual Diff & Top-5 Gap Locator")
    parser.add_argument("--render", required=True, help="Path to rendered image (PNG/JPG)")
    parser.add_argument("--ref", required=True, help="Path to reference image (concept art or target)")
    parser.add_argument("--out", required=True, help="Output directory for diff_sheet and diff_report")
    parser.add_argument("--tag", default=None, help="Optional filename suffix (e.g. 'v3' -> diff_sheet_v3.png)")
    parser.add_argument("--top-k", type=int, default=5, help="Number of ranked actionable gap regions (default: 5)")
    args = parser.parse_args()

    report = analyze_diff(
        render_path=Path(args.render).resolve(),
        ref_path=Path(args.ref).resolve(),
        out_dir=Path(args.out).resolve(),
        tag=args.tag,
        top_k=args.top_k,
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
