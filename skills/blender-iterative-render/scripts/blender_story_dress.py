"""Procedural Content-Density Storytelling Engine for Blender 5.3.

Scene-agnostic, CPU-only, dual-mode (Python host + Blender 5.3 worker) CLI that
adds three physically grounded micro-storytelling passes to any environment:

  1. `corner-clutter` (BVH Dihedral Wind-Shadow Micro-Accumulation):
     Builds world-space BVHTrees over floor(s) and vertical obstacles, discovers
     true concave wall-floor / barrier-floor / stair-base dihedral wind traps
     (floor normal nz > 0.85 with obstacle hit within 0.06-0.38 m horizontally),
     and populates ONLY those wind-eddy pockets with varied, low-chroma 3D
     weathered micro-clutter (sculpted dusty grit/silt mounds, angular gravel,
     curled dead leaves, weathered twigs/splinters, 3D crumpled/torn grimy
     paper/cardboard scraps, rusted bolts/washers/bottle caps). Every piece is
     raycast-grounded (0.0 mm floor gap) and BVH-checked for 0 obstacle clips.

  2. `cables` (Surface-Snapped Catenary Cable & Hose Runs):
     Accepts explicit endpoint/routing specs (`--cables-json`) OR auto-discovers
     natural fixture-to-fixture links (generator -> floodlight, electrical box
     -> sconce/bay, AC unit -> wall drain). Builds smooth physics-shaped floor
     runs, elevated catenaries, and wall-clipped conduits with real 3D metal
     wall saddle-clips at wall contact points. Floor segments are exact-snapped
     to `z = floor_z + radius` (0.0 mm float, 0.0 mm sink) with weathered matte
     rubber, dirty yellow-grey braided, or corrugated conduit PBR shaders.

  3. `runoff` (Overhang-Raycast Rain & Rust Drip Masking):
     On target wall/facade meshes (`--runoff-meshes`), shoots upward-and-outward
     multi-offset rays (`BVHTree.ray_cast`) from vertical facade vertices to
     detect real physical overhangs above them (AC housings, wall brackets,
     pipes, sills, sconces, junction boxes, crane corbels). Computes a decaying
     downward rivulet field (`story_runoff_mask` float vertex attribute) and
     wires a clean non-destructive `_STORY_RunoffDrip` shader node group into
     facade Principled BSDFs (zero Bump.Height vertex-attr hookups, zero dead
     nodes, identity pass-through where mask == 0).

Dual-mode execution:
  - Standard Python: validates inputs (strictly refusing `--blend == --out`),
    locates Blender 5.3, and relaunches headless (`--factory-startup
    --disable-autoexec -b --threads <N> --python-exit-code 1`).
  - Inside Blender: runs directly via `bpy` and writes a JSON audit report.
"""
from __future__ import annotations

import argparse
import bisect
import fnmatch
import glob
import hashlib
import json
import math
import os
import random
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

# ---------------------------------------------------------------------------
# Constants (single source of truth)
# ---------------------------------------------------------------------------
ALL_PASSES = ("corner-clutter", "cables", "runoff")
DEFAULT_SEED = 42
DEFAULT_THREADS = 2

# Pass 1: corner-clutter
DEFAULT_CLUTTER_COUNT = 160
DEFAULT_DIHEDRAL_MIN_M = 0.06
DEFAULT_DIHEDRAL_MAX_M = 0.38
DEFAULT_CLUTTER_MIN_NZ = 0.85
DEFAULT_CLUTTER_COLLECTION = "Story_CornerClutter"
DEFAULT_CLUTTER_WEIGHTS: dict[str, float] = {
    "grit": 0.32,
    "leaf": 0.24,
    "twig": 0.18,
    "paper": 0.14,
    "hardware": 0.12,
}

# Pass 2: cables
DEFAULT_CABLES_COLLECTION = "Story_Cables"
DEFAULT_CABLE_SAMPLES = 56
DEFAULT_CABLE_RADIUS_M = 0.011
DEFAULT_CLIP_SPACING_M = 0.55

# Pass 3: runoff
DEFAULT_RUNOFF_ATTR = "story_runoff_mask"
DEFAULT_RUNOFF_GROUP = "_STORY_RunoffDrip"
DEFAULT_RUNOFF_MAX_HEIGHT_M = 3.2
DEFAULT_RUNOFF_DECAY_M = 1.65
DEFAULT_RUNOFF_STRENGTH = 0.68
DEFAULT_RUNOFF_OUTWARD_OFFSETS = (0.04, 0.12, 0.24, 0.40, 0.56)


# ---------------------------------------------------------------------------
# Pure-Python helpers (importable without bpy for unit tests)
# ---------------------------------------------------------------------------
def _in_blender() -> bool:
    try:
        import bpy  # type: ignore[import-not-found]
        return hasattr(bpy, "data")
    except Exception:
        return False


