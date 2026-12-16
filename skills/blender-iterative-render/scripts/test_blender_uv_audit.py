"""Aspect correction, rotated skew, collapsed UVs and mirrored islands."""
import numpy as np
from blender_uv_audit import inspect


def test_uv():
    uv = np.array([[[0.,0],[1,0],[0,1]]])
    xyz = np.array([[[0.,0,0],[2,0,0],[0,1,0]]])
    assert inspect(xyz, uv, (2048,1024))["area_p95"] == 1.
    result = inspect(np.repeat(xyz, 2, axis=0), np.vstack((uv,uv*[-1,1])), (1000,2000))
    assert result["flipped"] == 1 and result["stretched_area_fraction"] == 1.
    assert inspect(xyz, uv*0, (1,1))["collapsed_uv"] == 1
    assert inspect(xyz*0, uv, (1,1))["degenerate_geometry"] == 1
    xyz[0,2,0] = 7.
    skew = inspect(xyz, uv, (1,1))
    assert skew["worst_ratio"] > 24 and skew["over_threshold"] == 1
    print("[PASS] Non-square texel aspect, skew, mirrored and collapsed geometry")


if __name__ == "__main__":
    test_uv()
