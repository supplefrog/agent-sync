"""Source-only contact detection, moving support space, ramps and invalid cases."""
import numpy as np
from blender_plant import candidates, pin


def test_plants():
    # Two different planted poses, with a still but lifted foot in between.
    src = np.zeros((29, 3))
    src[8:20, 2] = .2
    src[20:, 0] = 1.
    belt = np.arange(len(src))[:, None] * [.1, 0, 0]
    kwargs = dict(fps=50., max_z=.02, max_speed=.1, min_frames=5)
    spans = candidates(src, **kwargs)
    assert spans == [(0, 8), (20, 29)]
    assert not candidates(src + belt, **kwargs)
    target = src.copy()
    target[:, 0] += .01*np.arange(len(target))
    delta = pin(target, spans, blend=3, contact_z=.02)
    fixed = target + delta
    for a, b in spans:
        np.testing.assert_allclose(np.ptp(fixed[a:b], axis=0), 0., atol=1e-12)
        np.testing.assert_allclose(fixed[a:b, 2], .02)
    assert np.all(delta[11:17] == 0)
    assert np.all(np.diff(abs(delta[7:12, 0])) < 0)
    for bad in ([(0, 11), (15, 20)], [(11, 40)], [(10, 9)], [(3, 4)]):
        try:
            pin(target, bad, blend=3)
        except ValueError:
            continue
        raise AssertionError(f"Unsafe plant: {bad}")
    print("[PASS] Moving support, planted drift, airborne holds, ease-out and unsafe spans")


if __name__ == "__main__":
    test_plants()
