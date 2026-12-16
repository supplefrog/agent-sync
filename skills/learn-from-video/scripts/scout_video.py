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

from media_common import (
    MEDIA_INPUT_OPTIONS,
    commit_staged_exclusive,
    format_stamp,
    probe_media,
    protects_alias,
    run_media,
    safe_float,
    stream_time_bounds,
    write_json_exclusive,
)


def probe_video_bounds(media):
    """Return (video_start_seconds, video_end_seconds, width, height, is_mpegts, fmt_start) on the container clock."""
    data = probe_media(media, timeout=20)
    video = next((s for s in data.get('streams', []) if s.get('codec_type') == 'video'), None)
    if not video:
        raise ValueError('No video stream found')
    fmt = data.get('format', {})
    fmt_name = str(fmt.get('format_name', '')).lower()
    is_mpegts = 'mpegts' in fmt_name
    fmt_start = safe_float(fmt.get('start_time'), 0.0)
    video_start, video_end = stream_time_bounds(video, fmt)
    if video_end is None or video_end <= 0:
        raise ValueError('Could not determine finite positive duration')
    width, height = int(video.get('width', 0)), int(video.get('height', 0))
    # FFmpeg applies the display rotation before scaling or cropping.
    rotation = next((item['rotation'] for item in video.get('side_data_list', []) if 'rotation' in item),
                    (video.get('tags') or {}).get('rotate', 0))
    if round(safe_float(rotation, 0)) % 180 == 90:
        width, height = height, width
    return video_start or 0.0, video_end, width, height, is_mpegts, fmt_start


def probe_duration(media):
    _, video_end, src_w, src_h, _, _ = probe_video_bounds(media)
    return video_end, src_w, src_h


def _extract_tile(media, timestamp, tile_path, tile_width, timeout, *, is_mpegts=False, fmt_start=0.0):
    if is_mpegts:
        last_res = None
        for vf_prefix in ('', 'tpad=stop_mode=clone:stop_duration=2,fps=10,'):
            tile_path.unlink(missing_ok=True)
            cmd = [
                'ffmpeg', '-nostdin', '-hide_banner', '-v', 'error',
                *MEDIA_INPUT_OPTIONS, '-copyts', '-i', str(media),
                '-map', '0:v:0', '-an', '-sn', '-frames:v', '1',
                '-vf', f'{vf_prefix}trim=start={fmt_start + timestamp:.6f},setpts=PTS-STARTPTS,scale={tile_width}:-2',
                '-q:v', '4', '-y', str(tile_path),
            ]
            last_res = run_media(cmd, timeout=timeout, check=False)
            if last_res.returncode == 0 and tile_path.is_file() and tile_path.stat().st_size > 0:
                return True
        if last_res and last_res.returncode != 0:
            raise subprocess.CalledProcessError(last_res.returncode, cmd, last_res.stdout, last_res.stderr)
        return False
    cmd = [
        'ffmpeg', '-nostdin', '-hide_banner', '-v', 'error',
        *MEDIA_INPUT_OPTIONS, '-ss', f'{timestamp:.3f}', '-i', str(media),
        '-map', '0:v:0', '-an', '-sn', '-frames:v', '1',
        '-vf', f'scale={tile_width}:-2', '-q:v', '4', '-y', str(tile_path),
    ]
    run_media(cmd, timeout=timeout, check=True)
    return tile_path.is_file() and tile_path.stat().st_size > 0


