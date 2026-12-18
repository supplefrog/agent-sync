"""Scene-linear Rec.709 EXR / display sRGB PNG -> opaque sRGB print.

Python: result = finish(rgb_float32, reference=ref_srgb_float32)
CLI: python camera_optics.py frame.exr -o print.png --ref concept.png
Blender: from optics_blender import build_group  # no OpenCV/OCIO wheel needed
"""
import argparse
from dataclasses import asdict, dataclass
from functools import lru_cache
import glob
import json
import os
from pathlib import Path
import sys
from time import perf_counter

os.environ.setdefault('OPENCV_IO_ENABLE_OPENEXR', '1')
import cv2
import numpy as np

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

from film_grade import Calibration, fit, luma, stats
from optics_model import Film, PSF, exponential, shoulder


def find_ocio_config(explicit=None):
    if explicit:
        return Path(explicit)
    env = os.environ.get('OCIO')
    if env and Path(env).is_file():
        return Path(env)
    patterns = [
        r'C:\Program Files\Blender Foundation\Blender *\*\datafiles\colormanagement\config.ocio',
        '/Applications/Blender.app/Contents/Resources/*/datafiles/colormanagement/config.ocio',
        '/usr/share/blender/*/datafiles/colormanagement/config.ocio',
    ]
    for pat in patterns:
        hits = sorted(glob.glob(pat), reverse=True)
        if hits:
            return Path(hits[0])
    return Path('C:/Program Files/Blender Foundation/Blender 5.3/5.3/datafiles/colormanagement/config.ocio')


DEFAULT_CONFIG = find_ocio_config()


@lru_cache(maxsize=4)
def agx_processor(config, look):
    local = Path(__file__).parent / '.deps'
    if local.is_dir() and str(local) not in sys.path:
        sys.path.append(str(local))
    import PyOpenColorIO as ocio
    cfg = ocio.Config.CreateFromFile(str(config))
    space = cfg.getColorSpace('scene_linear').getName()
    transforms = []
    if look and look != 'None':
        transforms.append(ocio.LookTransform(src=space, dst=space, looks=look))
    transforms.append(ocio.DisplayViewTransform(src=space, display='sRGB', view='AgX'))
    return cfg.getProcessor(ocio.GroupTransform(transforms)).getDefaultCPUProcessor()


def agx(rgb, film, config):
    display = np.ascontiguousarray(rgb * np.float32(2**film.ev))
    agx_processor(config, film.look).applyRGB(display)
    return np.clip(display, 0, 1)


def decode_png(rgb):
    # Invert sRGB exactly, then expand a reversible proxy shoulder. A print
    # contains no information about the original radiance of clipped glints.
    a = np.where(rgb <= .04045, rgb/12.92, ((rgb+.055)/1.055)**2.4)
    return a / (1-.924*a)


def encode_png(linear):
    a = np.maximum(linear, 0)
    a = a / (1+.924*a)
    return np.minimum(1, np.where(a <= .0031308, 12.92*a, 1.055*a**(1/2.4)-.055))


def read_rgb(path):
    img = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if img is None or img.ndim != 3 or img.shape[-1] not in (3, 4):
        raise ValueError(f'Expected an RGB image: {path}')
    rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    if np.issubdtype(rgb.dtype, np.integer):
        return rgb.astype('f') / np.iinfo(rgb.dtype).max
    return rgb.astype('f', copy=False)


def quantize(rgb):
    return np.rint(np.clip(rgb, 0, 1)*255).astype(np.uint8)


def write_png(path, rgb):
    if Path(path).suffix.lower() != '.png':
        raise ValueError('Output must use .png')
    if not cv2.imwrite(str(path), cv2.cvtColor(quantize(rgb), cv2.COLOR_RGB2BGR), [cv2.IMWRITE_PNG_COMPRESSION, 3]):
        raise OSError(path)


