"""Blender 5.3 headless living-world motion injector & frame renderer.

Invoked by motion_shot.py via:
  blender --factory-startup --disable-autoexec -b --threads <N> --python-exit-code 1 \
      <in.blend> -P motion_inject_blender.py -- <job.json>

Never modifies <in.blend>. Optionally saves a staged copy to a distinct path.
"""
from __future__ import annotations

import fnmatch
import json
import math
import os
import sys
import time
from pathlib import Path
from typing import Any

import bpy
from mathutils import Euler, Matrix, Quaternion, Vector


def _parse_job_path(argv: list[str]) -> Path:
    if "--" not in argv:
        raise SystemExit("Expected '-- <job.json>' arguments after -P motion_inject_blender.py")
    tail = argv[argv.index("--") + 1 :]
    if not tail:
        raise SystemExit("Missing <job.json> path after '--'")
    return Path(tail[0]).resolve()


def _iter_action_fcurves(action: Any):
    """Yield F-Curves across both Blender 5.x layered/slotted actions and 4.x legacy actions."""
    if action is None:
        return
    if hasattr(action, "fcurves"):
        yield from action.fcurves
        return
    for layer in getattr(action, "layers", ()):
        for strip in getattr(layer, "strips", ()):
            for cb in getattr(strip, "channelbags", ()):
                yield from getattr(cb, "fcurves", ())


def _set_fcurve_interpolation(anim_data: Any, interp: str = "BEZIER", handle_type: str = "AUTO_CLAMPED") -> None:
    if anim_data is None or anim_data.action is None:
        return
    for fc in _iter_action_fcurves(anim_data.action):
        for kp in fc.keyframe_points:
            kp.interpolation = interp
            if interp == "BEZIER":
                kp.handle_left_type = handle_type
                kp.handle_right_type = handle_type
        fc.update()


def _match_datablocks(collection: Any, patterns: list[str]) -> list[Any]:
    """Match Blender objects/materials by exact name or fnmatch glob, preserving order without duplicates."""
    matched: list[Any] = []
    seen: set[str] = set()
    all_items = list(collection)
    for raw_pat in patterns:
        pat = raw_pat.strip()
        if not pat:
            continue
        exact = collection.get(pat)
        if exact is not None:
            if exact.name not in seen:
                seen.add(exact.name)
                matched.append(exact)
            continue
        pat_low = pat.lower()
        for item in all_items:
            if item.name in seen:
                continue
            if fnmatch.fnmatchcase(item.name, pat) or fnmatch.fnmatchcase(item.name.lower(), pat_low):
                seen.add(item.name)
                matched.append(item)
    return matched


def _sample_motion_curve(motion_data: dict[str, Any], time_s: float) -> tuple[float, float, float, float, float]:
    """Smoothly interpolate (yaw_deg, pitch_deg, roll_deg, tx, ty) at time_s with mirror-wrapping if needed."""
    frames = motion_data.get("frames", [])
    if not frames:
        return 0.0, 0.0, 0.0, 0.0, 0.0
    n = len(frames)
    if n == 1:
        f0 = frames[0]
        return float(f0["yaw_deg"]), float(f0["pitch_deg"]), float(f0["roll_deg"]), float(f0["tx"]), float(f0["ty"])

    src_fps = float(motion_data.get("fps", 24.0))
    idx_f = time_s * src_fps
    max_i = float(n - 1)
    # Mirror-fold outside [0, max_i] so negative pre-roll or longer shots stay C0 continuous with zero jump.
    period = 2.0 * max_i
    folded = idx_f % period
    if folded > max_i:
        folded = period - folded

    i0 = int(math.floor(folded))
    i1 = min(n - 1, i0 + 1)
    alpha = folded - i0
    a, b = frames[i0], frames[i1]
    return (
        float(a["yaw_deg"]) * (1.0 - alpha) + float(b["yaw_deg"]) * alpha,
        float(a["pitch_deg"]) * (1.0 - alpha) + float(b["pitch_deg"]) * alpha,
        float(a["roll_deg"]) * (1.0 - alpha) + float(b["roll_deg"]) * alpha,
        float(a["tx"]) * (1.0 - alpha) + float(b["tx"]) * alpha,
        float(a["ty"]) * (1.0 - alpha) + float(b["ty"]) * alpha,
    )


def _camera_delta_matrix(yaw_deg: float, pitch_deg: float, roll_deg: float) -> Matrix:
    """Build local-space Blender camera rotation delta (camera looks down -Z, +X right, +Y up).

    Convention from video_motion_extract.py:
      +yaw_deg   = pan right  -> -Y local rotation
      +pitch_deg = tilt up    -> +X local rotation
      +roll_deg  = roll CW    -> -Z local rotation
    """
    rx = Matrix.Rotation(math.radians(pitch_deg), 3, "X")
    ry = Matrix.Rotation(-math.radians(yaw_deg), 3, "Y")
    rz = Matrix.Rotation(-math.radians(roll_deg), 3, "Z")
    return ry @ rx @ rz


def _compute_max_edge_shift_pct(
    scene: bpy.types.Scene,
    cam_obj: bpy.types.Object,
    samples_deg: list[tuple[float, float, float]],
) -> float:
    """Compute exact max corner NDC shift % across all frames using Blender's camera frustum."""
    corners = [Vector(c) for c in cam_obj.data.view_frame(scene=scene)]
    uv_base = [(c.x / max(1e-6, -c.z), c.y / max(1e-6, -c.z)) for c in corners]
    half_x = max(abs(u) for u, _ in uv_base) or 1.0
    half_y = max(abs(v) for _, v in uv_base) or 1.0

    max_shift = 0.0
    for yaw_d, pitch_d, roll_d in samples_deg:
        r_inv = _camera_delta_matrix(yaw_d, pitch_d, roll_d).transposed()
        for c, (u0, v0) in zip(corners, uv_base):
            c2 = r_inv @ c
            z2 = max(1e-6, -c2.z)
            du_pct = abs(c2.x / z2 - u0) / (2.0 * half_x) * 100.0
            dv_pct = abs(c2.y / z2 - v0) / (2.0 * half_y) * 100.0
            if du_pct > max_shift:
                max_shift = du_pct
            if dv_pct > max_shift:
                max_shift = dv_pct
    return float(max_shift)


