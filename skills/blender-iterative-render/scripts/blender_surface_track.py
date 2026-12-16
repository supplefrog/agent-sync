"""Exact world-space surface receipts for changing-topology caches. No persistent IDs needed."""
from hashlib import sha256

import numpy as np


def fingerprint(obj):
    """One evaluated Blender mesh; ignore shading, loose edges and custom attributes."""
    if obj.type != 'MESH' or not obj.data.polygons:
        raise ValueError("Expected a non-empty evaluated mesh surface")
    mesh = obj.data
    xyz = np.empty((len(mesh.vertices), 3), dtype=np.float32)
    mesh.vertices.foreach_get('co', xyz.ravel())
    matrix = np.asarray(obj.matrix_world, dtype=np.float32)
    xyz = xyz @ matrix[:3, :3].T + matrix[:3, 3]
    if not np.isfinite(xyz).all():
        raise ValueError("Non-finite world coordinates")
    xyz[xyz == 0] = 0  # normalize negative zero
    corners = np.empty(len(mesh.loops), dtype=np.int32)
    sizes = np.empty(len(mesh.polygons), dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", corners)
    mesh.polygons.foreach_get("loop_total", sizes)
    faces = sha256(sizes)
    faces.update(corners)
    return dict(vertices=len(xyz), faces=len(sizes), corners=len(corners),
                bounds=[xyz.min(axis=0).tolist(), xyz.max(axis=0).tolist()],
                positions=sha256(xyz).hexdigest(), topology=faces.hexdigest())


def record(bpy, obj, frames):
    """Visit baked frames on the active scene and restore time. Compare receipts as dicts."""
    scene = bpy.context.scene
    original = scene.frame_current, scene.frame_subframe
    rows = []
    try:
        for frame in frames:
            if not isinstance(frame, int) or (rows and frame <= rows[-1]['frame']):
                raise ValueError("Pass increasing integer frame numbers")
            scene.frame_set(frame)
            current = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
            rows.append(dict(frame=frame, **fingerprint(current)))
    finally:
        scene.frame_set(original[0], subframe=original[1])
    if not rows:
        raise ValueError("No frame samples")
    return dict(fps=scene.render.fps/scene.render.fps_base, samples=rows)
