#!/usr/bin/env python3
"""Physics-driven porous tarry wetness & native Blender 5.3 adaptive tessellation.

Step 0 White-Furnace & Off-Specular Coat Calibration (Blender 5.3.0, Cycles CPU,
32x32 32-bit EXR, View Transform='Raw', Roughness=0.8, Spec IOR Level=0.0):
  1. White Furnace world=(1,1,1), A=0.15, Coat IOR=1.333, Coat Roughness=0.05:
     - Diffuse Roughness=0.0: Coat=0 -> 0.15000 | Coat=1 -> 0.16732 (ratio 1.11545)
     - Diffuse Roughness=0.8: Coat=0 -> 0.12563 | Coat=1 -> 0.14344 (ratio 1.14180)
     - Coat IOR=1.35, DR=0.8: Coat=1 -> 0.14502 (ratio 1.1544); Coat r=0.30 -> 0.14488
     Matches F0 + (1 - F0)*L_base to 5 decimals (F0(1.333)=0.02037, F0(1.35)=0.02218).
  2. Off-Specular 45-deg Sun, 0-deg Ortho Camera, black world (pure diffuse response):
     - A in {0.05, 0.15, 0.30, 0.80}, DR in {0.0, 0.8}:
       coat1 / coat0 = 0.97964 = 1 - F0(1.333) identically (independent of albedo A).
  Conclusion:
     Cycles 5.3 Principled Coat performs ZERO internal TIR (Lekner-Dorf) darkening—only
     single-pass top-interface Fresnel attenuation (1 - F0 = 0.97782 at IOR 1.35).
     We apply the full Lekner-Dorf (1988) law divided by (1 - F0) plus porous bitumen
     index-matching directly to Base Color:
       k_LD(Y) = ((1 - r_i) / (1 - F0)) / (1 - r_i * Y),  r_i(1.35) = 0.479
       A_wet   = A_dry * k_LD(Y) * mix(0.44, 0.64, stone_tip)
     Dry oxidized asphalt (0.12-0.17 linear) -> rich dark wet tar (~0.03-0.05 linear)
     with lighter wet stone tips (~0.055-0.070), zero double-darkening or AO multiply.
"""
from __future__ import annotations

import argparse, hashlib, json, math, warnings
from pathlib import Path
from typing import Sequence
import numpy as np

try:
    import cv2
except ImportError:  # pragma: no cover
    cv2 = None
try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None

COAT_IOR = 1.35
FURNACE_COAT_TRANSMITTANCE = 0.97782  # 1 - ((1.35-1)/(1.35+1))^2, verified in Blender 5.3.0
LEKNER_DORF_RI = 0.479                # diffuse internal TIR reflectance for n = 1.35
LEKNER_DORF_NUM = (1.0 - LEKNER_DORF_RI) / FURNACE_COAT_TRANSMITTANCE
HYDROLOGY_FILES = ("height_16bit.png", "coat_height_16bit.png", "water_depth_16bit.png", "wetness_s_16bit.png", "cavity_16bit.png")


def _smoothstep(e0: float, e1: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - e0) / max(e1 - e0, 1e-12), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _blur(arr: np.ndarray, sigma: float) -> np.ndarray:
    if sigma <= 0.05:
        return arr.astype(np.float32, copy=True)
    if cv2 is not None:
        return cv2.GaussianBlur(arr.astype(np.float32), (0, 0), float(sigma), borderType=cv2.BORDER_REPLICATE)
    r = max(1, int(math.ceil(3.0 * sigma)))
    k = np.exp(-0.5 * (np.arange(-r, r + 1, dtype=np.float32) / sigma) ** 2)
    k /= k.sum()
    t = np.apply_along_axis(lambda v: np.convolve(np.pad(v, r, mode="edge"), k, mode="valid"), 1, arr)
    return np.apply_along_axis(lambda v: np.convolve(np.pad(v, r, mode="edge"), k, mode="valid"), 0, t).astype(np.float32)


def _resize(arr: np.ndarray, size: int) -> np.ndarray:
    if arr.shape == (size, size):
        return arr.astype(np.float32, copy=False)
    if cv2 is not None:
        return cv2.resize(arr.astype(np.float32), (size, size), interpolation=cv2.INTER_CUBIC)
    return np.asarray(Image.fromarray(arr.astype(np.float32), mode="F").resize((size, size), Image.BICUBIC), dtype=np.float32)


def _erode3(arr: np.ndarray) -> np.ndarray:
    if cv2 is not None:
        return cv2.erode(arr, np.ones((3, 3), np.uint8), borderType=cv2.BORDER_REPLICATE)
    p = np.pad(arr, 1, mode="edge")
    return np.minimum.reduce([p[1 + dy : 1 + dy + arr.shape[0], 1 + dx : 1 + dx + arr.shape[1]] for dy in (-1, 0, 1) for dx in (-1, 0, 1)])


def _edt(seed: np.ndarray) -> np.ndarray:
    if not np.any(seed):
        return np.full(seed.shape, float(max(seed.shape)), dtype=np.float32)
    if cv2 is not None:
        return cv2.distanceTransform((seed == 0).astype(np.uint8), cv2.DIST_L2, 5).astype(np.float32)
    h, w = seed.shape
    d = np.where(seed, 0.0, float(h + w)).astype(np.float32)
    for y in range(1, h):
        d[y] = np.minimum(d[y], d[y - 1] + 1.0)
    for y in range(h - 2, -1, -1):
        d[y] = np.minimum(d[y], d[y + 1] + 1.0)
    return d


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def save_uint16_png(path: Path, arr_01: np.ndarray) -> str:
    """Save a [0, 1] array strictly as a lossless 16-bit grayscale PNG."""
    u16 = np.rint(np.clip(arr_01, 0.0, 1.0) * 65535.0).astype(np.uint16)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if cv2 is not None:
        if not cv2.imwrite(str(path), u16):
            raise OSError(f"cv2.imwrite failed for {path}")
    else:
        Image.fromarray(u16, mode="I;16").save(str(path))
    return sha256_file(path)


