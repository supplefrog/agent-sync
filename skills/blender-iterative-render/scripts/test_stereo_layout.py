"""Unseen 3D landmarks and degeneracy checks; run in the optional OpenCV environment."""
import numpy as np
from blender_stereo_layout import estimate


def test_layout():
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


if __name__ == "__main__":
    test_layout()
