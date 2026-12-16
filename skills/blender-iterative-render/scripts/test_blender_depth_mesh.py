"""Stereo regressions: rectified translation, blanks, handedness and holes."""
import numpy as np

from blender_depth_mesh import disparity, surface


def test_mesh():
    rng = np.random.default_rng(22)
    a = rng.integers(0, 256, (120, 304), dtype=np.uint8)
    b = np.roll(a, -12, axis=1)
    b[:, 121:171] = 100
    for normalize in (False, True):
        raw, d = disparity(a, b, 32, normalize=normalize)
        patch = d[:, 50:105]
        assert np.isfinite(patch).mean() > .9 and np.nanmax(abs(patch-12)) < .5
        assert np.isfinite(d).sum() <= np.isfinite(raw).sum()
        # A flat occluder can still fool both matches. Require a large drop vs. one direction.
        assert np.isfinite(d[:, 145:174]).sum()*4 < np.isfinite(raw[:, 145:174]).sum()

    d = np.full((21, 25), 12., dtype='f')
    d[:, 9] = np.nan
    d[:, 15:] = 26.
    for step in (1, 2, 4):
        xyz, uv, f = surface(d, fx=240, baseline=.2, principal=(12, 10), offset=4, step=step)
        p = xyz[f]
        assert len(p) and np.all(np.ptp(p[:, :, 2], axis=1) < 1e-5)
        assert np.all(np.cross(p[:,1]-p[:,0], p[:,2]-p[:,0])[:,2] > 0)
        u = uv[f, 0]*25
        assert not np.any((u.min(axis=1)<9.5) & (u.max(axis=1)>9.5))
        np.testing.assert_allclose(-xyz[:, 2].min(), 3.)
        np.testing.assert_allclose(12-240*xyz[:,0]/xyz[:,2], uv[:,0]*25, atol=1e-5)
    print("[PASS] Rectified depth, occlusion rejection, front normals, shifted intrinsics and holes")


if __name__ == "__main__":
    test_mesh()
