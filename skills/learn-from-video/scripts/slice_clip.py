"""Slice a bounded, watchable clip or audio packet from read-only local media.

Native-video mode (default) creates a compact H.264/AAC MP4 (<=10 min) ready
for direct audiovisual inspection. Audio-only mode (--audio-only) extracts a
bounded mono audio file for fallback ASR/listening. Requires ffmpeg & ffprobe.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile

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
        'timestamp_mapping': f'source_seconds = {source_origin + start} + clip_seconds',
        'timing_note': ('Two-stage re-encode uses fast input seek for preroll and decoded trimming '
                        'at the requested start. The first video frame follows source frame '
                        'and output frame-rate granularity.'),
    }


def slice_batch(media, manifest, output_dir, *, workers=4, overlap=0.0,
                receipt=None, audio_only=False, force_video=False, **encoding):
    if workers < 1 or not math.isfinite(overlap) or overlap < 0:
        raise ValueError('Workers must be positive and overlap must be finite and nonnegative')
    if audio_only and force_video:
        raise ValueError('Use either --audio-only or --force-video, not both')
    packets = json.loads(Path(manifest).read_text(encoding='utf-8-sig'))['packets']
    if not isinstance(packets, list):
        raise ValueError('Manifest packets must be an array')
    output_dir = Path(output_dir).resolve()
    jobs = []
    previous_bounds = None
    previous_left = None
    for index, packet in enumerate(packets, 1):
        start = float(packet['start'])
        end = float(packet['end']) if 'end' in packet else start + float(packet['duration'])
        if not math.isfinite(start) or not math.isfinite(end) or not 0 <= start < end:
            raise ValueError(f'Packet {index} needs finite bounds with 0 <= start < end')
        left = start
        if previous_bounds is not None:
            previous_start, previous_end = previous_bounds
            if start < previous_start:
                raise ValueError('Manifest packets must be sorted by start')
            if start <= previous_end + 1e-6:
                left = min(start, max(previous_left, previous_end - overlap))
        duration = round(end - left, 6)
        if not 0 < duration <= 600:
            raise ValueError(f'Packet {index} duration with overlap must be within 600 seconds')
        mode = packet.get('mode')
        packet_audio_only = True if audio_only else (False if force_video else mode == 'audio_plus_keyframes')
        extension = '.wav' if packet_audio_only else '.mp4'
        target = output_dir / f'packet-{index:03d}{extension}'
        if target.exists():
            raise FileExistsError(f'Existing packet is protected: {target}')
        if receipt and target.resolve() == Path(receipt).resolve():
            raise ValueError('Receipt must not overwrite a batch packet')
        jobs.append((target, left, duration, mode, packet_audio_only))
        previous_bounds = start, end
        previous_left = left

    def run(job):
        target, start, duration, mode, packet_audio_only = job
        staged = Path(staging) / target.name
        try:
            result = slice_media(media, staged, start, duration, audio_only=packet_audio_only, **encoding)
            target.touch(exist_ok=False)
            try:
                staged.replace(target)
            except OSError:
                target.unlink(missing_ok=True)
                raise
            result['output'] = str(target)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            result = {'status': 'blocked', 'output': str(target),
                      'reason': f'{type(exc).__name__}: {exc}'}
        if mode is not None:
            result['recommended_mode'] = mode
        return result

    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.slice-batch-', dir=output_dir) as staging, \
            ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(run, jobs))
    status = 'blocked' if any(result['status'] == 'blocked' for result in results) else 'sliced_batch_ready'
    return {'status': status, 'packets': results}


def protects_input(receipt, path):
    return receipt.resolve() == path.resolve() or (
        receipt.exists() and path.exists() and receipt.samefile(path))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('media', type=Path)
    parser.add_argument('--start', type=float)
    parser.add_argument('--duration', type=float)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--batch-manifest', '--manifest', type=Path, help='Slice the manifest packets in order')
    parser.add_argument('--output-dir', type=Path, help='Directory for numbered batch packets')
    parser.add_argument('--workers', type=int, default=4)
    parser.add_argument('--overlap', type=float, default=0.0,
                        help='Minimum shared seconds between adjacent batch cuts, preserving existing overlap')
    parser.add_argument('--height', type=int, default=720)
    parser.add_argument('--crf', type=int, default=28)
    parser.add_argument('--audio-bitrate', default='64k')
    parser.add_argument('--fps', type=float, default=None, help='Optional output FPS (e.g., 2 for long slide/lecture packets)')
    parser.add_argument('--mono', action='store_true', help='Downmix audio to mono (smaller speech packets)')
    parser.add_argument('--audio-only', action='store_true')
    parser.add_argument('--force-video', action='store_true',
                        help='Encode all batch packets as MP4 video even when manifest recommends audio_plus_keyframes')
    parser.add_argument('--max-bytes', type=int, default=50_000_000)
    parser.add_argument('--source-origin', type=float, default=0.0)
    parser.add_argument('--receipt', type=Path, default=None)
    args = parser.parse_args()
    single_values = (args.start, args.duration, args.output)
    if args.batch_manifest:
        if not args.output_dir or any(value is not None for value in single_values):
            parser.error('Use --batch-manifest with --output-dir instead of --start, --duration, and --output')
    elif args.output_dir or args.overlap or any(value is None for value in single_values):
        parser.error('Use --start, --duration, and --output for a single slice')
    encoding = dict(height=args.height, crf=args.crf, audio_bitrate=args.audio_bitrate,
                    audio_only=args.audio_only, max_bytes=args.max_bytes, source_origin=args.source_origin,
                    fps=args.fps, mono=args.mono)
    try:
        protected = [args.media, args.batch_manifest or args.output]
        if args.receipt and any(protects_input(args.receipt, path) for path in protected):
            raise ValueError('Receipt must not overwrite an input or output')
        if args.batch_manifest:
            result = slice_batch(args.media, args.batch_manifest, args.output_dir, workers=args.workers,
                                 overlap=args.overlap, receipt=args.receipt, force_video=args.force_video, **encoding)
        else:
            result = slice_media(args.media, args.output, args.start, args.duration, **encoding)
        if args.receipt:
            args.receipt.parent.mkdir(parents=True, exist_ok=True)
            write_receipt(args.receipt, result)
        print(json.dumps(result, indent=2))
        return int(result['status'] == 'blocked')
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(f'{type(exc).__name__}: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
