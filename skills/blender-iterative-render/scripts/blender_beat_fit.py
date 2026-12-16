"""Fit shared beat times to measured motion without forcing a stop at every key."""
import numpy as np


def _ordered(values, gap):
    """Least-squares projection onto ordered positions with a common minimum separation."""
    offset = gap*np.arange(len(values))
    blocks = []
    for v in values-offset:
        blocks.append((v, 1))
        while len(blocks) > 1 and blocks[-2][0] > blocks[-1][0]:
            y, m = blocks.pop()
            x, n = blocks.pop()
            blocks.append(((x*n + y*m)/(n+m), n+m))
    return offset + np.repeat(*zip(*blocks))


def fit(samples, beats, *, first=1, separation=None):
    """Contiguous time × channel values. Return control data in input units and diagnostic RMS."""
    x = np.array(samples, dtype=float)
    if x.ndim != 2 or not x.shape[1] or not np.isfinite(x).all():
        raise ValueError("Use a finite frames-by-channels array")
    times = np.asarray(beats)
    if (times.ndim != 1 or times.dtype.kind not in "iu" or len(times) < 2 or times[0] != first or
            times[-1] != first+len(x)-1 or np.any(np.diff(times.astype(int)) < 3)):
        raise ValueError("Include both endpoints and at least two interior frames per interval")
    if separation is not None and (not np.isfinite(separation) or separation < 0 or
                                   np.any(np.diff(x[times-first], axis=1) < separation)):
        raise ValueError("Infeasible separation at a beat; inspect tracking or scale")
    keys = [dict(frame=int(f), value=x[f-first].tolist()) for f in times]
    predicted = x.copy()
    eased = x.copy()
    for j, (a, b) in enumerate(zip(times[:-1]-first, times[1:]-first)):
        t = np.linspace(0, 1, b-a+1)[:, None]
        fixed = x[a]*(1-t)**3 + x[b]*t**3
        basis = np.column_stack((3*t*(1-t)**2, 3*t**2*(1-t)))
        handles = np.linalg.lstsq(basis, x[a:b+1]-fixed, rcond=None)[0]
        if separation is not None:
            handles = np.stack([_ordered(row, separation) for row in handles])
        keys[j]["right"], keys[j+1]["left"] = handles.tolist()
        predicted[a:b+1] = fixed + basis @ handles
        eased[a:b+1] = x[a]+(x[b]-x[a])*t*t*(3-2*t)

    def rms(y):
        return float(np.sqrt(np.mean((y-x)**2)))
    return dict(keys=keys, fitted_rms=rms(predicted), ease_rms=rms(eased),
                worst_frame=int(first+np.abs(predicted-x).max(axis=1).argmax()))


def set_curve(curve, recipe, channel, scale=1., offset=0.):
    """Write only to a new empty FCurve. Use the same time axis on all ordered channels."""
    if curve.keyframe_points or curve.sampled_points or curve.modifiers or curve.lock:
        raise ValueError("Use an empty, unlocked curve without modifiers")
    keys = recipe["keys"]
    curve.keyframe_points.add(len(keys))
    for j, (point, key) in enumerate(zip(curve.keyframe_points, keys)):
        f = key["frame"]
        point.co = f, key["value"][channel]*scale+offset
        point.interpolation = "BEZIER"
        point.handle_left_type = point.handle_right_type = "FREE"
        for side, step in (("left", -1), ("right", 1)):
            if side in key:
                time = f + (keys[j+step]["frame"]-f)/3
                setattr(point, "handle_"+side, (time, key[side][channel]*scale+offset))
    curve.update()