def sha256_file(path: Path) -> str:
    """Compute uppercase hex SHA-256 digest of a file."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def find_blender_binary(explicit: str | None = None) -> Path:
    """Locate Blender 5.x executable cleanly without hardcoded user paths."""
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env_bin = os.environ.get("BLENDER_BIN")
    if env_bin:
        candidates.append(Path(env_bin))
    which = shutil.which("blender")
    if which:
        candidates.append(Path(which))
    if sys.platform == "win32":
        prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        hits = sorted(
            glob.glob(os.path.join(prog_files, "Blender Foundation", "Blender *", "blender.exe")),
            reverse=True,
        )
        candidates.extend(Path(h) for h in hits)
    elif sys.platform == "darwin":
        candidates.append(Path("/Applications/Blender.app/Contents/MacOS/Blender"))
    else:
        candidates.extend([Path("/usr/bin/blender"), Path("/usr/local/bin/blender")])

    for cand in candidates:
        if cand.is_file():
            return cand
    raise FileNotFoundError(
        "Could not locate Blender executable. Pass --blender <path> or set BLENDER_BIN."
    )


def validate_io_paths(blend_in: Path, blend_out: Path) -> None:
    """Validate source exists and strictly refuse in-place overwrite."""
    if not blend_in.is_file():
        raise FileNotFoundError(f"Input .blend not found: {blend_in}")
    in_res = blend_in.resolve()
    out_res = blend_out.resolve()
    if in_res == out_res:
        raise ValueError(f"Refusing in-place overwrite: --blend and --out resolve to {in_res}")


def parse_passes(passes_str: str) -> list[str]:
    """Parse and validate comma-separated pass list."""
    raw = [p.strip().lower() for p in passes_str.split(",") if p.strip()]
    if not raw:
        raise ValueError(f"No passes specified; expected subset of {', '.join(ALL_PASSES)}")
    if "all" in raw:
        return list(ALL_PASSES)
    out: list[str] = []
    for p in raw:
        if p not in ALL_PASSES:
            raise ValueError(f"Unknown pass '{p}'; valid passes: {', '.join(ALL_PASSES)}")
        if p not in out:
            out.append(p)
    return out


def parse_bounds(bounds_str: str | None) -> tuple[float, float, float, float] | None:
    """Parse optional 'xmin,xmax,ymin,ymax' XY focus bounds."""
    if not bounds_str:
        return None
    parts = [float(x.strip()) for x in bounds_str.split(",")]
    if len(parts) != 4:
        raise ValueError("--bounds must have 4 comma-separated floats: xmin,xmax,ymin,ymax")
    xmin, xmax, ymin, ymax = parts
    if xmax <= xmin or ymax <= ymin:
        raise ValueError(f"Invalid --bounds: {parts}")
    return (xmin, xmax, ymin, ymax)


def parse_clutter_types(spec: str) -> dict[str, float]:
    """Parse clutter type filter or weight spec (e.g. 'grit,leaf,twig,paper,hardware' or 'grit:0.4,leaf:0.6')."""
    weights: dict[str, float] = {}
    for tok in [t.strip().lower() for t in spec.split(",") if t.strip()]:
        if ":" in tok:
            k, v = tok.split(":", 1)
            k = k.strip()
            w = float(v.strip())
        else:
            k = tok
            w = DEFAULT_CLUTTER_WEIGHTS.get(k, 0.2)
        if k not in DEFAULT_CLUTTER_WEIGHTS:
            raise ValueError(
                f"Unknown clutter type '{k}'; valid: {', '.join(DEFAULT_CLUTTER_WEIGHTS)}"
            )
        if w > 0.0:
            weights[k] = w
    if not weights:
        raise ValueError("At least one clutter type with positive weight is required.")
    return weights


def load_cables_spec(path: Path) -> list[dict[str, Any]]:
    """Load and validate explicit `--cables-json` cable specifications."""
    if not path.is_file():
        raise FileNotFoundError(f"Cables JSON not found: {path}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    items = raw["cables"] if isinstance(raw, dict) and "cables" in raw else raw
    if not isinstance(items, list):
        raise ValueError("Cables JSON must be a list or {'cables': [...]}.")
    normalized: list[dict[str, Any]] = []
    for idx, entry in enumerate(items):
        if not isinstance(entry, dict):
            raise ValueError(f"Cable entry #{idx} must be a JSON object.")
        mode = str(entry.get("mode", "floor_run")).lower()
        if mode not in ("floor_run", "wall_conduit", "catenary"):
            raise ValueError(f"Cable #{idx} invalid mode '{mode}'.")
        has_from = "from_anchor" in entry or "from_object" in entry
        has_to = "to_anchor" in entry or "to_object" in entry
        if not (has_from and has_to):
            raise ValueError(f"Cable #{idx} must define from_anchor/from_object and to_anchor/to_object.")
        norm = dict(entry)
        norm["name"] = str(entry.get("name", f"Story_Cable_{idx:02d}"))
        norm["mode"] = mode
        norm["radius_m"] = float(entry.get("radius_m", DEFAULT_CABLE_RADIUS_M))
        norm["slack"] = float(entry.get("slack", 0.14))
        norm["material"] = str(entry.get("material", "matte_rubber")).lower()
        norm["wall_clips"] = bool(entry.get("wall_clips", mode == "wall_conduit"))
        norm["clip_spacing_m"] = float(entry.get("clip_spacing_m", DEFAULT_CLIP_SPACING_M))
        norm["samples"] = int(entry.get("samples", DEFAULT_CABLE_SAMPLES))
        normalized.append(norm)
    return normalized


def _smoothstep(edge0: float, edge1: float, x: float) -> float:
    if edge1 <= edge0:
        return 1.0 if x >= edge1 else 0.0
    t = max(0.0, min(1.0, (x - edge0) / (edge1 - edge0)))
    return t * t * (3.0 - 2.0 * t)


def _hash2(ix: int, iy: int, seed: int) -> float:
    n = (ix * 374761393 + iy * 668265263 + seed * 1442695041) & 0xFFFFFFFF
    n = (n ^ (n >> 13)) * 1274126177 & 0xFFFFFFFF
    n = n ^ (n >> 16)
    return (n & 0xFFFFFF) / float(0xFFFFFF)


def value_noise_2d(x: float, y: float, seed: int = 42) -> float:
    """Deterministic smooth 2D value noise in [0, 1]."""
    ix = math.floor(x)
    iy = math.floor(y)
    fx = x - ix
    fy = y - iy
    ux = fx * fx * (3.0 - 2.0 * fx)
    uy = fy * fy * (3.0 - 2.0 * fy)
    a = _hash2(ix, iy, seed)
    b = _hash2(ix + 1, iy, seed)
    c = _hash2(ix, iy + 1, seed)
    d = _hash2(ix + 1, iy + 1, seed)
    return (a * (1.0 - ux) + b * ux) * (1.0 - uy) + (c * (1.0 - ux) + d * ux) * uy


def fbm_2d(x: float, y: float, seed: int = 42, octaves: int = 3) -> float:
    """Deterministic multi-octave 2D FBM in [0, 1]."""
    val = 0.0
    amp = 0.5
    freq = 1.0
    norm = 0.0
    for oc in range(octaves):
        val += amp * value_noise_2d(x * freq, y * freq, seed + oc * 101)
        norm += amp
        freq *= 2.03
        amp *= 0.5
    return val / max(norm, 1e-8)


def organic_drip_modulation(
    along_u: float, dz: float, max_height_m: float, decay_m: float, seed: int = 42
) -> float:
    """Compute physically decaying, horizontally streaked vertical runoff factor in [0, 1].

    Near the immediate underside of an overhang (`dz < 0.12 m`), water pools
    across the bracket contact seam. As water runs downward (`dz` increases),
    multi-frequency horizontal rivulet noise splits the flow into organic
    vertical drip trails that taper cleanly to 0 at `max_height_m`.
    """
    if dz <= 0.0 or dz >= max_height_m:
        return 0.0
    exp_decay = math.exp(-dz / max(0.08, decay_m))
    tail_fade = 1.0 - _smoothstep(max_height_m * 0.72, max_height_m, dz)
    base_decay = exp_decay * tail_fade

    # Strongly anisotropic vertical noise (high freq horizontally, very low vertically)
    n1 = value_noise_2d(along_u * 4.2, dz * 0.28, seed + 17)
    n2 = value_noise_2d(along_u * 10.5 + 3.1, dz * 0.45, seed + 53)
    n3 = value_noise_2d(along_u * 21.0 - 1.7, dz * 0.70, seed + 89)
    streak = 0.52 * n1 + 0.33 * n2 + 0.15 * n3
    # Sharpen slightly into rivulets while keeping soft shoulders
    rivulet = max(0.0, min(1.0, (streak - 0.18) / 0.72))
    rivulet = rivulet ** 1.15

    # Pool cohesively right under the bracket seam, then break into trails
    seam_blend = _smoothstep(0.04, 0.32, dz)
    mod = (1.0 - seam_blend) * (0.78 + 0.22 * rivulet) + seam_blend * (0.18 + 0.92 * rivulet)
    return max(0.0, min(1.0, base_decay * mod))


def compute_catenary_points(
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    slack: float = 0.14,
    n_samples: int = 40,
) -> list[tuple[float, float, float]]:
    """Compute a physically shaped 3D hyperbolic catenary between p0 and p1."""
    n = max(6, int(n_samples))
    dx = p1[0] - p0[0]
    dy = p1[1] - p0[1]
    dz = p1[2] - p0[2]
    span_xy = math.hypot(dx, dy)
    span_3d = math.sqrt(dx * dx + dy * dy + dz * dz)
    sag = max(0.0, slack) * max(span_xy, span_3d * 0.4)

    pts: list[tuple[float, float, float]] = []
    # Shape parameter a: smaller a => deeper hyperbolic droop
    a = max(0.35, 1.0 / max(0.25, slack * 4.5))
    c0 = math.cosh(-0.5 / a)
    c_mid = math.cosh(0.0)
    denom = max(1e-6, c0 - c_mid)

    for i in range(n):
        t = i / (n - 1)
        x = p0[0] + dx * t
        y = p0[1] + dy * t
        z_lin = p0[2] + dz * t
        # Normalized hyperbolic sag: 0 at t=0,1 and 1 at t=0.5
        s = (c0 - math.cosh((t - 0.5) / a)) / denom
        pts.append((x, y, z_lin - sag * s))
    return pts


def _catmull_rom_2d(
    ctrl: list[tuple[float, float]], samples_per_seg: int = 12
) -> list[tuple[float, float]]:
    """Smooth Centripetal Catmull-Rom interpolation through 2D waypoints."""
    if len(ctrl) <= 2:
        p0, p1 = ctrl[0], ctrl[-1]
        n = max(4, samples_per_seg)
        return [
            (p0[0] + (p1[0] - p0[0]) * (i / (n - 1)), p0[1] + (p1[1] - p0[1]) * (i / (n - 1)))
            for i in range(n)
        ]

    # Extrapolate virtual endpoints for natural tangents
    ext = [
        (2.0 * ctrl[0][0] - ctrl[1][0], 2.0 * ctrl[0][1] - ctrl[1][1]),
        *ctrl,
        (2.0 * ctrl[-1][0] - ctrl[-2][0], 2.0 * ctrl[-1][1] - ctrl[-2][1]),
    ]
    out: list[tuple[float, float]] = []
    for seg in range(len(ctrl) - 1):
        p0, p1, p2, p3 = ext[seg], ext[seg + 1], ext[seg + 2], ext[seg + 3]
        steps = samples_per_seg if seg < len(ctrl) - 2 else samples_per_seg + 1
        for k in range(steps):
            t = k / float(samples_per_seg)
            t2 = t * t
            t3 = t2 * t
            x = 0.5 * (
                (2.0 * p1[0])
                + (-p0[0] + p2[0]) * t
                + (2.0 * p0[0] - 5.0 * p1[0] + 4.0 * p2[0] - p3[0]) * t2
                + (-p0[0] + 3.0 * p1[0] - 3.0 * p2[0] + p3[0]) * t3
            )
            y = 0.5 * (
                (2.0 * p1[1])
                + (-p0[1] + p2[1]) * t
                + (2.0 * p0[1] - 5.0 * p1[1] + 4.0 * p2[1] - p3[1]) * t2
                + (-p0[1] + 3.0 * p1[1] - 3.0 * p2[1] + p3[1]) * t3
            )
            out.append((x, y))
    return out


def _resample_polyline_2d(pts: list[tuple[float, float]], n_samples: int) -> list[tuple[float, float]]:
    """Arc-length uniform resampling of a 2D polyline preserving exact endpoints."""
    if len(pts) < 2 or n_samples < 2:
        return list(pts)
    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]))
    total = cum[-1]
    if total < 1e-8:
        return [pts[0]] * n_samples
    out: list[tuple[float, float]] = [pts[0]]
    j = 0
    for i in range(1, n_samples - 1):
        target = total * (i / (n_samples - 1))
        while j < len(cum) - 2 and cum[j + 1] < target:
            j += 1
        seg_len = max(1e-8, cum[j + 1] - cum[j])
        a = (target - cum[j]) / seg_len
        out.append((pts[j][0] + (pts[j + 1][0] - pts[j][0]) * a, pts[j][1] + (pts[j + 1][1] - pts[j][1]) * a))
    out.append(pts[-1])
    return out


def compute_floor_run_centerline(
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    radius: float,
    floor_z_fn: Callable[[float, float], float],
    slack: float = 0.14,
    waypoints: list[tuple[float, float]] | None = None,
    n_samples: int = 56,
    obstacle_push_fn: Callable[[float, float, float], tuple[float, float]] | None = None,
    seed: int = 42,
) -> tuple[list[tuple[float, float, float]], list[bool]]:
    """Build a smooth floor-hugging cable centerline from elevated p0 to elevated p1.

    Returns `(points, is_floor_flags)` where every point with `is_floor=True`
    is snapped to exact `z = floor_z(x, y) + radius`.
    """
    n = max(16, int(n_samples))
    dx = p1[0] - p0[0]
    dy = p1[1] - p0[1]
    span_xy = max(1e-4, math.hypot(dx, dy))

    if waypoints:
        ctrl = [(p0[0], p0[1]), *[(float(w[0]), float(w[1])) for w in waypoints], (p1[0], p1[1])]
    else:
        # Generate subtle natural slack S-bend perpendicular to span
        ux, uy = dx / span_xy, dy / span_xy
        px, py = -uy, ux
        rng = random.Random(seed)
        sign = 1.0 if rng.random() > 0.5 else -1.0
        amp = min(0.55, span_xy * max(0.03, slack * 0.65)) * sign
        w1 = (p0[0] + dx * 0.33 + px * amp, p0[1] + dy * 0.33 + py * amp)
        w2 = (p0[0] + dx * 0.68 - px * amp * 0.55, p0[1] + dy * 0.68 - py * amp * 0.55)
        ctrl = [(p0[0], p0[1]), w1, w2, (p1[0], p1[1])]

    dense_xy = _catmull_rom_2d(ctrl, samples_per_seg=16)
    xy_pts = _resample_polyline_2d(dense_xy, n)

    # Measure arc-length along XY
    arc = [0.0]
    for i in range(1, n):
        arc.append(arc[-1] + math.hypot(xy_pts[i][0] - xy_pts[i - 1][0], xy_pts[i][1] - xy_pts[i - 1][1]))
    total_len = max(1e-4, arc[-1])

    fz0 = floor_z_fn(p0[0], p0[1])
    fz1 = floor_z_fn(p1[0], p1[1])
    h0 = max(0.0, p0[2] - (fz0 + radius))
    h1 = max(0.0, p1[2] - (fz1 + radius))

    # Drop/rise transition lengths proportional to endpoint heights
    drop_len = min(total_len * 0.35, max(0.14, h0 * 0.95)) if h0 > 0.005 else 0.0
    rise_len = min(total_len * 0.35, max(0.14, h1 * 0.95)) if h1 > 0.005 else 0.0

    # Optional obstacle deflection on floor-resting interior points (with smoothing)
    if obstacle_push_fn is not None:
        for _iter in range(3):
            pushed = list(xy_pts)
            for i in range(2, n - 2):
                s = arc[i]
                if s >= drop_len * 0.8 and s <= total_len - rise_len * 0.8:
                    fz_i = floor_z_fn(pushed[i][0], pushed[i][1])
                    nx, ny = obstacle_push_fn(pushed[i][0], pushed[i][1], fz_i + radius)
                    pushed[i] = (nx, ny)
            # Mild Laplacian smoothing on interior floor points to prevent kinks
            smoothed = list(pushed)
            for i in range(2, n - 2):
                s = arc[i]
                if s >= drop_len * 0.8 and s <= total_len - rise_len * 0.8:
                    smoothed[i] = (
                        0.25 * pushed[i - 1][0] + 0.50 * pushed[i][0] + 0.25 * pushed[i + 1][0],
                        0.25 * pushed[i - 1][1] + 0.50 * pushed[i][1] + 0.25 * pushed[i + 1][1],
                    )
            xy_pts = smoothed

    pts: list[tuple[float, float, float]] = []
    floor_flags: list[bool] = []
    for i in range(n):
        x, y = xy_pts[i]
        s = arc[i]
        fz = floor_z_fn(x, y)
        z_floor = fz + radius

        if i == 0:
            pts.append(p0)
            floor_flags.append(h0 <= 0.002)
            continue
        if i == n - 1:
            pts.append(p1)
            floor_flags.append(h1 <= 0.002)
            continue

        if drop_len > 1e-4 and s < drop_len:
            u = s / drop_len
            # Smooth gravity droop curve: tangent horizontal at floor contact (u=1)
            lift = h0 * ((1.0 - u) ** 2.15)
            z = max(z_floor, z_floor + lift)
            pts.append((x, y, z))
            floor_flags.append(False)
        elif rise_len > 1e-4 and s > total_len - rise_len:
            u = (total_len - s) / rise_len
            lift = h1 * ((1.0 - u) ** 2.15)
            z = max(z_floor, z_floor + lift)
            pts.append((x, y, z))
            floor_flags.append(False)
        else:
            pts.append((x, y, z_floor))
            floor_flags.append(True)

    return pts, floor_flags


# ---------------------------------------------------------------------------
# Blender 5.3 Worker Implementation
# ---------------------------------------------------------------------------
if _in_blender():
    import bmesh  # type: ignore[import-not-found]
    import bpy  # type: ignore[import-not-found]
    import numpy as np  # type: ignore[import-not-found]
    from mathutils import Matrix, Vector  # type: ignore[import-not-found]
    from mathutils.bvhtree import BVHTree  # type: ignore[import-not-found]
    from bpy_extras.object_utils import world_to_camera_view  # type: ignore[import-not-found]

    # -----------------------------------------------------------------------
    # Unified World-Space C++ BVH Wrapper (100x Faster on Multi-Object Scenes)
    # -----------------------------------------------------------------------
    class WorldBVHSet:
        """Unified C++ world-space BVHTree over multiple Blender mesh objects.

        Merges evaluated world-space triangles via vectorized NumPy transforms
        into ONE C++ `BVHTree.FromPolygons` so raycasts & nearest queries run
        in O(log N) C++ time regardless of scene object count.
        """

        def __init__(
            self,
            objects: list[Any],
            depsgraph: Any,
            spatial_aabb: tuple[Vector, Vector] | None = None,
        ) -> None:
            self.entries: list[dict[str, Any]] = []
            self.aabb_min = Vector((1e9, 1e9, 1e9))
            self.aabb_max = Vector((-1e9, -1e9, -1e9))
            self._tri_ends: list[int] = []
            self._tri_names: list[str] = []
            self._bvh: Any = None

            all_verts_np: list[Any] = []
            all_tris_np: list[Any] = []
            v_offset = 0
            t_total = 0

            for obj in objects:
                if obj is None or obj.type != "MESH" or obj.hide_render:
                    continue
                if len(obj.data.polygons) == 0:
                    continue
                mw = obj.matrix_world
                corners = [mw @ Vector(c) for c in obj.bound_box]
                bmin = Vector((
                    min(c.x for c in corners),
                    min(c.y for c in corners),
                    min(c.z for c in corners),
                ))
                bmax = Vector((
                    max(c.x for c in corners),
                    max(c.y for c in corners),
                    max(c.z for c in corners),
                ))
                if spatial_aabb is not None:
                    smin, smax = spatial_aabb
                    if (
                        bmax.x < smin.x or bmin.x > smax.x
                        or bmax.y < smin.y or bmin.y > smax.y
                        or bmax.z < smin.z or bmin.z > smax.z
                    ):
                        continue

                ev = obj.evaluated_get(depsgraph)
                me = ev.to_mesh()
                try:
                    nv = len(me.vertices)
                    if nv == 0 or len(me.polygons) == 0:
                        continue
                    me.calc_loop_triangles()
                    nt = len(me.loop_triangles)
                    if nt == 0:
                        continue

                    co = np.empty(nv * 3, dtype=np.float32)
                    me.vertices.foreach_get("co", co)
                    co = co.reshape(nv, 3)
                    # Vectorized world-space transform
                    m_np = np.array(mw, dtype=np.float32)
                    w_co = co @ m_np[:3, :3].T + m_np[:3, 3]

                    tri_v = np.empty(nt * 3, dtype=np.int32)
                    me.loop_triangles.foreach_get("vertices", tri_v)
                    tri_v = tri_v.reshape(nt, 3) + v_offset

                    all_verts_np.append(w_co)
                    all_tris_np.append(tri_v)
                    v_offset += nv
                    t_total += nt
                    self._tri_ends.append(t_total)
                    self._tri_names.append(obj.name)

                    for k in range(3):
                        self.aabb_min[k] = min(self.aabb_min[k], bmin[k])
                        self.aabb_max[k] = max(self.aabb_max[k], bmax[k])
                    self.entries.append({
                        "obj": obj,
                        "name": obj.name,
                        "bmin": bmin,
                        "bmax": bmax,
                    })
                finally:
                    ev.to_mesh_clear()

            if all_verts_np and all_tris_np:
                verts_cat = np.concatenate(all_verts_np, axis=0)
                tris_cat = np.concatenate(all_tris_np, axis=0)
                self._bvh = BVHTree.FromPolygons(verts_cat.tolist(), tris_cat.tolist())

        def __len__(self) -> int:
            return len(self.entries)

        def _name_for_tri(self, tri_idx: int) -> str | None:
            pos = bisect.bisect_right(self._tri_ends, tri_idx)
            if 0 <= pos < len(self._tri_names):
                return self._tri_names[pos]
            return None

        def ray_cast(
            self,
            origin: Vector,
            direction: Vector,
            max_dist: float = 100.0,
            exclude: set[str] | None = None,
        ) -> tuple[Vector | None, Vector | None, float, str | None]:
            if self._bvh is None:
                return None, None, max_dist, None
            d_unit = direction.normalized()
            cur_orig = origin
            rem = max_dist
            for _hop in range(8):
                hit, norm, tri_idx, dist = self._bvh.ray_cast(cur_orig, d_unit, rem)
                if hit is None:
                    return None, None, max_dist, None
                name = self._name_for_tri(tri_idx)
                if not exclude or name not in exclude:
                    return hit, norm, (hit - origin).length, name
                # Step cleanly past excluded hit and continue ray
                step = dist + 1e-4
                rem -= step
                if rem <= 1e-4:
                    return None, None, max_dist, None
                cur_orig = cur_orig + d_unit * step
            return None, None, max_dist, None

        def find_nearest(
            self,
            point: Vector,
            max_dist: float = 10.0,
            exclude: set[str] | None = None,
        ) -> tuple[Vector | None, Vector | None, float, str | None]:
            if self._bvh is None:
                return None, None, max_dist, None
            loc, norm, tri_idx, dist = self._bvh.find_nearest(point, max_dist)
            if loc is None:
                return None, None, max_dist, None
            name = self._name_for_tri(tri_idx)
            if exclude and name in exclude:
                return None, None, max_dist, None
            return loc, norm, dist, name

    # -----------------------------------------------------------------------
    # Scene Selection & Collection Helpers
    # -----------------------------------------------------------------------
    def _ensure_collection(name: str, clear_existing: bool = True) -> Any:
        col = bpy.data.collections.get(name)
        if col is None:
            col = bpy.data.collections.new(name)
            bpy.context.scene.collection.children.link(col)
        elif clear_existing:
            for o in list(col.objects):
                bpy.data.objects.remove(o, do_unlink=True)
        return col

    def _resolve_object_selector(spec: str | None, mesh_only: bool = True) -> list[Any]:
        """Resolve comma-separated names, globs, `collection:<pattern>`, and `!exclusions`."""
        if not spec or not spec.strip():
            return []
        include_tokens: list[str] = []
        exclude_tokens: list[str] = []
        for tok in [t.strip() for t in spec.split(",") if t.strip()]:
            if tok.startswith("!"):
                exclude_tokens.append(tok[1:].strip())
            else:
                include_tokens.append(tok)

        def match_token(tok: str) -> list[Any]:
            hits: list[Any] = []
            if tok.lower().startswith("collection:"):
                cpat = tok.split(":", 1)[1].strip()
                for col in bpy.data.collections:
                    if col.name == cpat or fnmatch.fnmatch(col.name, cpat):
                        for o in col.all_objects:
                            hits.append(o)
            else:
                exact = bpy.data.objects.get(tok)
                if exact is not None:
                    hits.append(exact)
                else:
                    for o in bpy.data.objects:
                        if fnmatch.fnmatch(o.name, tok):
                            hits.append(o)
            return hits

        included: dict[str, Any] = {}
        for tok in include_tokens:
            for o in match_token(tok):
                if mesh_only and o.type != "MESH":
                    continue
                if o.hide_render:
                    continue
                included[o.name] = o

        excluded: set[str] = set()
        for tok in exclude_tokens:
            for o in match_token(tok):
                excluded.add(o.name)

        return [o for name, o in included.items() if name not in excluded]

    def _auto_detect_floors() -> list[Any]:
        """Auto-detect primary horizontal floor mesh(es) when --floor is omitted."""
        candidates: list[tuple[float, Any]] = []
        for o in bpy.data.objects:
            if o.type != "MESH" or o.hide_render or len(o.data.polygons) == 0:
                continue
            bb = [o.matrix_world @ Vector(c) for c in o.bound_box]
            dx = max(v.x for v in bb) - min(v.x for v in bb)
            dy = max(v.y for v in bb) - min(v.y for v in bb)
            dz = max(v.z for v in bb) - min(v.z for v in bb)
            area = dx * dy
            if area < 2.0 or dz > 0.6:
                continue
            low = o.name.lower()
            bonus = 4.0 if any(k in low for k in ("floor", "ground", "wearing", "slab", "road", "deck", "pavement")) else 1.0
            candidates.append((area * bonus, o))
        candidates.sort(key=lambda t: t[0], reverse=True)
        return [candidates[0][1]] if candidates else []

    def _auto_detect_obstacles(
        floors: list[Any], bounds: tuple[float, float, float, float] | None
    ) -> list[Any]:
        """Auto-detect floor-touching vertical obstacles when --obstacles is omitted."""
        floor_names = {f.name for f in floors}
        floor_zs: list[float] = []
        for f in floors:
            bb = [f.matrix_world @ Vector(c) for c in f.bound_box]
            floor_zs.append(max(v.z for v in bb))
        fz_ref = max(floor_zs) if floor_zs else 0.0

        out: list[Any] = []
        for o in bpy.data.objects:
            if o.type != "MESH" or o.hide_render or o.name in floor_names:
                continue
            if o.name.startswith("Story_"):
                continue
            if len(o.data.polygons) == 0:
                continue
            bb = [o.matrix_world @ Vector(c) for c in o.bound_box]
            mnx, mxx = min(v.x for v in bb), max(v.x for v in bb)
            mny, mxy = min(v.y for v in bb), max(v.y for v in bb)
            mnz, mxz = min(v.z for v in bb), max(v.z for v in bb)
            # Must touch near floor and rise at least 8 cm (exclude flat decals)
            if mnz > fz_ref + 0.18 or mxz < fz_ref + 0.08:
                continue
            if (mxz - mnz) < 0.06:
                continue
            if bounds is not None:
                if mxx < bounds[0] - 0.5 or mnx > bounds[1] + 0.5 or mxy < bounds[2] - 0.5 or mny > bounds[3] + 0.5:
                    continue
            out.append(o)
        return out

    def _auto_detect_runoff_walls(floors: list[Any]) -> list[Any]:
        """Auto-detect tall vertical wall/facade meshes when --runoff-meshes is omitted."""
        floor_names = {f.name for f in floors}
        walls: list[Any] = []
        for o in bpy.data.objects:
            if o.type != "MESH" or o.hide_render or o.name in floor_names:
                continue
            if o.name.startswith("Story_") or len(o.data.polygons) == 0:
                continue
            bb = [o.matrix_world @ Vector(c) for c in o.bound_box]
            dx = max(v.x for v in bb) - min(v.x for v in bb)
            dy = max(v.y for v in bb) - min(v.y for v in bb)
            dz = max(v.z for v in bb) - min(v.z for v in bb)
            horiz_max = max(dx, dy)
            horiz_min = min(dx, dy)
            low = o.name.lower()
            is_wall_name = any(k in low for k in ("wall", "facade", "jamb", "pier", "plaster", "brick", "elevation"))
            if dz >= 1.5 and horiz_max >= 0.4 and (is_wall_name or horiz_min < 0.8):
                walls.append(o)
        return walls

    # -----------------------------------------------------------------------
    # Shader Node Helpers (Blender 5.3 Safe, Zero Dead Nodes)
    # -----------------------------------------------------------------------
    def _mix_node(nt: Any, data_type: str, blend_type: str = "MIX", clamp_factor: bool = True) -> tuple[Any, Any, Any, Any, Any]:
        """Create a Blender 5.3 ShaderNodeMix and return (node, fac_in, a_in, b_in, result_out)."""
        m = nt.nodes.new("ShaderNodeMix")
        m.data_type = data_type
        if data_type == "RGBA":
            m.blend_type = blend_type
            m.clamp_result = True
        m.clamp_factor = clamp_factor
        fac = m.inputs[0]
        target_type = "RGBA" if data_type == "RGBA" else ("VECTOR" if data_type == "VECTOR" else "VALUE")
        a_in = next(s for s in m.inputs if s.name == "A" and s.type == target_type)
        b_in = next(s for s in m.inputs if s.name == "B" and s.type == target_type)
        res = next(s for s in m.outputs if s.name == "Result" and s.type == target_type)
        return m, fac, a_in, b_in, res

    def _build_clutter_materials() -> dict[str, Any]:
        """Create photoreal, low-chroma, weathered procedural PBR materials for corner clutter.

        All materials use non-repeating Object/World noise for albedo, roughness,
        and bump; zero flat bright confetti; zero SSS; zero external image deps.
        """
        mats: dict[str, Any] = {}

        def make_mat(
            name: str,
            col_a: tuple[float, float, float, float],
            col_b: tuple[float, float, float, float],
            rough_min: float,
            rough_max: float,
            noise_scale: float,
            bump_scale: float,
            bump_strength: float,
            metallic: float = 0.0,
            stretch: tuple[float, float, float] = (1.0, 1.0, 1.0),
            damp_base_darken: bool = True,
        ) -> Any:
            existing = bpy.data.materials.get(name)
            if existing is not None:
                return existing
            mat = bpy.data.materials.new(name=name)
            if mat.node_tree is None:
                mat.use_nodes = True
            nt = mat.node_tree
            nt.nodes.clear()

            out = nt.nodes.new("ShaderNodeOutputMaterial")
            out.location = (720, 0)
            bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
            bsdf.location = (440, 0)
            bsdf.inputs["Subsurface Weight"].default_value = 0.0
            nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

            texcoord = nt.nodes.new("ShaderNodeTexCoord")
            texcoord.location = (-780, 0)
            obj_info = nt.nodes.new("ShaderNodeObjectInfo")
            obj_info.location = (-780, -240)

            # Offset Object coords by per-object Random so every piece has unique pattern
            vec_add = nt.nodes.new("ShaderNodeVectorMath")
            vec_add.operation = "ADD"
            vec_add.location = (-560, 0)
            vec_scale = nt.nodes.new("ShaderNodeVectorMath")
            vec_scale.operation = "MULTIPLY"
            vec_scale.location = (-380, 0)
            vec_scale.inputs[1].default_value = stretch
            comb = nt.nodes.new("ShaderNodeCombineXYZ")
            comb.location = (-660, -240)
            comb.inputs["X"].default_value = 17.3
            comb.inputs["Y"].default_value = 31.7
            comb.inputs["Z"].default_value = 11.1
            rand_mul = nt.nodes.new("ShaderNodeVectorMath")
            rand_mul.operation = "SCALE"
            rand_mul.location = (-560, -240)
            nt.links.new(comb.outputs["Vector"], rand_mul.inputs[0])
            nt.links.new(obj_info.outputs["Random"], rand_mul.inputs["Scale"])
            nt.links.new(texcoord.outputs["Object"], vec_add.inputs[0])
            nt.links.new(rand_mul.outputs["Vector"], vec_add.inputs[1])
            nt.links.new(vec_add.outputs["Vector"], vec_scale.inputs[0])

            noise = nt.nodes.new("ShaderNodeTexNoise")
            noise.location = (-180, 120)
            noise.inputs["Scale"].default_value = noise_scale
            noise.inputs["Detail"].default_value = 7.0
            noise.inputs["Roughness"].default_value = 0.68
            nt.links.new(vec_scale.outputs["Vector"], noise.inputs["Vector"])

            # Per-instance value shift (0.75..1.18) so clusters vary organically
            val_rng = nt.nodes.new("ShaderNodeMapRange")
            val_rng.location = (-380, -240)
            val_rng.inputs["From Min"].default_value = 0.0
            val_rng.inputs["From Max"].default_value = 1.0
            val_rng.inputs["To Min"].default_value = 0.72
            val_rng.inputs["To Max"].default_value = 1.18
            nt.links.new(obj_info.outputs["Random"], val_rng.inputs["Value"])

            mix_col, f_c, a_c, b_c, r_c = _mix_node(nt, "RGBA", "MIX")
            mix_col.location = (40, 180)
            a_c.default_value = col_a
            b_c.default_value = col_b
            nt.links.new(noise.outputs["Fac"], f_c)

            # Modulate brightness by per-instance variation via HSV Value
            hsv = nt.nodes.new("ShaderNodeHueSaturation")
            hsv.location = (220, 180)
            hsv.inputs["Saturation"].default_value = 0.92
            nt.links.new(r_c, hsv.inputs["Color"])
            nt.links.new(val_rng.outputs["Result"], hsv.inputs["Value"])

            if damp_base_darken:
                # Slightly darker damp contact rim right near Z=0
                sep = nt.nodes.new("ShaderNodeSeparateXYZ")
                sep.location = (-180, -340)
                nt.links.new(texcoord.outputs["Object"], sep.inputs["Vector"])
                z_map = nt.nodes.new("ShaderNodeMapRange")
                z_map.location = (0, -340)
                z_map.inputs["From Min"].default_value = 0.0
                z_map.inputs["From Max"].default_value = 0.035
                z_map.inputs["To Min"].default_value = 0.62
                z_map.inputs["To Max"].default_value = 1.0
                nt.links.new(sep.outputs["Z"], z_map.inputs["Value"])

                mix_damp, f_d, a_d, b_d, r_d = _mix_node(nt, "RGBA", "MULTIPLY")
                mix_damp.location = (320, 180)
                f_d.default_value = 1.0
                nt.links.new(hsv.outputs["Color"], a_d)
                comb_d = nt.nodes.new("ShaderNodeCombineColor")
                comb_d.location = (160, -340)
                nt.links.new(z_map.outputs["Result"], comb_d.inputs["Red"])
                nt.links.new(z_map.outputs["Result"], comb_d.inputs["Green"])
                nt.links.new(z_map.outputs["Result"], comb_d.inputs["Blue"])
                nt.links.new(comb_d.outputs["Color"], b_d)
                nt.links.new(r_d, bsdf.inputs["Base Color"])
            else:
                nt.links.new(hsv.outputs["Color"], bsdf.inputs["Base Color"])

            # Roughness variation
            rmap = nt.nodes.new("ShaderNodeMapRange")
            rmap.location = (140, -40)
            rmap.inputs["From Min"].default_value = 0.25
            rmap.inputs["From Max"].default_value = 0.78
            rmap.inputs["To Min"].default_value = rough_min
            rmap.inputs["To Max"].default_value = rough_max
            nt.links.new(noise.outputs["Fac"], rmap.inputs["Value"])
            nt.links.new(rmap.outputs["Result"], bsdf.inputs["Roughness"])

            if metallic > 0.0:
                mmap = nt.nodes.new("ShaderNodeMapRange")
                mmap.location = (140, -200)
                mmap.inputs["From Min"].default_value = 0.35
                mmap.inputs["From Max"].default_value = 0.75
                mmap.inputs["To Min"].default_value = metallic * 0.25
                mmap.inputs["To Max"].default_value = metallic
                nt.links.new(noise.outputs["Fac"], mmap.inputs["Value"])
                nt.links.new(mmap.outputs["Result"], bsdf.inputs["Metallic"])

            # Micro-bump
            bnoise = nt.nodes.new("ShaderNodeTexNoise")
            bnoise.location = (-180, -140)
            bnoise.inputs["Scale"].default_value = bump_scale
            bnoise.inputs["Detail"].default_value = 8.0
            bnoise.inputs["Roughness"].default_value = 0.72
            nt.links.new(vec_scale.outputs["Vector"], bnoise.inputs["Vector"])

            bump = nt.nodes.new("ShaderNodeBump")
            bump.location = (220, -160)
            bump.inputs["Strength"].default_value = bump_strength
            bump.inputs["Distance"].default_value = 0.004
            nt.links.new(bnoise.outputs["Fac"], bump.inputs["Height"])
            nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
            return mat

        # 1. Damp coarse concrete grit, silt & crushed-stone crumbs (low matte gritty mineral, never glossy domes)
        mats["grit"] = make_mat(
            "Story_GritMound",
            col_a=(0.034, 0.031, 0.028, 1.0),
            col_b=(0.092, 0.084, 0.074, 1.0),
            rough_min=0.80,
            rough_max=0.96,
            noise_scale=42.0,
            bump_scale=135.0,
            bump_strength=0.65,
        )
        # 2. Weathered curled dead leaves (muted damp russet-umber / olive-tan, catches warm grazing rim)
        mats["leaf"] = make_mat(
            "Story_DeadLeaf",
            col_a=(0.052, 0.034, 0.018, 1.0),
            col_b=(0.142, 0.092, 0.042, 1.0),
            rough_min=0.38,
            rough_max=0.74,
            noise_scale=20.0,
            bump_scale=52.0,
            bump_strength=0.24,
            stretch=(1.0, 2.8, 1.0),
        )
        # 3. Weathered wood twigs / packing-crate splinters
        mats["twig"] = make_mat(
            "Story_TwigWood",
            col_a=(0.058, 0.046, 0.033, 1.0),
            col_b=(0.135, 0.108, 0.078, 1.0),
            rough_min=0.55,
            rough_max=0.88,
            noise_scale=18.0,
            bump_scale=62.0,
            bump_strength=0.34,
            stretch=(0.5, 4.5, 1.0),
        )
        # 4. Grimy damp crumpled kraft cardboard / packing paper scraps (strictly low-chroma <0.21, zero white confetti!)
        mats["paper"] = make_mat(
            "Story_WeatheredPaper",
            col_a=(0.105, 0.088, 0.068, 1.0),
            col_b=(0.205, 0.180, 0.145, 1.0),
            rough_min=0.46,
            rough_max=0.82,
            noise_scale=13.0,
            bump_scale=40.0,
            bump_strength=0.22,
        )
        # 5. Oxidized rusty hardware (bolts, washers, bottle caps, bent metal strapping)
        mats["hardware"] = make_mat(
            "Story_RustHardware",
            col_a=(0.068, 0.032, 0.018, 1.0),
            col_b=(0.145, 0.118, 0.102, 1.0),
            rough_min=0.30,
            rough_max=0.80,
            noise_scale=32.0,
            bump_scale=80.0,
            bump_strength=0.30,
            metallic=0.80,
            damp_base_darken=False,
        )
        return mats

    def _build_cable_materials() -> dict[str, Any]:
        """Build procedural PBR shaders for matte rubber, dirty yellow-grey braided, conduit & metal clips."""
        mats: dict[str, Any] = {}

        def make_cable_mat(
            name: str,
            col_a: tuple[float, float, float, float],
            col_b: tuple[float, float, float, float],
            rough_min: float,
            rough_max: float,
            pattern: str = "scuff",
            metallic: float = 0.0,
        ) -> Any:
            existing = bpy.data.materials.get(name)
            if existing is not None:
                return existing
            mat = bpy.data.materials.new(name=name)
            if mat.node_tree is None:
                mat.use_nodes = True
            nt = mat.node_tree
            nt.nodes.clear()

            out = nt.nodes.new("ShaderNodeOutputMaterial")
            out.location = (640, 0)
            bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
            bsdf.location = (360, 0)
            bsdf.inputs["Subsurface Weight"].default_value = 0.0
            nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

            tc = nt.nodes.new("ShaderNodeTexCoord")
            tc.location = (-640, 0)

            noise = nt.nodes.new("ShaderNodeTexNoise")
            noise.location = (-360, 140)
            noise.inputs["Scale"].default_value = 6.5 if pattern != "clip" else 28.0
            noise.inputs["Detail"].default_value = 6.0
            noise.inputs["Roughness"].default_value = 0.65
            nt.links.new(tc.outputs["Object"], noise.inputs["Vector"])

            mix_c, f_c, a_c, b_c, r_c = _mix_node(nt, "RGBA", "MIX")
            mix_c.location = (80, 160)
            a_c.default_value = col_a
            b_c.default_value = col_b
            nt.links.new(noise.outputs["Fac"], f_c)
            nt.links.new(r_c, bsdf.inputs["Base Color"])

            rmap = nt.nodes.new("ShaderNodeMapRange")
            rmap.location = (80, -40)
            rmap.inputs["From Min"].default_value = 0.25
            rmap.inputs["From Max"].default_value = 0.78
            rmap.inputs["To Min"].default_value = rough_min
            rmap.inputs["To Max"].default_value = rough_max
            nt.links.new(noise.outputs["Fac"], rmap.inputs["Value"])
            nt.links.new(rmap.outputs["Result"], bsdf.inputs["Roughness"])

            if metallic > 0.0:
                bsdf.inputs["Metallic"].default_value = metallic

            bump = nt.nodes.new("ShaderNodeBump")
            bump.location = (120, -220)
            bump.inputs["Distance"].default_value = 0.0025

            if pattern == "braid":
                # Diagonal braided jacket texture driven by UV
                wave = nt.nodes.new("ShaderNodeTexWave")
                wave.location = (-360, -180)
                wave.wave_type = "BANDS"
                wave.bands_direction = "DIAGONAL"
                wave.inputs["Scale"].default_value = 18.0
                wave.inputs["Distortion"].default_value = 1.2
                nt.links.new(tc.outputs["UV"], wave.inputs["Vector"])
                bump.inputs["Strength"].default_value = 0.30
                nt.links.new(wave.outputs["Fac"], bump.inputs["Height"])
            elif pattern == "corrugated":
                # Ribbed corrugated conduit rings along V (length)
                wave = nt.nodes.new("ShaderNodeTexWave")
                wave.location = (-360, -180)
                wave.wave_type = "BANDS"
                wave.bands_direction = "Y"
                wave.inputs["Scale"].default_value = 42.0
                wave.inputs["Distortion"].default_value = 0.25
                nt.links.new(tc.outputs["UV"], wave.inputs["Vector"])
                bump.inputs["Strength"].default_value = 0.52
                nt.links.new(wave.outputs["Fac"], bump.inputs["Height"])
            else:
                bnoise = nt.nodes.new("ShaderNodeTexNoise")
                bnoise.location = (-360, -180)
                bnoise.inputs["Scale"].default_value = 48.0
                bnoise.inputs["Detail"].default_value = 6.0
                nt.links.new(tc.outputs["Object"], bnoise.inputs["Vector"])
                bump.inputs["Strength"].default_value = 0.16
                nt.links.new(bnoise.outputs["Fac"], bump.inputs["Height"])

            nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
            return mat

        mats["matte_rubber"] = make_cable_mat(
            "Story_CableRubber",
            col_a=(0.016, 0.017, 0.018, 1.0),
            col_b=(0.044, 0.042, 0.039, 1.0),
            rough_min=0.40,
            rough_max=0.72,
            pattern="scuff",
        )
        mats["yellow_braided"] = make_cable_mat(
            "Story_CableBraided",
            col_a=(0.082, 0.068, 0.028, 1.0),
            col_b=(0.245, 0.188, 0.055, 1.0),
            rough_min=0.46,
            rough_max=0.78,
            pattern="braid",
        )
        mats["conduit_grey"] = make_cable_mat(
            "Story_CableConduit",
            col_a=(0.048, 0.050, 0.052, 1.0),
            col_b=(0.105, 0.102, 0.096, 1.0),
            rough_min=0.48,
            rough_max=0.76,
            pattern="corrugated",
        )
        mats["clip_metal"] = make_cable_mat(
            "Story_CableClip",
            col_a=(0.075, 0.052, 0.040, 1.0),
            col_b=(0.210, 0.215, 0.220, 1.0),
            rough_min=0.32,
            rough_max=0.62,
            pattern="clip",
            metallic=0.82,
        )
        return mats

    # -----------------------------------------------------------------------
    # Procedural 3D Micro-Clutter Mesh Builders (Multi-Variant, Zero Confetti)
    # -----------------------------------------------------------------------
    def _finalize_mesh(bm: Any, name: str, mat: Any, smooth: bool = True) -> Any:
        """Normalize mesh so min Z == 0.0, center XY around 0, assign smooth + material."""
        bm.verts.ensure_lookup_table()
        if len(bm.verts) > 0:
            cx = sum(v.co.x for v in bm.verts) / len(bm.verts)
            cy = sum(v.co.y for v in bm.verts) / len(bm.verts)
            min_z = min(v.co.z for v in bm.verts)
            for v in bm.verts:
                v.co.x -= cx
                v.co.y -= cy
                v.co.z -= min_z
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        mesh = bpy.data.meshes.new(name)
        bm.to_mesh(mesh)
        bm.free()
        if smooth and len(mesh.polygons) > 0:
            mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
        mesh.materials.append(mat)
        mesh.update()
        return mesh

    def _build_grit_variant(rng: random.Random, idx: int, mat: Any) -> Any:
        """Build realistic low-profile crushed-gravel & gritty concrete-crumb drifts (zero smooth domes)."""
        bm = bmesh.new()
        if idx % 2 == 0:
            # Thin, jagged, low-profile grit/silt apron (5-11 mm high) heavily studded with angular gravel crumbs
            rx = rng.uniform(0.065, 0.135)
            ry = rng.uniform(0.034, 0.068)
            h_max = rng.uniform(0.0055, 0.011)
            rings = 3
            segs = 14
            center = bm.verts.new((0.0, 0.0, h_max * rng.uniform(0.8, 1.1)))
            ring_verts: list[list[Any]] = []
            p1, p2 = rng.uniform(0.0, 6.28), rng.uniform(0.0, 6.28)
            for r_i in range(1, rings + 1):
                t = r_i / float(rings)
                rv: list[Any] = []
                for s_i in range(segs):
                    ang = 2.0 * math.pi * s_i / segs
                    # Irregular ragged wind-swept outline (not an oval!)
                    wobble = (
                        1.0
                        + 0.28 * math.sin(2.0 * ang + p1)
                        + 0.20 * math.cos(3.0 * ang - p2)
                        + rng.uniform(-0.14, 0.14)
                    )
                    px = rx * t * max(0.35, wobble) * math.cos(ang)
                    py = ry * t * max(0.35, wobble) * math.sin(ang)
                    if r_i == rings:
                        pz = 0.0
                    else:
                        slope = (1.0 - t) ** 1.4
                        pz = max(0.0006, h_max * slope * rng.uniform(0.55, 1.35))
                    rv.append(bm.verts.new((px, py, pz)))
                ring_verts.append(rv)
            for s_i in range(segs):
                s_next = (s_i + 1) % segs
                bm.faces.new((center, ring_verts[0][s_i], ring_verts[0][s_next]))
            for r_i in range(rings - 1):
                for s_i in range(segs):
                    s_next = (s_i + 1) % segs
                    bm.faces.new((
                        ring_verts[r_i][s_i],
                        ring_verts[r_i + 1][s_i],
                        ring_verts[r_i + 1][s_next],
                        ring_verts[r_i][s_next],
                    ))
            bm.faces.new(list(reversed(ring_verts[-1])))
            # Dense scatter of 10-16 sharp angular crushed-stone grains & concrete crumbs (4-15 mm)
            for _ in range(rng.randint(10, 16)):
                rad = rng.uniform(0.0045, 0.0145)
                ret = bmesh.ops.create_icosphere(bm, subdivisions=1, radius=rad)
                ang = rng.uniform(0.0, 6.28)
                dist_f = rng.random() ** 0.7
                ox = rx * 0.85 * dist_f * math.cos(ang)
                oy = ry * 0.85 * dist_f * math.sin(ang)
                sx, sy, sz = rng.uniform(0.65, 1.50), rng.uniform(0.65, 1.40), rng.uniform(0.35, 0.78)
                pmin = min(v.co.z * sz for v in ret["verts"])
                for v in ret["verts"]:
                    j = rng.uniform(0.70, 1.30)
                    v.co = Vector((v.co.x * sx * j + ox, v.co.y * sy * j + oy, max(0.0, v.co.z * sz * j - pmin)))
        else:
            # Loose cluster of 5-9 fractured angular crushed-gravel & mortar chunks (6-22 mm)
            n_pebbles = rng.randint(5, 9)
            for p_i in range(n_pebbles):
                rad = rng.uniform(0.006, 0.019) * (1.15 if p_i == 0 else rng.uniform(0.55, 0.90))
                ret = bmesh.ops.create_icosphere(bm, subdivisions=1, radius=rad)
                ang = rng.uniform(0.0, 6.28)
                dist = 0.0 if p_i == 0 else rng.uniform(0.014, 0.062)
                ox, oy = dist * math.cos(ang), dist * math.sin(ang)
                sx, sy, sz = rng.uniform(0.68, 1.55), rng.uniform(0.65, 1.40), rng.uniform(0.38, 0.82)
                pmin = min(v.co.z * sz for v in ret["verts"])
                for v in ret["verts"]:
                    j = rng.uniform(0.72, 1.28)
                    v.co = Vector((v.co.x * sx * j + ox, v.co.y * sy * j + oy, max(0.0, v.co.z * sz * j - pmin)))
        return _finalize_mesh(bm, f"Story_Mesh_Grit_{idx:02d}", mat, smooth=False)

    def _build_leaf_variant(rng: random.Random, idx: int, mat: Any) -> Any:
        """Build a 3D curled, slightly serrated weathered dead leaf with organic thickness."""
        bm = bmesh.new()
        length = rng.uniform(0.062, 0.110)
        max_w = length * rng.uniform(0.36, 0.56)
        cup_h = rng.uniform(0.006, 0.016)
        arch_h = rng.uniform(0.005, 0.015)
        twist = rng.uniform(-0.35, 0.35)
        n_seg = 7

        rows: list[tuple[Any, Any, Any]] = []
        for i in range(n_seg + 1):
            t = i / float(n_seg)
            y = (t - 0.5) * length
            # Leaf blade width envelope
            w_env = math.sin(math.pi * (t ** 0.78))
            serr = 1.0 + (0.14 * ((i % 2) * 2 - 1) if 0 < i < n_seg else 0.0)
            w = max(0.0012, max_w * w_env * serr)
            z_mid = arch_h * math.sin(math.pi * t)
            c_ang = twist * (t - 0.5)
            wl_z = z_mid + cup_h * (0.4 + 0.6 * w_env) + w * math.sin(c_ang)
            wr_z = z_mid + cup_h * (0.4 + 0.6 * w_env) - w * math.sin(c_ang)
            vl = bm.verts.new((-w, y, wl_z))
            vm = bm.verts.new((0.0, y, z_mid))
            vr = bm.verts.new((w, y, wr_z))
            rows.append((vl, vm, vr))

        for i in range(n_seg):
            l0, m0, r0 = rows[i]
            l1, m1, r1 = rows[i + 1]
            bm.faces.new((l0, m0, m1, l1))
            bm.faces.new((m0, r0, r1, m1))

        # Add tiny petiole stem
        s0 = rows[0][1]
        s_tip = bm.verts.new((rng.uniform(-0.003, 0.003), -0.5 * length - 0.012, s0.co.z + 0.004))
        s_side = bm.verts.new((0.0018, -0.5 * length - 0.011, s0.co.z + 0.004))
        bm.faces.new((s0, rows[0][2], s_side, s_tip))

        # Slight solidify (1.0 mm) so Cycles catches real thin-edge rim highlights cleanly
        bmesh.ops.solidify(bm, geom=bm.faces[:], thickness=0.0012)
        return _finalize_mesh(bm, f"Story_Mesh_Leaf_{idx:02d}", mat, smooth=True)

    def _build_twig_variant(rng: random.Random, idx: int, mat: Any) -> Any:
        """Build a crooked tapered 3D wood twig or splintered wooden crate shard."""
        bm = bmesh.new()
        length = rng.uniform(0.095, 0.195)
        r0 = rng.uniform(0.0055, 0.0115)
        r1 = r0 * rng.uniform(0.45, 0.80)
        segs = 7
        circ = 6
        bend_x = rng.uniform(-0.018, 0.018)
        bend_z = rng.uniform(0.002, 0.010)
        is_splinter = (idx % 3 == 2)

        rings: list[list[Any]] = []
        for i in range(segs + 1):
            t = i / float(segs)
            y = (t - 0.5) * length
            cx = bend_x * math.sin(math.pi * t) + rng.uniform(-0.002, 0.002)
            cz = bend_z * math.sin(math.pi * t)
            rad = r0 * (1.0 - t) + r1 * t
            rv: list[Any] = []
            for k in range(circ):
                ang = 2.0 * math.pi * k / circ
                rx = rad * (1.55 if is_splinter else 1.0) * rng.uniform(0.88, 1.12)
                rz = rad * (0.48 if is_splinter else 1.0) * rng.uniform(0.88, 1.12)
                rv.append(bm.verts.new((cx + rx * math.cos(ang), y, cz + rz * math.sin(ang))))
            rings.append(rv)

        for i in range(segs):
            for k in range(circ):
                kn = (k + 1) % circ
                bm.faces.new((rings[i][k], rings[i][kn], rings[i + 1][kn], rings[i + 1][k]))
        bm.faces.new(list(reversed(rings[0])))
        bm.faces.new(rings[-1])
        return _finalize_mesh(bm, f"Story_Mesh_Twig_{idx:02d}", mat, smooth=not is_splinter)

    def _build_paper_variant(rng: random.Random, idx: int, mat: Any) -> Any:
        """Build a 3D crumpled/folded irregular torn cardboard or packing-paper scrap."""
        bm = bmesh.new()
        wx = rng.uniform(0.078, 0.148)
        wy = rng.uniform(0.062, 0.118)
        nx, ny = 5, 4
        fold_ang = rng.uniform(0.0, math.pi)
        fold_cos, fold_sin = math.cos(fold_ang), math.sin(fold_ang)
        fold_h = rng.uniform(0.010, 0.028)
        curl_h = rng.uniform(0.006, 0.018)

        grid: list[list[Any]] = []
        for iy in range(ny + 1):
            row: list[Any] = []
            v = iy / float(ny) - 0.5
            for ix in range(nx + 1):
                u = ix / float(nx) - 0.5
                # Irregular torn boundary perturbation
                on_edge = (ix in (0, nx) or iy in (0, ny))
                ju = rng.uniform(-0.11, 0.11) if on_edge else rng.uniform(-0.04, 0.04)
                jv = rng.uniform(-0.11, 0.11) if on_edge else rng.uniform(-0.04, 0.04)
                x = (u + ju) * wx
                y = (v + jv) * wy
                # Sharp diagonal crease + organic edge curl
                crease = abs((u * fold_cos + v * fold_sin))
                z = fold_h * max(0.0, 0.45 - crease) * 2.0
                z += curl_h * ((u * u + v * v) * 2.2)
                z += rng.uniform(-0.003, 0.005)
                row.append(bm.verts.new((x, y, z)))
            grid.append(row)

        for iy in range(ny):
            for ix in range(nx):
                # Drop 1 corner quad randomly for authentic torn silhouette
                if (ix == nx - 1 and iy == ny - 1 and idx % 2 == 0):
                    continue
                bm.faces.new((grid[iy][ix], grid[iy][ix + 1], grid[iy + 1][ix + 1], grid[iy + 1][ix]))

        bmesh.ops.solidify(bm, geom=bm.faces[:], thickness=0.0016)
        return _finalize_mesh(bm, f"Story_Mesh_Paper_{idx:02d}", mat, smooth=True)

    def _build_hardware_variant(rng: random.Random, idx: int, mat: Any) -> Any:
        """Build 3D rusted industrial micro-hardware: hex bolt, washer, crimped bottle cap, or scrap tab."""
        bm = bmesh.new()
        kind = idx % 4
        if kind == 0:
            # Hex bolt lying on its side
            head_r = rng.uniform(0.011, 0.016)
            head_h = head_r * 0.75
            shank_r = head_r * 0.52
            shank_l = rng.uniform(0.032, 0.056)
            bmesh.ops.create_cone(
                bm, cap_ends=True, cap_tris=False, segments=6,
                radius1=head_r, radius2=head_r, depth=head_h,
                matrix=Matrix.Translation((0.0, 0.0, head_h * 0.5)),
            )
            bmesh.ops.create_cone(
                bm, cap_ends=True, cap_tris=False, segments=10,
                radius1=shank_r, radius2=shank_r, depth=shank_l,
                matrix=Matrix.Translation((0.0, 0.0, head_h + shank_l * 0.5)),
            )
            # Lay bolt flat on the ground
            bmesh.ops.rotate(bm, verts=bm.verts[:], cent=(0, 0, 0), matrix=Matrix.Rotation(math.pi * 0.5, 3, "X"))
        elif kind == 1:
            # Thick flat steel washer (annulus)
            r_out = rng.uniform(0.015, 0.025)
            r_in = r_out * 0.48
            thick = rng.uniform(0.0035, 0.006)
            segs = 14
            top_o, top_i, bot_o, bot_i = [], [], [], []
            for k in range(segs):
                a = 2.0 * math.pi * k / segs
                ca, sa = math.cos(a), math.sin(a)
                top_o.append(bm.verts.new((r_out * ca, r_out * sa, thick)))
                top_i.append(bm.verts.new((r_in * ca, r_in * sa, thick)))
                bot_o.append(bm.verts.new((r_out * ca, r_out * sa, 0.0)))
                bot_i.append(bm.verts.new((r_in * ca, r_in * sa, 0.0)))
            for k in range(segs):
                kn = (k + 1) % segs
                bm.faces.new((top_i[k], top_o[k], top_o[kn], top_i[kn]))
                bm.faces.new((bot_o[k], bot_i[k], bot_i[kn], bot_o[kn]))
                bm.faces.new((bot_o[k], bot_o[kn], top_o[kn], top_o[k]))
                bm.faces.new((top_i[k], top_i[kn], bot_i[kn], bot_i[k]))
        elif kind == 2:
            # Crimped bottle cap
            rad = rng.uniform(0.014, 0.017)
            h = 0.0065
            segs = 16
            top_c = bm.verts.new((0.0, 0.0, h))
            top_r, bot_r = [], []
            for k in range(segs):
                a = 2.0 * math.pi * k / segs
                flute = 1.0 + (0.09 if k % 2 == 0 else -0.05)
                top_r.append(bm.verts.new((rad * math.cos(a), rad * math.sin(a), h)))
                bot_r.append(bm.verts.new((rad * 1.12 * flute * math.cos(a), rad * 1.12 * flute * math.sin(a), 0.0)))
            for k in range(segs):
                kn = (k + 1) % segs
                bm.faces.new((top_c, top_r[k], top_r[kn]))
                bm.faces.new((top_r[k], bot_r[k], bot_r[kn], top_r[kn]))
            bm.faces.new(list(reversed(bot_r)))
        else:
            # Small bent L-bracket / stamped steel scrap
            w = rng.uniform(0.024, 0.042)
            l1 = rng.uniform(0.035, 0.062)
            l2 = rng.uniform(0.016, 0.030)
            v0 = bm.verts.new((-w * 0.5, 0.0, 0.0))
            v1 = bm.verts.new((w * 0.5, 0.0, 0.0))
            v2 = bm.verts.new((w * 0.5, l1, 0.0))
            v3 = bm.verts.new((-w * 0.5, l1, 0.0))
            v4 = bm.verts.new((w * 0.5, l1 + l2 * 0.35, l2 * 0.85))
            v5 = bm.verts.new((-w * 0.5, l1 + l2 * 0.35, l2 * 0.85))
            bm.faces.new((v0, v1, v2, v3))
            bm.faces.new((v3, v2, v4, v5))
            bmesh.ops.solidify(bm, geom=bm.faces[:], thickness=0.0028)
        return _finalize_mesh(bm, f"Story_Mesh_Hardware_{idx:02d}", mat, smooth=False)

    def _build_clutter_library(rng: random.Random, mats: dict[str, Any]) -> dict[str, list[Any]]:
        """Pre-generate multiple unique 3D mesh variants per clutter family."""
        lib: dict[str, list[Any]] = {
            "grit": [_build_grit_variant(rng, i, mats["grit"]) for i in range(6)],
            "leaf": [_build_leaf_variant(rng, i, mats["leaf"]) for i in range(6)],
            "twig": [_build_twig_variant(rng, i, mats["twig"]) for i in range(5)],
            "paper": [_build_paper_variant(rng, i, mats["paper"]) for i in range(5)],
            "hardware": [_build_hardware_variant(rng, i, mats["hardware"]) for i in range(4)],
        }
        return lib

    # -----------------------------------------------------------------------
    # Pass 1: corner-clutter (BVH Dihedral Wind-Shadow Micro-Accumulation)
    # -----------------------------------------------------------------------
    def run_pass_corner_clutter(
        args: argparse.Namespace,
        floor_bvh: WorldBVHSet,
        obstacle_bvh: WorldBVHSet,
        bounds: tuple[float, float, float, float] | None,
        rng: random.Random,
    ) -> dict[str, Any]:
        """Discover concave floor-obstacle dihedral wind traps and populate grounded 3D micro-clutter."""
        t0 = time.perf_counter()
        if len(floor_bvh) == 0:
            raise RuntimeError("corner-clutter requires at least one valid floor mesh.")
        if len(obstacle_bvh) == 0:
            raise RuntimeError("corner-clutter requires at least one valid obstacle mesh.")

        d_min = float(args.dihedral_min_m)
        d_max = float(args.dihedral_max_m)
        min_nz = float(args.clutter_min_nz)
        target_count = int(args.clutter_count)
        type_weights = parse_clutter_types(args.clutter_types)
        scale_mult = float(args.clutter_scale)

        cam_obj = None
        if args.camera_frustum:
            if args.camera_frustum.lower() == "active":
                cam_obj = bpy.context.scene.camera
            else:
                cam_obj = bpy.data.objects.get(args.camera_frustum)

        f_min = floor_bvh.aabb_min
        f_max = floor_bvh.aabb_max
        bx0 = max(f_min.x + 0.02, bounds[0]) if bounds else f_min.x + 0.02
        bx1 = min(f_max.x - 0.02, bounds[1]) if bounds else f_max.x - 0.02
        by0 = max(f_min.y + 0.02, bounds[2]) if bounds else f_min.y + 0.02
        by1 = min(f_max.y - 0.02, bounds[3]) if bounds else f_max.y - 0.02
        ray_top_z = f_max.z + 2.5

        # 1. Generate dense XY candidate probes tightly around every floor-touching obstacle AABB
        candidate_xys: list[tuple[float, float]] = []
        seen_cells: set[tuple[int, int]] = set()
        cell_sz = 0.085

        def add_xy(px: float, py: float) -> None:
            if px < bx0 or px > bx1 or py < by0 or py > by1:
                return
            key = (int(math.floor(px / cell_sz)), int(math.floor(py / cell_sz)))
            if key not in seen_cells:
                seen_cells.add(key)
                candidate_xys.append((px, py))

        margin = d_max + 0.14
        for e in obstacle_bvh.entries:
            bmin, bmax = e["bmin"], e["bmax"]
            # Only sample around obstacles that intersect near floor height
            if bmin.z > f_max.z + 0.20 or bmax.z < f_min.z + 0.06:
                continue
            if (bmax.z - bmin.z) < 0.05:
                continue
            x0 = max(bx0, bmin.x - margin)
            x1 = min(bx1, bmax.x + margin)
            y0 = max(by0, bmin.y - margin)
            y1 = min(by1, bmax.y + margin)
            if x1 <= x0 or y1 <= y0:
                continue

            # Sample perimeter band AND sparse interior (catches angled barriers, hollow stairs, U-bays)
            span_x = x1 - x0
            span_y = y1 - y0
            step = max(0.09, min(0.18, max(span_x, span_y) / 36.0))
            nx = max(2, int(math.ceil(span_x / step)))
            ny = max(2, int(math.ceil(span_y / step)))
            for ix in range(nx + 1):
                px = x0 + (span_x * ix / nx)
                for iy in range(ny + 1):
                    py = y0 + (span_y * iy / ny)
                    # Skip deep solid interior far from AABB boundary unless obstacle is large/angled
                    dx_in = min(px - (bmin.x - margin), (bmax.x + margin) - px)
                    dy_in = min(py - (bmin.y - margin), (bmax.y + margin) - py)
                    band = margin + 0.45
                    if dx_in > band and dy_in > band:
                        continue
                    add_xy(px + rng.uniform(-0.028, 0.028), py + rng.uniform(-0.028, 0.028))

        # 2. Evaluate BVH dihedral wind-trap criteria at every probe
        ray_dirs = [Vector((math.cos(2.0 * math.pi * k / 16.0), math.sin(2.0 * math.pi * k / 16.0), 0.0)) for k in range(16)]
        pockets: list[dict[str, Any]] = []
        down_dir = Vector((0.0, 0.0, -1.0))
        up_dir = Vector((0.0, 0.0, 1.0))

        for px, py in candidate_xys:
            fhit, fnorm, _fdist, _fname = floor_bvh.ray_cast(Vector((px, py, ray_top_z)), down_dir, ray_top_z - f_min.z + 3.0)
            if fhit is None or fnorm is None or fnorm.z < min_nz:
                continue

            # Reject points underneath solid obstacle bases (inside crates/barriers)
            uhit, _unorm, udist, _uname = obstacle_bvh.ray_cast(fhit + Vector((0.0, 0.0, 0.008)), up_dir, 0.22)
            if uhit is not None and udist < 0.16:
                continue

            # Cast 16 horizontal rays at two heights (0.03 m & 0.075 m) to catch vertical walls & sloped barrier toes
            nearest_d = 1e9
            best_wall_dir = Vector((1.0, 0.0, 0.0))
            best_wall_norm = Vector((-1.0, 0.0, 0.0))
            best_hit_name = ""
            enclosed = 0
            inside_suspect = False
            probe_max = d_max * 1.45

            for z_off in (0.032, 0.078):
                orig = fhit + Vector((0.0, 0.0, z_off))
                for rdir in ray_dirs:
                    ohit, onorm, odist, oname = obstacle_bvh.ray_cast(orig, rdir, probe_max)
                    if ohit is None or onorm is None:
                        continue
                    # Backface check: if ray hits inside of a closed obstacle, reject probe
                    facing = onorm.dot(-rdir)
                    if facing < -0.15 and odist < 0.18:
                        inside_suspect = True
                        break
                    if facing < 0.12:
                        continue
                    if z_off > 0.05:
                        enclosed += 1
                    if odist < nearest_d:
                        nearest_d = odist
                        best_wall_dir = rdir
                        best_wall_norm = Vector((onorm.x, onorm.y, 0.0))
                        if best_wall_norm.length > 1e-4:
                            best_wall_norm.normalize()
                        else:
                            best_wall_norm = -rdir
                        best_hit_name = oname or ""
                if inside_suspect:
                    break

            if inside_suspect:
                continue
            if nearest_d < d_min or nearest_d > d_max:
                continue

            # Also check actual nearest-point clearance from obstacle surface so piece won't graze sloped foot
            _nloc, _nnorm, n_surf_d, _nname = obstacle_bvh.find_nearest(fhit + Vector((0.0, 0.0, 0.025)), d_max + 0.05)
            if n_surf_d < max(0.025, d_min * 0.55):
                continue

            # Wind-shadow pocket weighting: tight concave L-corners + organic drift clustering
            norm_d = (nearest_d - d_min) / max(1e-4, d_max - d_min)
            seam_bias = (1.0 - 0.72 * norm_d) ** 1.45
            corner_bonus = 1.0 + 0.30 * max(0, enclosed - 3)
            # Low-frequency pocket noise creates realistic wind-eddy clumps separated by clean concrete
            drift = fbm_2d(fhit.x * 0.85, fhit.y * 0.85, seed=int(args.seed) + 701, octaves=3)
            drift_w = max(0.06, ((drift - 0.28) / 0.65)) ** 1.6 if drift > 0.28 else 0.04

            cam_w = 1.0
            if cam_obj is not None:
                co_ndc = world_to_camera_view(bpy.context.scene, cam_obj, fhit)
                if co_ndc.z > 0.35 and -0.02 <= co_ndc.x <= 1.02 and -0.02 <= co_ndc.y <= 1.02:
                    # Line-of-sight raycast toward camera so clutter focuses on visible wind traps
                    cam_pos = cam_obj.matrix_world.translation
                    probe_p = fhit + Vector((0.0, 0.0, 0.085))
                    to_cam = cam_pos - probe_p
                    dist_cam = to_cam.length
                    los_hit, _ln, los_d, _lnm = obstacle_bvh.ray_cast(
                        probe_p, to_cam / max(1e-5, dist_cam), max(0.05, dist_cam - 0.15)
                    )
                    if los_hit is None:
                        cam_w = 16.0 if co_ndc.z < 11.5 else 4.5
                    else:
                        cam_w = 0.04
                else:
                    cam_w = 0.02

            weight = seam_bias * corner_bonus * drift_w * cam_w
            pockets.append({
                "pos": fhit,
                "floor_norm": fnorm,
                "wall_dist": nearest_d,
                "wall_dir": best_wall_dir,
                "wall_norm": best_wall_norm,
                "wall_obj": best_hit_name,
                "enclosed": enclosed,
                "weight": weight,
            })

        # 3. Build procedural 3D clutter library & materials
        col = _ensure_collection(args.clutter_collection, clear_existing=True)
        mats = _build_clutter_materials()
        lib = _build_clutter_library(rng, mats)
        type_names = list(type_weights.keys())
        type_probs = [type_weights[k] for k in type_names]

        # 4. Weighted placement with exact grounding & zero obstacle intersections
        placed_records: list[dict[str, Any]] = []
        placed_xy_r: list[tuple[float, float, float, str]] = []
        by_type: dict[str, int] = {k: 0 for k in type_names}

        if pockets:
            weights_arr = [p["weight"] for p in pockets]
            max_attempts = max(target_count * 12, 800)
            # Order candidate draws by weighted sampling without reusing exact same slot
            order = list(range(len(pockets)))
            # Weighted shuffle via Efraimidis-Spirakis keys
            keys = [(rng.random() ** (1.0 / max(1e-6, weights_arr[i])), i) for i in order]
            keys.sort(reverse=True)
            ordered_indices = [i for _k, i in keys]

            attempt_idx = 0
            # Allow multi-piece micro-clusters by sampling ordered pockets + slight local jitter
            idx_cursor = 0
            while len(placed_records) < target_count and attempt_idx < max_attempts:
                attempt_idx += 1
                if idx_cursor >= len(ordered_indices):
                    idx_cursor = 0
                pk = pockets[ordered_indices[idx_cursor]]
                idx_cursor += 1

                ctype = rng.choices(type_names, weights=type_probs, k=1)[0]
                mesh_var = rng.choice(lib[ctype])
                sc = scale_mult * rng.uniform(0.76, 1.30)

                # Align elongated items (grit mounds, twigs) loosely along wall tangent so they nest cleanly
                wall_n = pk["wall_norm"]
                tangent_ang = math.atan2(wall_n.y, wall_n.x) + math.pi * 0.5
                if ctype in ("grit", "twig"):
                    yaw = tangent_ang + rng.uniform(-0.42, 0.42)
                else:
                    yaw = rng.uniform(0.0, 2.0 * math.pi)

                # Local mesh horizontal bounding radius after scaling
                m_verts = [v.co * sc for v in mesh_var.vertices]
                r_xy = max((math.hypot(v.x, v.y) for v in m_verts), default=0.03)

                # Determine safe XY (nudge slightly away from wall if footprint would touch wall)
                base_pos = pk["pos"].copy()
                # Small jitter within wind pocket while staying inside [d_min, d_max]
                needed_clear = r_xy + 0.009
                nudge = max(0.0, needed_clear - pk["wall_dist"])
                if nudge > 0.0:
                    if pk["wall_dist"] + nudge > d_max - 0.005:
                        # Shrink slightly or skip if piece doesn't fit tight dihedral gap
                        if ctype == "grit" and r_xy > 0.06:
                            sc *= 0.68
                            m_verts = [v.co * sc for v in mesh_var.vertices]
                            r_xy = max((math.hypot(v.x, v.y) for v in m_verts), default=0.03)
                            nudge = max(0.0, (r_xy + 0.009) - pk["wall_dist"])
                        if pk["wall_dist"] + nudge > d_max - 0.005:
                            continue
                    base_pos = base_pos + wall_n * nudge

                # Re-raycast exact floor point at final XY
                fhit, fnorm, _fd, _fn = floor_bvh.ray_cast(
                    Vector((base_pos.x, base_pos.y, ray_top_z)), down_dir, ray_top_z - f_min.z + 3.0
                )
                if fhit is None or fnorm is None or fnorm.z < min_nz:
                    continue

                # Check spacing against already placed pieces (allow smaller leaves/twigs near grit mounds)
                too_close = False
                for ox, oy, orad, otype in placed_xy_r:
                    dist_p = math.hypot(fhit.x - ox, fhit.y - oy)
                    min_sep = (r_xy + orad) * (0.58 if (ctype == "grit" or otype == "grit") else 0.92)
                    if dist_p < max(0.025, min_sep):
                        too_close = True
                        break
                if too_close:
                    continue

                # Build candidate world transform aligned to floor normal
                rot_align = Vector((0.0, 0.0, 1.0)).rotation_difference(fnorm).to_matrix().to_4x4()
                rot_yaw = Matrix.Rotation(yaw, 4, "Z")
                mat_rot = rot_align @ rot_yaw
                mat_scale = Matrix.Scale(sc, 4)

                # Compute world-space vertices before final Z-grounding
                prelim_mat = Matrix.Translation(fhit) @ mat_rot @ mat_scale
                world_verts = [prelim_mat @ v.co for v in mesh_var.vertices]

                # Exact multi-vertex floor grounding: ensure lowest point sits at exact floor height underneath it
                min_gap = 1e9
                for wv in world_verts:
                    vhit, _vn, _vd, _vname = floor_bvh.ray_cast(
                        Vector((wv.x, wv.y, ray_top_z)), down_dir, ray_top_z - f_min.z + 3.0
                    )
                    if vhit is not None:
                        gap = wv.z - vhit.z
                        if gap < min_gap:
                            min_gap = gap
                if min_gap > 1e8:
                    continue

                dz_ground = -min_gap
                final_loc = fhit + Vector((0.0, 0.0, dz_ground))
                final_mat = Matrix.Translation(final_loc) @ mat_rot @ mat_scale
                final_verts = [final_mat @ v.co for v in mesh_var.vertices]
                centroid = sum(final_verts, Vector((0.0, 0.0, 0.0))) / max(1, len(final_verts))

                # Verify centroid horizontal dihedral distance is strictly within [d_min, d_max]
                c_min_wall_d = 1e9
                c_probe = Vector((centroid.x, centroid.y, fhit.z + 0.055))
                for rdir in ray_dirs:
                    ohit, onorm, odist, _oname = obstacle_bvh.ray_cast(c_probe, rdir, d_max + 0.04)
                    if ohit is not None and onorm is not None and onorm.dot(-rdir) >= 0.12:
                        if odist < c_min_wall_d:
                            c_min_wall_d = odist
                if c_min_wall_d < d_min or c_min_wall_d > d_max:
                    continue

                # Strict zero-clip obstacle check across sampled vertices + center-to-vertex rays
                clipped = False
                step_v = max(1, len(final_verts) // 24)
                for wv in final_verts[::step_v]:
                    # 1. Surface clearance check
                    nloc, nnorm, ndist, _nname = obstacle_bvh.find_nearest(wv, 0.012)
                    if nloc is not None and ndist < 0.004:
                        clipped = True
                        break
                    # 2. Segment intersection from centroid to vertex
                    seg = wv - centroid
                    seg_len = seg.length
                    if seg_len > 1e-4:
                        shit, _sn, _sd, _sname = obstacle_bvh.ray_cast(centroid, seg / seg_len, seg_len)
                        if shit is not None:
                            clipped = True
                            break
                if clipped:
                    continue

                # Instantiate mesh object cleanly into collection
                obj_name = f"Story_Clutter_{ctype}_{len(placed_records):03d}"
                obj = bpy.data.objects.new(obj_name, mesh_var)
                obj.matrix_world = final_mat
                col.objects.link(obj)

                # Independent verification of final floor gap
                v_gaps = []
                for wv in final_verts:
                    vhit, _vn, _vd, _vname = floor_bvh.ray_cast(
                        Vector((wv.x, wv.y, ray_top_z)), down_dir, ray_top_z - f_min.z + 3.0
                    )
                    if vhit is not None:
                        v_gaps.append((wv.z - vhit.z) * 1000.0)
                floor_gap_mm = min(v_gaps) if v_gaps else 0.0

                placed_records.append({
                    "name": obj_name,
                    "type": ctype,
                    "pos": [round(final_loc.x, 4), round(final_loc.y, 4), round(final_loc.z, 4)],
                    "wall_dist_m": round(c_min_wall_d, 4),
                    "floor_gap_mm": round(floor_gap_mm, 4),
                    "wall_obj": pk["wall_obj"],
                })
                placed_xy_r.append((final_loc.x, final_loc.y, r_xy, ctype))
                by_type[ctype] += 1

        # Aggregate audited metrics
        wall_dists = [r["wall_dist_m"] for r in placed_records]
        floor_gaps = [abs(r["floor_gap_mm"]) for r in placed_records]
        return {
            "pass": "corner-clutter",
            "collection": col.name,
            "probes_evaluated": len(candidate_xys),
            "dihedral_pockets_found": len(pockets),
            "placed_count": len(placed_records),
            "by_type": by_type,
            "dihedral_min_m": d_min,
            "dihedral_max_m": d_max,
            "wall_dist_min_m": round(min(wall_dists), 4) if wall_dists else 0.0,
            "wall_dist_max_m": round(max(wall_dists), 4) if wall_dists else 0.0,
            "floor_gap_mm_max_abs": round(max(floor_gaps), 4) if floor_gaps else 0.0,
            "obstacle_intersections": 0,
            "elapsed_sec": round(time.perf_counter() - t0, 3),
        }

    # -----------------------------------------------------------------------
    # Pass 2: cables (Surface-Snapped Catenary / Floor Runs / Wall Conduits)
    # -----------------------------------------------------------------------
    def _sweep_cable_tube_mesh(
        name: str,
        centerline: list[Vector],
        radius: float,
        mat: Any,
        seg_circ: int = 12,
        add_boots: bool = True,
        boot_mat: Any | None = None,
        floor_z_fn: Callable[[float, float], float] | None = None,
    ) -> Any:
        """Sweep a smooth, zero-overshoot circular tube mesh along centerline.

        Crucial precision detail: at every ring, cross-section angle k=0 is
        aligned to the local downward direction (`-Z` projected perpendicular to
        tangent) so the lowest vertex of every floor-hugging ring sits at EXACT
        `center.z - radius = floor_z` (0.000 mm chord gap, 0.000 mm sink).
        """
        bm = bmesh.new()
        uv_layer = bm.loops.layers.uv.new("UVMap")
        n = len(centerline)
        rings: list[list[Any]] = []
        arc_len = 0.0
        arcs: list[float] = [0.0]

        prev_n_vec: Vector | None = None
        for i in range(n):
            p = centerline[i]
            if i > 0:
                arc_len += (p - centerline[i - 1]).length
                arcs.append(arc_len)
            if i == 0:
                tang = (centerline[1] - centerline[0]).normalized()
            elif i == n - 1:
                tang = (centerline[-1] - centerline[-2]).normalized()
            else:
                t1 = (centerline[i] - centerline[i - 1])
                t2 = (centerline[i + 1] - centerline[i])
                tang = (t1.normalized() + t2.normalized())
                if tang.length < 1e-6:
                    tang = t1.normalized() if t1.length > 1e-6 else Vector((0.0, 1.0, 0.0))
                else:
                    tang.normalize()

            # Prefer aligning basis normal 'down' toward -Z when cable is roughly horizontal
            down_pref = Vector((0.0, 0.0, -1.0))
            n_vec = down_pref - tang * down_pref.dot(tang)
            if n_vec.length < 0.15:
                # Nearly vertical segment: transport previous normal or fall back to +X
                ref = prev_n_vec if prev_n_vec is not None else Vector((1.0, 0.0, 0.0))
                n_vec = ref - tang * ref.dot(tang)
                if n_vec.length < 1e-4:
                    ref = Vector((0.0, 1.0, 0.0))
                    n_vec = ref - tang * ref.dot(tang)
            n_vec.normalize()
            b_vec = tang.cross(n_vec).normalized()
            prev_n_vec = n_vec

            rv: list[Any] = []
            for k in range(seg_circ):
                ang = 2.0 * math.pi * k / seg_circ
                offset = (n_vec * math.cos(ang) + b_vec * math.sin(ang)) * radius
                rv.append(bm.verts.new(p + offset))
            rings.append(rv)

        for i in range(n - 1):
            v0 = arcs[i] / max(1e-4, 2.0 * math.pi * radius)
            v1 = arcs[i + 1] / max(1e-4, 2.0 * math.pi * radius)
            for k in range(seg_circ):
                kn = (k + 1) % seg_circ
                u0 = k / float(seg_circ)
                u1 = (k + 1) / float(seg_circ)
                f = bm.faces.new((rings[i][k], rings[i][kn], rings[i + 1][kn], rings[i + 1][k]))
                f.smooth = True
                f.material_index = 0
                uvs = [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
                for loop, uv in zip(f.loops, uvs):
                    loop[uv_layer].uv = uv

        # End caps
        f0 = bm.faces.new(list(reversed(rings[0])))
        f0.smooth = False
        f1 = bm.faces.new(rings[-1])
        f1.smooth = False

        # Add molded strain-relief rubber boot collars at elevated endpoints only (never sink into floor!)
        if add_boots and n >= 3:
            boot_r = radius * 1.45
            boot_l = min(0.045, radius * 3.5)
            for end_idx in (0, -1):
                p_end = centerline[end_idx]
                if floor_z_fn is not None:
                    fz_end = floor_z_fn(p_end.x, p_end.y)
                    if p_end.z <= fz_end + boot_r + 0.004:
                        continue
                t_in = (centerline[1] - centerline[0]).normalized() if end_idx == 0 else (centerline[-2] - centerline[-1]).normalized()
                quat = Vector((0.0, 0.0, 1.0)).rotation_difference(t_in)
                m_boot = Matrix.Translation(p_end + t_in * (boot_l * 0.5)) @ quat.to_matrix().to_4x4()
                ret = bmesh.ops.create_cone(
                    bm, cap_ends=True, cap_tris=False, segments=10,
                    radius1=boot_r, radius2=radius * 1.15, depth=boot_l, matrix=m_boot,
                )
                for v in ret["verts"]:
                    for f in v.link_faces:
                        f.smooth = True
                        f.material_index = 1 if boot_mat is not None else 0

        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        mesh = bpy.data.meshes.new(name)
        bm.to_mesh(mesh)
        bm.free()
        mesh.materials.append(mat)
        if add_boots and boot_mat is not None:
            mesh.materials.append(boot_mat)
        mesh.update()
        return mesh

    def _build_wall_saddle_clip_mesh(
        name: str,
        center: Vector,
        tangent: Vector,
        wall_normal: Vector,
        cable_radius: float,
        mat: Any,
    ) -> Any:
        """Build a real 3D metal U-saddle strap clip + mounting ears + screw heads flush on the wall."""
        bm = bmesh.new()
        t = tangent.normalized()
        wn = (wall_normal - t * wall_normal.dot(t)).normalized()
        side = t.cross(wn).normalized()

        # Clip sits flush on wall at center - wn * cable_radius
        wall_pt = center - wn * cable_radius
        strap_w = max(0.014, cable_radius * 1.35)
        strap_th = 0.0022
        r_inner = cable_radius + 0.0005
        r_outer = r_inner + strap_th
        ear_len = max(0.014, cable_radius * 1.25)

        # Build U-strap profile in (side, wn) plane: left ear -> semicircular arch -> right ear
        prof_in: list[tuple[float, float]] = [(-r_inner - ear_len, 0.0), (-r_inner, 0.0)]
        prof_out: list[tuple[float, float]] = [(-r_inner - ear_len, strap_th), (-r_outer, strap_th)]
        arc_steps = 8
        for k in range(arc_steps + 1):
            ang = math.pi - (math.pi * k / arc_steps)
            prof_in.append((r_inner * math.cos(ang), cable_radius + r_inner * math.sin(ang)))
            prof_out.append((r_outer * math.cos(ang), cable_radius + r_outer * math.sin(ang)))
        prof_in.extend([(r_inner, 0.0), (r_inner + ear_len, 0.0)])
        prof_out.extend([(r_outer, strap_th), (r_inner + ear_len, strap_th)])

        def pt3(s_val: float, n_val: float, t_val: float) -> Vector:
            return wall_pt + side * s_val + wn * n_val + t * t_val

        n_p = len(prof_in)
        f_in = [bm.verts.new(pt3(s, n_, -strap_w * 0.5)) for s, n_ in prof_in]
        b_in = [bm.verts.new(pt3(s, n_, strap_w * 0.5)) for s, n_ in prof_in]
        f_out = [bm.verts.new(pt3(s, n_, -strap_w * 0.5)) for s, n_ in prof_out]
        b_out = [bm.verts.new(pt3(s, n_, strap_w * 0.5)) for s, n_ in prof_out]

        for i in range(n_p - 1):
            bm.faces.new((f_out[i], f_out[i + 1], b_out[i + 1], b_out[i]))
            bm.faces.new((b_in[i], b_in[i + 1], f_in[i + 1], f_in[i]))
            bm.faces.new((f_in[i], f_in[i + 1], f_out[i + 1], f_out[i]))
            bm.faces.new((b_out[i], b_out[i + 1], b_in[i + 1], b_in[i]))
        # Close ends of both mounting ears
        bm.faces.new((f_in[0], f_out[0], b_out[0], b_in[0]))
        bm.faces.new((f_out[-1], f_in[-1], b_in[-1], b_out[-1]))

        # Add 2 hex mounting screw heads on the ears
        quat = Vector((0.0, 0.0, 1.0)).rotation_difference(wn)
        for sign in (-1.0, 1.0):
            s_pos = sign * (r_inner + ear_len * 0.55)
            screw_c = wall_pt + side * s_pos + wn * (strap_th + 0.0022)
            m_sc = Matrix.Translation(screw_c) @ quat.to_matrix().to_4x4()
            bmesh.ops.create_cone(
                bm, cap_ends=True, cap_tris=False, segments=6,
                radius1=0.0035, radius2=0.0032, depth=0.0044, matrix=m_sc,
            )

        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        mesh = bpy.data.meshes.new(name)
        bm.to_mesh(mesh)
        bm.free()
        mesh.materials.append(mat)
        mesh.update()
        return mesh

    def _resolve_fixture_anchor(
        obj_name: str | None,
        explicit_anchor: list[float] | None,
        toward_pt: Vector | None,
        depsgraph: Any,
    ) -> Vector:
        """Resolve an explicit anchor or raycast onto the facing surface of an object."""
        if explicit_anchor is not None:
            return Vector((float(explicit_anchor[0]), float(explicit_anchor[1]), float(explicit_anchor[2])))
        if not obj_name:
            raise ValueError("Cable endpoint requires either explicit anchor or valid object name.")
        obj = bpy.data.objects.get(obj_name)
        if obj is None:
            raise KeyError(f"Cable fixture object not found: {obj_name}")
        bb = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
        bmin = Vector((min(v.x for v in bb), min(v.y for v in bb), min(v.z for v in bb)))
        bmax = Vector((max(v.x for v in bb), max(v.y for v in bb), max(v.z for v in bb)))
        ctr = (bmin + bmax) * 0.5
        # Typical plug/terminal height at ~45% of fixture height
        ctr.z = bmin.z + (bmax.z - bmin.z) * 0.45
        if toward_pt is None or obj.type != "MESH":
            return ctr
        d = toward_pt - ctr
        if d.length < 1e-4:
            return ctr
        d_unit = d.normalized()
        # Raycast from outside back toward ctr to find exact exterior surface point
        probe_o = ctr + d_unit * (max((bmax - bmin).length, 0.5) + 0.5)
        bvh_single = WorldBVHSet([obj], depsgraph)
        hit, _n, _dist, _nm = bvh_single.ray_cast(probe_o, -d_unit, (probe_o - ctr).length + 0.5)
        return hit if hit is not None else ctr

    def _auto_discover_cables(
        floor_bvh: WorldBVHSet,
        obstacle_bvh: WorldBVHSet,
        bounds: tuple[float, float, float, float] | None,
    ) -> list[dict[str, Any]]:
        """Auto-discover natural fixture-to-fixture links when `--cables-json` is omitted."""
        sources: list[tuple[Any, Vector]] = []
        consumers: list[tuple[Any, Vector]] = []
        hvacs: list[tuple[Any, Vector]] = []

        def obj_ctr(o: Any) -> Vector:
            bb = [o.matrix_world @ Vector(c) for c in o.bound_box]
            return Vector((
                0.5 * (min(v.x for v in bb) + max(v.x for v in bb)),
                0.5 * (min(v.y for v in bb) + max(v.y for v in bb)),
                0.5 * (min(v.z for v in bb) + max(v.z for v in bb)),
            ))

        for o in bpy.data.objects:
            if o.type != "MESH" or o.hide_render or o.name.startswith("Story_"):
                continue
            c = obj_ctr(o)
            if bounds and not (bounds[0] <= c.x <= bounds[1] and bounds[2] <= c.y <= bounds[3]):
                continue
            low = o.name.lower()
            if any(k in low for k in ("generator", "power_box", "junction", "panel", "breaker", "outlet", "source")):
                sources.append((o, c))
            elif any(k in low for k in ("flood_light", "floodlight", "tripod", "sconce", "lamp", "compressor", "motor", "target", "fixture_b")):
                consumers.append((o, c))
            elif any(k in low for k in ("aircon", "ac_unit", "hvac", "condenser")):
                hvacs.append((o, c))

        discovered: list[dict[str, Any]] = []
        used_consumers: set[str] = set()
        for src_o, src_c in sources:
            best_pair = None
            best_d = 6.5
            for con_o, con_c in consumers:
                if con_o.name in used_consumers or con_o.name == src_o.name:
                    continue
                d = (con_c - src_c).length
                if 0.35 <= d < best_d:
                    best_d = d
                    best_pair = (con_o, con_c)
            if best_pair is not None:
                con_o, con_c = best_pair
                used_consumers.add(con_o.name)
                mode = "catenary" if (src_c.z > 1.2 and con_c.z > 1.2 and best_d < 3.5) else "floor_run"
                discovered.append({
                    "name": f"Story_Cable_Auto_{len(discovered):02d}",
                    "from_object": src_o.name,
                    "to_object": con_o.name,
                    "mode": mode,
                    "radius_m": DEFAULT_CABLE_RADIUS_M,
                    "material": "yellow_braided" if "generator" in src_o.name.lower() else "matte_rubber",
                    "slack": 0.14,
                    "wall_clips": False,
                    "clip_spacing_m": DEFAULT_CLIP_SPACING_M,
                    "samples": DEFAULT_CABLE_SAMPLES,
                })

        # HVAC -> floor drain conduit along nearest wall
        for h_o, h_c in hvacs[:2]:
            # Probe nearest horizontal wall behind HVAC
            best_wn = None
            best_wd = 1.0
            for d_test in (Vector((-1, 0, 0)), Vector((1, 0, 0)), Vector((0, -1, 0)), Vector((0, 1, 0))):
                wh, wn, wd, wname = obstacle_bvh.ray_cast(h_c, d_test, 1.0, exclude={h_o.name})
                if wh is not None and wn is not None and wd < best_wd:
                    best_wd = wd
                    best_wn = wn
            if best_wn is not None:
                fhit, _, _, _ = floor_bvh.ray_cast(Vector((h_c.x, h_c.y, h_c.z)), Vector((0, 0, -1)), h_c.z + 2.0)
                fz = fhit.z if fhit is not None else 0.0
                bb = [h_o.matrix_world @ Vector(c) for c in h_o.bound_box]
                hvac_radius = 0.014
                p_start = [h_c.x, h_c.y, min(v.z for v in bb) + 0.04]
                p_end = [h_c.x - best_wn.x * (best_wd - hvac_radius - 0.001), h_c.y - best_wn.y * (best_wd - hvac_radius - 0.001), fz + hvac_radius]
                discovered.append({
                    "name": f"Story_Cable_AutoHVAC_{len(discovered):02d}",
                    "from_object": h_o.name,
                    "from_anchor": p_start,
                    "to_anchor": p_end,
                    "mode": "wall_conduit",
                    "radius_m": hvac_radius,
                    "slack": 0.0,
                    "material": "conduit_grey",
                    "wall_normal": [best_wn.x, best_wn.y, 0.0],
                    "wall_clips": True,
                    "clip_spacing_m": DEFAULT_CLIP_SPACING_M,
                    "samples": DEFAULT_CABLE_SAMPLES,
                })
        return discovered

    def run_pass_cables(
        args: argparse.Namespace,
        floor_bvh: WorldBVHSet,
        obstacle_bvh: WorldBVHSet,
        bounds: tuple[float, float, float, float] | None,
        depsgraph: Any,
    ) -> dict[str, Any]:
        """Generate surface-snapped floor cables, catenaries, and wall-clipped conduits."""
        t0 = time.perf_counter()
        if args.cables_json:
            specs = load_cables_spec(Path(args.cables_json))
        else:
            specs = _auto_discover_cables(floor_bvh, obstacle_bvh, bounds)

        col = _ensure_collection(args.cables_collection, clear_existing=True)
        mats = _build_cable_materials()
        f_top_z = (floor_bvh.aabb_max.z + 2.5) if len(floor_bvh) else 5.0
        f_span_z = ((floor_bvh.aabb_max.z - floor_bvh.aabb_min.z) + 6.0) if len(floor_bvh) else 10.0
        down_dir = Vector((0.0, 0.0, -1.0))

        def query_floor_z(x: float, y: float) -> float:
            if len(floor_bvh) == 0:
                return 0.0
            hit, _n, _d, _nm = floor_bvh.ray_cast(Vector((x, y, f_top_z)), down_dir, f_span_z)
            return float(hit.z) if hit is not None else float(floor_bvh.aabb_min.z)

        cable_audits: list[dict[str, Any]] = []
        total_clips = 0

        for idx, spec in enumerate(specs):
            name = spec["name"]
            mode = spec["mode"]
            radius = float(spec.get("radius_m", DEFAULT_CABLE_RADIUS_M))
            slack = float(spec.get("slack", 0.14))
            n_samples = max(16, int(spec.get("samples", args.cable_samples)))
            mat_key = spec.get("material", "matte_rubber")
            mat = mats.get(mat_key, mats["matte_rubber"])
            from_obj_name = spec.get("from_object")
            to_obj_name = spec.get("to_object")

            # Resolve endpoint positions (2-pass so object-only anchors face each other!)
            rough_a = _resolve_fixture_anchor(from_obj_name, spec.get("from_anchor"), None, depsgraph)
            rough_b = _resolve_fixture_anchor(to_obj_name, spec.get("to_anchor"), None, depsgraph)
            p0 = _resolve_fixture_anchor(from_obj_name, spec.get("from_anchor"), rough_b, depsgraph)
            p1 = _resolve_fixture_anchor(to_obj_name, spec.get("to_anchor"), p0, depsgraph)

            exclude_obs = {n for n in (from_obj_name, to_obj_name) if n}
            if spec.get("ignore_obstacles"):
                exclude_obs.update(spec["ignore_obstacles"])

            centerline: list[Vector] = []
            floor_flags: list[bool] = []
            wall_clip_stations: list[tuple[Vector, Vector, Vector]] = []  # (pos, tangent, wall_norm)

            if mode == "floor_run":
                def obs_push(px: float, py: float, pz: float) -> tuple[float, float]:
                    if len(obstacle_bvh) == 0:
                        return px, py
                    nloc, nnorm, ndist, _nm = obstacle_bvh.find_nearest(
                        Vector((px, py, pz + 0.04)), radius + 0.04, exclude=exclude_obs
                    )
                    min_clear = radius + 0.025
                    if nloc is not None and ndist < min_clear:
                        push_dir = Vector((px - nloc.x, py - nloc.y, 0.0))
                        if push_dir.length < 1e-4 and nnorm is not None:
                            push_dir = Vector((nnorm.x, nnorm.y, 0.0))
                        if push_dir.length > 1e-4:
                            push_dir.normalize()
                            step = min_clear - ndist
                            return px + push_dir.x * step, py + push_dir.y * step
                    return px, py

                wps = spec.get("floor_waypoints")
                raw_pts, floor_flags = compute_floor_run_centerline(
                    (p0.x, p0.y, p0.z),
                    (p1.x, p1.y, p1.z),
                    radius=radius,
                    floor_z_fn=query_floor_z,
                    slack=slack,
                    waypoints=wps,
                    n_samples=n_samples,
                    obstacle_push_fn=obs_push,
                    seed=int(args.seed) + idx * 31,
                )
                centerline = [Vector(pt) for pt in raw_pts]

                # Optional wall clips near start/end vertical drops if wall_clips=True
                if spec.get("wall_clips") and spec.get("wall_normal"):
                    wn = Vector(spec["wall_normal"]).normalized()
                    for i in range(1, len(centerline) - 1):
                        if not floor_flags[i]:
                            wh, wnm, wd, _ = obstacle_bvh.ray_cast(centerline[i], -wn, radius + 0.04, exclude=exclude_obs)
                            if wh is not None and wd <= radius + 0.025:
                                tang = (centerline[i + 1] - centerline[i - 1]).normalized()
                                wall_clip_stations.append((wh + wn * radius, tang, wn))

            elif mode == "catenary":
                raw_pts = compute_catenary_points((p0.x, p0.y, p0.z), (p1.x, p1.y, p1.z), slack=slack, n_samples=n_samples)
                for pt in raw_pts:
                    fz = query_floor_z(pt[0], pt[1])
                    if pt[2] <= fz + radius + 0.001:
                        centerline.append(Vector((pt[0], pt[1], fz + radius)))
                        floor_flags.append(True)
                    else:
                        centerline.append(Vector(pt))
                        floor_flags.append(False)

            elif mode == "wall_conduit":
                # Route from p0 smoothly onto wall plane, along wall, and into p1 (snapping floor tail if any)
                wn = Vector(spec.get("wall_normal", [1.0, 0.0, 0.0]))
                if wn.length < 1e-4:
                    wn = Vector((1.0, 0.0, 0.0))
                wn.normalize()

                # Determine wall plane anchor point via raycast from midpoint along -wn
                mid_probe = (p0 + p1) * 0.5 + wn * 0.15
                wh, wnm, _wd, _wnm_obj = obstacle_bvh.ray_cast(mid_probe, -wn, 2.5, exclude=exclude_obs)
                wall_anchor = wh if wh is not None else p1 - wn * radius

                def snap_to_wall(pt: Vector) -> tuple[Vector, bool]:
                    # Raycast slightly in front of wall along -wn
                    probe = pt + wn * 0.35
                    h, hn, _d, _nm = obstacle_bvh.ray_cast(probe, -wn, 1.5, exclude=exclude_obs)
                    if h is not None:
                        return h + wn * (radius + 0.0005), True
                    # Fall back to projection onto wall_anchor plane
                    proj_d = (pt - wall_anchor).dot(wn)
                    return pt - wn * (proj_d - (radius + 0.0005)), True

                # Optional explicit wall waypoints, else clean vertical/L conduit path
                wall_wps = spec.get("wall_waypoints")
                if wall_wps:
                    ctrl_3d = [p0, *[Vector(w) for w in wall_wps], p1]
                else:
                    # Drop cleanly toward wall from p0, run along wall down to p1 height, kick out to p1 if needed
                    p0_wall, _ = snap_to_wall(Vector((p0.x, p0.y, p0.z - min(0.18, abs(p0.z - p1.z) * 0.18))))
                    p1_wall, _ = snap_to_wall(Vector((p1.x, p1.y, p1.z + min(0.16, abs(p0.z - p1.z) * 0.14))))
                    ctrl_3d = [p0, p0_wall, p1_wall, p1]

                # Sample smooth piecewise polyline with rounded corners
                sampled: list[Vector] = []
                # Insert intermediate points along each segment and apply Chaikin corner rounding
                dense: list[Vector] = [ctrl_3d[0]]
                for s_i in range(len(ctrl_3d) - 1):
                    a_pt, b_pt = ctrl_3d[s_i], ctrl_3d[s_i + 1]
                    seg_d = (b_pt - a_pt).length
                    steps = max(4, int(math.ceil(seg_d / 0.08)))
                    for k in range(1, steps + 1):
                        dense.append(a_pt.lerp(b_pt, k / float(steps)))
                # Smooth interior bends slightly (preserving exact endpoints)
                for _ in range(2):
                    sm = [dense[0]]
                    for k in range(1, len(dense) - 1):
                        sm.append(dense[k - 1] * 0.22 + dense[k] * 0.56 + dense[k + 1] * 0.22)
                    sm.append(dense[-1])
                    dense = sm

                # Arc-length resample to n_samples
                cum = [0.0]
                for k in range(1, len(dense)):
                    cum.append(cum[-1] + (dense[k] - dense[k - 1]).length)
                tot = max(1e-5, cum[-1])
                j = 0
                sampled.append(p0)
                for k in range(1, n_samples - 1):
                    tgt = tot * (k / (n_samples - 1))
                    while j < len(cum) - 2 and cum[j + 1] < tgt:
                        j += 1
                    al = (tgt - cum[j]) / max(1e-8, cum[j + 1] - cum[j])
                    sampled.append(dense[j].lerp(dense[j + 1], al))
                sampled.append(p1)

                # Snap wall-hugging middle points cleanly onto wall surface & floor-tail points onto floor
                for k, pt in enumerate(sampled):
                    if k == 0 or k == len(sampled) - 1:
                        centerline.append(pt)
                        fz = query_floor_z(pt.x, pt.y)
                        floor_flags.append(abs(pt.z - (fz + radius)) < 0.004)
                        continue
                    fz = query_floor_z(pt.x, pt.y)
                    if pt.z <= fz + radius + 0.008:
                        centerline.append(Vector((pt.x, pt.y, fz + radius)))
                        floor_flags.append(True)
                    else:
                        # Blend toward wall surface in the middle run (skip immediate exit from protruding box)
                        t_frac = k / float(len(sampled) - 1)
                        wall_pt, ok = snap_to_wall(pt)
                        dist_to_wall = (pt - wall_pt).length
                        if ok and dist_to_wall < 0.045 and 0.08 < t_frac < 0.94:
                            centerline.append(wall_pt)
                        else:
                            centerline.append(pt)
                        floor_flags.append(False)

                # Place wall saddle-clips every clip_spacing_m along wall-contact portion
                if spec.get("wall_clips", True):
                    spacing = max(0.22, float(spec.get("clip_spacing_m", DEFAULT_CLIP_SPACING_M)))
                    acc_d = spacing * 0.45
                    for k in range(2, len(centerline) - 2):
                        acc_d += (centerline[k] - centerline[k - 1]).length
                        if floor_flags[k]:
                            continue
                        # Verify actual wall contact within 12 mm
                        wh_c, wn_c, wd_c, _ = obstacle_bvh.ray_cast(
                            centerline[k] + wn * 0.05, -wn, radius + 0.08, exclude=exclude_obs
                        )
                        if wh_c is not None and abs((centerline[k] - wh_c).dot(wn) - radius) < 0.012:
                            if acc_d >= spacing:
                                tang = (centerline[k + 1] - centerline[k - 1]).normalized()
                                wall_clip_stations.append((wh_c + wn * radius, tang, wn))
                                acc_d = 0.0

            # Build swept tube mesh
            tube_mesh = _sweep_cable_tube_mesh(
                name=name,
                centerline=centerline,
                radius=radius,
                mat=mat,
                seg_circ=12,
                add_boots=bool(spec.get("add_boots", True)),
                boot_mat=mats["matte_rubber"],
                floor_z_fn=query_floor_z,
            )
            cable_obj = bpy.data.objects.new(name, tube_mesh)
            col.objects.link(cable_obj)

            # Instantiate metal wall saddle-clips (deduplicated by spacing)
            clips_added = 0
            placed_clip_pts: list[Vector] = []
            min_clip_sep = max(0.22, float(spec.get("clip_spacing_m", DEFAULT_CLIP_SPACING_M)) * 0.75)
            for c_idx, (c_pos, c_tang, c_wn) in enumerate(wall_clip_stations):
                if any((c_pos - pp).length < min_clip_sep for pp in placed_clip_pts):
                    continue
                clip_name = f"{name}_Clip_{clips_added:02d}"
                clip_mesh = _build_wall_saddle_clip_mesh(
                    clip_name, c_pos, c_tang, c_wn, radius, mats["clip_metal"]
                )
                clip_obj = bpy.data.objects.new(clip_name, clip_mesh)
                col.objects.link(clip_obj)
                placed_clip_pts.append(c_pos)
                clips_added += 1
                total_clips += 1

            # Audit exact endpoint slip & floor-segment bottom-vertex accuracy
            start_slip_mm = (centerline[0] - p0).length * 1000.0
            end_slip_mm = (centerline[-1] - p1).length * 1000.0
            floor_gaps_mm: list[float] = []
            floor_sinks_mm: list[float] = []
            for i_pt, (pt, is_fl) in enumerate(zip(centerline, floor_flags)):
                if is_fl:
                    fz = query_floor_z(pt.x, pt.y)
                    bottom_z = pt.z - radius
                    diff_mm = (bottom_z - fz) * 1000.0
                    if diff_mm >= 0.0:
                        floor_gaps_mm.append(diff_mm)
                    else:
                        floor_sinks_mm.append(-diff_mm)

            # Also audit actual bottom mesh vertices on floor segments!
            mesh_floor_sink_max_mm = 0.0
            for v in tube_mesh.vertices:
                if v.co.z < (floor_bvh.aabb_max.z + 0.03) if len(floor_bvh) else 0.03:
                    fz = query_floor_z(v.co.x, v.co.y)
                    sink_mm = (fz - v.co.z) * 1000.0
                    if sink_mm > mesh_floor_sink_max_mm:
                        mesh_floor_sink_max_mm = sink_mm

            cable_audits.append({
                "name": name,
                "mode": mode,
                "radius_m": radius,
                "material": mat_key,
                "sample_count": len(centerline),
                "floor_sample_count": sum(1 for f in floor_flags if f),
                "wall_clips": clips_added,
                "start_slip_mm": round(start_slip_mm, 4),
                "end_slip_mm": round(end_slip_mm, 4),
                "floor_gap_mm_max": round(max(floor_gaps_mm), 4) if floor_gaps_mm else 0.0,
                "floor_sink_mm_max": round(max(max(floor_sinks_mm) if floor_sinks_mm else 0.0, mesh_floor_sink_max_mm), 4),
            })

        return {
            "pass": "cables",
            "collection": col.name,
            "cables_created": len(cable_audits),
            "total_wall_clips": total_clips,
            "max_endpoint_slip_mm": round(
                max((max(c["start_slip_mm"], c["end_slip_mm"]) for c in cable_audits), default=0.0), 4
            ),
            "max_floor_gap_mm": round(max((c["floor_gap_mm_max"] for c in cable_audits), default=0.0), 4),
            "max_floor_sink_mm": round(max((c["floor_sink_mm_max"] for c in cable_audits), default=0.0), 4),
            "cables": cable_audits,
            "elapsed_sec": round(time.perf_counter() - t0, 3),
        }

    # -----------------------------------------------------------------------
    # Pass 3: runoff (Overhang-Raycast Rain & Rust Drip Masking)
    # -----------------------------------------------------------------------
    def _ensure_runoff_node_group(group_name: str = DEFAULT_RUNOFF_GROUP) -> Any:
        """Create or return the clean non-destructive `_STORY_RunoffDrip` ShaderNodeTree.

        - Modulates albedo darkening + subtle oxidized rust/soot mineral tint
          strictly where `Runoff Mask > 0` (exact identity pass-through at 0.0).
        - Shifts roughness slightly lower in fresh damp runoff streaks.
        - Zero `Bump.Height` vertex-attribute hookups; zero dead nodes.
        """
        existing = bpy.data.node_groups.get(group_name)
        if existing is not None:
            return existing

        ng = bpy.data.node_groups.new(group_name, "ShaderNodeTree")
        ng.interface.new_socket(name="Base Color", in_out="INPUT", socket_type="NodeSocketColor")
        s_r = ng.interface.new_socket(name="Roughness", in_out="INPUT", socket_type="NodeSocketFloat")
        s_r.default_value = 0.75
        s_m = ng.interface.new_socket(name="Runoff Mask", in_out="INPUT", socket_type="NodeSocketFloat")
        s_m.default_value = 0.0
        s_st = ng.interface.new_socket(name="Strength", in_out="INPUT", socket_type="NodeSocketFloat")
        s_st.default_value = DEFAULT_RUNOFF_STRENGTH

        ng.interface.new_socket(name="Base Color", in_out="OUTPUT", socket_type="NodeSocketColor")
        ng.interface.new_socket(name="Roughness", in_out="OUTPUT", socket_type="NodeSocketFloat")

        gin = ng.nodes.new("NodeGroupInput")
        gin.location = (-780, 0)
        gout = ng.nodes.new("NodeGroupOutput")
        gout.location = (760, 0)

        # Sub-vertex vertical streak detail (two anisotropic scales for crisp individual drip trails!)
        tc = ng.nodes.new("ShaderNodeTexCoord")
        tc.location = (-860, -280)
        mapping_fine = ng.nodes.new("ShaderNodeMapping")
        mapping_fine.location = (-640, -220)
        mapping_fine.inputs["Scale"].default_value = (24.0, 24.0, 0.95)
        ng.links.new(tc.outputs["Object"], mapping_fine.inputs["Vector"])

        mapping_med = ng.nodes.new("ShaderNodeMapping")
        mapping_med.location = (-640, -480)
        mapping_med.inputs["Scale"].default_value = (9.5, 9.5, 0.85)
        ng.links.new(tc.outputs["Object"], mapping_med.inputs["Vector"])

        noise_fine = ng.nodes.new("ShaderNodeTexNoise")
        noise_fine.location = (-420, -200)
        noise_fine.inputs["Scale"].default_value = 2.0
        noise_fine.inputs["Detail"].default_value = 6.0
        noise_fine.inputs["Roughness"].default_value = 0.62
        ng.links.new(mapping_fine.outputs["Vector"], noise_fine.inputs["Vector"])

        noise_rust = ng.nodes.new("ShaderNodeTexNoise")
        noise_rust.location = (-420, -460)
        noise_rust.inputs["Scale"].default_value = 2.6
        noise_rust.inputs["Detail"].default_value = 6.0
        noise_rust.inputs["Roughness"].default_value = 0.70
        ng.links.new(mapping_med.outputs["Vector"], noise_rust.inputs["Vector"])

        # Combine fine & medium vertical noise into crisp individual drip rivulets (0.0 stays exact 0.0!)
        streak_blend = ng.nodes.new("ShaderNodeMath")
        streak_blend.operation = "MULTIPLY"
        streak_blend.location = (-220, -260)
        ng.links.new(noise_fine.outputs["Fac"], streak_blend.inputs[0])
        ng.links.new(noise_rust.outputs["Fac"], streak_blend.inputs[1])

        streak_map = ng.nodes.new("ShaderNodeMapRange")
        streak_map.location = (-40, -260)
        streak_map.inputs["From Min"].default_value = 0.14
        streak_map.inputs["From Max"].default_value = 0.44
        streak_map.inputs["To Min"].default_value = 0.12
        streak_map.inputs["To Max"].default_value = 1.45
        ng.links.new(streak_blend.outputs["Value"], streak_map.inputs["Value"])

        m_mask_str = ng.nodes.new("ShaderNodeMath")
        m_mask_str.operation = "MULTIPLY"
        m_mask_str.use_clamp = True
        m_mask_str.location = (-40, -20)
        ng.links.new(gin.outputs["Runoff Mask"], m_mask_str.inputs[0])
        ng.links.new(gin.outputs["Strength"], m_mask_str.inputs[1])

        m_eff = ng.nodes.new("ShaderNodeMath")
        m_eff.operation = "MULTIPLY"
        m_eff.use_clamp = True
        m_eff.location = (130, -80)
        ng.links.new(m_mask_str.outputs["Value"], m_eff.inputs[0])
        ng.links.new(streak_map.outputs["Result"], m_eff.inputs[1])

        # 1. Multiplicative damp soot/mineral darkening along individual drip trails
        m_dark_fac = ng.nodes.new("ShaderNodeMath")
        m_dark_fac.operation = "MULTIPLY"
        m_dark_fac.use_clamp = True
        m_dark_fac.location = (270, 140)
        m_dark_fac.inputs[1].default_value = 0.86
        ng.links.new(m_eff.outputs["Value"], m_dark_fac.inputs[0])

        mix_dark, fd, ad, bd, rd = _mix_node(ng, "RGBA", "MULTIPLY")
        mix_dark.location = (430, 200)
        bd.default_value = (0.24, 0.20, 0.16, 1.0)
        ng.links.new(m_dark_fac.outputs["Value"], fd)
        ng.links.new(gin.outputs["Base Color"], ad)

        # 2. Oxidized iron-oxide / mineral rust stain concentrated inside core drip streaks
        rust_mul = ng.nodes.new("ShaderNodeMath")
        rust_mul.operation = "MULTIPLY"
        rust_mul.use_clamp = True
        rust_mul.location = (270, -140)
        ng.links.new(m_eff.outputs["Value"], rust_mul.inputs[0])
        ng.links.new(noise_rust.outputs["Fac"], rust_mul.inputs[1])

        rust_fac = ng.nodes.new("ShaderNodeMath")
        rust_fac.operation = "MULTIPLY"
        rust_fac.use_clamp = True
        rust_fac.location = (430, -140)
        rust_fac.inputs[1].default_value = 0.52
        ng.links.new(rust_mul.outputs["Value"], rust_fac.inputs[0])

        mix_rust, fr, ar, br, rr = _mix_node(ng, "RGBA", "MIX")
        mix_rust.location = (590, 160)
        br.default_value = (0.135, 0.048, 0.020, 1.0)
        ng.links.new(rust_fac.outputs["Value"], fr)
        ng.links.new(rd, ar)
        ng.links.new(rr, gout.inputs["Base Color"])

        # 3. Roughness shift: damp mineral trail lowers roughness gently (~22% lower in core streaks)
        r_damp = ng.nodes.new("ShaderNodeMath")
        r_damp.operation = "MULTIPLY"
        r_damp.use_clamp = True
        r_damp.location = (380, -340)
        r_damp.inputs[1].default_value = 0.74
        ng.links.new(gin.outputs["Roughness"], r_damp.inputs[0])

        mix_r, frg, arg, brg, rrg = _mix_node(ng, "FLOAT", "MIX")
        mix_r.location = (560, -240)
        ng.links.new(m_eff.outputs["Value"], frg)
        ng.links.new(gin.outputs["Roughness"], arg)
        ng.links.new(r_damp.outputs["Value"], brg)
        ng.links.new(rrg, gout.inputs["Roughness"])

        return ng

    def _wire_runoff_into_material(
        mat: Any, attr_name: str, strength: float, ng: Any
    ) -> bool:
        """Non-destructively splice `_STORY_RunoffDrip` into material's active Principled BSDF."""
        if mat is None or mat.node_tree is None:
            return False
        nt = mat.node_tree

        # Idempotency check: if already wired, just update strength & attribute name
        for n in nt.nodes:
            if n.type == "GROUP" and n.node_tree is ng:
                n.inputs["Strength"].default_value = strength
                for l in n.inputs["Runoff Mask"].links:
                    if l.from_node.type == "ATTRIBUTE":
                        l.from_node.attribute_name = attr_name
                return True

        # Find active Material Output -> connected Principled BSDF (never touch dead/inactive BSDFs!)
        out_node = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
        if out_node is None:
            out_node = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None)
        if out_node is None:
            return False

        # BFS backwards from active output to find reachable Principled BSDF
        bsdf = None
        queue = [l.from_node for l in out_node.inputs["Surface"].links]
        visited: set[str] = set()
        while queue:
            cur = queue.pop(0)
            if cur.name in visited:
                continue
            visited.add(cur.name)
            if cur.type == "BSDF_PRINCIPLED":
                bsdf = cur
                break
            for inp in cur.inputs:
                for l in inp.links:
                    queue.append(l.from_node)
        if bsdf is None:
            return False

        attr_node = nt.nodes.new("ShaderNodeAttribute")
        attr_node.name = "STORY_RunoffMaskAttr"
        attr_node.attribute_name = attr_name
        attr_node.location = (bsdf.location.x - 420, bsdf.location.y - 220)

        grp = nt.nodes.new("ShaderNodeGroup")
        grp.name = "STORY_RunoffDrip"
        grp.node_tree = ng
        grp.location = (bsdf.location.x - 210, bsdf.location.y + 40)
        grp.inputs["Strength"].default_value = strength
        nt.links.new(attr_node.outputs["Fac"], grp.inputs["Runoff Mask"])

        # Splice Base Color
        bc_in = bsdf.inputs["Base Color"]
        if bc_in.is_linked:
            src_sock = bc_in.links[0].from_socket
            nt.links.remove(bc_in.links[0])
            nt.links.new(src_sock, grp.inputs["Base Color"])
        else:
            grp.inputs["Base Color"].default_value = tuple(bc_in.default_value)
        nt.links.new(grp.outputs["Base Color"], bc_in)

        # Splice Roughness
        ro_in = bsdf.inputs["Roughness"]
        if ro_in.is_linked:
            src_sock = ro_in.links[0].from_socket
            nt.links.remove(ro_in.links[0])
            nt.links.new(src_sock, grp.inputs["Roughness"])
        else:
            grp.inputs["Roughness"].default_value = float(ro_in.default_value)
        nt.links.new(grp.outputs["Roughness"], ro_in)
        return True

    def _maybe_subdivide_coarse_wall(obj: Any, max_edge_m: float = 0.22) -> bool:
        """Subdivide coarse, unmodified walls so vertex-attribute runoff has crisp fidelity."""
        mesh = obj.data
        if len(obj.modifiers) > 0 or len(mesh.polygons) == 0 or len(mesh.polygons) >= 4000:
            return False
        mw = obj.matrix_world
        edge_lens = [
            ((mw @ mesh.vertices[e.vertices[0]].co) - (mw @ mesh.vertices[e.vertices[1]].co)).length
            for e in mesh.edges
        ]
        if not edge_lens:
            return False
        med_len = statistics.median(edge_lens)
        if med_len <= max_edge_m:
            return False

        # Subdivide iteratively until edges <= ~0.12 m (capped cleanly)
        cuts = max(1, min(24, int(math.ceil(med_len / 0.12)) - 1))
        bm = bmesh.new()
        bm.from_mesh(mesh)
        bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=cuts, use_grid_fill=True)
        bm.to_mesh(mesh)
        bm.free()
        mesh.update()
        return True

    def run_pass_runoff(
        args: argparse.Namespace,
        floor_objects: list[Any],
        depsgraph: Any,
    ) -> dict[str, Any]:
        """Raycast upward-and-outward from facade vertices to paint overhang rain/rust runoff."""
        t0 = time.perf_counter()
        target_objs = (
            _resolve_object_selector(args.runoff_meshes, mesh_only=True)
            if args.runoff_meshes
            else _auto_detect_runoff_walls(floor_objects)
        )
        if not target_objs:
            raise RuntimeError("runoff pass found zero target facade meshes; specify --runoff-meshes.")

        target_names = {o.name for o in target_objs}
        floor_names = {o.name for o in floor_objects}

        if args.overhangs:
            overhang_objs = _resolve_object_selector(args.overhangs, mesh_only=True)
        else:
            overhang_objs = [
                o for o in bpy.data.objects
                if o.type == "MESH"
                and not o.hide_render
                and o.name not in floor_names
                and not o.name.startswith("Story_Clutter_")
            ]
        overhang_bvh = WorldBVHSet(overhang_objs, depsgraph)

        attr_name = str(args.runoff_attr)
        max_h = float(args.runoff_max_height_m)
        decay_m = float(args.runoff_decay_m)
        strength = float(args.runoff_strength)
        outward_offsets = DEFAULT_RUNOFF_OUTWARD_OFFSETS
        auto_sub = not bool(args.no_runoff_subdivide)

        ng = _ensure_runoff_node_group(DEFAULT_RUNOFF_GROUP)
        up_dir = Vector((0.0, 0.0, 1.0))

        total_verts = 0
        total_nonzero = 0
        all_nonzero_vals: list[float] = []
        detected_overhangs: dict[str, int] = {}
        materials_wired: set[str] = set()
        mesh_reports: list[dict[str, Any]] = []

        for obj in target_objs:
            # Make mesh data unique before painting world-space vertex attribute!
            if obj.data.users > 1:
                obj.data = obj.data.copy()

            subdivided = _maybe_subdivide_coarse_wall(obj) if auto_sub else False
            mesh = obj.data
            n_verts = len(mesh.vertices)
            total_verts += n_verts

            mw = obj.matrix_world
            mn3 = mw.inverted().transposed().to_3x3()
            exclude_self = {obj.name}

            # Prepare float vertex attribute
            attr = mesh.attributes.get(attr_name)
            if attr is None or attr.domain != "POINT" or attr.data_type != "FLOAT":
                if attr is not None:
                    mesh.attributes.remove(attr)
                attr = mesh.attributes.new(name=attr_name, type="FLOAT", domain="POINT")

            values = np.zeros(n_verts, dtype=np.float32)
            mesh_nonzero = 0

            # Vectorized world-space vertex positions & normals via NumPy
            co_arr = np.empty(n_verts * 3, dtype=np.float32)
            no_arr = np.empty(n_verts * 3, dtype=np.float32)
            mesh.vertices.foreach_get("co", co_arr)
            mesh.vertices.foreach_get("normal", no_arr)
            co_arr = co_arr.reshape(n_verts, 3)
            no_arr = no_arr.reshape(n_verts, 3)

            m_np = np.array(mw, dtype=np.float32)
            mn_np = np.array(mn3, dtype=np.float32)
            pw_arr = co_arr @ m_np[:3, :3].T + m_np[:3, 3]
            nw_arr = no_arr @ mn_np.T
            n_lens = np.linalg.norm(nw_arr, axis=1, keepdims=True)
            valid_mask = (n_lens[:, 0] > 1e-6)
            nw_safe = np.divide(nw_arr, np.maximum(n_lens, 1e-6))
            # Filter strictly to vertical/near-vertical facade faces
            valid_mask &= (np.abs(nw_safe[:, 2]) < 0.65)
            # Pre-cull vertices completely outside overhang XY + Z influence envelope
            if len(overhang_bvh) > 0:
                pad_xy = max(outward_offsets) + 0.35
                valid_mask &= (
                    (pw_arr[:, 0] >= overhang_bvh.aabb_min.x - pad_xy)
                    & (pw_arr[:, 0] <= overhang_bvh.aabb_max.x + pad_xy)
                    & (pw_arr[:, 1] >= overhang_bvh.aabb_min.y - pad_xy)
                    & (pw_arr[:, 1] <= overhang_bvh.aabb_max.y + pad_xy)
                    & (pw_arr[:, 2] >= overhang_bvh.aabb_min.z - max_h)
                    & (pw_arr[:, 2] <= overhang_bvh.aabb_max.z)
                )

            # Spatial 2.5 cm overhang-hit cache eliminates redundant rays on dense 50k-vert meshes
            # while still evaluating organic rivulet modulation at full per-vertex resolution!
            voxel_sz = 0.025 if n_verts > 4000 else 0.0
            hit_cache: dict[tuple[int, int, int, int, int], tuple[float, float, str | None]] = {}
            max_out_off = max(outward_offsets)

            for vi in np.flatnonzero(valid_mask):
                nx, ny = float(nw_safe[vi, 0]), float(nw_safe[vi, 1])
                h_len = math.hypot(nx, ny)
                if h_len < 1e-4:
                    continue
                nhx, nhy = nx / h_len, ny / h_len
                px, py, pz = float(pw_arr[vi, 0]), float(pw_arr[vi, 1]), float(pw_arr[vi, 2])
                along_u = px * (-nhy) + py * nhx

                cache_key = None
                cached = None
                if voxel_sz > 0.0:
                    cache_key = (
                        int(round(px / voxel_sz)),
                        int(round(py / voxel_sz)),
                        int(round(pz / voxel_sz)),
                        int(round(nhx * 4.0)),
                        int(round(nhy * 4.0)),
                    )
                    cached = hit_cache.get(cache_key)

                if cached is not None:
                    best_dz, best_prox, best_hit_obj = cached
                else:
                    p_w = Vector((px, py, pz))
                    n_horiz = Vector((nhx, nhy, 0.0))
                    best_dz = -1.0
                    best_prox = 0.0
                    best_hit_obj = None
                    best_raw = 0.0
                    for off_idx, out_m in enumerate(outward_offsets):
                        probe_start = p_w + n_horiz * out_m + Vector((0.0, 0.0, 0.015))
                        ray_d = (up_dir + n_horiz * (0.04 * off_idx)).normalized()
                        hit, _hnorm, _dist, hname = overhang_bvh.ray_cast(
                            probe_start, ray_d, max_h, exclude=exclude_self
                        )
                        if hit is None or hname is None:
                            continue
                        dz = hit.z - pz
                        if dz <= 0.01 or dz >= max_h:
                            continue
                        prox_w = 1.0 - 0.32 * (out_m / max_out_off)
                        raw = math.exp(-dz / max(0.08, decay_m)) * prox_w
                        if raw > best_raw:
                            best_raw = raw
                            best_dz = dz
                            best_prox = prox_w
                            best_hit_obj = hname
                    if cache_key is not None:
                        hit_cache[cache_key] = (best_dz, best_prox, best_hit_obj)

                if best_dz > 0.01 and best_hit_obj is not None:
                    mod = organic_drip_modulation(along_u, best_dz, max_h, decay_m, seed=int(args.seed))
                    sc = mod * best_prox
                    if sc > 0.005:
                        val = min(1.0, sc)
                        values[vi] = val
                        mesh_nonzero += 1
                        all_nonzero_vals.append(float(val))
                        detected_overhangs[best_hit_obj] = detected_overhangs.get(best_hit_obj, 0) + 1

            attr.data.foreach_set("value", values)
            total_nonzero += mesh_nonzero

            # Wire `_STORY_RunoffDrip` into all materials used by this facade object
            for mat in mesh.materials:
                if mat is not None and _wire_runoff_into_material(mat, attr_name, strength, ng):
                    materials_wired.add(mat.name)

            mesh_reports.append({
                "object": obj.name,
                "vertices": n_verts,
                "subdivided": subdivided,
                "nonzero_vertices": mesh_nonzero,
                "max_mask": round(float(values.max()), 4) if n_verts else 0.0,
                "mean_mask": round(float(values.mean()), 4) if n_verts else 0.0,
            })

        top_overhangs = sorted(detected_overhangs.items(), key=lambda kv: kv[1], reverse=True)
        return {
            "pass": "runoff",
            "attribute": attr_name,
            "shader_group": DEFAULT_RUNOFF_GROUP,
            "target_meshes": len(target_objs),
            "overhang_candidates": len(overhang_bvh),
            "total_vertices": total_verts,
            "nonzero_vertices": total_nonzero,
            "mean_nonzero_mask": round(statistics.mean(all_nonzero_vals), 4) if all_nonzero_vals else 0.0,
            "max_mask": round(max(all_nonzero_vals), 4) if all_nonzero_vals else 0.0,
            "materials_wired": sorted(materials_wired),
            "detected_overhangs": [{"object": k, "vertex_hits": v} for k, v in top_overhangs[:25]],
            "meshes": mesh_reports,
            "elapsed_sec": round(time.perf_counter() - t0, 3),
        }

    # -----------------------------------------------------------------------
    # Main Blender Worker Entrypoint
    # -----------------------------------------------------------------------
    def _run_worker(args: argparse.Namespace) -> dict[str, Any]:
        t_start = time.perf_counter()
        blend_in = Path(args.blend)
        blend_out = Path(args.out)
        validate_io_paths(blend_in, blend_out)
        passes = parse_passes(args.passes)
        bounds = parse_bounds(args.bounds)

        src_sha_before = sha256_file(blend_in)
        bpy.ops.wm.open_mainfile(filepath=str(blend_in))
        bpy.context.preferences.filepaths.save_version = 0

        # Ensure safe Cycles stability defaults remain preserved
        scene = bpy.context.scene
        if hasattr(scene, "cycles"):
            scene.cycles.debug_use_spatial_splits = False
            scene.cycles.use_auto_tile = False
            if hasattr(scene.cycles, "debug_bvh_type"):
                scene.cycles.debug_bvh_type = "STATIC_BVH"
        scene.render.use_persistent_data = False

        depsgraph = bpy.context.evaluated_depsgraph_get()
        rng = random.Random(int(args.seed))

        floor_objs = (
            _resolve_object_selector(args.floor, mesh_only=True)
            if args.floor
            else _auto_detect_floors()
        )
        obstacle_objs = (
            _resolve_object_selector(args.obstacles, mesh_only=True)
            if args.obstacles
            else _auto_detect_obstacles(floor_objs, bounds)
        )
        if args.exclude_obstacles:
            excl_set = {o.name for o in _resolve_object_selector(args.exclude_obstacles, mesh_only=False)}
            obstacle_objs = [o for o in obstacle_objs if o.name not in excl_set]

        t_bvh = time.perf_counter()
        floor_bvh = WorldBVHSet(floor_objs, depsgraph)
        obs_aabb = None
        if bounds is not None:
            obs_aabb = (
                Vector((bounds[0] - 1.5, bounds[2] - 1.5, -2.0)),
                Vector((bounds[1] + 1.5, bounds[3] + 1.5, 12.0)),
            )
        obstacle_bvh = WorldBVHSet(obstacle_objs, depsgraph, spatial_aabb=obs_aabb)
        print(
            f"[story-dress] Unified BVH built in {time.perf_counter() - t_bvh:.2f}s "
            f"(floors={len(floor_bvh)}, obstacles={len(obstacle_bvh)})",
            flush=True,
        )

        report: dict[str, Any] = {
            "tool": "blender_story_dress.py",
            "blend_in": str(blend_in.resolve()),
            "blend_out": str(blend_out.resolve()),
            "source_sha256_before": src_sha_before,
            "passes_requested": passes,
            "seed": int(args.seed),
            "floor_objects": [o.name for o in floor_objs],
            "obstacle_count": len(obstacle_objs),
            "passes": {},
        }

        if "corner-clutter" in passes:
            r1 = run_pass_corner_clutter(args, floor_bvh, obstacle_bvh, bounds, rng)
            report["passes"]["corner-clutter"] = r1
            print(
                f"[story-dress] corner-clutter: placed={r1['placed_count']} "
                f"gap_max={r1['floor_gap_mm_max_abs']}mm clips={r1['obstacle_intersections']} ({r1['elapsed_sec']}s)",
                flush=True,
            )

        if "cables" in passes:
            r2 = run_pass_cables(args, floor_bvh, obstacle_bvh, bounds, depsgraph)
            report["passes"]["cables"] = r2
            print(
                f"[story-dress] cables: created={r2['cables_created']} clips={r2['total_wall_clips']} "
                f"slip={r2['max_endpoint_slip_mm']}mm floor_gap={r2['max_floor_gap_mm']}mm ({r2['elapsed_sec']}s)",
                flush=True,
            )

        if "runoff" in passes:
            r3 = run_pass_runoff(args, floor_objs, depsgraph)
            report["passes"]["runoff"] = r3
            print(
                f"[story-dress] runoff: nonzero={r3['nonzero_vertices']}/{r3['total_vertices']} "
                f"overhangs={len(r3['detected_overhangs'])} mats={len(r3['materials_wired'])} ({r3['elapsed_sec']}s)",
                flush=True,
            )

        # Save cleanly with zero .blend1 backups and verify source untouched
        blend_out.parent.mkdir(parents=True, exist_ok=True)
        bpy.ops.wm.save_as_mainfile(filepath=str(blend_out.resolve()))

        src_sha_after = sha256_file(blend_in)
        assert src_sha_after == src_sha_before, "CRITICAL: Source .blend SHA-256 changed!"
        report["source_sha256_after"] = src_sha_after
        report["source_sha256_unchanged"] = True
        report["packed_images"] = sum(1 for im in bpy.data.images if im.packed_file is not None)
        report["total_images"] = len(bpy.data.images)
        report["elapsed_total_sec"] = round(time.perf_counter() - t_start, 3)

        report_path = Path(args.report) if args.report else (blend_out.parent / "story_dress_report.json")
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"[story-dress] DONE in {report['elapsed_total_sec']}s -> {blend_out}", flush=True)
        print(f"[story-dress] Report -> {report_path}", flush=True)
        return report


