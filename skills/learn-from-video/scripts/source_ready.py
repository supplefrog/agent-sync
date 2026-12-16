"""Validate bounded local video or audio before dispatch.

Exit 0 means decodable media, NOT source fidelity or lesson acceptance.
Requires ffmpeg and ffprobe on PATH. A failed attempt replaces stale readiness.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys

from media_common import (
    DEFAULT_PACKET_MAX_BYTES,
    MEDIA_INPUT_OPTIONS,
    parse_rate,
    probe_media,
    protects_alias,
    run_media,
    stream_time_bounds,
    write_receipt_replace as write_receipt,
)


def _stream_duration_bounds(stream, kind, expected_duration):
    """Return (floor_tolerance, ceil_tolerance) scaled to video frame granularity."""
    if kind == 'video':
        fps = parse_rate(stream.get('avg_frame_rate')) or parse_rate(stream.get('r_frame_rate'))
        if fps and fps > 0:
            frame_step = 1.0 / fps
            return max(0.15, frame_step + 0.05), max(1.0, frame_step + 0.5)
    return 0.15, 1.0


def _stream_start_offset(stream, format_start):
    raw = stream.get('start_time')
    if raw is None or raw == 'N/A':
        return 0.0
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(val):
        return 0.0
    return max(0.0, val - format_start)


def check(media, duration, min_height=1, require_audio=False, max_bytes=DEFAULT_PACKET_MAX_BYTES,
          *, audio_only=False):
    media = Path(media).resolve()
    if not math.isfinite(duration) or not 0 < duration <= 600:
        raise ValueError('Expected duration must be finite and within 600 seconds; validate larger sources in bounded packets')
    before = media.stat()
    if not 0 < before.st_size <= max_bytes:
        raise ValueError('Empty media or storage budget exceeded')
    data = probe_media(media, timeout=20)
    fmt = data.get('format', {})
    try:
        format_start = float(fmt.get('start_time', 0.0))
        if not math.isfinite(format_start):
            format_start = 0.0
    except (TypeError, ValueError):
        format_start = 0.0
    video = next((s for s in data.get('streams', []) if s.get('codec_type') == 'video'), None)
    audio = next((s for s in data.get('streams', []) if s.get('codec_type') == 'audio'), None)
    if not audio_only and (not video or video.get('height', 0) < min_height):
        raise ValueError('Missing video or insufficient image height')
    if (require_audio or audio_only) and not audio:
        raise ValueError('Required audio unavailable')
    streams = {} if audio_only else {'video': video}
    if require_audio or audio_only:
        streams['audio'] = audio

    tolerances = {}
    start_offsets = {}
    for kind, stream in streams.items():
        floor_tol, ceil_tol = _stream_duration_bounds(stream, kind, duration)
        tolerances[kind] = {'floor_seconds': round(floor_tol, 4), 'ceil_seconds': round(ceil_tol, 4)}
        offset = _stream_start_offset(stream, format_start)
        start_offsets[kind] = round(offset, 6)
        if offset > max(0.5, floor_tol):
            raise ValueError(
                f'Stream {kind} starts late ({offset:.2f}s after container start) and does not cover the start of the interval'
            )
        st_start, st_end = stream_time_bounds(stream, fmt)
        if st_start is not None and st_end is not None and st_end > st_start:
            actual = st_end - st_start
        else:
            actual = float(stream.get('duration', fmt.get('duration', 'nan')))
        if not math.isfinite(actual) or not duration - floor_tol <= actual <= duration + ceil_tol:
            raise ValueError('Media duration does not cover the expected bounded interval')

    coverage = {}
    frames = 0
    for kind, stream in streams.items():
        floor_tol, ceil_tol = _stream_duration_bounds(stream, kind, duration)
        mapping = '0:v:0' if kind == 'video' else '0:a:0'
        decode = run_media(
            ['ffmpeg', '-v', 'error', '-nostdin', '-xerror', '-err_detect', 'explode',
             *MEDIA_INPUT_OPTIONS, '-i', str(media), '-map', mapping,
             '-progress', 'pipe:1', '-f', 'null', '-'],
            timeout=180,
            check=True,
        )
        progress = dict(line.split('=', 1) for line in decode.stdout.splitlines() if '=' in line)
        endpoint = float(progress.get('out_time_us', '0')) / 1_000_000
        if not math.isfinite(endpoint) or not duration - floor_tol <= endpoint <= duration + ceil_tol:
            raise ValueError(f'Decoded {kind} did not cover the expected bounded interval')
        coverage[kind] = round(endpoint, 6)
        if kind == 'video':
            frames = int(progress.get('frame', '0'))
            if frames <= 0:
                raise ValueError('No video frames decoded')

    digest = hashlib.sha256()
    with media.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            digest.update(block)
    after = media.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError('Source changed during validation')
    video_info = None if audio_only else {
        'codec': video['codec_name'],
        'width': video['width'],
        'height': video['height'],
        'duration': video.get('duration'),
        'fps': round(parse_rate(video.get('avg_frame_rate')) or parse_rate(video.get('r_frame_rate')) or 0.0, 3) or None,
    }
    return {
        'status': 'media_ready_not_semantically_reviewed',
        'media': str(media),
        'bytes': after.st_size,
        'mtime_ns': after.st_mtime_ns,
        'sha256': digest.hexdigest(),
        'expected_duration': duration,
        'measured_stream_start_offsets': start_offsets,
        'duration_tolerance_seconds': tolerances,
        'video': video_info,
        'audio_present': bool(audio),
        'full_decode_passed': True,
        'decoded_frames': frames,
        'decoded_end_seconds': coverage,
        'perceptual_review': False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('media', type=Path)
    parser.add_argument('--duration', type=float, required=True)
    parser.add_argument('--min-height', type=int, default=1)
    parser.add_argument('--require-audio', action='store_true')
    parser.add_argument('--audio-only', action='store_true', help='Validate the audio track alone')
    parser.add_argument('--max-bytes', type=int, default=DEFAULT_PACKET_MAX_BYTES)
    parser.add_argument('--receipt', type=Path, required=True)
    args = parser.parse_args()
    if protects_alias(args.media, args.receipt):
        parser.error('Receipt must not overwrite source')
    args.receipt.parent.mkdir(parents=True, exist_ok=True)
    write_receipt(args.receipt, {'status': 'blocked_validation_incomplete'})
    try:
        result = check(args.media, args.duration, args.min_height, args.require_audio, args.max_bytes,
                       audio_only=args.audio_only)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        result = {'status': 'blocked', 'error_type': type(exc).__name__, 'reason': str(exc)[:600]}
    write_receipt(args.receipt, result)
    print(json.dumps(result, indent=2))
    return 0 if result['status'] == 'media_ready_not_semantically_reviewed' else 1


if __name__ == '__main__':
    sys.exit(main())