def _inject_handheld_camera(
    scene: bpy.types.Scene,
    cam_obj: bpy.types.Object,
    motion_data: dict[str, Any] | None,
    *,
    frame_offset: int,
    num_frames: int,
    fps: float,
    handheld_scale: float,
    max_edge_shift_pct: float,
) -> dict[str, Any]:
    """Apply additive handheld rotation + subtle body-sway translation as clean Blender F-Curves."""
    if motion_data is None or handheld_scale <= 0.0:
        return {
            "enabled": False,
            "camera": cam_obj.name,
            "handheld_scale": float(handheld_scale),
            "max_screen_edge_shift_pct": 0.0,
        }

    # If the camera has tracking constraints that would override rotation keyframes,
    # bake its Frame-1 world pose in memory and mute the conflicting constraints.
    scene.frame_set(1)
    bpy.context.view_layer.update()
    muted_constraints: list[str] = []
    for con in cam_obj.constraints:
        if not con.mute and con.type in ("TRACK_TO", "DAMPED_TRACK", "LOCKED_TRACK", "COPY_ROTATION", "COPY_TRANSFORMS"):
            world_mat = cam_obj.matrix_world.copy()
            con.mute = True
            muted_constraints.append(con.name)
            cam_obj.matrix_world = world_mat
    if muted_constraints:
        bpy.context.view_layer.update()

    # Clear existing animation on camera in this staged in-memory copy so curves stay clean.
    if cam_obj.animation_data is not None:
        cam_obj.animation_data_clear()

    base_loc = cam_obj.location.copy()
    rot_mode = cam_obj.rotation_mode
    if rot_mode == "QUATERNION":
        base_rot_mat = cam_obj.rotation_quaternion.to_matrix()
    elif rot_mode == "AXIS_ANGLE":
        aa = cam_obj.rotation_axis_angle
        base_rot_mat = Quaternion(Vector((aa[1], aa[2], aa[3])), aa[0]).to_matrix()
    else:
        base_rot_mat = cam_obj.rotation_euler.to_matrix()

    # Sample curve across [frame_offset, frame_offset + num_frames + 1] (1-frame motion-blur padding on both ends).
    f_start = frame_offset + 1
    f_end = frame_offset + num_frames
    pad_frames = list(range(f_start - 1, f_end + 2))

    # Anchor at Frame 1 (t=0) so Frame 1 matches base hero framing identically.
    y0, p0, r0, tx0, ty0 = _sample_motion_curve(motion_data, 0.0)
    raw_samples: list[tuple[int, float, float, float, float, float]] = []
    for fr in pad_frames:
        t_s = (fr - f_start) / float(fps)
        y, p, r, tx, ty = _sample_motion_curve(motion_data, t_s)
        raw_samples.append(
            (
                fr,
                (y - y0) * handheld_scale,
                (p - p0) * handheld_scale,
                (r - r0) * handheld_scale,
                (tx - tx0) * handheld_scale,
                (ty - ty0) * handheld_scale,
            )
        )

    active_deg = [(y, p, r) for fr, y, p, r, _, _ in raw_samples if f_start <= fr <= f_end]
    raw_shift_pct = _compute_max_edge_shift_pct(scene, cam_obj, active_deg)
    safety_scale = 1.0
    if max_edge_shift_pct > 0.0 and raw_shift_pct > max_edge_shift_pct:
        safety_scale = max_edge_shift_pct / raw_shift_pct

    # Subtle physical operator translation sway (0.25 m per normalized unit at scale 1.0 -> few mm to ~2 cm).
    trans_gain_m = 0.25
    prev_euler = cam_obj.rotation_euler.copy() if rot_mode not in ("QUATERNION", "AXIS_ANGLE") else None
    prev_quat = cam_obj.rotation_quaternion.copy() if rot_mode == "QUATERNION" else None

    final_deg: list[tuple[float, float, float]] = []
    for fr, y, p, r, tx, ty in raw_samples:
        ys, ps, rs = y * safety_scale, p * safety_scale, r * safety_scale
        txs, tys = tx * safety_scale * trans_gain_m, ty * safety_scale * trans_gain_m
        if f_start <= fr <= f_end:
            final_deg.append((ys, ps, rs))

        r_delta = _camera_delta_matrix(ys, ps, rs)
        r_new = base_rot_mat @ r_delta
        loc_new = base_loc + (base_rot_mat @ Vector((txs, tys, 0.0)))

        cam_obj.location = loc_new
        cam_obj.keyframe_insert(data_path="location", frame=fr)

        if rot_mode == "QUATERNION":
            q = r_new.to_quaternion()
            if prev_quat is not None and q.dot(prev_quat) < 0.0:
                q.negate()
            prev_quat = q.copy()
            cam_obj.rotation_quaternion = q
            cam_obj.keyframe_insert(data_path="rotation_quaternion", frame=fr)
        elif rot_mode == "AXIS_ANGLE":
            q = r_new.to_quaternion()
            axis, angle = q.to_axis_angle()
            cam_obj.rotation_axis_angle = (angle, axis.x, axis.y, axis.z)
            cam_obj.keyframe_insert(data_path="rotation_axis_angle", frame=fr)
        else:
            eul = r_new.to_euler(rot_mode, prev_euler)
            prev_euler = eul.copy()
            cam_obj.rotation_euler = eul
            cam_obj.keyframe_insert(data_path="rotation_euler", frame=fr)

    _set_fcurve_interpolation(cam_obj.animation_data, "BEZIER", "AUTO_CLAMPED")
    final_shift_pct = _compute_max_edge_shift_pct(scene, cam_obj, final_deg)

    return {
        "enabled": True,
        "camera": cam_obj.name,
        "rotation_mode": rot_mode,
        "handheld_scale": float(handheld_scale),
        "safety_scale_applied": round(float(safety_scale), 5),
        "raw_max_screen_edge_shift_pct": round(raw_shift_pct, 4),
        "max_screen_edge_shift_pct": round(final_shift_pct, 4),
        "max_yaw_deg": round(max((abs(v[0]) for v in final_deg), default=0.0), 5),
        "max_pitch_deg": round(max((abs(v[1]) for v in final_deg), default=0.0), 5),
        "max_roll_deg": round(max((abs(v[2]) for v in final_deg), default=0.0), 5),
        "muted_constraints": muted_constraints,
    }


def _curve_world_points(obj: bpy.types.Object) -> list[Vector]:
    """Return world-space control points for a Blender CURVE object."""
    mw = obj.matrix_world
    pts: list[Vector] = []
    data = getattr(obj, "data", None)
    if data is None or not hasattr(data, "splines"):
        return pts
    for sp in data.splines:
        if sp.type == "BEZIER":
            pts.extend(mw @ bp.co for bp in sp.bezier_points)
        else:
            pts.extend(mw @ Vector((p.co[0], p.co[1], p.co[2])) for p in sp.points)
    return pts


def _top_pivot_and_length(obj: bpy.types.Object) -> tuple[Vector, float]:
    """Compute physical top attachment pivot in world space and vertical pendulum length (meters)."""
    mw = obj.matrix_world
    world_pts: list[Vector] = []
    if obj.type == "MESH" and obj.data is not None and len(obj.data.vertices) > 0:
        world_pts = [mw @ v.co for v in obj.data.vertices]
    elif obj.type == "CURVE":
        world_pts = _curve_world_points(obj)
    elif hasattr(obj, "bound_box") and obj.bound_box:
        world_pts = [mw @ Vector(c) for c in obj.bound_box]

    if not world_pts:
        return mw.translation.copy(), 1.2

    zs = [p.z for p in world_pts]
    z_min, z_max = min(zs), max(zs)
    height = max(0.05, z_max - z_min)
    # Average X/Y of vertices near the top attachment point (top 6% of height).
    top_band = [p for p in world_pts if p.z >= z_max - 0.06 * height]
    if not top_band:
        top_band = world_pts
    px = sum(p.x for p in top_band) / len(top_band)
    py = sum(p.y for p in top_band) / len(top_band)
    return Vector((px, py, z_max)), float(height)


def _principal_xy_axis(world_pts: list[Vector]) -> Vector:
    """Return unit XY direction of maximum horizontal spread via 2x2 covariance eigenvector."""
    n = len(world_pts)
    if n < 2:
        return Vector((1.0, 0.0, 0.0))
    mx = sum(p.x for p in world_pts) / n
    my = sum(p.y for p in world_pts) / n
    cxx = sum((p.x - mx) ** 2 for p in world_pts)
    cyy = sum((p.y - my) ** 2 for p in world_pts)
    cxy = sum((p.x - mx) * (p.y - my) for p in world_pts)
    if cxx + cyy < 1e-12:
        return Vector((1.0, 0.0, 0.0))
    angle = 0.5 * math.atan2(2.0 * cxy, cxx - cyy)
    return Vector((math.cos(angle), math.sin(angle), 0.0)).normalized()


def _is_double_ended_cable(obj: bpy.types.Object) -> bool:
    """Detect hanging double-ended catenary cables/ropes (CURVE or MESH) whose middle sags below both ends."""
    if obj.type not in ("CURVE", "MESH") or obj.data is None:
        return False

    mw = obj.matrix_world
    if obj.type == "CURVE":
        splines = list(obj.data.splines)
        if len(splines) == 1 and not splines[0].use_cyclic_u:
            sp = splines[0]
            raw_pts = (
                [mw @ bp.co for bp in sp.bezier_points]
                if sp.type == "BEZIER"
                else [mw @ Vector((p.co[0], p.co[1], p.co[2])) for p in sp.points]
            )
            if len(raw_pts) >= 3:
                a_w, b_w = raw_pts[0], raw_pts[-1]
                span_xy = math.hypot(b_w.x - a_w.x, b_w.y - a_w.y)
                mid_z = min(p.z for p in raw_pts[1:-1])
                sag = min(a_w.z, b_w.z) - mid_z
                if span_xy >= 0.35 and sag >= max(0.06, 0.10 * span_xy):
                    return True
        return False

    # MESH heuristic: horizontal span significantly exceeds cross-section, and both ends sit higher than middle sag.
    verts = obj.data.vertices
    if len(verts) < 6:
        return False
    world_pts = [mw @ v.co for v in verts]
    axis_xy = _principal_xy_axis(world_pts)
    projs = [p.x * axis_xy.x + p.y * axis_xy.y for p in world_pts]
    p_min, p_max = min(projs), max(projs)
    span_xy = p_max - p_min
    if span_xy < 0.45:
        return False
    zs = [p.z for p in world_pts]
    height = max(0.05, max(zs) - min(zs))
    if span_xy / height < 0.65:
        return False

    end_a_zs = [p.z for p, s in zip(world_pts, projs) if s <= p_min + 0.08 * span_xy]
    end_b_zs = [p.z for p, s in zip(world_pts, projs) if s >= p_max - 0.08 * span_xy]
    mid_zs = [p.z for p, s in zip(world_pts, projs) if p_min + 0.25 * span_xy <= s <= p_max - 0.25 * span_xy]
    if not (end_a_zs and end_b_zs and mid_zs):
        return False
    z_a = sum(end_a_zs) / len(end_a_zs)
    z_b = sum(end_b_zs) / len(end_b_zs)
    z_mid_min = min(mid_zs)
    z_mid_max = max(mid_zs)
    sag = min(z_a, z_b) - z_mid_min
    # Exclude fixtures whose highest attachment is in the middle (like a suspended ceiling lamp bar).
    if z_mid_max > max(z_a, z_b) + 0.08:
        return False
    return sag >= max(0.08, 0.12 * span_xy)


