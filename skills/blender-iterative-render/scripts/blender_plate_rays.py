"""Blender-only worker: lift image features onto evaluated surfaces at the source frame."""
import json
import sys
from pathlib import Path

import bpy
from mathutils import Vector


def main(request, result):
    spec = json.loads(request.read_bytes())
    scene = bpy.context.scene
    scene.frame_set(spec["frame"])
    r = scene.render
    dg = bpy.context.evaluated_depsgraph_get()
    cam = scene.camera.evaluated_get(dg)
    w, h = spec["size"]
    if (cam.data.type != "PERSP" or r.use_border or r.use_multiview or
            r.pixel_aspect_x != r.pixel_aspect_y or abs(w*r.resolution_y/r.resolution_x-h) > 1):
        raise ValueError("Match the master to an uncropped square-pixel perspective render")
    inv = (cam.calc_matrix_camera(dg, x=w, y=h) @ cam.matrix_world.normalized().inverted()).inverted()
    eye = cam.matrix_world.translation
    hits = []
    for i, (x, y) in enumerate(spec["xy"]):
        p = inv @ Vector((2*x/w-1, 1-2*y/h, 0, 1))
        found, world, _, _, ob, _ = scene.ray_cast(dg, eye, (p.xyz/p.w-eye).normalized())
        if found and not ob.hide_render and ob.original.name not in spec["exclude"]:
            hits.append([i, *world])
    result.write_text(json.dumps(hits, allow_nan=False), encoding="utf8")


if __name__ == "__main__":
    main(*map(Path, sys.argv[sys.argv.index("--")+1:]))