def lens(rgb, film):
    h, w = rgb.shape[:2]
    y, x = np.ogrid[:h, :w]
    dx, dy = (x.astype('f')-(w-1)*.5), (y.astype('f')-(h-1)*.5)
    radius = np.hypot(w-1, h-1)*.5 or 1
    r2 = (dx**2 + dy**2)/np.float32(radius**2)
    # Symmetric differential magnification with a third-order field term.
    shift = r2 * np.float32(.5*film.ca_px/radius)
    result = np.empty_like(rgb)
    result[:, :, 1] = rgb[:, :, 1]
    for channel, sign in ((0, -1), (2, 1)):
        result[:, :, channel] = cv2.remap(rgb[:, :, channel], x.astype('f')+sign*dx*shift,
                                         y.astype('f')+sign*dy*shift, cv2.INTER_LINEAR,
                                         borderMode=cv2.BORDER_REPLICATE)
    if film.mtf_sigma > 0:
        result = cv2.GaussianBlur(result, (0, 0), film.mtf_sigma)
    # cos(arctan(r/f))^4, partially corrected for the entrance pupil.
    field = (36*radius / (w*film.focal_mm))**2
    result *= (1-film.falloff+film.falloff/(1+r2*np.float32(field))**2)[..., None]
    return result


def halation(rgb, film):
    """Backscatter in three wavelength bands. Normalized circular exponential
    wings; no optical energy is borrowed from sub-threshold diffuse pixels.
    """
    h, w = rgb.shape[:2]
    y = luma(rgb)
    excess = np.maximum(y-film.threshold, 0)
    # Smooth donor onset; limit only the scattered fraction at high exposure.
    active = (excess/(excess+.42))*(excess/(1+excess/film.donor_limit))
    # Keep the donor's spectrum. A monochromatic blue line cannot contribute
    # red photons merely because the backing has a stronger red return.
    donor = np.maximum(rgb, 0)*(active/np.maximum(1e-8, y))[..., None]
    glow = np.zeros_like(rgb)
    weights_sum = np.zeros(3, 'f')
    scale = w / 1920
    for decay, weights in PSF:
        radius = decay*scale
        step = max(1, int(radius/1.9))
        sw, sh = max(1, round(w/step)), max(1, round(h/step))
        small = cv2.resize(donor, (sw, sh), interpolation=cv2.INTER_AREA) if step>1 else donor
        wing = cv2.filter2D(small, -1, exponential(radius*sw/w), borderType=cv2.BORDER_CONSTANT)
        if step>1:
            wing = cv2.resize(wing, (w, h), interpolation=cv2.INTER_LINEAR)
        amplitude = np.float32(weights)*film.scatter
        glow += np.maximum(wing, 0)*amplitude
        weights_sum += amplitude
    loss = donor*weights_sum
    metrics = {'donor_pixels': int(np.count_nonzero(active)),
               'integral_linear_rgb': glow.sum(axis=(0, 1), dtype=np.float64).tolist(),
               'fraction_of_input_y': float(luma(glow).sum(dtype='d')/max(1e-12, y.sum(dtype='d'))),
               'net_change_y': float(luma(glow-loss).sum(dtype='d'))}
    return rgb-loss+glow, metrics


def grain(rgb, film, seed):
    y = luma(rgb)
    noise = np.random.default_rng(seed).standard_normal(rgb.shape, dtype='f')
    # Larger dye clouds at lower densities; finer as the print brightens.
    cloud = cv2.GaussianBlur(noise, (3, 3), .59)
    t = np.clip((.65-y)*1.3, 0, .75)[..., None]
    noise += t*(cloud*1.84-noise)
    density = (1-np.exp(-y/.09))*(1-y)**1.25
    noise *= (film.grain_dn/255*density)[..., None]
    a = noise.reshape(-1, 3)
    cov = a.T@a/max(1, len(a)) - np.outer(a.mean(axis=0), a.mean(axis=0))
    std = np.sqrt(np.maximum(0, cov.diagonal()))
    corr = cov/np.maximum(1e-12, np.outer(std, std))
    pairs = corr[np.triu_indices(3, 1)]
    return np.clip(rgb+noise, 0, 1), {'correlation_rg_rb_gb': pairs.tolist(),
        'max_abs_corr': float(np.max(np.abs(pairs))), 'rms_dn': (255*std).tolist()}


