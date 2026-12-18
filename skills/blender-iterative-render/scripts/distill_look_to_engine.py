"""Offline Look-to-Engine Parameter & Native 33^3 Adobe .cube LUT Distiller.

Implements the Carmack look-distillation principle: capture ~90% of a photographic
target look purely via native engine lighting/material parameters plus a tiny static
33^3 Adobe .cube 3D LUT (<0.1 ms GPU cost in Cycles, EEVEE, and Three.js WebGPU —
zero heavy runtime neural filter).

Pure CPU Python (NumPy, OpenCV, PIL, optional PyOpenColorIO CPU processor). Zero GPU
contention. Integrates cleanly with sibling `camera_optics/film_grade.py` and
`blender_fast_lookdev.py`.

Usage:
    python -B distill_look_to_engine.py \
        --render <render.png|linear.exr> \
        --ref <target_ref.png> \
        --out <outdir> \
        [--lg-exr <multilayer_lg.exr|passes.npz>] \
        [--lut-size 33] \
        [--warm-shift | --no-warm-shift] \
        [--strength 1.0] \
        [--title "Bay04_Distilled"]
"""
from __future__ import annotations

import argparse
import base64
from dataclasses import asdict, dataclass
import json
import math
import os
from pathlib import Path
import re
import sys
import time
from typing import Any

os.environ.setdefault("OPENCV_IO_ENABLE_OPENEXR", "1")

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

_SCRIPTS_DIR = Path(__file__).resolve().parent
_CAMERA_OPTICS_DIR = _SCRIPTS_DIR / "camera_optics"
for _p in (_SCRIPTS_DIR, _CAMERA_OPTICS_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import blender_fast_lookdev as fast_lookdev
from camera_optics import agx as co_agx
from camera_optics import encode_png as co_encode_png
from camera_optics import find_ocio_config as co_find_ocio_config
from camera_optics import read_rgb as co_read_rgb
import film_grade as fg
from optics_model import Film

LUMA_W = np.asarray([0.2126, 0.7152, 0.0722], dtype=np.float32)

# Semantic lightgroup hints for cool-shadow preservation & Three.js mapping
_COOL_AMBIENT_HINTS = ("sky", "world", "fill", "bounce", "ambient", "yard", "bay", "window", "residual")
_DIRECTIONAL_HINTS = ("sun", "moon", "key", "directional")
_SPOT_HINTS = ("flood", "spot", "beam", "tungsten", "headlight")


# ---------------------------------------------------------------------------
# Color-science & I/O helpers
# ---------------------------------------------------------------------------


def rec709_luma(rgb: np.ndarray) -> np.ndarray:
    """Compute Rec.709 luminance on (..., 3) float32 RGB array."""
    return (
        0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]
    ).astype(np.float32)


def srgb_to_linear(rgb: np.ndarray) -> np.ndarray:
    """Exact IEC 61966-2-1 sRGB EOTF to linear Rec.709."""
    x = np.clip(np.asarray(rgb, dtype=np.float32), 0.0, 1.0)
    return np.where(x <= 0.04045, x / 12.92, np.power((x + 0.055) / 1.055, 2.4)).astype(np.float32)


def linear_to_srgb_filmic(rgb_lin: np.ndarray, exposure: float = 0.0) -> np.ndarray:
    """Smooth analytical filmic AgX-like fallback when Blender OCIO config is absent."""
    x = np.maximum(np.asarray(rgb_lin, dtype=np.float32) * float(2.0 ** exposure), 0.0)
    return np.clip(co_encode_png(x), 0.0, 1.0).astype(np.float32)


def linear_exr_to_display_srgb(
    rgb_lin: np.ndarray,
    *,
    ev: float = Film.ev,
    look: str = Film.look,
    ocio_config: Path | None = None,
) -> tuple[np.ndarray, str]:
    """Convert scene-linear Rec.709 EXR array to display sRGB [0, 1] via Blender AgX OCIO."""
    cfg = co_find_ocio_config(ocio_config)
    if cfg.is_file():
        try:
            disp = co_agx(rgb_lin, Film(ev=ev, look=look), cfg)
            return np.clip(disp, 0.0, 1.0).astype(np.float32), f"PyOpenColorIO AgX ({look}, ev={ev:+.3f})"
        except Exception:
            pass
    return linear_to_srgb_filmic(rgb_lin, exposure=ev), f"analytical_filmic_fallback (ev={ev:+.3f})"


def load_render_and_ref(
    render_path: Path,
    ref_path: Path,
    *,
    ev: float = Film.ev,
    look: str = Film.look,
    ocio_config: Path | None = None,
) -> dict[str, Any]:
    """Load render (PNG or linear EXR) and reference (PNG or EXR), aligned in display sRGB [0, 1]."""
    render_path = Path(render_path).resolve()
    ref_path = Path(ref_path).resolve()
    if not render_path.is_file():
        raise FileNotFoundError(f"Render file not found: {render_path}")
    if not ref_path.is_file():
        raise FileNotFoundError(f"Reference file not found: {ref_path}")

    raw_ren = co_read_rgb(render_path)
    if render_path.suffix.lower() == ".exr":
        render_linear = np.maximum(np.nan_to_num(raw_ren, nan=0.0, posinf=65504.0, neginf=0.0), 0.0).astype(np.float32)
        render_srgb, view_backend = linear_exr_to_display_srgb(
            render_linear, ev=ev, look=look, ocio_config=ocio_config
        )
        input_mode = "linear_exr"
    else:
        render_linear = None
        render_srgb = np.clip(np.nan_to_num(raw_ren, nan=0.0), 0.0, 1.0).astype(np.float32)
        view_backend = "display_srgb_direct"
        input_mode = "display_srgb"

    raw_ref = co_read_rgb(ref_path)
    if ref_path.suffix.lower() == ".exr":
        ref_native_srgb, _ = linear_exr_to_display_srgb(
            np.maximum(np.nan_to_num(raw_ref, nan=0.0, posinf=65504.0, neginf=0.0), 0.0).astype(np.float32),
            ev=ev,
            look=look,
            ocio_config=ocio_config,
        )
    else:
        ref_native_srgb = np.clip(np.nan_to_num(raw_ref, nan=0.0), 0.0, 1.0).astype(np.float32)

    rh, rw = render_srgb.shape[:2]
    fh, fw = ref_native_srgb.shape[:2]
    if (fh, fw) != (rh, rw):
        interp = cv2.INTER_AREA if (fw > rw or fh > rh) else cv2.INTER_LANCZOS4
        ref_srgb = np.clip(cv2.resize(ref_native_srgb, (rw, rh), interpolation=interp), 0.0, 1.0).astype(np.float32)
    else:
        ref_srgb = ref_native_srgb

    return {
        "render_srgb": render_srgb,
        "render_linear": render_linear,
        "ref_srgb": ref_srgb,
        "input_mode": input_mode,
        "view_backend": view_backend,
        "resolution": [int(rw), int(rh)],
        "ref_native_resolution": [int(fw), int(fh)],
    }


def kelvin_to_rgb(kelvin: float) -> np.ndarray:
    """Approximate Planckian blackbody RGB (linear-normalized) for 1500K..15000K."""
    t = float(np.clip(kelvin, 1500.0, 15000.0)) / 100.0
    if t <= 66.0:
        r = 255.0
        g = 99.4708025861 * math.log(max(t, 1.0)) - 161.1195681661
        if t <= 19.0:
            b = 0.0
        else:
            b = 138.5177312231 * math.log(max(t - 10.0, 1.0)) - 305.0447927307
    else:
        r = 329.698727446 * ((t - 60.0) ** -0.1332047592)
        g = 288.1221695283 * ((t - 60.0) ** -0.0755148492)
        b = 255.0
    srgb = np.clip(np.asarray([r, g, b], dtype=np.float32) / 255.0, 1e-4, 1.0)
    return srgb_to_linear(srgb)


def kelvin_delta_to_rgb_mult(delta_k: float, base_k: float = 5500.0) -> np.ndarray:
    """Compute luma-preserving (Rec.709 Y == 1.0) linear RGB multiplier for a Kelvin shift.

    delta_k > 0 cools the light (raises B relative to R); delta_k < 0 warms it.
    """
    if abs(delta_k) < 1e-3:
        return np.ones(3, dtype=np.float32)
    base_rgb = kelvin_to_rgb(base_k)
    shifted_rgb = kelvin_to_rgb(base_k + delta_k)
    ratio = shifted_rgb / np.maximum(base_rgb, 1e-5)
    y = float(ratio @ LUMA_W)
    return (ratio / max(y, 1e-5)).astype(np.float32)


def _rgb_mult_to_hex(mult: np.ndarray) -> str:
    """Convert linear RGB multiplier to peak-normalized sRGB hex color for Three.js lights."""
    m = np.maximum(np.asarray(mult, dtype=np.float32), 0.0)
    peak = float(np.max(m))
    norm = m / peak if peak > 1e-6 else np.ones(3, dtype=np.float32)
    srgb = np.where(norm <= 0.0031308, 12.92 * norm, 1.055 * np.power(norm, 1.0 / 2.4) - 0.055)
    u8 = np.clip(np.rint(srgb * 255.0), 0, 255).astype(np.uint8)
    return f"#{int(u8[0]):02x}{int(u8[1]):02x}{int(u8[2]):02x}"


# ---------------------------------------------------------------------------
# Stage 1 — Native Lighting Parameter Distillation (Lightgroup EXR / NPZ)
# ---------------------------------------------------------------------------


def _is_cool_ambient_group(group_name: str) -> bool:
    low = group_name.lower()
    return any(tok in low for tok in _COOL_AMBIENT_HINTS)


def _classify_threejs_light_role(group_name: str) -> dict[str, str]:
    low = group_name.lower()
    if any(tok in low for tok in _DIRECTIONAL_HINTS):
        return {"threejs_type": "DirectionalLight", "property": "light.intensity / light.color"}
    if any(tok in low for tok in ("sky", "world", "ambient", "yard")):
        return {
            "threejs_type": "Environment + HemisphereLight",
            "property": "scene.environmentIntensity / hemiLight.intensity",
        }
    if any(tok in low for tok in _SPOT_HINTS):
        return {"threejs_type": "SpotLight / PointLight", "property": "spotLight.intensity / spotLight.color"}
    return {"threejs_type": "PointLight / RectAreaLight", "property": "pointLight.intensity / pointLight.color"}


