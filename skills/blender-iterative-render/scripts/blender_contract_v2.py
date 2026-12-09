"""Two-tier Blender anti-regression contract engine (blender-contract/v2).

Separates non-waivable user-stated hard rules (`hard_user_rules`, immune to
`--allowed-objects`, always blocking) from flexible agent defaults
(`soft_assumptions`, advisory only). Pure-Python + optional in-Blender
evaluators using only standard library + Blender's bundled numpy/mathutils.
"""
from __future__ import annotations

import csv
import fnmatch
import hashlib
import json
import math
from collections import deque
from pathlib import Path
from typing import Any


def full_file_sha256(path: Path | None) -> str:
    """Compute exact full-file SHA-256 for immutable source locking."""
    if not path or not path.is_file():
        return ""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _round(v: float, d: int = 6) -> float:
    if not math.isfinite(v):
        return float("nan")
    r = round(float(v), d)
    return 0.0 if r == 0.0 else r


def _axis_idx(axis: str) -> int:
    return {"X": 0, "Y": 1, "Z": 2}[str(axis).upper()]


def _eval_world_mesh(bpy_mod: Any, obj: Any, depsgraph: Any):
    import numpy as np  # type: ignore

    eo = obj.evaluated_get(depsgraph)
    me = eo.to_mesh()
    try:
        nv = len(me.vertices)
        if nv == 0:
            return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int32), np.zeros((0, 2), dtype=np.int32)
        co = np.empty(nv * 3, dtype=np.float32)
        me.vertices.foreach_get("co", co)
        co = co.reshape((nv, 3)).astype(np.float64)
        mat = np.asarray(eo.matrix_world, dtype=np.float64)
        w = co @ mat[:3, :3].T + mat[:3, 3]
        me.calc_loop_triangles()
        nt = len(me.loop_triangles)
        tris = np.empty(nt * 3, dtype=np.int32)
        if nt:
            me.loop_triangles.foreach_get("vertices", tris)
        tris = tris.reshape((nt, 3))
        ne = len(me.edges)
        edges = np.empty(ne * 2, dtype=np.int32)
        if ne:
            me.edges.foreach_get("vertices", edges)
        edges = edges.reshape((ne, 2))
        return w, tris, edges
    finally:
        eo.to_mesh_clear()


_VALID_ZONE_KEYS = frozenset({"axis", "vertex_group", "world_band", "axis_band", "ring_range", "spokes"})


def _select_zone_mask(w: Any, obj: Any, zone: dict[str, Any] | None):
    import numpy as np  # type: ignore

    n = len(w)
    if n == 0 or not zone:
        return np.ones(n, dtype=bool)
    unknown_keys = sorted(set(zone.keys()) - _VALID_ZONE_KEYS)
    if unknown_keys:
        raise ValueError(f"Unknown zone selector key(s): {unknown_keys}; valid keys: {sorted(_VALID_ZONE_KEYS)}")
    mask = np.ones(n, dtype=bool)
    vg_name = zone.get("vertex_group")
    if vg_name is not None:
        if not hasattr(obj, "vertex_groups") or vg_name not in obj.vertex_groups:
            raise ValueError(f"Zone vertex_group {vg_name!r} not found on object {obj.name!r}")
        if len(obj.data.vertices) != n:
            raise ValueError(f"Zone vertex_group {vg_name!r} on {obj.name!r}: evaluated vertex count ({n}) != base mesh ({len(obj.data.vertices)})")
        vg_idx = obj.vertex_groups[vg_name].index
        v_mask = np.zeros(n, dtype=bool)
        for v in obj.data.vertices:
            for g in v.groups:
                if g.group == vg_idx and g.weight > 0.25:
                    v_mask[v.index] = True
                    break
        mask &= v_mask
    if "world_band" in zone:
        ax = _axis_idx(zone.get("axis", "Y"))
        lo, hi = float(zone["world_band"][0]), float(zone["world_band"][1])
        mask &= (w[:, ax] >= lo) & (w[:, ax] <= hi)
    elif "axis_band" in zone:
        ax = _axis_idx(zone.get("axis", "Y"))
        vals = w[:, ax]
        vmin, vmax = float(vals.min()), float(vals.max())
        span = max(vmax - vmin, 1e-9)
        lo = vmin + float(zone["axis_band"][0]) * span
        hi = vmin + float(zone["axis_band"][1]) * span
        mask &= (vals >= lo) & (vals <= hi)
    if "ring_range" in zone:
        if "spokes" not in zone or int(zone["spokes"]) <= 0:
            raise ValueError("Zone 'ring_range' requires a positive integer 'spokes'")
        spokes = int(zone["spokes"])
        r0, r1 = int(zone["ring_range"][0]), int(zone["ring_range"][1])
        r_idx = np.arange(n) // spokes
        mask &= (r_idx >= r0) & (r_idx <= r1)
    return mask


def _min_edge_edge_distance(p0: Any, p1: Any, q0: Any, q1: Any) -> float:
    """Exact minimum 3D Euclidean distance between two sets of line segments (N,3) and (M,3)."""
    import numpy as np  # type: ignore

    if len(p0) == 0 or len(q0) == 0:
        return 1e9
    u = p1 - p0  # (N, 3)
    v = q1 - q0  # (M, 3)
    w = p0[:, None, :] - q0[None, :, :]  # (N, M, 3)
    a = np.einsum("ni,ni->n", u, u)[:, None]  # (N, 1)
    b = np.einsum("ni,mi->nm", u, v)          # (N, M)
    c = np.einsum("mi,mi->m", v, v)[None, :]  # (1, M)
    d = np.einsum("ni,nmi->nm", u, w)         # (N, M)
    e = np.einsum("mi,nmi->nm", v, w)         # (N, M)
    denom = a * c - b * b

    # Compute unconstrained closest parameters (s, t) clamped to [0, 1]^2
    s_num = b * e - c * d
    t_num = a * e - b * d
    parallel = denom < 1e-12
    safe_denom = np.where(parallel, 1.0, denom)
    s = np.where(parallel, 0.0, s_num / safe_denom)
    t = np.where(parallel, np.where(c > 1e-12, e / np.where(c > 1e-12, c, 1.0), 0.0), t_num / safe_denom)

    # Project out-of-range (s, t) onto all 4 boundary edges of [0, 1]^2 and pick minimum distance!
    s_c = np.clip(s, 0.0, 1.0)
    t_c = np.clip(t, 0.0, 1.0)
    # Also evaluate exact optimal projection along each clamped boundary (s=0, s=1, t=0, t=1)
    safe_c = np.where(c > 1e-12, c, 1.0)
    safe_a = np.where(a > 1e-12, a, 1.0)
    candidates = [
        (s_c, t_c),
        (np.zeros_like(s_c), np.clip(e / safe_c, 0.0, 1.0)),
        (np.ones_like(s_c), np.clip((b + e) / safe_c, 0.0, 1.0)),
        (np.clip(-d / safe_a, 0.0, 1.0), np.zeros_like(t_c)),
        (np.clip((b - d) / safe_a, 0.0, 1.0), np.ones_like(t_c)),
    ]
    best_sq = np.full(s_c.shape, np.inf, dtype=np.float64)
    for sc, tc in candidates:
        diff = w + sc[:, :, None] * u[:, None, :] - tc[:, :, None] * v[None, :, :]
        sq = np.einsum("nmi,nmi->nm", diff, diff)
        best_sq = np.minimum(best_sq, sq)
    return float(np.sqrt(max(0.0, float(best_sq.min()))))


