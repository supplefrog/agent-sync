"""Dimensionless aperture compositing; no Blender dependencies."""
from math import isfinite


def aperture(rest, offset, seal):
    """Return a bounded gap. Apply closure to the posed opening, not the bind pose.

    rest: gap in [0,1] at bind. offset: signed, same units. seal: [0,1].
    The caller supplies spatial falloff and the split between opposing edges.
    """
    if not all(map(isfinite, (rest, offset, seal))) or not (0 <= rest <= 1 and 0 <= seal <= 1):
        raise ValueError("invalid aperture controls")
    return max(0., min(1., rest + offset)) * (1. - seal)


def seam_errors(gaps, sealed, tolerance=1e-5):
    """Signed samples along opposing boundaries. Return (penetration, seal leak)."""
    gaps = list(gaps)
    if not gaps or not all(map(isfinite, [*gaps, tolerance])) or tolerance < 0:
        raise ValueError("empty or invalid seam")
    return min(gaps) < -tolerance, sealed and max(gaps) > tolerance
