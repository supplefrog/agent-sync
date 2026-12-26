"""Shared read-only media probing, UTF-8 subprocess execution, and exclusive file helpers."""

import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

# Reject playlist/reference demuxers before they can open nested resources.
# MOV external data references remain disabled by FFmpeg's default demuxer policy.
MEDIA_INPUT_OPTIONS = [
    '-protocol_whitelist', 'file',
    '-format_whitelist', 'mov,matroska,webm,avi,mpegts,mpeg,flv,ogg,wav,mp3,aac,flac,asf',
]

# Single source of truth for bounded packet limits (keeps headroom under 24 MiB attachment caps).
DEFAULT_PACKET_MAX_BYTES = 23_000_000
DEFAULT_BATCH_AUDIO_EXT = '.m4a'


def run_media(cmd, *, timeout=None, check=True):
    """Run an ffmpeg/ffprobe command with explicit UTF-8 decoding (safe on Windows cp1252)."""
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        timeout=timeout,
        check=check,
    )


def safe_float(raw, default=None):
    """Parse a finite float safely (tolerates None, '', and ffprobe 'N/A')."""
    if raw is None or raw == '' or raw == 'N/A':
        return default
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return default
    return val if math.isfinite(val) else default


def parse_rate(raw):
    """Parse an ffprobe rational frame-rate string such as '30000/1001' or '2/1'."""
    if not raw or raw in {'0/0', 'N/A'}:
        return None
    try:
        if '/' in str(raw):
            num, den = str(raw).split('/', 1)
            den_f = float(den)
            if den_f <= 0:
                return None
            val = float(num) / den_f
        else:
            val = float(raw)
    except (TypeError, ValueError):
        return None
    return val if math.isfinite(val) and val > 0 else None


def parse_tag_duration(raw):
    """Parse HH:MM:SS.nnnnnn stream duration tags (standard in Matroska/WebM containers)."""
    if not raw or not isinstance(raw, str):
        return None
    parts = raw.strip().split(':')
    if len(parts) != 3:
        return None
    try:
        val = int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    except ValueError:
        return None
    return val if math.isfinite(val) and val > 0 else None


def stream_tag_duration_seconds(stream):
    """Return the parsed tags.DURATION value in seconds if present on a stream."""
    if not stream:
        return None
    tags = stream.get('tags') or {}
    for key, val in tags.items():
        if key.upper() == 'DURATION':
            parsed = parse_tag_duration(val)
            if parsed is not None:
                return parsed
    return None


def _frame_count_seconds(stream):
    """Return nb_frames / fps, the last-resort duration for streams without duration metadata."""
    fps = parse_rate(stream.get('avg_frame_rate')) or parse_rate(stream.get('r_frame_rate'))
    try:
        seconds = int(stream.get('nb_frames') or 0) / fps if fps else 0
    except (TypeError, ValueError):
        return None
    return seconds if math.isfinite(seconds) and seconds > 0 else None


def stream_duration_seconds(stream):
    """Return a stream's own duration from stream.duration, tags.DURATION (MKV/WebM), or nb_frames/fps."""
    if not stream:
        return None
    direct = safe_float(stream.get('duration'))
    if direct is not None and direct > 0:
        return direct
    tag_dur = stream_tag_duration_seconds(stream)
    if tag_dur is not None:
        return tag_dur
    return _frame_count_seconds(stream)


def stream_time_bounds(stream, fmt_data):
    """Return (start_offset, end_seconds) for a stream on the common container clock."""
    if not stream:
        return None, None
    fmt = fmt_data or {}
    fmt_name = str(fmt.get('format_name', '')).lower()
    is_matroska = 'matroska' in fmt_name or 'webm' in fmt_name
    fmt_start = safe_float(fmt.get('start_time'), 0.0)
    raw_fmt_dur = safe_float(fmt.get('duration'))
    # FFmpeg's Matroska demuxer reports format.duration as max_pts from 0 (not max_pts - fmt_start)
    # when format.start_time > 0 (e.g. -output_ts_offset 5 on a 2s clip reports start_time=5, duration=7).
    fmt_dur = raw_fmt_dur
    if is_matroska and fmt_start > 0 and raw_fmt_dur is not None and raw_fmt_dur > fmt_start:
        fmt_dur = round(raw_fmt_dur - fmt_start, 6)
    st = safe_float(stream.get('start_time'), fmt_start)
    start_offset = max(0.0, round(st - fmt_start, 6))

    direct = safe_float(stream.get('duration'))
    tag_dur = stream_tag_duration_seconds(stream)

    end_candidates = []
    if direct is not None and direct > 0:
        end_candidates.append(round(start_offset + direct, 6))
    if tag_dur is not None and tag_dur > 0:
        if is_matroska:
            # FFmpeg's Matroska/WebM muxer writes tags.DURATION as the track's end timestamp
            # on the container clock (max_pts from 0), NOT as a relative span added to start_offset.
            # Use strict > start_offset so a relative span equal to start_offset never collapses to 0s.
            tag_end = round(tag_dur - fmt_start, 6)
            end_candidates.append(tag_end if tag_end > start_offset else round(start_offset + tag_dur, 6))
        else:
            end_candidates.append(round(start_offset + tag_dur, 6))

    if not end_candidates:
        frame_dur = _frame_count_seconds(stream)
        if frame_dur is not None:
            end_candidates.append(round(start_offset + frame_dur, 6))

    if fmt_dur is not None and fmt_dur > 0:
        end_candidates.append(round(fmt_dur, 6))

    if not end_candidates:
        return start_offset, None
    end_sec = min(end_candidates)
    return start_offset, max(start_offset, end_sec)


