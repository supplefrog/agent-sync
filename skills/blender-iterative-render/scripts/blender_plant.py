"""Identify potential support intervals, then correct a chosen IK marker without changing swing timing."""
from __future__ import annotations

import numpy as np


def _track(values):
    p = np.asarray(values, dtype=float)
    if p.ndim != 2 or p.shape[1] != 3 or len(p) < 2 or not np.isfinite(p).all():
        raise ValueError("Use contiguous, finite XYZ positions")
    return p


def candidates(reference, fps, *, max_z, max_speed, min_frames):
    """Zero-based half-open ranges on a ground-relative, Z-up track. Tune per contact point."""
    p = _track(reference)
    if (not np.isfinite([fps, max_speed, max_z]).all() or min(fps, max_speed) <= 0
            or not isinstance(min_frames, int) or min_frames < 2):
        raise ValueError("Check fps, support height, speed and duration")
    speed = np.linalg.norm(np.diff(p, axis=0), axis=1)*fps
    low = p[:, 2] <= max_z
    still = (speed <= max_speed) & low[1:] & low[:-1]
    edges = np.flatnonzero(np.diff(np.r_[False, still, False]))
    return [(int(a), int(b+1)) for a, b in edges.reshape(-1, 2) if b+1-a >= min_frames]


def pin(marker, spans, *, blend, contact_z=None):
    """World-space offsets to add to a translation IK control with unchanged orientation.

    A drifting target marker is pinned to its median position during each selected interval.
    Ease out the residual at each boundary, not the foot's own travel in the air.
    """
    p = _track(marker)
    if (not isinstance(blend, int) or blend < 1 or
            (contact_z is not None and not np.isfinite(contact_z))):
        raise ValueError("Use a positive blend frame count and finite contact height")
    shift = np.zeros_like(p)
    end = -2*blend
    for a, b in spans:
        if (not all(isinstance(i, (int, np.integer)) for i in (a, b))
                or not 0 <= a < b-1 < len(p) or a-end < 2*blend):
            raise ValueError("Use ordered spans of at least two samples with room for both blends")
        anchor = np.median(p[a:b], axis=0)
        if contact_z is not None:
            anchor[2] = contact_z
        shift[a:b] = anchor-p[a:b]
        for edge, step in ((a, -1), (b-1, 1)):
            for k in range(1, blend+1):
                i = edge+step*k
                if 0 <= i < len(p):
                    u = k/(blend+1)
                    shift[i] = shift[edge]*(1-u)**2*(1+2*u)
        end = b
    return shift