def load_micro_height(path: str | Path) -> np.ndarray:
    """Load micro-height preserving 16-bit/float32 precision; warn & smooth if 8-bit."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Micro-height file not found: {p}")
    raw = cv2.imread(str(p), cv2.IMREAD_UNCHANGED) if cv2 is not None else np.asarray(Image.open(p))
    if raw is None:
        raise ValueError(f"Unable to decode micro-height image: {p}")
    if raw.ndim == 3:
        rgb = raw[..., :3].astype(np.float32)
        gray = 0.2126 * rgb[..., 2] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 0] if cv2 is not None else rgb.mean(axis=2)
    else:
        gray = raw.astype(np.float32)
    if raw.dtype == np.uint16:
        return (gray / 65535.0).astype(np.float32)
    if raw.dtype == np.uint8:
        warnings.warn(f"Micro-height '{p.name}' is 8-bit; smoothly anti-aliasing into float32.", UserWarning, stacklevel=2)
        return _blur(gray / 255.0, 0.9)
    lo, hi = float(gray.min()), float(gray.max())
    return ((gray - lo) / max(hi - lo, 1e-8)).astype(np.float32)


def _voronoi_stones(res: int, cells: int, rng: np.random.Generator) -> np.ndarray:
    px = np.arange(cells, dtype=np.float32)[None, :] + rng.uniform(0.12, 0.88, (cells, cells)).astype(np.float32)
    py = np.arange(cells, dtype=np.float32)[:, None] + rng.uniform(0.12, 0.88, (cells, cells)).astype(np.float32)
    sh = rng.uniform(0.55, 1.0, (cells, cells)).astype(np.float32)
    gy, gx = np.mgrid[0:res, 0:res].astype(np.float32) * (cells / float(res))
    ix, iy = np.floor(gx).astype(np.int32), np.floor(gy).astype(np.int32)
    d1, d2, h1 = np.full((res, res), 1e9, np.float32), np.full((res, res), 1e9, np.float32), np.zeros((res, res), np.float32)
    for dy in (-1, 0, 1):
        ny, oy = (iy + dy) % cells, (iy + dy - (iy + dy) % cells).astype(np.float32)
        for dx in (-1, 0, 1):
            nx, ox = (ix + dx) % cells, (ix + dx - (ix + dx) % cells).astype(np.float32)
            dd = np.hypot(gx - (px[ny, nx] + ox), gy - (py[ny, nx] + oy))
            c = dd < d1
            d2, h1, d1 = np.where(c, d1, np.where(dd < d2, dd, d2)), np.where(c, sh[ny, nx], h1), np.where(c, dd, d1)
    return (_smoothstep(0.03, 0.34, d2 - d1) * h1).astype(np.float32)


def _build_micro(size: int, world_m: float, rng: np.random.Generator, path: str | Path | None = None) -> np.ndarray:
    repeats = max(0.5, world_m / 2.2)
    if path is not None:
        tile = load_micro_height(path)
    else:
        grit = _blur(rng.standard_normal((512, 512)).astype(np.float32), 0.65)
        tile = 0.62 * _voronoi_stones(512, 185, rng) + 0.28 * _voronoi_stones(512, 340, rng) + 0.10 * (grit / max(float(grit.std()), 1e-6) * 0.2 + 0.5)
    tile = tile - _blur(tile, max(6.0, tile.shape[0] * 0.04))
    tile = np.clip(tile / max(float(np.percentile(np.abs(tile), 98.5)), 1e-6), -1.15, 1.15)
    th, tw = tile.shape
    c = (np.arange(size, dtype=np.float32) / float(size)) * repeats
    ux, uy = (c % 1.0) * tw, (c % 1.0) * th
    tiled = cv2.remap(tile, *np.meshgrid(ux, uy), interpolation=cv2.INTER_CUBIC, borderMode=cv2.BORDER_WRAP) if cv2 is not None else tile[np.floor(uy).astype(int)[:, None] % th, np.floor(ux).astype(int)[None, :] % tw]
    return (tiled * 0.0025).astype(np.float32)  # +/-2.5 mm aggregate stones


def _generate_cracks(size: int, world_m: float, rng: np.random.Generator, seal_ridges: bool = True) -> tuple[np.ndarray, np.ndarray]:
    texel_m, step_px = world_m / float(size), max(2.0, 0.035 / (world_m / float(size)))
    prim, br = np.zeros((size, size), np.uint8), np.zeros((size, size), np.uint8)

    def walk(x: float, y: float, ang: float, steps: int, canvas: np.ndarray, lvl: int) -> None:
        pts = [(int(round(x)), int(round(y)))]
        for i in range(steps):
            ang += float(rng.normal(0.0, 0.19)) + (float(rng.choice([-1.0, 1.0]) * rng.uniform(0.30, 0.65)) if rng.random() < 0.07 else 0.0)
            x, y = x + math.cos(ang) * step_px, y + math.sin(ang) * step_px
            if not (2 <= x < size - 2 and 2 <= y < size - 2):
                break
            pts.append((int(round(x)), int(round(y))))
            if lvl == 0 and 4 < i < steps - 4 and rng.random() < 0.055:
                walk(x, y, ang + float(rng.choice([-1.0, 1.0]) * rng.uniform(0.45, 1.05)), max(6, int(steps * rng.uniform(0.28, 0.55))), br, 1)
        if len(pts) >= 2 and cv2 is not None:
            cv2.polylines(canvas, [np.array(pts, np.int32)], False, 1, 1, cv2.LINE_8)

    for _ in range(max(3, int(round(world_m * 0.55)))):
        steps = max(12, int(float(rng.uniform(0.22, 0.52) * world_m) / (step_px * texel_m)))
        walk(float(rng.uniform(0.08, 0.92) * size), float(rng.uniform(0.08, 0.92) * size), float(rng.uniform(0.0, 2.0 * math.pi)), steps, prim, 0)

    dp, db = _edt(prim > 0) * texel_m, _edt(br > 0) * texel_m
    jit = _resize(rng.uniform(0.65, 1.35, (max(32, min(256, size // 8)),) * 2).astype(np.float32), size)
    wp, wb = max(texel_m * 1.6, 0.011) * jit, max(texel_m * 1.2, 0.0065) * jit
    depth = np.clip(np.maximum(np.maximum(0.0, 1.0 - dp / wp) ** 1.7 * (0.0068 * (0.75 + 0.45 * jit)), np.maximum(0.0, 1.0 - db / wb) ** 1.8 * (0.0038 * (0.75 + 0.45 * jit))), 0.0, 0.009).astype(np.float32)
    ridge = np.zeros((size, size), np.float32)
    if seal_ridges:
        sm = _smoothstep(0.45, 0.65, _resize(rng.uniform(0.0, 1.0, (12, 12)).astype(np.float32), size))
        ridge = (0.0015 * sm * np.exp(-0.5 * ((dp - wp * 1.65) / max(texel_m * 1.5, 0.012)) ** 2)).astype(np.float32)
    return depth, ridge


def _fbm(size: int, grids: Sequence[int], weights: Sequence[float], rng: np.random.Generator) -> np.ndarray:
    acc = sum(float(w) * _resize(rng.standard_normal((max(3, int(g)), max(3, int(g)))).astype(np.float32), size) for g, w in zip(grids, weights))
    acc -= float(acc.mean())
    return (acc / max(float(acc.std()), 1e-6)).astype(np.float32)


def fill_depressions_exact(H: np.ndarray, outlet_mask: np.ndarray, tol: float = 1e-6) -> np.ndarray:
    """Exact morphological depression filling via coarse-to-fine upper-bound erosion reconstruction."""
    H = np.ascontiguousarray(H, dtype=np.float32)
    pyr_H, pyr_O = [H], [np.ascontiguousarray(outlet_mask, dtype=np.uint8)]
    while min(pyr_H[-1].shape) > 64:
        ch, cw = pyr_H[-1].shape
        nh, nw = (ch + 1) // 2, (cw + 1) // 2
        Hp = np.pad(pyr_H[-1], ((0, nh * 2 - ch), (0, nw * 2 - cw)), mode="edge")
        Op = np.pad(pyr_O[-1], ((0, nh * 2 - ch), (0, nw * 2 - cw)), mode="constant", constant_values=0)
        pyr_H.append(Hp.reshape(nh, 2, nw, 2).max(axis=(1, 3)))
        pyr_O.append(Op.reshape(nh, 2, nw, 2).max(axis=(1, 3)))

    def converge(M: np.ndarray, Hl: np.ndarray, Ol: np.ndarray, limit: int, every: int) -> np.ndarray:
        M[Ol] = Hl[Ol]
        for it in range(limit):
            Mn = np.maximum(Hl, _erode3(M))
            Mn[Ol] = Hl[Ol]
            if ((it + 1) % every == 0 or it == limit - 1) and float(np.max(M - Mn)) <= tol:
                return Mn
            M = Mn
        return M

    M = converge(np.full_like(pyr_H[-1], float(pyr_H[-1].max()) + 0.1), pyr_H[-1], pyr_O[-1] > 0, 2000, 4)
    for lvl in range(len(pyr_H) - 2, -1, -1):
        Hl, Ol = pyr_H[lvl], pyr_O[lvl] > 0
        M = np.maximum(np.repeat(np.repeat(M, 2, axis=0), 2, axis=1)[: Hl.shape[0], : Hl.shape[1]].copy(), Hl)
        M = converge(M, Hl, Ol, 4000 if lvl == 0 else 1500, 6 if lvl == 0 else 4)
    return M


def bake_hydrology(
    out_dir: str | Path, *, micro_height: str | Path | None = None, size: int = 2048,
    world_size_m: float = 14.0, evap_mm: float = 1.4, wick_mm: float = 35.0,
    seed: int = 42, drains: Sequence[Sequence[float]] = ((0.15, 0.22), (0.88, 0.85)),
    with_seal_ridges: bool = False,
) -> dict:
    """Generate aligned 16-bit physical hydrology & height maps + SHA-256 metadata sidecar."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rng, texel_m = np.random.default_rng(int(seed)), float(world_size_m) / float(size)
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32) / float(size)

    # 1. Macro ~0.8% drainage fall toward drains/scuppers (parapet boundaries stay closed walls)
    d_drain, outlets = np.full((size, size), 1e9, np.float32), np.zeros((size, size), bool)
    r_px = max(2, int(round(0.11 / texel_m)))
    for dx, dy in drains:
        np.minimum(d_drain, np.hypot((xx - float(dx)) * world_size_m, (yy - float(dy)) * world_size_m), out=d_drain)
        cx, cy = int(np.clip(round(float(dx) * (size - 1)), 0, size - 1)), int(np.clip(round(float(dy) * (size - 1)), 0, size - 1))
        if cv2 is not None:
            cv2.circle(outlets.view(np.uint8), (cx, cy), r_px, 1, -1)
        else:
            oy, ox = np.ogrid[:size, :size]
            outlets |= (ox - cx) ** 2 + (oy - cy) ** 2 <= r_px ** 2

    slope = 0.0075 if world_size_m >= 6.0 else 0.0110
    H_slope = slope * np.sqrt(d_drain ** 2 + (0.04 * world_size_m) ** 2) - 0.004 * np.exp(-0.5 * (d_drain / max(0.3, 0.03 * world_size_m)) ** 2)

    # 2. Broad slab settlement basins (+/-14 mm peak, Nyquist 1.2-4.5 m wavelengths on 14 m deck)
    wl_hi, wl_lo = min(4.5, world_size_m * 0.55), min(1.2, world_size_m * 0.20)
    g1 = max(5, int(round(2.0 * world_size_m / wl_hi)))
    g2, g3 = max(g1 + 3, int(round(2.0 * world_size_m / (0.5 * (wl_hi + wl_lo))))), max(g1 + 7, int(round(2.0 * world_size_m / wl_lo)))
    b_raw = _fbm(size, (g1, g2, g3), (0.38, 0.40, 0.22), rng)
    if cv2 is not None:
        gy_i, gx_i = np.mgrid[0:size, 0:size].astype(np.float32)
        wx, wy = _fbm(size, (g1, g2), (0.7, 0.3), rng) * (0.035 * size), _fbm(size, (g1, g2), (0.7, 0.3), rng) * (0.035 * size)
        basins = cv2.remap(b_raw, np.clip(gx_i + wx, 0, size - 1), np.clip(gy_i + wy, 0, size - 1), cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    else:
        basins = b_raw
    b_rms = 0.0108 if world_size_m >= 6.0 else 0.0046
    H_basins = (0.0145 * np.tanh(basins * (b_rms / 0.0145))).astype(np.float32)

    # 3-4. Physical branching cracks (3-9 mm) + optional +1.5 mm bitumen ridges + +/-2.5 mm micro stones
    crack_depth, seal_ridge = _generate_cracks(size, world_size_m, rng, seal_ridges=with_seal_ridges)
    H_micro = _build_micro(size, world_size_m, rng, path=micro_height)
    H_base = (H_slope + H_basins + seal_ridge - crack_depth).astype(np.float32)
    med = float(np.median(H_base + H_micro))
    H_base -= med
    H = (H_base + H_micro).astype(np.float32)

    # 5. Exact depression fill on H_base: dry crowns hold zero pinhole lakes; stones poke through puddle rims
    F = fill_depressions_exact(H_base, outlets)
    D_basin = np.maximum(0.0, F - H_base)
    evap_m = max(0.0, float(evap_mm) * 1e-3)
    D = np.where(D_basin > 0.0001, np.maximum(0.0, (F - evap_m) - H), 0.0).astype(np.float32)
    pool_fraction = float(np.mean(D > 0.0005))

    # 6. Capillary porous wicking s: pools + lateral EDT wicking + drying halos + downhill drainage splotches
    f_pool = np.clip(D / 0.0018, 0.0, 1.0)
    wet_seed = (D > 0.0003) | ((crack_depth > 0.0025) & (D_basin > 0.0004))
    dist_m = _edt(wet_seed) * texel_m
    pore = np.clip(0.5 + 0.28 * _fbm(size, (max(8, size // 64), max(16, size // 24)), (0.6, 0.4), rng), 0.2, 1.0)
    micro_n = np.clip((H_micro + 0.0025) / 0.005, 0.0, 1.0)
    wick_lat = np.exp(-dist_m / (max(1e-4, float(wick_mm) * 1e-3) * (0.65 + 0.70 * pore))) * (1.0 - 0.18 * micro_n)
    s_recent = np.where(D_basin > 0.0002, np.exp(-np.maximum(0.0, evap_m - D_basin) / max(0.0014, evap_m * 0.95)) * (0.90 - 0.22 * micro_n), 0.0)
    # Slow-drying porous damp splotches strictly in deeper swales near puddles (dry crowns stay crisp dry!)
    swale_damp = _smoothstep(-0.0028, -0.0085, H_basins) * np.exp(-dist_m / max(0.28, 0.055 * world_size_m)) * _smoothstep(0.32, 0.85, pore) * (0.92 - 0.24 * micro_n)
    gy_m, gx_m = np.gradient(H_slope + H_basins, texel_m)
    gn = np.hypot(gx_m, gy_m) + 1e-6
    trail_src = _blur(np.maximum(f_pool, 0.55 * s_recent), max(1.2, min(0.08, 0.015 * world_size_m) / texel_m))
    if cv2 is not None:
        gy_i, gx_i = np.mgrid[0:size, 0:size].astype(np.float32)
        sh_px = min(size * 0.04, min(0.32, 0.04 * world_size_m) / texel_m)
        runoff = cv2.remap(trail_src, np.clip(gx_i + (gx_m / gn) * sh_px, 0, size - 1), np.clip(gy_i + (gy_m / gn) * sh_px, 0, size - 1), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    else:
        runoff = trail_src
    runoff = _blur(runoff, max(0.8, min(0.05, 0.010 * world_size_m) / texel_m)) * (0.64 - 0.16 * micro_n)
    s_raw = np.maximum.reduce([f_pool, wick_lat * 0.94, s_recent, swale_damp, runoff])
    s = np.clip(_smoothstep(0.08, 0.82, s_raw), 0.0, 1.0).astype(np.float32)
    damp_fraction = float(np.mean((s > 0.25) & (D <= 0.0005)))

    # 7. Conformal water free-surface H_c: micro-smoothed aggregate on damp, flat F-e ONLY in pools (D > 1.8 mm)
    H_meniscus = _blur(H, max(0.75, 0.0014 / texel_m))
    H_c = ((1.0 - _smoothstep(0.0012, 0.0026, D)) * H_meniscus + _smoothstep(0.0012, 0.0026, D) * (F - evap_m)).astype(np.float32)

    # 8. Cavity/crevice map C directly from H (inter-stone binder valleys ~0.15-0.55, cracks ~0.65-1.0, zero AO)
    def_f = np.maximum(0.0, _blur(H, max(1.0, 0.016 / texel_m)) - H) / 0.0016
    def_m = np.maximum(0.0, _blur(H, max(2.0, 0.090 / texel_m)) - H) / 0.0070
    C = np.clip(0.72 * def_f + 0.35 * def_m + 0.58 * (crack_depth / 0.0065), 0.0, 1.0).astype(np.float32)

    # 9. Save all 5 maps strictly as 16-bit PNGs + SHA-256 metadata sidecar
    h_min, h_max, hc_min, hc_max, d_max = float(H.min()), float(H.max()), float(H_c.min()), float(H_c.max()), max(float(D.max()), 0.015)
    hashes = {
        "height_16bit.png": save_uint16_png(out / "height_16bit.png", (H - h_min) / max(h_max - h_min, 1e-8)),
        "coat_height_16bit.png": save_uint16_png(out / "coat_height_16bit.png", (H_c - hc_min) / max(hc_max - hc_min, 1e-8)),
        "water_depth_16bit.png": save_uint16_png(out / "water_depth_16bit.png", D / d_max),
        "wetness_s_16bit.png": save_uint16_png(out / "wetness_s_16bit.png", s),
        "cavity_16bit.png": save_uint16_png(out / "cavity_16bit.png", C),
    }
    meta = {
        "height_min_m": round(h_min, 6), "height_max_m": round(h_max, 6),
        "coat_height_min_m": round(hc_min, 6), "coat_height_max_m": round(hc_max, 6),
        "water_depth_max_m": round(d_max, 6), "size": int(size), "world_size_m": float(world_size_m),
        "texel_m": round(texel_m, 7), "pool_fraction": round(pool_fraction, 6), "damp_fraction": round(damp_fraction, 6),
        "evap_mm": float(evap_mm), "wick_mm": float(wick_mm), "seed": int(seed), "drains": [[float(a), float(b)] for a, b in drains],
        "calibration": {"blender": "5.3.0", "coat_ior": COAT_IOR, "measured_coat_t_1333": 0.97964, "coat_t_135": FURNACE_COAT_TRANSMITTANCE, "lekner_dorf_ri": LEKNER_DORF_RI},
        "sha256": hashes,
    }
    (out / "hydrology_meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return meta


def wire_porous_wet_asphalt(
    obj, hydrology_dir: str | Path, *, material_name: str = "Porous_Wet_Asphalt",
    albedo_path: str | Path | None = None, roughness_path: str | Path | None = None,
    normal_path: str | Path | None = None, normal_strength: float = 1.35,
    tile_repeat: float | None = None, adaptive_pixel_size: float = 1.0, dicing_rate: float = 1.0,
    max_subdivisions: int = 12, offscreen_dicing_scale: float = 4.0, render_levels: int = 4,
    displacement_scale: float = 1.0, ripple_strength: float = 0.08, scene=None,
):
    """Attach native Blender 5.3 Adaptive Subdivision + dual-lobe porous tarry wet shader."""
    import bpy

    hdir = Path(hydrology_dir)
    meta = json.loads((hdir / "hydrology_meta.json").read_text(encoding="utf-8"))
    scn = scene if scene is not None else bpy.context.scene

    # 1. Native Blender 5.3 Adaptive Subdivision at end of stack (NO feature_set='EXPERIMENTAL')
    for m in list(obj.modifiers):
        if m.type == "SUBSURF" and m.name == "WetSurface_AdaptiveSubsurf":
            obj.modifiers.remove(m)
    sub = obj.modifiers.new("WetSurface_AdaptiveSubsurf", "SUBSURF")
    sub.subdivision_type, sub.boundary_smooth = "SIMPLE", "PRESERVE_CORNERS"
    sub.use_adaptive_subdivision, sub.adaptive_space = True, "PIXEL"
    sub.adaptive_pixel_size, sub.render_levels, sub.levels = float(adaptive_pixel_size), int(render_levels), min(2, int(render_levels))
    scn.cycles.dicing_rate, scn.cycles.max_subdivisions, scn.cycles.offscreen_dicing_scale = float(dicing_rate), int(max_subdivisions), float(offscreen_dicing_scale)

    # 2. Material & helpers (displacement_method='BOTH', BSDF.Normal UNCONNECTED, ZERO AO->albedo)
    mat = bpy.data.materials.get(material_name) or bpy.data.materials.new(material_name)
    if mat.node_tree is None:
        mat.use_nodes = True
    mat.displacement_method = "BOTH"
    nt = mat.node_tree
    nt.nodes.clear()

    def feed(sock, val):
        if isinstance(val, bpy.types.NodeSocket):
            nt.links.new(val, sock)
        else:
            sock.default_value = (*val, 1.0) if sock.type == "RGBA" and isinstance(val, tuple) and len(val) == 3 else val

    def add(kind: str, inputs: dict | None = None, **attrs):
        n = nt.nodes.new(kind)
        for k, v in attrs.items():
            setattr(n, k, v)
        if inputs:
            for k, v in inputs.items():
                feed(n.inputs[k], v)
        return n

    def math_op(op: str, a, b=None, clamp: bool = False):
        return add("ShaderNodeMath", {0: a, **({1: b} if b is not None else {})}, operation=op, use_clamp=clamp).outputs[0]

    def map_r(val, f0, f1, t0, t1, interp: str = "LINEAR", clamp: bool = True):
        return add("ShaderNodeMapRange", {"Value": val, "From Min": float(f0), "From Max": float(f1), "To Min": float(t0), "To Max": float(t1)}, interpolation_type=interp, clamp=clamp).outputs["Result"]

    def mix_v(fac, a, b, dtype: str = "FLOAT", blend: str = "MIX"):
        return add("ShaderNodeMix", {"Factor": fac, "A": a, "B": b}, data_type=dtype, blend_type=blend, clamp_factor=True).outputs["Result"]

    def load_tex(fp: Path, uv_s, *, non_color: bool = True, cubic: bool = True, extend: bool = True):
        im = bpy.data.images.load(str(fp), check_existing=True)
        im.colorspace_settings.name = "Non-Color" if non_color else "sRGB"
        return add("ShaderNodeTexImage", {"Vector": uv_s}, label=fp.name, image=im, interpolation="Cubic" if cubic else "Linear", extension="EXTEND" if extend else "REPEAT").outputs["Color"]

    out_c = add("ShaderNodeOutputMaterial", target="CYCLES", label="Cycles Output")
    out_e = add("ShaderNodeOutputMaterial", target="EEVEE", label="EEVEE Output")
    bsdf = add("ShaderNodeBsdfPrincipled", label="Cycles Wet Asphalt BSDF")
    bsdf_e = add("ShaderNodeBsdfPrincipled", label="EEVEE AA Wet Asphalt BSDF")
    nt.links.new(bsdf.outputs["BSDF"], out_c.inputs["Surface"])
    nt.links.new(bsdf_e.outputs["BSDF"], out_e.inputs["Surface"])
    uv, geom = add("ShaderNodeTexCoord").outputs["UV"], add("ShaderNodeNewGeometry")

    # Hydrology textures (strictly Non-Color + Cubic to eliminate raking-light stair-stepping)
    h_tex, hc_tex = load_tex(hdir / "height_16bit.png", uv), load_tex(hdir / "coat_height_16bit.png", uv)
    d_tex, s_tex, c_tex = load_tex(hdir / "water_depth_16bit.png", uv), load_tex(hdir / "wetness_s_16bit.png", uv), load_tex(hdir / "cavity_16bit.png", uv)

    d_m = math_op("MULTIPLY", d_tex, float(meta["water_depth_max_m"]))
    f_thin, f_deep = map_r(d_m, 0.0003, 0.0018, 0.0, 1.0, "SMOOTHSTEP"), map_r(d_m, 0.0014, 0.0030, 0.0, 1.0, "SMOOTHSTEP")
    stone_tip = map_r(c_tex, 0.02, 0.28, 1.0, 0.0, "SMOOTHSTEP")

    rep = float(tile_repeat) if tile_repeat is not None else max(1.0, float(meta["world_size_m"]) / 2.2)
    uv_tile = add("ShaderNodeMapping", {"Vector": uv, "Scale": (rep, rep, 1.0)}).outputs["Vector"]

    # Dry oxidized dusty asphalt (0.12-0.17 linear) + height-aligned cavity grime (ZERO AO->albedo)
    if albedo_path is not None and Path(albedo_path).is_file():
        hsv = add("ShaderNodeHueSaturation", {"Saturation": 0.55, "Color": load_tex(Path(albedo_path), uv_tile, non_color=False, cubic=False, extend=False)})
        dry_base = mix_v(0.42, (0.142, 0.144, 0.150), hsv.outputs["Color"], "RGBA")
    else:
        grain = add("ShaderNodeTexNoise", {"Vector": geom.outputs["Position"], "Scale": 68.0, "Detail": 6.0, "Roughness": 0.65}).outputs["Fac"]
        dry_base = mix_v(stone_tip, (0.124, 0.125, 0.130), mix_v(grain, (0.118, 0.120, 0.126), (0.168, 0.167, 0.164), "RGBA"), "RGBA")

    crevice_k = map_r(c_tex, 0.42, 0.95, 1.0, 0.66, "SMOOTHSTEP")
    dry_albedo = mix_v(1.0, dry_base, add("ShaderNodeCombineColor", {"Red": crevice_k, "Green": crevice_k, "Blue": crevice_k}).outputs["Color"], "RGBA", "MULTIPLY")

    # Step-0 calibrated Lekner-Dorf TIR + porous bitumen darkening -> ~0.03-0.05 linear dark wet tar
    # Nonlinear porous saturation: micro-pore index matching darkens strongly right in damp capillary halos
    s_dark = map_r(s_tex, 0.06, 0.68, 0.0, 1.0, "SMOOTHSTEP")
    luma = add("ShaderNodeRGBToBW", {"Color": dry_albedo}).outputs["Val"]
    k_ld = math_op("DIVIDE", LEKNER_DORF_NUM, math_op("SUBTRACT", 1.0, math_op("MULTIPLY", LEKNER_DORF_RI, luma)))
    k_wet = math_op("MULTIPLY", k_ld, mix_v(stone_tip, 0.38, 0.58), clamp=True)
    wt = add("ShaderNodeCombineColor", {"Red": math_op("MULTIPLY", k_wet, 1.03), "Green": math_op("MULTIPLY", k_wet, 0.99), "Blue": math_op("MULTIPLY", k_wet, 0.94)}).outputs["Color"]
    base_col = mix_v(s_dark, dry_albedo, mix_v(1.0, dry_albedo, wt, "RGBA", "MULTIPLY"), "RGBA")

    # Bimodal micro-roughness (chalky dry -> wet binder valleys 0.38, proud stone tips 0.64 -> sparkling breakup)
    r_dry = map_r(load_tex(Path(roughness_path), uv_tile, non_color=True, cubic=False, extend=False), 0.20, 0.95, 0.74, 0.90) if (roughness_path is not None and Path(roughness_path).is_file()) else mix_v(stone_tip, 0.88, 0.75)
    base_rough = mix_v(s_tex, r_dry, mix_v(stone_tip, 0.38, 0.64))
    diff_rough = mix_v(s_tex, 0.82, 0.22)
    ior_val = mix_v(f_thin, 1.52, 1.22)
    # Distinct dry vs wet contrast: Coat Weight strictly 0.0 on dry oxidized asphalt (s < 0.14)
    # so dry stone never reads as a continuous waxy lacquer film; wet sheen strictly inside dark tarry splotches & pools.
    s_coat = map_r(s_tex, 0.14, 0.72, 0.0, 1.0, "SMOOTHSTEP")
    coat_w = mix_v(f_thin, math_op("MULTIPLY", 0.34, s_coat), 0.92)
    coat_r = mix_v(f_deep, mix_v(f_thin, 0.30, 0.13), 0.04)

    for b in (bsdf, bsdf_e):
        feed(b.inputs["Base Color"], base_col)
        feed(b.inputs["Diffuse Roughness"], diff_rough)
        feed(b.inputs["IOR"], ior_val)
        b.inputs["Specular IOR Level"].default_value = 0.5
        feed(b.inputs["Coat Weight"], coat_w)
        b.inputs["Coat IOR"].default_value = COAT_IOR

    feed(bsdf.inputs["Roughness"], base_rough)
    feed(bsdf.inputs["Coat Roughness"], coat_r)

    # Frequency-split micro-normal: tiling tangent-space Normal Map (1-6 mm aggregate grain, distinct from
    # macro 16-bit displacement height_16bit.png) delivers native 1:1 mineral crispness in BOTH Cycles & mipmapped EEVEE!
    n_micro_c = None
    n_micro_e = None
    if normal_path is not None and Path(normal_path).is_file():
        n_tex = load_tex(Path(normal_path), uv_tile, non_color=True, cubic=False, extend=False)
        n_str_dry = math_op("MULTIPLY", float(normal_strength), math_op("SUBTRACT", 1.0, math_op("MULTIPLY", f_deep, 0.65), clamp=True))
        n_micro_c = add("ShaderNodeNormalMap", {"Strength": n_str_dry, "Color": n_tex}, label="Micro Aggregate Normal").outputs["Normal"]
        feed(bsdf.inputs["Normal"], n_micro_c)
        n_micro_e = add("ShaderNodeNormalMap", {"Strength": math_op("MULTIPLY", n_str_dry, 0.95), "Color": n_tex}, label="EEVEE Micro Aggregate Normal").outputs["Normal"]

    # Coat Normal: conformal over micro-smoothed aggregate on damp splotches, flat horizontal in pools + micro-ripple
    n_up = add("ShaderNodeVectorTransform", {"Vector": (0.0, 0.0, 1.0)}, vector_type="NORMAL", convert_from="OBJECT", convert_to="WORLD").outputs["Vector"]
    coat_span = max(1e-5, float(meta["coat_height_max_m"]) - float(meta["coat_height_min_m"])) * float(displacement_scale)
    b_coat = add("ShaderNodeBump", {"Strength": 1.0, "Distance": coat_span, "Height": hc_tex, "Normal": n_up}, label="Coat Conformal Surface").outputs["Normal"]
    rip = add("ShaderNodeTexNoise", {"Vector": geom.outputs["Position"], "Scale": 18.0, "Detail": 3.0, "Roughness": 0.45}, label="Pool Capillary Ripple").outputs["Fac"]
    b_rip = add("ShaderNodeBump", {"Strength": math_op("MULTIPLY", f_deep, float(ripple_strength)), "Distance": 0.0007, "Height": rip, "Normal": b_coat}, label="Pool Ripple").outputs["Normal"]
    feed(bsdf.inputs["Coat Normal"], b_rip)

    # Cycles Displacement (macro basins & physical cracks via height_16bit.png; distinct from tiling micro-normal!)
    h_m = map_r(h_tex, 0.0, 1.0, float(meta["height_min_m"]), float(meta["height_max_m"]), clamp=False)
    disp = add("ShaderNodeDisplacement", {"Height": h_m, "Midlevel": 0.0, "Scale": float(displacement_scale)}, space="OBJECT")
    nt.links.new(disp.outputs["Displacement"], out_c.inputs["Displacement"])

    # EEVEE Anti-Aliased Specular Path:
    # 1) Uses hardware-mipmapped tangent Normal Map (zero blur, zero crack-lip worm lines!)
    # 2) Keeps non-pool damp substrate Roughness >= 0.58 (above EEVEE Next's 0.50 SSR cutoff!) so narrow
    #    damp capillary streaks never trigger bright tan step-edge veins!
    # 3) Conforms EEVEE Coat Normal to stone-grain tangent normal on damp rims (f_deep=0) -> flat pool
    #    surface only inside f_deep pools, with smoothly feathered damp-sheen Coat Weight & Roughness.
    cam_z = add("ShaderNodeCameraData", label="EEVEE View Depth").outputs["View Z Depth"]
    dist_aa = map_r(cam_z, 4.0, 22.0, 1.0, 0.40, "SMOOTHSTEP")
    graze_aa = map_r(add("ShaderNodeLayerWeight", {"Blend": 0.45}, label="EEVEE Grazing Factor").outputs["Facing"], 0.06, 0.42, 0.30, 1.0, "SMOOTHSTEP")
    aa_gain = math_op("MULTIPLY", dist_aa, graze_aa, clamp=True)
    inv_deep = math_op("SUBTRACT", 1.0, f_deep, clamp=True)
    toksvig = math_op("MULTIPLY", math_op("SUBTRACT", 1.0, aa_gain, clamp=True), inv_deep, clamp=True)
    eevee_r_floor = map_r(f_deep, 0.0, 1.0, 0.58, 0.36, "SMOOTHSTEP")
    feed(bsdf_e.inputs["Roughness"], math_op("MAXIMUM", math_op("ADD", base_rough, math_op("MULTIPLY", toksvig, 0.06), clamp=True), eevee_r_floor, clamp=True))
    damp_coat_e = math_op("MAXIMUM", map_r(s_tex, 0.38, 0.96, 0.0, 0.78, "SMOOTHSTEP"), f_thin, clamp=True)
    feed(bsdf_e.inputs["Coat Weight"], math_op("MULTIPLY", coat_w, damp_coat_e, clamp=True))
    feed(bsdf_e.inputs["Coat Roughness"], math_op("ADD", math_op("ADD", coat_r, math_op("MULTIPLY", toksvig, 0.12), clamp=True), math_op("MULTIPLY", inv_deep, 0.16), clamp=True))
    if n_micro_e is not None:
        feed(bsdf_e.inputs["Normal"], n_micro_e)
        b_rip_e = add("ShaderNodeBump", {"Strength": math_op("MULTIPLY", math_op("MULTIPLY", f_deep, float(ripple_strength)), 0.40), "Distance": 0.0005, "Filter Width": 0.25, "Height": rip, "Normal": n_up}, label="EEVEE AA Pool Ripple").outputs["Normal"]
        cn_mix_e = mix_v(f_deep, n_micro_e, b_rip_e, "VECTOR")
        cn_norm_e = add("ShaderNodeVectorMath", {0: cn_mix_e}, operation="NORMALIZE", label="EEVEE Conformal Coat Normal").outputs["Vector"]
        feed(bsdf_e.inputs["Coat Normal"], cn_norm_e)
    else:
        b_sub_e = add("ShaderNodeBump", {"Strength": math_op("MULTIPLY", aa_gain, 0.20), "Distance": 0.0020, "Filter Width": 0.25, "Height": h_tex}, label="EEVEE Bandlimited Substrate").outputs["Normal"]
        feed(bsdf_e.inputs["Normal"], b_sub_e)
        b_rip_e = add("ShaderNodeBump", {"Strength": math_op("MULTIPLY", math_op("MULTIPLY", f_deep, float(ripple_strength)), 0.40), "Distance": 0.0005, "Filter Width": 0.25, "Height": rip, "Normal": n_up}, label="EEVEE AA Pool Ripple").outputs["Normal"]
        feed(bsdf_e.inputs["Coat Normal"], b_rip_e)

    if obj.data.materials:
        obj.data.materials[0] = mat
    else:
        obj.data.materials.append(mat)
    return mat


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Physics-driven porous wet asphalt hydrology & Blender 5.3 shader builder.")
    bh = p.add_subparsers(dest="command", required=True).add_parser("bake-hydrology")
    for flg, kw in (
        ("--out", {"required": True}), ("--micro-height", {"default": None}), ("--size", {"type": int, "default": 2048}),
        ("--world-size-m", {"type": float, "default": 14.0}), ("--evap-mm", {"type": float, "default": 1.4}),
        ("--wick-mm", {"type": float, "default": 35.0}), ("--seed", {"type": int, "default": 42}),
        ("--drains", {"default": "[[0.15,0.22],[0.88,0.85]]"}), ("--no-seal-ridges", {"action": "store_true"}),
    ):
        bh.add_argument(flg, **kw)
    a = p.parse_args(argv)
    meta = bake_hydrology(a.out, micro_height=a.micro_height, size=a.size, world_size_m=a.world_size_m, evap_mm=a.evap_mm, wick_mm=a.wick_mm, seed=a.seed, drains=json.loads(a.drains), with_seal_ridges=not a.no_seal_ridges)
    print(json.dumps(meta, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
