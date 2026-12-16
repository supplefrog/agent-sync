"""Static retargeting for open skirts over an axis-aligned elliptical loft.
Coordinates in mm, Z up. Requires only NumPy. Deliberately not cloth physics.
"""
import numpy as np


def _cage(points, edges, clearance, steps):
    p = np.array(points, dtype=float)
    e = np.asarray(edges)
    if (p.ndim != 2 or p.shape[1] != 3 or not len(p) or not np.isfinite(p).all()
            or e.ndim != 2 or e.shape[1] != 2 or e.dtype.kind not in "iu"
            or not len(e) or np.min(e) < 0 or np.max(e) >= len(p)
            or not isinstance(steps, int) or steps < 1
            or not np.isfinite(clearance) or clearance < 0):
        raise ValueError("Use finite XYZ points and valid edge pairs, clearance and steps")
    if np.any(np.linalg.norm(p[e[:, 0]]-p[e[:, 1]], axis=1) < 1e-9):
        raise ValueError("Zero-length cage edges; repair first")
    return p, e.astype(int)


class Loft:
    """Cross sections in ascending z: [height, x radius, y radius, cx, cy]."""
    def __init__(self, sections):
        self.sections = s = np.array(sections, float)
        if (s.ndim!=2 or s.shape[1]!=5 or len(s)<2 or not np.isfinite(s).all()
                or (np.diff(s[:,0])<=0).any() or (s[:,1:3]<=0).any()):
            raise ValueError("invalid loft")

    def at(self, z):
        s = self.sections.T
        return np.stack([np.interp(z,s[0],r) for r in s[1:]],axis=-1)

    def radial(self, points):
        """Signed horizontal ray gap, NOT shortest distance. Inf outside caps."""
        z = points[:,2]
        sec = self.at(z)
        ray = points[:,:2]-sec[:,2:]
        lengths = np.linalg.norm(ray,axis=1)
        if (lengths<1e-9).any():
            raise ValueError("undefined radial vector on axis")
        ray /= lengths[:,None]
        gap = lengths-1/np.linalg.norm(ray/sec[:,:2],axis=1)
        gap[(z<self.sections[0,0])|(z>self.sections[-1,0])] = np.inf
        return gap,ray


def fit(points, edges, loft, clearance=4.5, steps=260, anchor=0.006):
    """Solve a projected graph diffusion for x/y displacement, retaining z.
    Positive gap constraint uses a supporting tangent plane of each ellipse
    at the original ray hit. Each iteration projects to that half-space.
    """
    p, edges = _cage(points, edges, clearance, steps)
    if not 0 <= anchor < .75:
        raise ValueError("anchor must be in [0, .75)")
    gap,ray = loft.radial(p)
    normal = ray / loft.at(p[:,2])[:,:2]**2
    normal /= np.linalg.norm(normal,axis=1,keepdims=True)
    lower = (clearance-gap) * (normal*ray).sum(1)
    i,j = np.concatenate([edges,edges[:,::-1]]).T
    weights = 1 / np.maximum(2, np.linalg.norm(p[i]-p[j],axis=1))
    weights /= np.bincount(i,weights,minlength=len(p))[i]
    d = np.zeros((len(p),2))
    for _ in range(steps):
        mean = np.column_stack([np.bincount(i,weights*d[j,k],minlength=len(p)) for k in [0,1]])
        d = 0.25*d + (0.75-anchor)*mean
        d += normal * np.maximum(0, lower - (d*normal).sum(1))[:,None]
    out = p.copy()
    out[:,:2] += d
    return out


def relax(points, rest, edges, loft, clearance=4.5, steps=750, memory=.001, exponent=1.5):
    """Project edge lengths toward source with a contact constraint on every step.

    Fixed z, weak attraction to the initial fitted pose. Includes caller-supplied
    shear diagonals if desired. Avoids dependency on SciPy or a fabric solver.
    """
    points, edges = _cage(points, edges, clearance, steps)
    rest, _ = _cage(rest, edges, clearance, steps)
    if rest.shape != points.shape or not 0 <= memory <= .1 or not 0 <= exponent <= 3:
        raise ValueError("Check rest shape, memory [0,.1] and exponent [0,3]")
    p = points.copy()
    gap, ray = loft.radial(points)
    normal = ray / loft.at(p[:,2])[:,:2]**2
    normal /= np.linalg.norm(normal,axis=1,keepdims=True)
    lower = (clearance-gap) * (normal*ray).sum(1)
    a,b = edges.T
    length = np.linalg.norm(rest[a]-rest[b],axis=1)
    weights = (16/length)**exponent
    degree = np.bincount(edges.ravel(),np.repeat(weights,2),minlength=len(p)).clip(.0001)
    for _ in range(steps):
        delta = p[a]-p[b]
        scale = length/np.maximum(1e-8,np.linalg.norm(delta,axis=1))-1
        for k in [0,1]:
            force = delta[:,k] * scale * weights
            corr = np.bincount(a,force,minlength=len(p))-np.bincount(b,force,minlength=len(p))
            p[:,k] += .85*corr/degree + memory*(points[:,k]-p[:,k])
        shift = ((p[:,:2]-points[:,:2])*normal).sum(1)
        p[:,:2] += normal*np.maximum(0,lower-shift)[:,None]
    return p


def report(p, rest, edges, loft):
    a,b = edges.T
    def length(v):
        return np.linalg.norm(v[a]-v[b],axis=1)
    e = np.abs(length(p)/length(rest)-1)*100
    gap = loft.radial(p)[0]
    return dict(inside=int((gap<0).sum()), min_radial_mm=round(float(gap.min()),3),
                edge_abs_p95_pct=round(float(np.percentile(e,95)),3),
                edge_abs_max_pct=round(float(e.max()),3),
                edge_abs_mean_pct=round(float(e.mean()),3))
