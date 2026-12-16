import numpy as np
from blender_guide_modes import oscillator, turn_segments


def test_guide():
    time = np.arange(960)/240
    a = np.zeros((len(time), 2))
    a[36:61] = [1., -1.]
    q = oscillator(a, 2*np.pi*2, .35, 1., 1/240.)
    np.testing.assert_allclose(q[:,0], -q[:,1])
    assert np.abs(q[0:35]).max() == 0. and q[60,0] < -.001 and abs(q[-1,0]) < 1e-6
    p = np.random.default_rng(1).normal(size=(6, 41, 3))
    angles = np.zeros((6,40))
    angles[:,16:] = 50*q[60,0]
    result = turn_segments(p, angles)
    np.testing.assert_array_equal(result[:,:17], p[:,:17])
    np.testing.assert_array_equal(result[:,:,2], p[:,:,2])
    def measure(x):
        return np.linalg.norm(np.diff(x, axis=1), axis=2)
    np.testing.assert_allclose(measure(result), measure(p), atol=1e-12)
    try:
        oscillator(a, 60., .3, 1., 1/24)
    except ValueError:
        pass
    else:
        raise AssertionError("Accepted an unstable time step")
    print("[PASS] Signed response, settling, root lock and segment lengths")


if __name__=="__main__":
    test_guide()
