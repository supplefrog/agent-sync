"""Unseen 3D landmarks and degeneracy checks; run in the optional OpenCV environment."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_stereo_layout import estimate, make_layout


def _solve_layout():
    rng = np.random.default_rng(12)
    points = rng.uniform([-1.5,-.9,4], [1.5,.9,9], (150, 3))
    def project(x):
        return x[:, :2]/x[:, 2:]*540 + [480, 270]
    def solve(b):
        rows = np.column_stack((project(points), project(b)))
        return estimate(rows, [(960,540)]*2, [36*540/960]*2)
    result = solve(points - [1., 0., 0.])
    np.testing.assert_allclose(result["camera_world"][1], np.eye(4)+np.eye(4,k=3), atol=1e-3)
    xyz = points * [1, -1, -1]
    distances = np.linalg.norm(np.array(result["vertices"])[:,None,:] - xyz, axis=-1)
    assert np.max(distances.min(axis=1)) < .01
    # A shifted principal point in each camera, with independent x and y offsets.
    centers = np.array([[457., 260.], [513., 292.]])
    row = np.column_stack((project(points), project(points-[1., .1, 0.])))
    row += (centers - [480, 270]).ravel()
    moved = estimate(row, [(960, 540)]*2, [36*540/960]*2, np.hypot(1., .1),
                     principal=centers, refine=True)
    np.testing.assert_allclose(np.array(moved["camera_world"])[1, :3, 3], [1., -.1, 0.], atol=1e-3)
    for b in [points, points-[.01,0,0]]:
        try:
            solve(b)
        except ValueError:
            continue
        raise AssertionError("Accepted degenerate pair")
    points[:, 2] = 6.
    shifted = points - [1., 0., 0.]
    shifted[:45] = rng.permutation(shifted[:45])
    try:
        solve(shifted)
    except ValueError:
        pass
    else:
        raise AssertionError("Accepted planar inliers among outliers")
    print("[PASS] Two-view position, unseen depth, coincident views, tiny baseline and planar outliers")
    return moved


def check_blender(layout):
    import bpy
    from bpy_extras.object_utils import world_to_camera_view
    scene = bpy.context.scene
    scene.render.resolution_x, scene.render.resolution_y = layout["sizes"][0]
    active = scene.camera
    collection = make_layout(bpy, layout)
    bpy.context.view_layer.update()
    assert scene.camera == active
    for i in range(2):
        cam = collection.objects[f"View {i+1}"]
        vertices = collection.objects["Triangulated landmarks"].data.vertices
        assert len(vertices) == len(layout["pairs"])
        for point, pair in zip(vertices, layout["pairs"]):
            u, v, z = world_to_camera_view(scene, cam, point.co)
            assert z > 0
            np.testing.assert_allclose([u*960, (1-v)*540], pair[2*i:2*i+2], atol=.01)
    print("[PASS] Reprojection through two real Blender cameras with lens shift")


def test_layout():
    from blender_preview import find_blender_executable
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)/"layout.json"
        path.write_text(json.dumps(_solve_layout()))
        subprocess.run([find_blender_executable(), "--factory-startup", "--disable-autoexec", "-b",
                        "--python-exit-code", "7", "-P", str(Path(__file__).resolve()), "--",
                        "--inside", str(path)], check=True)


if __name__ == "__main__":
    if "--inside" in sys.argv:
        check_blender(json.loads(Path(sys.argv[-1]).read_bytes()))
    else:
        test_layout()