def container_duration_seconds(fmt_data, streams=None):
    """Return finite container span on the rebased [0, duration] clock (handles positive-start Matroska/WebM)."""
    fmt = fmt_data or {}
    raw_dur = safe_float(fmt.get('duration'))
    if raw_dur is None or raw_dur <= 0:
        return None
    fmt_name = str(fmt.get('format_name', '')).lower()
    fmt_start = safe_float(fmt.get('start_time'), 0.0)
    if ('matroska' in fmt_name or 'webm' in fmt_name) and fmt_start > 0 and raw_dur > fmt_start:
        rebased = round(raw_dur - fmt_start, 6)
        if streams:
            stream_ends = [
                end for s in streams
                if s.get('codec_type') in {'video', 'audio'}
                for _, end in (stream_time_bounds(s, fmt),)
                if end is not None and end > 0
            ]
            if stream_ends:
                return min(round(raw_dur, 6), max(rebased, max(stream_ends)))
        return rebased
    return round(raw_dur, 6)


def probe_media(media, *, timeout=20):
    """Probe local media format and streams under the read-only format whitelist."""
    probe = run_media(
        ['ffprobe', '-v', 'error', *MEDIA_INPUT_OPTIONS,
         '-show_format', '-show_streams', '-of', 'json', str(media)],
        timeout=timeout,
        check=True,
    )
    return json.loads(probe.stdout)


def probe_video_bounds(media):
    """Return (video_start, video_end, display_width, display_height, is_mpegts, fmt_start) on the container clock."""
    data = probe_media(media, timeout=20)
    video = next((s for s in data.get('streams', []) if s.get('codec_type') == 'video'), None)
    if not video:
        raise ValueError('No video stream found')
    fmt = data.get('format', {})
    is_mpegts = 'mpegts' in str(fmt.get('format_name', '')).lower()
    video_start, video_end = stream_time_bounds(video, fmt)
    if video_end is None or video_end <= 0:
        raise ValueError('Could not determine finite positive video duration')
    width, height = int(video.get('width', 0)), int(video.get('height', 0))
    # FFmpeg applies the display rotation before scaling or cropping.
    rotation = next((item['rotation'] for item in video.get('side_data_list', []) if 'rotation' in item),
                    (video.get('tags') or {}).get('rotate', 0))
    if round(safe_float(rotation, 0)) % 180 == 90:
        width, height = height, width
    return video_start or 0.0, video_end, width, height, is_mpegts, safe_float(fmt.get('start_time'), 0.0)


def sha256_file(path):
    """Return a file's SHA-256 hex digest without loading it whole."""
    digest = hashlib.sha256()
    with Path(path).open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def format_stamp(seconds, *, always_hours=False):
    """Format nonnegative seconds as HH:MM:SS (or MM:SS when <1h and always_hours=False)."""
    total = max(0, int(round(seconds)))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if always_hours or h:
        return f'{h:02d}:{m:02d}:{s:02d}'
    return f'{m:02d}:{s:02d}'


def protects_alias(path_a, path_b):
    """Return True if two paths refer to the same location or existing inode."""
    a, b = Path(path_a), Path(path_b)
    return a.resolve() == b.resolve() or (a.exists() and b.exists() and a.samefile(b))


def write_receipt_replace(path, value):
    """Atomically replace a receipt file without truncating any aliased inode."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(
            mode='w', encoding='utf-8', dir=path.parent,
            prefix='.readiness-', suffix='.json', delete=False,
        ) as output:
            name = output.name
            json.dump(value, output, indent=2)
        os.replace(name, path)
    finally:
        if name and Path(name).exists():
            Path(name).unlink()


def write_json_exclusive(path, value):
    """Write JSON exclusively; fails atomically if path already exists."""
    path = Path(path)
    payload = json.dumps(value, indent=2)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as output:
        output.write(payload)


def commit_staged_exclusive(staged_path, target_path):
    """Publish a staged sibling file to target_path without overwriting any existing target."""
    staged = Path(staged_path)
    target = Path(target_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(staged, target)
    except FileExistsError:
        raise FileExistsError(f'Choose a new output path; existing outputs are protected: {target}') from None
    except OSError:
        # Fallback for filesystems that do not support hard links; still strictly O_EXCL.
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_BINARY', 0)
        try:
            fd = os.open(str(target), flags, 0o644)
        except FileExistsError:
            raise FileExistsError(f'Choose a new output path; existing outputs are protected: {target}') from None
        try:
            with os.fdopen(fd, 'wb') as dst, staged.open('rb') as src:
                shutil.copyfileobj(src, dst)
        except Exception:
            target.unlink(missing_ok=True)
            raise
    finally:
        staged.unlink(missing_ok=True)