@dataclass
class Result:
    image: np.ndarray
    baseline: np.ndarray
    calibration: Calibration
    metrics: dict


def finish(rgb, reference=None, *, display_input=False, film=Film(), seed=35,
           calibration=None, config=None, no_warm_shift=False):
    """RGB H×W×3 arrays; reference always sRGB [0,1]. No input mutated.
    Pass a previous result.calibration to lock this grade across an animation.
    """
    start = perf_counter()
    config = find_ocio_config(config)
    rgb = np.asarray(rgb, dtype='f')
    if rgb.ndim != 3 or rgb.shape[-1] != 3 or not np.isfinite(rgb).all():
        raise ValueError('Expected a finite HxWx3 image')
    if display_input:
        baseline, scene = rgb, decode_png(rgb)
    else:
        baseline, scene = agx(rgb, film, config), rgb
    frame, halo = halation(lens(scene, film), film)
    display = encode_png(frame) if display_input else agx(shoulder(frame, film), film, config)
    grade = calibration or fit(display, reference, no_warm_shift=no_warm_shift)
    image, grain_info = grain(grade.apply(display), film, seed)
    elapsed = perf_counter()-start
    metrics = {'mode': 'sRGB proxy' if display_input else 'linear Rec.709 / AgX',
               'dimensions': list(rgb.shape[1::-1]), 'seed': seed, 'film': asdict(film),
               'calibration': grade.parameters(), 'halation': halo, 'grain': grain_info,
               'processing_s': elapsed, 'baseline': stats(quantize(baseline).astype('f')/255),
               'finished': stats(quantize(image).astype('f')/255)}
    if reference is not None:
        metrics['reference'] = stats(reference)
    return Result(image, baseline, grade, metrics)


def process(input_path, output_path, *, ref=None, metrics_path=None, **options):
    start = perf_counter()
    path = Path(input_path)
    if path.suffix.lower() not in ('.exr', '.png'):
        raise ValueError('Expected a scene-linear EXR or display PNG')
    output_path = Path(output_path)
    metrics_path = Path(metrics_path) if metrics_path else output_path.with_suffix('.json')
    files = [path, output_path, metrics_path] + ([Path(ref)] if ref else [])
    if len(set(p.resolve() for p in files)) != len(files):
        raise ValueError('Inputs and outputs must be distinct')
    result = finish(read_rgb(path), read_rgb(ref) if ref else None,
                    display_input=path.suffix.lower()=='.png', **options)
    write_png(output_path, result.image)
    result.metrics.update(input=path.name, output=output_path.name, runtime_s=perf_counter()-start)
    metrics_path.write_text(json.dumps(result.metrics, indent=2, allow_nan=False)+'\n')
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('input', type=Path)
    p.add_argument('-o', '--output', type=Path, required=True)
    p.add_argument('--ref', type=Path)
    p.add_argument('--metrics', type=Path)
    p.add_argument('--config', type=Path, help='Blender config.ocio (default: OCIO or Blender 5.3 Windows)')
    p.add_argument('--seed', type=int, default=35)
    p.add_argument('--ev', type=float, default=Film.ev)
    p.add_argument('--look', default=Film.look)
    p.add_argument('--grade', type=Path, help='Lock calibration from an earlier metrics JSON')
    p.add_argument('--no-warm-shift', action='store_true', help='Fit tone curve & saturation restraint only; keep neutral color temperature (no warm cast)')
    args = p.parse_args()
    cv2.setNumThreads(4)
    saved = Calibration(**json.loads(args.grade.read_text())['calibration']) if args.grade else None
    result = process(args.input, args.output, ref=args.ref, metrics_path=args.metrics,
                     seed=args.seed, config=args.config, film=Film(ev=args.ev, look=args.look),
                     calibration=saved, no_warm_shift=args.no_warm_shift)
    print(f"{args.output}: {result.metrics['runtime_s']:.3f}s including I/O, diagnostics and quantization")


if __name__ == '__main__':
    main()