# ---------------------------------------------------------------------------
# Pure-Math Metric Kernels (used both in-Blender & in pure-NumPy tests!)
# ---------------------------------------------------------------------------
def compute_axial_profile(w: Any, axis: str = "Y", n_bins: int = 64, world_band: list[float] | None = None, axis_band: list[float] | None = None) -> dict[str, Any]:
    """Compute longitudinal mean-radius profile r(s) and local inward-ridge extrema."""
    import numpy as np  # type: ignore

    ax = _axis_idx(axis)
    perp = [i for i in range(3) if i != ax]
    s = w[:, ax]
    if world_band is not None:
        lo, hi = float(world_band[0]), float(world_band[1])
    elif axis_band is not None:
        smin, smax = float(s.min()), float(s.max())
        lo = smin + float(axis_band[0]) * (smax - smin)
        hi = smin + float(axis_band[1]) * (smax - smin)
    else:
        lo, hi = float(s.min()), float(s.max())

    edges = np.linspace(lo, hi, n_bins + 1)
    centers = 0.5 * (edges[:-1] + edges[1:])
    prof = np.full(n_bins, np.nan, dtype=np.float64)
    for i in range(n_bins):
        m = (s >= edges[i]) & (s <= edges[i + 1])
        if np.count_nonzero(m) >= 4:
            pts = w[m][:, perp]
            c = pts.mean(axis=0)
            prof[i] = float(np.linalg.norm(pts - c, axis=1).mean())
    valid = np.isfinite(prof)
    if np.count_nonzero(valid) >= 2 and not np.all(valid):
        prof = np.interp(np.arange(n_bins), np.flatnonzero(valid), prof[valid])

    # Count inward ridges (local minima of radius r(s)) with non-trivial prominence
    ridges: list[dict[str, float]] = []
    if np.all(np.isfinite(prof)) and n_bins >= 5:
        for i in range(1, n_bins - 1):
            if prof[i] <= prof[i - 1] and prof[i] <= prof[i + 1] and (prof[i] < prof[i - 1] or prof[i] < prof[i + 1]):
                left_max = float(prof[max(0, i - 8) : i].max())
                right_max = float(prof[i + 1 : min(n_bins, i + 9)].max())
                prom = min(left_max, right_max) - float(prof[i])
                if prom > 0.015:
                    ridges.append({"axis_pos": _round(float(centers[i]), 4), "radius": _round(float(prof[i]), 4), "prominence": _round(prom, 4)})
    return {
        "axis": axis.upper(),
        "range": [_round(lo, 4), _round(hi, 4)],
        "radii": [_round(float(v), 5) for v in prof],
        "inward_ridges": ridges,
    }


