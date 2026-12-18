"""Surface normal derivation and discontinuity-filtered 3D blocking mesh export."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import cv2
import numpy as np


def smooth_depth_bilateral_log(
    depth_metric: np.ndarray, d: int = 9, sigma_log: float = 0.055, sigma_space: float = 7.0
) -> np.ndarray:
    """Edge-preserving bilateral filter in log-depth space so relative edges stay crisp at all ranges."""
    log_d = np.log(np.clip(depth_metric, 0.05, None)).astype(np.float32)
    smooth_log = cv2.bilateralFilter(log_d, d=d, sigmaColor=sigma_log, sigmaSpace=sigma_space)
    return np.exp(smooth_log).astype(np.float32)


def compute_camera_normals(
    depth_metric: np.ndarray,
    fx: float,
    fy: float,
    cx: float,
    cy: float,
    edge_log_thresh: float = 0.035,
) -> Tuple[np.ndarray, np.ndarray]:
    """Derive camera-space surface normals (OpenGL/Blender: +X right, +Y up, +Z toward camera).

    Uses log-depth bilateral smoothing + edge-aware finite differences to avoid silhouette halos.
    Returns (normals_float32 [-1, 1] (H, W, 3), normals_vis_bgr uint8 (H, W, 3)).
    """
    H, W = depth_metric.shape
    z_s = smooth_depth_bilateral_log(depth_metric, d=9, sigma_log=0.055, sigma_space=7.0)
    log_z = np.log(np.clip(z_s, 0.05, None))

    # OpenGL / Blender camera coordinates (exact pixel centers u+0.5, v+0.5): X right, Y up, Z backward
    u = np.arange(W, dtype=np.float32)[None, :] + 0.5
    v = np.arange(H, dtype=np.float32)[:, None] + 0.5
    X = (u - cx) * z_s / fx
    Y = -(v - cy) * z_s / fy
    Z = -z_s
    P = np.stack([X, Y, Z], axis=-1)  # (H, W, 3)

    # Edge-aware derivatives along u (horizontal, +right)
    dP_u_fwd = np.zeros_like(P)
    dP_u_bwd = np.zeros_like(P)
    dP_u_fwd[:, :-1, :] = P[:, 1:, :] - P[:, :-1, :]
    dP_u_fwd[:, -1, :] = dP_u_fwd[:, -2, :]
    dP_u_bwd[:, 1:, :] = P[:, 1:, :] - P[:, :-1, :]
    dP_u_bwd[:, 0, :] = dP_u_bwd[:, 1, :]

    jump_u_fwd = np.zeros((H, W), dtype=np.float32)
    jump_u_bwd = np.zeros((H, W), dtype=np.float32)
    jump_u_fwd[:, :-1] = np.abs(log_z[:, 1:] - log_z[:, :-1])
    jump_u_bwd[:, 1:] = np.abs(log_z[:, 1:] - log_z[:, :-1])

    use_fwd_u = (jump_u_bwd > edge_log_thresh) & (jump_u_fwd <= jump_u_bwd)
    use_bwd_u = (jump_u_fwd > edge_log_thresh) & (jump_u_bwd < jump_u_fwd)
    dP_du = 0.5 * (dP_u_fwd + dP_u_bwd)
    dP_du = np.where(use_fwd_u[..., None], dP_u_fwd, dP_du)
    dP_du = np.where(use_bwd_u[..., None], dP_u_bwd, dP_du)

    # Edge-aware derivatives along v (vertical, +down)
    dP_v_fwd = np.zeros_like(P)
    dP_v_bwd = np.zeros_like(P)
    dP_v_fwd[:-1, :, :] = P[1:, :, :] - P[:-1, :, :]
    dP_v_fwd[-1, :, :] = dP_v_fwd[-2, :, :]
    dP_v_bwd[1:, :, :] = P[1:, :, :] - P[:-1, :, :]
    dP_v_bwd[0, :, :] = dP_v_bwd[1, :, :]

    jump_v_fwd = np.zeros((H, W), dtype=np.float32)
    jump_v_bwd = np.zeros((H, W), dtype=np.float32)
    jump_v_fwd[:-1, :] = np.abs(log_z[1:, :] - log_z[:-1, :])
    jump_v_bwd[1:, :] = np.abs(log_z[1:, :] - log_z[:-1, :])

    use_fwd_v = (jump_v_bwd > edge_log_thresh) & (jump_v_fwd <= jump_v_bwd)
    use_bwd_v = (jump_v_fwd > edge_log_thresh) & (jump_v_bwd < jump_v_fwd)
    dP_dv = 0.5 * (dP_v_fwd + dP_v_bwd)
    dP_dv = np.where(use_fwd_v[..., None], dP_v_fwd, dP_dv)
    dP_dv = np.where(use_bwd_v[..., None], dP_v_bwd, dP_dv)

    # Normal = dP/dv x dP/du -> (0, -1, 0) x (1, 0, 0) = (0, 0, +1) toward camera
    normals = np.cross(dP_dv, dP_du)
    norms = np.linalg.norm(normals, axis=-1, keepdims=True)
    normals = np.where(norms > 1e-8, normals / (norms + 1e-12), np.array([0.0, 0.0, 1.0], dtype=np.float32))

    # Flip any back-facing normals toward the camera ray (-P)
    view_dot = np.sum(normals * (-P), axis=-1, keepdims=True)
    normals = np.where(view_dot < 0.0, -normals, normals).astype(np.float32)

    # Gentle edge-preserving bilateral smooth on unit normals to remove subtle depth-ripple speckle
    normals = cv2.bilateralFilter(normals, d=5, sigmaColor=0.20, sigmaSpace=3.0)
    norms2 = np.linalg.norm(normals, axis=-1, keepdims=True)
    normals = np.where(norms2 > 1e-8, normals / (norms2 + 1e-12), np.array([0.0, 0.0, 1.0], dtype=np.float32))

    # Visualization: standard RGB normal map (R=X, G=Y, B=Z) converted to BGR for OpenCV saving
    rgb_u8 = np.clip((normals * 0.5 + 0.5) * 255.0, 0.0, 255.0).astype(np.uint8)
    bgr_u8 = cv2.cvtColor(rgb_u8, cv2.COLOR_RGB2BGR)
    return normals, bgr_u8


def export_blocking_obj(
    depth_metric: np.ndarray,
    image_rgb: np.ndarray,
    image_path: Path,
    camera: Dict[str, Any],
    pose: Dict[str, Any],
    out_obj: Path,
    mesh_width: int = 320,
    discont_ratio: float = 1.08,
    max_depth_clip: Optional[float] = None,
) -> Dict[str, Any]:
    """Unproject metric depth to a decimated, discontinuity-filtered, world-aligned OBJ mesh.

    World coordinate convention: +X right, +Y forward, +Z up, ground plane at Z = 0.
    Includes both UV coordinates (linked via .mtl to the reference image) and RGB vertex colors.
    """
    H, W = depth_metric.shape
    fx = float(camera["focal_length_px"])
    fy = fx
    cx, cy = float(camera["principal_point_px"][0]), float(camera["principal_point_px"][1])
    M = np.array(pose["cam_to_world_4x4"], dtype=np.float64)
    R = M[:3, :3]
    t = M[:3, 3]

    # Mild edge-preserving smooth so the decimated mesh surfaces are clean without smearing depth cliffs
    z_clean = smooth_depth_bilateral_log(depth_metric, d=7, sigma_log=0.04, sigma_space=5.0)

    gw = min(W, max(32, int(mesh_width)))
    gh = min(H, max(18, int(round(gw * H / W))))

    # Sample exact integer pixel centers (avoids interpolating mid-air vertices across silhouettes)
    us_f = np.linspace(0.0, W - 1.0, gw)
    vs_f = np.linspace(0.0, H - 1.0, gh)
    us_i = np.round(us_f).astype(np.int32)
    vs_i = np.round(vs_f).astype(np.int32)

    uu, vv = np.meshgrid(us_i, vs_i)  # (gh, gw)
    zz = z_clean[vv, uu].astype(np.float64)
    colors = image_rgb[vv, uu].astype(np.float32) / 255.0  # (gh, gw, 3)

    # Unproject exact pixel centers to OpenGL/Blender camera space
    u_px = uu.astype(np.float64) + 0.5
    v_px = vv.astype(np.float64) + 0.5
    X_c = (u_px - cx) * zz / fx
    Y_c = -(v_px - cy) * zz / fy
    Z_c = -zz
    P_c = np.stack([X_c, Y_c, Z_c], axis=-1).reshape(-1, 3)

    # Transform to world space (X-right, Y-forward, Z-up, Z=0 floor)
    P_w = (P_c @ R.T) + t[None, :]
    P_w_grid = P_w.reshape(gh, gw, 3)

    # UV coordinates: exact match to pixel centers (u_px / W, 1 - v_px / H)
    uv_u = u_px / W
    uv_v = 1.0 - v_px / H
    uv_grid = np.stack([uv_u, uv_v], axis=-1)

    # Build candidate triangles with smart diagonal selection and depth-discontinuity pruning
    idx_grid = np.arange(gh * gw, dtype=np.int32).reshape(gh, gw)
    i00 = idx_grid[:-1, :-1]
    i01 = idx_grid[:-1, 1:]
    i10 = idx_grid[1:, :-1]
    i11 = idx_grid[1:, 1:]

    d00 = zz[:-1, :-1]
    d01 = zz[:-1, 1:]
    d10 = zz[1:, :-1]
    d11 = zz[1:, 1:]

    # Choose diagonal with smaller relative depth jump
    diag_00_11 = np.abs(np.log(d00 / d11)) <= np.abs(np.log(d01 / d10))

    # Front-facing CCW winding toward camera:
    # diag 00-11: (00, 10, 11) and (00, 11, 01)
    # diag 01-10: (00, 10, 01) and (01, 10, 11)
    t1_a = i00
    t1_b = i10
    t1_c = np.where(diag_00_11, i11, i01)
    t2_a = np.where(diag_00_11, i00, i01)
    t2_b = np.where(diag_00_11, i11, i10)
    t2_c = np.where(diag_00_11, i01, i11)

    tris = np.concatenate(
        [
            np.stack([t1_a, t1_b, t1_c], axis=-1).reshape(-1, 3),
            np.stack([t2_a, t2_b, t2_c], axis=-1).reshape(-1, 3),
        ],
        axis=0,
    )

    zz_flat = zz.reshape(-1)
    tri_d = zz_flat[tris]  # (M, 3)
    d_min = tri_d.min(axis=1)
    d_max = tri_d.max(axis=1)

    keep = (d_max / np.clip(d_min, 1e-4, None)) <= discont_ratio
    if max_depth_clip is not None:
        keep &= d_max <= float(max_depth_clip)

    total_candidate_tris = int(len(tris))
    tris_kept = tris[keep]
    pruned_tris = total_candidate_tris - int(len(tris_kept))

    # Compact vertices (drop isolated vertices whose triangles were all pruned)
    used_verts, inv_idx = np.unique(tris_kept.reshape(-1), return_inverse=True)
    tris_compact = inv_idx.reshape(-1, 3)
    verts_out = P_w[used_verts]
    colors_out = colors.reshape(-1, 3)[used_verts]
    uvs_out = uv_grid.reshape(-1, 2)[used_verts]

    # Write companion .mtl linking the reference image via portable relative path
    mtl_path = out_obj.with_suffix(".mtl")
    try:
        tex_ref = Path(os.path.relpath(image_path.resolve(), out_obj.resolve().parent)).as_posix()
    except ValueError:
        tex_ref = Path(image_path).resolve().as_posix()

    mtl_lines = [
        "# ref2layout material",
        "newmtl RefProjection",
        "Ka 0.000 0.000 0.000",
        "Kd 1.000 1.000 1.000",
        "Ks 0.000 0.000 0.000",
        "d 1.0",
        f"map_Kd {tex_ref}",
    ]
    mtl_path.write_text("\n".join(mtl_lines) + "\n", encoding="utf-8")

    # Write OBJ with vertices (+ RGB vertex colors), UVs, and faces
    lines = [
        "# ref2layout metric 3D blocking mesh (X-right, Y-forward, Z-up, ground at Z=0)",
        f"mtllib {mtl_path.name}",
        "o Ref_Blocking_Mesh",
    ]
    for (x, y, z), (r, g, b) in zip(verts_out, colors_out):
        lines.append(f"v {x:.5f} {y:.5f} {z:.5f} {r:.4f} {g:.4f} {b:.4f}")
    for u_val, v_val in uvs_out:
        lines.append(f"vt {u_val:.6f} {v_val:.6f}")
    lines.append("usemtl RefProjection")
    lines.append("s off")
    for a, b, c in tris_compact + 1:
        lines.append(f"f {a}/{a} {b}/{b} {c}/{c}")

    out_obj.write_text("\n".join(lines) + "\n", encoding="utf-8")

    bbox_min = verts_out.min(axis=0).tolist() if len(verts_out) else [0.0, 0.0, 0.0]
    bbox_max = verts_out.max(axis=0).tolist() if len(verts_out) else [0.0, 0.0, 0.0]

    return {
        "grid_resolution": [gw, gh],
        "vertices": int(len(verts_out)),
        "triangles": int(len(tris_compact)),
        "pruned_discontinuity_triangles": pruned_tris,
        "pruned_ratio": round(pruned_tris / max(total_candidate_tris, 1), 4),
        "discont_ratio_threshold": discont_ratio,
        "world_bbox_min_m": [round(float(v), 3) for v in bbox_min],
        "world_bbox_max_m": [round(float(v), 3) for v in bbox_max],
        "obj_path": str(out_obj.resolve()),
        "mtl_path": str(mtl_path.resolve()),
    }
