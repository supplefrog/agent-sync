"""Inspect a local passage in one decode. Select changed frames or require every frame."""

import argparse
import math
from pathlib import Path
import re
import subprocess
import tempfile

from PIL import Image, ImageChops, ImageDraw, ImageStat

from media_common import (
    MEDIA_INPUT_OPTIONS,
    commit_staged_exclusive,
    probe_video_bounds,
    protects_alias,
    run_media,
)


MAX_SECONDS = 180
SAMPLES = 240
MAX_PIXELS = 4_000_000
LABEL = 20


def stamp(seconds):
    whole, ms = divmod(round(seconds * 1000), 1000)
    h, rem = divmod(whole, 3600)
    return f'{h:02}:{rem // 60:02}:{rem % 60:02}.{ms:03}'


def crop_filter(box):
    x, y, w, h = box
    return f'crop={w}:{h}:{x}:{y}:exact=1'


def decode(media, tmp, start, end, slow_seek, crop, pair, size, every_frame, tiles):
    # Keep the container clock even on a seek. Never synthesize grid timestamps or frames.
    filters = ['settb=AVTB', f'trim=start={start:.6f}:end={end:.6f}']
    if not every_frame:
        step = f'{SAMPLES}/{end-start:.6f}'
        current = f'floor((t-{start:.6f})*{step})'
        prior = f'floor((prev_selected_t-{start:.6f})*{step})'
        filters.append(f"select='isnan(prev_selected_t)+gt({current},{prior})+gte(t,{end-0.1:.6f})'")
    if pair:
        # Split after temporal selection. Keep both regions on the very same frame and scale.
        height = max(crop[3], pair[3])
        filters.append(
            f'split[l][r];[l]{crop_filter(crop)},format=rgb24,pad=iw+6:{height}[a];'
            f'[r]{crop_filter(pair)},format=rgb24,pad=iw:{height}[b];[a][b]hstack'
        )
    elif crop:
        filters.append(crop_filter(crop))
    filters += [f'scale={size}:{size}:force_original_aspect_ratio=decrease', 'showinfo=checksum=0']
    bound = tiles if every_frame else SAMPLES + 48
    seek = [] if slow_seek or start == 0 else ['-ss', f'{start:.6f}']
    # Keep intermediate pixels intact for change ranking and avoid double JPEG encoding.
    result = run_media([
        'ffmpeg', '-nostdin', '-hide_banner', '-nostats', '-v', 'info', '-xerror',
        *MEDIA_INPUT_OPTIONS, '-copyts', '-start_at_zero', *seek, '-i', str(media),
        '-map', '0:v:0', '-an', '-sn', '-vf', ','.join(filters), '-fps_mode', 'passthrough',
        '-frames:v', str(bound + 1), '-threads:v', '1', '-compression_level', '1', '-n', str(tmp / '%04d.png'),
    ], timeout=120)
    times = [int(t) / 1_000_000 for t in re.findall(r'showinfo[^\r\n]*\bpts:\s*(-?\d+)', result.stderr)]
    paths = sorted(tmp.glob('*.png'))
    if len(paths) > bound:
        if every_frame:
            raise ValueError(f'Frame budget exceeded ({bound} frames max). Narrow the interval or raise --tiles.')
        raise ValueError(f'Sampled frame budget exceeded ({bound} frames max). Narrow the interval.')
    if not paths or len(times) != len(paths) or times != sorted(times):
        raise ValueError('Could not match decoded images to ordered frame timestamps')
    return list(zip(times, paths))


def choose(frames, tiles):
    """Keep endpoints. Rank visible changes with a preference for unexplored time ranges."""
    previous = None
    changes = {}
    for i, (_, path) in enumerate(frames):
        with Image.open(path) as image:
            thumb = image.convert('RGB').resize((96, 64))
        if previous is not None:
            delta = ImageChops.difference(thumb, previous)
            if delta.getbbox():
                # A small changing control can be lost in a whole-frame mean.
                blocks = delta.resize((12, 8), Image.Resampling.BOX)
                peak = max(high for low, high in blocks.getextrema())
                strength = sum(ImageStat.Stat(delta).mean) + peak
                if strength >= 3:  # suppress minor compression noise in otherwise static passages
                    changes[i] = strength
        previous = thumb
    selected = {0, len(frames) - 1}
    changes.pop(len(frames) - 1, None)
    spacing = (frames[-1][0] - frames[0][0]) / tiles
    while changes and len(selected) < tiles:
        def priority(i):
            distance = min(abs(frames[i][0] - frames[j][0]) for j in selected)
            # Limit the time bonus so long pauses cannot bury a rapid sequence.
            return changes[i] * (1 + min(1, distance / max(spacing, 1e-6)) ** 0.5)

        best = max(changes, key=priority)
        selected.add(best)
        del changes[best]
    return [frames[i] for i in sorted(selected)]


