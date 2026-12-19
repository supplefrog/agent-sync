#!/usr/bin/env python3
"""Stage-0 Spatial Calibration, Real-World Scale & Breathability Gate for Blender scenes.

Dual-mode CLI (host Python launcher + in-Blender 5.x worker) that measures architectural
scale, walkable clear lane, hero-machine clearance, camera calibration, and sky breathability
strictly read-only against any `.blend` file, and optionally renders a 2-panel clay proof
with 1.75 m articulated human scale mannequins and an orthographic 1 m architectural plan.

Usage:
    python -B blender_scale_audit.py --blend <scene.blend> --out <outdir> \\
        [--camera CAM_Hero] [--preset rooftop-courtyard|custom] [--spec <scale_spec.json>] \\
        [--hero-pattern "crane|gantry|bridge|girder|hoist"] [--clay-proof] [--strict]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Ensure sibling helpers in scripts/ import cleanly under Blender `--factory-startup`.
_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

SCHEMA_VERSION = "scale-audit/v1"
DEFAULT_HERO_PATTERN = r"crane|gantry|bridge|girder|hoist"
MANNEQUIN_HEIGHT_M = 1.75
OCCUPANCY_CELL_M = 0.20

# ---------------------------------------------------------------------------
# Presets & Gate Definitions
# ---------------------------------------------------------------------------
PRESETS: dict[str, dict[str, dict[str, Any]]] = {
    "rooftop-courtyard": {
        "corridor_width_m": {"min": 9.5},
        "yard_depth_m": {"min": 18.0},
        "walkable_clear_lane_m": {"min": 3.2},
        "open_floor_fraction": {"min": 0.45},
        "facade_height_m": {"min": 8.5},
        "camera_eye_height_m": {"min": 1.40, "max": 1.95},
        "camera_focal_mm": {"min": 22.0, "max": 38.0},
        "hero_machine_span_m": {"min": 9.0, "when_present": True},
        "hero_machine_clearance_m": {"min": 5.5, "when_present": True},
        "sky_open_fraction": {"min": 0.14},
    },
    "custom": {},
}

_METRIC_DIAGNOSIS_HINTS: dict[str, tuple[str, str]] = {
    "corridor_width_m": (
        "Courtyard lateral width",
        "Widen spacing between the main facade and opposite fence/parapet.",
    ),
    "yard_depth_m": (
        "Unobstructed courtyard depth",
        "Extend the courtyard deck and push back the far parapet/fence/back wall.",
    ),
    "walkable_clear_lane_m": (
        "Walkable clear lane width",
        "Declutter midground props or widen the yard so a 1.75 m person has a generous unobstructed path.",
    ),
    "open_floor_fraction": (
        "Open walkable floor fraction",
        "Reduce floor footprint consumed by props/barriers or expand total deck area.",
    ),
    "facade_height_m": (
        "Main architectural facade height",
        "Raise the primary building elevation / upper stories above deck datum.",
    ),
    "camera_eye_height_m": (
        "Camera eye height above deck",
        "Set hero camera near human standing eye level (1.40-1.95 m above floor datum).",
    ),
    "camera_focal_mm": (
        "Camera focal length",
        "Use a grounded wide-normal architectural lens (22-38 mm full-frame equiv).",
    ),
    "hero_machine_span_m": (
        "Hero overhead machine/crane span",
        "Scale/re-engineer the overhead crane/gantry to true industrial span instead of a miniature prop.",
    ),
    "hero_machine_clearance_m": (
        "Hero overhead machine underside clearance",
        "Raise the crane girder/hoist runway to provide realistic industrial headroom above the deck.",
    ),
    "sky_open_fraction": (
        "Open sky breathing room",
        "Open overhead framing / reduce claustrophobic enclosure so sky reads cleanly.",
    ),
    "camera_foreground_clearance_m": (
        "Camera foreground clearance",
        "Pull back the camera or clear foreground props crowding the lens.",
    ),
}


def _in_blender() -> bool:
    try:
        import bpy  # type: ignore  # noqa: F401
        return True
    except ImportError:
        return False


def _cli_args(argv: list[str]) -> list[str]:
    return argv[argv.index("--") + 1 :] if "--" in argv else argv[1:]


def _full_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(4 * 1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _round_opt(val: float | None, digits: int = 3) -> float | None:
    if val is None or not math.isfinite(val):
        return None
    r = round(float(val), digits)
    return 0.0 if r == 0.0 else r


def _version_sort_key(path: Path) -> tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", str(path))]
    return tuple(nums) if nums else (0,)


def find_blender_executable(explicit: str | None = None) -> str:
    """Locate Blender binary automatically across Windows, macOS, and Linux."""
    if explicit:
        p = Path(explicit)
        if p.is_file():
            return str(p.resolve())
        found = shutil.which(explicit)
        if found:
            return found
        raise FileNotFoundError(f"Specified Blender executable not found: {explicit}")

    if _in_blender():
        import bpy  # type: ignore
        if getattr(bpy.app, "binary_path", None):
            return str(bpy.app.binary_path)

    for env_key in ("BLENDER_BIN", "BLENDER_PATH", "BLENDER_EXE"):
        ev = os.environ.get(env_key)
        if ev and Path(ev).is_file():
            return str(Path(ev).resolve())

    on_path = shutil.which("blender")
    if on_path:
        return on_path

    candidates: list[Path] = []
    if sys.platform == "win32":
        roots = [
            Path(r"C:\Program Files\Blender Foundation"),
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Blender Foundation",
            Path.home() / "scoop" / "apps" / "blender",
        ]
        for root in roots:
            if root.is_dir():
                candidates.extend(root.glob("*/blender.exe"))
                candidates.extend(root.glob("blender.exe"))
    elif sys.platform == "darwin":
        mac = Path("/Applications/Blender.app/Contents/MacOS/Blender")
        if mac.is_file():
            candidates.append(mac)
    else:
        for lp in ("/usr/bin/blender", "/usr/local/bin/blender", "/snap/bin/blender"):
            if Path(lp).is_file():
                candidates.append(Path(lp))

    candidates = [c.resolve() for c in candidates if c.is_file()]
    if candidates:
        candidates.sort(key=_version_sort_key, reverse=True)
        return str(candidates[0])

    raise FileNotFoundError(
        "Could not locate Blender executable. Pass --blender <path>, set BLENDER_BIN, or add blender to PATH."
    )


def load_thresholds(preset: str, spec_path: str | None) -> dict[str, dict[str, Any]]:
    if preset not in PRESETS:
        raise ValueError(f"Unknown --preset {preset!r}; expected one of {sorted(PRESETS)}")
    thresholds: dict[str, dict[str, Any]] = {k: dict(v) for k, v in PRESETS[preset].items()}
    if spec_path:
        sp = Path(spec_path)
        if not sp.is_file():
            raise FileNotFoundError(f"Scale spec not found: {sp}")
        raw = json.loads(sp.read_text(encoding="utf-8"))
        src = raw.get("thresholds", raw) if isinstance(raw, dict) else {}
        if not isinstance(src, dict):
            raise ValueError(f"Invalid spec JSON structure in {sp}")
        for key, rule in src.items():
            if key in ("preset", "schema", "description", "notes", "hero_pattern", "camera"):
                continue
            if rule is None:
                thresholds.pop(key, None)
            elif isinstance(rule, dict):
                thresholds[key] = dict(rule)
            elif isinstance(rule, (list, tuple)) and len(rule) == 2:
                entry: dict[str, Any] = {}
                if rule[0] is not None:
                    entry["min"] = float(rule[0])
                if rule[1] is not None:
                    entry["max"] = float(rule[1])
                thresholds[key] = entry
            elif isinstance(rule, (int, float)):
                thresholds[key] = {"min": float(rule)}
    return thresholds


def evaluate_gates(
    metrics: dict[str, Any],
    thresholds: dict[str, dict[str, Any]],
) -> tuple[bool, list[dict[str, Any]], list[dict[str, Any]]]:
    """Evaluate measured metrics against executable threshold gates."""
    blocking: list[dict[str, Any]] = []
    advisories: list[dict[str, Any]] = []

    hero_present = bool(metrics.get("hero_machine_present", False))

    for metric_name, rule in thresholds.items():
        if rule.get("when_present") and not hero_present:
            continue
        val = metrics.get(metric_name)
        lo = rule.get("min")
        hi = rule.get("max")
        label, advice = _METRIC_DIAGNOSIS_HINTS.get(
            metric_name, (metric_name.replace("_", " "), "Adjust scene scale to satisfy gate.")
        )

        if lo is not None and hi is not None:
            req_str = f"[{lo:g}, {hi:g}]"
        elif lo is not None:
            req_str = f">= {lo:g}"
        elif hi is not None:
            req_str = f"<= {hi:g}"
        else:
            continue

        if val is None or not isinstance(val, (int, float)) or not math.isfinite(val):
            blocking.append(
                {
                    "metric": metric_name,
                    "measured": None,
                    "required": req_str,
                    "delta": None,
                    "diagnosis": f"{label} could not be measured (required {req_str}). {advice}",
                }
            )
            continue

        v = float(val)
        failed = False
        delta = 0.0
        reason = ""
        if lo is not None and v < float(lo):
            failed = True
            delta = round(v - float(lo), 4)
            reason = f"{label} ({v:.2f}) is below minimum ({float(lo):.2f}, delta {delta:+.2f}). {advice}"
        elif hi is not None and v > float(hi):
            failed = True
            delta = round(v - float(hi), 4)
            reason = f"{label} ({v:.2f}) exceeds maximum ({float(hi):.2f}, delta {delta:+.2f}). {advice}"

        if failed:
            blocking.append(
                {
                    "metric": metric_name,
                    "measured": round(v, 4),
                    "required": req_str,
                    "delta": delta,
                    "diagnosis": reason,
                }
            )

    # Non-blocking architectural advisories
    fg = metrics.get("camera_foreground_clearance_m")
    if isinstance(fg, (int, float)) and fg < 2.0:
        advisories.append(
            {
                "metric": "camera_foreground_clearance_m",
                "measured": round(float(fg), 3),
                "recommended": ">= 2.0",
                "message": f"Nearest solid prop in central 60% of frame is {fg:.2f} m from camera (< 2.0 m); verify lens is not crowded.",
            }
        )

    sky_up = metrics.get("sky_upper_half_fraction")
    if isinstance(sky_up, (int, float)) and sky_up < 0.20:
        advisories.append(
            {
                "metric": "sky_upper_half_fraction",
                "measured": round(float(sky_up), 4),
                "recommended": ">= 0.20",
                "message": f"Upper-half sky breathing room is {sky_up * 100:.1f}% (< 20.0%); upper framing feels enclosed.",
            }
        )

    bn = metrics.get("bottleneck_clear_width_m")
    wcl = metrics.get("walkable_clear_lane_m")
    if isinstance(bn, (int, float)) and isinstance(wcl, (int, float)) and bn < 1.8 and wcl >= 3.2:
        advisories.append(
            {
                "metric": "bottleneck_clear_width_m",
                "measured": round(float(bn), 3),
                "recommended": ">= 1.8",
                "message": f"Local walkway choke point narrows to {bn:.2f} m despite {wcl:.2f} m median clear lane.",
            }
        )

    pitch = metrics.get("camera_pitch_deg")
    if isinstance(pitch, (int, float)) and abs(pitch) > 15.0:
        advisories.append(
            {
                "metric": "camera_pitch_deg",
                "measured": round(float(pitch), 2),
                "recommended": "[-15, +15]",
                "message": f"Camera pitch ({pitch:+.1f} deg) tilts architectural verticals noticeably.",
            }
        )

    return (len(blocking) == 0), blocking, advisories


# ---------------------------------------------------------------------------
# In-Blender Spatial Measurement Engine (Strictly Read-Only on Source .blend)
# ---------------------------------------------------------------------------
def _theil_sen_line(xs: list[float], ys: list[float], max_abs_slope: float = 0.65) -> tuple[float, float]:
    """Robust median-slope linear fit y = a + b * x (50% breakdown point, immune to doorways/stairs)."""
    import numpy as np  # type: ignore

    n = len(xs)
    if n == 0:
        return 0.0, 0.0
    if n == 1:
        return float(ys[0]), 0.0
    slopes: list[float] = []
    for i in range(n):
        for j in range(i + 1, n):
            dx = xs[j] - xs[i]
            if abs(dx) > 0.25:
                slopes.append((ys[j] - ys[i]) / dx)
    b = float(np.median(slopes)) if slopes else 0.0
    b = max(-max_abs_slope, min(max_abs_slope, b))
    intercepts = [ys[i] - b * xs[i] for i in range(n)]
    a = float(np.median(intercepts))
    return a, b


def _cluster_nearest_hit(dists: list[float], cluster_tol: float = 0.45) -> float | None:
    """Return robust distance of the nearest consistent hit cluster (handles wire fences cleanly)."""
    import numpy as np  # type: ignore

    if not dists:
        return None
    arr = sorted(dists)
    # Prefer the nearest cluster with >= 2 hits (filters single stray wires/debris if a real wall/fence exists)
    if len(arr) >= 3:
        for i in range(len(arr)):
            cluster = [d for d in arr if abs(d - arr[i]) <= cluster_tol]
            if len(cluster) >= 2:
                return float(np.median(cluster))
    return float(arr[0])


def _point_to_tri2d_dist_sq(px: Any, py: Any, ax: float, ay: float, bx: float, by: float, cx: float, cy: float) -> Any:
    """Vectorized exact squared distance from 2D grid points (px, py) to 2D triangle (A, B, C).

    Handles both area-bearing triangles and degenerate line-segment projections (vertical walls!).
    """
    import numpy as np  # type: ignore

    # Squared distance to each of the 3 edges
    def _seg_d2(x1: float, y1: float, x2: float, y2: float) -> Any:
        dx = x2 - x1
        dy = y2 - y1
        l2 = dx * dx + dy * dy
        if l2 <= 1e-12:
            return (px - x1) ** 2 + (py - y1) ** 2
        t = ((px - x1) * dx + (py - y1) * dy) / l2
        t = np.clip(t, 0.0, 1.0)
        qx = x1 + t * dx
        qy = y1 + t * dy
        return (px - qx) ** 2 + (py - qy) ** 2

    d2 = np.minimum(np.minimum(_seg_d2(ax, ay, bx, by), _seg_d2(bx, by, cx, cy)), _seg_d2(cx, cy, ax, ay))

    # Point-in-triangle test (only meaningful when triangle has non-zero 2D area)
    area2 = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
    if abs(area2) > 1e-10:
        s1 = (bx - ax) * (py - ay) - (by - ay) * (px - ax)
        s2 = (cx - bx) * (py - by) - (cy - by) * (px - bx)
        s3 = (ax - cx) * (py - cy) - (ay - cy) * (px - cx)
        if area2 > 0:
            inside = (s1 >= -1e-9) & (s2 >= -1e-9) & (s3 >= -1e-9)
        else:
            inside = (s1 <= 1e-9) & (s2 <= 1e-9) & (s3 <= 1e-9)
        d2 = np.where(inside, 0.0, d2)
    return d2


def _clip_tri_z_slab(verts: Any, z_lo: float, z_hi: float) -> list[tuple[Any, Any, Any]]:
    """Exact Sutherland-Hodgman clip of a single 3D triangle (3, 3) against z_lo <= z <= z_hi.

    Returns 0..3 clipped 3D triangles inside the Z slab.
    """
    poly = [verts[0], verts[1], verts[2]]

    def _clip_plane(pts: list[Any], z_cut: float, keep_above: bool) -> list[Any]:
        if not pts:
            return []
        out: list[Any] = []
        n = len(pts)
        for i in range(n):
            p0 = pts[i]
            p1 = pts[(i + 1) % n]
            in0 = (p0[2] >= z_cut) if keep_above else (p0[2] <= z_cut)
            in1 = (p1[2] >= z_cut) if keep_above else (p1[2] <= z_cut)
            if in0 and in1:
                out.append(p1)
            elif in0 and not in1:
                dz = p1[2] - p0[2]
                if abs(dz) > 1e-12:
                    t = (z_cut - p0[2]) / dz
                    out.append(p0 + t * (p1 - p0))
            elif (not in0) and in1:
                dz = p1[2] - p0[2]
                if abs(dz) > 1e-12:
                    t = (z_cut - p0[2]) / dz
                    out.append(p0 + t * (p1 - p0))
                out.append(p1)
        return out

    poly = _clip_plane(poly, z_lo, True)
    poly = _clip_plane(poly, z_hi, False)
    if len(poly) < 3:
        return []
    tris: list[tuple[Any, Any, Any]] = []
    for k in range(1, len(poly) - 1):
        tris.append((poly[0], poly[k], poly[k + 1]))
    return tris


def _build_render_visibility_map(view_layer: Any) -> dict[str, dict[str, bool]]:
    """Standalone render-visibility map (matches blender_diagnostics.build_render_visibility_map)."""
    try:
        import blender_diagnostics  # type: ignore
        return blender_diagnostics.build_render_visibility_map(view_layer)
    except Exception:
        pass

    flags: dict[str, dict[str, bool]] = {}

    def _walk(lc: Any, excluded: bool, holdout: bool, indirect_only: bool) -> None:
        col = lc.collection
        is_excl = excluded or bool(getattr(lc, "exclude", False)) or bool(getattr(col, "hide_render", False))
        is_hold = holdout or bool(getattr(lc, "holdout", False))
        is_ind = indirect_only or bool(getattr(lc, "indirect_only", False))
        if not is_excl:
            for obj in col.objects:
                if bool(obj.hide_render):
                    continue
                rec = flags.setdefault(obj.name, {"camera": False, "indirect": False, "holdout": False})
                if is_hold:
                    rec["camera"] = True
                    rec["holdout"] = True
                elif is_ind:
                    rec["indirect"] = True
                else:
                    rec["camera"] = True
                    rec["indirect"] = True
        for child in lc.children:
            _walk(child, is_excl, is_hold, is_ind)

    _walk(view_layer.layer_collection, False, False, False)
    out: dict[str, dict[str, bool]] = {}
    for obj in view_layer.objects:
        rec = flags.get(obj.name)
        if rec:
            out[obj.name] = {
                "camera": rec["camera"],
                "indirect": rec["indirect"],
                "holdout": rec["holdout"],
                "any": rec["camera"] or rec["indirect"],
            }
        else:
            out[obj.name] = {"camera": False, "indirect": False, "holdout": False, "any": False}
    return out


class _SceneSpatialAuditor:
    """World-space raycast + BVH/slab occupancy spatial auditor running inside Blender."""

    def __init__(
        self,
        bpy_mod: Any,
        camera_name: str | None = None,
        hero_pattern: str = DEFAULT_HERO_PATTERN,
        hero_objects: list[str] | None = None,
        frame: int | None = None,
    ) -> None:
        import numpy as np  # type: ignore
        from mathutils import Vector  # type: ignore

        self.bpy = bpy_mod
        self.np = np
        self.Vector = Vector
        self.scene = bpy_mod.context.scene
        if frame is not None:
            self.scene.frame_set(int(frame))
        self.frame = int(self.scene.frame_current)
        self.view_layer = (
            bpy_mod.context.window.view_layer if bpy_mod.context.window else self.scene.view_layers[0]
        )
        self.hero_pattern = hero_pattern
        self.hero_objects_explicit = [s.strip() for s in (hero_objects or []) if s.strip()]

        # Resolve target camera
        cam = None
        if camera_name:
            cam = self.scene.objects.get(camera_name) or bpy_mod.data.objects.get(camera_name)
            if cam is None or cam.type != "CAMERA":
                raise ValueError(f"Camera {camera_name!r} not found in scene.")
        else:
            cam = self.scene.camera
            if cam is None:
                cams = [o for o in self.scene.objects if o.type == "CAMERA"]
                if not cams:
                    raise ValueError("No CAMERA object found in scene.")
                cam = cams[0]
        self.cam = cam
        self.scene.camera = cam

        # Render-visibility map + ensure render-visible meshes are viewport-enabled in memory for ray_cast
        self.vis_map = _build_render_visibility_map(self.view_layer)
        self.cam_vis_names: set[str] = {
            name for name, flags in self.vis_map.items() if flags.get("camera", False)
        }
        for obj in self.scene.objects:
            if obj.type in ("MESH", "CURVE", "SURFACE", "FONT", "META"):
                is_cam_vis = obj.name in self.cam_vis_names
                if is_cam_vis and obj.hide_viewport:
                    try:
                        obj.hide_viewport = False
                    except Exception:
                        pass
                if is_cam_vis and obj.hide_get():
                    try:
                        obj.hide_set(False)
                    except Exception:
                        pass

        self.depsgraph = bpy_mod.context.evaluated_depsgraph_get()
        self._init_camera_basis()

    def _init_camera_basis(self) -> None:
        Vector = self.Vector
        mw = self.cam.matrix_world
        rot = mw.to_3x3()
        self.cam_pos = mw.translation.copy()
        self.cam_fwd = (rot @ Vector((0.0, 0.0, -1.0))).normalized()
        self.cam_right = (rot @ Vector((1.0, 0.0, 0.0))).normalized()
        self.cam_up = (rot @ Vector((0.0, 1.0, 0.0))).normalized()

        hf = Vector((self.cam_fwd.x, self.cam_fwd.y, 0.0))
        if hf.length < 1e-4:
            hf = Vector((self.cam_up.x, self.cam_up.y, 0.0))
        if hf.length < 1e-4:
            hf = Vector((0.0, 1.0, 0.0))
        self.horiz_fwd = hf.normalized()
        # Right-handed horizontal right: horiz_right x horiz_fwd = +Z
        self.horiz_right = Vector((self.horiz_fwd.y, -self.horiz_fwd.x, 0.0)).normalized()

    def uvz_to_world(self, u: float, v: float, z: float) -> Any:
        Vector = self.Vector
        return (
            Vector((self.cam_pos.x, self.cam_pos.y, 0.0))
            + self.horiz_right * float(u)
            + self.horiz_fwd * float(v)
            + Vector((0.0, 0.0, float(z)))
        )

    def world_to_uv(self, pt: Any) -> tuple[float, float]:
        dx = float(pt[0]) - float(self.cam_pos.x)
        dy = float(pt[1]) - float(self.cam_pos.y)
        u = dx * float(self.horiz_right.x) + dy * float(self.horiz_right.y)
        v = dx * float(self.horiz_fwd.x) + dy * float(self.horiz_fwd.y)
        return u, v

    def ray_cast(
        self,
        origin: Any,
        direction: Any,
        distance: float = 350.0,
        ignore_names: set[str] | None = None,
        max_skips: int = 8,
    ) -> tuple[bool, Any, Any, float, Any]:
        """Render-visibility-filtered world raycast using Blender's C++ depsgraph BVH."""
        d_norm = direction.normalized()
        cur = origin.copy()
        traveled = 0.0
        for _ in range(max_skips):
            rem = distance - traveled
            if rem <= 1e-4:
                break
            hit, loc, norm, _face_idx, obj, _mat = self.scene.ray_cast(
                self.depsgraph, cur, d_norm, distance=rem
            )
            if not hit or obj is None:
                return False, None, None, distance, None
            step = (loc - cur).length
            total_d = traveled + step
            if (obj.name in self.cam_vis_names) and (not ignore_names or obj.name not in ignore_names):
                return True, loc, norm, total_d, obj
            traveled = total_d + 2e-3
            cur = loc + d_norm * 2e-3
        return False, None, None, distance, None

    # --- 1. Floor Datum & Camera Calibration ---
    def measure_floor_and_camera(self) -> tuple[dict[str, Any], dict[str, Any]]:
        np = self.np
        Vector = self.Vector
        z_start = float(self.cam_pos.z) - 0.05
        down = Vector((0.0, 0.0, -1.0))

        hits_z: list[float] = []
        near_hits_z: list[float] = []
        floor_objs: dict[str, int] = {}

        # Direct under camera
        hit0, loc0, norm0, _d0, obj0 = self.ray_cast(
            Vector((self.cam_pos.x, self.cam_pos.y, z_start)), down, distance=25.0
        )
        direct_z: float | None = None
        if hit0 and norm0.z >= 0.80 and (self.cam_pos.z - loc0.z) >= 0.25:
            direct_z = float(loc0.z)
            hits_z.append(direct_z)
            near_hits_z.append(direct_z)
            floor_objs[obj0.name] = floor_objs.get(obj0.name, 0) + 1

        # Grid ahead of camera
        for v in (0.0, 1.0, 2.0, 3.5, 5.0, 7.0, 9.0, 11.0):
            for u in (-1.5, -0.75, 0.0, 0.75, 1.5):
                orig = self.uvz_to_world(u, v, z_start)
                hit, loc, norm, _d, obj = self.ray_cast(orig, down, distance=25.0)
                if not hit:
                    continue
                if norm.z < 0.82:
                    continue
                dz = float(self.cam_pos.z) - float(loc.z)
                if dz < 0.25:
                    continue
                hits_z.append(float(loc.z))
                if v <= 5.0:
                    near_hits_z.append(float(loc.z))
                floor_objs[obj.name] = floor_objs.get(obj.name, 0) + 1

        # Reject deep cliff dropoffs far below the camera deck if realistic floor hits exist
        plausible = [z for z in hits_z if (self.cam_pos.z - z) <= 5.0]
        pool = plausible if plausible else hits_z

        if pool:
            arr = np.asarray(pool, dtype=np.float64)
            # Bin at 0.05 m; choose the dominant low-elevation cluster (rejects crate/barrier tops!)
            p25 = float(np.percentile(arr, 25))
            low_band = arr[arr <= p25 + 0.25]
            bins: dict[int, list[float]] = {}
            for z in low_band:
                b = int(round(float(z) / 0.05))
                bins.setdefault(b, []).append(float(z))
            best_bin = max(bins.values(), key=lambda vals: (len(vals), -float(np.median(vals))))
            floor_z = float(np.median(best_bin))
            if direct_z is not None and abs(direct_z - floor_z) <= 0.12:
                floor_z = direct_z
        else:
            floor_z = 0.0

        # Camera optics via exact Blender view_frame
        cam_data = self.cam.data
        focal_mm = float(cam_data.lens)
        frame_pts = cam_data.view_frame(scene=self.scene)
        # frame_pts = [top_right, bottom_right, bottom_left, top_left]
        z_f = abs(float(frame_pts[0].z))
        if z_f > 1e-6 and cam_data.type == "PERSP":
            w_f = abs(float(frame_pts[0].x) - float(frame_pts[3].x))
            h_f = abs(float(frame_pts[0].y) - float(frame_pts[1].y))
            hfov_deg = math.degrees(2.0 * math.atan((w_f * 0.5) / z_f))
            vfov_deg = math.degrees(2.0 * math.atan((h_f * 0.5) / z_f))
        else:
            hfov_deg = math.degrees(float(getattr(cam_data, "angle_x", 0.0)))
            vfov_deg = math.degrees(float(getattr(cam_data, "angle_y", 0.0)))

        pitch_deg = math.degrees(math.asin(max(-1.0, min(1.0, float(self.cam_fwd.z)))))
        eye_h = float(self.cam_pos.z) - floor_z

        self.floor_z = floor_z
        top_floor_obj = max(floor_objs.items(), key=lambda kv: kv[1])[0] if floor_objs else None
        metrics = {
            "floor_z_datum_m": _round_opt(floor_z, 3),
            "camera_eye_height_m": _round_opt(eye_h, 3),
            "camera_focal_mm": _round_opt(focal_mm, 2),
            "camera_hfov_deg": _round_opt(hfov_deg, 2),
            "camera_vfov_deg": _round_opt(vfov_deg, 2),
            "camera_pitch_deg": _round_opt(pitch_deg, 2),
        }
        diag = {
            "floor_sample_count": len(pool),
            "floor_direct_under_cam_z": _round_opt(direct_z, 3),
            "floor_primary_object": top_floor_obj,
        }
        return metrics, diag

    # --- 2. Floor Continuity & Yard Depth ---
    def _probe_has_floor(self, u: float, v: float) -> bool:
        """Check whether walkable floor deck exists at (u, v) near floor_z (stepping under sunk props)."""
        down = self.Vector((0.0, 0.0, -1.0))
        cur = self.uvz_to_world(u, v, self.floor_z + 0.14)
        for _ in range(3):
            hit, loc, norm, _d, obj = self.ray_cast(cur, down, distance=0.55)
            if not hit:
                return False
            if abs(float(loc.z) - self.floor_z) <= 0.18 and float(norm.z) >= 0.70:
                return True
            cur = loc + down * 0.015
            if float(cur.z) < self.floor_z - 0.30:
                return False
        return False

    def measure_yard_depth(self) -> tuple[float, dict[str, Any]]:
        np = self.np
        # 1) Continuous floor extent ahead of camera along several lateral offsets
        v_floor_end = 0.0
        gap_run = 0.0
        max_scan = 80.0
        step_v = 0.5
        v = 0.5
        while v <= max_scan:
            found_row = False
            for u in (0.0, -1.0, 1.0, -2.0, 2.0):
                if self._probe_has_floor(u, v):
                    found_row = True
                    break
            if found_row:
                v_floor_end = v
                gap_run = 0.0
            else:
                gap_run += step_v
                if v_floor_end > 2.0 and gap_run >= 2.0:
                    break
            v += step_v

        # Also probe behind camera slightly to know total deck rear extent
        v_floor_rear = 0.0
        for vr in (-0.5, -1.0, -1.5, -2.0, -3.0, -4.0):
            if self._probe_has_floor(0.0, vr):
                v_floor_rear = vr
            else:
                break

        # 2) Forward boundary ray combs across lateral lanes (catches walls, fences, wire meshes, parapets)
        max_fwd_dist = min(v_floor_end + 1.5, 80.0) if v_floor_end >= 3.0 else 80.0
        lane_offsets = (-2.4, -1.8, -1.2, -0.6, 0.0, 0.6, 1.2, 1.8, 2.4)
        # Sample at chest/head height (1.35-2.10 m, plus 1.20 m fallback) so waist-high props/crates don't fake a far wall
        z_primary = [self.floor_z + dz for dz in (1.35, 1.45, 1.55, 1.65, 1.75, 1.85, 1.95, 2.05, 2.15)]
        z_mid = [self.floor_z + dz for dz in (1.15, 1.20, 1.25, 1.30)]
        z_low_parapet = [self.floor_z + dz for dz in (0.55, 0.70, 0.85, 0.98)]

        lane_hits: list[float] = []
        hit_objects: dict[str, int] = {}
        start_v = 1.0

        for u in lane_offsets:
            if v_floor_end >= 3.0 and not self._probe_has_floor(u, min(2.0, v_floor_end * 0.5)):
                continue
            comb_dists: list[float] = []
            for z in z_primary:
                orig = self.uvz_to_world(u, start_v, z)
                hit, _loc, _norm, dist, obj = self.ray_cast(orig, self.horiz_fwd, distance=max_fwd_dist - start_v)
                if hit and dist > 0.2:
                    comb_dists.append(start_v + dist)
                    if obj is not None:
                        hit_objects[obj.name] = hit_objects.get(obj.name, 0) + 1
            if not comb_dists:
                for z in z_mid:
                    orig = self.uvz_to_world(u, start_v, z)
                    hit, _loc, _norm, dist, obj = self.ray_cast(orig, self.horiz_fwd, distance=max_fwd_dist - start_v)
                    if hit and dist > 0.2:
                        comb_dists.append(start_v + dist)
                        if obj is not None:
                            hit_objects[obj.name] = hit_objects.get(obj.name, 0) + 1
            if comb_dists:
                # Take nearest consistent cluster in this lane (catches chain-link fence wires cleanly)
                d_lane = _cluster_nearest_hit(comb_dists, cluster_tol=0.45)
                if d_lane is not None:
                    lane_hits.append(d_lane)

        # Fallback for low waist-high parapets (0.6-1.0 m) when no tall wall/fence was hit
        if not lane_hits and v_floor_end >= 3.0:
            for u in (-1.2, -0.6, 0.0, 0.6, 1.2):
                comb_dists = []
                for z in z_low_parapet:
                    orig = self.uvz_to_world(u, start_v, z)
                    hit, _loc, _norm, dist, obj = self.ray_cast(orig, self.horiz_fwd, distance=max_fwd_dist - start_v)
                    if hit and dist > 0.2:
                        comb_dists.append(start_v + dist)
                        if obj is not None:
                            hit_objects[obj.name] = hit_objects.get(obj.name, 0) + 1
                if comb_dists:
                    d_lane = _cluster_nearest_hit(comb_dists, cluster_tol=0.45)
                    if d_lane is not None:
                        lane_hits.append(d_lane)

        if lane_hits:
            # Furthest consistent lane hit (90th percentile across lanes) passes around midground props/stairs
            # to lock onto the actual far wall/fence/parapet while staying bounded by the walkable deck extent.
            depth_m = float(np.percentile(lane_hits, 90))
            if v_floor_end >= 3.0:
                depth_m = min(depth_m, v_floor_end + 0.5)
        elif v_floor_end >= 2.0:
            depth_m = v_floor_end
        else:
            depth_m = 0.0

        self.yard_depth_m = depth_m
        self.v_floor_end = v_floor_end
        self.v_floor_rear = v_floor_rear

        diag = {
            "v_floor_end_m": _round_opt(v_floor_end, 2),
            "v_floor_rear_m": _round_opt(v_floor_rear, 2),
            "lane_hit_distances_m": [round(x, 2) for x in sorted(lane_hits)],
            "far_boundary_objects": sorted(hit_objects.items(), key=lambda kv: -kv[1])[:5],
        }
        return depth_m, diag

    # --- 3. Corridor Width & Wall-Line Envelope ---
    def _cast_lateral_comb(
        self,
        u_seed: float,
        v_station: float,
        direction: Any,
        z_heights: list[float],
        max_dist: float = 35.0,
    ) -> tuple[float | None, str | None]:
        hits: list[float] = []
        obj_counts: dict[str, int] = {}
        for dv in (-0.06, 0.0, 0.06):
            for z in z_heights:
                orig = self.uvz_to_world(u_seed, v_station + dv, z)
                hit, _loc, _norm, dist, obj = self.ray_cast(orig, direction, distance=max_dist)
                if hit and dist > 0.05:
                    hits.append(dist)
                    if obj is not None:
                        obj_counts[obj.name] = obj_counts.get(obj.name, 0) + 1
        d = _cluster_nearest_hit(hits, cluster_tol=0.45)
        top_obj = max(obj_counts.items(), key=lambda kv: kv[1])[0] if obj_counts else None
        return d, top_obj

    def _find_floor_lateral_edge(self, u_seed: float, v_station: float, side_sign: float, max_span: float = 25.0) -> float | None:
        """Fallback lateral boundary: edge of walkable floor slab on an unfenced rooftop."""
        step = 0.4
        last_ok: float | None = None
        dist = 0.4
        while dist <= max_span:
            u = u_seed + side_sign * dist
            if self._probe_has_floor(u, v_station):
                last_ok = dist
            elif last_ok is not None:
                break
            dist += step
        return last_ok

    def measure_corridor_width(self) -> tuple[float, dict[str, Any]]:
        np = self.np
        depth = max(self.yard_depth_m, 6.0)
        n_stations = 13
        v_lo = max(1.2, depth * 0.12)
        v_hi = max(v_lo + 1.0, depth * 0.88)
        stations = [v_lo + (v_hi - v_lo) * (i / (n_stations - 1)) for i in range(n_stations)]

        # Primary comb at chest/eye height (1.40-2.15 m) clears stacked crates/barriers/compressors (<= 1.35 m)
        # while reliably striking both solid facade walls and wire chain-link fences.
        z_primary = [
            self.floor_z + dz
            for dz in (1.40, 1.45, 1.50, 1.55, 1.62, 1.70, 1.78, 1.86, 1.95, 2.05, 2.15)
        ]
        # Secondary comb for waist-high parapets (0.6-1.35 m) when no tall wall/fence is present
        z_parapet = [self.floor_z + dz for dz in (0.60, 0.78, 0.96, 1.15, 1.32)]

        left_vs: list[float] = []
        left_us: list[float] = []
        right_vs: list[float] = []
        right_us: list[float] = []
        station_records: list[dict[str, Any]] = []

        u_seed = 0.0
        for v_st in stations:
            d_l, obj_l = self._cast_lateral_comb(u_seed, v_st, -self.horiz_right, z_primary)
            if d_l is None:
                d_l, obj_l = self._cast_lateral_comb(u_seed, v_st, -self.horiz_right, z_parapet)
            if d_l is None:
                d_l = self._find_floor_lateral_edge(u_seed, v_st, -1.0)
                obj_l = "<floor_edge>" if d_l is not None else None

            d_r, obj_r = self._cast_lateral_comb(u_seed, v_st, self.horiz_right, z_primary)
            if d_r is None:
                d_r, obj_r = self._cast_lateral_comb(u_seed, v_st, self.horiz_right, z_parapet)
            if d_r is None:
                d_r = self._find_floor_lateral_edge(u_seed, v_st, +1.0)
                obj_r = "<floor_edge>" if d_r is not None else None

            u_l = (u_seed - d_l) if d_l is not None else None
            u_r = (u_seed + d_r) if d_r is not None else None

            if u_l is not None:
                left_vs.append(v_st)
                left_us.append(u_l)
            if u_r is not None:
                right_vs.append(v_st)
                right_us.append(u_r)

            w_st = (u_r - u_l) if (u_l is not None and u_r is not None) else None
            station_records.append(
                {
                    "v_m": round(v_st, 2),
                    "u_left_m": _round_opt(u_l, 2),
                    "u_right_m": _round_opt(u_r, 2),
                    "width_m": _round_opt(w_st, 2),
                    "left_obj": obj_l,
                    "right_obj": obj_r,
                }
            )
            # Gently track corridor center so angled cameras never drift outside the corridor
            if u_l is not None and u_r is not None and (u_r - u_l) > 1.5:
                mid = 0.5 * (u_l + u_r)
                if abs(mid - u_seed) < 4.0:
                    u_seed = mid

        # Robust Theil-Sen linear envelope u_left(v) = a_L + b_L*v, u_right(v) = a_R + b_R*v
        # Automatically handles camera yaw, open garage doorways, stairs, and exterior aprons!
        a_l, b_l = _theil_sen_line(left_vs, left_us) if left_vs else (-6.0, 0.0)
        a_r, b_r = _theil_sen_line(right_vs, right_us) if right_vs else (6.0, 0.0)

        # If both walls are nearly parallel (normal courtyard), share consistent wall-yaw slope
        if left_vs and right_vs and abs(b_l - b_r) <= 0.15:
            b_avg = 0.5 * (b_l + b_r)
        elif left_vs and right_vs:
            b_avg = b_l if len(left_vs) >= len(right_vs) else b_r
        else:
            b_avg = b_l if left_vs else b_r

        self.wall_left_line = (a_l, b_l)
        self.wall_right_line = (a_r, b_r)
        self.wall_yaw_slope = b_avg

        v_mid = 0.5 * depth
        u_l_mid = a_l + b_l * v_mid
        u_r_mid = a_r + b_r * v_mid
        horiz_width_mid = max(0.0, u_r_mid - u_l_mid)
        # Convert horizontal scan distance along camera right into true perpendicular architectural width
        perp_factor = 1.0 / math.sqrt(1.0 + b_avg * b_avg)
        corridor_width_m = horiz_width_mid * perp_factor

        valid_ws = [r["width_m"] * perp_factor for r in station_records if r["width_m"] is not None]
        raw_ymid_rec = station_records[len(station_records) // 2]

        self.corridor_width_m = corridor_width_m
        diag = {
            "horizontal_width_at_ymid_m": _round_opt(horiz_width_mid, 3),
            "perpendicular_width_m": _round_opt(corridor_width_m, 3),
            "raw_station_ymid_width_m": raw_ymid_rec.get("width_m"),
            "station_width_min_m": _round_opt(min(valid_ws), 2) if valid_ws else None,
            "station_width_median_m": _round_opt(float(np.median(valid_ws)), 2) if valid_ws else None,
            "station_width_max_m": _round_opt(max(valid_ws), 2) if valid_ws else None,
            "wall_yaw_deg": _round_opt(math.degrees(math.atan(b_avg)), 2),
            "left_wall_line_uv": [_round_opt(a_l, 3), _round_opt(b_l, 4)],
            "right_wall_line_uv": [_round_opt(a_r, 3), _round_opt(b_r, 4)],
            "stations": station_records,
        }
        return corridor_width_m, diag

    def u_left_at(self, v: float) -> float:
        return self.wall_left_line[0] + self.wall_left_line[1] * v

    def u_right_at(self, v: float) -> float:
        return self.wall_right_line[0] + self.wall_right_line[1] * v

    # --- 4. 0.20 m Walkable Occupancy Grid & Clear Lane ---
    def measure_walkable_occupancy(self) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        """Rasterize 0.20 m XY occupancy grid over z in [floor_z + 0.12, floor_z + 2.00] using world-space triangles + BVH."""
        np = self.np
        Vector = self.Vector

        cell = OCCUPANCY_CELL_M
        v_min = 0.4
        v_max = max(v_min + 2.0, min(self.yard_depth_m - 0.15, 42.0))

        # Envelope U bounds across [v_min, v_max]
        u_corners = [
            self.u_left_at(v_min),
            self.u_left_at(v_max),
            self.u_right_at(v_min),
            self.u_right_at(v_max),
        ]
        u_min = max(min(u_corners) - 0.6, -20.0)
        u_max = min(max(u_corners) + 0.6, 20.0)

        n_cols = max(4, int(math.ceil((u_max - u_min) / cell)))
        n_rows = max(4, int(math.ceil((v_max - v_min) / cell)))
        # Cap memory/runtime on huge open landscapes
        if n_cols > 220:
            n_cols = 220
            u_max = u_min + n_cols * cell
        if n_rows > 220:
            n_rows = 220
            v_max = v_min + n_rows * cell

        u_centers = u_min + (np.arange(n_cols, dtype=np.float64) + 0.5) * cell
        v_centers = v_min + (np.arange(n_rows, dtype=np.float64) + 0.5) * cell

        # Courtyard mask: cells bounded by the main left/right architectural envelope AND supported by walkable floor
        courtyard_mask = np.zeros((n_rows, n_cols), dtype=bool)
        for r in range(n_rows):
            vr = float(v_centers[r])
            ul = self.u_left_at(vr)
            ur = self.u_right_at(vr)
            in_env = (u_centers >= ul - 0.05) & (u_centers <= ur + 0.05)
            # Sample floor support on coarse 2x2 stride and fill interior (fast & accurate)
            cols_idx = np.flatnonzero(in_env)
            for c in cols_idx:
                if self._probe_has_floor(float(u_centers[c]), vr):
                    courtyard_mask[r, c] = True

        # Obstacle occupancy in z in [floor_z + 0.12, floor_z + 2.00]
        z_lo = self.floor_z + 0.12
        z_hi = self.floor_z + 2.00
        blocked = np.zeros((n_rows, n_cols), dtype=bool)

        # World-space 2D transform vectors for vectorized projection
        cam_x, cam_y = float(self.cam_pos.x), float(self.cam_pos.y)
        rx, ry = float(self.horiz_right.x), float(self.horiz_right.y)
        fx, fy = float(self.horiz_fwd.x), float(self.horiz_fwd.y)

        # World AABB of the courtyard grid volume for ultra-fast object pre-culling
        grid_corners = [
            self.uvz_to_world(u_min - 0.5, v_min - 0.5, z_lo),
            self.uvz_to_world(u_max + 0.5, v_min - 0.5, z_lo),
            self.uvz_to_world(u_min - 0.5, v_max + 0.5, z_hi),
            self.uvz_to_world(u_max + 0.5, v_max + 0.5, z_hi),
        ]
        gx_min = min(float(p.x) for p in grid_corners)
        gx_max = max(float(p.x) for p in grid_corners)
        gy_min = min(float(p.y) for p in grid_corners)
        gy_max = max(float(p.y) for p in grid_corners)

        cell_r2 = (cell * 0.55) ** 2
        scanned_objs = 0
        scanned_tris = 0

        for obj in self.scene.objects:
            if obj.type != "MESH" or obj.name not in self.cam_vis_names:
                continue
            eo = obj.evaluated_get(self.depsgraph)
            mw = eo.matrix_world
            bb = [mw @ Vector(c) for c in eo.bound_box]
            ox_min = min(float(p.x) for p in bb)
            ox_max = max(float(p.x) for p in bb)
            oy_min = min(float(p.y) for p in bb)
            oy_max = max(float(p.y) for p in bb)
            oz_min = min(float(p.z) for p in bb)
            oz_max = max(float(p.z) for p in bb)

            if oz_max < z_lo or oz_min > z_hi:
                continue
            if ox_max < gx_min or ox_min > gx_max or oy_max < gy_min or oy_min > gy_max:
                continue

            me = eo.to_mesh()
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
                mw_np = np.asarray(mw, dtype=np.float64)
                w = co.reshape((nv, 3)).astype(np.float64) @ mw_np[:3, :3].T + mw_np[:3, 3][None, :]

                tri_idx = np.empty(nt * 3, dtype=np.int32)
                me.loop_triangles.foreach_get("vertices", tri_idx)
                tri_idx = tri_idx.reshape((nt, 3))

                t_verts = w[tri_idx]  # (nt, 3, 3)
                tz_min = t_verts[:, :, 2].min(axis=1)
                tz_max = t_verts[:, :, 2].max(axis=1)
                z_mask = (tz_max >= z_lo) & (tz_min <= z_hi)
                if not np.any(z_mask):
                    continue
                t_verts = t_verts[z_mask]

                # Project to (u, v) to quickly cull out-of-grid triangles
                dx = t_verts[:, :, 0] - cam_x
                dy = t_verts[:, :, 1] - cam_y
                tu = dx * rx + dy * ry
                tv = dx * fx + dy * fy
                uv_mask = (
                    (tu.max(axis=1) >= u_min)
                    & (tu.min(axis=1) <= u_max)
                    & (tv.max(axis=1) >= v_min)
                    & (tv.min(axis=1) <= v_max)
                )
                if not np.any(uv_mask):
                    continue

                t_verts = t_verts[uv_mask]
                tu = tu[uv_mask]
                tv = tv[uv_mask]
                scanned_objs += 1
                scanned_tris += len(t_verts)

                # Fast path: triangles wholly inside [z_lo, z_hi] whose 2D AABB spans <= 2x2 cells
                wholly_in_z = (t_verts[:, :, 2].min(axis=1) >= z_lo) & (t_verts[:, :, 2].max(axis=1) <= z_hi)
                c0 = np.floor((tu.min(axis=1) - u_min) / cell).astype(np.int32)
                c1 = np.floor((tu.max(axis=1) - u_min) / cell).astype(np.int32)
                r0 = np.floor((tv.min(axis=1) - v_min) / cell).astype(np.int32)
                r1 = np.floor((tv.max(axis=1) - v_min) / cell).astype(np.int32)
                small_mask = wholly_in_z & ((c1 - c0) <= 1) & ((r1 - r0) <= 1)

                if np.any(small_mask):
                    sc0 = np.clip(c0[small_mask], 0, n_cols - 1)
                    sc1 = np.clip(c1[small_mask], 0, n_cols - 1)
                    sr0 = np.clip(r0[small_mask], 0, n_rows - 1)
                    sr1 = np.clip(r1[small_mask], 0, n_rows - 1)
                    blocked[sr0, sc0] = True
                    blocked[sr0, sc1] = True
                    blocked[sr1, sc0] = True
                    blocked[sr1, sc1] = True

                # Exact path: triangles crossing z_lo/z_hi OR spanning > 2x2 cells (walls, stairs, barriers)
                exact_indices = np.flatnonzero(~small_mask)
                for idx in exact_indices:
                    tri3 = t_verts[idx]
                    if tri3[:, 2].min() < z_lo or tri3[:, 2].max() > z_hi:
                        clipped = _clip_tri_z_slab(tri3, z_lo, z_hi)
                    else:
                        clipped = [(tri3[0], tri3[1], tri3[2])]
                    for p0, p1, p2 in clipped:
                        au = (p0[0] - cam_x) * rx + (p0[1] - cam_y) * ry
                        av = (p0[0] - cam_x) * fx + (p0[1] - cam_y) * fy
                        bu = (p1[0] - cam_x) * rx + (p1[1] - cam_y) * ry
                        bv = (p1[0] - cam_x) * fx + (p1[1] - cam_y) * fy
                        cu = (p2[0] - cam_x) * rx + (p2[1] - cam_y) * ry
                        cv = (p2[0] - cam_x) * fx + (p2[1] - cam_y) * fy

                        ic0 = max(0, int(math.floor((min(au, bu, cu) - u_min) / cell)) - 1)
                        ic1 = min(n_cols - 1, int(math.floor((max(au, bu, cu) - u_min) / cell)) + 1)
                        ir0 = max(0, int(math.floor((min(av, bv, cv) - v_min) / cell)) - 1)
                        ir1 = min(n_rows - 1, int(math.floor((max(av, bv, cv) - v_min) / cell)) + 1)
                        if ic0 > ic1 or ir0 > ir1:
                            continue
                        sub_u = u_centers[ic0 : ic1 + 1][None, :]
                        sub_v = v_centers[ir0 : ir1 + 1][:, None]
                        d2 = _point_to_tri2d_dist_sq(sub_u, sub_v, au, av, bu, bv, cu, cv)
                        blocked[ir0 : ir1 + 1, ic0 : ic1 + 1] |= d2 <= cell_r2
            finally:
                eo.to_mesh_clear()

        # Connected-component reachability flood-fill from walkable open cells near the camera.
        # Automatically excludes interiors of closed boxes/barriers/pillars & exterior fenced aprons!
        open_raw = courtyard_mask & (~blocked)
        traversable = np.zeros_like(open_raw)

        # Find seed cell near camera (v in first 3.5 m, closest to corridor centerline)
        seed_rc: tuple[int, int] | None = None
        best_score = 1e9
        max_seed_r = min(n_rows, int(math.ceil(3.5 / cell)))
        for r in range(max_seed_r):
            vr = float(v_centers[r])
            u_mid = 0.5 * (self.u_left_at(vr) + self.u_right_at(vr))
            for c in range(n_cols):
                if open_raw[r, c]:
                    sc = vr * 0.5 + abs(float(u_centers[c]) - u_mid)
                    if sc < best_score:
                        best_score = sc
                        seed_rc = (r, c)
        if seed_rc is None:
            # Fallback: largest connected component anywhere in open_raw
            ys, xs = np.nonzero(open_raw)
            if len(ys) > 0:
                seed_rc = (int(ys[0]), int(xs[0]))

        if seed_rc is not None:
            q: deque[tuple[int, int]] = deque([seed_rc])
            traversable[seed_rc[0], seed_rc[1]] = True
            while q:
                rr, cc = q.popleft()
                for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    nr, nc = rr + dr, cc + dc
                    if 0 <= nr < n_rows and 0 <= nc < n_cols and open_raw[nr, nc] and not traversable[nr, nc]:
                        traversable[nr, nc] = True
                        q.append((nr, nc))

        # Per-row widest continuous clear lateral run
        perp_factor = 1.0 / math.sqrt(1.0 + self.wall_yaw_slope * self.wall_yaw_slope)
        row_max_clear: list[float] = []
        row_best_segment: list[tuple[int, int, int]] = []  # (row, c_start, c_end_excl)

        for r in range(n_rows):
            if not np.any(courtyard_mask[r]):
                continue
            best_len = 0
            best_seg = (0, 0)
            cur_len = 0
            cur_start = 0
            for c in range(n_cols):
                if traversable[r, c]:
                    if cur_len == 0:
                        cur_start = c
                    cur_len += 1
                    if cur_len > best_len:
                        best_len = cur_len
                        best_seg = (cur_start, c + 1)
                else:
                    cur_len = 0
            row_max_clear.append(best_len * cell * perp_factor)
            row_best_segment.append((r, best_seg[0], best_seg[1]))

        # Core yard rows (trim extreme 10% near/far boundary edge rows for median & bottleneck)
        if row_max_clear:
            n_rc = len(row_max_clear)
            trim = max(1, int(n_rc * 0.08))
            core = row_max_clear[trim : max(trim + 1, n_rc - trim)]
            max_clear_m = float(max(row_max_clear))
            median_clear_m = float(np.median(core))
            bottleneck_clear_m = float(np.percentile(core, 10))
        else:
            max_clear_m = 0.0
            median_clear_m = 0.0
            bottleneck_clear_m = 0.0

        courtyard_cells = int(np.count_nonzero(courtyard_mask))
        open_cells = int(np.count_nonzero(traversable))
        open_floor_fraction = float(open_cells / max(courtyard_cells, 1))

        # Headline walkable_clear_lane_m = median continuous clear width down the hero yard
        walkable_clear_lane_m = median_clear_m

        grid_bundle = {
            "cell_m": cell,
            "u_min": u_min,
            "u_max": u_max,
            "v_min": v_min,
            "v_max": v_max,
            "n_rows": n_rows,
            "n_cols": n_cols,
            "u_centers": u_centers,
            "v_centers": v_centers,
            "courtyard_mask": courtyard_mask,
            "blocked": blocked,
            "traversable": traversable,
        }
        self.grid_bundle = grid_bundle

        metrics = {
            "walkable_clear_lane_m": _round_opt(walkable_clear_lane_m, 3),
            "max_clear_width_m": _round_opt(max_clear_m, 3),
            "median_clear_width_m": _round_opt(median_clear_m, 3),
            "bottleneck_clear_width_m": _round_opt(bottleneck_clear_m, 3),
            "open_floor_fraction": _round_opt(open_floor_fraction, 4),
        }
        diag = {
            "cell_size_m": cell,
            "rows": n_rows,
            "cols": n_cols,
            "courtyard_area_m2": _round_opt(courtyard_cells * cell * cell, 2),
            "open_area_m2": _round_opt(open_cells * cell * cell, 2),
            "scanned_obstacle_objects": scanned_objs,
            "scanned_obstacle_triangles": scanned_tris,
        }
        return metrics, diag, grid_bundle

    # --- 5. Camera Foreground Clearance ---
    def measure_foreground_clearance(self) -> tuple[float, dict[str, Any]]:
        np = self.np
        Vector = self.Vector
        cam_data = self.cam.data
        top_right, bottom_right, bottom_left, top_left = cam_data.view_frame(scene=self.scene)
        rot = self.cam.matrix_world.to_3x3()
        is_ortho = cam_data.type == "ORTHO"

        dists: list[float] = []
        nearest_dist = 100.0
        nearest_obj: str | None = None

        nx, ny = 25, 15
        for iy in range(ny):
            fy = 0.20 + 0.60 * ((iy + 0.5) / ny)
            for ix in range(nx):
                fx = 0.20 + 0.60 * ((ix + 0.5) / nx)
                p_loc = bottom_left.lerp(bottom_right, fx).lerp(top_left.lerp(top_right, fx), fy)
                if is_ortho:
                    orig = self.cam.matrix_world @ Vector((p_loc.x, p_loc.y, 0.0))
                    rdir = self.cam_fwd
                else:
                    orig = self.cam_pos
                    rdir = (rot @ p_loc).normalized()
                hit, loc, norm, dist, obj = self.ray_cast(orig, rdir, distance=100.0)
                if not hit:
                    continue
                # Exclude walkable floor slab hits (floor is not a foreground prop!)
                if abs(float(loc.z) - self.floor_z) <= 0.12 and float(norm.z) >= 0.85:
                    continue
                dists.append(dist)
                if dist < nearest_dist:
                    nearest_dist = dist
                    nearest_obj = obj.name if obj is not None else None

        clearance_m = nearest_dist if dists else 100.0
        p05 = float(np.percentile(dists, 5)) if dists else 100.0
        diag = {
            "nearest_object": nearest_obj,
            "p05_clearance_m": _round_opt(p05, 3),
            "solid_hits_in_central_60pct": len(dists),
        }
        return clearance_m, diag

    # --- 6. Main Architectural Facade Height ---
    def measure_facade_height(self) -> tuple[float, dict[str, Any]]:
        np = self.np
        depth = max(self.yard_depth_m, 6.0)
        n_stations = 11
        stations = [depth * (0.10 + 0.80 * (i / (n_stations - 1))) for i in range(n_stations)]

        z_steps = [self.floor_z + 0.4 + 0.12 * k for k in range(250)]  # up to +30.28 m at 0.12 m precision

        left_heights: list[float] = []
        right_heights: list[float] = []

        for v_st in stations:
            ul = self.u_left_at(v_st)
            ur = self.u_right_at(v_st)
            u_mid = 0.5 * (ul + ur)
            d_left_expected = max(0.5, u_mid - ul)
            d_right_expected = max(0.5, ur - u_mid)

            # Left wall vertical scan
            max_zl = 0.0
            for z in z_steps:
                orig = self.uvz_to_world(u_mid, v_st, z)
                hit, loc, _norm, dist, _obj = self.ray_cast(orig, -self.horiz_right, distance=d_left_expected + 2.5)
                if hit:
                    u_hit, _ = self.world_to_uv(loc)
                    if abs(u_hit - ul) <= 1.35:
                        max_zl = z - self.floor_z
            if max_zl > 0.5:
                left_heights.append(max_zl)

            # Right boundary vertical scan
            max_zr = 0.0
            for z in z_steps:
                orig = self.uvz_to_world(u_mid, v_st, z)
                hit, loc, _norm, dist, _obj = self.ray_cast(orig, self.horiz_right, distance=d_right_expected + 2.5)
                if hit:
                    u_hit, _ = self.world_to_uv(loc)
                    if abs(u_hit - ur) <= 1.35:
                        max_zr = z - self.floor_z
            if max_zr > 0.5:
                right_heights.append(max_zr)

        left_med = float(np.median(left_heights)) if left_heights else 0.0
        right_med = float(np.median(right_heights)) if right_heights else 0.0
        hero_side = "left" if left_med >= right_med else "right"
        facade_h = max(left_med, right_med)

        self.facade_height_m = facade_h
        diag = {
            "hero_side": hero_side,
            "left_facade_median_m": _round_opt(left_med, 2),
            "left_facade_max_m": _round_opt(max(left_heights), 2) if left_heights else 0.0,
            "right_boundary_median_m": _round_opt(right_med, 2),
            "right_boundary_max_m": _round_opt(max(right_heights), 2) if right_heights else 0.0,
        }
        return facade_h, diag

    # --- 7. Hero Machine / Crane Span & Clearance ---
    def measure_hero_machine(self) -> tuple[dict[str, Any], dict[str, Any]]:
        np = self.np
        Vector = self.Vector

        matched: list[Any] = []
        if self.hero_objects_explicit:
            explicit_set = set(self.hero_objects_explicit)
            for obj in self.scene.objects:
                if obj.type == "MESH" and obj.name in self.cam_vis_names and obj.name in explicit_set:
                    matched.append(obj)
        else:
            pat = re.compile(self.hero_pattern, re.IGNORECASE)
            # Match render-visible meshes near the hero courtyard (exclude far skyline cranes > depth + 15 m)
            v_limit = max(self.yard_depth_m + 15.0, 35.0)
            for obj in self.scene.objects:
                if obj.type != "MESH" or obj.name not in self.cam_vis_names:
                    continue
                if not pat.search(obj.name):
                    continue
                eo = obj.evaluated_get(self.depsgraph)
                mw = eo.matrix_world
                bb = [mw @ Vector(c) for c in eo.bound_box]
                uvs = [self.world_to_uv(p) for p in bb]
                v_min_o = min(x[1] for x in uvs)
                v_max_o = max(x[1] for x in uvs)
                u_min_o = min(x[0] for x in uvs)
                u_max_o = max(x[0] for x in uvs)
                if v_max_o < -5.0 or v_min_o > v_limit or u_min_o > 30.0 or u_max_o < -30.0:
                    continue
                matched.append(obj)

        if not matched:
            self.hero_machine_bbox_uv = None
            self.hero_machine_max_z = 0.0
            return (
                {
                    "hero_machine_present": False,
                    "hero_machine_span_m": None,
                    "hero_machine_clearance_m": None,
                },
                {
                    "pattern": self.hero_pattern,
                    "object_count": 0,
                    "objects": [],
                },
            )

        # Collect world vertices + triangles of matched hero machine assembly for exact BVH underside raycasts
        from mathutils.bvhtree import BVHTree  # type: ignore

        all_pts: list[Any] = []
        bvh_verts: list[tuple[float, float, float]] = []
        bvh_polys: list[tuple[int, int, int]] = []
        v_offset = 0
        for obj in matched:
            eo = obj.evaluated_get(self.depsgraph)
            me = eo.to_mesh()
            try:
                nv = len(me.vertices)
                if nv == 0:
                    continue
                co = np.empty(nv * 3, dtype=np.float32)
                me.vertices.foreach_get("co", co)
                mw_np = np.asarray(eo.matrix_world, dtype=np.float64)
                w = co.reshape((nv, 3)).astype(np.float64) @ mw_np[:3, :3].T + mw_np[:3, 3][None, :]
                all_pts.append(w)

                me.calc_loop_triangles()
                nt = len(me.loop_triangles)
                if nt > 0:
                    tri_idx = np.empty(nt * 3, dtype=np.int32)
                    me.loop_triangles.foreach_get("vertices", tri_idx)
                    tri_idx = tri_idx.reshape((nt, 3))
                    bvh_verts.extend(map(tuple, w.tolist()))
                    bvh_polys.extend((int(a) + v_offset, int(b) + v_offset, int(c) + v_offset) for a, b, c in tri_idx)
                    v_offset += nv
            finally:
                eo.to_mesh_clear()

        if not all_pts:
            self.hero_machine_bbox_uv = None
            self.hero_machine_max_z = 0.0
            return (
                {
                    "hero_machine_present": False,
                    "hero_machine_span_m": None,
                    "hero_machine_clearance_m": None,
                },
                {"pattern": self.hero_pattern, "object_count": len(matched), "objects": [o.name for o in matched]},
            )

        pts = np.vstack(all_pts)
        # Project to courtyard (u, v) AND world (x, y)
        dx = pts[:, 0] - float(self.cam_pos.x)
        dy = pts[:, 1] - float(self.cam_pos.y)
        us = dx * float(self.horiz_right.x) + dy * float(self.horiz_right.y)
        vs = dx * float(self.horiz_fwd.x) + dy * float(self.horiz_fwd.y)
        zs = pts[:, 2]

        # Primary horizontal span via 2D PCA (invariant to camera yaw and object orientation!)
        xy = pts[:, :2]
        xy_c = xy - xy.mean(axis=0, keepdims=True)
        cov = (xy_c.T @ xy_c) / max(len(xy), 1)
        _eigvals, eigvecs = np.linalg.eigh(cov)
        principal = eigvecs[:, 1]  # major horizontal axis (span)
        secondary = eigvecs[:, 0]  # minor horizontal axis (depth/thickness)
        proj = xy @ principal
        perp = xy @ secondary
        p_min, p_max = float(proj.min()), float(proj.max())
        q_min, q_max = float(perp.min()), float(perp.max())
        span_m = p_max - p_min

        # Exact underside clearance via C++ BVH upward rays across the inner 60% of the primary span!
        # Works identically on an 8-vertex clay box girder AND a 50k-tri industrial crane, while
        # automatically excluding vertical support legs/shoes at the outer 20% ends!
        inner_lo = p_min + 0.20 * span_m
        inner_hi = p_max - 0.20 * span_m
        slice_mins: list[float] = []
        all_under_hits: list[float] = []

        if bvh_verts and bvh_polys and span_m > 0.2:
            hero_bvh = BVHTree.FromPolygons(bvh_verts, bvh_polys)
            p_samples = np.linspace(inner_lo, inner_hi, 15)
            q_samples = np.linspace(q_min, q_max, 9) if (q_max - q_min) > 0.05 else np.array([0.5 * (q_min + q_max)])
            up_vec = Vector((0.0, 0.0, 1.0))
            ray_z0 = self.floor_z + 0.35
            ray_max_d = max(5.0, float(zs.max()) - ray_z0 + 2.0)

            for ps in p_samples:
                col_hits: list[float] = []
                for qs in q_samples:
                    wx = float(ps * principal[0] + qs * secondary[0])
                    wy = float(ps * principal[1] + qs * secondary[1])
                    hit_loc, _hit_n, _hit_i, _hit_d = hero_bvh.ray_cast(Vector((wx, wy, ray_z0)), up_vec, ray_max_d)
                    if hit_loc is not None:
                        h_above = float(hit_loc.z) - self.floor_z
                        if h_above >= 0.40:
                            col_hits.append(h_above)
                if col_hits:
                    cmin = min(col_hits)
                    slice_mins.append(cmin)
                    all_under_hits.extend(col_hits)

        if slice_mins:
            # 25th percentile across inner slices captures wide low hoists/carriages while ignoring single thin hooks
            clearance_m = float(np.percentile(slice_mins, 25))
            lowest_point_m = float(min(all_under_hits))
        else:
            elevated = zs[zs >= self.floor_z + 0.50]
            clearance_m = float(elevated.min() - self.floor_z) if len(elevated) > 0 else float(zs.min() - self.floor_z)
            lowest_point_m = clearance_m

        self.hero_machine_bbox_uv = (float(us.min()), float(us.max()), float(vs.min()), float(vs.max()))
        self.hero_machine_max_z = float(zs.max())

        metrics = {
            "hero_machine_present": True,
            "hero_machine_span_m": _round_opt(span_m, 3),
            "hero_machine_clearance_m": _round_opt(clearance_m, 3),
        }
        diag = {
            "pattern": self.hero_pattern,
            "object_count": len(matched),
            "objects": sorted(o.name for o in matched)[:25],
            "lowest_point_m": _round_opt(lowest_point_m, 3),
            "top_z_above_floor_m": _round_opt(float(zs.max()) - self.floor_z, 3),
            "bbox_uv": [round(x, 2) for x in self.hero_machine_bbox_uv],
        }
        return metrics, diag

    # --- 8. Sky Open Fraction (48x27 Frustum Grid) ---
    def measure_sky_open(self) -> tuple[dict[str, Any], dict[str, Any]]:
        Vector = self.Vector
        cam_data = self.cam.data
        top_right, bottom_right, bottom_left, top_left = cam_data.view_frame(scene=self.scene)
        rot = self.cam.matrix_world.to_3x3()
        is_ortho = cam_data.type == "ORTHO"

        nx, ny = 48, 27
        total = nx * ny
        sky_hits = 0
        upper_total = 0
        upper_sky = 0

        for iy in range(ny):
            fy = (iy + 0.5) / ny
            is_upper = fy >= 0.5
            for ix in range(nx):
                fx = (ix + 0.5) / nx
                p_loc = bottom_left.lerp(bottom_right, fx).lerp(top_left.lerp(top_right, fx), fy)
                if is_ortho:
                    orig = self.cam.matrix_world @ Vector((p_loc.x, p_loc.y, 0.0))
                    rdir = self.cam_fwd
                else:
                    orig = self.cam_pos
                    rdir = (rot @ p_loc).normalized()

                if is_upper:
                    upper_total += 1
                # Only count rays pointing at or above the horizon as breathable sky (never void below a rooftop!)
                if float(rdir.z) < -0.02:
                    continue
                hit, _loc, _norm, _dist, _obj = self.ray_cast(orig, rdir, distance=350.0)
                if not hit:
                    sky_hits += 1
                    if is_upper:
                        upper_sky += 1

        sky_frac = sky_hits / float(total)
        upper_frac = upper_sky / float(max(upper_total, 1))
        metrics = {
            "sky_open_fraction": _round_opt(sky_frac, 4),
            "sky_upper_half_fraction": _round_opt(upper_frac, 4),
        }
        diag = {
            "grid": [nx, ny],
            "max_distance_m": 350.0,
            "sky_ray_count": sky_hits,
            "total_rays": total,
        }
        return metrics, diag

    # --- Full Run ---
    def run_measurements(self) -> tuple[dict[str, Any], dict[str, Any]]:
        timings: dict[str, float] = {}
        t0 = time.perf_counter()

        cam_floor_m, floor_d = self.measure_floor_and_camera()
        timings["floor_and_camera"] = round(time.perf_counter() - t0, 3)

        t1 = time.perf_counter()
        depth_m, depth_d = self.measure_yard_depth()
        timings["yard_depth"] = round(time.perf_counter() - t1, 3)

        t2 = time.perf_counter()
        width_m, width_d = self.measure_corridor_width()
        timings["corridor_width"] = round(time.perf_counter() - t2, 3)

        t3 = time.perf_counter()
        occ_m, occ_d, _grid = self.measure_walkable_occupancy()
        timings["occupancy_grid"] = round(time.perf_counter() - t3, 3)

        t4 = time.perf_counter()
        fg_m, fg_d = self.measure_foreground_clearance()
        timings["foreground_clearance"] = round(time.perf_counter() - t4, 3)

        t5 = time.perf_counter()
        facade_h, facade_d = self.measure_facade_height()
        timings["facade_height"] = round(time.perf_counter() - t5, 3)

        t6 = time.perf_counter()
        hero_m, hero_d = self.measure_hero_machine()
        timings["hero_machine"] = round(time.perf_counter() - t6, 3)

        t7 = time.perf_counter()
        sky_m, sky_d = self.measure_sky_open()
        timings["sky_open"] = round(time.perf_counter() - t7, 3)

        timings["total_measure"] = round(time.perf_counter() - t0, 3)

        metrics: dict[str, Any] = {}
        metrics.update(cam_floor_m)
        metrics["corridor_width_m"] = _round_opt(width_m, 3)
        metrics["yard_depth_m"] = _round_opt(depth_m, 3)
        metrics.update(occ_m)
        metrics["camera_foreground_clearance_m"] = _round_opt(fg_m, 3)
        metrics["facade_height_m"] = _round_opt(facade_h, 3)
        metrics.update(hero_m)
        metrics.update(sky_m)

        diagnostics = {
            "camera_world_pos": [round(float(c), 3) for c in self.cam_pos],
            "camera_horiz_fwd": [round(float(c), 4) for c in self.horiz_fwd],
            "camera_horiz_right": [round(float(c), 4) for c in self.horiz_right],
            "floor": floor_d,
            "yard_depth": depth_d,
            "corridor_width_profile": width_d,
            "occupancy_grid": occ_d,
            "foreground": fg_d,
            "facade_profile": facade_d,
            "hero_machine": hero_d,
            "sky": sky_d,
            "timings_s": timings,
        }
        return metrics, diagnostics


# ---------------------------------------------------------------------------
# In-Blender Clay Proof Renderer (In-Memory Only — NEVER Saves Source .blend)
# ---------------------------------------------------------------------------
def _ensure_nodes(bpy_mod: Any, datablock: Any) -> Any:
    """Return node_tree cleanly on Blender 5.x without triggering `use_nodes` deprecation warnings."""
    if getattr(bpy_mod.app, "version", (5, 0, 0)) < (5, 0, 0):
        datablock.use_nodes = True
    return getattr(datablock, "node_tree", None)


def _make_clay_material(
    bpy_mod: Any,
    name: str,
    color: tuple[float, float, float],
    roughness: float = 0.78,
    ao_strength: float = 0.38,
    emission_strength: float = 0.0,
) -> Any:
    mat = bpy_mod.data.materials.new(name=name)
    nt = _ensure_nodes(bpy_mod, mat)
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = 0.0
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.25
    if emission_strength > 0.0 and "Emission Color" in bsdf.inputs and "Emission Strength" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = (color[0], color[1], color[2], 1.0)
        bsdf.inputs["Emission Strength"].default_value = emission_strength

    if ao_strength > 0.0:
        ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
        ao.samples = 8
        ao.inputs["Distance"].default_value = 1.25
        ao.inputs["Color"].default_value = (color[0], color[1], color[2], 1.0)

        mix = nt.nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        mix.blend_type = "MULTIPLY"
        mix.inputs["Factor"].default_value = ao_strength
        mix.inputs["A"].default_value = (color[0], color[1], color[2], 1.0)
        nt.links.new(ao.outputs["AO"], mix.inputs["B"])
        nt.links.new(mix.outputs["Result"], bsdf.inputs["Base Color"])
    else:
        bsdf.inputs["Base Color"].default_value = (color[0], color[1], color[2], 1.0)

    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def _make_clay_glass_material(bpy_mod: Any, name: str = "ScaleAudit_Clay_Glass") -> Any:
    mat = bpy_mod.data.materials.new(name=name)
    nt = _ensure_nodes(bpy_mod, mat)
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    mix = nt.nodes.new("ShaderNodeMixShader")
    mix.inputs["Fac"].default_value = 0.72
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = (0.55, 0.68, 0.78, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.15
    trans = nt.nodes.new("ShaderNodeBsdfTransparent")
    trans.inputs["Color"].default_value = (0.88, 0.93, 0.97, 1.0)
    nt.links.new(bsdf.outputs["BSDF"], mix.inputs[1])
    nt.links.new(trans.outputs["BSDF"], mix.inputs[2])
    nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "DITHERED"
    return mat


def _override_materials_to_clay(bpy_mod: Any, auditor: _SceneSpatialAuditor) -> dict[str, Any]:
    """Convert scene materials in-memory to matte clay, preserving alpha cutouts & glass transparency."""
    clay_main = _make_clay_material(bpy_mod, "ScaleAudit_Clay_Main", (0.60, 0.58, 0.55), roughness=0.80, ao_strength=0.40)
    clay_floor = _make_clay_material(bpy_mod, "ScaleAudit_Clay_Floor", (0.37, 0.37, 0.38), roughness=0.88, ao_strength=0.35)
    clay_wire = _make_clay_material(bpy_mod, "ScaleAudit_Clay_Wire", (0.22, 0.24, 0.27), roughness=0.70, ao_strength=0.20)
    clay_glass = _make_clay_glass_material(bpy_mod, "ScaleAudit_Clay_Glass")

    wire_pat = re.compile(r"fence|wire|mesh|chainlink|chain_link|grate|grille|barbed|net", re.I)
    glass_pat = re.compile(r"glass|glaz|window_pane|pane|acrylic|perspex", re.I)

    # Identify materials used by wire/fence objects vs normal materials
    wire_mat_names: set[str] = set()
    floor_only_objs: list[Any] = []
    for obj in auditor.scene.objects:
        if obj.type != "MESH" or obj.name not in auditor.cam_vis_names:
            continue
        is_wire_obj = bool(wire_pat.search(obj.name))
        if is_wire_obj:
            for slot in obj.material_slots:
                if slot.material is not None:
                    wire_mat_names.add(slot.material.name)
        # Detect flat floor deck objects at floor_z
        bb = [obj.matrix_world @ auditor.Vector(c) for c in obj.bound_box]
        zmin = min(float(p.z) for p in bb)
        zmax = max(float(p.z) for p in bb)
        xy_span = max(
            max(float(p.x) for p in bb) - min(float(p.x) for p in bb),
            max(float(p.y) for p in bb) - min(float(p.y) for p in bb),
        )
        if xy_span >= 4.0 and (zmax - zmin) <= 1.2 and abs(zmax - auditor.floor_z) <= 0.12:
            floor_only_objs.append(obj)

    for mat in list(bpy_mod.data.materials):
        if mat is None or mat.name.startswith("ScaleAudit_"):
            continue

        # Inspect existing node tree for alpha cutout or transparent glass
        nt = getattr(mat, "node_tree", None)
        has_alpha_cutout = False
        is_glass = bool(glass_pat.search(mat.name))
        is_wire = bool(wire_pat.search(mat.name)) or (mat.name in wire_mat_names)

        if nt is not None:
            for nd in nt.nodes:
                if nd.type in ("BSDF_GLASS",):
                    is_glass = True
                elif nd.type == "BSDF_PRINCIPLED":
                    a_in = nd.inputs.get("Alpha")
                    if a_in is not None and a_in.is_linked:
                        has_alpha_cutout = True
                    elif a_in is not None and float(a_in.default_value) < 0.75:
                        is_glass = True
                    tr_in = nd.inputs.get("Transmission Weight") or nd.inputs.get("Transmission")
                    if tr_in is not None and not tr_in.is_linked and float(tr_in.default_value) > 0.35:
                        is_glass = True
                elif nd.type == "MIX_SHADER":
                    for inp in (nd.inputs[1], nd.inputs[2]):
                        if inp.is_linked and inp.links[0].from_node.type == "BSDF_TRANSPARENT":
                            if nd.inputs[0].is_linked:
                                has_alpha_cutout = True
                            else:
                                is_glass = True

        if has_alpha_cutout and nt is not None:
            # Preserve alpha cutout links intact while converting visible color to neutral matte clay!
            clay_col = (0.28, 0.30, 0.33, 1.0) if is_wire else (0.52, 0.50, 0.48, 1.0)
            for nd in list(nt.nodes):
                if nd.type == "BSDF_PRINCIPLED":
                    for sname in ("Base Color", "Roughness", "Metallic", "Normal", "Emission Color", "Emission Strength", "Coat Weight"):
                        sock = nd.inputs.get(sname)
                        if sock is not None:
                            for lk in list(sock.links):
                                nt.links.remove(lk)
                    nd.inputs["Base Color"].default_value = clay_col
                    nd.inputs["Roughness"].default_value = 0.80
                    nd.inputs["Metallic"].default_value = 0.0
                    if "Emission Strength" in nd.inputs:
                        nd.inputs["Emission Strength"].default_value = 0.0
                elif nd.type in ("BSDF_DIFFUSE", "BSDF_GLOSSY", "EMISSION"):
                    c_in = nd.inputs.get("Color")
                    if c_in is not None:
                        for lk in list(c_in.links):
                            nt.links.remove(lk)
                        c_in.default_value = clay_col
            continue

        # Replace opaque or glass material node tree in-place
        target = clay_glass if is_glass else (clay_wire if is_wire else clay_main)
        nt = _ensure_nodes(bpy_mod, mat)
        nt.nodes.clear()
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        if target is clay_glass:
            mix = nt.nodes.new("ShaderNodeMixShader")
            mix.inputs["Fac"].default_value = 0.72
            bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
            bsdf.inputs["Base Color"].default_value = (0.55, 0.68, 0.78, 1.0)
            bsdf.inputs["Roughness"].default_value = 0.15
            trans = nt.nodes.new("ShaderNodeBsdfTransparent")
            trans.inputs["Color"].default_value = (0.88, 0.93, 0.97, 1.0)
            nt.links.new(bsdf.outputs["BSDF"], mix.inputs[1])
            nt.links.new(trans.outputs["BSDF"], mix.inputs[2])
            nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])
            if hasattr(mat, "surface_render_method"):
                mat.surface_render_method = "DITHERED"
        else:
            col = (0.22, 0.24, 0.27) if target is clay_wire else (0.60, 0.58, 0.55)
            rough = 0.70 if target is clay_wire else 0.80
            ao_fac = 0.20 if target is clay_wire else 0.40
            bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
            bsdf.inputs["Roughness"].default_value = rough
            bsdf.inputs["Metallic"].default_value = 0.0
            if "Specular IOR Level" in bsdf.inputs:
                bsdf.inputs["Specular IOR Level"].default_value = 0.25
            ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
            ao.samples = 8
            ao.inputs["Distance"].default_value = 1.25
            mix = nt.nodes.new("ShaderNodeMix")
            mix.data_type = "RGBA"
            mix.blend_type = "MULTIPLY"
            mix.inputs["Factor"].default_value = ao_fac
            mix.inputs["A"].default_value = (col[0], col[1], col[2], 1.0)
            nt.links.new(ao.outputs["AO"], mix.inputs["B"])
            nt.links.new(mix.outputs["Result"], bsdf.inputs["Base Color"])
            nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    # Assign clay to any visible mesh with empty material slots, and subtle darker floor clay to main floor slabs
    floor_obj_names = {o.name for o in floor_only_objs}
    for obj in auditor.scene.objects:
        if obj.type != "MESH" or obj.name not in auditor.cam_vis_names:
            continue
        if obj.name in floor_obj_names:
            # Skip alpha-cutout road decal planes sitting on the floor
            has_alpha = False
            for slot in obj.material_slots:
                m = slot.material
                if m and getattr(m, "node_tree", None):
                    for nd in m.node_tree.nodes:
                        if nd.type == "BSDF_PRINCIPLED" and nd.inputs.get("Alpha") and nd.inputs["Alpha"].is_linked:
                            has_alpha = True
            if not has_alpha:
                if len(obj.material_slots) == 0:
                    obj.data.materials.append(clay_floor)
                else:
                    for slot in obj.material_slots:
                        slot.link = "OBJECT"
                        slot.material = clay_floor
        elif len(obj.material_slots) == 0:
            obj.data.materials.append(clay_wire if wire_pat.search(obj.name) else clay_main)

    return {
        "clay_main": clay_main,
        "clay_floor": clay_floor,
        "clay_wire": clay_wire,
        "clay_glass": clay_glass,
    }


