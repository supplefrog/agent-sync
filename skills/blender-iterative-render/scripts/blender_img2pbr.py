"""Single plate -> aligned PBR estimates. Requires only NumPy and Pillow.

python img2pbr.py source.jpg outdir [--metal .7 --roughness .4 --relief 2]
Use a near-orthographic, evenly lit crop; albedo is sRGB, others are data.
Height is relative (16-bit, 0.5 datum). Relief sets its FULL range in
texels for the tangent-space OpenGL normal. Reflectance class is user-
supplied: a single photograph cannot measure metalness or absolute depth.
"""
from pathlib import Path
import argparse
import time

import numpy as np
from PIL import Image, ImageFilter, ImageOps


def lowpass(gray, radius):
    # Three boxes approximate a Gaussian in linear time, independent of radius.
    return np.asarray(gray.filter(ImageFilter.GaussianBlur(radius)), dtype="f")


def byte(a):
    return np.clip(a + .5, 0, 255).astype("uint8")


def sobel(h, axis):
    # Centred derivative followed by [1 2 1] smoothing orthogonal to it.
    a = h if axis == 1 else h.T
    d = np.zeros_like(a)
    d[:, 1:-1] = a[:, 2:] - a[:, :-2]
    d[1:-1] = (d[:-2] + d[1:-1] * 2 + d[2:]) * .125
    d[[0, -1]] *= .5
    return d if axis == 1 else d.T


def extract(source, out, *, metal=0., roughness=.62, relief=2., delight=.68, invert=False):
    t = time.perf_counter()
    out = Path(out)
    out.mkdir(exist_ok=True, parents=True)
    rgb = ImageOps.exif_transpose(Image.open(source)).convert("RGB")
    gray = rgb.convert("L")
    y = np.asarray(gray, dtype="f")
    wide = lowpass(gray, max(8, min(gray.size) / 20))
    mid, fine = lowpass(gray, 12), lowpass(gray, 1.35)
    light = np.clip((wide.mean() + 14) / (wide + 14), .62, 1.7)
    rgb = np.asarray(rgb, dtype="f")
    albedo = byte(rgb * (1. + delight * (light - 1.))[:, :, None])

    # Difference-of-Gaussians bands are the zero-DC integrals of the
    # corresponding gradient fields. Recombine with less gain on broad
    # shadows. Unlike a generic contrast stretch this preserves neutral flats.
    edge = (y - fine) * .56 + (fine - mid) * .93 + (mid - wide) * .36
    scale = max(28., float(edge[::4, ::4].std()) * 5.6)
    height = np.clip(.5 + edge * ((-1 if invert else 1) / scale), 0, 1)
    # Image rows run down; OpenGL's tangent V runs up.
    dx = -relief * sobel(height, 1)
    dy = relief * sobel(height, 0)
    nz = 1. / np.sqrt(1. + dx * dx + dy * dy)
    normal = byte((np.stack((dx * nz, dy * nz, nz), axis=2) + 1.) * 127.5)
    # Restrict exposed metal to non-oxidised regions. A warm/cool ratio is
    # only meaningful given the operator's metal prior (bare or galvanised).
    ox = np.clip((rgb[:, :, 0] - rgb[:, :, 2] - 12.) / 52., 0, 1) * metal
    pits = np.clip((mid - y) / 52., -.6, 1.)
    rough = np.clip(roughness + .125 * pits + .19 * (1. - nz) + .24 * ox, .075, .96)
    maps = {"albedo": albedo, "height": (height * 65535 + .5).astype("uint16"),
            "normal_gl": normal, "roughness": byte(255 * rough),
            "metallic": byte(255 * (metal - ox))}
    for name, data in maps.items():
        Image.fromarray(data).save(out / (name + ".png"), compress_level=0)
    return {"source": Path(source).name, "size": list(gray.size), "metal": metal,
            "roughness": roughness, "relief_texels": relief, "delight": delight,
            "inverted": invert, "seconds_with_io": round(time.perf_counter() - t, 4)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--metal", type=float, default=0.)
    parser.add_argument("--roughness", type=float, default=.62)
    parser.add_argument("--relief", type=float, default=2.)
    parser.add_argument("--delight", type=float, default=.68)
    parser.add_argument("--invert", action="store_true")
    args = parser.parse_args()
    for key in ("metal", "roughness", "delight"):
        if not 0 <= getattr(args, key) <= 1:
            parser.error(f"--{key} must be between 0 and 1")
    print(extract(**vars(args)))
