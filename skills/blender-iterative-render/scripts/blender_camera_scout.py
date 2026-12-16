"""Reproject motion-scan world points under trial cameras. Pure NumPy; never a visibility test."""
from __future__ import annotations

import numpy as np


def _xyz_basis(angles):
    """Blender XYZ Euler (radians): columns are world right, up and backward."""
    x, y, z = np.asarray(angles, dtype=float).T
    a, b, c = np.cos([x, y, z])
    u, v, w = np.sin([x, y, z])
    return np.stack([b*c, c*v*u-a*w, c*v*a+u*w,
                     b*w, w*v*u+a*c, w*v*a-u*c,
                     -v, b*u, b*a], axis=-1).reshape(-1, 3, 3)


class CameraScout:
    """One continuous shot. Supply absolute world poses, not local transforms of a parented rig."""

    def __init__(self, scan):
        self.frames = range(scan["first"], scan["last"]+1)
        cameras = scan.get("cameras", [])
        tracks = scan["tracks"]
        if not tracks or any([r["frame"] for r in rows] != list(self.frames)
                             for rows in [cameras, *(t["rows"] for t in tracks)]):
            raise ValueError("Re-run motion-scan with camera samples and at least one complete track")
        world = np.array([c["world"] for c in cameras])
        self.locations = world[:, :3, 3]
        self._rotation = world[:, :3, :3]
        self._projection = np.array([c["projection"] for c in cameras])
        self._lenses = np.array([c["lens_mm"] for c in cameras], dtype=float)
        self.size = np.array(scan["size"])
        self._points = np.array([[r["world"] for r in t["rows"]] for t in tracks]).transpose(1, 0, 2)

    def project(self, *, location=None, rotation_xyz=None, lens_mm=None):
        """Return [frame, track, xy] in top-left scene pixels. Clipped depth => NaN; offscreen XY kept."""
        n = len(self.frames)
        pos = self.locations if location is None else np.broadcast_to(location, (n, 3))
        basis = self._rotation if rotation_xyz is None else _xyz_basis(np.broadcast_to(rotation_xyz, (n, 3)))
        proj = self._projection.copy()
        if lens_mm is not None:
            focal = np.broadcast_to(lens_mm, (n,))
            if not np.isfinite(focal + self._lenses).all() or np.any(focal <= 0):
                raise ValueError("Lens overrides require a perspective camera and positive finite millimeters")
            # Keep film gate, shift, pixel aspect and clipping planes from Blender.
            proj[:, :2, :2] *= (focal / self._lenses)[:, None, None]
        if not np.isfinite(pos).all() or not np.isfinite(basis).all():
            raise ValueError("Non-finite camera pose")
        local = (self._points - pos[:, None, :]) @ np.linalg.inv(basis).transpose(0, 2, 1)
        clip = local @ proj[:, :, :3].transpose(0, 2, 1) + proj[:, None, :, 3]
        w = clip[:, :, 3]
        depth = np.where((w > 0) & (abs(clip[:, :, 2]) <= w), w, np.nan)
        return self.size / 2 * (1 + clip[:, :, :2] / depth[:, :, None] * [1, -1])
