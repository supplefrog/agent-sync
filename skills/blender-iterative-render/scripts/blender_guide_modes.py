"""Planar secondary motion: shared damped modes + length-preserving tail turns."""
import numpy as np


def oscillator(acceleration, omega, damping, gain, dt):
    """Base excitation in seconds. omega = 2*pi*Hz. One row per substep; rest initially."""
    a = np.asarray(acceleration, dtype=float)
    if not a.ndim or len(a) < 2 or not np.isfinite(a).all() or not np.isfinite(dt) or dt <= 0:
        raise ValueError("Supply finite acceleration samples and a positive time step")
    w, d, g = (np.broadcast_to(np.asarray(x, float), a.shape[1:]) for x in (omega, damping, gain))
    if (not np.isfinite([w, d, g]).all() or (w <= 0).any() or (d < 0).any()
            or (w*dt >= .30).any() or (2*d*w*dt >= 1).any()):
        raise ValueError("Check frequency, damping and gain, or use finer substeps")
    x = np.zeros_like(w)
    v = x.copy()
    out = np.empty_like(a)
    for i, value in enumerate(a):
        v += dt*(-g*value - w*w*x - 2*d*w*v)
        x += dt*v
        out[i] = x
    return out


def turn_segments(points, angles):
    """Rotate local XY edge vectors, preserving Z, roots and lengths. Zero angles pin the base."""
    p = np.asarray(points, dtype=float)
    if (p.ndim != 3 or p.shape[2] != 3 or p.shape[1] < 2 or not np.isfinite(p).all()
            or not np.isfinite(angles).all()):
        raise ValueError("Use finite strand x point x XYZ coordinates and angles")
    out = p.copy()
    z = p[:,:,0] + 1j*p[:,:,1]
    rotation = np.broadcast_to(angles, (len(p), p.shape[1]-1))
    delta = np.diff(z, axis=1) * np.expm1(1j*rotation)
    q = z[:,1:]+np.cumsum(delta, axis=1)
    out[:,1:,0], out[:,1:,1] = q.real, q.imag
    return out