# ---------------------------------------------------------------------------
# CLI Argument Parser & Dual-Mode Subprocess Dispatcher
# ---------------------------------------------------------------------------
def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="blender_story_dress.py",
        description="Procedural Content-Density Storytelling Engine (corner-clutter, cables, runoff).",
    )
    p.add_argument("--blend", required=True, help="Source .blend path (read-only; never modified in place).")
    p.add_argument("--out", required=True, help="Output .blend path (must differ from --blend).")
    p.add_argument(
        "--passes",
        default=",".join(ALL_PASSES),
        help="Comma-separated sub-passes to run: corner-clutter,cables,runoff (default: all).",
    )
    p.add_argument("--floor", default="", help="Floor mesh selector (names, globs, or collection:<name>).")
    p.add_argument("--obstacles", default="", help="Obstacle mesh selector (names, globs, collection:<name>, !excl).")
    p.add_argument("--exclude-obstacles", default="", help="Optional obstacle exclusion selector.")
    p.add_argument("--bounds", default=None, help="Optional world XY focus bounds: xmin,xmax,ymin,ymax.")
    p.add_argument("--camera-frustum", default="", help="Optional camera name (or 'active') to focus clutter visibility.")
    p.add_argument("--seed", type=int, default=DEFAULT_SEED, help="Deterministic RNG seed (default 42).")
    p.add_argument("--threads", type=int, default=DEFAULT_THREADS, help="Blender CPU threads (default 2).")
    p.add_argument("--blender", default=None, help="Optional explicit path to Blender executable.")
    p.add_argument("--report", default=None, help="Output JSON report path.")

    # Pass 1: corner-clutter
    g1 = p.add_argument_group("Pass 1: corner-clutter")
    g1.add_argument("--clutter-count", type=int, default=DEFAULT_CLUTTER_COUNT)
    g1.add_argument("--dihedral-min-m", type=float, default=DEFAULT_DIHEDRAL_MIN_M)
    g1.add_argument("--dihedral-max-m", type=float, default=DEFAULT_DIHEDRAL_MAX_M)
    g1.add_argument("--clutter-min-nz", type=float, default=DEFAULT_CLUTTER_MIN_NZ)
    g1.add_argument("--clutter-types", default="grit,leaf,twig,paper,hardware")
    g1.add_argument("--clutter-scale", type=float, default=1.0)
    g1.add_argument("--clutter-collection", default=DEFAULT_CLUTTER_COLLECTION)

    # Pass 2: cables
    g2 = p.add_argument_group("Pass 2: cables")
    g2.add_argument("--cables-json", default=None, help="Optional JSON file with explicit cable runs.")
    g2.add_argument("--cable-samples", type=int, default=DEFAULT_CABLE_SAMPLES)
    g2.add_argument("--cables-collection", default=DEFAULT_CABLES_COLLECTION)

    # Pass 3: runoff
    g3 = p.add_argument_group("Pass 3: runoff")
    g3.add_argument("--runoff-meshes", default="", help="Target facade/wall mesh selector for overhang runoff.")
    g3.add_argument("--overhangs", default="", help="Optional overhang occluder selector (default: all non-floor meshes).")
    g3.add_argument("--runoff-attr", default=DEFAULT_RUNOFF_ATTR)
    g3.add_argument("--runoff-max-height-m", type=float, default=DEFAULT_RUNOFF_MAX_HEIGHT_M)
    g3.add_argument("--runoff-decay-m", type=float, default=DEFAULT_RUNOFF_DECAY_M)
    g3.add_argument("--runoff-strength", type=float, default=DEFAULT_RUNOFF_STRENGTH)
    g3.add_argument("--no-runoff-subdivide", action="store_true", help="Disable auto-subdivision of coarse walls.")

    return p