def _extract_cable_geometry(obj: bpy.types.Object) -> tuple[Vector, Vector, float, float, float]:
    """Return (a_loc, b_loc, span_loc, collar_margin, sag_m_world) for a double-ended CURVE or MESH cable."""
    mw = obj.matrix_world
    if obj.type == "CURVE" and obj.data is not None and len(obj.data.splines) >= 1:
        sp = obj.data.splines[0]
        if sp.type == "BEZIER" and len(sp.bezier_points) >= 2:
            pts_loc = [bp.co.copy() for bp in sp.bezier_points]
        else:
            pts_loc = [Vector((p.co[0], p.co[1], p.co[2])) for p in sp.points]
        if len(pts_loc) >= 2:
            a_loc = pts_loc[0].copy()
            b_loc = pts_loc[-1].copy()
            span_loc = max(1e-4, (b_loc - a_loc).length)
            bevel_r = float(getattr(obj.data, "bevel_depth", 0.0))
            margin = min(0.055, max(0.015, (2.2 * max(bevel_r, 0.006) + 0.004) / span_loc))
            a_w, b_w = mw @ a_loc, mw @ b_loc
            chord_w = b_w - a_w
            chord_len = max(1e-4, chord_w.length)
            u_w = chord_w / chord_len
            max_sag = 0.0
            for p_l in pts_loc:
                p_w = mw @ p_l
                t = max(0.0, min(1.0, (p_w - a_w).dot(u_w) / chord_len))
                chord_pt = a_w + chord_w * t
                sag_d = (p_w - chord_pt).length
                if sag_d > max_sag:
                    max_sag = sag_d
            return a_loc, b_loc, span_loc, margin, max(0.25, max_sag)

    # General MESH (or multi-spline evaluated mesh) cable geometry extraction.
    dg = bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(dg)
    me = ev.to_mesh()
    try:
        pts_loc = [v.co.copy() for v in me.vertices]
    finally:
        ev.to_mesh_clear()

    if len(pts_loc) < 2:
        raise ValueError(f"Anchored cable '{obj.name}' has insufficient vertices ({len(pts_loc)})")

    pts_w = [mw @ p for p in pts_loc]
    axis_xy = _principal_xy_axis(pts_w)
    projs = [p.x * axis_xy.x + p.y * axis_xy.y for p in pts_w]
    p_min, p_max = min(projs), max(projs)
    span_xy = max(1e-4, p_max - p_min)
    end_a_idx = [i for i, s in enumerate(projs) if s <= p_min + 0.025 * span_xy]
    end_b_idx = [i for i, s in enumerate(projs) if s >= p_max - 0.025 * span_xy]
    if not end_a_idx:
        end_a_idx = [projs.index(p_min)]
    if not end_b_idx:
        end_b_idx = [projs.index(p_max)]

    a_loc = sum((pts_loc[i] for i in end_a_idx), Vector((0.0, 0.0, 0.0))) / len(end_a_idx)
    b_loc = sum((pts_loc[i] for i in end_b_idx), Vector((0.0, 0.0, 0.0))) / len(end_b_idx)
    span_loc = max(1e-4, (b_loc - a_loc).length)

    r_a = max(((pts_loc[i] - a_loc).length for i in end_a_idx), default=0.01)
    r_b = max(((pts_loc[i] - b_loc).length for i in end_b_idx), default=0.01)
    r_tube = max(r_a, r_b, 0.008)
    margin = min(0.065, max(0.018, (1.6 * r_tube + 0.006) / span_loc))

    a_w, b_w = mw @ a_loc, mw @ b_loc
    chord_w = b_w - a_w
    chord_len = max(1e-4, chord_w.length)
    u_w = chord_w / chord_len
    max_sag = 0.0
    for p_w in pts_w:
        t = max(0.0, min(1.0, (p_w - a_w).dot(u_w) / chord_len))
        sag_d = (p_w - (a_w + chord_w * t)).length
        if sag_d > max_sag:
            max_sag = sag_d
    return a_loc, b_loc, span_loc, margin, max(0.25, max_sag)


def _build_pinned_cable_node_group(
    name: str,
    *,
    a_loc: Vector,
    u_loc: Vector,
    span_loc: float,
    margin: float,
) -> tuple[bpy.types.NodeTree, str]:
    """Build Blender 5.3 Geometry Nodes pinned-parabola cable sway: w(t) = 4*t_eff*(1-t_eff), exact 0 at both ends."""
    ng = bpy.data.node_groups.new(name, "GeometryNodeTree")
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    s_off = ng.interface.new_socket("Offset", in_out="INPUT", socket_type="NodeSocketVector")
    s_off.default_value = (0.0, 0.0, 0.0)

    n_in = ng.nodes.new("NodeGroupInput")
    n_out = ng.nodes.new("NodeGroupOutput")
    n_pos = ng.nodes.new("GeometryNodeInputPosition")

    n_sub_a = ng.nodes.new("ShaderNodeVectorMath")
    n_sub_a.operation = "SUBTRACT"
    n_sub_a.inputs[1].default_value = (float(a_loc.x), float(a_loc.y), float(a_loc.z))

    n_dot = ng.nodes.new("ShaderNodeVectorMath")
    n_dot.operation = "DOT_PRODUCT"
    n_dot.inputs[1].default_value = (float(u_loc.x), float(u_loc.y), float(u_loc.z))

    n_map = ng.nodes.new("ShaderNodeMapRange")
    n_map.clamp = True
    n_map.inputs["From Min"].default_value = float(margin * span_loc)
    n_map.inputs["From Max"].default_value = float((1.0 - margin) * span_loc)
    n_map.inputs["To Min"].default_value = 0.0
    n_map.inputs["To Max"].default_value = 1.0

    n_one_minus = ng.nodes.new("ShaderNodeMath")
    n_one_minus.operation = "SUBTRACT"
    n_one_minus.inputs[0].default_value = 1.0

    n_t_prod = ng.nodes.new("ShaderNodeMath")
    n_t_prod.operation = "MULTIPLY"

    n_mul4 = ng.nodes.new("ShaderNodeMath")
    n_mul4.operation = "MULTIPLY"
    n_mul4.inputs[1].default_value = 4.0

    n_scale = ng.nodes.new("ShaderNodeVectorMath")
    n_scale.operation = "SCALE"

    n_set = ng.nodes.new("GeometryNodeSetPosition")

    ng.links.new(n_in.outputs["Geometry"], n_set.inputs["Geometry"])
    ng.links.new(n_pos.outputs["Position"], n_sub_a.inputs[0])
    ng.links.new(n_sub_a.outputs["Vector"], n_dot.inputs[0])
    ng.links.new(n_dot.outputs["Value"], n_map.inputs["Value"])
    ng.links.new(n_map.outputs["Result"], n_one_minus.inputs[1])
    ng.links.new(n_map.outputs["Result"], n_t_prod.inputs[0])
    ng.links.new(n_one_minus.outputs["Value"], n_t_prod.inputs[1])
    ng.links.new(n_t_prod.outputs["Value"], n_mul4.inputs[0])
    ng.links.new(n_in.outputs["Offset"], n_scale.inputs[0])
    ng.links.new(n_mul4.outputs["Value"], n_scale.inputs["Scale"])
    ng.links.new(n_scale.outputs["Vector"], n_set.inputs["Offset"])
    ng.links.new(n_set.outputs["Geometry"], n_out.inputs["Geometry"])
    return ng, s_off.identifier


