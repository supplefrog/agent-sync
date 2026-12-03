"""Map silence, scene changes, and suggested packets in read-only local media."""

import argparse
import json
import math
from pathlib import Path
import re
import subprocess
import sys

from capture_frames import scene_seconds
from source_ready import MEDIA_INPUT_OPTIONS, write_receipt


def interval(start, end):
    return {'start': round(start, 6), 'end': round(end, 6), 'duration': round(end - start, 6)}


def silence_intervals(media, duration, silence_db, min_silence):
    result = subprocess.run(
        ['ffmpeg', '-nostdin', '-hide_banner', '-v', 'info', '-nostats', '-xerror',
         *MEDIA_INPUT_OPTIONS, '-i', str(media), '-map', '0:a:0', '-vn', '-sn',
         '-af', f'silencedetect=noise={silence_db}dB:d={min_silence:.9f}', '-f', 'null', '-'],
        capture_output=True, text=True, encoding='utf-8', errors='replace', check=True,
    )
    breaks = []
    start = None
    for edge, value in re.findall(r'\bsilence_(start|end):\s+([-+\d.eE]+)', result.stderr):
        second = min(duration, max(0, float(value)))
        if edge == 'start':
            start = second
        elif start is not None:
            if second > start:
                breaks.append(interval(start, second))
            start = None
    if start is not None and start < duration:
        breaks.append(interval(start, duration))
    return breaks


def active_intervals(breaks, duration):
    cursor = 0
    for silent in breaks:
        if silent['start'] > cursor:
            yield interval(cursor, silent['start'])
        cursor = silent['end']
    if cursor < duration:
        yield interval(cursor, duration)


def high_activity_windows(changes, duration):
    """Use runs of at least three sampled changes, no more than four seconds apart."""
    cluster = []
    # Flush the last cluster at EOF.
    for second in [*changes, math.inf]:
        if cluster and second - cluster[-1] > 4:
            if len(cluster) >= 3:
                yield {
                    **interval(max(0, cluster[0] - 1), min(duration, cluster[-1] + 1)),
                    'scene_change_count': len(cluster),
                }
            cluster = []
        cluster.append(second)


def merge_intervals(spans):
    ordered = sorted((s['start'], s['end']) for s in spans if s['end'] > s['start'])
    merged = []
    for start, end in ordered:
        if merged and start <= merged[-1][1] + 1e-6:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return [interval(start, end) for start, end in merged]


def recommend_packets(active, windows, packet_duration, overlap):
    # Preserve silent visual demonstrations by unioning active speech with high-activity visual windows.
    covered = merge_intervals([*active, *windows])
    for segment in covered:
        start, end = segment['start'], segment['end']
        bands = []
        for window in windows:
            left, right = max(start, window['start']), min(end, window['end'])
            if left < right:
                if left > start:
                    bands.append((left, 'audio_plus_keyframes'))
                bands.append((right, 'native_video'))
                start = right
        if start < end:
            bands.append((end, 'audio_plus_keyframes'))

        cursor = segment['start']
        for boundary, mode in bands:
            while cursor < boundary:
                left = max(segment['start'], cursor - overlap)
                right = min(boundary, round(left + packet_duration, 6))
                yield {**interval(left, right), 'mode': mode}
                cursor = right


def map_timeline(media, *, silence_db=-40, min_silence=15, scene_threshold=.30,
                 packet_duration=480, overlap=10, skip_scene=False):
    media = Path(media).resolve()
    if not math.isfinite(silence_db) or not math.isfinite(min_silence) or min_silence <= 0:
        raise ValueError('Silence threshold must be finite and minimum silence must be positive')
    packet_duration, overlap = round(packet_duration, 6), round(overlap, 6)
    if not 0 <= overlap < packet_duration <= 600:
        raise ValueError('Use 0 <= overlap < packet duration <= 600 seconds')
    before = media.stat()
    probe = subprocess.run(
        ['ffprobe', '-v', 'error', *MEDIA_INPUT_OPTIONS, '-show_format', '-show_streams',
         '-of', 'json', str(media)],
        capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=20, check=True,
    )
    data = json.loads(probe.stdout)
    duration = round(float(data['format'].get('duration', 'nan')), 6)
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError('Expected a positive, finite media duration')
    kinds = {stream['codec_type'] for stream in data['streams']}
    if not kinds.intersection({'audio', 'video'}):
        raise ValueError('Media must contain audio or video')
    silent = silence_intervals(media, duration, silence_db, min_silence) if 'audio' in kinds else []
    active = list(active_intervals(silent, duration))
    changes = []
    if not skip_scene and 'video' in kinds:
        changes = [second for second in scene_seconds(media, scene_threshold, sample_fps=1)
                   if second < duration]
    windows = list(high_activity_windows(changes, duration))
    packets = list(recommend_packets(active, windows, packet_duration, overlap))
    after = media.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError('Source changed during timeline mapping')
    return {
        'duration_seconds': duration,
        'silent_breaks': silent,
        'active_segments': active,
        'scene_changes': changes,
        'high_activity_windows': windows,
        'packets': packets,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('media', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--silence-db', type=float, default=-40)
    parser.add_argument('--min-silence', type=float, default=15)
    parser.add_argument('--scene-threshold', type=float, default=.30)
    parser.add_argument('--packet-duration', type=float, default=480)
    parser.add_argument('--overlap', type=float, default=10)
    parser.add_argument('--skip-scene', action='store_true')
    args = parser.parse_args()
    try:
        if args.output.resolve() == args.media.resolve() or (
                args.output.exists() and args.media.samefile(args.output)):
            raise ValueError('Manifest must not overwrite source')
        if args.output.exists():
            raise FileExistsError(f'Choose a new output file; existing manifest is protected: {args.output}')
        result = map_timeline(args.media, silence_db=args.silence_db, min_silence=args.min_silence,
                              scene_threshold=args.scene_threshold, packet_duration=args.packet_duration,
                              overlap=args.overlap, skip_scene=args.skip_scene)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        write_receipt(args.output, result)
        return 0
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f'{type(exc).__name__}: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
