"""Slice a bounded, watchable clip or audio packet from read-only local media.

Native-video mode (default) creates a compact H.264/AAC MP4 (<=10 min) ready
for direct audiovisual inspection. Audio-only mode (--audio-only) extracts a
bounded mono audio file for fallback ASR/listening. Requires ffmpeg & ffprobe.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys

from source_ready import MEDIA_INPUT_OPTIONS, write_receipt

OUTPUT_PROBE_OPTIONS = ['-protocol_whitelist', 'file', '-format_whitelist',
                        'mov,matroska,webm,avi,mpegts,mpeg,flv,ogg,wav,mp3,aac']


def slice_media(media, output, start, duration, height=720, crf=28,
                audio_bitrate='64k', audio_only=False, max_bytes=50_000_000,
                source_origin=0.0, timeout=240, fps=None, mono=False):
    media, output = Path(media).resolve(), Path(output).resolve()
    if output.exists():
        raise FileExistsError('Choose a new output path; existing outputs are protected')
    if media == output:
        raise ValueError('Output must not match source')
    if not math.isfinite(start) or start < 0 or not math.isfinite(source_origin) or source_origin < 0:
        raise ValueError('Start and source_origin must be finite and nonnegative')
    if not math.isfinite(duration) or not 0 < duration <= 600:
        raise ValueError('Duration must be finite and within 600 seconds (10 minutes)')
    if not 144 <= height <= 1080 or not 18 <= crf <= 40 or not 1 <= max_bytes <= 250_000_000:
        raise ValueError('Encoding or size bounds exceeded')
    if fps is not None and (not math.isfinite(fps) or not 0.5 <= fps <= 60):
        raise ValueError('fps must be between 0.5 and 60')

    before = media.stat()
    output.parent.mkdir(parents=True, exist_ok=True)
    # Two-stage seek: fast keyframe jump before -i, frame-accurate trim after -i.
    # Avoids MPEG-TS / long-GOP audio-video start offsets where video starts late.
    coarse = max(0.0, start - 5.0)
    fine = start - coarse
    seek_args = (['-ss', f'{coarse:.3f}'] if coarse > 0 else []) + ['-i', str(media)] + (
        ['-ss', f'{fine:.3f}'] if fine > 0 else []
    )

    if audio_only:
        ext = output.suffix.lower()
        codec = ['-c:a', 'pcm_s16le'] if ext == '.wav' else ['-c:a', 'aac', '-b:a', audio_bitrate]
        cmd = [
            'ffmpeg', '-nostdin', '-hide_banner', '-v', 'error',
            *MEDIA_INPUT_OPTIONS, *seek_args,
            '-t', str(duration), '-vn', '-sn', '-ac', '1', '-ar', '16000',
            *codec, '-n', str(output),
        ]
    else:
        vf_parts = ([f'fps={fps}'] if fps is not None else []) + [f'scale=-2:min({height}\\,ih)']
        audio_ch = ['-ac', '1'] if mono else []
        cmd = [
            'ffmpeg', '-nostdin', '-hide_banner', '-v', 'error',
            *MEDIA_INPUT_OPTIONS, *seek_args,
            '-t', str(duration), '-map', '0:v:0', '-map', '0:a:0?',
            '-vf', ','.join(vf_parts),
            '-c:v', 'libx264', '-preset', 'veryfast', '-crf', str(crf), '-pix_fmt', 'yuv420p',
            '-c:a', 'aac', *audio_ch, '-b:a', audio_bitrate, '-movflags', '+faststart',
            '-n', str(output),
        ]

    try:
        subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=True)
        size = output.stat().st_size
        if size <= 0 or size > max_bytes:
            output.unlink(missing_ok=True)
            raise ValueError(f'Sliced file ({size} bytes) exceeds budget ({max_bytes} bytes)')
        probe = subprocess.run(
            ['ffprobe', '-v', 'error', *OUTPUT_PROBE_OPTIONS,
             '-show_format', '-show_streams', '-of', 'json', str(output)],
            capture_output=True, text=True, timeout=20, check=True,
        )
        data = json.loads(probe.stdout)
        actual_dur = float(data.get('format', {}).get('duration', 'nan'))
        if not math.isfinite(actual_dur) or actual_dur <= 0:
            output.unlink(missing_ok=True)
            raise ValueError('Sliced media has invalid duration')
        digest = hashlib.sha256()
        with output.open('rb') as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b''):
                digest.update(chunk)
    except Exception:
        output.unlink(missing_ok=True)
        raise

    after = media.stat()
    unchanged = (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns)
    if not unchanged:
        output.unlink(missing_ok=True)
        raise ValueError('Source changed during slicing')

    streams = data.get('streams', [])
    v_stream = next((s for s in streams if s.get('codec_type') == 'video'), None)
    a_stream = next((s for s in streams if s.get('codec_type') == 'audio'), None)

    return {
        'status': 'sliced_packet_ready',
        'mode': 'audio_only' if audio_only else 'native_video',
        'source': str(media),
        'output': str(output),
        'bytes': size,
        'sha256': digest.hexdigest(),
        'requested_start_seconds': start,
        'source_origin_seconds': source_origin + start,
        'requested_duration_seconds': duration,
        'actual_duration_seconds': round(actual_dur, 3),
        'video': {'width': v_stream['width'], 'height': v_stream['height'], 'codec': v_stream['codec_name']} if v_stream else None,
        'audio_present': bool(a_stream),
        'source_size_mtime_unchanged': unchanged,
        'timestamp_mapping': f'source_seconds = {source_origin + start} + clip_seconds (approximate fast-seek origin)',
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('media', type=Path)
    parser.add_argument('--start', type=float, required=True)
    parser.add_argument('--duration', type=float, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--height', type=int, default=720)
    parser.add_argument('--crf', type=int, default=28)
    parser.add_argument('--audio-bitrate', default='64k')
    parser.add_argument('--fps', type=float, default=None, help='Optional output FPS (e.g., 2 for long slide/lecture packets)')
    parser.add_argument('--mono', action='store_true', help='Downmix audio to mono (smaller speech packets)')
    parser.add_argument('--audio-only', action='store_true')
    parser.add_argument('--max-bytes', type=int, default=50_000_000)
    parser.add_argument('--source-origin', type=float, default=0.0)
    parser.add_argument('--receipt', type=Path, default=None)
    args = parser.parse_args()
    try:
        result = slice_media(
            args.media, args.output, args.start, args.duration,
            args.height, args.crf, args.audio_bitrate, args.audio_only,
            args.max_bytes, args.source_origin, fps=args.fps, mono=args.mono,
        )
        if args.receipt:
            if args.receipt.resolve() in {args.media.resolve(), args.output.resolve()}:
                raise ValueError('Receipt must not overwrite source or output')
            args.receipt.parent.mkdir(parents=True, exist_ok=True)
            write_receipt(args.receipt, result)
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f'{type(exc).__name__}: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
