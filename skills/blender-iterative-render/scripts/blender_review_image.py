"""Native-size review images. Pixel evidence never takes the JPEG path."""
from __future__ import annotations

from pathlib import Path


def add_flags(parser):
    parser.add_argument("--format", choices=("jpeg", "jpg", "png"), default="jpeg",
                        help="Review images only: JPEG q88 or lossless PNG")
    parser.add_argument("--lossless", action="store_true", help="Force PNG review images")


def lossless(args):
    return any(getattr(args, k, False) for k in ("lossless", "crop", "crop_center", "fixed_seed")) or (
        getattr(args, "format", None) == "png"
    )


def review_path(path, *, exact=False):
    path = Path(path)
    if path.suffix.lower() not in ("", ".png", ".jpg", ".jpeg"):
        raise ValueError("Use a PNG or JPEG review path")
    if path.suffix.lower() == ".png":
        return path
    if exact:
        return path.with_suffix(".png")
    return path if path.suffix.lower() in (".jpeg", ".jpg") else path.with_suffix(".jpg")


def save_review(image, path, *, exact=False):
    alpha = "A" in image.getbands() or "transparency" in image.info
    output = review_path(path, exact=exact or alpha)
    if output.suffix.lower() == ".png":
        image.save(output, format="PNG")
    else:
        image.save(output, format="JPEG", quality=88)
    return output


def contact_strip(paths, output):
    from PIL import Image

    tiles = []
    for path in paths:
        with Image.open(path) as image:
            tiles.append(image.convert("RGBA" if "A" in image.getbands() or "transparency" in image.info else "RGB"))
    if not tiles or len({im.height for im in tiles}) != 1:
        raise ValueError("Contact strip requires equal-height frames")
    mode = "RGBA" if any(im.mode == "RGBA" for im in tiles) else "RGB"
    sheet = Image.new(mode, (sum(im.width for im in tiles), tiles[0].height))
    x = 0
    for tile in tiles:
        sheet.paste(tile, (x, 0))
        x += tile.width
    return save_review(sheet, output)


if __name__ == "__main__":
    # Blender's embedded Python lacks Pillow. Use host Python for review strips.
    import sys

    print(contact_strip(sys.argv[2:], sys.argv[1]).suffix)
