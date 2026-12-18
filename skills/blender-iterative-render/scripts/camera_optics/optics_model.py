"""Shared stock/lens parameters for the offline and native Blender engines."""
from dataclasses import dataclass
import numpy as np


@dataclass(frozen=True)
class Film:
    ev: float = .105
    look: str = 'AgX - Medium High Contrast'
    focal_mm: float = 32.
    falloff: float = .28
    ca_px: float = .46
    mtf_sigma: float = .36
    threshold: float = 1.5
    donor_limit: float = 24.
    scatter: float = 1.
    grain_dn: float = 2.55
    preflash: float = .0041
    knee: float = 1.65
    shoulder_span: float = 5.35


# E-folding radius at 1920px film width and integrated R/G/B light fractions.
PSF = ((1.65, (.008, .0072, .0058)),
       (5.70, (.012, .0045, .00084)),
       (15.2, (.009, .00245, .00038)))


def exponential(radius):
    half = max(1, int(np.ceil(6*radius)))
    y, x = np.mgrid[-half:half+1, -half:half+1]
    k = np.exp(-np.hypot(x, y)/radius)
    return np.float32(k/k.sum())


def shoulder(rgb, film):
    x = np.maximum(rgb-film.knee, 0)
    # A weak, fading preflash keeps AgX from collapsing deep toe detail.
    toe = film.preflash/(1+np.maximum(0, rgb)/.017)
    return toe+np.minimum(rgb, film.knee)+film.shoulder_span*(x/(x+film.shoulder_span))
