"""Map silence, visual motion/freezes, scene changes, and full-coverage packets in read-only local media."""

import argparse
import math
from pathlib import Path
import re
import subprocess
import sys

from clean_vtt import caption_intervals
from media_common import (
    MEDIA_INPUT_OPTIONS,
    container_duration_seconds,
    probe_media,
    protects_alias,
    run_media,
    safe_float,
    stream_time_bounds,
    write_json_exclusive,
)


def interval(start, end):
    return {'start': round(start, 6), 'end': round(end, 6), 'duration': round(end - start, 6)}


def silence_intervals(media, duration, silence_db, min_silence, *,
                      audio_start=0.0, audio_end=None, fmt_start=0.0, timeout=180):
    ceiling = duration if audio_end is None else min(duration, audio_end)
    # Use -copyts and subtract format.start_time so timestamps sit on the unified [0, duration]
    # container clock across MP4, MKV/WebM, positive-start containers, AND delayed-audio MPEG-TS
    # (where mapping only 0:a:0 without -copyts resets PTS to the audio stream's own start).
    result = run_media(
        ['ffmpeg', '-nostdin', '-hide_banner', '-v', 'info', '-nostats', '-xerror',
         *MEDIA_INPUT_OPTIONS, '-copyts', '-i', str(media), '-map', '0:a:0', '-vn', '-sn',
         '-af', f'silencedetect=noise={silence_db}dB:d={min_silence:.9f}', '-f', 'null', '-'],
        timeout=timeout,
        check=True,
    )
    breaks = []
    start = None
    for edge, value in re.findall(r'\bsilence_(start|end):\s+([-+\d.eE]+)', result.stderr):
        second = min(ceiling, max(audio_start, float(value) - fmt_start))
        if edge == 'start':
            start = second
        elif start is not None:
            if second > start:
                breaks.append(interval(start, second))
            start = None
    if start is not None and start < ceiling:
        breaks.append(interval(start, ceiling))
    return breaks


def subtract_intervals(spans, cutouts, *, min_duration=0.0):
    """Subtract merged cutouts from spans; filter cut fragments by min_duration while preserving untouched spans."""
    merged_cutouts = merge_intervals(cutouts)
    if not merged_cutouts:
        return merge_intervals(spans)
    residuals = []
    for span in merge_intervals(spans):
        cursor = span['start']
        end = span['end']
        was_cut = False
        fragments = []
        for cut in merged_cutouts:
            if cut['end'] <= cursor:
                continue
            if cut['start'] >= end:
                break
            was_cut = True
            if cut['start'] > cursor:
                fragments.append(interval(cursor, cut['start']))
            cursor = max(cursor, cut['end'])
        if not was_cut:
            residuals.append(span)
            continue
        if cursor < end:
            fragments.append(interval(cursor, end))
        residuals.extend(frag for frag in fragments if frag['duration'] >= min_duration)
    return residuals


def complement_intervals(spans, end_limit, *, start_limit=0.0, min_duration=0.0):
    cursor = start_limit
    for span in merge_intervals(spans):
        left = max(start_limit, span['start'])
        right = min(end_limit, span['end'])
        if right <= left:
            continue
        if left > cursor and (left - cursor >= min_duration):
            yield interval(cursor, left)
        cursor = max(cursor, right)
    if cursor < end_limit and (end_limit - cursor >= min_duration):
        yield interval(cursor, end_limit)


def active_intervals(breaks, duration):
    yield from complement_intervals(breaks, duration)


def high_activity_windows(changes, limit):
    """Use runs of at least three sampled changes, no more than four seconds apart."""
    cluster = []
    for second in [*changes, math.inf]:
        if cluster and second - cluster[-1] > 4:
            if len(cluster) >= 3:
                yield {
                    **interval(max(0.0, cluster[0] - 1.0), min(limit, cluster[-1] + 1.0)),
                    'scene_change_count': len(cluster),
                }
            cluster = []
        cluster.append(second)


def merge_intervals(spans):
    ordered = sorted((s['start'], s['end']) for s in spans if s['end'] > s['start'])
    merged = []
    for start, end in ordered:
        # Strict adjacency (no 1e-6 bridging) so real manifest-precision gaps are never silently merged away.
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return [interval(start, end) for start, end in merged]


def _clip_intervals(spans, start_limit, end_limit):
    clipped = []
    for s in spans:
        left = max(start_limit, s['start'])
        right = min(end_limit, s['end'])
        if right > left:
            clipped.append(interval(left, right))
    return merge_intervals(clipped)


