"""Read evaluated motion together, once per frame. No renders or scene writes."""
from __future__ import annotations

import re
import time
from pathlib import Path


def _point(obj, track):
    import numpy as np

    if track["bone"] is not None:
        if obj.type != "ARMATURE":
            raise ValueError(f"{obj.name} is not an armature")
        return np.array(obj.matrix_world @ obj.pose.bones[track["bone"]].tail)
    index = track["vertex"]
    if index is not None:
        if obj.type != "MESH" or not 0 <= index < len(obj.data.vertices):
            raise ValueError(f"Invalid evaluated vertex {index} for {obj.name}")
        count = len(obj.data.vertices)
        if track.setdefault("vertex_count", count) != count:
            raise ValueError(f"Vertex count changed for {obj.name}")
        return np.array(obj.matrix_world @ obj.data.vertices[index].co)
    if obj.type != "MESH":
        return np.array(obj.matrix_world.translation)
    mesh = obj.data  # evaluated mesh, including baked deformation
    count = len(mesh.vertices)
    if not count:
        raise ValueError(f"{obj.name} has no evaluated vertices")
    co = np.empty((count, 3), dtype=np.float32)
    mesh.vertices.foreach_get("co", co.ravel())
    mat = np.asarray(obj.matrix_world)
    return mat[:3, :3] @ co.mean(axis=0, dtype=np.float64) + mat[:3, 3]


def _project(matrix, xyz, size):
    import numpy as np

    x, y, z, w = matrix @ np.append(xyz, 1.0)
    if w <= 0 or abs(z) > w:
        return None
    return np.array(((1+x/w)*size[0]/2, (1-y/w)*size[1]/2))


def scan(bpy, args, sha256):
    import numpy as np
    from blender_diagnostics import WorldBVHProxy, aabb_disjoint, eval_world_aabb

    t0 = time.perf_counter()
    scene = bpy.context.scene
    source = Path(bpy.data.filepath)
    if not source.is_file() or Path(args.out).suffix.lower() != ".json":
        raise ValueError("Use a saved scene and a JSON output file")
    target = Path(args.out)
    if target.exists() and any(target.samefile(path) for path in (source, args.video) if path):
        raise ValueError("Use a new output path, not a scan input")
    digest = sha256(source)
    video_digest = sha256(Path(args.video)) if args.video else None
    match = re.fullmatch(r"(-?\d+)-(-?\d+)", args.range)
    if not match or int(match[1]) >= int(match[2]):
        raise ValueError("Expected at least two frames, e.g. --range 40-111")
    first, last = map(int, match.groups())
    tracks = [dict(object=name, bone=None, vertex=None, rows=[]) for name in args.object]
    tracks.extend(dict(object=name, bone=bone, vertex=None, rows=[]) for name, bone in args.bone)
    tracks.extend(dict(object=name, bone=None, vertex=int(v), rows=[]) for name, v in args.vertex)
    pairs = args.overlap
    if not tracks and not pairs:
        raise ValueError("Select --object, --vertex, --bone or --overlap")
    paired = {x for p in pairs for x in p}
    objects = {n: scene.objects[n] for n in {t["object"] for t in tracks} | paired}
    for a, b in pairs:
        if a == b or any(objects[x].type != "MESH" for x in (a, b)):
            raise ValueError("Overlap requires two distinct meshes")
    r = scene.render
    if r.use_border or r.use_multiview:
        raise ValueError("Use a full-frame mono camera")
    size = [max(1, int(v * r.resolution_percentage / 100)) for v in (r.resolution_x, r.resolution_y)]
    warnings = set()
    for obj in objects.values():
        if obj.name not in bpy.context.view_layer.objects:
            raise ValueError(f"{obj.name} is excluded from the current view layer")
        for mod in obj.modifiers:
            if mod.show_viewport != mod.show_render or (mod.type == 'SUBSURF' and mod.levels != mod.render_levels):
                warnings.add(f"{obj.name}/{mod.name} differs between viewport and render")
            if mod.type in {'CLOTH', 'SOFT_BODY'} and not mod.point_cache.is_baked:
                raise ValueError(f"Bake {obj.name}/{mod.name} before motion-scan")
    overlaps = [{"objects": p, "frames": []} for p in pairs]
    saved = scene.frame_current, scene.frame_subframe
    previous = [None] * len(tracks)
    camera_name = None
    cameras = []
    try:
        with WorldBVHProxy(bpy) as proxy:
            for f in range(first, last + 1):
                scene.frame_set(f)
                dg = bpy.context.evaluated_depsgraph_get()
                if not scene.camera:
                    raise ValueError("Scene needs an active camera")
                cam = scene.camera.evaluated_get(dg)
                if cam.data.type not in {'PERSP', 'ORTHO'} or camera_name not in (None, cam.name):
                    raise ValueError("Scan one continuous perspective or orthographic shot")
                camera_name = cam.name
                projection = cam.calc_matrix_camera(
                    dg, x=size[0], y=size[1], scale_x=r.pixel_aspect_x, scale_y=r.pixel_aspect_y)
                pose = cam.matrix_world.normalized()
                matrix = np.asarray(projection @ pose.inverted())
                cameras.append(dict(frame=f, world=np.asarray(pose).tolist(),
                                    projection=np.asarray(projection).tolist(),
                                    lens_mm=cam.data.lens if cam.data.type == "PERSP" else None))
                if not np.isfinite(matrix).all():
                    raise ValueError(f"Non-finite camera at frame {f}")
                for i, track in enumerate(tracks):
                    obj = objects[track["object"]].evaluated_get(dg)
                    xyz = _point(obj, track)
                    if not np.isfinite(xyz).all():
                        raise ValueError(f"Non-finite motion at frame {f}")
                    px = _project(matrix, xyz, size)
                    # Hold the camera at f to isolate subject displacement from the camera move.
                    frozen = None if previous[i] is None else _project(matrix, previous[i], size)
                    delta = None if px is None or frozen is None else (px - frozen).round(4).tolist()
                    track["rows"].append(dict(frame=f, world=xyz.round(7).tolist(),
                                              px=None if px is None else px.round(4).tolist(),
                                              subject_dpx=delta, hide_render=bool(obj.hide_render)))
                    previous[i] = xyz
                bounds = {name: eval_world_aabb(objects[name], dg) for name in paired}
                trees = {}
                for item in overlaps:
                    a, b = item["objects"]
                    if aabb_disjoint(*bounds[a], *bounds[b]):
                        continue
                    for name in (a, b):
                        if name not in trees:
                            trees[name] = proxy.build(objects[name], dg, use_triangles=True)
                    if trees[a].overlap(trees[b]):
                        item["frames"].append(f)
    finally:
        scene.frame_set(saved[0], subframe=saved[1])
    if sha256(source) != digest or (args.video and sha256(Path(args.video)) != video_digest):
        raise ValueError("Source changed during scan")
    return dict(mode="motion-scan", blend_sha256=digest, video_sha256=video_digest,
                build_id=str(scene.get("build_id", "")),
                blender=bpy.app.version_string, camera=camera_name, cameras=cameras, size=size, fps=r.fps / r.fps_base,
                first=first, last=last, warnings=sorted(warnings), tracks=tracks, overlaps=overlaps,
                elapsed_sec=round(time.perf_counter() - t0, 3))