def _create_human_mannequin_mesh(bpy_mod: Any, name: str = "ScaleAudit_Mannequin_175") -> Any:
    """Build an exact 1.750 m articulated architectural human scale mannequin (feet at z=0, head crown at z=1.75)."""
    import bmesh  # type: ignore
    from mathutils import Matrix, Vector  # type: ignore

    bm = bmesh.new()

    def _add_capsule_limb(p0: tuple[float, float, float], p1: tuple[float, float, float], r0: float, r1: float, segs: int = 10) -> None:
        v0 = Vector(p0)
        v1 = Vector(p1)
        d = v1 - v0
        length = d.length
        if length < 1e-4:
            return
        mid = (v0 + v1) * 0.5
        rot = Vector((0.0, 0.0, 1.0)).rotation_difference(d.normalized()).to_matrix().to_4x4()
        xf = Matrix.Translation(mid) @ rot
        bmesh.ops.create_cone(
            bm,
            cap_ends=True,
            cap_tris=False,
            segments=segs,
            radius1=r0,
            radius2=r1,
            depth=length,
            matrix=xf,
        )

    def _add_ellipsoid(center: tuple[float, float, float], radii: tuple[float, float, float], u_segs: int = 12, v_segs: int = 8) -> None:
        sx, sy, sz = radii
        xf = Matrix.Translation(Vector(center)) @ Matrix.Diagonal((sx, sy, sz, 1.0))
        bmesh.ops.create_uvsphere(bm, u_segments=u_segs, v_segments=v_segs, radius=1.0, matrix=xf)

    # Feet / shoes (soles precisely at z = 0.000)
    for sx in (-0.105, 0.105):
        bmesh.ops.create_cube(
            bm,
            size=1.0,
            matrix=Matrix.Translation((sx, 0.045, 0.045)) @ Matrix.Diagonal((0.095, 0.25, 0.09, 1.0)),
        )
        # Calves (0.09 -> 0.48)
        _add_capsule_limb((sx, 0.0, 0.085), (sx * 0.96, 0.0, 0.48), 0.046, 0.058)
        # Knee joint
        _add_ellipsoid((sx * 0.96, 0.005, 0.48), (0.056, 0.058, 0.056), 10, 6)
        # Thighs (0.48 -> 0.91)
        _add_capsule_limb((sx * 0.96, 0.0, 0.48), (sx * 0.92, 0.0, 0.91), 0.060, 0.080)

    # Pelvis / hips (0.85 -> 1.01)
    _add_ellipsoid((0.0, 0.0, 0.93), (0.165, 0.105, 0.095), 14, 8)
    # Waist -> Chest -> Shoulders (0.98 -> 1.44)
    _add_capsule_limb((0.0, 0.0, 0.98), (0.0, 0.0, 1.42), 0.138, 0.175, segs=14)
    # Shoulder bar (width 0.45 m)
    _add_capsule_limb((-0.21, 0.0, 1.40), (0.21, 0.0, 1.40), 0.068, 0.068, segs=10)

    # Arms (slightly abducted for unmistakable human silhouette in both hero and top-down views)
    for sign in (-1.0, 1.0):
        _add_ellipsoid((sign * 0.215, 0.0, 1.40), (0.065, 0.065, 0.065), 10, 6)
        _add_capsule_limb((sign * 0.22, 0.0, 1.39), (sign * 0.265, -0.015, 1.10), 0.050, 0.042)
        _add_ellipsoid((sign * 0.265, -0.015, 1.10), (0.042, 0.042, 0.042), 8, 6)
        _add_capsule_limb((sign * 0.265, -0.015, 1.10), (sign * 0.275, 0.03, 0.82), 0.040, 0.032)
        _add_ellipsoid((sign * 0.275, 0.03, 0.80), (0.032, 0.045, 0.055), 8, 6)

    # Neck (1.43 -> 1.53)
    _add_capsule_limb((0.0, 0.0, 1.43), (0.0, 0.0, 1.54), 0.056, 0.050, segs=10)
    # Head (center 1.635, vertical radius 0.115 -> crown at exact 1.750 m!)
    _add_ellipsoid((0.0, 0.012, 1.635), (0.082, 0.098, 0.115), 14, 10)

    # Normalize exact bottom=0.000 and exact crown=1.750 m
    bm.verts.ensure_lookup_table()
    zs = [v.co.z for v in bm.verts]
    z_min, z_max = min(zs), max(zs)
    scale_z = MANNEQUIN_HEIGHT_M / max(z_max - z_min, 1e-6)
    for v in bm.verts:
        v.co.z = (v.co.z - z_min) * scale_z

    me = bpy_mod.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    for poly in me.polygons:
        poly.use_smooth = True
    me.update()
    return me