def _inject_anchored_cables(
    scene: bpy.types.Scene,
    objs: list[bpy.types.Object],
    *,
    frame_offset: int,
    num_frames: int,
    fps: float,
    wind_strength: float,
    seed: int,
) -> list[dict[str, Any]]:
    """Deform double-ended hanging cables via pinned-ends 4*t*(1-t) wind bow with guaranteed 0.0 mm endpoint slip."""
    if not objs or wind_strength <= 0.0:
        return []

    scene.frame_set(1)
    bpy.context.view_layer.update()

    f_start = frame_offset + 1
    f_end = frame_offset + num_frames
    pad_frames = list(range(f_start - 1, f_end + 2))
    wind_dir = Vector((0.86, 0.51, 0.0)).normalized()
    z_hat = Vector((0.0, 0.0, 1.0))

    records: list[dict[str, Any]] = []
    for idx, obj in enumerate(objs):
        if obj.type not in ("CURVE", "MESH") or obj.data is None:
            continue

        # Snapshot rest evaluated vertices before adding our modifier so we can measure exact mm slip & belly sway.
        mw = obj.matrix_world.copy()
        mw_rot_inv = mw.to_3x3().inverted()
        dg0 = bpy.context.evaluated_depsgraph_get()
        ev0 = obj.evaluated_get(dg0)
        me0 = ev0.to_mesh()
        try:
            rest_pts_w = [mw @ v.co for v in me0.vertices]
        finally:
            ev0.to_mesh_clear()

        a_loc, b_loc, span_loc, margin, sag_m = _extract_cable_geometry(obj)
        u_loc = (b_loc - a_loc).normalized()
        a_w = mw @ a_loc
        b_w = mw @ b_loc
        mid_w = 0.5 * (a_w + b_w)
        chord_w = b_w - a_w
        span_w = max(1e-4, chord_w.length)
        u_w = chord_w / span_w

        # Horizontal chord projection & perpendicular lateral catenary swing axis.
        u_horiz = Vector((u_w.x, u_w.y, 0.0))
        if u_horiz.length < 1e-4:
            u_horiz = Vector((1.0, 0.0, 0.0))
        else:
            u_horiz.normalize()
        n_perp = u_horiz.cross(z_hat)
        if n_perp.length < 1e-4:
            n_perp = Vector((0.0, 1.0, 0.0))
        else:
            n_perp.normalize()

        # RK4 damped catenary pendulum ODE (uses physical sag depth as effective pendulum length).
        l_eff = max(0.35, min(6.0, sag_m * 0.85))
        phase_lag = float(mid_w.dot(wind_dir) / 4.5 + idx * 0.67)
        seed_off = float(((seed * 173 + idx * 109) % 1000) / 1000.0 * 2.0 * math.pi)
        angles = _integrate_pendulum_ode(
            num_eval_frames=len(pad_frames),
            fps=fps,
            length_m=l_eff,
            wind_strength=wind_strength,
            phase_lag=phase_lag,
            seed_offset=seed_off,
        )

        # Remove any previous motion modifier/transform animation on this cable.
        old_mod = obj.modifiers.get("_MOT_AnchoredCable")
        if old_mod is not None:
            obj.modifiers.remove(old_mod)
        if obj.animation_data is not None:
            obj.animation_data_clear()

        ng, sock_id = _build_pinned_cable_node_group(
            f"_MOT_AnchoredCableGN_{obj.name}",
            a_loc=a_loc,
            u_loc=u_loc,
            span_loc=span_loc,
            margin=margin,
        )
        mod = obj.modifiers.new(name="_MOT_AnchoredCable", type="NODES")
        mod.node_group = ng
        inp = getattr(mod.properties.inputs, sock_id)
        dp = f'modifiers["{mod.name}"].properties.inputs.{sock_id}.value'

        # Scale belly bow cleanly from catenary geometry: lateral pendulum swing + arc-length rise + cross-wind drag.
        sag_scale = max(0.35, min(2.2, sag_m))
        for fr, (th_lat, th_inplane, th_z) in zip(pad_frames, angles):
            # Out-of-plane swing (around chord axis) + arc-length-preserving lift + visible in-plane wind drag.
            disp_perp = sag_scale * math.sin(th_lat * 1.15)
            disp_par = sag_scale * 0.58 * math.sin(th_inplane * 1.15)
            disp_z = sag_scale * (1.0 - math.cos(th_lat * 1.15)) + sag_scale * 0.18 * math.sin(th_z)
            delta_w = n_perp * disp_perp + u_horiz * disp_par + z_hat * disp_z
            delta_loc = mw_rot_inv @ delta_w
            inp.value = (float(delta_loc.x), float(delta_loc.y), float(delta_loc.z))
            obj.keyframe_insert(data_path=dp, frame=fr)

        _set_fcurve_interpolation(obj.animation_data, "BEZIER", "AUTO_CLAMPED")

        # Measure exact endpoint slip & peak belly displacement across sampled shot frames on the evaluated mesh!
        check_frames = sorted(
            {
                f_start,
                f_start + max(0, num_frames // 4),
                f_start + max(0, num_frames // 2),
                f_start + max(0, (3 * num_frames) // 4),
                f_end,
            }
        )
        end_thresh_m = max(0.02, margin * span_w * 0.85)
        end_a_indices = [i for i, p in enumerate(rest_pts_w) if (p - a_w).length <= end_thresh_m]
        end_b_indices = [i for i, p in enumerate(rest_pts_w) if (p - b_w).length <= end_thresh_m]
        if not end_a_indices and rest_pts_w:
            end_a_indices = [min(range(len(rest_pts_w)), key=lambda i: (rest_pts_w[i] - a_w).length)]
        if not end_b_indices and rest_pts_w:
            end_b_indices = [min(range(len(rest_pts_w)), key=lambda i: (rest_pts_w[i] - b_w).length)]

        max_end_a_mm = 0.0
        max_end_b_mm = 0.0
        max_belly_mm = 0.0
        for cf in check_frames:
            scene.frame_set(cf)
            dg = bpy.context.evaluated_depsgraph_get()
            ev = obj.evaluated_get(dg)
            me = ev.to_mesh()
            try:
                if len(me.vertices) == len(rest_pts_w):
                    cur_w = [mw @ v.co for v in me.vertices]
                    da = max(((cur_w[i] - rest_pts_w[i]).length * 1000.0 for i in end_a_indices), default=0.0)
                    db = max(((cur_w[i] - rest_pts_w[i]).length * 1000.0 for i in end_b_indices), default=0.0)
                    dm = max(((cur_w[i] - rest_pts_w[i]).length * 1000.0 for i in range(len(cur_w))), default=0.0)
                    max_end_a_mm = max(max_end_a_mm, da)
                    max_end_b_mm = max(max_end_b_mm, db)
                    max_belly_mm = max(max_belly_mm, dm)
            finally:
                ev.to_mesh_clear()

        records.append(
            {
                "object": obj.name,
                "object_type": obj.type,
                "mode": "pinned_ends_parabola_gn",
                "anchor_a_world": [round(a_w.x, 4), round(a_w.y, 4), round(a_w.z, 4)],
                "anchor_b_world": [round(b_w.x, 4), round(b_w.y, 4), round(b_w.z, 4)],
                "span_m": round(span_w, 4),
                "sag_m": round(sag_m, 4),
                "collar_margin": round(margin, 4),
                "natural_hz": round(math.sqrt(9.81 / l_eff) / (2.0 * math.pi), 4),
                "phase_lag_s": round(phase_lag, 4),
                "max_end_a_slip_mm": round(max_end_a_mm, 5),
                "max_end_b_slip_mm": round(max_end_b_mm, 5),
                "max_belly_disp_mm": round(max_belly_mm, 3),
            }
        )
    scene.frame_set(1)
    bpy.context.view_layer.update()
    return records


def _integrate_pendulum_ode(
    *,
    num_eval_frames: int,
    fps: float,
    length_m: float,
    wind_strength: float,
    phase_lag: float,
    seed_offset: float,
) -> list[tuple[float, float, float]]:
    """Integrate damped 2-axis + twist wind-driven pendulum via RK4 with 3.0s pre-roll."""
    g = 9.81
    l_eff = max(0.35, min(12.0, length_m))
    omega0 = math.sqrt(g / l_eff)
    zeta = 0.105

    # Scale angular forcing so wind_strength=1.0 produces believable ~2-6 deg peak sway for typical fixtures.
    amp_rad = math.radians(min(14.0, 4.2 * wind_strength / math.sqrt(max(0.6, l_eff))))
    pre_roll_s = 3.0
    substeps = 8
    dt = 1.0 / (fps * substeps)
    pre_steps = int(round(pre_roll_s * fps * substeps))

    def wind_force(t: float) -> tuple[float, float, float]:
        # Multi-frequency incommensurate rooftop gust spectrum with phase lag.
        tp = t - phase_lag
        gust_x = (
            0.52 * math.sin(2.0 * math.pi * 0.23 * tp + seed_offset)
            + 0.31 * math.sin(2.0 * math.pi * 0.49 * tp + 1.3 * seed_offset + 0.7)
            + 0.17 * math.sin(2.0 * math.pi * 0.97 * tp + 2.1 * seed_offset + 1.9)
        )
        gust_y = (
            0.44 * math.sin(2.0 * math.pi * 0.19 * tp + 0.8 * seed_offset + 1.2)
            + 0.34 * math.sin(2.0 * math.pi * 0.41 * tp + 1.7 * seed_offset + 2.4)
            + 0.22 * math.sin(2.0 * math.pi * 0.83 * tp + 2.5 * seed_offset + 0.5)
        )
        gust_z = (
            0.60 * math.sin(2.0 * math.pi * 0.17 * tp + 1.1 * seed_offset + 0.3)
            + 0.40 * math.sin(2.0 * math.pi * 0.37 * tp + 2.2 * seed_offset + 1.5)
        )
        scale = omega0 * omega0 * amp_rad
        return scale * gust_x, 0.72 * scale * gust_y, 0.45 * scale * gust_z

    # State: [th_x, v_x, th_y, v_y, th_z, v_z]
    state = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]

    def deriv(t: float, s: list[float]) -> list[float]:
        fx, fy, fz = wind_force(t)
        w2 = omega0 * omega0
        c = 2.0 * zeta * omega0
        wz = 0.65 * omega0
        return [
            s[1],
            fx - c * s[1] - w2 * s[0],
            s[3],
            fy - c * s[3] - w2 * s[2],
            s[5],
            fz - (2.0 * 0.14 * wz) * s[5] - (wz * wz) * s[4],
        ]

    def rk4_step(t: float, s: list[float]) -> list[float]:
        k1 = deriv(t, s)
        s2 = [s[i] + 0.5 * dt * k1[i] for i in range(6)]
        k2 = deriv(t + 0.5 * dt, s2)
        s3 = [s[i] + 0.5 * dt * k2[i] for i in range(6)]
        k3 = deriv(t + 0.5 * dt, s3)
        s4 = [s[i] + dt * k3[i] for i in range(6)]
        k4 = deriv(t + dt, s4)
        return [s[i] + (dt / 6.0) * (k1[i] + 2.0 * k2[i] + 2.0 * k3[i] + k4[i]) for i in range(6)]

    t_cur = -pre_roll_s
    for _ in range(pre_steps):
        state = rk4_step(t_cur, state)
        t_cur += dt

    out: list[tuple[float, float, float]] = []
    for f_idx in range(num_eval_frames):
        if f_idx > 0:
            for _ in range(substeps):
                state = rk4_step(t_cur, state)
                t_cur += dt
        out.append((state[0], state[2], state[4]))
    return out


def _ancestry_depth(obj: bpy.types.Object) -> int:
    depth = 0
    cur = obj.parent
    while cur is not None:
        depth += 1
        cur = cur.parent
    return depth


def _inject_sway_objects(
    scene: bpy.types.Scene,
    objs: list[bpy.types.Object],
    *,
    frame_offset: int,
    num_frames: int,
    fps: float,
    wind_strength: float,
    seed: int,
) -> list[dict[str, Any]]:
    """Inject damped harmonic wind-driven pendulum sway around each object's top pivot point."""
    if not objs or wind_strength <= 0.0:
        return []

    objs = list(objs)
    # Sort parents before children so hierarchical chains get natural multi-link motion.
    objs.sort(key=_ancestry_depth)
    scene.frame_set(1)
    bpy.context.view_layer.update()

    # Snapshot base transforms before modifying any parent in the hierarchy.
    base_world = {o.name: o.matrix_world.copy() for o in objs}
    base_parent_inv = {
        o.name: (o.parent.matrix_world.inverted() if o.parent is not None else Matrix.Identity(4)) for o in objs
    }
    base_pivots = {o.name: _top_pivot_and_length(o) for o in objs}

    f_start = frame_offset + 1
    f_end = frame_offset + num_frames
    pad_frames = list(range(f_start - 1, f_end + 2))
    wind_dir = Vector((0.86, 0.51, 0.0)).normalized()

    records: list[dict[str, Any]] = []
    for idx, obj in enumerate(objs):
        pivot_w, length_m = base_pivots[obj.name]
        phase_lag = float(pivot_w.dot(wind_dir) / 4.5 + idx * 0.73)
        seed_off = float(((seed * 131 + idx * 97) % 1000) / 1000.0 * 2.0 * math.pi)
        angles = _integrate_pendulum_ode(
            num_eval_frames=len(pad_frames),
            fps=fps,
            length_m=length_m,
            wind_strength=wind_strength,
            phase_lag=phase_lag,
            seed_offset=seed_off,
        )

        if obj.animation_data is not None:
            obj.animation_data_clear()

        mw_base = base_world[obj.name]
        p_inv = base_parent_inv[obj.name]
        t_pos = Matrix.Translation(pivot_w)
        t_neg = Matrix.Translation(-pivot_w)
        rot_mode = obj.rotation_mode
        prev_euler = obj.rotation_euler.copy() if rot_mode not in ("QUATERNION", "AXIS_ANGLE") else None
        prev_quat = obj.rotation_quaternion.copy() if rot_mode == "QUATERNION" else None

        max_deg = 0.0
        for fr, (ax, ay, az) in zip(pad_frames, angles):
            if f_start <= fr <= f_end:
                deg = math.degrees(math.hypot(ax, ay))
                if deg > max_deg:
                    max_deg = deg
            r_mat = Euler((ax, ay, az), "XYZ").to_matrix().to_4x4()
            mw_new = t_pos @ r_mat @ t_neg @ mw_base
            ml_new = p_inv @ mw_new
            loc, quat, _scale = ml_new.decompose()

            obj.location = loc
            obj.keyframe_insert(data_path="location", frame=fr)
            if rot_mode == "QUATERNION":
                if prev_quat is not None and quat.dot(prev_quat) < 0.0:
                    quat.negate()
                prev_quat = quat.copy()
                obj.rotation_quaternion = quat
                obj.keyframe_insert(data_path="rotation_quaternion", frame=fr)
            elif rot_mode == "AXIS_ANGLE":
                axis, angle = quat.to_axis_angle()
                obj.rotation_axis_angle = (angle, axis.x, axis.y, axis.z)
                obj.keyframe_insert(data_path="rotation_axis_angle", frame=fr)
            else:
                eul = quat.to_euler(rot_mode, prev_euler)
                prev_euler = eul.copy()
                obj.rotation_euler = eul
                obj.keyframe_insert(data_path="rotation_euler", frame=fr)

        _set_fcurve_interpolation(obj.animation_data, "BEZIER", "AUTO_CLAMPED")
        records.append(
            {
                "object": obj.name,
                "pivot_world": [round(pivot_w.x, 4), round(pivot_w.y, 4), round(pivot_w.z, 4)],
                "length_m": round(length_m, 4),
                "natural_hz": round(math.sqrt(9.81 / max(0.35, min(12.0, length_m))) / (2.0 * math.pi), 4),
                "phase_lag_s": round(phase_lag, 4),
                "max_sway_deg": round(max_deg, 4),
            }
        )
    return records


def _inject_cloth_preroll(
    scene: bpy.types.Scene,
    patterns: list[str],
    *,
    pre_roll: int,
    num_frames: int,
    fps: float,
    wind_strength: float,
) -> list[dict[str, Any]]:
    """Configure optional Blender Cloth + Wind force fields and bake pre-roll on CPU."""
    if not patterns:
        return []

    objs = [o for o in _match_datablocks(bpy.data.objects, patterns) if o.type == "MESH"]
    if not objs:
        return []

    total_end = pre_roll + num_frames + 1
    scene.frame_start = 1
    scene.frame_end = total_end

    # Create animated Wind + Turbulence force fields if not present.
    # Wind blows along local +Z; rotating X by -82 deg directs gusts nearly horizontally into +Y.
    wind_obj = bpy.data.objects.get("_MOT_WindField")
    if wind_obj is None:
        bpy.ops.object.effector_add(type="WIND", location=(0.0, -5.0, 2.5))
        wind_obj = bpy.context.active_object
        wind_obj.name = "_MOT_WindField"
        wind_obj.rotation_euler = (math.radians(-82.0), 0.0, math.radians(-22.0))
        wind_obj.field.noise = 1.8
        wind_obj.field.flow = 0.9
    for fr in range(1, total_end + 1):
        t_s = (fr - 1) / float(fps)
        gust = 1.0 + 0.45 * math.sin(2.0 * math.pi * 0.35 * t_s) + 0.25 * math.sin(2.0 * math.pi * 0.78 * t_s)
        wind_obj.field.strength = max(5.0, 180.0 * wind_strength * gust)
        wind_obj.keyframe_insert(data_path="field.strength", frame=fr)

    turb_obj = bpy.data.objects.get("_MOT_TurbField")
    if turb_obj is None:
        bpy.ops.object.effector_add(type="TURBULENCE", location=(0.0, 0.0, 2.0))
        turb_obj = bpy.context.active_object
        turb_obj.name = "_MOT_TurbField"
        turb_obj.field.strength = 12.0 * wind_strength
        turb_obj.field.size = 1.5

    records: list[dict[str, Any]] = []
    for obj in objs:
        cloth_mod = next((m for m in obj.modifiers if m.type == "CLOTH"), None)
        if cloth_mod is None:
            cloth_mod = obj.modifiers.new(name="_MOT_Cloth", type="CLOTH")
            cloth_mod.settings.mass = 0.45
            cloth_mod.settings.air_damping = 1.8
            cloth_mod.settings.tension_stiffness = 15.0
            cloth_mod.settings.bending_stiffness = 0.6

        if not cloth_mod.settings.vertex_group_mass:
            mw = obj.matrix_world
            zs = [(mw @ v.co).z for v in obj.data.vertices]
            if zs:
                z_min, z_max = min(zs), max(zs)
                thresh = z_max - max(0.02, 0.08 * (z_max - z_min))
                pin_vg = obj.vertex_groups.get("_MOT_PIN") or obj.vertex_groups.new(name="_MOT_PIN")
                top_idx = [v.index for v, z in zip(obj.data.vertices, zs) if z >= thresh]
                if top_idx:
                    pin_vg.add(top_idx, 1.0, "REPLACE")
                    cloth_mod.settings.vertex_group_mass = pin_vg.name

        cloth_mod.point_cache.frame_start = 1
        cloth_mod.point_cache.frame_end = total_end
        records.append(
            {
                "object": obj.name,
                "modifier": cloth_mod.name,
                "pin_group": cloth_mod.settings.vertex_group_mass,
                "cache_frames": [1, total_end],
            }
        )

    bpy.context.view_layer.update()
    bpy.ops.ptcache.bake_all(bake=True)
    return records


def _active_engine_bsdfs(nt: bpy.types.NodeTree, render_engine: str) -> list[bpy.types.Node]:
    """Return Principled BSDF nodes reachable from the active engine's Material Output (avoids compiling dead branches)."""
    want_target = "EEVEE" if "EEVEE" in render_engine.upper() else "CYCLES"
    outputs = [n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"]
    chosen = [n for n in outputs if getattr(n, "target", "ALL") == want_target and n.inputs["Surface"].is_linked]
    if not chosen:
        chosen = [n for n in outputs if getattr(n, "target", "ALL") == "ALL" and n.inputs["Surface"].is_linked]
    if not chosen:
        return [n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"]

    visited: set[str] = set()
    stack = list(chosen)
    bsdfs: list[bpy.types.Node] = []
    while stack:
        node = stack.pop()
        if node.name in visited:
            continue
        visited.add(node.name)
        if node.type == "BSDF_PRINCIPLED":
            bsdfs.append(node)
        for inp in node.inputs:
            for lk in inp.links:
                if lk.from_node.name not in visited:
                    stack.append(lk.from_node)
    return bsdfs or [n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"]


def _inject_puddle_ripples(
    patterns: list[str],
    *,
    frame_offset: int,
    num_frames: int,
    fps: float,
    wind_strength: float,
    ripple_strength_override: float | None = None,
    render_engine: str = "BLENDER_EEVEE",
) -> list[dict[str, Any]]:
    """Non-destructively splice roughness-gated (< 0.25) subtle animated capillary ripples into ground materials."""
    if not patterns or wind_strength <= 0.0:
        return []

    mats = _match_datablocks(bpy.data.materials, patterns)
    if not mats:
        return []

    f_start = frame_offset + 1
    f_end = frame_offset + num_frames
    # Subtle physically realistic capillary wind wavelets (~0.025-0.045 bump strength; calm ~1.6 rad/s phase rate).
    phase_rate = 1.6 * max(0.35, wind_strength)
    if ripple_strength_override is not None:
        ripple_strength = max(0.0, min(0.24, float(ripple_strength_override)))
    else:
        ripple_strength = min(0.055, max(0.020, 0.032 * max(0.2, wind_strength)))

    records: list[dict[str, Any]] = []
    for mat in mats:
        nt = getattr(mat, "node_tree", None)
        if nt is None:
            continue
        bsdfs = _active_engine_bsdfs(nt, render_engine)
        if not bsdfs:
            continue

        # Keyframed phase driver node (linear across frames with 1-frame motion-blur padding).
        phase_node = nt.nodes.new("ShaderNodeValue")
        phase_node.name = "_MOT_RipplePhase"
        phase_node.label = "Motion | Ripple Phase"
        phase_node.location = (-1200, -450)
        for fr in (f_start - 1, f_end + 1):
            phase_node.outputs[0].default_value = ((fr - f_start) / float(fps)) * phase_rate
            phase_node.outputs[0].keyframe_insert(data_path="default_value", frame=fr)
        _set_fcurve_interpolation(nt.animation_data, "LINEAR")

        tex_coord = nt.nodes.new("ShaderNodeTexCoord")
        tex_coord.label = "Motion | Ripple Coords"
        tex_coord.location = (-1200, -200)

        # Lightweight crossed capillary wave train (Detail=0 keeps EEVEE Vulkan SPIR-V compilation fast!).
        phase_wave_mul = nt.nodes.new("ShaderNodeMath")
        phase_wave_mul.operation = "MULTIPLY"
        phase_wave_mul.inputs[1].default_value = 1.8
        phase_wave_mul.location = (-980, -300)
        nt.links.new(phase_node.outputs[0], phase_wave_mul.inputs[0])

        wave1 = nt.nodes.new("ShaderNodeTexWave")
        wave1.label = "Motion | Wind Ripples Primary"
        wave1.wave_type = "BANDS"
        wave1.bands_direction = "DIAGONAL"
        wave1.wave_profile = "SIN"
        wave1.inputs["Scale"].default_value = 6.2
        wave1.inputs["Distortion"].default_value = 1.9
        wave1.inputs["Detail"].default_value = 0.0
        wave1.location = (-760, -200)
        nt.links.new(tex_coord.outputs["Object"], wave1.inputs["Vector"])
        nt.links.new(phase_wave_mul.outputs[0], wave1.inputs["Phase Offset"])

        phase_cross_mul = nt.nodes.new("ShaderNodeMath")
        phase_cross_mul.operation = "MULTIPLY"
        phase_cross_mul.inputs[1].default_value = -1.25
        phase_cross_mul.location = (-980, -520)
        nt.links.new(phase_node.outputs[0], phase_cross_mul.inputs[0])

        wave2 = nt.nodes.new("ShaderNodeTexWave")
        wave2.label = "Motion | Wind Ripples Cross"
        wave2.wave_type = "BANDS"
        wave2.bands_direction = "Y"
        wave2.wave_profile = "SIN"
        wave2.inputs["Scale"].default_value = 10.5
        wave2.inputs["Distortion"].default_value = 1.4
        wave2.inputs["Detail"].default_value = 0.0
        wave2.location = (-760, -520)
        nt.links.new(tex_coord.outputs["Object"], wave2.inputs["Vector"])
        nt.links.new(phase_cross_mul.outputs[0], wave2.inputs["Phase Offset"])

        # Combine 0.68 * wave1 + 0.32 * wave2 into smooth capillary ripple height.
        w1_mul = nt.nodes.new("ShaderNodeMath")
        w1_mul.operation = "MULTIPLY"
        w1_mul.inputs[1].default_value = 0.68
        w1_mul.location = (-520, -240)
        nt.links.new(wave1.outputs["Fac"], w1_mul.inputs[0])

        w2_mul = nt.nodes.new("ShaderNodeMath")
        w2_mul.operation = "MULTIPLY"
        w2_mul.inputs[1].default_value = 0.32
        w2_mul.location = (-520, -440)
        nt.links.new(wave2.outputs["Fac"], w2_mul.inputs[0])

        h_add = nt.nodes.new("ShaderNodeMath")
        h_add.operation = "ADD"
        h_add.location = (-340, -340)
        nt.links.new(w1_mul.outputs[0], h_add.inputs[0])
        nt.links.new(w2_mul.outputs[0], h_add.inputs[1])

        spliced_bsdfs = 0
        for b_idx, bsdf in enumerate(bsdfs):
            rough_in = bsdf.inputs.get("Roughness")
            norm_in = bsdf.inputs.get("Normal")
            if rough_in is None or norm_in is None:
                continue

            # Smooth puddle gate: Roughness <= 0.05 => 1.0, Roughness >= 0.25 => 0.0 (dry asphalt untouched!).
            gate = nt.nodes.new("ShaderNodeMapRange")
            gate.label = "Motion | Puddle Roughness Gate (<0.25)"
            gate.clamp = True
            gate.interpolation_type = "SMOOTHSTEP"
            gate.inputs["From Min"].default_value = 0.05
            gate.inputs["From Max"].default_value = 0.25
            gate.inputs["To Min"].default_value = 1.0
            gate.inputs["To Max"].default_value = 0.0
            gate.location = (-340, -600 - b_idx * 240)
            if rough_in.is_linked:
                nt.links.new(rough_in.links[0].from_socket, gate.inputs["Value"])
            else:
                gate.inputs["Value"].default_value = float(rough_in.default_value)

            strength_mul = nt.nodes.new("ShaderNodeMath")
            strength_mul.operation = "MULTIPLY"
            strength_mul.inputs[1].default_value = ripple_strength
            strength_mul.location = (-160, -520 - b_idx * 240)
            nt.links.new(gate.outputs["Result"], strength_mul.inputs[0])

            bump = nt.nodes.new("ShaderNodeBump")
            bump.name = f"_MOT_PuddleRippleBump_{b_idx}"
            bump.label = "Motion | Puddle Ripple Bump"
            bump.inputs["Distance"].default_value = 0.0015
            bump.location = (bsdf.location.x - 220, bsdf.location.y - 260)
            nt.links.new(strength_mul.outputs[0], bump.inputs["Strength"])
            nt.links.new(h_add.outputs[0], bump.inputs["Height"])

            existing_norm_sock = norm_in.links[0].from_socket if norm_in.is_linked else None
            if existing_norm_sock is not None:
                nt.links.new(existing_norm_sock, bump.inputs["Normal"])
            nt.links.new(bump.outputs["Normal"], norm_in)

            # Transfer 0.65x of the ripple normal delta onto Coat Normal WITHOUT adding a second Bump node!
            coat_w = bsdf.inputs.get("Coat Weight")
            coat_n = bsdf.inputs.get("Coat Normal")
            if coat_w is not None and coat_n is not None and (coat_w.is_linked or coat_w.default_value > 0.01):
                if coat_n.is_linked and existing_norm_sock is not None:
                    coat_base_sock = coat_n.links[0].from_socket
                    if coat_base_sock == existing_norm_sock:
                        nt.links.new(bump.outputs["Normal"], coat_n)
                    else:
                        dn_sub = nt.nodes.new("ShaderNodeVectorMath")
                        dn_sub.operation = "SUBTRACT"
                        dn_sub.location = (bsdf.location.x - 220, bsdf.location.y - 460)
                        nt.links.new(bump.outputs["Normal"], dn_sub.inputs[0])
                        nt.links.new(existing_norm_sock, dn_sub.inputs[1])

                        dn_scale = nt.nodes.new("ShaderNodeVectorMath")
                        dn_scale.operation = "SCALE"
                        dn_scale.inputs["Scale"].default_value = 0.65
                        dn_scale.location = (bsdf.location.x - 120, bsdf.location.y - 460)
                        nt.links.new(dn_sub.outputs["Vector"], dn_scale.inputs[0])

                        c_add = nt.nodes.new("ShaderNodeVectorMath")
                        c_add.operation = "ADD"
                        c_add.location = (bsdf.location.x - 20, bsdf.location.y - 460)
                        nt.links.new(coat_base_sock, c_add.inputs[0])
                        nt.links.new(dn_scale.outputs["Vector"], c_add.inputs[1])

                        c_norm = nt.nodes.new("ShaderNodeVectorMath")
                        c_norm.operation = "NORMALIZE"
                        c_norm.location = (bsdf.location.x + 80, bsdf.location.y - 460)
                        nt.links.new(c_add.outputs["Vector"], c_norm.inputs[0])
                        nt.links.new(c_norm.outputs["Vector"], coat_n)
                else:
                    nt.links.new(bump.outputs["Normal"], coat_n)

            spliced_bsdfs += 1

        records.append(
            {
                "material": mat.name,
                "spliced_bsdfs": spliced_bsdfs,
                "roughness_cutoff": 0.25,
                "ripple_strength": round(ripple_strength, 4),
                "phase_rate_rad_s": round(phase_rate, 4),
            }
        )
    return records


def _configure_render(
    scene: bpy.types.Scene,
    *,
    engine: str,
    device: str,
    res_x: int,
    res_y: int,
    samples: int,
    fps: float,
    shutter: float,
    threads: int,
    output_exr: bool,
    preset: str = "check",
    animated_seed: bool = False,
) -> dict[str, Any]:
    """Configure clean, deterministic, zero-boil Blender 5.3 render settings (EEVEE Next or Cycles)."""
    r = scene.render
    eng_upper = engine.upper()
    if eng_upper in ("EEVEE", "BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
        r.engine = "BLENDER_EEVEE"
    else:
        r.engine = "CYCLES"

    r.resolution_x = int(res_x)
    r.resolution_y = int(res_y)
    r.resolution_percentage = 100
    r.threads_mode = "FIXED"
    r.threads = int(threads)
    r.use_persistent_data = False
    r.use_border = False
    r.use_sequencer = False

    fps_int = max(1, int(round(fps)))
    r.fps = fps_int
    r.fps_base = float(fps_int) / float(fps)

    # Physical 180-degree (0.5) cinema shutter motion blur.
    r.use_motion_blur = shutter > 0.0
    if shutter > 0.0:
        r.motion_blur_shutter = float(shutter)
        if hasattr(r, "motion_blur_position"):
            r.motion_blur_position = "CENTER"

    actual_device = "CPU"
    eevee_info: dict[str, Any] = {}
    if r.engine == "CYCLES":
        c = scene.cycles
        c.samples = int(samples)
        c.use_adaptive_sampling = False
        # Fixed sampling seed eliminates per-frame spatial denoiser boiling unless explicitly opted in.
        if hasattr(c, "use_animated_seed"):
            c.use_animated_seed = bool(animated_seed)
        if hasattr(c, "debug_use_spatial_splits"):
            c.debug_use_spatial_splits = False

        dev_upper = device.upper()
        if dev_upper in ("OPTIX", "CUDA"):
            prefs = bpy.context.preferences.addons["cycles"].preferences
            prefs.compute_device_type = dev_upper
            prefs.get_devices()
            matched = 0
            for d in prefs.devices:
                d.use = d.type == dev_upper
                if d.use:
                    matched += 1
            if matched == 0:
                raise RuntimeError(f"No Cycles {dev_upper} device found in Blender preferences")
            c.device = "GPU"
            actual_device = dev_upper
            c.use_denoising = True
            # Prefer OpenImageDenoise (accurate RGB+Albedo+Normal prefilter) for high-sample final shots
            # to avoid blotchy OptiX spatial boiling.
            if preset == "final" or samples >= 48:
                c.denoiser = "OPENIMAGEDENOISE"
                if hasattr(c, "denoising_input_passes"):
                    c.denoising_input_passes = "RGB_ALBEDO_NORMAL"
                if hasattr(c, "denoising_prefilter"):
                    c.denoising_prefilter = "ACCURATE"
            else:
                c.denoiser = "OPTIX" if dev_upper == "OPTIX" else "OPENIMAGEDENOISE"
        else:
            c.device = "CPU"
            actual_device = "CPU"
            c.use_denoising = samples >= 4
            c.denoiser = "OPENIMAGEDENOISE"
    else:
        actual_device = "EEVEE"
        ee = scene.eevee
        if hasattr(ee, "taa_render_samples"):
            ee.taa_render_samples = int(samples)
        # Keep authored shadow_pool_size intact (>= 512) to prevent shadow-buffer overflow warnings without VRAM bloat.
        if hasattr(ee, "shadow_pool_size"):
            try:
                cur_pool = int(str(ee.shadow_pool_size))
            except ValueError:
                cur_pool = 512
            if cur_pool < 512:
                ee.shadow_pool_size = "512"
        # Preserve temporal stability on EEVEE Next raytracing denoiser.
        rto = getattr(ee, "ray_tracing_options", None)
        if rto is not None and hasattr(rto, "denoise_temporal"):
            rto.denoise_temporal = True
        if preset == "check":
            if hasattr(ee, "shadow_ray_count"):
                ee.shadow_ray_count = 1
            if hasattr(ee, "shadow_step_count"):
                ee.shadow_step_count = min(int(ee.shadow_step_count), 4)
            if hasattr(ee, "fast_gi_ray_count"):
                ee.fast_gi_ray_count = 1
            if hasattr(ee, "fast_gi_step_count"):
                ee.fast_gi_step_count = min(int(ee.fast_gi_step_count), 4)
            if hasattr(ee, "volumetric_samples"):
                ee.volumetric_samples = min(int(ee.volumetric_samples), 32)
            if hasattr(ee, "shadow_resolution_scale"):
                ee.shadow_resolution_scale = min(float(ee.shadow_resolution_scale), 0.35)
        elif max(res_x, res_y) <= 1280 and hasattr(ee, "shadow_resolution_scale"):
            # Match 1080p shadow-texel density at <=720p (0.5 * 720/1080 ~= 0.34 -> keep generous 0.40).
            ee.shadow_resolution_scale = min(float(ee.shadow_resolution_scale), 0.40)

        eevee_info = {
            "shadow_pool_size": str(getattr(ee, "shadow_pool_size", "")),
            "shadow_resolution_scale": round(float(getattr(ee, "shadow_resolution_scale", 0.0)), 3),
            "use_raytracing": bool(getattr(ee, "use_raytracing", False)),
            "taa_render_samples": int(getattr(ee, "taa_render_samples", samples)),
        }

    orig_view = {
        "view_transform": str(scene.view_settings.view_transform),
        "look": str(scene.view_settings.look),
        "exposure": float(scene.view_settings.exposure),
        "gamma": float(scene.view_settings.gamma),
    }

    if hasattr(r.image_settings, "media_type"):
        r.image_settings.media_type = "IMAGE"
    if output_exr:
        # Clean uncomposited scene-linear Rec.709 16-bit half-float EXR for fast lossless-HDR Lever 4 optics.
        r.use_compositing = False
        r.image_settings.file_format = "OPEN_EXR"
        r.image_settings.color_mode = "RGB"
        r.image_settings.color_depth = "16"
        r.image_settings.exr_codec = "NONE"
    else:
        r.image_settings.file_format = "PNG"
        r.image_settings.color_mode = "RGB"
        r.image_settings.color_depth = "8"

    cfg = {
        "engine": r.engine,
        "device": actual_device,
        "preset": preset,
        "resolution": [int(res_x), int(res_y)],
        "samples": int(samples),
        "fps": float(fps),
        "shutter": float(shutter),
        "threads": int(threads),
        "use_persistent_data": bool(r.use_persistent_data),
        "output_format": "OPEN_EXR" if output_exr else "PNG",
        "original_view_settings": orig_view,
    }
    if eevee_info:
        cfg["eevee"] = eevee_info
    if r.engine == "CYCLES":
        cfg["cycles"] = {
            "denoiser": str(scene.cycles.denoiser),
            "use_denoising": bool(scene.cycles.use_denoising),
            "use_animated_seed": bool(getattr(scene.cycles, "use_animated_seed", False)),
        }
    return cfg


def main() -> int:
    job_path = _parse_job_path(sys.argv)
    job = json.loads(job_path.read_text(encoding="utf-8"))

    scene = bpy.context.scene
    cam_name = job.get("camera")
    if cam_name:
        cam_obj = bpy.data.objects.get(cam_name)
        if cam_obj is None or cam_obj.type != "CAMERA":
            avail = [o.name for o in bpy.data.objects if o.type == "CAMERA"]
            raise ValueError(f"Camera '{cam_name}' not found. Available cameras: {avail}")
    else:
        cam_obj = scene.camera
        if cam_obj is None:
            cams = [o for o in bpy.data.objects if o.type == "CAMERA"]
            if not cams:
                raise ValueError("No camera object found in scene")
            cam_obj = cams[0]
    scene.camera = cam_obj

    num_frames = int(job["frames"])
    fps = float(job["fps"])
    cloth_patterns = list(job.get("cloth_objects") or [])
    pre_roll = int(job.get("cloth_pre_roll", 24)) if cloth_patterns else 0

    render_cfg = _configure_render(
        scene,
        engine=str(job.get("engine", "EEVEE")),
        device=str(job.get("device", "CPU")),
        res_x=int(job["res_x"]),
        res_y=int(job["res_y"]),
        samples=int(job["samples"]),
        fps=fps,
        shutter=float(job.get("shutter", 0.5)),
        threads=int(job.get("threads", 4)),
        output_exr=bool(job.get("output_exr", False)),
        preset=str(job.get("preset", "check")),
        animated_seed=bool(job.get("animated_seed", False)),
    )
    print(
        "[motion_inject] view_settings=" + json.dumps(render_cfg["original_view_settings"]),
        flush=True,
    )

    motion_data = None
    if job.get("motion_json"):
        motion_data = json.loads(Path(job["motion_json"]).read_text(encoding="utf-8"))

    cam_info = _inject_handheld_camera(
        scene,
        cam_obj,
        motion_data,
        frame_offset=pre_roll,
        num_frames=num_frames,
        fps=fps,
        handheld_scale=float(job.get("handheld_scale", 0.35)),
        max_edge_shift_pct=float(job.get("max_edge_shift_pct", 4.0)),
    )

    # Partition explicit --anchored-cables and --sway-objects (auto-routing double-ended hanging cables cleanly).
    explicit_cable_objs = _match_datablocks(bpy.data.objects, list(job.get("anchored_cables") or []))
    cable_seen = {o.name for o in explicit_cable_objs}
    sway_candidates = _match_datablocks(bpy.data.objects, list(job.get("sway_objects") or []))
    auto_detect = bool(job.get("auto_detect_cables", True))

    anchored_cable_objs = list(explicit_cable_objs)
    single_pivot_objs: list[bpy.types.Object] = []
    for obj in sway_candidates:
        if obj.name in cable_seen:
            continue
        if auto_detect and _is_double_ended_cable(obj):
            cable_seen.add(obj.name)
            anchored_cable_objs.append(obj)
        else:
            single_pivot_objs.append(obj)

    anchored_cable_info = _inject_anchored_cables(
        scene,
        anchored_cable_objs,
        frame_offset=pre_roll,
        num_frames=num_frames,
        fps=fps,
        wind_strength=float(job.get("wind_strength", 1.0)),
        seed=int(job.get("seed", 35)),
    )

    sway_info = _inject_sway_objects(
        scene,
        single_pivot_objs,
        frame_offset=pre_roll,
        num_frames=num_frames,
        fps=fps,
        wind_strength=float(job.get("wind_strength", 1.0)),
        seed=int(job.get("seed", 35)),
    )

    ripple_override = job.get("ripple_strength")
    puddle_info = _inject_puddle_ripples(
        list(job.get("puddle_materials") or []),
        frame_offset=pre_roll,
        num_frames=num_frames,
        fps=fps,
        wind_strength=float(job.get("wind_strength", 1.0)),
        ripple_strength_override=float(ripple_override) if ripple_override is not None else None,
        render_engine=scene.render.engine,
    )

    cloth_info = _inject_cloth_preroll(
        scene,
        cloth_patterns,
        pre_roll=pre_roll,
        num_frames=num_frames,
        fps=fps,
        wind_strength=float(job.get("wind_strength", 1.0)),
    )

    scene.frame_start = pre_roll + 1
    scene.frame_end = pre_roll + num_frames

    # Optional staged .blend export (strictly refusing to overwrite source blend; zero .blend1 backups).
    staged_blend = job.get("save_blend")
    if staged_blend:
        dst = Path(staged_blend).resolve()
        src = Path(job["source_blend"]).resolve()
        if dst == src:
            raise ValueError("Refusing to overwrite source .blend file!")
        bpy.context.preferences.filepaths.save_version = 0
        dst.parent.mkdir(parents=True, exist_ok=True)
        bpy.ops.wm.save_as_mainfile(filepath=str(dst))

    raw_dir = Path(job["raw_dir"]).resolve()
    raw_dir.mkdir(parents=True, exist_ok=True)
    ext = ".exr" if job.get("output_exr", False) else ".png"

    frame_paths: list[str] = []
    frame_times_s: list[float] = []
    t_all = time.perf_counter()

    if scene.render.engine == "BLENDER_EEVEE" and num_frames > 1:
        # Single-call animation=True keeps EEVEE Next GPU pipeline/buffers alive across frames (>2x faster!).
        scene.render.use_file_extension = True
        scene.render.filepath = str(raw_dir / ("_tmp_frame_####" if pre_roll > 0 else "frame_####"))
        t_step = [time.perf_counter()]

        def _on_render_write(sc: bpy.types.Scene, _depsgraph: Any = None) -> None:
            now = time.perf_counter()
            dt = now - t_step[0]
            t_step[0] = now
            cur_f = int(sc.frame_current)
            seq_i = cur_f - pre_roll
            if seq_i < 1 or seq_i > num_frames:
                return
            final_file = raw_dir / f"frame_{seq_i:04d}{ext}"
            if pre_roll > 0:
                written = raw_dir / f"_tmp_frame_{cur_f:04d}{ext}"
                if written.is_file():
                    os.replace(written, final_file)
            if not final_file.is_file():
                raise RuntimeError(f"Expected rendered frame not written: {final_file}")
            frame_paths.append(str(final_file))
            frame_times_s.append(round(dt, 4))
            print(
                f"[motion_inject] frame {seq_i}/{num_frames} (scene frame {cur_f}) -> {final_file.name} ({dt:.2f}s)",
                flush=True,
            )

        bpy.app.handlers.render_write.append(_on_render_write)
        try:
            bpy.ops.render.render(animation=True)
        finally:
            if _on_render_write in bpy.app.handlers.render_write:
                bpy.app.handlers.render_write.remove(_on_render_write)
        if len(frame_paths) != num_frames:
            raise RuntimeError(f"EEVEE animation rendered {len(frame_paths)} frames, expected {num_frames}")
    else:
        for i in range(1, num_frames + 1):
            target_frame = pre_roll + i
            scene.frame_set(target_frame)
            out_file = raw_dir / f"frame_{i:04d}{ext}"
            scene.render.filepath = str(out_file)
            t0 = time.perf_counter()
            bpy.ops.render.render(write_still=True)
            dt = time.perf_counter() - t0
            if not out_file.is_file():
                raise RuntimeError(f"Expected rendered frame not written: {out_file}")
            frame_paths.append(str(out_file))
            frame_times_s.append(round(dt, 4))
            print(
                f"[motion_inject] frame {i}/{num_frames} (scene frame {target_frame}) -> {out_file.name} ({dt:.2f}s)",
                flush=True,
            )

    manifest = {
        "blender_version": bpy.app.version_string,
        "render": render_cfg,
        "camera": cam_info,
        "anchored_cables": anchored_cable_info,
        "sway_objects": sway_info,
        "puddle_materials": puddle_info,
        "cloth_objects": cloth_info,
        "frame_offset": pre_roll,
        "frame_count": num_frames,
        "frame_paths": frame_paths,
        "frame_times_s": frame_times_s,
        "total_render_s": round(time.perf_counter() - t_all, 4),
        "staged_blend": str(Path(staged_blend).resolve()) if staged_blend else None,
    }
    manifest_path = Path(job["manifest_path"]).resolve()
    manifest_path.write_text(json.dumps(manifest, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