def _silent_scene_windows(silent_breaks, changes, limit):
    """Preserve isolated visual transitions (1-2 slide changes) occurring inside silent stretches."""
    preserved = []
    for pause in silent_breaks:
        hits = [c for c in changes if pause['start'] <= c < pause['end']]
        if not hits:
            continue
        for hit in hits:
            left = max(pause['start'], hit - 1.0)
            right = min(pause['end'], hit + 3.0, limit)
            if right > left:
                preserved.append(interval(left, right))
    return merge_intervals(preserved)


def recommend_packets(active, native_windows, packet_duration, overlap, *,
                      has_audio=True, has_video=True, duration=0.0,
                      audio_bounds=None, video_bounds=None):
    default_mode = 'audio_plus_keyframes' if has_audio else 'native_video'
    native_mode = 'native_video' if has_video else 'audio_plus_keyframes'

    merged_native = merge_intervals(native_windows) if has_video else []
    if has_video and video_bounds is not None:
        v_start, v_end = video_bounds
        merged_native = _clip_intervals(merged_native, v_start, v_end)

    covered = merge_intervals([*active, *merged_native])

    # Never emit zero packets for a valid non-empty recording (e.g. silent static-slide video).
    if not covered and duration > 0:
        covered = [interval(0.0, duration)]
        if has_video:
            v_start, v_end = video_bounds if video_bounds is not None else (0.0, duration)
            if v_end > v_start:
                merged_native = [interval(v_start, v_end)]

    def mode_for_span(b_start, b_end, desired):
        # Align edge tolerance with the 0.25s band-split threshold and slice_clip.py's duration floor
        # (checking total two-sided uncovered margin so <=0.25s mux rounding never flips an entire band).
        if desired == 'audio_plus_keyframes' and audio_bounds is not None:
            a_start, a_end = audio_bounds
            a_uncovered = max(0.0, a_start - b_start) + max(0.0, b_end - a_end)
            if a_uncovered > 0.25:
                if has_video and video_bounds is not None:
                    v_uncovered = max(0.0, video_bounds[0] - b_start) + max(0.0, b_end - video_bounds[1])
                    if v_uncovered <= 0.25:
                        return 'native_video'
        if desired == 'native_video' and video_bounds is not None:
            v_start, v_end = video_bounds
            v_uncovered = max(0.0, v_start - b_start) + max(0.0, b_end - v_end)
            if v_uncovered > 0.25:
                if has_audio and audio_bounds is not None:
                    a_uncovered = max(0.0, audio_bounds[0] - b_start) + max(0.0, b_end - audio_bounds[1])
                    if a_uncovered <= 0.25:
                        return 'audio_plus_keyframes'
        return desired

    # Split points where stream availability changes (e.g. audio starts late or video ends early).
    stream_cuts = set()
    for bounds in (audio_bounds, video_bounds):
        if bounds is not None:
            stream_cuts.add(bounds[0])
            stream_cuts.add(bounds[1])

    emitted = []
    for segment in covered:
        start, end = segment['start'], segment['end']
        raw_bands = []
        for window in merged_native:
            left, right = max(start, window['start']), min(end, window['end'])
            if left < right:
                if left > start:
                    raw_bands.append((start, left, default_mode))
                raw_bands.append((left, right, native_mode))
                start = right
        if start < end:
            raw_bands.append((start, end, default_mode))

        # Subdivide bands at meaningful stream availability edges (>=0.25s from band edges,
        # avoiding un-sliceable sub-frame mux rounding stubs at EOF).
        split_bands = []
        for b_start, b_end, b_mode in raw_bands:
            cuts = sorted(c for c in stream_cuts if b_start + 0.25 < c < b_end - 0.25)
            pts = [b_start, *cuts, b_end]
            for left, right in zip(pts, pts[1:]):
                split_bands.append((left, right, mode_for_span(left, right, b_mode)))

        coalesced = []
        for b_start, b_end, b_mode in split_bands:
            if coalesced and coalesced[-1][2] == b_mode:
                coalesced[-1] = (coalesced[-1][0], b_end, b_mode)
            else:
                coalesced.append((b_start, b_end, b_mode))

        cursor = segment['start']
        for b_start, boundary, mode in coalesced:
            # Clamp overlap so a packet never crosses back into a region where its mode's stream is absent.
            mode_floor = segment['start']
            if mode == 'audio_plus_keyframes' and audio_bounds is not None:
                mode_floor = max(mode_floor, audio_bounds[0])
            elif mode == 'native_video' and video_bounds is not None:
                mode_floor = max(mode_floor, video_bounds[0])

            while cursor < boundary - 1e-6:
                raw_left = max(mode_floor, round(cursor - overlap, 6))
                if emitted and raw_left <= emitted[-1]['start'] + 1e-6 and boundary <= emitted[-1]['end'] + 1e-6:
                    cursor = boundary
                    break
                if emitted and raw_left <= emitted[-1]['start'] + 1e-6 and cursor > emitted[-1]['start']:
                    prev_dur = emitted[-1]['end'] - emitted[-1]['start']
                    raw_left = round(max(mode_floor, emitted[-1]['start'] + min(0.5, prev_dur * 0.5),
                                         cursor - min(overlap, prev_dur * 0.5)), 6)
                right = min(boundary, round(raw_left + packet_duration, 6))
                if right <= cursor + 1e-6:
                    right = min(boundary, round(cursor + packet_duration, 6))
                packet = {**interval(raw_left, right), 'mode': mode}
                emitted.append(packet)
                cursor = right

    return emitted