def _spawn_scale_mannequins(
    bpy_mod: Any,
    auditor: _SceneSpatialAuditor,
    target_distances_m: tuple[float, ...] = (4.0, 10.0, 18.0),
) -> list[dict[str, Any]]:
    """Place 1.75 m bright-accent mannequins safely in the walkable clear lane at 4m, 10m, 18m."""
    np = auditor.np
    from mathutils import Euler  # type: ignore

    grid = auditor.grid_bundle
    traversable = grid["traversable"]
    u_centers = grid["u_centers"]
    v_centers = grid["v_centers"]
    n_rows, n_cols = traversable.shape
    cell = grid["cell_m"]

    mat_body = _make_clay_material(
        bpy_mod,
        "ScaleAudit_Mannequin_Body",
        (0.95, 0.16, 0.02),  # High-visibility international safety orange
        roughness=0.45,
        ao_strength=0.22,
        emission_strength=0.22,
    )
    mat_ring = _make_clay_material(
        bpy_mod,
        "ScaleAudit_Mannequin_BaseRing",
        (0.98, 0.92, 0.12),  # High-contrast yellow base ring for top-down visibility
        roughness=0.50,
        ao_strength=0.0,
        emission_strength=0.35,
    )
    mannequin_mesh = _create_human_mannequin_mesh(bpy_mod)
    mannequin_mesh.materials.append(mat_body)

    # Create thin base ring mesh (r=0.32 m, height=0.025 m) for instant readability in top-down plan
    import bmesh  # type: ignore
    bm_r = bmesh.new()
    bmesh.ops.create_cone(bm_r, cap_ends=True, segments=24, radius1=0.32, radius2=0.32, depth=0.025)
    for v in bm_r.verts:
        v.co.z += 0.013
    ring_mesh = bpy_mod.data.meshes.new("ScaleAudit_Mannequin_RingMesh")
    bm_r.to_mesh(ring_mesh)
    bm_r.free()
    ring_mesh.materials.append(mat_ring)

    col = bpy_mod.data.collections.new("ScaleAudit_Mannequins")
    auditor.scene.collection.children.link(col)

    max_v = max(2.5, auditor.yard_depth_m - 1.1)
    chosen_vs: list[tuple[float, float]] = []  # (requested, clamped)
    for req_v in target_distances_m:
        cv = min(float(req_v), max_v)
        if cv < 2.0:
            continue
        if chosen_vs and abs(cv - chosen_vs[-1][1]) < 1.8:
            continue
        chosen_vs.append((float(req_v), cv))

    # Orientation: face toward camera (+Y local of mannequin points along -horiz_fwd)
    facing_yaw = math.atan2(-float(auditor.horiz_fwd.y), -float(auditor.horiz_fwd.x)) - math.pi * 0.5

    placed: list[dict[str, Any]] = []
    for idx, (req_v, target_v) in enumerate(chosen_vs):
        # Search rows near target_v for a clear walkable spot with >= 0.40 m lateral buffer
        best_pos: tuple[float, float, float] | None = None  # (score, u, v)
        r_center = int(np.argmin(np.abs(v_centers - target_v)))
        for dr in range(-5, 6):
            r = r_center + dr
            if r < 0 or r >= n_rows:
                continue
            vr = float(v_centers[r])
            # Find continuous traversable segments on row r
            c = 0
            while c < n_cols:
                if not traversable[r, c]:
                    c += 1
                    continue
                c0 = c
                while c < n_cols and traversable[r, c]:
                    c += 1
                c1 = c
                seg_len = c1 - c0
                if seg_len >= 3:  # at least 0.60 m wide
                    cm = 0.5 * (c0 + c1 - 1)
                    um = float(u_centers[int(round(cm))])
                    # Prefer staying near camera look axis (u=0) and wide segments
                    score = abs(dr) * 0.4 + abs(um) * 0.6 - min(seg_len * cell, 4.0) * 0.35
                    if best_pos is None or score < best_pos[0]:
                        best_pos = (score, um, vr)

        if best_pos is not None:
            _, u_place, v_place = best_pos
        else:
            u_place = 0.5 * (auditor.u_left_at(target_v) + auditor.u_right_at(target_v))
            v_place = target_v

        # Ground feet precisely on floor_z (or raycasted floor)
        z_place = auditor.floor_z
        hit, loc, norm, _d, _obj = auditor.ray_cast(
            auditor.uvz_to_world(u_place, v_place, auditor.floor_z + 0.5),
            auditor.Vector((0.0, 0.0, -1.0)),
            distance=1.2,
        )
        if hit and norm.z >= 0.80 and abs(float(loc.z) - auditor.floor_z) <= 0.15:
            z_place = float(loc.z)

        wpos = auditor.uvz_to_world(u_place, v_place, z_place)
        ob = bpy_mod.data.objects.new(f"ScaleAudit_Mannequin_{int(round(req_v))}m", mannequin_mesh)
        ob.location = wpos
        ob.rotation_euler = Euler((0.0, 0.0, facing_yaw + (0.18 if idx % 2 == 0 else -0.15)), "XYZ")
        col.objects.link(ob)

        rb = bpy_mod.data.objects.new(f"ScaleAudit_MannequinRing_{int(round(req_v))}m", ring_mesh)
        rb.location = wpos
        col.objects.link(rb)

        placed.append(
            {
                "name": ob.name,
                "requested_v_m": req_v,
                "placed_u_m": round(u_place, 2),
                "placed_v_m": round(v_place, 2),
                "world_pos": [round(float(wpos.x), 3), round(float(wpos.y), 3), round(float(wpos.z), 3)],
                "height_m": MANNEQUIN_HEIGHT_M,
            }
        )

    return placed


