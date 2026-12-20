"""Slice a bounded, watchable clip or audio packet from read-only local media.

Native-video mode (default) creates a compact H.264/AAC MP4 (<=10 min) ready
for direct audiovisual inspection. Audio-only mode (--audio-only) extracts a
bounded mono audio file for middle-tier listening or fallback ASR. Batch mode
(--batch-manifest) slices mapped packets concurrently and optionally extracts
settled keyframes (--with-keyframes) reusing the manifest's scene timestamps.
Requires ffmpeg & ffprobe.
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

from capture_frames import capture as capture_frames
from media_common import (
    DEFAULT_BATCH_AUDIO_EXT,
    DEFAULT_PACKET_MAX_BYTES,
    MEDIA_INPUT_OPTIONS,
    commit_staged_exclusive,
    parse_rate,
    probe_media,
    protects_alias,
    run_media,
    safe_float,
    stream_duration_seconds,
    stream_time_bounds,
    write_receipt_replace as write_receipt,
)

AUDIO_EXTENSIONS = {'.wav', '.m4a', '.opus', '.mp3', '.ogg', '.flac'}


def _audio_codec_args(ext, audio_bitrate):
    ext = ext.lower()
    if ext == '.wav':
        return ['-ac', '1', '-ar', '16000', '-c:a', 'pcm_s16le']
    if ext == '.m4a':
        return ['-ac', '1', '-c:a', 'aac', '-b:a', audio_bitrate]
    if ext in {'.opus', '.ogg'}:
        return ['-ac', '1', '-c:a', 'libopus', '-b:a', audio_bitrate]
    if ext == '.mp3':
        return ['-ac', '1', '-c:a', 'libmp3lame', '-b:a', audio_bitrate]
    if ext == '.flac':
        return ['-ac', '1', '-c:a', 'flac']
    raise ValueError(f'Unsupported audio extension: {ext}; choose from {sorted(AUDIO_EXTENSIONS)}')


def _stream_duration(stream, fmt):
    dur = stream_duration_seconds(stream)
    if dur is not None and dur > 0:
        return dur
    fmt_dur = safe_float((fmt or {}).get('duration'))
    return fmt_dur if (fmt_dur is not None and fmt_dur > 0) else float('nan')


def _duration_floor_tolerance(stream, audio_only, fps_override):
    if audio_only:
        return 0.25
    fps = fps_override or parse_rate(stream.get('avg_frame_rate')) or parse_rate(stream.get('r_frame_rate'))
    if fps and fps > 0:
        return max(0.25, (1.0 / fps) + 0.1)
    return 0.25


def slice_media(media, output, start, duration, height=720, crf=28,
                audio_bitrate='64k', audio_only=False, max_bytes=DEFAULT_PACKET_MAX_BYTES,
                source_origin=0.0, timeout=240, fps=None, mono=False):
    media, output = Path(media).resolve(), Path(output).resolve()
    if protects_alias(media, output):
        raise ValueError('Output must not match source')
    if output.exists():
        raise FileExistsError('Choose a new output path; existing outputs are protected')
    if not math.isfinite(start) or start < 0 or not math.isfinite(source_origin) or source_origin < 0:
        raise ValueError('Start and source_origin must be finite and nonnegative')
    if not math.isfinite(duration) or not 0 < duration <= 600:
        raise ValueError('Duration must be finite and within 600 seconds (10 minutes)')
    if not 144 <= height <= 1080 or not 18 <= crf <= 40 or not 1 <= max_bytes <= 250_000_000:
        raise ValueError('Encoding or size bounds exceeded')
    if fps is not None and (not math.isfinite(fps) or not 0.5 <= fps <= 60):
        raise ValueError('fps must be between 0.5 and 60')

    before = media.stat()
    src_probe = probe_media(media, timeout=20)
    src_fmt = src_probe.get('format', {})
    src_fmt_name = str(src_fmt.get('format_name', '')).lower()
    src_fmt_start = safe_float(src_fmt.get('start_time'), 0.0)
    src_streams = src_probe.get('streams', [])
    src_has_audio = any(s.get('codec_type') == 'audio' for s in src_streams)
    src_v_stream = next((s for s in src_streams if s.get('codec_type') == 'video'), None)
    src_fps = (
        (parse_rate(src_v_stream.get('avg_frame_rate')) or parse_rate(src_v_stream.get('r_frame_rate')))
        if src_v_stream else None
    )
    is_mpegts = 'mpegts' in src_fmt_name

    output.parent.mkdir(parents=True, exist_ok=True)
    ext = output.suffix.lower() or (DEFAULT_BATCH_AUDIO_EXT if audio_only else '.mp4')
    if is_mpegts:
        # MPEG-TS resets single-stream PTS to stream.start_time unless -copyts is set; trim on the
        # unified container clock (fmt_start + start .. fmt_start + start + duration) so delayed
        # streams and long GOPs always align accurately.
        t0 = src_fmt_start + start
        t1 = t0 + duration
        if audio_only:
            codec = _audio_codec_args(ext, audio_bitrate)
            cmd_tail = [
                '-map', '0:a:0', '-vn', '-sn',
                '-af', f'atrim=start={t0:.6f}:end={t1:.6f},asetpts=PTS-STARTPTS',
                *codec,
            ]
        else:
            # When a short packet is narrower than ~2 source frame periods (e.g. a 0.27s tail on 2fps video
            # or a 0.4s tail on 1fps video, even with explicit --fps 2), sample the held frame before trim
            # so trim never drops the displayed frame whose PTS < t0.
            pre_trim_fps = (
                [f'fps={min(25, max(10, int(math.ceil(2.0 / max(duration, 0.05)))))}']
                if (src_fps and duration < (2.0 / src_fps))
                else []
            )
            # Rebase BOTH video and audio to the shared cut origin t0 (PTS-(t0)/TB) rather than
            # independent PTS-STARTPTS so delayed-audio and delayed-video MPEG-TS keep exact A/V sync.
            vf_parts = pre_trim_fps + [f'trim=start={t0:.6f}:end={t1:.6f}', f'setpts=PTS-({t0:.6f})/TB'] + (
                [f'fps={fps}'] if fps is not None else []
            ) + [f'scale=-2:min({height}\\,ih)']
            audio_ch = ['-ac', '1'] if mono else []
            af_args = (
                ['-af', f'atrim=start={t0:.6f}:end={t1:.6f},asetpts=PTS-({t0:.6f})/TB']
                if src_has_audio else []
            )
            cmd_tail = [
                '-map', '0:v:0', '-map', '0:a:0?',
                '-vf', ','.join(vf_parts), *af_args,
                '-c:v', 'libx264', '-preset', 'veryfast', '-crf', str(crf), '-pix_fmt', 'yuv420p',
                '-c:a', 'aac', *audio_ch, '-b:a', audio_bitrate, '-movflags', '+faststart',
            ]
    elif audio_only:
        codec = _audio_codec_args(ext, audio_bitrate)
        cmd_tail = ['-t', str(duration), '-map', '0:a:0', '-vn', '-sn', *codec]
    else:
        vf_parts = ([f'fps={fps}'] if fps is not None else []) + [f'scale=-2:min({height}\\,ih)']
        audio_ch = ['-ac', '1'] if mono else []
        cmd_tail = [
            '-t', str(duration), '-map', '0:v:0', '-map', '0:a:0?',
            '-vf', ','.join(vf_parts),
            '-c:v', 'libx264', '-preset', 'veryfast', '-crf', str(crf), '-pix_fmt', 'yuv420p',
            '-c:a', 'aac', *audio_ch, '-b:a', audio_bitrate, '-movflags', '+faststart',
        ]

    def build_seek_args(two_stage):
        if is_mpegts:
            return ['-copyts', '-i', str(media)]
        if two_stage:
            coarse = max(0.0, start - 5.0)
            fine = start - coarse
            return (['-ss', f'{coarse:.3f}'] if coarse > 0 else []) + ['-i', str(media)] + (
                ['-ss', f'{fine:.3f}'] if fine > 0 else []
            )
        return ['-i', str(media)] + (['-ss', f'{start:.3f}'] if start > 0 else [])

    # Stage inside a sibling temp file so failures or concurrent writers never unlink an existing target.
    # Avoid unindexed pre-input -ss on MPEG-TS (which skips P/B frames past long GOPs and can drop video).
    staged = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=output.parent, prefix='.slice-', suffix=ext, delete=False
        ) as handle:
            staged = Path(handle.name)

        attempts = [False] if is_mpegts else [True, False]
        data = None
        v_stream = None
        a_stream = None
        actual_dur = float('nan')
        size = 0

        for idx, two_stage in enumerate(attempts):
            staged.unlink(missing_ok=True)
            seek_args = build_seek_args(two_stage)
            cmd = ['ffmpeg', '-nostdin', '-hide_banner', '-v', 'error',
                   *MEDIA_INPUT_OPTIONS, *seek_args, *cmd_tail, '-n', str(staged)]
            run_media(cmd, timeout=timeout, check=True)
            size = staged.stat().st_size if staged.is_file() else 0
            if size <= 0 or size > max_bytes:
                raise ValueError(f'Sliced file ({size} bytes) exceeds budget ({max_bytes} bytes)')
            data = probe_media(staged, timeout=20)
            streams = data.get('streams', [])
            v_stream = next((s for s in streams if s.get('codec_type') == 'video'), None)
            a_stream = next((s for s in streams if s.get('codec_type') == 'audio'), None)
            primary_stream = a_stream if audio_only else v_stream
            if primary_stream is None:
                if idx + 1 < len(attempts):
                    continue
                missing = 'audio' if audio_only else 'video'
                raise ValueError(f'Sliced {missing} packet contains no {missing} stream')
            actual_dur = _stream_duration(primary_stream, data.get('format', {}))
            floor_tol = _duration_floor_tolerance(primary_stream, audio_only, fps)
            min_required = max(min(0.05, duration * 0.5), duration - floor_tol)
            if not math.isfinite(actual_dur) or actual_dur < min_required:
                if idx + 1 < len(attempts):
                    continue
                raise ValueError(
                    f'Sliced media duration ({actual_dur:.3f}s) does not cover requested duration ({duration:.3f}s)'
                )
            break

        digest = hashlib.sha256()
        with staged.open('rb') as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b''):
                digest.update(chunk)
        after = media.stat()
        unchanged = (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns)
        if not unchanged:
            raise ValueError('Source changed during slicing')
        commit_staged_exclusive(staged, output)
    finally:
        if staged and staged.exists():
            staged.unlink(missing_ok=True)

    return {
        'status': 'sliced_packet_ready',
        'mode': 'audio_only' if audio_only else 'native_video',
        'source': str(media),
        'output': str(output),
        'bytes': size,
        'sha256': digest.hexdigest(),
        'requested_start_seconds': start,
        'requested_end_seconds': round(start + duration, 6),
        'source_origin_seconds': source_origin + start,
        'source_origin_basis': 'requested_start_plus_origin',
        'requested_duration_seconds': duration,
        'actual_duration_seconds': round(actual_dur, 3),
        'video': {'width': v_stream['width'], 'height': v_stream['height'], 'codec': v_stream['codec_name']} if v_stream else None,
        'audio_present': bool(a_stream),
        'source_size_mtime_unchanged': unchanged,
        'timestamp_mapping': f'source_seconds = {source_origin + start} + clip_seconds',
        'timing_note': ('Accurate decoded trimming aligns output to the requested start; '
                        'MPEG-TS avoids unindexed pre-input seeking so long GOPs retain video. '
                        'The first video frame follows source frame and output frame-rate granularity.'),
    }


def _check_manifest_coverage(manifest_data, packets):
    """If duration_seconds is present, verify packets + skipped_spans cover [0, duration] contiguously."""
    duration = manifest_data.get('duration_seconds')
    if not isinstance(duration, (int, float)) or not math.isfinite(duration) or duration <= 0:
        return
    spans = []
    for item in [*packets, *manifest_data.get('skipped_spans', [])]:
        s = float(item['start'])
        e = float(item['end']) if 'end' in item else s + float(item['duration'])
        if e > s:
            spans.append((s, e))
    spans.sort()
    cursor = 0.0
    for s, e in spans:
        if s > cursor + 0.05:
            raise ValueError(f'Manifest is non-contiguous: unaccounted gap between {cursor:.3f}s and {s:.3f}s')
        cursor = max(cursor, e)
    if duration - cursor > 0.05:
        raise ValueError(f'Manifest is non-contiguous: unaccounted tail after {cursor:.3f}s (duration {duration:.3f}s)')


def slice_batch(media, manifest, output_dir, *, workers=4, overlap=0.0,
                receipt=None, audio_only=False, force_video=False,
                audio_ext=DEFAULT_BATCH_AUDIO_EXT, with_keyframes=False, max_frames=12,
                min_gap=3.0, settle_seconds=0.5, **encoding):
    if workers < 1 or not math.isfinite(overlap) or overlap < 0:
        raise ValueError('Workers must be positive and overlap must be finite and nonnegative')
    if audio_only and force_video:
        raise ValueError('Use either --audio-only or --force-video, not both')
    audio_ext = audio_ext.lower()
    if not audio_ext.startswith('.'):
        audio_ext = '.' + audio_ext
    if audio_ext not in AUDIO_EXTENSIONS:
        raise ValueError(f'Unsupported --audio-ext {audio_ext}; choose from {sorted(AUDIO_EXTENSIONS)}')

    manifest_data = json.loads(Path(manifest).read_text(encoding='utf-8-sig'))
    packets = manifest_data['packets']
    if not isinstance(packets, list) or not packets:
        raise ValueError('Manifest packets must be a non-empty array')
    _check_manifest_coverage(manifest_data, packets)

    probe = probe_media(Path(media).resolve(), timeout=20)
    fmt = probe.get('format', {})
    streams = probe.get('streams', [])
    v_stream = next((s for s in streams if s.get('codec_type') == 'video'), None)
    a_stream = next((s for s in streams if s.get('codec_type') == 'audio'), None)
    has_audio = a_stream is not None
    has_video = v_stream is not None
    audio_start, audio_end = stream_time_bounds(a_stream, fmt)
    video_start, video_end = stream_time_bounds(v_stream, fmt)
    if audio_only and not has_audio:
        raise ValueError('Cannot run --audio-only on a source without an audio stream')
    if force_video and not has_video:
        raise ValueError('Cannot run --force-video on a source without a video stream')

    manifest_scenes = manifest_data.get('scene_changes')
    use_manifest_scenes = isinstance(manifest_scenes, list) and manifest_data.get('scene_scanned', True)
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
        mode = packet.get('mode')
        if previous_bounds is not None:
            previous_start, previous_end = previous_bounds
            if start < previous_start:
                raise ValueError('Manifest packets must be sorted by start')
            if start <= previous_end + 1e-6:
                left = min(start, max(previous_left, previous_end - overlap))
                # Never let overlap pull left back before the active stream's start when the
                # packet itself starts on or after that stream's start (respecting CLI mode overrides first).
                if force_video or (not audio_only and mode == 'native_video'):
                    if video_start is not None and start >= video_start - 0.15:
                        left = max(left, min(start, video_start))
                elif audio_only or mode == 'audio_plus_keyframes':
                    if audio_start is not None and start >= audio_start - 0.15:
                        left = max(left, min(start, audio_start))
        duration = round(end - left, 6)
        if not 0 < duration <= 600:
            raise ValueError(f'Packet {index} duration with overlap must be within 600 seconds')
        min_req = max(min(0.05, duration * 0.5), duration - 0.25)
        audio_covers_packet = (
            has_audio
            and audio_start is not None
            and audio_end is not None
            and audio_start <= left + 0.25
            and (audio_end - left) >= min_req
            and audio_end > left
        )
        video_covers_packet = (
            has_video
            and video_start is not None
            and video_end is not None
            and video_start <= left + 0.25
            and (video_end - left) >= min_req
            and video_end > left
        )
        if audio_only:
            packet_audio_only = True
        elif force_video:
            packet_audio_only = False
        elif mode == 'audio_plus_keyframes' and audio_covers_packet:
            packet_audio_only = True
        elif not video_covers_packet and audio_covers_packet:
            packet_audio_only = True
        else:
            packet_audio_only = False
        extension = audio_ext if packet_audio_only else '.mp4'
        target = output_dir / f'packet-{index:03d}{extension}'
        if target.exists():
            raise FileExistsError(f'Existing packet is protected: {target}')
        if receipt and target.resolve() == Path(receipt).resolve():
            raise ValueError('Receipt must not overwrite a batch packet')
        kf_dir = output_dir / f'packet-{index:03d}-frames'
        kf_start = None
        kf_end = None
        if has_video and video_start is not None and video_end is not None:
            cand_start = max(left, video_start)
            cand_end = min(end, video_end)
            if cand_end - cand_start >= 0.1:
                kf_start = round(cand_start, 6)
                kf_end = round(cand_end, 6)
        extract_kf = bool(with_keyframes and packet_audio_only and kf_start is not None and kf_end is not None)
        if extract_kf and kf_dir.exists():
            raise FileExistsError(f'Existing keyframe folder is protected: {kf_dir}')
        jobs.append((index, target, left, duration, mode, packet_audio_only, extract_kf, kf_dir, kf_start, kf_end))
        previous_bounds = start, end
        previous_left = left

    def run(job):
        index, target, start, duration, mode, packet_audio_only, extract_kf, kf_dir, kf_start, kf_end = job
        staged = Path(staging) / target.name
        try:
            result = slice_media(media, staged, start, duration, audio_only=packet_audio_only, **encoding)
            commit_staged_exclusive(staged, target)
            result['output'] = str(target)
            if extract_kf:
                origin = float(encoding.get('source_origin', 0.0))
                if use_manifest_scenes:
                    packet_scenes = [float(t) for t in manifest_scenes if kf_start <= float(t) < kf_end]
                    kf = capture_frames(
                        media, kf_dir, None,
                        f'Middle-tier settled keyframes for packet {index:03d}',
                        source_origin=origin,
                        scene_times=packet_scenes, start=kf_start, end=kf_end,
                        max_frames=max_frames, min_gap=min_gap,
                        settle_seconds=settle_seconds,
                    )
                else:
                    kf = capture_frames(
                        media, kf_dir, None,
                        f'Middle-tier settled keyframes for packet {index:03d}',
                        source_origin=origin,
                        scene_threshold=0.30, start=kf_start, end=kf_end,
                        max_frames=max_frames, min_gap=min_gap,
                        settle_seconds=settle_seconds,
                    )
                result['keyframes'] = {
                    'status': kf['status'],
                    'dir': str(kf_dir),
                    'frame_count': len(kf['frames']),
                    'truncated': kf.get('truncated', False),
                    'scanned_until_seconds': kf.get('scanned_until_seconds'),
                    'omitted_candidates': kf.get('omitted_candidates', []),
                    'slide_timeline': kf.get('slide_timeline', []),
                }
                if kf['status'] != 'captured_candidates_not_reviewed':
                    result['status'] = 'blocked'
                    result['reason'] = kf.get('error', 'Keyframe extraction failed')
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
    parser.add_argument('--audio-ext', default=DEFAULT_BATCH_AUDIO_EXT, choices=sorted(AUDIO_EXTENSIONS),
                        help='Audio extension for batch audio_plus_keyframes / --audio-only packets (default .m4a; ~5x smaller than .wav)')
    parser.add_argument('--with-keyframes', action='store_true',
                        help='For batch audio_plus_keyframes packets, also extract settled keyframes + slide timeline reusing manifest scene_changes')
    parser.add_argument('--max-frames', type=int, default=12, help='Keyframe cap per middle-tier packet (with --with-keyframes)')
    parser.add_argument('--min-gap', type=float, default=3.0, help='Minimum seconds between keyframes (with --with-keyframes)')
    parser.add_argument('--settle-seconds', type=float, default=0.5, help='Settle delay after scene cuts (with --with-keyframes)')
    parser.add_argument('--fps', type=float, default=None, help='Optional output FPS (e.g., 2 for low-motion slide packets)')
    parser.add_argument('--mono', action='store_true', help='Downmix audio to mono (smaller speech packets)')
    parser.add_argument('--audio-only', action='store_true')
    parser.add_argument('--force-video', action='store_true',
                        help='Encode all batch packets as MP4 video even when manifest recommends audio_plus_keyframes')
    parser.add_argument('--max-bytes', type=int, default=DEFAULT_PACKET_MAX_BYTES,
                        help=f'Maximum output packet size in bytes (default {DEFAULT_PACKET_MAX_BYTES})')
    parser.add_argument('--source-origin', type=float, default=0.0)
    parser.add_argument('--receipt', type=Path, default=None)
    args = parser.parse_args()
    single_values = (args.start, args.duration, args.output)
    if args.batch_manifest:
        if not args.output_dir or any(value is not None for value in single_values):
            parser.error('Use --batch-manifest with --output-dir instead of --start, --duration, and --output')
    elif args.output_dir or args.overlap or args.with_keyframes or any(value is None for value in single_values):
        parser.error('Use --start, --duration, and --output for a single slice')
    encoding = dict(height=args.height, crf=args.crf, audio_bitrate=args.audio_bitrate,
                    audio_only=args.audio_only, max_bytes=args.max_bytes, source_origin=args.source_origin,
                    fps=args.fps, mono=args.mono)
    try:
        protected = [args.media, args.batch_manifest or args.output]
        if args.receipt and any(protects_alias(args.receipt, path) for path in protected):
            raise ValueError('Receipt must not overwrite an input or output')
        if args.batch_manifest:
            result = slice_batch(
                args.media, args.batch_manifest, args.output_dir, workers=args.workers,
                overlap=args.overlap, receipt=args.receipt, force_video=args.force_video,
                audio_ext=args.audio_ext, with_keyframes=args.with_keyframes,
                max_frames=args.max_frames, min_gap=args.min_gap,
                settle_seconds=args.settle_seconds, **encoding,
            )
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