def analyze_video_activity(media, video_start, video_end, *, scene_threshold=0.30,
                           freeze_noise=0.002, freeze_duration=2.0, timeout=180):
    """Detect 1 fps scene cuts, native-FPS closing-tail cuts, and 2 fps freezes in ONE decode pass."""
    if not math.isfinite(scene_threshold) or not 0 <= scene_threshold <= 1:
        raise ValueError('Scene threshold must be between 0 and 1')
    span = video_end - video_start
    last_tick = video_start + math.floor(max(0.0, span - 1e-6))
    need_tail = (video_end - last_tick) > 0.05
    if need_tail:
        # Include a 0.25s predecessor before last_tick on the stream-local clock so a cut at/after
        # last_tick has a prior frame, while emitting only hits >= last_tick_local (no pre-tick dupes).
        last_tick_local = max(0.0, last_tick - video_start)
        tail_local = max(0.0, last_tick_local - 0.25)
        filter_graph = (
            f"[0:v:0]setpts=PTS-STARTPTS,split=3[s][f][t];"
            f"[s]fps=1:round=up,scale=min(320\\,iw):-2,select='gt(scene,{scene_threshold})',settb=AVTB,showinfo,nullsink;"
            f"[t]trim=start={tail_local:.6f},scale=min(320\\,iw):-2,select='gt(scene,{scene_threshold})*gte(t,{last_tick_local - 1e-6:.6f})',settb=AVTB,showinfo,nullsink;"
            f"[f]fps=2,scale=min(320\\,iw):-2,freezedetect=n={freeze_noise}:d={freeze_duration}[out]"
        )
    else:
        filter_graph = (
            f"[0:v:0]setpts=PTS-STARTPTS,split[s][f];"
            f"[s]fps=1:round=up,scale=min(320\\,iw):-2,select='gt(scene,{scene_threshold})',settb=AVTB,showinfo,nullsink;"
            f"[f]fps=2,scale=min(320\\,iw):-2,freezedetect=n={freeze_noise}:d={freeze_duration}[out]"
        )
    result = run_media(
        ['ffmpeg', '-nostdin', '-hide_banner', '-v', 'info', '-nostats', '-xerror',
         *MEDIA_INPUT_OPTIONS, '-i', str(media), '-an', '-sn',
         '-filter_complex', filter_graph, '-map', '[out]', '-f', 'null', '-'],
        timeout=timeout,
        check=True,
    )
    raw_scenes = sorted({
        round(video_start + int(match) / 1_000_000, 6)
        for match in re.findall(r'showinfo[^\r\n]*\bpts:\s*(-?\d+)', result.stderr)
    })
    changes = []
    for sec in raw_scenes:
        if not (video_start <= sec < video_end):
            continue
        # Coalesce duplicate hits from the overlapping [s] and [t] branches near last_tick.
        if changes and sec - changes[-1] <= 0.15:
            continue
        changes.append(sec)

    frozen = []
    start = None
    for edge, value in re.findall(r'\bfreeze_(start|end):\s+([-+\d.eE]+)', result.stderr):
        second = min(video_end, max(video_start, video_start + float(value)))
        if edge == 'start':
            start = second
        elif start is not None:
            if second > start:
                frozen.append(interval(start, second))
            start = None
    if start is not None and start < video_end:
        frozen.append(interval(start, video_end))
    return changes, frozen