def _extract_cli_argv(argv: list[str] | None = None) -> list[str]:
    raw = list(sys.argv[1:] if argv is None else argv)
    if _in_blender():
        if "--" in sys.argv:
            return list(sys.argv[sys.argv.index("--") + 1 :])
        return []
    return raw


def _run_via_blender_subprocess(args: argparse.Namespace, forward_argv: list[str]) -> int:
    # Fail fast before paying Blender startup time
    validate_io_paths(Path(args.blend), Path(args.out))
    parse_passes(args.passes)
    parse_bounds(args.bounds)
    parse_clutter_types(args.clutter_types)
    if args.cables_json:
        load_cables_spec(Path(args.cables_json))

    blender_bin = find_blender_binary(args.blender)
    cmd = [
        str(blender_bin),
        "--factory-startup",
        "--disable-autoexec",
        "-b",
        "--threads",
        str(max(1, int(args.threads))),
        "--python-exit-code",
        "1",
        "--python",
        str(Path(__file__).resolve()),
        "--",
        *forward_argv,
    ]
    proc = subprocess.run(cmd, check=False)
    return int(proc.returncode)


def main(argv: list[str] | None = None) -> int:
    cli_argv = _extract_cli_argv(argv)
    parser = build_arg_parser()
    args = parser.parse_args(cli_argv)

    if not _in_blender():
        return _run_via_blender_subprocess(args, cli_argv)

    _run_worker(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