def compute_cross_section_harmonics(
    pts: Any,
    axis: str = "Y",
    n_angle_bins: int = 72,
    phase_ref_rad: float = math.pi / 2.0,
    template_radii: list[float] | None = None,
) -> dict[str, Any]:
    """Compute polar contour harmonics h2..h12, phase error, template RMS/max, and axial-vs-radial energy."""
    import numpy as np  # type: ignore

    if len(pts) < 16:
        return {"error": "Too few points in cross-section zone"}
    ax = _axis_idx(axis)
    perp = [i for i in range(3) if i != ax]
    uv = pts[:, perp]
    ctr = uv.mean(axis=0)
    d = uv - ctr
    rad = np.linalg.norm(d, axis=1)
    ang = np.arctan2(d[:, 1], d[:, 0])

    # Uniform angle-binned polar contour r(theta)
    edges = np.linspace(-math.pi, math.pi, n_angle_bins + 1)
    theta_c = 0.5 * (edges[:-1] + edges[1:])
    r_bin = np.full(n_angle_bins, np.nan, dtype=np.float64)
    for b in range(n_angle_bins):
        m = (ang >= edges[b]) & (ang < edges[b + 1])
        if np.any(m):
            r_bin[b] = float(np.median(rad[m]))
    valid = np.isfinite(r_bin)
    if np.count_nonzero(valid) < max(8, n_angle_bins // 4):
        return {"error": "Insufficient angular coverage in zone"}
    if not np.all(valid):
        # Periodic linear interpolation
        idx_v = np.flatnonzero(valid)
        idx_ext = np.concatenate([idx_v - n_angle_bins, idx_v, idx_v + n_angle_bins])
        val_ext = np.concatenate([r_bin[idx_v], r_bin[idx_v], r_bin[idx_v]])
        r_bin = np.interp(np.arange(n_angle_bins), idx_ext, val_ext)

    r_mean = max(float(r_bin.mean()), 1e-9)
    q = r_bin / r_mean
    out: dict[str, Any] = {"r_mean": _round(r_mean, 5), "r_min": _round(float(r_bin.min()), 5), "r_max": _round(float(r_bin.max()), 5)}
    for k in (2, 3, 4, 6, 9, 12):
        ck = float(2.0 * np.mean((q - 1.0) * np.cos(k * (theta_c - phase_ref_rad))))
        sk = float(2.0 * np.mean((q - 1.0) * np.sin(k * (theta_c - phase_ref_rad))))
        out[f"h{k}"] = _round(math.hypot(ck, sk), 5)
        if k == 3:
            out["h3_cos"] = _round(ck, 5)
            ph_err_deg = abs(math.degrees(math.atan2(sk, ck))) / 3.0
            out["h3_phase_err_deg"] = _round(ph_err_deg, 3)

    if template_radii and len(template_radii) == n_angle_bins:
        tpl = np.asarray(template_radii, dtype=np.float64)
        tpl = tpl / max(float(tpl.mean()), 1e-9)
        diff = np.abs(q - tpl)
        out["template_rms_err"] = _round(float(np.sqrt(np.mean(diff * diff))), 5)
        out["template_max_err"] = _round(float(diff.max()), 5)

    # 2D (axial, angular) energy ratio: detects fake concentric washboard rings vs radial pleats
    s_vals = pts[:, ax]
    s_span = float(s_vals.max() - s_vals.min())
    if s_span > 1e-4 and len(pts) >= 128:
        n_s = 12
        s_edges = np.linspace(float(s_vals.min()), float(s_vals.max()), n_s + 1)
        grid = np.full((n_s, n_angle_bins), np.nan, dtype=np.float64)
        for si in range(n_s):
            ms = (s_vals >= s_edges[si]) & (s_vals <= s_edges[si + 1])
            if not np.any(ms):
                continue
            a_s = ang[ms]
            r_s = rad[ms]
            for b in range(n_angle_bins):
                mb = (a_s >= edges[b]) & (a_s < edges[b + 1])
                if np.any(mb):
                    grid[si, b] = float(np.median(r_s[mb]))
        if np.isfinite(grid).mean() > 0.7:
            # Fill sparse cells by row mean
            row_means = np.nanmean(grid, axis=1, keepdims=True)
            row_means = np.where(np.isfinite(row_means), row_means, r_mean)
            grid = np.where(np.isfinite(grid), grid, row_means)
            # Detrend linear slope along s so overall funnel taper isn't counted as concentric washboard
            t_idx = np.linspace(-1.0, 1.0, n_s)
            row_m = grid.mean(axis=1)
            poly = np.polyfit(t_idx, row_m, 1)
            detrended_axial = row_m - np.polyval(poly, t_idx)
            # Count distinct interior angular-mean peaks > 0.01 * r_mean
            lip_peaks = 0
            for si in range(1, n_s - 1):
                if detrended_axial[si] > detrended_axial[si - 1] and detrended_axial[si] > detrended_axial[si + 1]:
                    if detrended_axial[si] - min(detrended_axial[si - 1], detrended_axial[si + 1]) > 0.01 * r_mean:
                        lip_peaks += 1
            e_axial = float(np.var(detrended_axial))
            e_radial = float(np.mean(np.var(grid - row_m[:, None], axis=1)))
            out["axial_to_radial_energy_ratio"] = _round(e_axial / max(e_radial, 1e-9), 5)
            out["axial_mean_peak_count"] = lip_peaks
    return out


def compute_kinematics_metrics(
    series: Any,
    dead_vel_eps: float = 0.002,
    autocorr_min_lag: int = 15,
    autocorr_max_lag: int = 90,
) -> dict[str, Any]:
    """Audit 1D motion trajectory for robotic pauses, copy-paste periodicity, and stroke parity."""
    import numpy as np  # type: ignore

    y = np.asarray(series, dtype=np.float64)
    if len(y) < 6 or not np.all(np.isfinite(y)):
        return {"error": "Series too short or non-finite"}
    vel = np.diff(y)
    # Interior 2-frame dead pause check (excluding isolated 1-frame reversal zero crossings)
    two_frame_move = np.abs(y[2:] - y[:-2])
    dead_pause_frac = float(np.mean(two_frame_move < dead_vel_eps * 2.0))

    # Normalized velocity autocorrelation peak across [min_lag, max_lag]
    v0 = vel - vel.mean()
    denom = float(np.dot(v0, v0))
    max_ac = 0.0
    max_ac_lag = 0
    if denom > 1e-12:
        hi_lag = min(autocorr_max_lag, len(v0) - 4)
        for lag in range(max(1, autocorr_min_lag), max(1, hi_lag) + 1):
            a = v0[:-lag]
            b = v0[lag:]
            norm = math.sqrt(float(np.dot(a, a)) * float(np.dot(b, b)))
            if norm > 1e-12:
                ac = float(np.dot(a, b) / norm)
                if ac > max_ac:
                    max_ac = ac
                    max_ac_lag = lag

    # Stroke reversals (local extrema separated by >= 0.015 excursion)
    pos_strokes: list[float] = []
    neg_strokes: list[float] = []
    last_ext = float(y[0])
    direction = 0
    for val in y[1:]:
        dv = float(val) - last_ext
        if direction == 0:
            if abs(dv) >= 0.015:
                direction = 1 if dv > 0 else -1
                last_ext = float(val)
        elif direction > 0:
            if val >= last_ext:
                last_ext = float(val)
            elif last_ext - val >= 0.015:
                pos_strokes.append(last_ext - float(val))
                direction = -1
                last_ext = float(val)
        else:
            if val <= last_ext:
                last_ext = float(val)
            elif val - last_ext >= 0.015:
                neg_strokes.append(float(val) - last_ext)
                direction = 1
                last_ext = float(val)

    med_pos = float(np.median(pos_strokes)) if pos_strokes else 0.0
    med_neg = float(np.median(neg_strokes)) if neg_strokes else 0.0
    pull_push_ratio = (min(med_pos, med_neg) / max(med_pos, med_neg, 1e-9)) if (med_pos > 0 and med_neg > 0) else 0.0

    return {
        "frames": int(len(y)),
        "range": _round(float(y.max() - y.min()), 5),
        "dead_pause_frac": _round(dead_pause_frac, 5),
        "max_autocorr_peak": _round(max_ac, 5),
        "max_autocorr_lag": int(max_ac_lag),
        "pos_stroke_count": len(pos_strokes),
        "neg_stroke_count": len(neg_strokes),
        "pull_push_ratio": _round(pull_push_ratio, 5),
    }


def compute_island_distribution(w: Any, edges: Any, zones: list[dict[str, Any]] | None = None, axis: str = "Y") -> dict[str, Any]:
    """Compute connected-component island sizes (p90/p50, max/min) and optional multi-zone entropy."""
    import numpy as np  # type: ignore

    n = len(w)
    if n == 0:
        return {"error": "Empty mesh"}
    adj: list[list[int]] = [[] for _ in range(n)]
    for a, b in edges:
        ai, bi = int(a), int(b)
        adj[ai].append(bi)
        adj[bi].append(ai)
    seen = bytearray(n)
    diams: list[float] = []
    centroids: list[Any] = []
    for i in range(n):
        if seen[i]:
            continue
        q = deque([i])
        seen[i] = 1
        comp = []
        while q:
            u = q.popleft()
            comp.append(u)
            for nxt in adj[u]:
                if not seen[nxt]:
                    seen[nxt] = 1
                    q.append(nxt)
        if len(comp) < 4:
            continue
        pts = w[comp]
        diag = float(np.linalg.norm(pts.max(axis=0) - pts.min(axis=0)))
        if diag > 1e-5:
            diams.append(diag)
            centroids.append(pts.mean(axis=0))
    if not diams:
        return {"error": "No valid mesh islands found"}
    arr = np.asarray(diams, dtype=np.float64)
    p50 = float(np.percentile(arr, 50))
    p90 = float(np.percentile(arr, 90))
    p95 = float(np.percentile(arr, 95))
    out: dict[str, Any] = {
        "island_count": len(diams),
        "min_diam": _round(float(arr.min()), 5),
        "p50_diam": _round(p50, 5),
        "p90_diam": _round(p90, 5),
        "max_diam": _round(float(arr.max()), 5),
        "p90_to_p50_ratio": _round(p90 / max(p50, 1e-9), 4),
        "p95_to_p50_ratio": _round(p95 / max(p50, 1e-9), 4),
        "max_to_min_ratio": _round(float(arr.max()) / max(float(arr.min()), 1e-9), 4),
    }
    if zones and centroids:
        ax = _axis_idx(axis)
        ctrs = np.asarray(centroids, dtype=np.float64)
        counts = []
        for z in zones:
            lo, hi = float(z["world_band"][0]), float(z["world_band"][1])
            counts.append(int(np.count_nonzero((ctrs[:, ax] >= lo) & (ctrs[:, ax] <= hi))))
        total = sum(counts)
        if total > 0 and len(counts) > 1:
            probs = [c / total for c in counts if c > 0]
            ent = -sum(p * math.log(p) for p in probs)
            out["zone_counts"] = counts
            out["normalized_zone_entropy"] = _round(ent / math.log(len(counts)), 4)
        else:
            out["zone_counts"] = counts
            out["normalized_zone_entropy"] = 0.0
    return out


# ---------------------------------------------------------------------------
# In-Blender v2 Rule Evaluators
# ---------------------------------------------------------------------------
def _eval_v2_rule_in_blender(bpy_mod: Any, rule: dict[str, Any], orig_snap: dict[str, Any] | None = None) -> dict[str, Any]:
    import numpy as np  # type: ignore
    from bpy_extras.object_utils import world_to_camera_view  # type: ignore
    from mathutils import Vector  # type: ignore
    from mathutils.bvhtree import BVHTree  # type: ignore
    from mathutils.kdtree import KDTree  # type: ignore

    scene = bpy_mod.context.scene
    rtype = rule.get("type", "")
    try:
        if rtype == "visibility_presence":
            from blender_diagnostics import build_render_visibility_map, eval_active_world_verts, render_visible

            patterns = rule.get("objects", [])
            matched = [o for o in scene.objects if any(fnmatch.fnmatch(o.name, pat) for pat in patterns)]
            if not matched:
                return {"passed": False, "error": f"No objects matched patterns {patterns}"}
            min_verts = int(rule.get("min_verts", 1))
            frames = [int(f) for f in rule.get("require_in_frustum_frames", [int(scene.frame_current)])]

            if not frames:
                return {"passed": False, "error": "visibility_presence has empty frame list"}
            vl = bpy_mod.context.view_layer
            failures: list[str] = []
            details: list[dict[str, Any]] = []
            for f in frames:
                scene.frame_set(f)
                dg = bpy_mod.context.evaluated_depsgraph_get()
                cam = scene.camera
                vis_map = build_render_visibility_map(vl)
                frame_ok = False
                for o in matched:
                    if not render_visible(o, vl, vis_map, ray_type="camera"):
                        continue
                    vinfo = eval_active_world_verts(o, dg)
                    w = vinfo["active_verts"]
                    if len(w) < min_verts:
                        continue
                    in_frustum = 0
                    if cam is not None:
                        step = max(1, len(w) // 512)
                        for pt in w[::step]:
                            ndc = world_to_camera_view(scene, cam, Vector(pt))
                            if 0.0 <= ndc.x <= 1.0 and 0.0 <= ndc.y <= 1.0 and ndc.z > 0.0:
                                in_frustum += 1
                    else:
                        in_frustum = len(w)
                    details.append({"frame": f, "object": o.name, "active_verts": int(len(w)), "collapsed_verts": int(vinfo["collapsed_count"]), "in_frustum_samples": in_frustum})
                    if in_frustum > 0:
                        frame_ok = True
                if not frame_ok:
                    failures.append(f"f{f}: zero active render-visible in-frustum geometry across {patterns}")
            return {"passed": not failures, "reasons": failures, "details": details[:12]}

        if rtype == "profile_correlation":
            obj = scene.objects.get(rule["object"])
            if obj is None:
                return {"passed": False, "error": f"Object not found: {rule['object']}"}
            frames = [int(f) for f in rule.get("frames", [int(scene.frame_current)])]
            axis = rule.get("axis", "Y")
            wband = rule.get("world_band")
            aband = rule.get("axis_band")
            n_bins = int(rule.get("n_bins", 64))
            ref_radii = rule.get("reference_radii")
            if ref_radii is None and orig_snap:
                ref_radii = orig_snap.get("custom_profiles", {}).get(rule["id"], {}).get("radii")
            profs = []
            failures = []
            min_r = 1.0
            min_ridges = 999
            for f in frames:
                scene.frame_set(f)
                dg = bpy_mod.context.evaluated_depsgraph_get()
                w, _, _ = _eval_world_mesh(bpy_mod, obj, dg)
                p = compute_axial_profile(w, axis=axis, n_bins=n_bins, world_band=wband, axis_band=aband)
                profs.append({"frame": f, **p})
                min_ridges = min(min_ridges, len(p["inward_ridges"]))
                if ref_radii and len(ref_radii) == len(p["radii"]):
                    a = np.asarray(p["radii"], dtype=np.float64)
                    b = np.asarray(ref_radii, dtype=np.float64)
                    if np.std(a) > 1e-9 and np.std(b) > 1e-9:
                        corr = float(np.corrcoef(a, b)[0, 1])
                    else:
                        corr = 0.0
                    min_r = min(min_r, corr)
                    if "min_pearson_r_vs_orig" in rule and corr < float(rule["min_pearson_r_vs_orig"]):
                        failures.append(f"f{f}: pearson_r={corr:.4f} < {rule['min_pearson_r_vs_orig']}")
                elif "min_pearson_r_vs_orig" in rule:
                    failures.append(f"f{f}: missing reference_radii for orig correlation")
                if "min_inward_ridges" in rule and len(p["inward_ridges"]) < int(rule["min_inward_ridges"]):
                    failures.append(f"f{f}: inward_ridges={len(p['inward_ridges'])} < {rule['min_inward_ridges']}")
            return {"passed": not failures, "reasons": failures, "min_pearson_r": _round(min_r, 4), "min_inward_ridges": min_ridges, "profiles": profs[:3]}

        if rtype == "cross_section_harmonics":
            obj = scene.objects.get(rule["object"])
            if obj is None:
                return {"passed": False, "error": f"Object not found: {rule['object']}"}
            frames = [int(f) for f in rule.get("frames", [int(scene.frame_current)])]
            axis = rule.get("axis", "Y")
            zone = rule.get("zone")
            tpl = rule.get("template_radii")
            n_bins = int(rule.get("n_angle_bins", 72))
            failures = []
            samples = []
            for f in frames:
                scene.frame_set(f)
                dg = bpy_mod.context.evaluated_depsgraph_get()
                w, _, _ = _eval_world_mesh(bpy_mod, obj, dg)
                m = _select_zone_mask(w, obj, zone)
                res = compute_cross_section_harmonics(w[m], axis=axis, n_angle_bins=n_bins, template_radii=tpl)
                samples.append({"frame": f, **res})
                if "error" in res:
                    failures.append(f"f{f}: {res['error']}")
                    continue
                h_spec = rule.get("harmonics", {})
                for k, bound in h_spec.items():
                    if k.endswith("_min"):
                        key = k[:-4]
                        if res.get(key, -1e9) < float(bound):
                            failures.append(f"f{f}: {key}={res.get(key)} < {bound}")
                    elif k.endswith("_max"):
                        key = k[:-4]
                        if res.get(key, 1e9) > float(bound):
                            failures.append(f"f{f}: {key}={res.get(key)} > {bound}")
                if "max_template_rms_err" in rule and res.get("template_rms_err", 1e9) > float(rule["max_template_rms_err"]):
                    failures.append(f"f{f}: template_rms_err={res.get('template_rms_err')} > {rule['max_template_rms_err']}")
                if "max_template_max_err" in rule and res.get("template_max_err", 1e9) > float(rule["max_template_max_err"]):
                    failures.append(f"f{f}: template_max_err={res.get('template_max_err')} > {rule['max_template_max_err']}")
                if "max_axial_to_radial_energy_ratio" in rule and res.get("axial_to_radial_energy_ratio", 1e9) > float(rule["max_axial_to_radial_energy_ratio"]):
                    failures.append(f"f{f}: E_axial/E_radial={res.get('axial_to_radial_energy_ratio')} > {rule['max_axial_to_radial_energy_ratio']}")
                if "max_axial_mean_peaks" in rule and res.get("axial_mean_peak_count", 99) > int(rule["max_axial_mean_peaks"]):
                    failures.append(f"f{f}: axial_mean_peak_count={res.get('axial_mean_peak_count')} > {rule['max_axial_mean_peaks']}")
            return {"passed": not failures, "reasons": failures, "samples": samples[:6]}

        if rtype == "zone_drift":
            obj = scene.objects.get(rule["object"])
            if obj is None:
                return {"passed": False, "error": f"Object not found: {rule['object']}"}
            frames = [int(f) for f in rule.get("frames", [])]
            if len(frames) < 2:
                return {"passed": False, "error": "zone_drift requires >= 2 frames"}
            zone = rule.get("zone")
            ctrs = []
            for f in frames:
                scene.frame_set(f)
                dg = bpy_mod.context.evaluated_depsgraph_get()
                w, _, _ = _eval_world_mesh(bpy_mod, obj, dg)
                m = _select_zone_mask(w, obj, zone)
                if not np.any(m):
                    return {"passed": False, "error": f"Empty zone at f{f}"}
                ctrs.append(w[m].mean(axis=0))
            ctrs_arr = np.asarray(ctrs, dtype=np.float64)
            failures = []
            spec = rule.get("max_centroid_shift_axis")
            shift_val = 0.0
            if spec:
                ax = _axis_idx(spec["axis"])
                shift_val = float(ctrs_arr[:, ax].max() - ctrs_arr[:, ax].min())
                if shift_val > float(spec["max"]):
                    failures.append(f"axis {spec['axis']} shift {shift_val:.4f} > {spec['max']}")
            return {"passed": not failures, "reasons": failures, "max_axis_shift": _round(shift_val, 5)}

        if rtype == "kinematics":
            obj = scene.objects.get(rule["object"])
            if obj is None:
                return {"passed": False, "error": f"Object not found: {rule['object']}"}
            f0, f1 = int(rule["frame_range"][0]), int(rule["frame_range"][1])
            ax = _axis_idx(rule.get("axis", "Y"))
            vals = []
            for f in range(f0, f1 + 1):
                scene.frame_set(f)
                dg = bpy_mod.context.evaluated_depsgraph_get()
                eo = obj.evaluated_get(dg)
                vals.append(float(eo.matrix_world.translation[ax]))
            km = compute_kinematics_metrics(
                vals,
                dead_vel_eps=float(rule.get("dead_vel_eps", 0.002)),
                autocorr_min_lag=int(rule.get("max_autocorr_peak", {}).get("min_lag", 15)),
                autocorr_max_lag=int(rule.get("max_autocorr_peak", {}).get("max_lag", 90)),
            )
            failures = []
            if "error" in km:
                failures.append(km["error"])
            else:
                if "max_dead_pause_frac" in rule and km["dead_pause_frac"] > float(rule["max_dead_pause_frac"]):
                    failures.append(f"dead_pause_frac={km['dead_pause_frac']} > {rule['max_dead_pause_frac']}")
                if "max_autocorr_peak" in rule and km["max_autocorr_peak"] > float(rule["max_autocorr_peak"]["max"]):
                    failures.append(f"autocorr={km['max_autocorr_peak']} (lag {km['max_autocorr_lag']}) > {rule['max_autocorr_peak']['max']}")
                if "min_pull_push_ratio" in rule and km["pull_push_ratio"] < float(rule["min_pull_push_ratio"]):
                    failures.append(f"pull_push_ratio={km['pull_push_ratio']} < {rule['min_pull_push_ratio']}")
            return {"passed": not failures, "reasons": failures, **km}

        if rtype == "pairwise_clearance":
            from blender_diagnostics import WorldBVHProxy, aabb_disjoint, eval_world_aabb

            ob_a = scene.objects.get(rule["object_a"])
            ob_b = scene.objects.get(rule["object_b"])
            if ob_a is None or ob_b is None:
                return {"passed": False, "error": f"Missing objects: {rule.get('object_a')} / {rule.get('object_b')}"}
            mode = rule.get("mode", "no_intersection")
            if mode not in ("no_intersection", "exclusion_zone"):
                return {"passed": False, "error": f"Unknown pairwise_clearance mode: {mode!r}"}
            if "frames" in rule:
                frames = [int(f) for f in rule["frames"]]
            else:
                f0, f1 = int(rule.get("frame_range", [scene.frame_start, scene.frame_end])[0]), int(rule.get("frame_range", [scene.frame_start, scene.frame_end])[1])
                step = max(1, int(rule.get("step", 1)))
                frames = list(range(f0, f1 + 1, step))
            if not frames:
                return {"passed": False, "error": "pairwise_clearance has empty frame list"}
            failures = []
            worst_overlaps = 0
            min_dist = 1e9
            hit_frames = []
            max_ov_tris = int(rule.get("max_overlap_tris", 0))
            with WorldBVHProxy(bpy_mod, name_prefix="__ContractBVH__") as bvh_proxy:
                for f in frames:
                    scene.frame_set(f)
                    dg = bpy_mod.context.evaluated_depsgraph_get()
                    if mode == "no_intersection":
                        # Conservative evaluated world AABB pre-cull BEFORE touching mesh data
                        a_min, a_max = eval_world_aabb(ob_a, dg)
                        b_min, b_max = eval_world_aabb(ob_b, dg)
                        if aabb_disjoint(a_min, a_max, b_min, b_max):
                            continue
                        # C++ surface-primitive BVH overlap via exact topology-hashed proxy mesh.
                        # Note: checks surface intersection (use check_containment=true for closed-solid containment).
                        bvh_a = bvh_proxy.build(ob_a, dg, use_triangles=False)
                        bvh_b = bvh_proxy.build(ob_b, dg, use_triangles=False)
                        ov = len(bvh_a.overlap(bvh_b))
                        if ov > 0 and max_ov_tris > 0:
                            bvh_at = bvh_proxy.build(ob_a, dg, use_triangles=True)
                            bvh_bt = bvh_proxy.build(ob_b, dg, use_triangles=True)
                            ov = len(bvh_at.overlap(bvh_bt))
                        if ov > worst_overlaps:
                            worst_overlaps = ov
                        if ov > max_ov_tris:
                            hit_frames.append((f, ov))
                    elif mode == "exclusion_zone":
                        req_d = float(rule.get("min_distance", 0.05))
                        wa, ta, ea = _eval_world_mesh(bpy_mod, ob_a, dg)
                        wb, tb, eb = _eval_world_mesh(bpy_mod, ob_b, dg)
                        if len(wa) == 0 or len(wb) == 0:
                            failures.append(f"f{f}: empty evaluated mesh ({ob_a.name}={len(wa)}v, {ob_b.name}={len(wb)}v)")
                            continue
                        mb = _select_zone_mask(wb, ob_b, rule.get("zone_b"))
                        zone_pts = wb[mb]
                        if len(zone_pts) == 0:
                            failures.append(f"f{f}: exclusion zone selection on {ob_b.name!r} matched 0 vertices")
                            continue
                        z_min, z_max = zone_pts.min(axis=0), zone_pts.max(axis=0)
                        a_min, a_max = wa.min(axis=0), wa.max(axis=0)
                        if aabb_disjoint(a_min, a_max, z_min, z_max, pad=req_d):
                            gap_v = np.maximum(0.0, np.maximum(a_min - z_max, z_min - a_max))
                            min_dist = min(min_dist, float(np.linalg.norm(gap_v)))
                            continue
                        # Build surface BVHs for A and selected zone_b: check true surface overlap FIRST,
                        # then symmetric vertex-to-surface AND exact segment-to-segment edge clearance!
                        bvh_a = bvh_proxy.build(ob_a, dg, use_triangles=False) if len(ta) > 0 else None
                        if rule.get("zone_b") is None:
                            bvh_b = bvh_proxy.build(ob_b, dg, use_triangles=False) if len(tb) > 0 else None
                            zone_edges_b = eb
                        else:
                            z_tris = tb[mb[tb].any(axis=1)] if len(tb) > 0 else tb
                            bvh_b = BVHTree.FromPolygons(wb.tolist(), z_tris.tolist()) if len(z_tris) > 0 else None
                            zone_edges_b = eb[mb[eb].any(axis=1)] if len(eb) > 0 else eb
                        if bvh_a is not None and bvh_b is not None and bvh_a.overlap(bvh_b):
                            frame_min = 0.0
                        else:
                            frame_min = 1e9
                            if bvh_b is not None:
                                near_a = np.all((wa >= z_min - req_d) & (wa <= z_max + req_d), axis=1)
                                cand_a = wa[near_a] if np.any(near_a) else wa
                                for p in cand_a:
                                    hit_d = bvh_b.find_nearest(Vector(p))[3]
                                    if hit_d is not None and hit_d < frame_min:
                                        frame_min = hit_d
                            if bvh_a is not None:
                                near_b = np.all((zone_pts >= a_min - req_d) & (zone_pts <= a_max + req_d), axis=1)
                                cand_b = zone_pts[near_b] if np.any(near_b) else zone_pts
                                for p in cand_b:
                                    hit_d = bvh_a.find_nearest(Vector(p))[3]
                                    if hit_d is not None and hit_d < frame_min:
                                        frame_min = hit_d
                            # Exact edge-to-edge clearance inside overlap AABB (catches crossing non-intersecting strips!)
                            if frame_min >= req_d and len(ea) > 0 and len(zone_edges_b) > 0:
                                ov_lo = np.maximum(a_min, z_min) - req_d
                                ov_hi = np.minimum(a_max, z_max) + req_d
                                ea_p0, ea_p1 = wa[ea[:, 0]], wa[ea[:, 1]]
                                eb_q0, eb_q1 = wb[zone_edges_b[:, 0]], wb[zone_edges_b[:, 1]]
                                ea_lo, ea_hi = np.minimum(ea_p0, ea_p1), np.maximum(ea_p0, ea_p1)
                                eb_lo, eb_hi = np.minimum(eb_q0, eb_q1), np.maximum(eb_q0, eb_q1)
                                m_ea = np.all((ea_hi >= ov_lo) & (ea_lo <= ov_hi), axis=1)
                                m_eb = np.all((eb_hi >= ov_lo) & (eb_lo <= ov_hi), axis=1)
                                c_p0, c_p1 = ea_p0[m_ea], ea_p1[m_ea]
                                c_q0, c_q1 = eb_q0[m_eb], eb_q1[m_eb]
                                if len(c_p0) > 0 and len(c_q0) > 0:
                                    # Chunk large meshes to cap peak RAM while remaining exact
                                    chunk = 512
                                    for i0 in range(0, len(c_p0), chunk):
                                        for j0 in range(0, len(c_q0), chunk):
                                            ed_d = _min_edge_edge_distance(c_p0[i0 : i0 + chunk], c_p1[i0 : i0 + chunk], c_q0[j0 : j0 + chunk], c_q1[j0 : j0 + chunk])
                                            if ed_d < frame_min:
                                                frame_min = ed_d
                                                if frame_min < req_d:
                                                    break
                                        if frame_min < req_d:
                                            break
                            if bvh_a is None and bvh_b is None:
                                kd = KDTree(len(zone_pts))
                                for i, pt in enumerate(zone_pts):
                                    kd.insert(Vector(pt), i)
                                kd.balance()
                                frame_min = min(kd.find(Vector(p))[2] for p in wa)
                        min_dist = min(min_dist, float(frame_min))
                        if frame_min < req_d:
                            failures.append(f"f{f}: min_distance={frame_min:.4f} < {req_d}")
            if mode == "no_intersection" and hit_frames:
                failures.append(f"{len(hit_frames)} intersecting frame(s), worst={worst_overlaps} tris, sample={hit_frames[:8]}")
            if mode == "exclusion_zone" and min_dist >= 1e8 and not failures:
                failures.append("exclusion_zone evaluated 0 valid frames (min_distance unavailable)")
            return {
                "passed": not failures,
                "reasons": failures,
                "worst_overlap_tris": worst_overlaps,
                "intersecting_frame_count": len(hit_frames),
                "min_distance": _round(min_dist, 5) if min_dist < 1e8 else None,
            }

        if rtype == "island_distribution":
            obj = scene.objects.get(rule["object"])
            if obj is None:
                return {"passed": False, "error": f"Object not found: {rule['object']}"}
            scene.frame_set(int(rule.get("frame", scene.frame_current)))
            dg = bpy_mod.context.evaluated_depsgraph_get()
            w, _, edges = _eval_world_mesh(bpy_mod, obj, dg)
            res = compute_island_distribution(w, edges, zones=rule.get("zones"), axis=rule.get("axis", "Y"))
            failures = []
            if "error" in res:
                failures.append(res["error"])
            else:
                if "min_p90_to_p50_ratio" in rule and res["p90_to_p50_ratio"] < float(rule["min_p90_to_p50_ratio"]):
                    failures.append(f"p90/p50={res['p90_to_p50_ratio']} < {rule['min_p90_to_p50_ratio']}")
                if "min_p95_to_p50_ratio" in rule and res["p95_to_p50_ratio"] < float(rule["min_p95_to_p50_ratio"]):
                    failures.append(f"p95/p50={res['p95_to_p50_ratio']} < {rule['min_p95_to_p50_ratio']}")
                if "min_max_to_min_ratio" in rule and res["max_to_min_ratio"] < float(rule["min_max_to_min_ratio"]):
                    failures.append(f"max/min={res['max_to_min_ratio']} < {rule['min_max_to_min_ratio']}")
                if "min_normalized_zone_entropy" in rule and res.get("normalized_zone_entropy", 0.0) < float(rule["min_normalized_zone_entropy"]):
                    failures.append(f"entropy={res.get('normalized_zone_entropy')} < {rule['min_normalized_zone_entropy']}")
            return {"passed": not failures, "reasons": failures, **res}

        if rtype in ("color_id_coverage", "json_metric", "csv"):
            return evaluate_pure_python_rule(rule)

        return {"passed": False, "error": f"Unknown v2 rule type: {rtype!r}"}
    except Exception as exc:
        return {"passed": False, "error": repr(exc)}


def evaluate_pure_python_rule(rule: dict[str, Any], base_dir: Path | None = None) -> dict[str, Any]:
    """Evaluate file-based v2 rules (color_id_coverage, json_metric, csv) outside Blender."""
    rtype = rule.get("type", "")
    root = base_dir or Path.cwd()

    def _resolve(p: str) -> Path:
        pp = Path(p)
        return pp if pp.is_absolute() else (root / pp)

    try:
        if rtype == "color_id_coverage":
            audit_p = _resolve(rule["audit_json"])
            if not audit_p.is_file():
                return {"passed": False, "error": f"Missing color_id_audit.json: {audit_p}"}
            data = json.loads(audit_p.read_text(encoding="utf-8"))
            per_frame = data.get("frames", [])
            failures: list[str] = []
            for chk in rule.get("checks", []):
                grp = chk["group"]
                f0, f1 = chk.get("frame_range", [-10**9, 10**9])
                rows = [fr for fr in per_frame if f0 <= int(fr["frame"]) <= f1]
                if not rows:
                    failures.append(f"group {grp!r}: no audited frames in [{f0}, {f1}]")
                    continue
                pcts = [float(fr.get("groups", {}).get(grp, {}).get("pct", 0.0)) for fr in rows]
                pxs = [int(fr.get("groups", {}).get(grp, {}).get("pixels", 0)) for fr in rows]
                pcts_sorted = sorted(pcts)
                med = pcts_sorted[len(pcts_sorted) // 2]
                mx = max(pcts)
                mn_px = min(pxs)
                if "min_median_px_pct" in chk and med < float(chk["min_median_px_pct"]):
                    failures.append(f"group {grp!r}: median {med:.4f}% < {chk['min_median_px_pct']}%")
                if "min_max_px_pct" in chk and mx < float(chk["min_max_px_pct"]):
                    failures.append(f"group {grp!r}: max {mx:.4f}% < {chk['min_max_px_pct']}%")
                if "min_pixels" in chk and mn_px < int(chk["min_pixels"]):
                    failures.append(f"group {grp!r}: min_pixels {mn_px} < {chk['min_pixels']}")
                if "max_max_px_pct" in chk and mx > float(chk["max_max_px_pct"]):
                    failures.append(f"group {grp!r}: max {mx:.4f}% > {chk['max_max_px_pct']}%")
            return {"passed": not failures, "reasons": failures}

        if rtype == "json_metric":
            jp = _resolve(rule["path"])
            if not jp.is_file():
                return {"passed": False, "error": f"JSON not found: {jp}"}
            obj: Any = json.loads(jp.read_text(encoding="utf-8"))
            for part in str(rule["key"]).split("."):
                if isinstance(obj, dict) and part in obj:
                    obj = obj[part]
                else:
                    return {"passed": False, "error": f"Key {rule['key']!r} not found in {jp}"}
            # Support string/bool provenance checks (eq, ne, in) as well as numeric min/max/eq!
            if isinstance(obj, (str, bool)) or isinstance(rule.get("eq"), (str, bool)) or "eq_str" in rule or "in" in rule:
                reasons: list[str] = []
                if "eq_str" in rule and str(obj) != str(rule["eq_str"]):
                    reasons.append(f"{obj!r} != {rule['eq_str']!r}")
                if "eq" in rule and obj != rule["eq"]:
                    reasons.append(f"{obj!r} != {rule['eq']!r}")
                if "ne" in rule and obj == rule["ne"]:
                    reasons.append(f"{obj!r} == forbidden {rule['ne']!r}")
                if "in" in rule and obj not in rule["in"]:
                    reasons.append(f"{obj!r} not in {rule['in']!r}")
                return {"passed": not reasons, "value": obj, "reasons": reasons}
            val = float(obj)
            if not math.isfinite(val):
                return {"passed": False, "error": f"Non-finite value for {rule['key']!r}"}
            reasons = []
            if "min" in rule and val < float(rule["min"]):
                reasons.append(f"{val} < min {rule['min']}")
            if "max" in rule and val > float(rule["max"]):
                reasons.append(f"{val} > max {rule['max']}")
            if "eq" in rule and abs(val - float(rule["eq"])) > float(rule.get("tol", 1e-6)):
                reasons.append(f"|{val} - {rule['eq']}| > tol {rule.get('tol', 1e-6)}")
            return {"passed": not reasons, "value": _round(val, 6), "reasons": reasons}

        if rtype == "csv":
            cp = _resolve(rule["path"])
            if not cp.is_file():
                return {"passed": False, "error": f"CSV not found: {cp}"}
            col = rule["column"]
            agg = rule.get("agg", "max")
            fmin, fmax = rule.get("frame_min"), rule.get("frame_max")
            vals: list[float] = []
            with cp.open("r", encoding="utf-8", newline="") as fh:
                for row in csv.DictReader(fh):
                    if fmin is not None or fmax is not None:
                        fr = int(float(row.get("frame", 0)))
                        if fmin is not None and fr < int(fmin):
                            continue
                        if fmax is not None and fr > int(fmax):
                            continue
                    raw = row.get(col)
                    if raw not in (None, ""):
                        v = float(raw)
                        if not math.isfinite(v):
                            return {"passed": False, "error": f"Non-finite value in {col!r}"}
                        vals.append(v)
            if not vals:
                return {"passed": False, "error": f"No values for column {col!r}"}
            val = min(vals) if agg == "min" else (sum(vals) / len(vals) if agg == "mean" else (vals[-1] if agg == "last" else max(vals)))
            reasons = []
            if "min" in rule and val < float(rule["min"]):
                reasons.append(f"{val} < min {rule['min']}")
            if "max" in rule and val > float(rule["max"]):
                reasons.append(f"{val} > max {rule['max']}")
            if "eq" in rule and abs(val - float(rule["eq"])) > float(rule.get("tol", 1e-6)):
                reasons.append(f"|{val} - {rule['eq']}| > tol {rule.get('tol', 1e-6)}")
            return {"passed": not reasons, "value": _round(val, 6), "reasons": reasons}

        return {"passed": False, "error": f"Rule type {rtype!r} requires Blender evaluation"}
    except Exception as exc:
        return {"passed": False, "error": repr(exc)}


def rule_spec_hash(rule: dict[str, Any]) -> str:
    """Stable hash of a contract rule's thresholds/parameters so cached results invalidate whenever a rule changes."""
    return hashlib.sha1(json.dumps(rule, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:12]


def evaluate_v2_contract_in_blender(
    bpy_mod: Any,
    contract: dict[str, Any],
    orig_snap: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate all `hard_user_rules` and `soft_assumptions` inside Blender."""
    out: dict[str, Any] = {"hard_user_rules": {}, "soft_assumptions": {}}
    for tier in ("hard_user_rules", "soft_assumptions"):
        for rule in contract.get(tier, []):
            rid = rule.get("id") or rule.get("name")
            if not rid:
                continue
            # Defer pure-Python sidecar rules (color_id_coverage, json_metric, csv) to Phase 3 diff-audit
            # so they read freshly generated audit/color-id JSONs from Phases 1-2!
            if rule.get("type") in ("color_id_coverage", "json_metric", "csv"):
                continue
            res = _eval_v2_rule_in_blender(bpy_mod, rule, orig_snap=orig_snap)
            res["_rule_hash"] = rule_spec_hash(rule)
            out[tier][rid] = res
    return out