def map_timeline(media, *, silence_db=-48, min_silence=15, scene_threshold=.30,
                 packet_duration=480, overlap=10, skip_scene=False,
                 freeze_noise=0.002, freeze_duration=2.0, timeout=None,
                 captions=None, captions_origin=0.0):
    media = Path(media).resolve()
    if not math.isfinite(silence_db) or not math.isfinite(min_silence) or min_silence <= 0:
        raise ValueError('Silence threshold must be finite and minimum silence must be positive')
    packet_duration, overlap = round(packet_duration, 6), round(overlap, 6)
    if not 0 <= overlap < packet_duration <= 600:
        raise ValueError('Use 0 <= overlap < packet duration <= 600 seconds')
    before = media.stat()
    data = probe_media(media, timeout=20)
    fmt = data.get('format', {})
    streams = data.get('streams', [])
    fmt_start = safe_float(fmt.get('start_time'), 0.0)
    duration = container_duration_seconds(fmt, streams)
    if duration is None or not math.isfinite(duration) or duration <= 0:
        raise ValueError('Expected a positive, finite media duration')

    v_stream = next((s for s in streams if s.get('codec_type') == 'video'), None)
    a_stream = next((s for s in streams if s.get('codec_type') == 'audio'), None)
    has_audio = a_stream is not None
    has_video = v_stream is not None
    if not (has_audio or has_video):
        raise ValueError('Media must contain audio or video')

    audio_start, audio_end = stream_time_bounds(a_stream, fmt)
    video_start, video_end = stream_time_bounds(v_stream, fmt)
    audio_bounds = (audio_start, audio_end) if (has_audio and audio_end is not None) else None
    video_bounds = (video_start, video_end) if (has_video and video_end is not None) else None

    effective_timeout = max(180, int(math.ceil(duration * 0.35))) if timeout is None else timeout
    if effective_timeout <= 0:
        raise ValueError('timeout must be positive')

    silent = []
    if has_audio:
        silent = silence_intervals(
            media, duration, silence_db, min_silence,
            audio_start=audio_start or 0.0, audio_end=audio_end,
            fmt_start=fmt_start, timeout=effective_timeout,
        )
        # Snap sub-frame codec boundary jitter (<=35ms — 1 AAC/Opus frame or MPEG-TS µs rounding)
        # to [audio_start, audio_end] BEFORE merging audio-absent regions, without ever swallowing
        # genuine short audio (e.g. a 100ms terminal tone inside [audio_start, audio_end]).
        a_start_val = audio_start or 0.0
        a_end_val = audio_end if audio_end is not None else duration
        if silent and 0 < silent[0]['start'] - a_start_val <= 0.035:
            silent[0] = interval(a_start_val, silent[0]['end'])
        if silent and 0 < a_end_val - silent[-1]['end'] <= 0.035:
            silent[-1] = interval(silent[-1]['start'], a_end_val)

        # Regions outside the audio stream's own span contain zero audio samples.
        if audio_start is not None and audio_start > 0.25:
            silent = merge_intervals([interval(0.0, audio_start), *silent])
        elif silent and audio_start is not None and 0 < audio_start <= 0.25 and silent[0]['start'] <= audio_start + 1e-6:
            silent[0] = interval(0.0, silent[0]['end'])
        if audio_end is not None and audio_end < duration - 0.25:
            silent = merge_intervals([*silent, interval(audio_end, duration)])
        elif silent and audio_end is not None and 0 < duration - audio_end <= 0.25 and silent[-1]['end'] >= audio_end - 1e-6:
            silent[-1] = interval(silent[-1]['start'], duration)
    if captions is not None:
        cap_spans = [
            interval(max(0.0, s), min(duration, e))
            for s, e in caption_intervals(Path(captions), source_origin=captions_origin)
            if min(duration, e) > max(0.0, s)
        ]
        if cap_spans:
            # Subtract captioned speech from silent breaks and drop fragments shorter than min_silence
            # so natural 1-3s inter-cue pauses never shatter a quiet Q&A into micro-packets.
            silent = subtract_intervals(silent, cap_spans, min_duration=min_silence)
    active = list(active_intervals(silent, duration))

    changes = []
    frozen = []
    motion_windows = []
    v_start = video_start or 0.0
    v_end = video_end if video_end is not None else duration
    if not skip_scene and has_video and v_end > v_start:
        changes, frozen = analyze_video_activity(
            media, v_start, v_end,
            scene_threshold=scene_threshold,
            freeze_noise=freeze_noise,
            freeze_duration=freeze_duration,
            timeout=effective_timeout,
        )
        # Clamp motion_windows strictly to [v_start, v_end] so an audio-only tail past video_end
        # is never misclassified as video motion!
        motion_windows = list(complement_intervals(frozen, v_end, start_limit=v_start, min_duration=3.5))

    windows = list(high_activity_windows(changes, v_end)) if has_video else []
    silent_scenes = _silent_scene_windows(silent, changes, v_end) if (not skip_scene and has_video) else []

    # Preserve video spans where audio is absent (before late-starting audio or after early-ending audio).
    audio_gap_video = []
    if has_video and has_audio and audio_bounds is not None and v_end > v_start:
        a_start, a_end = audio_bounds
        if a_start > v_start + 0.25:
            audio_gap_video.append(interval(v_start, min(v_end, a_start)))
        if v_end > a_end + 0.25:
            audio_gap_video.append(interval(max(v_start, a_end), v_end))

    if has_video and not active and (changes or motion_windows):
        native_windows = [interval(v_start, v_end)]
    else:
        native_windows = _clip_intervals([*windows, *motion_windows, *silent_scenes, *audio_gap_video], v_start, v_end)

    packets = recommend_packets(
        active, native_windows, packet_duration, overlap,
        has_audio=has_audio, has_video=has_video, duration=duration,
        audio_bounds=audio_bounds, video_bounds=video_bounds,
    )

    # Account for EVERY gap at exact manifest precision (strict > 0, never dropping even 1e-6 gaps).
    covered_union = merge_intervals(packets)
    if not has_video:
        skip_reason = 'silence_no_video'
    elif skip_scene:
        skip_reason = 'silence_visuals_not_scanned'
    else:
        skip_reason = 'silence_and_frozen_visuals'
    skipped_spans = [
        {**span, 'reason': skip_reason}
        for span in complement_intervals(covered_union, duration, start_limit=0.0, min_duration=1e-9)
    ]

    after = media.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError('Source changed during timeline mapping')
    return {
        'duration_seconds': duration,
        'streams': {
            'has_video': has_video,
            'has_audio': has_audio,
            'video_start_seconds': video_start,
            'video_end_seconds': video_end,
            'video_duration_seconds': round(video_end - (video_start or 0.0), 6) if video_end is not None else None,
            'audio_start_seconds': audio_start,
            'audio_end_seconds': audio_end,
            'audio_duration_seconds': round(audio_end - (audio_start or 0.0), 6) if audio_end is not None else None,
        },
        'scene_scanned': bool(not skip_scene and has_video),
        'captions_applied': bool(captions is not None),
        'silent_breaks': silent,
        'active_segments': active,
        'scene_changes': changes,
        'high_activity_windows': windows,
        'motion_windows': motion_windows,
        'skipped_spans': skipped_spans,
        'packets': packets,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('media', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--silence-db', type=float, default=-48,
                        help='Silence detection floor in dB (default -48 preserves quiet off-mic Q&A)')
    parser.add_argument('--min-silence', type=float, default=15)
    parser.add_argument('--scene-threshold', type=float, default=.30)
    parser.add_argument('--packet-duration', type=float, default=480)
    parser.add_argument('--overlap', type=float, default=10)
    parser.add_argument('--freeze-noise', type=float, default=0.002)
    parser.add_argument('--freeze-duration', type=float, default=2.0)
    parser.add_argument('--captions', type=Path, default=None,
                        help='Optional VTT/JSON3 captions file; captioned spans are never marked silent/skipped')
    parser.add_argument('--captions-origin', type=float, default=0.0,
                        help='Offset in seconds added to --captions timestamps')
    parser.add_argument('--timeout', type=int, default=None,
                        help='Per-pass FFmpeg timeout in seconds (defaults to max(180, duration * 0.35))')
    parser.add_argument('--skip-scene', action='store_true')
    args = parser.parse_args()
    try:
        if protects_alias(args.media, args.output):
            raise ValueError('Manifest must not overwrite source')
        if args.output.exists():
            raise FileExistsError(f'Choose a new output file; existing manifest is protected: {args.output}')
        result = map_timeline(
            args.media, silence_db=args.silence_db, min_silence=args.min_silence,
            scene_threshold=args.scene_threshold, packet_duration=args.packet_duration,
            overlap=args.overlap, skip_scene=args.skip_scene,
            freeze_noise=args.freeze_noise, freeze_duration=args.freeze_duration,
            timeout=args.timeout, captions=args.captions, captions_origin=args.captions_origin,
        )
        write_json_exclusive(args.output, result)
        return 0
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f'{type(exc).__name__}: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