def load_lightgroup_data(lg_path: Path) -> dict[str, Any]:
    """Load Lightgroup linear passes from either:
    1) A multi-layer EXR with sibling `.relight_cache/<stem>.passes.npz` + `.meta.json`
       (created by `blender_fast_lookdev.py capture-lg`), OR
    2) A direct `.npz` pass archive (for standalone/synthetic pipelines & unit tests).
    """
    lg_path = Path(lg_path).resolve()
    if not lg_path.is_file():
        raise FileNotFoundError(f"Lightgroup source not found: {lg_path}")

    meta: dict[str, Any] = {}
    if lg_path.suffix.lower() == ".npz":
        cache_npz = lg_path
        # Look for sibling meta json
        stem_clean = lg_path.name.replace(".passes.npz", "").replace(".npz", "")
        for cand in (
            lg_path.with_suffix(".meta.json"),
            lg_path.parent / f"{stem_clean}.meta.json",
            lg_path.parent / "manifest.json",
        ):
            if cand.is_file():
                meta = json.loads(cand.read_text(encoding="utf-8"))
                break
    else:
        cache_npz, meta_json = fast_lookdev._cache_paths_for_exr(lg_path)
        if not cache_npz.is_file():
            raise FileNotFoundError(
                f"Lightgroup cache not found at {cache_npz}. "
                f"Run `blender_fast_lookdev.py capture-lg` first, or pass a `.npz` pass archive directly."
            )
        if meta_json.is_file():
            meta = json.loads(meta_json.read_text(encoding="utf-8"))

    with np.load(str(cache_npz)) as npz:
        skip_keys = {"Combined", "Noisy", "LG_Residual"}
        if meta.get("groups"):
            groups = [str(g) for g in meta["groups"] if str(g) in npz.files and str(g) != "LG_Residual"]
        else:
            lg_keys = [k for k in npz.files if k.startswith("LG_") and k not in skip_keys]
            groups = (
                lg_keys
                if lg_keys
                else [k for k in npz.files if k not in skip_keys and npz[k].ndim == 3 and npz[k].shape[-1] == 3]
            )

        if not groups:
            raise ValueError(f"No lightgroup RGB passes found in {cache_npz} (keys={npz.files})")

        passes = np.stack([np.asarray(npz[g], dtype=np.float32) for g in groups], axis=0)
        residual = np.asarray(npz["LG_Residual"], dtype=np.float32) if "LG_Residual" in npz.files else None
        combined = np.asarray(npz["Combined"], dtype=np.float32) if "Combined" in npz.files else None
        noisy = np.asarray(npz["Noisy"], dtype=np.float32) if "Noisy" in npz.files else None

    ocio_lut = meta.get("ocio_lut")
    lut_f32 = None
    ev_min, ev_max, base_exp = -10.0, 6.0, float(meta.get("exposure", Film.ev))
    if isinstance(ocio_lut, dict) and "rgb_u8_b64" in ocio_lut:
        n_lut = int(ocio_lut["size"])
        lut_f32 = (
            np.frombuffer(base64.b64decode(ocio_lut["rgb_u8_b64"]), dtype=np.uint8)
            .reshape((n_lut, n_lut, n_lut, 3))
            .astype(np.float32)
            / 255.0
        )
        ev_min = float(ocio_lut["ev_min"])
        ev_max = float(ocio_lut["ev_max"])
        base_exp = float(ocio_lut.get("exposure", base_exp))

    return {
        "source_path": str(lg_path),
        "cache_npz": str(cache_npz),
        "groups": groups,
        "passes": passes,
        "residual": residual,
        "combined": combined,
        "noisy": noisy,
        "lut_f32": lut_f32,
        "ev_min": ev_min,
        "ev_max": ev_max,
        "base_exposure": base_exp,
        "base_lamp_energies": meta.get("base_lamp_energies") or {},
        "group_assignments": meta.get("group_assignments") or {},
        "group_radiance_shares": meta.get("group_radiance_shares") or {},
        "view_transform": (ocio_lut or {}).get("view_transform", "AgX"),
        "look": (ocio_lut or {}).get("look", Film.look),
    }


def _eval_lg_view_batch(lg_data: dict[str, Any], lin_batch: np.ndarray) -> np.ndarray:
    """Evaluate view transform on a batch (B, H, W, 3) of linear radiance frames."""
    if lg_data["lut_f32"] is not None:
        return np.clip(
            fast_lookdev._eval_ocio_lut_batch_np(
                lg_data["lut_f32"],
                lg_data["ev_min"],
                lg_data["ev_max"],
                lin_batch,
                lg_data["base_exposure"],
            ),
            0.0,
            1.0,
        ).astype(np.float32)
    return linear_to_srgb_filmic(lin_batch, exposure=lg_data["base_exposure"])


def _score_lg_candidates(
    srgb_batch: np.ndarray,
    ref_eval: np.ndarray,
    base_eval: np.ndarray,
    weights_rgb: np.ndarray,
    *,
    warm_shift: bool,
) -> dict[str, np.ndarray]:
    """Score lighting candidates against ref while guarding highlights & cool shadows.

    weights_rgb: shape (B, K, 3) per-group RGB multipliers (gain * kelvin_mult).
    """
    base_scores = fast_lookdev._score_variants_batch_np(srgb_batch, ref_eval)
    total = base_scores["total_loss"].astype(np.float64).copy()

    # Highlight blowout guard: never let relighting blow out bright pixels beyond max(ref, base)
    y_b = rec709_luma(srgb_batch)
    y_ref = rec709_luma(ref_eval)
    y_base = rec709_luma(base_eval)

    p995_b = np.percentile(y_b, 99.5, axis=(1, 2))
    p995_cap = max(float(np.percentile(y_ref, 99.5)), float(np.percentile(y_base, 99.5))) + 0.015
    clip_b = np.mean(np.max(srgb_batch, axis=-1) >= 0.985, axis=(1, 2))
    clip_cap = max(
        float(np.mean(np.max(ref_eval, axis=-1) >= 0.985)),
        float(np.mean(np.max(base_eval, axis=-1) >= 0.985)),
    ) + 0.005
    blowout_pen = 1.2 * np.maximum(p995_b - p995_cap, 0.0) + 1.5 * np.maximum(clip_b - clip_cap, 0.0)
    total += blowout_pen

    # Cool-shadow preservation guard when --no-warm-shift (default!)
    shadow_mask = y_base <= float(np.percentile(y_base, 30))
    if np.any(shadow_mask):
        base_rb = float(np.mean(base_eval[..., 0][shadow_mask] - base_eval[..., 2][shadow_mask]))
        cand_rb = np.mean(
            srgb_batch[:, shadow_mask, 0] - srgb_batch[:, shadow_mask, 2],
            axis=1,
        )
    else:
        base_rb = 0.0
        cand_rb = np.zeros(srgb_batch.shape[0], dtype=np.float32)

    if not warm_shift:
        warm_drift = np.maximum(cand_rb - (base_rb + 0.008), 0.0)
        shadow_warm_pen = 1.8 * warm_drift
        total += shadow_warm_pen
    else:
        shadow_warm_pen = np.zeros_like(total)

    # Gentle log-gain regularization so weak passes don't drift to extremes
    mean_gain = np.maximum(np.mean(weights_rgb, axis=-1), 1e-3)  # (B, K)
    reg_pen = 0.012 * np.mean(np.square(np.log(mean_gain)), axis=1)
    total += reg_pen

    return {
        "guarded_loss": total.astype(np.float32),
        "raw_perceptual_loss": base_scores["total_loss"],
        "luma_mae": base_scores["luma_mae"],
        "zone_luma_mae": base_scores["zone_luma_mae"],
        "chroma_mae": base_scores["chroma_mae"],
        "blowout_penalty": blowout_pen.astype(np.float32),
        "shadow_warm_penalty": shadow_warm_pen.astype(np.float32),
        "shadow_r_minus_b": cand_rb.astype(np.float32),
    }


