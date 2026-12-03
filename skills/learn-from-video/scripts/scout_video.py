"""Generate a fast timestamped contact sheet to map a local video's timeline.

Works for both native-video and non-video-native workflows: reveals slide
changes, embedded video playback, live tables, demos, and breaks in seconds
without decoding the whole recording. Requires ffmpeg, ffprobe, and Pillow.
"""
import argparse
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile

from PIL import Image, ImageDraw

from source_ready import MEDIA_INPUT_OPTIONS


def format_stamp(seconds):
    total = max(0, int(round(seconds)))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f'{h:02d}:{m:02d}:{s:02d}' if h else f'{m:02d}:{s:02d}'


def probe_duration(media):
    probe = subprocess.run(
        ['ffprobe', '-v', 'error', *MEDIA_INPUT_OPTIONS,
         '-show_entries', 'format=duration', '-show_entries', 'stream=codec_type,width,height',
         '-of', 'json', str(media)],
        capture_output=True, text=True, timeout=20, check=True,
    )
    data = json.loads(probe.stdout)
    video = next((s for s in data.get('streams', []) if s.get('codec_type') == 'video'), None)
    if not video:
        raise ValueError('No video stream found')
    duration = float(data.get('format', {}).get('duration', 'nan'))
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError('Could not determine finite positive duration')
    return duration, int(video.get('width', 0)), int(video.get('height', 0))


def scout(media, output, start=0.0, end=None, count=20, interval=None,
          cols=5, tile_width=320, source_origin=0.0, timeout=30):
    media, output = Path(media).resolve(), Path(output).resolve()
    if output.exists():
        raise FileExistsError('Choose a new output image path; existing files are protected')
    if not math.isfinite(start) or start < 0 or not math.isfinite(source_origin) or source_origin < 0:
        raise ValueError('Start and source_origin must be finite and nonnegative')
    if not 1 <= cols <= 10 or not 120 <= tile_width <= 960 or not 1 <= timeout <= 120:
        raise ValueError('Layout or timeout bounds exceeded')
    before = media.stat()
    duration, src_w, src_h = probe_duration(media)
    window_end = duration if end is None else min(float(end), duration)
    if not math.isfinite(window_end) or window_end <= start:
        raise ValueError('Window end must exceed start')
    span = window_end - start
    if interval is not None:
        if not math.isfinite(interval) or interval <= 0:
            raise ValueError('Interval must be positive')
        times = []
        t = start
        while t < window_end and len(times) < 60:
            times.append(round(t, 2))
            t += interval
    else:
        if not 1 <= count <= 60:
            raise ValueError('Count must be between 1 and 60 tiles')
        if count == 1:
            times = [round(start + span / 2, 2)]
        else:
            step = span / count
            times = [round(start + step * (i + 0.5), 2) for i in range(count)]
    if not times:
        raise ValueError('No timestamps selected for scouting')

    tiles = []
    with tempfile.TemporaryDirectory(prefix='video-scout-') as tmp:
        tmp_dir = Path(tmp)
        for idx, t in enumerate(times):
            tile_path = tmp_dir / f't-{idx:03d}.jpg'
            subprocess.run(
                ['ffmpeg', '-nostdin', '-hide_banner', '-v', 'error',
                 *MEDIA_INPUT_OPTIONS, '-ss', str(t), '-i', str(media),
                 '-map', '0:v:0', '-an', '-sn', '-frames:v', '1',
                 '-vf', f'scale={tile_width}:-2', '-q:v', '4', '-y', str(tile_path)],
                capture_output=True, text=True, timeout=timeout, check=True,
            )
            with Image.open(tile_path) as im:
                frame = im.convert('RGB')
            draw = ImageDraw.Draw(frame)
            label = format_stamp(source_origin + t)
            bbox = draw.textbbox((0, 0), label)
            tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
            draw.rectangle([4, 4, 12 + tw, 10 + th], fill=(0, 0, 0))
            draw.text((8, 6), label, fill=(255, 230, 80))
            tiles.append(frame)

    w, h = tiles[0].size
    rows = (len(tiles) + cols - 1) // cols
    sheet = Image.new('RGB', (cols * w, rows * h), (20, 20, 20))
    for idx, frame in enumerate(tiles):
        if frame.size != (w, h):
            frame = frame.resize((w, h))
        sheet.paste(frame, ((idx % cols) * w, (idx // cols) * h))

    output.parent.mkdir(parents=True, exist_ok=True)
    save_kwargs = {'quality': 85} if output.suffix.lower() in {'.jpg', '.jpeg'} else {}
    sheet.save(output, **save_kwargs)

    after = media.stat()
    unchanged = (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns)
    if not unchanged:
        output.unlink(missing_ok=True)
        raise ValueError('Source changed during scouting')

    return {
        'status': 'scout_sheet_ready',
        'media': str(media),
        'output': str(output),
        'source_duration_seconds': round(duration, 2),
        'source_resolution': [src_w, src_h],
        'source_origin_seconds': source_origin,
        'window_seconds': [round(start, 2), round(window_end, 2)],
        'tile_count': len(times),
        'sampled_local_seconds': times,
        'sampled_source_stamps': [format_stamp(source_origin + t) for t in times],
        'sheet_size': [sheet.width, sheet.height],
        'source_size_mtime_unchanged': unchanged,
        'timing_note': 'Fast keyframe-approximate seeks for timeline orientation; inspect bounded clips for full coverage.',
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('media', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--start', type=float, default=0.0)
    parser.add_argument('--end', type=float, default=None)
    parser.add_argument('--count', type=int, default=20)
    parser.add_argument('--interval', type=float, default=None)
    parser.add_argument('--cols', type=int, default=5)
    parser.add_argument('--tile-width', type=int, default=320)
    parser.add_argument('--source-origin', type=float, default=0.0)
    parser.add_argument('--manifest', type=Path, default=None)
    args = parser.parse_args()
    try:
        result = scout(
            args.media, args.output, args.start, args.end, args.count,
            args.interval, args.cols, args.tile_width, args.source_origin,
        )
        if args.manifest:
            if args.manifest.exists():
                raise FileExistsError('Manifest path already exists')
            args.manifest.parent.mkdir(parents=True, exist_ok=True)
            args.manifest.write_text(json.dumps(result, indent=2), encoding='utf-8')
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f'{type(exc).__name__}: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