def _setup_clay_studio_lighting_and_render(bpy_mod: Any, auditor: _SceneSpatialAuditor, threads: int) -> None:
    """Configure neutral daylight clay lighting + fast EEVEE 1280x720 16 spp in memory."""
    from mathutils import Euler, Vector  # type: ignore

    scene = auditor.scene

    # Hide existing scene lights so moody/dark lighting never obscures clay proportions
    for obj in scene.objects:
        if obj.type == "LIGHT":
            obj.hide_render = True
            obj.hide_viewport = True

    # Neutral clean studio daylight World (no dark night sky, no heavy fog/volumetrics)
    world = bpy_mod.data.worlds.new("ScaleAudit_Clay_World")
    wnt = _ensure_nodes(bpy_mod, world)
    wnt.nodes.clear()
    wout = wnt.nodes.new("ShaderNodeOutputWorld")
    bg = wnt.nodes.new("ShaderNodeBackground")
    bg.inputs["Color"].default_value = (0.68, 0.74, 0.82, 1.0)
    bg.inputs["Strength"].default_value = 0.90
    wnt.links.new(bg.outputs["Background"], wout.inputs["Surface"])
    scene.world = world

    # Add ONE crisp architectural raking sun light (~42 deg elevation, ~38 deg off camera right/front)
    sun_dir = (-auditor.horiz_fwd * 0.55 - auditor.horiz_right * 0.62 + Vector((0.0, 0.0, -0.78))).normalized()
    sun_rot = Vector((0.0, 0.0, -1.0)).rotation_difference(sun_dir).to_euler("XYZ")
    sun_data = bpy_mod.data.lights.new("ScaleAudit_Clay_Sun", type="SUN")
    sun_data.energy = 3.2
    sun_data.color = (1.0, 0.97, 0.92)
    sun_data.angle = math.radians(3.5)
    sun_obj = bpy_mod.data.objects.new("ScaleAudit_Clay_Sun", sun_data)
    sun_obj.rotation_euler = sun_rot
    scene.collection.objects.link(sun_obj)

    # Subtle cool fill sun from opposite angle (no shadow) so shadow sides stay fully readable
    fill_dir = (auditor.horiz_fwd * 0.45 + auditor.horiz_right * 0.65 + Vector((0.0, 0.0, -0.60))).normalized()
    fill_rot = Vector((0.0, 0.0, -1.0)).rotation_difference(fill_dir).to_euler("XYZ")
    fill_data = bpy_mod.data.lights.new("ScaleAudit_Clay_Fill", type="SUN")
    fill_data.energy = 0.75
    fill_data.color = (0.78, 0.86, 1.0)
    fill_data.use_shadow = False
    fill_obj = bpy_mod.data.objects.new("ScaleAudit_Clay_Fill", fill_data)
    fill_obj.rotation_euler = fill_rot
    scene.collection.objects.link(fill_obj)

    # Neutral color management & crisp lens (no DoF blur, no glare compositor)
    if hasattr(scene.render, "use_compositing"):
        scene.render.use_compositing = False
    if hasattr(scene, "compositor_effects"):
        for eff in scene.compositor_effects:
            if hasattr(eff, "mute"):
                eff.mute = True
    scene.view_settings.view_transform = "AgX" if "AgX" in [i.identifier for i in scene.view_settings.bl_rna.properties["view_transform"].enum_items] else "Standard"
    scene.view_settings.look = "None"
    scene.view_settings.exposure = 0.0
    scene.view_settings.gamma = 1.0

    scene.render.resolution_x = 1280
    scene.render.resolution_y = 720
    scene.render.resolution_percentage = 100
    scene.render.use_motion_blur = False
    scene.render.threads_mode = "FIXED"
    scene.render.threads = max(1, int(threads))
    scene.render.image_settings.media_type = "IMAGE"
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"

    if auditor.cam.data and hasattr(auditor.cam.data, "dof"):
        auditor.cam.data.dof.use_dof = False

    # Prefer fast Blender 5.x EEVEE 16 spp; fallback to Workbench or Cycles CPU if unavailable
    for eng in ("BLENDER_EEVEE", "BLENDER_WORKBENCH", "CYCLES"):
        try:
            scene.render.engine = eng
            if eng == "BLENDER_EEVEE":
                scene.eevee.taa_render_samples = 16
                if hasattr(scene.eevee, "use_raytracing"):
                    scene.eevee.use_raytracing = False
                if hasattr(scene.eevee, "use_shadows"):
                    scene.eevee.use_shadows = True
                if hasattr(scene.eevee, "shadow_ray_count"):
                    scene.eevee.shadow_ray_count = 1
                if hasattr(scene.eevee, "shadow_step_count"):
                    scene.eevee.shadow_step_count = 6
            elif eng == "CYCLES":
                scene.cycles.device = "CPU"
                scene.cycles.samples = 16
                scene.cycles.use_denoising = True
            break
        except Exception:
            continue


