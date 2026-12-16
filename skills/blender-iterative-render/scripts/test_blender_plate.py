"""Run with the optional host OpenCV environment: python -B test_blender_plate.py."""
import json
from pathlib import Path
import subprocess
import tempfile

import cv2
import numpy as np

import blender_plate_fit as fit
import blender_plate_track as track
import blender_preview as bp


def rejected(fn):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError("Expected rejection")


def test_geometry():
    cv2.setNumThreads(2)
    rng = np.random.default_rng(42)
    xyz = rng.uniform([-1.9, -1.3, -1], [1.9, 1.3, 1], (180, 3))
    K = np.array([[740., 0, 480], [0, 740., 270], [0, 0, 1.]])
    r, t = np.array([.15, .22, -.18]), np.array([.17, .04, 6.])
    uv = cv2.projectPoints(xyz, r, t, K, None)[0][:, 0]
    rows = np.column_stack([xyz, uv])
    rows[::9, 3:] += 42  # plausible but wrong correspondences
    solution = fit.solve(rows, [960, 540])
    assert abs(solution["lens_mm"] - 27.75) < .01
    pose = np.array(solution["matrix_world"])
    local = (xyz-pose[:3, 3]) @ pose[:3, :3]
    projected = local[:, :2] / -local[:, 2:] * [740., -740.] + [480, 270]
    assert np.max(abs(projected-uv)) < .01
    assert solution["holdout"]["median_px"] < .01
    assert fit.solve(rows, [960, 540], 27.75)["lens_mm"] == 27.75
    rejected(lambda: fit.solve(rows[:8], [960, 540]))
    rejected(lambda: fit.solve(np.vstack([rows, rows[0]]), [960, 540]))
    plane = rows.copy()
    plane[:, 2] = 0
    rejected(lambda: fit.solve(plane, [960, 540]))
    bad = rows.copy()
    holdout = np.random.default_rng(47).permutation(len(rows))[:len(rows)//5]
    bad[holdout, 3:] += 50
    rejected(lambda: fit.solve(bad, [960, 540]))
    print("[PASS] Pose, lens, Blender conventions, outliers, planar/underspecified and held-out failures")
    return solution


def test_keys(pose):
    t = np.arange(17)
    ideal = np.repeat(np.array(pose)[None, :, :], len(t), axis=0)
    ideal[:, 0, 3] += .01*t**2
    np.testing.assert_allclose(track.smooth_path(ideal, 7), ideal, atol=1e-10)
    noisy = ideal.copy()
    noisy[:, 0, 3] += .01 * (-1.)**t
    clean = track.smooth_path(noisy, 7)
    assert np.linalg.norm(clean-ideal) < np.linalg.norm(noisy-ideal)/2
    rejected(lambda: track.smooth_path(noisy, 6))
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root/"keys.json").write_text(json.dumps(clean.tolist()))
        module = root/"probe.py"
        module.write_text("""
import bpy, sys, json
from pathlib import Path
import numpy as np
sys.path.insert(0,sys.argv[-1])
from blender_plate_track import make_camera
s = bpy.context.scene
original = s.camera
poses = json.loads(Path(__file__).with_name("keys.json").read_bytes())
cam = make_camera(bpy, dict(size=[960,540], lens_mm=27.75, poses=poses,
                            first=40, fps=s.render.fps/s.render.fps_base))
assert cam != original and original == s.camera
for f, pose in enumerate(poses,40):
    s.frame_set(f)
    np.testing.assert_allclose(np.array(cam.matrix_world), pose, atol=1e-5)
""")
        subprocess.run([bp.find_blender_executable(), "--factory-startup", "--disable-autoexec", "-b",
                        "--python-exit-code", "7", "-P", str(module), "--", str(Path(__file__).parent.resolve())],
                       check=True, stdout=subprocess.DEVNULL)
    print("[PASS] Smoothing, correct per-frame Blender keys, original active camera preserved")


if __name__ == "__main__":
    test_keys(test_geometry()["matrix_world"])