def scout(media, output, start=0.0, end=None, count=20, interval=None,
          cols=5, tile_width=320, source_origin=0.0, timeout=30):
    media, output = Path(media).resolve(), Path(output).resolve()
    if protects_alias(media, output):
        raise ValueError('Output must not overwrite source')
    if output.exists():
        raise FileExistsError('Choose a new output image path; existing files are protected')
    if not math.isfinite(start) or start < 0 or not math.isfinite(source_origin) or source_origin < 0:
        raise ValueError('Start and source_origin must be finite and nonnegative')
    if not 1 <= cols <= 10 or not 120 <= tile_width <= 960 or not 1 <= timeout <= 120:
        raise ValueError('Layout or timeout bounds exceeded')
    before = media.stat()
    video_start, video_end, src_w, src_h, is_mpegts, fmt_start = probe_video_bounds(media)
    effective_start = max(float(start), video_start)
    window_end = video_end if end is None else min(float(end), video_end)
    if not math.isfinite(window_end) or window_end <= effective_start:
        raise ValueError('Window end must exceed video start')
    span = window_end - effective_start
    safe_ceiling = max(effective_start, window_end - min(0.05, span * 0.1))
    interval_capped = False
    if interval is not None:
        if not math.isfinite(interval) or interval <= 0:
            raise ValueError('Interval must be positive')
        times = []
        t = effective_start
        while t < window_end:
            if len(times) >= 60:
                interval_capped = True
                break
            times.append(round(min(t, safe_ceiling), 2))
            t += interval
    else:
        if not 1 <= count <= 60:
            raise ValueError('Count must be between 1 and 60 tiles')
        if count == 1:
            times = [round(min(effective_start + span / 2, safe_ceiling), 2)]
        else:
            step = span / count
            times = [round(min(effective_start + step * (i + 0.5), safe_ceiling), 2) for i in range(count)]
    if not times:
        raise ValueError('No timestamps selected for scouting')

    tiles = []
    sampled_times = []
    missing_times = []
    with tempfile.TemporaryDirectory(prefix='video-scout-') as tmp:
        tmp_dir = Path(tmp)
        for idx, t in enumerate(times):
            tile_path = tmp_dir / f't-{idx:03d}.jpg'
            extracted = False
            for candidate_t in (t, max(video_start, round(t - 0.25, 2))):
                try:
                    if _extract_tile(media, candidate_t, tile_path, tile_width, timeout,
                                     is_mpegts=is_mpegts, fmt_start=fmt_start):
                        extracted = True
                        break
                except (OSError, subprocess.SubprocessError):
                    tile_path.unlink(missing_ok=True)
            if not extracted:
                missing_times.append(t)
                continue
            with Image.open(tile_path) as im:
                frame = im.convert('RGB')
            draw = ImageDraw.Draw(frame)
            label = format_stamp(source_origin + t)
            bbox = draw.textbbox((0, 0), label)
            tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
            draw.rectangle([4, 4, 12 + tw, 10 + th], fill=(0, 0, 0))
            draw.text((8, 6), label, fill=(255, 230, 80))
            tiles.append(frame)
            sampled_times.append(t)

    if not tiles:
        raise ValueError('Could not extract any scout tiles from the video stream')

    w, h = tiles[0].size
    rows = (len(tiles) + cols - 1) // cols
    sheet = Image.new('RGB', (cols * w, rows * h), (20, 20, 20))
    for idx, frame in enumerate(tiles):
        if frame.size != (w, h):
            frame = frame.resize((w, h))
        sheet.paste(frame, ((idx % cols) * w, (idx // cols) * h))

    output.parent.mkdir(parents=True, exist_ok=True)
    save_kwargs = {'quality': 85} if output.suffix.lower() in {'.jpg', '.jpeg'} else {}
    staged = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=output.parent, prefix='.scout-', suffix=output.suffix or '.jpg', delete=False
        ) as handle:
            staged = Path(handle.name)
        sheet.save(staged, **save_kwargs)
        after = media.stat()
        unchanged = (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns)
        if not unchanged:
            raise ValueError('Source changed during scouting')
        commit_staged_exclusive(staged, output)
    finally:
        if staged and staged.exists():
            staged.unlink(missing_ok=True)

    return {
        'status': 'scout_sheet_ready',
        'media': str(media),
        'output': str(output),
        'source_duration_seconds': round(video_end, 2),
        'video_start_seconds': round(video_start, 2),
        'source_resolution': [src_w, src_h],
        'source_origin_seconds': source_origin,
        'window_seconds': [round(effective_start, 2), round(window_end, 2)],
        'tile_count': len(sampled_times),
        'interval_capped': interval_capped,
        'missing_local_seconds': missing_times,
        'sampled_local_seconds': sampled_times,
        'sampled_source_stamps': [format_stamp(source_origin + t) for t in sampled_times],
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
        # Validate all output targets up front so a manifest collision never leaves an orphan sheet.
        if protects_alias(args.media, args.output):
            raise ValueError('Output must not overwrite source')
        if args.output.exists():
            raise FileExistsError(f'Choose a new output image path; existing file is protected: {args.output}')
        if args.manifest:
            if protects_alias(args.media, args.manifest) or protects_alias(args.output, args.manifest):
                raise ValueError('Manifest must not alias source or output image')
            if args.manifest.exists():
                raise FileExistsError(f'Manifest path already exists: {args.manifest}')
        result = scout(
            args.media, args.output, args.start, args.end, args.count,
            args.interval, args.cols, args.tile_width, args.source_origin,
        )
        if args.manifest:
            write_json_exclusive(args.manifest, result)
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f'{type(exc).__name__}: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