def distill_lightgroups(
    lg_data: dict[str, Any],
    ref_srgb: np.ndarray,
    *,
    warm_shift: bool = False,
    variants: int = 64,
    seed: int = 42,
) -> dict[str, Any]:
    """Stage 1: Solve optimal per-group intensity + subtle bounded Kelvin multipliers."""
    t0 = time.perf_counter()
    groups: list[str] = lg_data["groups"]
    passes_full: np.ndarray = lg_data["passes"]  # (K, H, W, 3)
    residual_full: np.ndarray | None = lg_data["residual"]
    k_groups, full_h, full_w, _ = passes_full.shape

    # Compute exact radiance shares if missing from meta
    lin_sum_full = np.sum(passes_full, axis=0)
    if residual_full is not None:
        lin_sum_full = lin_sum_full + residual_full
    tot_y = float(np.mean(rec709_luma(lin_sum_full))) or 1e-9
    radiance_shares: dict[str, float] = {}
    for idx, g in enumerate(groups):
        if g in lg_data["group_radiance_shares"]:
            radiance_shares[g] = float(lg_data["group_radiance_shares"][g])
        else:
            radiance_shares[g] = round(float(np.mean(rec709_luma(passes_full[idx]))) / tot_y, 4)

    # Box-average downsample for fast noise-free CPU evaluation (commutes with linear sum!)
    scale_div = max(1, int(round(full_w / 320.0)))
    eval_w = max(32, full_w // scale_div)
    eval_h = max(32, full_h // scale_div)
    if (eval_w, eval_h) != (full_w, full_h):
        passes_eval = np.stack(
            [cv2.resize(passes_full[i], (eval_w, eval_h), interpolation=cv2.INTER_AREA) for i in range(k_groups)],
            axis=0,
        )
        res_eval = (
            cv2.resize(residual_full, (eval_w, eval_h), interpolation=cv2.INTER_AREA)
            if residual_full is not None
            else None
        )
    else:
        passes_eval = passes_full
        res_eval = residual_full

    ref_eval = cv2.resize(ref_srgb, (eval_w, eval_h), interpolation=cv2.INTER_AREA).astype(np.float32)

    passes_ch = [np.ascontiguousarray(passes_eval[..., c].reshape(k_groups, -1)) for c in range(3)]

    def _compose_batch(weights_rgb: np.ndarray) -> np.ndarray:
        # weights_rgb: (B, K, 3) -> fast BLAS sgemm per channel -> (B, H, W, 3)
        b_cnt = weights_rgb.shape[0]
        lin_b = np.empty((b_cnt, eval_h, eval_w, 3), dtype=np.float32)
        for c in range(3):
            lin_b[..., c] = (weights_rgb[:, :, c] @ passes_ch[c]).reshape(b_cnt, eval_h, eval_w)
        if res_eval is not None:
            lin_b += res_eval[None, ...]
        return _eval_lg_view_batch(lg_data, lin_b)

    # Baseline (unity gain, 0K shift)
    unity_w = np.ones((1, k_groups, 3), dtype=np.float32)
    base_eval = _compose_batch(unity_w)[0]

    # Step 1A: Global Halton + preset intensity sweep
    gain_grid = fast_lookdev._build_variant_grid(groups, n_variants=max(16, int(variants)), seed=seed)
    w_grid_rgb = np.repeat(gain_grid[:, :, None], 3, axis=2)  # (B, K, 3)
    srgb_grid = _compose_batch(w_grid_rgb)
    sc_grid = _score_lg_candidates(srgb_grid, ref_eval, base_eval, w_grid_rgb, warm_shift=warm_shift)

    base_loss = float(sc_grid["guarded_loss"][0])
    best_idx = int(np.argmin(sc_grid["guarded_loss"]))
    cur_gains = gain_grid[best_idx].copy()
    cur_kelvins = np.zeros(k_groups, dtype=np.float32)
    cur_loss = float(sc_grid["guarded_loss"][best_idx])

    # Step 1B: Multi-scale coordinate polish on per-group intensity gains
    polish_evals = 0
    for step in (0.22, 0.10, 0.04):
        improved = True
        rounds = 0
        while improved and rounds < 3:
            improved = False
            rounds += 1
            cands_g = []
            for d in range(k_groups):
                for mult in (1.0 - step, 1.0 + step):
                    g_try = cur_gains.copy()
                    g_try[d] = float(np.clip(g_try[d] * mult, 0.15, 2.40))
                    cands_g.append(g_try)
            cands_g_arr = np.asarray(cands_g, dtype=np.float32)
            cands_rgb = np.repeat(cands_g_arr[:, :, None], 3, axis=2)
            srgb_p = _compose_batch(cands_rgb)
            sc_p = _score_lg_candidates(srgb_p, ref_eval, base_eval, cands_rgb, warm_shift=warm_shift)
            polish_evals += len(cands_g)
            j = int(np.argmin(sc_p["guarded_loss"]))
            if float(sc_p["guarded_loss"][j]) + 1e-6 < cur_loss:
                cur_loss = float(sc_p["guarded_loss"][j])
                cur_gains = cands_g_arr[j].copy()
                improved = True

    # Step 1C: Subtle bounded Kelvin color temperature polish (cool-shadow safe!)
    def _assemble_w(gains_v: np.ndarray, kelvins_v: np.ndarray) -> np.ndarray:
        out = np.empty((k_groups, 3), dtype=np.float32)
        for d in range(k_groups):
            out[d] = gains_v[d] * kelvin_delta_to_rgb_mult(float(kelvins_v[d]))
        return out

    kelvin_bounds: list[tuple[float, float]] = []
    for g in groups:
        if not warm_shift and _is_cool_ambient_group(g):
            # Strict cool-neutral shadow guard: ambient/sky groups may stay neutral or subtly crisp, NEVER warm!
            kelvin_bounds.append((0.0, 400.0))
        elif not warm_shift:
            kelvin_bounds.append((-300.0, 350.0))
        else:
            kelvin_bounds.append((-550.0, 550.0))

    for k_step in (200.0, 100.0):
        cands_k = []
        cands_w = []
        for d in range(k_groups):
            lo_k, hi_k = kelvin_bounds[d]
            for dk in (-k_step, k_step):
                k_try = cur_kelvins.copy()
                k_val = float(np.clip(k_try[d] + dk, lo_k, hi_k))
                if abs(k_val - cur_kelvins[d]) < 1e-3:
                    continue
                k_try[d] = k_val
                cands_k.append(k_try)
                cands_w.append(_assemble_w(cur_gains, k_try))
        if cands_w:
            cands_w_arr = np.asarray(cands_w, dtype=np.float32)
            srgb_k = _compose_batch(cands_w_arr)
            sc_k = _score_lg_candidates(srgb_k, ref_eval, base_eval, cands_w_arr, warm_shift=warm_shift)
            polish_evals += len(cands_w)
            j = int(np.argmin(sc_k["guarded_loss"]))
            if float(sc_k["guarded_loss"][j]) + 2e-5 < cur_loss:
                cur_loss = float(sc_k["guarded_loss"][j])
                cur_kelvins = cands_k[j].copy()

    # Final comparison metrics (baseline vs distilled lighting)
    final_w = _assemble_w(cur_gains, cur_kelvins)
    final_eval = _compose_batch(final_w[None, ...])[0]

    def _pair_metrics(img_srgb: np.ndarray) -> dict[str, float]:
        lab_i = cv2.cvtColor(img_srgb.astype(np.float32), cv2.COLOR_RGB2LAB)
        lab_r = cv2.cvtColor(ref_eval.astype(np.float32), cv2.COLOR_RGB2LAB)
        de = np.sqrt(np.sum((lab_i - lab_r) ** 2, axis=-1))
        yi = rec709_luma(img_srgb)
        yr = rec709_luma(ref_eval)
        sh_mask = rec709_luma(base_eval) <= float(np.percentile(rec709_luma(base_eval), 30))
        sh_rb = float(np.mean(img_srgb[..., 0][sh_mask] - img_srgb[..., 2][sh_mask])) if np.any(sh_mask) else 0.0
        return {
            "luma_mae": round(float(np.mean(np.abs(yi - yr))), 5),
            "mean_delta_e": round(float(np.mean(de)), 3),
            "shadow_r_minus_b": round(sh_rb, 5),
            "clipped_white_pct": round(float(np.mean(np.max(img_srgb, axis=-1) >= 0.985) * 100.0), 4),
        }

    base_m = _pair_metrics(base_eval)
    dist_m = _pair_metrics(final_eval)

    # Assemble Blender & Three.js parameter recommendations
    per_group_out: dict[str, Any] = {}
    blender_lamp_energies: dict[str, dict[str, float]] = {}
    threejs_lights: dict[str, Any] = {}
    env_map_mult = 1.0

    for d, g in enumerate(groups):
        gain = round(float(cur_gains[d]), 4)
        dk = round(float(cur_kelvins[d]), 1)
        rgb_mult = kelvin_delta_to_rgb_mult(dk)
        hex_tint = _rgb_mult_to_hex(rgb_mult)
        base_lamps = lg_data["base_lamp_energies"].get(g, {})
        scaled_lamps = {ln: round(float(e) * gain, 2) for ln, e in base_lamps.items()}
        if scaled_lamps:
            blender_lamp_energies[g] = scaled_lamps

        role = _classify_threejs_light_role(g)
        if "Environment" in role["threejs_type"]:
            env_map_mult = gain

        per_group_out[g] = {
            "intensity_multiplier": gain,
            "kelvin_delta": dk,
            "rgb_color_multiplier": [round(float(v), 4) for v in rgb_mult.tolist()],
            "hex_tint": hex_tint,
            "radiance_share_baseline": round(float(radiance_shares.get(g, 0.0)), 4),
            "cool_shadow_guarded": bool((not warm_shift) and _is_cool_ambient_group(g)),
            "blender_scaled_lamp_watts": scaled_lamps,
        }
        threejs_lights[g] = {
            "threejs_type": role["threejs_type"],
            "property": role["property"],
            "intensityMultiplier": gain,
            "kelvinDelta": dk,
            "colorMultiplierRGB": [round(float(v), 4) for v in rgb_mult.tolist()],
            "colorMultiplierHex": hex_tint,
        }

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "enabled": True,
        "source": lg_data["source_path"],
        "cache_npz": lg_data["cache_npz"],
        "eval_resolution": [int(eval_w), int(eval_h)],
        "variants_swept": int(len(gain_grid)),
        "polish_evals": int(polish_evals),
        "solve_ms": round(elapsed_ms, 2),
        "warm_shift_allowed": bool(warm_shift),
        "loss_progression": {
            "baseline_loss": round(base_loss, 5),
            "distilled_loss": round(cur_loss, 5),
            "relative_reduction_pct": round((1.0 - cur_loss / max(base_loss, 1e-9)) * 100.0, 2),
        },
        "metrics_baseline": base_m,
        "metrics_distilled": dist_m,
        "per_group": per_group_out,
        "blender_recommendations": {
            "view_transform": lg_data["view_transform"],
            "look": lg_data["look"],
            "base_exposure": round(float(lg_data["base_exposure"]), 4),
            "group_energy_multipliers": {g: per_group_out[g]["intensity_multiplier"] for g in groups},
            "group_kelvin_deltas": {g: per_group_out[g]["kelvin_delta"] for g in groups},
            "scaled_lamp_watts": blender_lamp_energies,
        },
        "threejs_recommendations": {
            "toneMapping": "THREE.AgXToneMapping",
            "toneMappingExposure": round(float(2.0 ** lg_data["base_exposure"]), 4),
            "envMapIntensityMultiplier": round(float(env_map_mult), 4),
            "lights": threejs_lights,
        },
    }


# ---------------------------------------------------------------------------
# Stage 2 — Native Material / Exposure Diagnostic Audit
# ---------------------------------------------------------------------------


def _zone_and_chroma_stats(rgb: np.ndarray) -> dict[str, Any]:
    y = rec709_luma(rgb)
    pcts = [1, 5, 10, 25, 50, 75, 90, 95, 99, 99.9]
    y_pcts = np.percentile(y, pcts)
    p25, p30, p70, p85, p98 = np.percentile(y, [25, 30, 70, 85, 98])

    sh_mask = y <= p25
    mid_mask = (y >= p30) & (y <= p70)
    hi_mask = (y >= p85) & (y <= p98)

    def _band_info(mask: np.ndarray) -> dict[str, float]:
        if not np.any(mask):
            return {"mean_luma": 0.0, "r_minus_b": 0.0, "blue_over_red": 1.0}
        px = rgb[mask]
        rm, gm, bm = px.mean(axis=0, dtype=np.float64)
        return {
            "mean_luma": round(float(0.2126 * rm + 0.7152 * gm + 0.0722 * bm), 5),
            "r_minus_b": round(float(rm - bm), 5),
            "blue_over_red": round(float(bm / max(rm, 1e-6)), 4),
        }

    cmax = np.max(rgb, axis=-1)
    cmin = np.min(rgb, axis=-1)
    chroma = cmax - cmin
    valid_sat = cmax > 0.04
    hsv_s = np.where(valid_sat, chroma / np.maximum(cmax, 1e-5), 0.0)
    sat_vals = hsv_s[valid_sat] if np.any(valid_sat) else hsv_s.ravel()
    sat_p50, sat_p90, sat_p99 = np.percentile(sat_vals, [50, 90, 99])
    chr_p50, chr_p90, chr_p99 = np.percentile(chroma, [50, 90, 99])

    # High-frequency micro-contrast (local luminance deviation vs sigma=2px blur)
    blur_micro = cv2.GaussianBlur(y, (0, 0), 2.0)
    micro_contrast = float(np.std(y - blur_micro))
    blur_meso = cv2.GaussianBlur(y, (0, 0), 8.0)
    meso_contrast = float(np.std(y - blur_meso))

    n_pix = int(y.size)
    white_clip = int(np.sum(cmin >= 254.5 / 255.0))
    any_chan_clip = int(np.sum(cmax >= 254.5 / 255.0))
    black_crush = int(np.sum(cmax < 0.5 / 255.0))
    albedo_hot_pct = float(np.mean((hsv_s > 0.65) & (cmax > 0.72)) * 100.0)

    return {
        "luma_percentiles_01": {str(k): round(float(v), 5) for k, v in zip(pcts, y_pcts)},
        "luma_percentiles_255": {str(k): round(float(v * 255.0), 2) for k, v in zip(pcts, y_pcts)},
        "zones": {
            "shadows": _band_info(sh_mask),
            "midtones": _band_info(mid_mask),
            "highlights": _band_info(hi_mask),
        },
        "hsv_saturation_percentiles": {
            "p50": round(float(sat_p50), 4),
            "p90": round(float(sat_p90), 4),
            "p99": round(float(sat_p99), 4),
        },
        "chroma_percentiles": {
            "p50": round(float(chr_p50), 4),
            "p90": round(float(chr_p90), 4),
            "p99": round(float(chr_p99), 4),
        },
        "clipped_white_pixels": white_clip,
        "clipped_white_pct": round(white_clip / max(n_pix, 1) * 100.0, 4),
        "any_channel_clipped_pct": round(any_chan_clip / max(n_pix, 1) * 100.0, 4),
        "crushed_black_pixels": black_crush,
        "crushed_black_pct": round(black_crush / max(n_pix, 1) * 100.0, 4),
        "micro_contrast_std": round(micro_contrast, 5),
        "meso_contrast_std": round(meso_contrast, 5),
        "high_sat_bright_pct": round(albedo_hot_pct, 4),
    }


def audit_material_exposure(
    render_srgb: np.ndarray,
    ref_srgb: np.ndarray,
    *,
    render_linear: np.ndarray | None = None,
    warm_shift: bool = False,
) -> dict[str, Any]:
    """Stage 2: Compare render vs ref across zones, chroma, clipping, micro-contrast."""
    ren = _zone_and_chroma_stats(render_srgb)
    ref = _zone_and_chroma_stats(ref_srgb)

    # Midtone exposure EV delta in linear luminance space
    ren_mid_lin = float(srgb_to_linear(np.asarray([ren["luma_percentiles_01"]["50"]], dtype=np.float32))[0])
    ref_mid_lin = float(srgb_to_linear(np.asarray([ref["luma_percentiles_01"]["50"]], dtype=np.float32))[0])
    ev_delta = float(np.clip(math.log2(max(ref_mid_lin, 1e-5) / max(ren_mid_lin, 1e-5)), -2.5, 2.5))

    # Saturation ceiling recommendation (never recommend boosting past 1.0 in neutral mode)
    ren_p90_s = ren["hsv_saturation_percentiles"]["p90"]
    ref_p90_s = ref["hsv_saturation_percentiles"]["p90"]
    ren_p99_s = ren["hsv_saturation_percentiles"]["p99"]
    ref_p99_s = ref["hsv_saturation_percentiles"]["p99"]
    sat_ceiling_ratio = float(np.clip(ref_p99_s / max(ren_p99_s, 1e-4), 0.78, 1.00 if not warm_shift else 1.08))
    sat_ceiling_hsv = round(float(min(ref_p99_s, 0.88)), 4)

    # Shadow R-B drift & cool-neutral status
    ren_sh_rb = ren["zones"]["shadows"]["r_minus_b"]
    ref_sh_rb = ref["zones"]["shadows"]["r_minus_b"]
    sh_rb_delta = round(ren_sh_rb - ref_sh_rb, 5)
    if ren_sh_rb > 0.045:
        shadow_status = "WARM_SHADOW_CAST_DETECTED"
    elif ren_sh_rb < -0.055:
        shadow_status = "EXCESSIVE_BLUE_SHADOW_CAST"
    elif (not warm_shift) and (ref_sh_rb - ren_sh_rb > 0.025):
        shadow_status = "COOL_NEUTRAL_PRESERVED_REF_WARMER_GUARDED"
    else:
        shadow_status = "COOL_NEUTRAL_OK"

    # Albedo overshoot diagnostic (excessively bright + saturated surfaces vs reference)
    albedo_overshoot = bool(
        (ren["high_sat_bright_pct"] > max(ref["high_sat_bright_pct"] * 1.35, 1.5))
        or (ren_p90_s - ref_p90_s > 0.12)
    )
    albedo_warning = {
        "triggered": albedo_overshoot,
        "render_high_sat_bright_pct": ren["high_sat_bright_pct"],
        "ref_high_sat_bright_pct": ref["high_sat_bright_pct"],
        "recommendation": (
            f"Clamp bright PBR basecolor diffuse albedo <= 0.78 linear and HSV saturation <= {sat_ceiling_hsv:.2f}"
            if albedo_overshoot
            else "PBR diffuse albedo & saturation headroom within photographic envelope."
        ),
    }

    # Specular headroom diagnostic
    linear_headroom: dict[str, Any] | None = None
    if render_linear is not None:
        ly = rec709_luma(render_linear)
        lp01, lp50, lp99, lp999 = np.percentile(ly, [1, 50, 99, 99.9])
        lmax = float(np.max(ly))
        dr_stops = math.log2(max(float(lp999), 1e-5) / max(float(lp01), 1e-5))
        linear_headroom = {
            "linear_p50": round(float(lp50), 5),
            "linear_p99": round(float(lp99), 4),
            "linear_p999": round(float(lp999), 4),
            "linear_max": round(lmax, 3),
            "effective_dynamic_range_stops": round(dr_stops, 2),
        }

    if ren["clipped_white_pct"] > 0.08 or ren["luma_percentiles_255"]["99.9"] >= 253.5:
        spec_status = "HIGHLIGHT_CLIPPING_SOFTEN_SHOULDER"
    elif ren["luma_percentiles_255"]["99.9"] < 195.0 and ref["luma_percentiles_255"]["99.9"] > 225.0:
        spec_status = "UNDEREXPOSED_SPECULAR_HEADROOM"
    else:
        spec_status = "HEALTHY_SPECULAR_HEADROOM"

    micro_ratio = round(ren["micro_contrast_std"] / max(ref["micro_contrast_std"], 1e-6), 4)
    meso_ratio = round(ren["meso_contrast_std"] / max(ref["meso_contrast_std"], 1e-6), 4)

    return {
        "render_stats": ren,
        "ref_stats": ref,
        "linear_exr_headroom": linear_headroom,
        "engine_native_adjustments": {
            "exposure_ev_delta": round(ev_delta, 4),
            "saturation_ceiling": sat_ceiling_hsv,
            "saturation_scale_factor": round(sat_ceiling_ratio, 4),
            "shadow_r_minus_b_render": ren_sh_rb,
            "shadow_r_minus_b_ref": ref_sh_rb,
            "shadow_r_minus_b_delta": sh_rb_delta,
            "shadow_neutral_status": shadow_status,
            "albedo_overshoot_warning": albedo_warning,
            "specular_headroom_status": spec_status,
            "micro_contrast_ratio": micro_ratio,
            "meso_contrast_ratio": meso_ratio,
            "crushed_blacks_lift_needed": bool(
                ren["luma_percentiles_255"]["1"] + 2.0 < ref["luma_percentiles_255"]["1"]
                or ren["crushed_black_pct"] > 0.15
            ),
        },
    }


# ---------------------------------------------------------------------------
# Stage 3 — Restrained Monotonic 33^3 Adobe .cube 3D LUT Distillation
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DistilledGradeParams:
    """Analytical parameters backing the 33^3 display-referred .cube LUT."""

    tone: tuple[float, ...]
    split: tuple[float, ...]
    saturation: float
    toe_lift: float
    shoulder_drop: float
    shoulder_knee: float
    hi_desat: float
    strength: float
    warm_shift: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def fit_distilled_grade(
    render_srgb: np.ndarray,
    ref_srgb: np.ndarray,
    *,
    warm_shift: bool = False,
    strength: float = 1.0,
) -> DistilledGradeParams:
    """Fit restrained monotonic tonal + shoulder + saturation parameters using `film_grade.fit`."""
    strength_clamped = float(np.clip(strength, 0.0, 1.0))
    cal = fg.fit(render_srgb, ref_srgb, no_warm_shift=not warm_shift)

    y_src = rec709_luma(render_srgb)
    y_ref = rec709_luma(ref_srgb)
    src_p1, src_p999 = np.percentile(y_src, [1.0, 99.9])
    ref_p1, ref_p999 = np.percentile(y_ref, [1.0, 99.9])

    # Data-driven smooth toe lift (opens crushed shadows toward ref floor; 0 when identical!)
    toe_lift = float(np.clip(0.55 * max(float(ref_p1 - src_p1), 0.0), 0.0, 0.022))

    # Data-driven C1 highlight shoulder compression (softens clipped speculars; 0 when identical!)
    shoulder_drop = float(np.clip(0.75 * max(float(src_p999 - ref_p999), 0.0), 0.0, 0.035))
    shoulder_knee = 0.78

    # Restrained highlight desaturation matching photographic film roll-off (0 on neutral axis!)
    hi_src = render_srgb[y_src >= 0.75]
    hi_ref = ref_srgb[y_ref >= 0.75]
    src_hi_chr = float(np.mean(np.max(hi_src, axis=-1) - np.min(hi_src, axis=-1))) if hi_src.size else 0.0
    ref_hi_chr = float(np.mean(np.max(hi_ref, axis=-1) - np.min(hi_ref, axis=-1))) if hi_ref.size else 0.0
    hi_desat = float(np.clip(0.45 * max(src_hi_chr - ref_hi_chr, 0.0) + 2.5 * shoulder_drop, 0.0, 0.20))

    return DistilledGradeParams(
        tone=tuple(float(v) for v in cal.tone),
        split=(0.0,) * len(fg.KNOTS) if not warm_shift else tuple(float(v) for v in cal.split),
        saturation=float(cal.saturation),
        toe_lift=toe_lift,
        shoulder_drop=shoulder_drop,
        shoulder_knee=shoulder_knee,
        hi_desat=hi_desat,
        strength=strength_clamped,
        warm_shift=bool(warm_shift),
    )


def evaluate_analytical_grade(rgb: np.ndarray, params: DistilledGradeParams) -> np.ndarray:
    """Single-source-of-truth smooth analytical display-referred grade.

    Mathematical guarantees:
      1. Exact identity when strength == 0 or all deltas == 0.
      2. Strictly monotonic luminance mapping across [0, 1] (dY_out / dY_in > 0 everywhere).
      3. Exact neutral grey axis (R == G == B -> R_out == G_out == B_out) whenever warm_shift=False.
      4. Smooth boundary derivatives across the entire [0, 1]^3 RGB cube so 33^3 trilinear
         interpolation agrees with the analytical formula to < 0.05/255 MAE and < 1/255 max!
    """
    arr = np.clip(np.asarray(rgb, dtype=np.float32), 0.0, 1.0)
    s = float(np.clip(params.strength, 0.0, 1.0))
    if s <= 1e-7:
        return arr.copy()

    y = rec709_luma(arr)

    # 1) Smooth boundary-safe logit-luma C1 tone spline (reusing film_grade KNOTS & basis!)
    eps = 1e-3
    y_safe = eps + y * (1.0 - 2.0 * eps)
    zy = np.log(y_safe / (1.0 - y_safe))

    tone = np.asarray(params.tone, dtype=np.float32) * s
    x_tab = np.linspace(float(fg.KNOTS[0]), float(fg.KNOTS[-1]), 4097, dtype=np.float32)
    w_tab = fg.basis(x_tab)
    tone_tab = (w_tab @ tone).astype(np.float32)
    dy = np.interp(zy, x_tab, tone_tab).astype(np.float32)

    y_t = (1.0 / (1.0 + np.exp(-(zy + dy))) - eps) / (1.0 - 2.0 * eps)
    z0 = math.log(eps / (1.0 - eps))
    z1 = math.log((1.0 - eps) / eps)
    y0_t = (1.0 / (1.0 + math.exp(-(z0 + float(tone[0])))) - eps) / (1.0 - 2.0 * eps)
    y1_t = (1.0 / (1.0 + math.exp(-(z1 + float(tone[-1])))) - eps) / (1.0 - 2.0 * eps)
    y_norm = np.clip((y_t - y0_t) / max(y1_t - y0_t, 1e-6), 0.0, 1.0).astype(np.float32)

    # 2) Smooth C1 highlight shoulder compression + fading film toe lift
    knee = float(params.shoulder_knee)
    span = max(1.0 - knee, 1e-4)
    t_sh = np.clip((y_norm - knee) / span, 0.0, 1.0)
    drop = float(params.shoulder_drop) * s
    y_sh = y_norm - drop * (t_sh * t_sh * (2.0 - t_sh))

    tl = float(params.toe_lift) * s
    y_final = np.clip(y_sh + tl * np.power(1.0 - y_norm, 3.0), 0.0, 1.0).astype(np.float32)

    # 3) Restrained saturation + highlight chroma roll-off (zero displacement on neutral grey!)
    sat = 1.0 + s * (float(params.saturation) - 1.0)
    hi_desat = 1.0 - (float(params.hi_desat) * s) * (t_sh * t_sh)
    chroma = (arr - y[..., None]) * (sat * hi_desat)[..., None]

    # Gamut-safe smooth chroma scale: preserves hue and prevents hard channel clipping
    r_lo = (y_final + 1e-4) / (y + 1e-4)
    r_hi = (1.0 - y_final + 1e-4) / (1.0 - y + 1e-4)
    c_gain = np.minimum(np.minimum(r_lo, r_hi), np.clip(0.5 * (1.0 + r_lo), 0.75, 1.15))
    out = y_final[..., None] + chroma * c_gain[..., None]

    # 4) Optional bounded warm/cool split ONLY when explicitly enabled (--warm-shift)
    if params.warm_shift and any(abs(v) > 1e-7 for v in params.split):
        split = np.asarray(params.split, dtype=np.float32) * s
        split_tab = (w_tab @ split).astype(np.float32)
        sp_val = np.interp(zy, x_tab, split_tab).astype(np.float32)
        # Weight by y_final * (1 - y_final) so split matches logit derivative & vanishes at 0 and 1;
        # fg.SPLIT is orthogonal to LUMA_W so luminance monotonicity is preserved!
        envelope = (y_final * (1.0 - y_final)).astype(np.float32)
        out = out + (sp_val * envelope)[..., None] * fg.SPLIT

    return np.clip(out, 0.0, 1.0).astype(np.float32)


def generate_cube_lut_table(params: DistilledGradeParams, size: int = 33) -> np.ndarray:
    """Evaluate analytical grade on N^3 RGB lattice in [B, G, R, 3] layout (Adobe .cube order)."""
    n = int(size)
    if n < 2 or n > 129:
        raise ValueError(f"LUT size must be between 2 and 129, got {n}")
    ax = np.linspace(0.0, 1.0, n, dtype=np.float32)
    bb, gg, rr = np.meshgrid(ax, ax, ax, indexing="ij")  # [b, g, r] -> R changes fastest!
    grid = np.stack([rr, gg, bb], axis=-1)  # (N, N, N, 3)
    lut_bgr = evaluate_analytical_grade(grid, params)

    # Enforce bit-exact R == G == B along the neutral diagonal when warm_shift=False
    if not params.warm_shift:
        idx = np.arange(n)
        diag_y = rec709_luma(lut_bgr[idx, idx, idx])
        lut_bgr[idx, idx, idx, 0] = diag_y
        lut_bgr[idx, idx, idx, 1] = diag_y
        lut_bgr[idx, idx, idx, 2] = diag_y

    return np.clip(lut_bgr, 0.0, 1.0).astype(np.float32)


def _sanitize_cube_title(title: str) -> str:
    cleaned = re.sub(r'["\r\n]+', " ", str(title)).strip()
    return cleaned or "Distilled_Look"


def write_cube_lut(
    path: Path,
    lut_bgr: np.ndarray,
    *,
    title: str = "Distilled_Look",
    domain_min: tuple[float, float, float] = (0.0, 0.0, 0.0),
    domain_max: tuple[float, float, float] = (1.0, 1.0, 1.0),
    comments: list[str] | None = None,
) -> Path:
    """Write a standards-compliant Adobe .cube 3D LUT file (R-fastest, G-middle, B-slowest)."""
    lut = np.asarray(lut_bgr, dtype=np.float32)
    if lut.ndim != 4 or lut.shape[0] != lut.shape[1] or lut.shape[1] != lut.shape[2] or lut.shape[3] != 3:
        raise ValueError(f"Expected (N, N, N, 3) LUT table, got shape {lut.shape}")
    if not np.isfinite(lut).all():
        raise ValueError("Refusing to write .cube LUT containing NaN/Inf values")

    n = int(lut.shape[0])
    safe_title = _sanitize_cube_title(title)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    lines = [
        "# Adobe .cube 3D LUT generated by distill_look_to_engine.py",
        "# Index order: Red fastest, Green middle, Blue slowest (Adobe Cube LUT Spec v1.0)",
    ]
    for c in comments or []:
        lines.append(f"# {c}")
    lines.extend(
        [
            f'TITLE "{safe_title}"',
            f"LUT_3D_SIZE {n}",
            f"DOMAIN_MIN {domain_min[0]:.6f} {domain_min[1]:.6f} {domain_min[2]:.6f}",
            f"DOMAIN_MAX {domain_max[0]:.6f} {domain_max[1]:.6f} {domain_max[2]:.6f}",
        ]
    )

    flat = np.clip(lut, 0.0, 1.0).reshape(-1, 3)
    # Fast vectorized formatting of N^3 triplets
    data_lines = [f"{r:.6f} {g:.6f} {b:.6f}" for r, g, b in flat.tolist()]
    path.write_text("\n".join(lines + data_lines) + "\n", encoding="utf-8")
    return path


def parse_cube_lut(path: Path) -> dict[str, Any]:
    """Parse an Adobe .cube 3D LUT file into a (N, N, N, 3) [b, g, r] float32 array."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f".cube LUT not found: {path}")

    title = ""
    lut_size: int | None = None
    domain_min = np.asarray([0.0, 0.0, 0.0], dtype=np.float32)
    domain_max = np.asarray([1.0, 1.0, 1.0], dtype=np.float32)
    triplets: list[tuple[float, float, float]] = []

    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        upper = line.upper()
        if upper.startswith("TITLE"):
            m = re.match(r'TITLE\s+"?(.*?)"?\s*$', line, flags=re.IGNORECASE)
            title = m.group(1) if m else line[5:].strip().strip('"')
        elif upper.startswith("LUT_3D_SIZE"):
            lut_size = int(line.split()[1])
        elif upper.startswith("DOMAIN_MIN"):
            parts = line.split()[1:4]
            domain_min = np.asarray([float(x) for x in parts], dtype=np.float32)
        elif upper.startswith("DOMAIN_MAX"):
            parts = line.split()[1:4]
            domain_max = np.asarray([float(x) for x in parts], dtype=np.float32)
        elif upper.startswith("LUT_1D_SIZE"):
            raise ValueError(f"Expected 3D LUT, found 1D LUT header at line {lineno}")
        else:
            parts = line.split()
            if len(parts) != 3:
                raise ValueError(f"Malformed RGB triplet at line {lineno}: {raw!r}")
            triplets.append((float(parts[0]), float(parts[1]), float(parts[2])))

    if lut_size is None:
        raise ValueError(f"Missing LUT_3D_SIZE header in {path}")
    expected = lut_size ** 3
    if len(triplets) != expected:
        raise ValueError(f"Expected {expected} LUT entries for size {lut_size}, found {len(triplets)}")

    table = np.asarray(triplets, dtype=np.float32).reshape((lut_size, lut_size, lut_size, 3))
    return {
        "path": str(path),
        "title": title,
        "size": lut_size,
        "entry_count": len(triplets),
        "domain_min": domain_min,
        "domain_max": domain_max,
        "table_bgr": table,
    }


def apply_cube_lut(
    rgb: np.ndarray,
    lut_bgr: np.ndarray,
    *,
    domain_min: np.ndarray | tuple[float, float, float] = (0.0, 0.0, 0.0),
    domain_max: np.ndarray | tuple[float, float, float] = (1.0, 1.0, 1.0),
) -> np.ndarray:
    """Fast vectorized pure-NumPy flat-indexed trilinear 3D LUT evaluation on any (..., 3) array.

    `lut_bgr` must be indexed [b, g, r] matching Adobe .cube R-fastest, G-middle, B-slowest order.
    """
    arr = np.asarray(rgb, dtype=np.float32)
    orig_shape = arr.shape
    flat = arr.reshape(-1, 3)
    n = int(lut_bgr.shape[0])
    lf = np.ascontiguousarray(lut_bgr.reshape(-1, 3), dtype=np.float32)
    dmin = np.asarray(domain_min, dtype=np.float32)
    dmax = np.asarray(domain_max, dtype=np.float32)
    span = np.maximum(dmax - dmin, 1e-6)

    coord = np.clip((flat - dmin) / span, 0.0, 1.0) * float(n - 1)
    i0 = np.minimum(n - 2, coord.astype(np.int32))
    f = coord - i0

    n2 = n * n
    base = i0[:, 2] * n2 + i0[:, 1] * n + i0[:, 0]
    fr = f[:, 0:1]
    fg_ = f[:, 1:2]
    fb = f[:, 2:3]

    c00 = lf[base].copy()
    c00 += (lf[base + 1] - c00) * fr
    b1 = base + n
    c10 = lf[b1].copy()
    c10 += (lf[b1 + 1] - c10) * fr
    c00 += (c10 - c00) * fg_

    b2 = base + n2
    c01 = lf[b2].copy()
    c01 += (lf[b2 + 1] - c01) * fr
    b3 = b2 + n
    c11 = lf[b3].copy()
    c11 += (lf[b3 + 1] - c11) * fr
    c01 += (c11 - c01) * fg_

    c00 += (c01 - c00) * fb
    np.clip(c00, 0.0, 1.0, out=c00)
    return c00.reshape(orig_shape)


def _ocio_cross_check_cube(cube_path: Path, probe_rgb: np.ndarray) -> dict[str, Any]:
    """Independently load and evaluate .cube via PyOpenColorIO CPU processor (when installed)."""
    try:
        import PyOpenColorIO as ocio

        cfg = ocio.Config.CreateRaw()
        ft = ocio.FileTransform(src=str(cube_path), interpolation=ocio.INTERP_LINEAR)
        proc = cfg.getProcessor(ft).getDefaultCPUProcessor()
        arr = np.ascontiguousarray(probe_rgb.astype(np.float32).copy())
        proc.applyRGB(arr)
        return {"available": True, "ocio_version": getattr(ocio, "__version__", "unknown"), "output": arr}
    except Exception as exc:
        return {"available": False, "error": str(exc), "output": None}


def verify_cube_lut(
    cube_path: Path,
    render_srgb: np.ndarray,
    params: DistilledGradeParams,
    *,
    expected_size: int = 33,
    warm_shift: bool = False,
) -> tuple[dict[str, Any], np.ndarray, np.ndarray]:
    """Roundtrip-parse and mathematically verify the emitted .cube LUT.

    Returns (verification_report, parsed_lut_bgr, lut_applied_render_srgb).
    Raises RuntimeError if any mandatory mathematical invariant fails.
    """
    parsed = parse_cube_lut(cube_path)
    lut = parsed["table_bgr"]
    n = parsed["size"]
    expected_entries = expected_size ** 3

    finite_ok = bool(np.isfinite(lut).all())
    nan_count = int(np.isnan(lut).sum())
    inf_count = int(np.isinf(lut).sum())
    min_val = float(np.min(lut))
    max_val = float(np.max(lut))
    range_ok = bool(min_val >= -1e-6 and max_val <= 1.0 + 1e-6)
    count_ok = bool(n == expected_size and parsed["entry_count"] == expected_entries)

    # Strict neutral-axis monotonicity across all N diagonal entries
    idx = np.arange(n)
    diag = lut[idx, idx, idx]
    diag_luma = rec709_luma(diag)
    diag_diffs = np.diff(diag_luma)
    min_luma_step = float(np.min(diag_diffs))
    monotonic_ok = bool(np.all(diag_diffs > 0.0))

    # Zero warm shadow cast check on neutral ramp
    max_abs_r_minus_b = float(np.max(np.abs(diag[:, 0] - diag[:, 2])))
    max_channel_spread = float(np.max(np.max(diag, axis=1) - np.min(diag, axis=1)))
    neutral_ok = True if warm_shift else bool(max_abs_r_minus_b <= 1e-4)

    # Asymmetric RGB axis-order probe [0.8, 0.2, 0.5]
    probe = np.asarray([[0.8, 0.2, 0.5]], dtype=np.float32)
    probe_lut = apply_cube_lut(probe, lut, domain_min=parsed["domain_min"], domain_max=parsed["domain_max"])
    probe_direct = evaluate_analytical_grade(probe, params)
    probe_err_direct = float(np.max(np.abs(probe_lut - probe_direct)))

    # Independent PyOpenColorIO FileTransform roundtrip check (confirms Adobe R-fastest standard!)
    ocio_chk = _ocio_cross_check_cube(cube_path, probe)
    ocio_err = None
    ocio_ok = True
    if ocio_chk["available"] and ocio_chk["output"] is not None:
        ocio_err = float(np.max(np.abs(probe_lut - ocio_chk["output"])))
        ocio_ok = bool(ocio_err < 1e-4)

    order_probe_ok = bool(probe_err_direct < 0.01 and ocio_ok)

    # Direct analytical grade vs trilinear .cube apply + CPU latency benchmark
    direct_img = evaluate_analytical_grade(render_srgb, params)
    # Warmup once
    lut_img = apply_cube_lut(render_srgb, lut, domain_min=parsed["domain_min"], domain_max=parsed["domain_max"])
    n_bench = 3
    t0 = time.perf_counter()
    for _ in range(n_bench):
        lut_img = apply_cube_lut(render_srgb, lut, domain_min=parsed["domain_min"], domain_max=parsed["domain_max"])
    apply_ms = (time.perf_counter() - t0) * 1000.0 / n_bench
    mp_per_sec = (render_srgb.shape[0] * render_srgb.shape[1] / 1e6) / max(apply_ms / 1000.0, 1e-6)

    # Optional PyOpenColorIO native C++ SIMD CPU apply benchmark
    ocio_cpu_ms = None
    if ocio_chk["available"]:
        try:
            import PyOpenColorIO as ocio

            proc_o = (
                ocio.Config.CreateRaw()
                .getProcessor(ocio.FileTransform(src=str(cube_path), interpolation=ocio.INTERP_LINEAR))
                .getDefaultCPUProcessor()
            )
            buf_o = np.ascontiguousarray(render_srgb.copy())
            proc_o.applyRGB(buf_o)
            t_o0 = time.perf_counter()
            for _ in range(3):
                buf_o = np.ascontiguousarray(render_srgb.copy())
                proc_o.applyRGB(buf_o)
            ocio_cpu_ms = round((time.perf_counter() - t_o0) * 1000.0 / 3.0, 2)
        except Exception:
            ocio_cpu_ms = None

    diff_255 = np.abs(lut_img - direct_img) * 255.0
    mae_255 = float(np.mean(diff_255))
    p99_255 = float(np.percentile(diff_255, 99.0))
    max_255 = float(np.max(diff_255))
    mae_ok = bool(mae_255 < 0.5)

    all_passed = bool(count_ok and finite_ok and range_ok and monotonic_ok and neutral_ok and order_probe_ok and mae_ok)

    report = {
        "cube_path": str(cube_path),
        "title": parsed["title"],
        "warm_shift": bool(warm_shift),
        "lut_size": n,
        "entry_count": parsed["entry_count"],
        "expected_entry_count": expected_entries,
        "entry_count_ok": count_ok,
        "finite_ok": finite_ok,
        "nan_count": nan_count,
        "inf_count": inf_count,
        "value_min": round(min_val, 6),
        "value_max": round(max_val, 6),
        "range_ok": range_ok,
        "neutral_diagonal_strictly_monotonic": monotonic_ok,
        "neutral_min_luma_step": round(min_luma_step, 6),
        "neutral_max_abs_r_minus_b": round(max_abs_r_minus_b, 7),
        "neutral_max_channel_spread": round(max_channel_spread, 7),
        "neutral_zero_cast_ok": neutral_ok,
        "asymmetric_probe_rgb": [0.8, 0.2, 0.5],
        "asymmetric_probe_lut_out": [round(float(v), 6) for v in probe_lut[0].tolist()],
        "asymmetric_probe_direct_out": [round(float(v), 6) for v in probe_direct[0].tolist()],
        "asymmetric_probe_max_err_vs_direct": round(probe_err_direct, 6),
        "ocio_crosscheck_available": bool(ocio_chk["available"]),
        "ocio_crosscheck_max_err": round(ocio_err, 7) if ocio_err is not None else None,
        "axis_order_probe_ok": order_probe_ok,
        "apply_benchmark_numpy_cpu_ms": round(apply_ms, 2),
        "apply_benchmark_ocio_cpu_ms": ocio_cpu_ms,
        "apply_throughput_mpix_per_sec": round(mp_per_sec, 2),
        "agreement_vs_direct_mae_255": round(mae_255, 5),
        "agreement_vs_direct_p99_255": round(p99_255, 5),
        "agreement_vs_direct_max_255": round(max_255, 5),
        "mae_under_0_5_dn_ok": mae_ok,
        "all_gates_passed": all_passed,
    }

    if not all_passed:
        failed = [k for k, v in report.items() if k.endswith("_ok") and v is False]
        raise RuntimeError(f".cube LUT verification FAILED gates {failed}: {json.dumps(report, indent=2)}")

    return report, lut, lut_img


# ---------------------------------------------------------------------------
# Stage 4 — Engine Integration Snippets & Visual Proof Sheet
# ---------------------------------------------------------------------------


def build_engine_snippets(
    *,
    title: str,
    cube_filename: str,
    lut_size: int,
    stage1: dict[str, Any] | None,
    stage2: dict[str, Any],
    grade_params: DistilledGradeParams,
) -> tuple[dict[str, Any], str]:
    """Generate drop-in snippets for Blender OCIO/Compositor, Three.js LUTCubeLoader, and WebGPU TSL lut3D."""
    safe_title = _sanitize_cube_title(title)
    ev_delta = stage2["engine_native_adjustments"]["exposure_ev_delta"]
    env_mult = stage1["threejs_recommendations"]["envMapIntensityMultiplier"] if stage1 else 1.0
    three_exp = stage1["threejs_recommendations"]["toneMappingExposure"] if stage1 else round(2.0 ** Film.ev, 4)

    blender_ocio_yaml = (
        f"looks:\n"
        f"  - !<Look>\n"
        f"    name: {safe_title}\n"
        f"    process_space: sRGB\n"
        f"    transform: !<FileTransform> {{src: {cube_filename}, interpolation: linear}}\n"
    )

    blender_comp_py = (
        "import bpy\n"
        "scene = bpy.context.scene\n"
        "scene.view_settings.view_transform = 'AgX'\n"
        f"scene.view_settings.look = '{Film.look}'  # or '{safe_title}' when registered in config.ocio\n"
        f"scene.view_settings.exposure += {ev_delta:+.4f}  # optional midtone EV alignment\n"
        "# Optional Compositor post-AgX grade: add OCIO FileTransform or register look in config.ocio.\n"
    )
    if stage1 and stage1.get("blender_recommendations", {}).get("scaled_lamp_watts"):
        lamp_map = stage1["blender_recommendations"]["scaled_lamp_watts"]
        flat_lamps = {k: v for grp in lamp_map.values() for k, v in grp.items()}
        blender_comp_py += (
            f"LAMP_WATTS = {json.dumps(flat_lamps)}\n"
            "for name, watts in LAMP_WATTS.items():\n"
            "    ob = bpy.data.objects.get(name)\n"
            "    if ob and ob.type == 'LIGHT': ob.data.energy = watts\n"
        )

    threejs_webgl2_js = (
        "import { LUTCubeLoader } from 'three/addons/loaders/LUTCubeLoader.js';\n"
        "import { LUTPass } from 'three/addons/postprocessing/LUTPass.js';\n\n"
        f"const lut = await new LUTCubeLoader().loadAsync('./{cube_filename}');\n"
        "const lutPass = new LUTPass({ lut: lut.texture3D, intensity: 1.0 });\n"
        "composer.addPass(lutPass);  // place after OutputPass (AgXToneMapping -> sRGB)\n"
    )

    threejs_webgpu_tsl_js = (
        "import * as THREE from 'three/webgpu';\n"
        "import { pass, renderOutput, texture3D, uniform } from 'three/tsl';\n"
        "import { LUTCubeLoader } from 'three/addons/loaders/LUTCubeLoader.js';\n"
        "import { lut3D } from 'three/addons/tsl/display/Lut3DNode.js';\n\n"
        "renderer.toneMapping = THREE.AgXToneMapping;\n"
        f"renderer.toneMappingExposure = {three_exp};\n"
        f"const lut = await new LUTCubeLoader().loadAsync('./{cube_filename}');\n"
        "const scenePass = pass(scene, camera);\n"
        "const postProcessing = new THREE.PostProcessing(renderer);\n"
        "postProcessing.outputColorTransform = false;\n"
        f"postProcessing.outputNode = lut3D(renderOutput(scenePass), texture3D(lut.texture3D), {lut_size}, uniform(1.0));\n"
    )

    snippets_json = {
        "schema": "distilled-engine-snippets/v1",
        "title": safe_title,
        "lut_file": cube_filename,
        "lut_size": int(lut_size),
        "lut_color_space": "display sRGB [0, 1] (apply post-AgX tone mapping)",
        "warm_shift_enabled": bool(grade_params.warm_shift),
        "blender_ocio_config_look": blender_ocio_yaml,
        "blender_compositor_and_lights_python": blender_comp_py,
        "threejs_lut_cube_loader_webgl2": threejs_webgl2_js,
        "threejs_webgpu_tsl_lut3d": threejs_webgpu_tsl_js,
    }

    # Standalone syntax-checked ES module JS snippet file
    light_params_js = json.dumps(
        {
            "title": safe_title,
            "lutFile": cube_filename,
            "lutSize": int(lut_size),
            "toneMapping": "AgXToneMapping",
            "toneMappingExposure": three_exp,
            "envMapIntensityMultiplier": env_mult,
            "exposureEvDelta": ev_delta,
            "saturationCeiling": stage2["engine_native_adjustments"]["saturation_ceiling"],
            "lights": stage1["threejs_recommendations"]["lights"] if stage1 else {},
        },
        indent=2,
    )

    standalone_js = f"""// Drop-in Three.js WebGPU (TSL lut3D) & WebGL2 (LUTPass) Distilled Look Integration
// Generated by distill_look_to_engine.py — static {lut_size}^3 .cube LUT (<0.1 ms GPU cost)

import * as THREE from 'three/webgpu';
import {{ pass, renderOutput, texture3D, uniform }} from 'three/tsl';
import {{ LUTCubeLoader }} from 'three/addons/loaders/LUTCubeLoader.js';
import {{ lut3D }} from 'three/addons/tsl/display/Lut3DNode.js';
import {{ LUTPass }} from 'three/addons/postprocessing/LUTPass.js';

export const DISTILLED_ENGINE_PARAMS = {light_params_js};

/**
 * 10-line WebGPU TSL PostProcessing setup with native AgX + static {lut_size}^3 .cube LUT.
 */
export async function setupDistilledLookWebGPU(renderer, scene, camera, lutUrl = './{cube_filename}') {{
  renderer.toneMapping = THREE.AgXToneMapping;
  renderer.toneMappingExposure = DISTILLED_ENGINE_PARAMS.toneMappingExposure;
  scene.environmentIntensity = (scene.environmentIntensity ?? 1.0) * DISTILLED_ENGINE_PARAMS.envMapIntensityMultiplier;

  const lut = await new LUTCubeLoader().loadAsync(lutUrl);
  const intensity = uniform(1.0);
  const scenePass = pass(scene, camera);
  const postProcessing = new THREE.PostProcessing(renderer);
  postProcessing.outputColorTransform = false;
  postProcessing.outputNode = lut3D(renderOutput(scenePass), texture3D(lut.texture3D), lut.size, intensity);
  return {{ postProcessing, lut, intensity }};
}}

/**
 * WebGL2 EffectComposer fallback using LUTCubeLoader + LUTPass (place after OutputPass).
 */
export async function createDistilledLutPassWebGL2(lutUrl = './{cube_filename}', intensity = 1.0) {{
  const lut = await new LUTCubeLoader().loadAsync(lutUrl);
  return new LUTPass({{ lut: lut.texture3D, intensity }});
}}
"""
    return snippets_json, standalone_js


def _load_font(size: int, bold: bool = False, mono: bool = False) -> ImageFont.ImageFont:
    candidates: list[str] = []
    if mono:
        candidates += [
            r"C:\Windows\Fonts\consolab.ttf" if bold else r"C:\Windows\Fonts\consola.ttf",
            r"C:\Windows\Fonts\lucon.ttf",
        ]
    elif bold:
        candidates += [r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf"]
    else:
        candidates += [r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\arial.ttf"]
    for fp in candidates:
        if Path(fp).is_file():
            try:
                return ImageFont.truetype(fp, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def render_proof_sheet(
    raw_srgb: np.ndarray,
    lut_srgb: np.ndarray,
    ref_srgb: np.ndarray,
    lut_bgr: np.ndarray,
    verification: dict[str, Any],
    stage1: dict[str, Any] | None,
    stage2: dict[str, Any],
    out_png: Path,
    *,
    title: str = "Distilled_Look",
) -> Path:
    """Render lut_preview_ab.png: Raw | .cube LUT Applied | Target Ref + grey ramp + histogram + curve."""
    pad = 16
    panel_w = 624
    aspect = raw_srgb.shape[0] / max(raw_srgb.shape[1], 1)
    panel_h = int(round(panel_w * aspect))
    header_h = 46
    cap_h = 44
    ramp_h = 92
    plot_h = 260

    canvas_w = pad * 4 + panel_w * 3
    canvas_h = header_h + cap_h + panel_h + pad + ramp_h + pad + plot_h + pad
    canvas = Image.new("RGB", (canvas_w, canvas_h), (14, 16, 21))
    draw = ImageDraw.Draw(canvas)

    f_title = _load_font(20, bold=True)
    f_sub = _load_font(13, mono=True)
    f_cap = _load_font(14, bold=True)
    f_small = _load_font(12, mono=True)

    # Top title banner
    mode_tag = "WARM-SHIFT ENABLED" if verification.get("warm_shift", False) else "COOL-NEUTRAL (--no-warm-shift)"
    draw.rectangle([0, 0, canvas_w, header_h], fill=(21, 25, 33))
    draw.text(
        (pad, 11),
        f"OFFLINE LOOK-TO-ENGINE .CUBE LUT PROOF  |  {title}  |  {verification['lut_size']}^3 ({verification['entry_count']:,} entries)  |  {mode_tag}",
        fill=(235, 240, 248),
        font=f_title,
    )
    ocio_t = f"  OCIO={verification['apply_benchmark_ocio_cpu_ms']:.0f}ms" if verification.get("apply_benchmark_ocio_cpu_ms") else ""
    badge_txt = (
        f"PASS  MAE={verification['agreement_vs_direct_mae_255']:.3f}/255  "
        f"|R-B|={verification['neutral_max_abs_r_minus_b']:.5f}  "
        f"NP={verification['apply_benchmark_numpy_cpu_ms']:.0f}ms{ocio_t}"
    )
    draw.text((canvas_w - 600, 15), badge_txt, fill=(92, 232, 158), font=f_sub)

    # Helper to compute quick caption stats
    def _panel_caption(img: np.ndarray) -> str:
        y = rec709_luma(img)
        p1, p50, p99 = np.percentile(y * 255.0, [1, 50, 99])
        sh = img[y <= np.percentile(y, 25)]
        br = float(sh[:, 2].mean() / max(sh[:, 0].mean(), 1e-5)) if sh.size else 1.0
        wclip = int(np.sum(np.min(img, axis=-1) >= 254.5 / 255.0))
        return f"P1/P50/P99: {p1:.1f}/{p50:.1f}/{p99:.1f}  |  Shadow B/R: {br:.3f}  |  ClipW: {wclip}"

    panels = [
        ("1. RAW RENDER (AgX Display)", raw_srgb, (148, 163, 184)),
        (f"2. .CUBE LUT APPLIED ({verification['lut_size']}^3 Trilinear)", lut_srgb, (56, 189, 248)),
        ("3. TARGET REFERENCE", ref_srgb, (251, 191, 36)),
    ]
    y_cap = header_h + 6
    y_img = header_h + cap_h
    for idx, (label, arr, accent) in enumerate(panels):
        x0 = pad + idx * (panel_w + pad)
        draw.rectangle([x0, y_cap, x0 + panel_w, y_img - 2], fill=(22, 26, 35), outline=(45, 52, 68))
        draw.rectangle([x0, y_cap, x0 + 5, y_img - 2], fill=accent)
        draw.text((x0 + 12, y_cap + 3), label, fill=accent, font=f_cap)
        draw.text((x0 + 12, y_cap + 21), _panel_caption(arr), fill=(195, 204, 218), font=f_small)

        u8 = np.clip(np.rint(arr * 255.0), 0, 255).astype(np.uint8)
        pil_p = Image.fromarray(u8).resize((panel_w, panel_h), Image.Resampling.LANCZOS)
        canvas.paste(pil_p, (x0, y_img))
        draw.rectangle([x0, y_img, x0 + panel_w - 1, y_img + panel_h - 1], outline=(52, 60, 76))

    # Middle strip: 33-step Neutral Grey-Ramp Verification Strip
    y_ramp = y_img + panel_h + pad
    ramp_x0 = pad
    ramp_w = canvas_w - 2 * pad
    draw.rectangle([ramp_x0, y_ramp, ramp_x0 + ramp_w, y_ramp + ramp_h], fill=(20, 24, 32), outline=(45, 52, 68))
    draw.text(
        (ramp_x0 + 12, y_ramp + 6),
        (
            f"{lut_bgr.shape[0]}-STEP NEUTRAL GREY RAMP  (Top: Linear Input 0..1  |  Bottom: .cube LUT Output)   "
            f"Monotonic: {'PASS' if verification['neutral_diagonal_strictly_monotonic'] else 'FAIL'} "
            f"(min dY={verification['neutral_min_luma_step']:+.4f})   "
            f"Neutral max|R-B|={verification['neutral_max_abs_r_minus_b']:.6f}"
        ),
        fill=(210, 222, 238),
        font=f_small,
    )

    n = lut_bgr.shape[0]
    diag = lut_bgr[np.arange(n), np.arange(n), np.arange(n)]
    bar_x0 = ramp_x0 + 12
    bar_w = ramp_w - 24
    bar_y0 = y_ramp + 28
    bar_h_each = 24
    for i in range(n):
        sx0 = bar_x0 + int(round(i * bar_w / n))
        sx1 = bar_x0 + int(round((i + 1) * bar_w / n))
        v_in = int(round((i / max(n - 1, 1)) * 255.0))
        v_out = tuple(int(np.clip(round(float(c) * 255.0), 0, 255)) for c in diag[i])
        draw.rectangle([sx0, bar_y0, sx1 - 1, bar_y0 + bar_h_each - 1], fill=(v_in, v_in, v_in))
        draw.rectangle([sx0, bar_y0 + bar_h_each + 2, sx1 - 1, bar_y0 + 2 * bar_h_each + 1], fill=v_out)
    draw.rectangle([bar_x0, bar_y0, bar_x0 + bar_w, bar_y0 + 2 * bar_h_each + 1], outline=(72, 82, 100))
    for pct in (0, 25, 50, 75, 100):
        tx = bar_x0 + int(round((pct / 100.0) * (bar_w - 24)))
        draw.text((tx, bar_y0 + 2 * bar_h_each + 4), f"{pct}%", fill=(150, 162, 180), font=f_small)

    # Bottom Row: Left = Luminance Histogram, Middle = Neutral Transfer Curve, Right = Engine Params Card
    y_bot = y_ramp + ramp_h + pad
    box_w = panel_w

    # --- Box 1: Luminance Histogram ---
    hx0 = pad
    draw.rectangle([hx0, y_bot, hx0 + box_w, y_bot + plot_h], fill=(20, 24, 32), outline=(45, 52, 68))
    draw.text((hx0 + 12, y_bot + 8), "LUMINANCE HISTOGRAM (0..255)", fill=(226, 232, 240), font=f_cap)
    draw.text((hx0 + 275, y_bot + 10), "Raw (Slate) | LUT (Cyan) | Ref (Amber)", fill=(155, 168, 188), font=f_small)

    px0, py0, pw, ph = hx0 + 24, y_bot + 36, box_w - 40, plot_h - 60
    draw.rectangle([px0, py0, px0 + pw, py0 + ph], fill=(12, 14, 19), outline=(42, 48, 62))
    for gx in range(1, 4):
        xx = px0 + int(pw * gx / 4)
        draw.line([(xx, py0), (xx, py0 + ph)], fill=(28, 33, 44), width=1)

    bins = 128
    h_raw, _ = np.histogram(rec709_luma(raw_srgb), bins=bins, range=(0.0, 1.0), density=True)
    h_lut, _ = np.histogram(rec709_luma(lut_srgb), bins=bins, range=(0.0, 1.0), density=True)
    h_ref, _ = np.histogram(rec709_luma(ref_srgb), bins=bins, range=(0.0, 1.0), density=True)
    h_max = float(max(np.percentile(h_raw, 98), np.percentile(h_lut, 98), np.percentile(h_ref, 98), 1e-3)) * 1.15

    def _hist_pts(hist: np.ndarray) -> list[tuple[int, int]]:
        pts = []
        for i, v in enumerate(hist):
            x = px0 + int(round((i + 0.5) / bins * pw))
            y = py0 + ph - int(round(min(float(v) / h_max, 1.0) * (ph - 4)))
            pts.append((x, y))
        return pts

    draw.line(_hist_pts(h_raw), fill=(130, 145, 168), width=2)
    draw.line(_hist_pts(h_ref), fill=(245, 184, 52), width=2)
    draw.line(_hist_pts(h_lut), fill=(56, 189, 248), width=3)
    draw.text((px0, py0 + ph + 4), "0", fill=(140, 150, 168), font=f_small)
    draw.text((px0 + pw // 2 - 12, py0 + ph + 4), "128", fill=(140, 150, 168), font=f_small)
    draw.text((px0 + pw - 22, py0 + ph + 4), "255", fill=(140, 150, 168), font=f_small)

    # --- Box 2: Neutral Tone Transfer Curve ---
    cx0 = pad * 2 + box_w
    draw.rectangle([cx0, y_bot, cx0 + box_w, y_bot + plot_h], fill=(20, 24, 32), outline=(45, 52, 68))
    draw.text((cx0 + 12, y_bot + 8), "NEUTRAL TRANSFER CURVE (Y_in -> Y_out)", fill=(226, 232, 240), font=f_cap)

    cpx0, cpy0, cpw, cph = cx0 + 40, y_bot + 36, box_w - 64, plot_h - 60
    draw.rectangle([cpx0, cpy0, cpx0 + cpw, cpy0 + cph], fill=(12, 14, 19), outline=(42, 48, 62))
    for g in range(1, 4):
        gx = cpx0 + int(cpw * g / 4)
        gy = cpy0 + int(cph * g / 4)
        draw.line([(gx, cpy0), (gx, cpy0 + cph)], fill=(28, 33, 44), width=1)
        draw.line([(cpx0, gy), (cpx0 + cpw, gy)], fill=(28, 33, 44), width=1)
    # Identity diagonal
    draw.line([(cpx0, cpy0 + cph), (cpx0 + cpw, cpy0)], fill=(90, 100, 118), width=1)
    # RGB curves along diagonal (overlap identically when --no-warm-shift)
    for ch, col, w_line in ((0, (248, 113, 113), 2), (2, (96, 165, 250), 2), (1, (74, 222, 128), 2)):
        cpts = []
        for i in range(n):
            tx = cpx0 + int(round((i / max(n - 1, 1)) * cpw))
            ty = cpy0 + cph - int(round(float(diag[i, ch]) * cph))
            cpts.append((tx, ty))
        draw.line(cpts, fill=col, width=w_line)
    # Luma curve on top in bright white/cyan
    lpts = [
        (cpx0 + int(round((i / max(n - 1, 1)) * cpw)), cpy0 + cph - int(round(float(rec709_luma(diag[i])) * cph)))
        for i in range(n)
    ]
    draw.line(lpts, fill=(224, 242, 254), width=2)
    draw.text((cpx0, cpy0 + cph + 4), f"Toe: {diag[0, 0]:.3f}", fill=(160, 174, 194), font=f_small)
    draw.text((cpx0 + cpw - 110, cpy0 + cph + 4), f"Peak: {diag[-1, 0]:.3f}", fill=(160, 174, 194), font=f_small)

    # --- Box 3: Distilled Engine Parameter Summary Card ---
    tx0 = pad * 3 + box_w * 2
    draw.rectangle([tx0, y_bot, tx0 + box_w, y_bot + plot_h], fill=(20, 24, 32), outline=(45, 52, 68))
    draw.text((tx0 + 12, y_bot + 8), "DISTILLED ENGINE PARAMETERS & DIAGNOSTICS", fill=(226, 232, 240), font=f_cap)

    adj = stage2["engine_native_adjustments"]
    lines_card = [
        f"Exposure EV delta : {adj['exposure_ev_delta']:+.3f} EV",
        f"Saturation cap    : {adj['saturation_ceiling']:.3f} (scale {adj['saturation_scale_factor']:.3f})",
        f"Shadow status     : {adj['shadow_neutral_status']}",
        f"Specular headroom : {adj['specular_headroom_status']}",
        f"Micro-contrast    : {adj['micro_contrast_ratio']:.3f}x vs ref",
        f"OCIO cross-check  : {'PASS (err ' + str(verification['ocio_crosscheck_max_err']) + ')' if verification['ocio_crosscheck_available'] else 'N/A'}",
    ]
    if stage1 and stage1.get("enabled"):
        lines_card.append("--- Stage 1 Lightgroup Multipliers ---")
        for g, info in list(stage1["per_group"].items())[:5]:
            lines_card.append(
                f"  {g:<10s} : {info['intensity_multiplier']:.3f}x  dK={info['kelvin_delta']:+5.0f}K  ({info['hex_tint']})"
            )
    else:
        lines_card.append("--- Stage 1 Lightgroups: not supplied ---")

    cy = y_bot + 36
    for ln in lines_card:
        col = (92, 232, 158) if "PASS" in ln or "OK" in ln or "PRESERVED" in ln else (210, 220, 235)
        if ln.startswith("---"):
            col = (251, 191, 36)
        draw.text((tx0 + 14, cy), ln, fill=col, font=f_small)
        cy += 19

    out_png = Path(out_png)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(str(out_png), format="PNG", compress_level=6)
    return out_png


# ---------------------------------------------------------------------------
# Full Pipeline & CLI
# ---------------------------------------------------------------------------


def run_distillation(
    *,
    render_path: Path,
    ref_path: Path,
    out_dir: Path,
    lg_exr_path: Path | None = None,
    lut_size: int = 33,
    warm_shift: bool = False,
    strength: float = 1.0,
    title: str = "Distilled_Look",
    ev: float = Film.ev,
    look: str = Film.look,
    ocio_config: Path | None = None,
    lg_variants: int = 64,
) -> dict[str, Any]:
    """Execute all 4 offline look-to-engine distillation stages and emit artifacts."""
    t_all0 = time.perf_counter()
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    # Load render & target reference
    loaded = load_render_and_ref(render_path, ref_path, ev=ev, look=look, ocio_config=ocio_config)
    render_srgb = loaded["render_srgb"]
    render_linear = loaded["render_linear"]
    ref_srgb = loaded["ref_srgb"]

    # Stage 1: Lightgroup distillation (when --lg-exr provided)
    stage1: dict[str, Any] | None = None
    if lg_exr_path is not None:
        lg_data = load_lightgroup_data(Path(lg_exr_path))
        stage1 = distill_lightgroups(lg_data, ref_srgb, warm_shift=warm_shift, variants=lg_variants)

    # Stage 2: Native Material / Exposure Diagnostic Audit
    stage2 = audit_material_exposure(render_srgb, ref_srgb, render_linear=render_linear, warm_shift=warm_shift)

    # Stage 3: Restrained Monotonic N^3 Adobe .cube 3D LUT Generation & Verification
    grade_params = fit_distilled_grade(render_srgb, ref_srgb, warm_shift=warm_shift, strength=strength)
    lut_table = generate_cube_lut_table(grade_params, size=lut_size)
    cube_path = out_dir / "distilled_look.cube"
    write_cube_lut(
        cube_path,
        lut_table,
        title=title,
        comments=[
            f"Source render: {Path(render_path).name} ({loaded['view_backend']})",
            f"Target ref: {Path(ref_path).name}",
            f"warm_shift={warm_shift}, strength={strength:.3f}",
        ],
    )
    verification, parsed_lut, lut_applied_srgb = verify_cube_lut(
        cube_path, render_srgb, grade_params, expected_size=lut_size, warm_shift=warm_shift
    )

    # Post-LUT summary stats
    post_lut_stats = _zone_and_chroma_stats(lut_applied_srgb)

    # Stage 4: Engine integration snippets & visual proof sheet
    snippets_json, webgpu_js = build_engine_snippets(
        title=title,
        cube_filename=cube_path.name,
        lut_size=lut_size,
        stage1=stage1,
        stage2=stage2,
        grade_params=grade_params,
    )
    snippets_path = out_dir / "engine_snippets.json"
    snippets_path.write_text(json.dumps(snippets_json, indent=2) + "\n", encoding="utf-8")

    js_path = out_dir / "apply_lut_webgpu_snippet.js"
    js_path.write_text(webgpu_js, encoding="utf-8")

    proof_png = out_dir / "lut_preview_ab.png"
    render_proof_sheet(
        render_srgb,
        lut_applied_srgb,
        ref_srgb,
        parsed_lut,
        verification,
        stage1,
        stage2,
        proof_png,
        title=title,
    )

    total_sec = round(time.perf_counter() - t_all0, 3)
    params_doc = {
        "schema": "distilled-look-to-engine/v1",
        "title": _sanitize_cube_title(title),
        "inputs": {
            "render": str(Path(render_path).resolve()),
            "ref": str(Path(ref_path).resolve()),
            "lg_exr": str(Path(lg_exr_path).resolve()) if lg_exr_path else None,
            "input_mode": loaded["input_mode"],
            "view_backend": loaded["view_backend"],
            "resolution": loaded["resolution"],
            "ref_native_resolution": loaded["ref_native_resolution"],
        },
        "options": {
            "lut_size": int(lut_size),
            "warm_shift": bool(warm_shift),
            "strength": float(strength),
        },
        "stage1_lighting_distillation": stage1 if stage1 is not None else {"enabled": False},
        "stage2_material_exposure_audit": stage2,
        "stage3_cube_lut": {
            "grade_params": grade_params.to_dict(),
            "verification": verification,
            "post_lut_stats": post_lut_stats,
        },
        "stage4_artifacts": {
            "cube_lut": str(cube_path),
            "engine_params_json": str(out_dir / "distilled_engine_params.json"),
            "engine_snippets_json": str(snippets_path),
            "webgpu_snippet_js": str(js_path),
            "preview_ab_png": str(proof_png),
        },
        "total_runtime_sec": total_sec,
    }
    params_path = out_dir / "distilled_engine_params.json"
    params_path.write_text(json.dumps(params_doc, indent=2) + "\n", encoding="utf-8")
    return params_doc


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Offline Look-to-Engine Parameter & Native 33^3 Adobe .cube LUT Distiller (pure CPU)"
    )
    p.add_argument("--render", required=True, type=Path, help="Input render (.png display sRGB or linear .exr)")
    p.add_argument("--ref", required=True, type=Path, help="Target photographic/concept reference image")
    p.add_argument("--out", required=True, type=Path, help="Output directory for .cube, JSON, JS, and preview PNG")
    p.add_argument("--lg-exr", default=None, type=Path, help="Optional multi-layer Lightgroup EXR (or .npz passes)")
    p.add_argument("--lut-size", type=int, default=33, help="3D LUT cube resolution per axis (default: 33)")
    p.add_argument(
        "--warm-shift",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Allow subtle warm/cool shadow split (default: --no-warm-shift to strictly preserve cool-neutral shadows)",
    )
    p.add_argument("--strength", type=float, default=1.0, help="Look distillation strength in [0.0, 1.0] (default: 1.0)")
    p.add_argument("--title", default="Distilled_Look", help="LUT TITLE metadata string")
    p.add_argument("--ev", type=float, default=Film.ev, help=f"Exposure EV for linear EXR AgX transform (default: {Film.ev})")
    p.add_argument("--look", default=Film.look, help=f"AgX OCIO look for linear EXR (default: {Film.look!r})")
    p.add_argument("--ocio-config", default=None, type=Path, help="Optional explicit Blender config.ocio path")
    p.add_argument("--lg-variants", type=int, default=64, help="Stage 1 Halton sweep variants (default: 64)")
    return p


def main(argv: list[str] | None = None) -> int:
    cv2.setNumThreads(4)
    args = build_parser().parse_args(argv)
    res = run_distillation(
        render_path=args.render,
        ref_path=args.ref,
        out_dir=args.out,
        lg_exr_path=args.lg_exr,
        lut_size=args.lut_size,
        warm_shift=args.warm_shift,
        strength=args.strength,
        title=args.title,
        ev=args.ev,
        look=args.look,
        ocio_config=args.ocio_config,
        lg_variants=args.lg_variants,
    )
    summary = {
        "title": res["title"],
        "total_runtime_sec": res["total_runtime_sec"],
        "stage1_enabled": res["stage1_lighting_distillation"]["enabled"],
        "stage2_adjustments": res["stage2_material_exposure_audit"]["engine_native_adjustments"],
        "stage3_verification": res["stage3_cube_lut"]["verification"],
        "artifacts": res["stage4_artifacts"],
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