def compose(frames, origin):
    with Image.open(frames[0][1]) as image:
        w, h = image.size
    w = max(120, w)
    h += LABEL
    cols = min(len(frames), max(1, round(math.sqrt(len(frames) * h / w * 1.3))))
    rows = math.ceil(len(frames) / cols)
    if rows * cols * w * h > MAX_PIXELS:
        raise ValueError('Sheet exceeds 4 megapixels. Reduce --size or --tiles.')
    sheet = Image.new('RGB', (cols * w, rows * h), '#141414')
    draw = ImageDraw.Draw(sheet)
    for i, (time, path) in enumerate(frames):
        x, y = (i % cols) * w, (i // cols) * h
        with Image.open(path) as image:
            if image.width > w or image.height + LABEL > h:
                raise ValueError('Frame dimensions changed. Split at the resolution change.')
            sheet.paste(image, (x + (w - image.width) // 2, y))
        draw.text((x + 4, y + h - LABEL + 3), stamp(time + origin), fill='white')
    return sheet


def _make_sheet(media, output, *, start=0, end=None, source_origin=0, crop=None, pair=None,
                size=320, tiles=12, every_frame=False):
    media, output = Path(media).resolve(), Path(output)
    if protects_alias(media, output) or output.exists() or output.is_symlink():
        raise FileExistsError('Choose a new output path distinct from the source')
    if output.suffix.lower() not in {'.jpg', '.jpeg', '.png'}:
        raise ValueError('Use a .jpg or .png output')
    if not 2 <= tiles <= 48 or not 120 <= size <= 960:
        raise ValueError('Use 2–48 tiles and a tile size of 120–960 pixels')
    if any(not math.isfinite(t) or t < 0 for t in (start, source_origin, end) if t is not None):
        raise ValueError('Start, end and source origin must be finite and nonnegative')
    before = media.stat()
    first, last, width, height, ts, _ = probe_video_bounds(media)
    start = max(start, first)
    end = last if end is None else min(end, last)
    if not math.isfinite(end) or not 0.000001 <= end - start <= MAX_SECONDS:
        raise ValueError(f'Choose an in-range window up to {MAX_SECONDS}s with --start and --end')
    if pair and not crop:
        raise ValueError('--pair requires a first region with --crop')
    for x, y, w, h in filter(None, (crop, pair)):
        if min(x, y) < 0 or min(w, h) < 2 or x + w > width or y + h > height:
            raise ValueError('Crop must fit the video in source pixels')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix='.frames-') as folder:
        tmp = Path(folder)
        candidates = decode(media, tmp, start, end, ts or first > 0.5, crop, pair, size, every_frame,
                            tiles)
        frames = candidates if every_frame else choose(candidates, tiles)
        sheet = compose(frames, source_origin)
        staged = tmp / ('sheet' + output.suffix)
        sheet.save(staged, quality=88, subsampling=0)
        after = media.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError('Source changed during extraction')
        commit_staged_exclusive(staged, output)
    return [t + source_origin for t, _ in frames], len(candidates), sheet.size, (width, height)


def make_sheet(media, output, *, start=0, end=None, source_origin=0, crop=None, pair=None,
               size=320, tiles=12, every_frame=False):
    times, count, sheet_size, _source_size = _make_sheet(
        media, output, start=start, end=end, source_origin=source_origin,
        crop=crop, pair=pair, size=size, tiles=tiles, every_frame=every_frame,
    )
    return times, count, sheet_size


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('media', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--format', choices=('jpeg', 'jpg', 'png'))
    parser.add_argument('--lossless', action='store_true')
    parser.add_argument('--start', type=float, default=0)
    parser.add_argument('--end', type=float, help='Exclusive end in local seconds')
    parser.add_argument('--source-origin', type=float, default=0, help='Offset added to displayed times')
    parser.add_argument('--crop', type=int, nargs=4, metavar=('X', 'Y', 'W', 'H'))
    parser.add_argument('--pair', type=int, nargs=4, metavar=('X', 'Y', 'W', 'H'),
                        help='Place this second region to the right of --crop on every tile')
    parser.add_argument('--size', type=int, default=320, help='Longest tile edge in pixels')
    parser.add_argument('--tiles', type=int, default=12)
    parser.add_argument('--every-frame', action='store_true', help='Fail if all frames cannot fit')
    args = parser.parse_args()
    if args.lossless or args.format == 'png' or args.crop:
        args.output = args.output.with_suffix('.png')
    del args.lossless, args.format
    try:
        times, count, (w, h), (src_w, src_h) = _make_sheet(**vars(args))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))
    mode = 'all decoded frames' if args.every_frame else 'sampled change preview, gaps possible'
    print(f'{mode} | {len(times)}/{count} candidates | {stamp(times[0])} to {stamp(times[-1])} | '
          f'source {src_w}x{src_h} | sheet {w}x{h} | {args.output.stat().st_size} bytes')


if __name__ == '__main__':
    main()