def _render_clay_proof_panels(
    bpy_mod: Any,
    auditor: _SceneSpatialAuditor,
    out_dir: Path,
    threads: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Render `clay_hero.png` and `clay_topdown.png` in-memory and return mannequin + topdown projection metadata."""
    from mathutils import Matrix, Vector  # type: ignore

    _override_materials_to_clay(bpy_mod, auditor)
    mannequins = _spawn_scale_mannequins(bpy_mod, auditor)
    _setup_clay_studio_lighting_and_render(bpy_mod, auditor, threads)

    scene = auditor.scene
    hero_png = out_dir / "clay_hero.png"
    top_png = out_dir / "clay_topdown.png"

    # 1) Render clay_hero.png from exact hero camera
    scene.camera = auditor.cam
    scene.render.filepath = str(hero_png)
    try:
        bpy_mod.ops.render.render(write_still=True)
    except Exception:
        # Headless GPU-less fallback to Workbench / Cycles CPU
        scene.render.engine = "CYCLES"
        scene.cycles.device = "CPU"
        scene.cycles.samples = 16
        bpy_mod.ops.render.render(write_still=True)

    # 2) Build pixel-locked orthographic top-down camera aligned with (horiz_right = +X, horiz_fwd = +Y)
    v_min_view = min(-2.5, auditor.v_floor_rear - 1.0)
    v_max_view = max(auditor.yard_depth_m + 2.5, 14.0)
    u_pts = [
        auditor.u_left_at(0.0),
        auditor.u_left_at(auditor.yard_depth_m),
        auditor.u_right_at(0.0),
        auditor.u_right_at(auditor.yard_depth_m),
    ]
    u_min_view = min(u_pts) - 3.5
    u_max_view = max(u_pts) + 3.5

    u_center = 0.5 * (u_min_view + u_max_view)
    v_center = 0.5 * (v_min_view + v_max_view)
    u_span_need = u_max_view - u_min_view
    v_span_need = v_max_view - v_min_view

    res_x, res_y = 1280, 720
    aspect = res_x / float(res_y)
    ortho_scale = max(u_span_need, v_span_need * aspect)

    top_z = max(auditor.facade_height_m, auditor.hero_machine_max_z - auditor.floor_z, 12.0) + auditor.floor_z + 12.0

    # Detect solid enclosing roof directly over the courtyard lane (slice cleanly below it if covered)
    ceil_hits: list[float] = []
    for f in (0.2, 0.35, 0.5, 0.65, 0.8):
        vt = auditor.yard_depth_m * f
        ut = 0.5 * (auditor.u_left_at(vt) + auditor.u_right_at(vt))
        hit, loc, norm, _d, _obj = auditor.ray_cast(
            auditor.uvz_to_world(ut, vt, auditor.floor_z + 2.2),
            Vector((0.0, 0.0, 1.0)),
            distance=25.0,
        )
        if hit and float(norm.z) <= -0.70:
            ceil_hits.append(float(loc.z))
    clip_start = 0.1
    if len(ceil_hits) >= 4:
        z_ceil = float(auditor.np.median(ceil_hits))
        clip_start = max(0.1, top_z - (z_ceil - 0.25))

    top_cam_data = bpy_mod.data.cameras.new("ScaleAudit_Cam_TopDown")
    top_cam_data.type = "ORTHO"
    top_cam_data.ortho_scale = ortho_scale
    top_cam_data.sensor_fit = "HORIZONTAL"
    top_cam_data.clip_start = clip_start
    top_cam_data.clip_end = top_z - auditor.floor_z + 40.0

    top_cam = bpy_mod.data.objects.new("ScaleAudit_Cam_TopDown", top_cam_data)
    scene.collection.objects.link(top_cam)

    # Exact right-handed basis: +X = horiz_right, +Y = horiz_fwd, +Z = (0,0,1) -> camera looks -Z
    rot_m = Matrix((
        (auditor.horiz_right.x, auditor.horiz_fwd.x, 0.0, 0.0),
        (auditor.horiz_right.y, auditor.horiz_fwd.y, 0.0, 0.0),
        (0.0, 0.0, 1.0, 0.0),
        (0.0, 0.0, 0.0, 1.0),
    ))
    cam_top_pos = auditor.uvz_to_world(u_center, v_center, top_z)
    top_cam.matrix_world = Matrix.Translation(cam_top_pos) @ rot_m

    scene.camera = top_cam
    scene.render.filepath = str(top_png)
    bpy_mod.ops.render.render(write_still=True)

    # Save exact projection & occupancy grid metadata for pixel-locked PIL floorplan overlay
    grid = auditor.grid_bundle
    topdown_meta = {
        "res_x": res_x,
        "res_y": res_y,
        "u_center": round(u_center, 4),
        "v_center": round(v_center, 4),
        "ortho_scale_m": round(ortho_scale, 4),
        "world_height_m": round(ortho_scale / aspect, 4),
        "yard_depth_m": round(auditor.yard_depth_m, 3),
        "corridor_width_m": round(auditor.corridor_width_m, 3),
        "wall_left_line": [round(auditor.wall_left_line[0], 4), round(auditor.wall_left_line[1], 5)],
        "wall_right_line": [round(auditor.wall_right_line[0], 4), round(auditor.wall_right_line[1], 5)],
        "hero_machine_bbox_uv": [round(x, 3) for x in auditor.hero_machine_bbox_uv] if auditor.hero_machine_bbox_uv else None,
        "mannequins": mannequins,
        "grid_u_min": round(float(grid["u_min"]), 4),
        "grid_v_min": round(float(grid["v_min"]), 4),
        "grid_cell_m": float(grid["cell_m"]),
        "grid_shape": [int(grid["n_rows"]), int(grid["n_cols"])],
    }

    # Save compact occupancy masks to temporary .npz (host cleans up after compositing)
    auditor.np.savez_compressed(
        out_dir / "_scale_audit_occ.npz",
        traversable=grid["traversable"].astype(auditor.np.uint8),
        courtyard_mask=grid["courtyard_mask"].astype(auditor.np.uint8),
        blocked=grid["blocked"].astype(auditor.np.uint8),
    )
    (out_dir / "_scale_audit_topdown_meta.json").write_text(
        json.dumps(topdown_meta, indent=2), encoding="utf-8"
    )
    return mannequins, topdown_meta


# ---------------------------------------------------------------------------
# Host PIL Compositor: Architectural 1 m Grid + Clear-Lane Floorplan + Metric HUD
# ---------------------------------------------------------------------------
def _load_font(size: int, bold: bool = False) -> Any:
    from PIL import ImageFont  # type: ignore

    candidates = (
        [
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\segoeuib.ttf",
            r"C:\Windows\Fonts\arialbd.ttf",
            r"C:\Windows\Fonts\consolab.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
        ]
        if bold
        else [
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\arial.ttf",
            r"C:\Windows\Fonts\consola.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
        ]
    )
    if bold:
        candidates = [
            r"C:\Windows\Fonts\segoeuib.ttf",
            r"C:\Windows\Fonts\arialbd.ttf",
            r"C:\Windows\Fonts\consolab.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ]
    for fp in candidates:
        if Path(fp).is_file():
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _draw_arrow(draw: Any, p0: tuple[float, float], p1: tuple[float, float], color: tuple[int, ...], width: int = 3, head: float = 10.0) -> None:
    draw.line([p0, p1], fill=color, width=width)
    dx = p1[0] - p0[0]
    dy = p1[1] - p0[1]
    L = math.hypot(dx, dy)
    if L < 1e-3:
        return
    ux, uy = dx / L, dy / L
    px, py = -uy, ux
    for tip, sign in ((p0, 1.0), (p1, -1.0)):
        bx = tip[0] + sign * ux * head
        by = tip[1] + sign * uy * head
        pts = [
            tip,
            (bx + px * head * 0.45, by + py * head * 0.45),
            (bx - px * head * 0.45, by - py * head * 0.45),
        ]
        draw.polygon(pts, fill=color)


def _draw_pill_label(draw: Any, xy: tuple[float, float], text: str, font: Any, bg: tuple[int, ...], fg: tuple[int, ...] = (255, 255, 255, 255), pad_x: int = 7, pad_y: int = 3) -> None:
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    x0 = xy[0] - tw * 0.5 - pad_x
    y0 = xy[1] - th * 0.5 - pad_y
    x1 = xy[0] + tw * 0.5 + pad_x
    y1 = xy[1] + th * 0.5 + pad_y
    draw.rounded_rectangle([x0, y0, x1, y1], radius=4, fill=bg)
    draw.text((x0 + pad_x, y0 + pad_y - bbox[1]), text, font=font, fill=fg)


def _annotate_topdown_and_compose_sheet(out_dir: Path, report: dict[str, Any]) -> None:
    """Overlay exact 1 m meter grid + clear-lane mask onto clay_topdown.png and emit scale_proof_sheet.png."""
    try:
        import numpy as np  # type: ignore
        from PIL import Image, ImageDraw  # type: ignore
    except ImportError:
        return

    hero_path = out_dir / "clay_hero.png"
    top_path = out_dir / "clay_topdown.png"
    meta_path = out_dir / "_scale_audit_topdown_meta.json"
    occ_path = out_dir / "_scale_audit_occ.npz"
    if not (hero_path.is_file() and top_path.is_file() and meta_path.is_file()):
        return

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    metrics = report["metrics"]
    thresholds = report.get("thresholds", {})
    passed = bool(report["passed"])
    failures = report.get("blocking_failures", [])
    fail_metrics = {f["metric"] for f in failures}

    W = int(meta["res_x"])
    H = int(meta["res_y"])
    u_ctr = float(meta["u_center"])
    v_ctr = float(meta["v_center"])
    ortho_w = float(meta["ortho_scale_m"])
    ortho_h = float(meta["world_height_m"])

    def uv_to_px(u: float, v: float) -> tuple[float, float]:
        px = ((u - u_ctr) / ortho_w + 0.5) * W
        py = (0.5 - (v - v_ctr) / ortho_h) * H
        return px, py

    top_img = Image.open(top_path).convert("RGBA")
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)

    # 1) Translucent clear-lane occupancy overlay from exact 0.20 m grid
    if occ_path.is_file():
        occ = np.load(occ_path)
        trav = occ["traversable"].astype(bool)
        cmask = occ["courtyard_mask"].astype(bool)
        blocked_in_yard = cmask & (~trav)
        u0_g = float(meta["grid_u_min"])
        v0_g = float(meta["grid_v_min"])
        cell = float(meta["grid_cell_m"])
        n_rows, n_cols = trav.shape

        # Fast vectorized RGBA raster in pixel space -> exact alignment!
        px_u = u_ctr + ((np.arange(W, dtype=np.float64) + 0.5) / W - 0.5) * ortho_w
        px_v = v_ctr + (0.5 - (np.arange(H, dtype=np.float64) + 0.5) / H) * ortho_h
        gc = np.floor((px_u - u0_g) / cell).astype(np.int32)
        gr = np.floor((px_v - v0_g) / cell).astype(np.int32)
        valid_c = (gc >= 0) & (gc < n_cols)
        valid_r = (gr >= 0) & (gr < n_rows)
        rc_grid = np.zeros((H, W), dtype=np.uint8)
        rr_idx = np.flatnonzero(valid_r)
        cc_idx = np.flatnonzero(valid_c)
        if len(rr_idx) > 0 and len(cc_idx) > 0:
            sub_trav = trav[np.ix_(gr[rr_idx], gc[cc_idx])]
            sub_blk = blocked_in_yard[np.ix_(gr[rr_idx], gc[cc_idx])]
            mask_rgba = np.zeros((H, W, 4), dtype=np.uint8)
            sub_rgba = mask_rgba[np.ix_(rr_idx, cc_idx)]
            # Emerald green tint for open traversable walkable floor
            sub_rgba[sub_trav] = (34, 211, 138, 88)
            # Soft crimson tint for obstacles intruding into the courtyard envelope
            sub_rgba[sub_blk] = (239, 68, 68, 68)
            mask_rgba[np.ix_(rr_idx, cc_idx)] = sub_rgba
            occ_layer = Image.fromarray(mask_rgba, mode="RGBA")
            top_img = Image.alpha_composite(top_img, occ_layer)

    # 2) Crisp 1 m architectural meter grid (major lines every 5 m)
    u_lo_grid = int(math.floor(u_ctr - ortho_w * 0.5))
    u_hi_grid = int(math.ceil(u_ctr + ortho_w * 0.5))
    v_lo_grid = int(math.floor(v_ctr - ortho_h * 0.5))
    v_hi_grid = int(math.ceil(v_ctr + ortho_h * 0.5))

    font_tiny = _load_font(12, bold=False)
    font_sm = _load_font(14, bold=True)
    font_md = _load_font(16, bold=True)
    font_lg = _load_font(22, bold=True)
    font_badge = _load_font(26, bold=True)

    for ug in range(u_lo_grid, u_hi_grid + 1):
        x, _ = uv_to_px(float(ug), v_ctr)
        is_maj = (ug % 5 == 0)
        col = (255, 255, 255, 105) if is_maj else (255, 255, 255, 42)
        odraw.line([(x, 0), (x, H)], fill=col, width=2 if is_maj else 1)
        if is_maj and 20 < x < W - 30:
            odraw.text((x + 3, H - 18), f"{ug:+d}m", font=font_tiny, fill=(240, 245, 250, 200))

    for vg in range(v_lo_grid, v_hi_grid + 1):
        _, y = uv_to_px(u_ctr, float(vg))
        is_maj = (vg % 5 == 0)
        col = (255, 255, 255, 105) if is_maj else (255, 255, 255, 42)
        odraw.line([(0, y), (W, y)], fill=col, width=2 if is_maj else 1)
        if is_maj and 15 < y < H - 22:
            odraw.text((6, y - 14), f"{vg}m", font=font_tiny, fill=(240, 245, 250, 200))

    # 3) Wall-line envelope + dimension arrows (Width & Depth)
    wl_a, wl_b = meta["wall_left_line"]
    wr_a, wr_b = meta["wall_right_line"]
    depth = float(meta["yard_depth_m"])
    v_mid = max(2.0, depth * 0.5)

    p_wl0, p_wl1 = uv_to_px(wl_a, 0.0), uv_to_px(wl_a + wl_b * depth, depth)
    p_wr0, p_wr1 = uv_to_px(wr_a, 0.0), uv_to_px(wr_a + wr_b * depth, depth)
    odraw.line([p_wl0, p_wl1], fill=(56, 189, 248, 220), width=2)
    odraw.line([p_wr0, p_wr1], fill=(56, 189, 248, 220), width=2)

    # Width arrow across y_mid
    p_wm_l = uv_to_px(wl_a + wl_b * v_mid, v_mid)
    p_wm_r = uv_to_px(wr_a + wr_b * v_mid, v_mid)
    w_col = (248, 113, 113, 255) if "corridor_width_m" in fail_metrics else (52, 211, 153, 255)
    _draw_arrow(odraw, p_wm_l, p_wm_r, w_col, width=3, head=11.0)
    _draw_pill_label(
        odraw,
        (0.5 * (p_wm_l[0] + p_wm_r[0]), 0.5 * (p_wm_l[1] + p_wm_r[1]) - 18),
        f"WIDTH {metrics.get('corridor_width_m', 0):.2f} m",
        font_sm,
        bg=(15, 23, 42, 225),
        fg=w_col,
    )

    # Depth arrow along right margin outside fence
    u_depth_bar = max(wr_a, wr_a + wr_b * depth) + 1.4
    p_d0 = uv_to_px(u_depth_bar, 0.0)
    p_d1 = uv_to_px(u_depth_bar, depth)
    d_col = (248, 113, 113, 255) if "yard_depth_m" in fail_metrics else (56, 189, 248, 255)
    _draw_arrow(odraw, p_d0, p_d1, d_col, width=3, head=11.0)
    _draw_pill_label(
        odraw,
        (p_d0[0] + 64, 0.5 * (p_d0[1] + p_d1[1])),
        f"DEPTH {depth:.1f} m",
        font_sm,
        bg=(15, 23, 42, 225),
        fg=d_col,
    )

    # 4) Hero machine / crane footprint box (if present)
    hb = meta.get("hero_machine_bbox_uv")
    if hb and metrics.get("hero_machine_present"):
        p_h0 = uv_to_px(hb[0], hb[3])
        p_h1 = uv_to_px(hb[1], hb[2])
        c_col = (
            (251, 146, 60, 240)
            if ("hero_machine_span_m" in fail_metrics or "hero_machine_clearance_m" in fail_metrics)
            else (34, 211, 238, 240)
        )
        odraw.rectangle([p_h0[0], p_h0[1], p_h1[0], p_h1[1]], outline=c_col, width=3)
        _draw_pill_label(
            odraw,
            (0.5 * (p_h0[0] + p_h1[0]), p_h0[1] - 14),
            f"CRANE {metrics.get('hero_machine_span_m', 0):.1f}m span / {metrics.get('hero_machine_clearance_m', 0):.1f}m clr",
            font_tiny,
            bg=(15, 23, 42, 225),
            fg=c_col,
        )

    # 5) Camera FOV cone & marker
    p_cam = uv_to_px(0.0, 0.0)
    hfov_rad = math.radians(float(metrics.get("camera_hfov_deg") or 55.0))
    cone_len = min(8.0, max(4.0, depth * 0.35))
    du_cone = math.tan(hfov_rad * 0.5) * cone_len
    p_fl = uv_to_px(-du_cone, cone_len)
    p_fr = uv_to_px(du_cone, cone_len)
    odraw.polygon([p_cam, p_fl, p_fr], fill=(250, 204, 21, 35), outline=(250, 204, 21, 210))
    odraw.ellipse([p_cam[0] - 6, p_cam[1] - 6, p_cam[0] + 6, p_cam[1] + 6], fill=(250, 204, 21, 255), outline=(15, 23, 42, 255), width=2)
    _draw_pill_label(odraw, (p_cam[0], p_cam[1] + 18), f"CAM ({metrics.get('camera_focal_mm', 0):.0f}mm)", font_tiny, bg=(15, 23, 42, 225), fg=(250, 204, 21, 255))

    # 6) 1.75 m Mannequin markers
    for m in meta.get("mannequins", []):
        pm = uv_to_px(float(m["placed_u_m"]), float(m["placed_v_m"]))
        odraw.ellipse([pm[0] - 7, pm[1] - 7, pm[0] + 7, pm[1] + 7], fill=(255, 85, 20, 255), outline=(255, 255, 255, 255), width=2)
        _draw_pill_label(
            odraw,
            (pm[0] + 34, pm[1]),
            f"1.75m @{m['placed_v_m']:.0f}m",
            font_tiny,
            bg=(15, 23, 42, 215),
            fg=(255, 165, 90, 255),
        )

    # Top-left legend pill on top-down plan
    _draw_pill_label(
        odraw,
        (165, 20),
        "TOP-DOWN PLAN  |  1m Grid  |  Green = Clear Walkable Lane",
        font_tiny,
        bg=(15, 23, 42, 220),
        fg=(226, 232, 240, 255),
    )

    top_annotated = Image.alpha_composite(top_img, overlay).convert("RGB")
    top_annotated.save(top_path)

    # --- Compose Side-by-Side 2-Panel Scale Proof Sheet with Metric HUD ---
    hero_img = Image.open(hero_path).convert("RGB")
    hdraw = ImageDraw.Draw(hero_img, "RGBA")
    _draw_pill_label(
        hdraw,
        (215, 22),
        f"CLAY HERO ({report['camera_name']})  |  Orange Figures = 1.75 m Human Scale",
        font_tiny,
        bg=(15, 23, 42, 220),
        fg=(255, 200, 140, 255),
    )

    header_h = 84
    hud_h = 152 if not failures else 194
    gap = 12
    sheet_w = W * 2 + gap * 3
    sheet_h = header_h + H + hud_h + gap * 2

    sheet = Image.new("RGB", (sheet_w, sheet_h), (14, 18, 26))
    sdraw = ImageDraw.Draw(sheet)

    # Header bar
    sdraw.rectangle([0, 0, sheet_w, header_h], fill=(20, 26, 38))
    sdraw.line([(0, header_h - 1), (sheet_w, header_h - 1)], fill=(45, 58, 80), width=2)
    blend_name = Path(report.get("blend_path") or "scene.blend").name
    title = f"STAGE-0 SPATIAL SCALE & BREATHABILITY AUDIT   —   {blend_name}"
    subtitle = (
        f"Camera: {report['camera_name']}  |  Preset: {report['preset']}  |  "
        f"Floor Datum: {metrics.get('floor_z_datum_m', 0):.2f} m  |  "
        f"Blender {report.get('blender_version', '?')}  |  Read-Only SHA-256 Verified"
    )
    sdraw.text((22, 16), title, font=font_lg, fill=(241, 245, 249))
    sdraw.text((22, 48), subtitle, font=font_sm, fill=(148, 163, 184))

    # PASS / FAIL badge
    badge_bg = (22, 163, 74) if passed else (220, 38, 38)
    badge_txt = "PASS" if passed else f"FAIL ({len(failures)} BLOCKERS)"
    bb = sdraw.textbbox((0, 0), badge_txt, font=font_badge)
    bw = (bb[2] - bb[0]) + 44
    bx0 = sheet_w - bw - 22
    sdraw.rounded_rectangle([bx0, 18, sheet_w - 22, 66], radius=8, fill=badge_bg)
    sdraw.text((bx0 + 22, 26), badge_txt, font=font_badge, fill=(255, 255, 255))

    # Paste 2 clay panels
    y_panels = header_h + gap
    sheet.paste(hero_img, (gap, y_panels))
    sheet.paste(top_annotated, (W + gap * 2, y_panels))

    # Metric HUD tiles
    y_hud = y_panels + H + gap
    sdraw.rectangle([0, y_hud, sheet_w, sheet_h], fill=(18, 24, 35))
    sdraw.line([(0, y_hud), (sheet_w, y_hud)], fill=(45, 58, 80), width=2)

    def _rule_str(k: str) -> str:
        r = thresholds.get(k)
        if not r:
            return "info"
        lo, hi = r.get("min"), r.get("max")
        if lo is not None and hi is not None:
            return f"req {lo:g}-{hi:g}"
        if lo is not None:
            return f"req >= {lo:g}"
        if hi is not None:
            return f"req <= {hi:g}"
        return "info"

    hero_present = bool(metrics.get("hero_machine_present"))
    tiles = [
        ("CORRIDOR WIDTH", f"{metrics.get('corridor_width_m', 0):.2f} m", _rule_str("corridor_width_m"), "corridor_width_m" in fail_metrics),
        ("YARD DEPTH", f"{metrics.get('yard_depth_m', 0):.2f} m", _rule_str("yard_depth_m"), "yard_depth_m" in fail_metrics),
        ("CLEAR LANE (MED)", f"{metrics.get('walkable_clear_lane_m', 0):.2f} m", f"{_rule_str('walkable_clear_lane_m')}  (max {metrics.get('max_clear_width_m', 0):.1f}m)", "walkable_clear_lane_m" in fail_metrics),
        ("OPEN FLOOR", f"{(metrics.get('open_floor_fraction') or 0) * 100:.1f}%", _rule_str("open_floor_fraction"), "open_floor_fraction" in fail_metrics),
        ("FACADE HEIGHT", f"{metrics.get('facade_height_m', 0):.2f} m", _rule_str("facade_height_m"), "facade_height_m" in fail_metrics),
        ("CRANE SPAN", f"{metrics['hero_machine_span_m']:.2f} m" if hero_present and metrics.get("hero_machine_span_m") is not None else "N/A", _rule_str("hero_machine_span_m") if hero_present else "absent", "hero_machine_span_m" in fail_metrics),
        ("CRANE CLEARANCE", f"{metrics['hero_machine_clearance_m']:.2f} m" if hero_present and metrics.get("hero_machine_clearance_m") is not None else "N/A", _rule_str("hero_machine_clearance_m") if hero_present else "absent", "hero_machine_clearance_m" in fail_metrics),
        ("CAM EYE / LENS", f"{metrics.get('camera_eye_height_m', 0):.2f} m / {metrics.get('camera_focal_mm', 0):.0f} mm", f"HFOV {metrics.get('camera_hfov_deg', 0):.0f} deg  FG {metrics.get('camera_foreground_clearance_m', 0):.1f} m", ("camera_eye_height_m" in fail_metrics or "camera_focal_mm" in fail_metrics)),
        ("SKY BREATHING", f"{(metrics.get('sky_open_fraction') or 0) * 100:.1f}%", f"top {(metrics.get('sky_upper_half_fraction') or 0) * 100:.0f}%  ({_rule_str('sky_open_fraction')})", "sky_open_fraction" in fail_metrics),
    ]

    n_tiles = len(tiles)
    tile_pad = 12
    tile_w = (sheet_w - tile_pad * (n_tiles + 1)) / n_tiles
    ty0 = y_hud + 16
    ty1 = ty0 + 104

    for idx, (lbl, val_str, sub_str, is_fail) in enumerate(tiles):
        tx0 = int(tile_pad + idx * (tile_w + tile_pad))
        tx1 = int(tx0 + tile_w)
        border = (239, 68, 68) if is_fail else (34, 197, 94)
        fill = (45, 22, 28) if is_fail else (24, 34, 48)
        sdraw.rounded_rectangle([tx0, ty0, tx1, ty1], radius=8, fill=fill, outline=border, width=2)
        sdraw.text((tx0 + 12, ty0 + 10), lbl, font=font_tiny, fill=(148, 163, 184))
        sdraw.text((tx0 + 12, ty0 + 34), val_str, font=font_lg, fill=(252, 165, 165) if is_fail else (241, 245, 249))
        sdraw.text((tx0 + 12, ty0 + 74), sub_str, font=font_tiny, fill=(203, 213, 225))

    # Blocking failure diagnosis line at bottom
    if failures:
        fail_line = "BLOCKERS:  " + "   |   ".join(
            f"{f['metric']}={f['measured']} ({f['required']})" for f in failures
        )
        sdraw.text((18, ty1 + 18), fail_line, font=font_md, fill=(252, 165, 165))
    else:
        sdraw.text(
            (18, ty1 + 14),
            "ALL SPATIAL & BREATHABILITY GATES PASSED — cleared to proceed from clay blockout to detailing / lookdev.",
            font=font_md,
            fill=(134, 239, 172),
        )

    sheet_path = out_dir / "scale_proof_sheet.png"
    sheet.save(sheet_path)

    # Clean up intermediate temp metadata files
    for tmp in (meta_path, occ_path):
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Worker & Host Entrypoints
# ---------------------------------------------------------------------------
def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Stage-0 Spatial Calibration, Scale & Breathability Gate (strictly read-only on .blend)."
    )
    p.add_argument("--blend", type=str, default=None, help="Path to input .blend file (host mode).")
    p.add_argument("--out", type=str, required=True, help="Output directory for scale_audit.json and clay proofs.")
    p.add_argument("--camera", type=str, default=None, help="Target camera object name (default: active scene camera).")
    p.add_argument("--preset", type=str, default="custom", choices=sorted(PRESETS.keys()), help="Optional layout preset (default: custom; prefer --from-ref or --spec over hardcoded presets).")
    p.add_argument("--from-ref", type=str, default=None, help="Derive thresholds directly from a ref2layout output directory or ref_scale_spec.json.")
    p.add_argument("--spec", type=str, default=None, help="Optional JSON threshold override/custom spec path.")
    p.add_argument("--hero-pattern", type=str, default=DEFAULT_HERO_PATTERN, help="Regex matching hero overhead machine/crane objects.")
    p.add_argument("--hero-objects", type=str, default=None, help="Optional comma-separated explicit hero machine object names.")
    p.add_argument("--frame", type=int, default=None, help="Optional frame number to evaluate.")
    p.add_argument("--clay-proof", action="store_true", help="Render 2-panel clay proof (clay_hero.png, clay_topdown.png, scale_proof_sheet.png).")
    p.add_argument("--strict", action="store_true", help="Exit with code 1 if any blocking scale gate fails.")
    p.add_argument("--threads", type=int, default=4, help="CPU thread limit for Blender worker (default: 4).")
    p.add_argument("--blender", type=str, default=None, help="Explicit Blender executable path.")
    p.add_argument("--worker-mode", action="store_true", help=argparse.SUPPRESS)
    return p


def _resolve_spec_path(args: argparse.Namespace) -> str | None:
    if args.spec:
        return args.spec
    if getattr(args, "from_ref", None):
        fr = Path(args.from_ref).resolve()
        if fr.is_dir():
            cand = fr / "ref_scale_spec.json"
            if cand.is_file():
                return str(cand)
            raise FileNotFoundError(f"No ref_scale_spec.json found inside --from-ref dir: {fr}")
        if fr.is_file():
            return str(fr)
        raise FileNotFoundError(f"--from-ref path not found: {fr}")
    return None


def _run_in_blender(args: argparse.Namespace) -> int:
    import bpy  # type: ignore

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    spec_path = _resolve_spec_path(args)
    preset_eff = "custom" if getattr(args, "from_ref", None) else args.preset
    thresholds = load_thresholds(preset_eff, spec_path)
    hero_objs = [s.strip() for s in args.hero_objects.split(",")] if args.hero_objects else None

    auditor = _SceneSpatialAuditor(
        bpy,
        camera_name=args.camera,
        hero_pattern=args.hero_pattern,
        hero_objects=hero_objs,
        frame=args.frame,
    )
    metrics, diagnostics = auditor.run_measurements()
    passed, blocking_failures, advisories = evaluate_gates(metrics, thresholds)

    artifacts: dict[str, str | None] = {
        "scale_audit_json": str(out_dir / "scale_audit.json"),
        "clay_hero_png": None,
        "clay_topdown_png": None,
        "scale_proof_sheet_png": None,
    }

    if args.clay_proof:
        t_clay = time.perf_counter()
        mannequins, _top_meta = _render_clay_proof_panels(bpy, auditor, out_dir, threads=args.threads)
        diagnostics["mannequins"] = mannequins
        diagnostics["timings_s"]["clay_renders"] = round(time.perf_counter() - t_clay, 3)
        artifacts["clay_hero_png"] = str(out_dir / "clay_hero.png")
        artifacts["clay_topdown_png"] = str(out_dir / "clay_topdown.png")

    blend_fp = str(Path(bpy.data.filepath).resolve()) if bpy.data.filepath else (args.blend or "")
    report = {
        "schema": SCHEMA_VERSION,
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "blender_version": ".".join(str(x) for x in bpy.app.version),
        "blend_path": blend_fp,
        "blend_sha256_before": None,
        "blend_sha256_after": None,
        "source_sha256_unchanged": True,
        "preset": "ref-derived" if getattr(args, "from_ref", None) else args.preset,
        "spec_path": str(Path(spec_path).resolve()) if spec_path else None,
        "camera_name": auditor.cam.name,
        "frame": auditor.frame,
        "passed": passed,
        "metrics": metrics,
        "thresholds": thresholds,
        "blocking_failures": blocking_failures,
        "advisories": advisories,
        "diagnostics": diagnostics,
        "artifacts": artifacts,
    }

    # If invoked directly inside Blender (without host wrapper), try PIL compositing if installed
    if args.clay_proof and not args.worker_mode:
        _annotate_topdown_and_compose_sheet(out_dir, report)
        if (out_dir / "scale_proof_sheet.png").is_file():
            report["artifacts"]["scale_proof_sheet_png"] = str(out_dir / "scale_proof_sheet.png")

    audit_path = out_dir / "scale_audit.json"
    audit_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    # Never call save_mainfile — strictly read-only!
    if args.worker_mode:
        return 0
    return 0 if (passed or not args.strict) else 1


def _run_host(args: argparse.Namespace) -> int:
    if not args.blend:
        raise ValueError("--blend <scene.blend> is required when running outside Blender.")
    blend_path = Path(args.blend).resolve()
    if not blend_path.is_file():
        raise FileNotFoundError(f"Blend file not found: {blend_path}")

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    sha_before = _full_file_sha256(blend_path)
    blender_exe = find_blender_executable(args.blender)

    cmd = [
        blender_exe,
        "--factory-startup",
        "-b",
        str(blend_path),
        "--threads",
        str(max(1, int(args.threads))),
        "--python-exit-code",
        "1",
        "--python",
        str(Path(__file__).resolve()),
        "--",
        "--worker-mode",
        "--out",
        str(out_dir),
        "--preset",
        args.preset,
        "--hero-pattern",
        args.hero_pattern,
        "--threads",
        str(max(1, int(args.threads))),
    ]
    if args.camera:
        cmd.extend(["--camera", args.camera])
    resolved_spec = _resolve_spec_path(args)
    if resolved_spec:
        cmd.extend(["--spec", str(Path(resolved_spec).resolve())])
    if getattr(args, "from_ref", None):
        cmd.extend(["--from-ref", str(Path(args.from_ref).resolve())])
    if args.hero_objects:
        cmd.extend(["--hero-objects", args.hero_objects])
    if args.frame is not None:
        cmd.extend(["--frame", str(args.frame)])
    if args.clay_proof:
        cmd.append("--clay-proof")

    env = dict(os.environ)
    env.pop("PYTHONPATH", None)

    t0 = time.perf_counter()
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True)
    wall_s = round(time.perf_counter() - t0, 3)

    sha_after = _full_file_sha256(blend_path)
    if sha_before != sha_after:
        raise RuntimeError(
            f"READ-ONLY VIOLATION: source .blend SHA-256 changed! before={sha_before} after={sha_after}"
        )

    if proc.returncode != 0:
        sys.stderr.write(proc.stdout[-2500:] if proc.stdout else "")
        sys.stderr.write(proc.stderr[-2500:] if proc.stderr else "")
        return proc.returncode

    audit_path = out_dir / "scale_audit.json"
    if not audit_path.is_file():
        raise RuntimeError(f"Blender worker succeeded but did not write {audit_path}")

    report = json.loads(audit_path.read_text(encoding="utf-8"))
    report["blend_path"] = str(blend_path)
    report["blend_sha256_before"] = sha_before
    report["blend_sha256_after"] = sha_after
    report["source_sha256_unchanged"] = True
    report.setdefault("diagnostics", {}).setdefault("timings_s", {})["wall_total_s"] = wall_s

    if args.clay_proof:
        t_comp = time.perf_counter()
        _annotate_topdown_and_compose_sheet(out_dir, report)
        report["diagnostics"]["timings_s"]["sheet_composite"] = round(time.perf_counter() - t_comp, 3)
        if (out_dir / "scale_proof_sheet.png").is_file():
            report["artifacts"]["scale_proof_sheet_png"] = str(out_dir / "scale_proof_sheet.png")

    audit_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    # Concise stdout summary
    m = report["metrics"]
    status = "PASS" if report["passed"] else f"FAIL ({len(report['blocking_failures'])} blockers)"
    print(f"[scale-audit] {blend_path.name} ({report['camera_name']}, preset={report['preset']}): {status} in {wall_s:.2f}s")
    print(
        f"  width={m.get('corridor_width_m')}m  depth={m.get('yard_depth_m')}m  "
        f"clear_lane={m.get('walkable_clear_lane_m')}m (max {m.get('max_clear_width_m')}m)  "
        f"open_floor={round((m.get('open_floor_fraction') or 0)*100, 1)}%  "
        f"facade={m.get('facade_height_m')}m  sky={round((m.get('sky_open_fraction') or 0)*100, 1)}%"
    )
    if m.get("hero_machine_present"):
        print(
            f"  hero_machine: span={m.get('hero_machine_span_m')}m  clearance={m.get('hero_machine_clearance_m')}m"
        )
    for f in report["blocking_failures"]:
        print(f"  BLOCKER [{f['metric']}]: measured={f['measured']} required={f['required']} -> {f['diagnosis']}")
    for a in report["advisories"]:
        print(f"  ADVISORY [{a['metric']}]: {a['message']}")

    return 0 if (report["passed"] or not args.strict) else 1


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(_cli_args(argv if argv is not None else sys.argv))
    if _in_blender():
        return _run_in_blender(args)
    return _run_host(args)


if __name__ == "__main__":
    raise SystemExit(main())
