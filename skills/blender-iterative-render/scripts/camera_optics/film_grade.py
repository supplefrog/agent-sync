"""Bounded, invertible display-referred calibration. Only numpy required.

RGB logits decompose into one brightness coordinate and two chroma axes.
Each achromatic slice is moved by a strictly increasing C1 spline, then
translated and scaled within the slice. The inverse operates in reverse
order. Unlike a per-channel histogram match this cannot fold or clip the
RGB cube. Invertibility applies to the interior, before grain/quantization,
not to the display transform, halation or the image formation process.
"""
from dataclasses import dataclass, asdict
import numpy as np

LUMA = np.float32([.2126, .7152, .0722])
KNOTS = np.float32([-2.6, -1.25, 0., 1.55, 2.8, 4.6])
# Difference in blue vs red logits, with zero displacement along LUMA.
SPLIT = np.float32([-.5, (.2126 - .0722) / (2 * .7152), .5])
BANDS = {'shadows': (5, 25), 'midtones': (30, 70), 'highlights': (85, 98)}
PERCENTILES = (1, 5, 10, 25, 50, 75, 90, 95, 99, 99.9)


def luma(rgb):
    return rgb @ LUMA


def logit(rgb):
    x = np.clip(rgb, 1e-6, 1 - 1e-6)
    return np.log(x / (1 - x))


def sigmoid(x):
    return 1 / (1 + np.exp(-x))


def basis(x):
    t = np.clip((x[..., None] - KNOTS[:-1]) / np.diff(KNOTS), 0, 1)
    t = t*t*(3-2*t)
    return np.concatenate([1-t[..., :1], t[..., :-1]-t[..., 1:], t[..., -1:]], axis=-1)


def bands(rgb):
    y = luma(rgb)
    bounds = np.percentile(y, list(BANDS.values()))
    return [rgb[(y >= a) & (y <= b)] for a, b in bounds]


def br(pixels):
    if not pixels.size:
        return None
    r, _, b = pixels.mean(axis=0, dtype=np.float64)
    return float(b/r) if r > 1e-6 else None


def stats(rgb):
    y = luma(rgb)
    return {'luma_8bit': dict(zip(map(str, PERCENTILES), np.percentile(y*255, PERCENTILES).tolist())),
            'blue_over_red': dict(zip(BANDS, map(br, bands(rgb)))),
            'white_pixels': int((rgb.min(axis=2) >= 254.5/255).sum()),
            'black_pixels': int((rgb.max(axis=2) < .5/255).sum())}


@dataclass(frozen=True)
class Calibration:
    tone: tuple = (0.,)*len(KNOTS)
    split: tuple = (0.,)*len(KNOTS)
    saturation: float = 1.

    def __post_init__(self):
        for values, cap in ((self.tone, .85), (self.split, .32)):
            if len(values) != len(KNOTS) or not np.all(np.abs(values) <= cap):
                raise ValueError('Calibration exceeds safe offsets')
        # smoothstep has a maximum derivative of 1.5
        if np.any(np.abs(np.diff(self.tone)/np.diff(KNOTS)) > .42) or not .88 <= self.saturation <= 1.10:
            raise ValueError('Unsafe tone derivative or chroma gain')

    def parameters(self):
        return asdict(self)

    def apply(self, rgb, inverse=False):
        if self == Calibration():
            return rgb.copy()
        z = logit(rgb)
        y = luma(z)
        chroma = z-y[..., None]
        tone, split = np.float32(self.tone), np.float32(self.split)
        # Tabulation avoids allocating a full basis image per pass.
        x = np.linspace(KNOTS[0], KNOTS[-1], 8193, dtype='f')
        weights = basis(x)
        mapped = x + weights @ tone
        if inverse:
            # Extrapolate with unit slope outside the two end anchors.
            y = y - np.interp(y, mapped, weights @ tone).astype('f')
        bias = np.interp(y, x, weights @ split).astype('f')[..., None] * SPLIT
        if inverse:
            chroma = (chroma - bias)/self.saturation
        else:
            y = y + np.interp(y, x, weights @ tone).astype('f')
            chroma = chroma*self.saturation + bias
        return sigmoid(y[..., None]+chroma)


def fit(rgb, reference, *, no_warm_shift=False):
    """Fit once per shot on unregistered frames. Reuse the result across frames.
    When no_warm_shift=True, fits only the restrained tonal curve and saturation
    ceiling (leaving shadow/midtone color temperature neutral with zero warm cast).
    """
    if reference is None:
        return Calibration()
    src, ref = (a[::4, ::4].reshape(-1, 3) for a in (rgb, reference))
    # Fit quantiles in log odds rather than treating a dark stop as a light stop.
    qs = np.r_[np.arange(3, 99, 2), 99., 99.5]
    src_z, ref_z = logit(src), logit(ref)
    xs, xr = [np.percentile(luma(z), qs) for z in (src_z, ref_z)]
    if np.ptp(xs) < .1 or np.ptp(xr) < .1:
        return Calibration()
    w = basis(xs)
    ridge = np.diag([.9, .92, 1.4, .8, .6, 5.])
    tone = np.linalg.solve(w.T@w+ridge, w.T@np.clip(xr-xs, -.85, .85))
    limits = np.array([.65, .32, .24, .46, .52, .08])
    tone = np.clip(tone, -limits, limits)
    for i, width in enumerate(np.diff(KNOTS)):
        tone[i+1] = tone[i]+np.clip(tone[i+1]-tone[i], -.41*width, .41*width)
    def chroma(z):
        return np.percentile(np.ptp(z, axis=1), 70)
    gain = float(np.clip(1+.42*(chroma(ref_z)/max(chroma(src_z), .03)-1), .88 if no_warm_shift else .90, 1.00 if no_warm_shift else 1.07))
    # Fit the three temperature targets after tone/saturation. Avoid extrapolating
    # a near-white target into an extreme cast on bare emitters.
    base = Calibration(tuple(tone.tolist()), saturation=gain)
    if no_warm_shift:
        return base
    current = base.apply(src)
    target = [br(b) for b in bands(ref)]
    split = np.zeros(len(KNOTS))
    for _ in range(3):
        rows, delta = [], []
        for pixels, ratio in zip(bands(current), target):
            value = br(pixels)
            if not ratio or not value:
                continue
            z = luma(logit(pixels))
            orig = z - basis(z)@tone
            rows.append(basis(orig).mean(axis=0) * max(.15, 1-luma(pixels).mean()))
            delta.append(np.log(ratio/value))
        if not rows:
            return base
        m = np.array(rows)
        split += np.linalg.solve(m.T@m+.045*np.eye(len(split)), m.T@np.array(delta))
        caps = np.array([.32, .19, .16, .27, .14, .04])
        split = np.clip(split, -caps, caps)
        result = Calibration(base.tone, tuple(split.tolist()), gain)
        current = result.apply(src)
    return result
