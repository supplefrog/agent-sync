"""Measure texel anisotropy on evaluated triangles; does not guess shader mappings."""
from __future__ import annotations

import numpy as np


def inspect(xyz, uv, image_size, threshold=4.):
    """Triangle corners in world space and UV, with the actual map width and height."""
    p = np.asarray(xyz, dtype=float)
    t = np.asarray(uv, dtype=float)
    size = np.asarray(image_size, dtype=float)
    if (p.ndim != 3 or p.shape[1:] != (3,3) or not len(p) or t.shape != (*p.shape[:2],2)
            or not np.isfinite(p).all() or not np.isfinite(t).all() or size.shape != (2,)
            or not np.isfinite(size).all() or size.min() <= 0 or not np.isfinite(threshold) or threshold <= 1):
        raise ValueError("Use finite triangle corners, positive pixel dimensions and ratio > 1")
    a, b = p[:,1]-p[:,0], p[:,2]-p[:,0]
    u, v = (t[:,1]-t[:,0])*size, (t[:,2]-t[:,0])*size
    ab = np.linalg.norm(np.cross(a,b), axis=1)
    det = u[:,0]*v[:,1] - u[:,1]*v[:,0]
    live = ab > 1.e-15
    valid = live & (np.abs(det)>1.e-12)
    # X,Y lie in the surface tangent plane, measured in world units per one texel.
    x = a[valid]*v[valid,1,None] - b[valid]*u[valid,1,None]
    y = b[valid]*u[valid,0,None] - a[valid]*v[valid,0,None]
    J = np.stack([x,y], axis=2) / det[valid,None,None]
    s = np.linalg.svd(J, compute_uv=False)
    ratio = s[:,0]/np.maximum(s[:,1], 1.e-20)
    stretched = np.flatnonzero(valid)[ratio>=threshold]
    areas = ab[valid]
    order = np.argsort(ratio)
    total = areas.sum()
    stats = dict(triangles=len(p), degenerate_geometry=int((~live).sum()),
                 collapsed_uv=int((live & ~valid).sum()), flipped=int((valid & (det<0)).sum()),
                 over_threshold=int(len(stretched)), threshold=float(threshold))
    if total:
        cut = np.searchsorted(np.cumsum(areas[order]), .95*total)
        worst = int(np.flatnonzero(valid)[order[-1]])
        stats.update(area_p95=float(ratio[order[cut]]), worst_ratio=float(ratio.max()),
                     worst_triangle=worst, worst_center=p[worst].mean(axis=0).tolist(),
                     stretched_area_fraction=float(ab[stretched].sum()/total))
    return stats


def evaluated(obj, depsgraph, image_size, *, layer=None, threshold=4.):
    """Read one evaluated mesh, including object scale. Does not edit the artist mesh."""
    o = obj.evaluated_get(depsgraph)
    mesh = o.to_mesh()
    try:
        if not mesh:
            raise ValueError("No evaluated mesh")
        uv = mesh.uv_layers.get(layer) if layer else mesh.uv_layers.active
        if uv is None:
            raise ValueError("No requested UV layer; check actual coordinate source")
        mesh.calc_loop_triangles()
        points = np.empty(len(mesh.vertices)*3, dtype="f")
        mesh.vertices.foreach_get("co", points)
        tex = np.empty(len(uv.data)*2, dtype="f")
        uv.data.foreach_get("uv", tex)
        ids = np.empty(len(mesh.loop_triangles)*3, dtype="i")
        mesh.loop_triangles.foreach_get("vertices", ids)
        loops = np.empty_like(ids)
        mesh.loop_triangles.foreach_get("loops", loops)
        m = np.array(o.matrix_world)
        corners = points.reshape(-1,3)[ids.reshape(-1,3)] @ m[:3,:3].T + m[:3,3]
        stats = inspect(corners, tex.reshape(-1,2)[loops.reshape(-1,3)], image_size, threshold)
        if "worst_triangle" in stats:
            stats["evaluated_face"] = mesh.loop_triangles[stats["worst_triangle"]].polygon_index
        return dict(name=obj.name, layer=uv.name, **stats)
    finally:
        o.to_mesh_clear()
