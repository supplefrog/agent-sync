"""Capture a bounded batch of review candidates from read-only local media.

Requires ffmpeg and ffprobe on PATH (Pillow optional for perceptual slide dedup).
Requested timestamps are approximate seek positions, NOT exact PTS or proof
that every demonstrated visual state was semantically reviewed.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys

try:
    from PIL import Image
except ImportError:  # pragma: no cover - Pillow is optional for capture_frames
    Image = None

from media_common import MEDIA_INPUT_OPTIONS, probe_media, run_media, safe_float, stream_time_bounds


def _probe_video_meta(media):
    """Return (video_end_seconds, is_mpegts, video_clock_offset, fmt_start) on the common container clock."""
    data = probe_media(media, timeout=20)
    video = next((s for s in data.get('streams', []) if s.get('codec_type') == 'video'), None)
    if not video:
        raise ValueError('No video stream found')
    fmt = data.get('format', {})
    fmt_name = str(fmt.get('format_name', '')).lower()
    fmt_start = safe_float(fmt.get('start_time'), 0.0)
    is_mpegts = 'mpegts' in fmt_name
    video_start, video_end = stream_time_bounds(video, fmt)
    if video_end is None or video_end <= 0:
        raise ValueError('Could not determine finite positive video duration')
    return video_end, is_mpegts, video_start or 0.0, fmt_start


def scene_seconds(media, threshold, *, start=0.0, end=None, sample_fps=None, timeout=120):
    """Return scene-change timestamps on the common local container clock."""
    if not math.isfinite(threshold) or not 0 <= threshold <= 1:
        raise ValueError('Scene threshold must be between 0 and 1')
    if not math.isfinite(start) or start < 0:
        raise ValueError('Scene start must be finite and nonnegative')
    if end is not None and (not math.isfinite(end) or end <= start):
        raise ValueError('Scene end must be finite and later than start')
    if sample_fps is not None and (not math.isfinite(sample_fps) or sample_fps <= 0):
        raise ValueError('sample_fps must be finite and positive')

    vid_duration, is_mpegts, video_clock_offset, _fmt_start = _probe_video_meta(media)
    scan_end = vid_duration if end is None else min(float(end), vid_duration)

    # Give the first in-range frame a predecessor so a cut at `start` can be detected.
    # On MPEG-TS (unindexed) or tracks starting >0.5s after container t=0, avoid pre-input -ss
    # and trim in the filtergraph; tolerate tiny <=0.5s B-frame/edit-list offsets so indexed MP4s stay fast.
    pre_start = max(video_clock_offset, start - 1.0)
    use_pre_seek = (not is_mpegts) and (video_clock_offset <= 0.5)
    coarse = max(0.0, pre_start - 5.0) if use_pre_seek else 0.0
    if use_pre_seek:
        fine = pre_start - coarse
    else:
        fine = max(0.0, pre_start - video_clock_offset)
    pre_input = ['-ss', f'{coarse:.6f}'] if coarse > 0 else []

    filters = []
    if not use_pre_seek:
        # Normalize stream's own start PTS (e.g. MPEG-TS -output_ts_offset 50) to 0 before trimming.
        filters.append('setpts=PTS-STARTPTS')
    if fine > 0 or end is not None:
        trim_parts = [f'start={fine:.6f}']
        if end is not None:
            span = max(0.1, end - pre_start + 1.0)
            trim_parts.append(f'duration={span:.6f}')
        filters.append('trim=' + ':'.join(trim_parts))
    filters.append('setpts=PTS-STARTPTS')
    if sample_fps:
        # Use round=up so output frame k samples exact t=k/fps (with k=0 anchored at t=0 rather than
        # overwritten by t≈0.5/fps under FFmpeg's default round=near), preserving brief opening slides.
        filters.append(f'fps={sample_fps}:round=up')
    filters.extend([r'scale=min(320\,iw):-2', f"select='gt(scene,{threshold})'", 'settb=AVTB', 'showinfo'])

    result = run_media(
        ['ffmpeg', '-nostdin', '-hide_banner', '-v', 'info', '-nostats', '-xerror',
         *MEDIA_INPUT_OPTIONS, *pre_input, '-i', str(media),
         '-map', '0:v:0', '-an', '-sn', '-vf', ','.join(filters), '-f', 'null', '-'],
        timeout=timeout,
        check=True,
    )
    timestamps = {
        round(pre_start + int(match) / 1_000_000, 6)
        for match in re.findall(r'showinfo[^\r\n]*\bpts:\s*(-?\d+)', result.stderr)
    }
    result_times = sorted(second for second in timestamps if second >= start and (end is None or second < end))

    # When downsampling (e.g. sample_fps=1.0), fps=N:round=up anchors k=0 at t=start but stops at the
    # last integer grid tick strictly before scan_end, leaving a blind tail up to <= 1/sample_fps before
    # scan_end (e.g. 4.08s red + 0.52s blue at 25fps). Scan only that tiny final tail at native FPS so
    # closing slides receive their exact onset timestamp across map_timeline, slice_batch, and capture_frames.
    if sample_fps and sample_fps > 0 and scan_end > max(start, video_clock_offset):
        step = 1.0 / sample_fps
        eff_origin = max(start, video_clock_offset)
        span = scan_end - eff_origin
        last_tick = eff_origin + math.floor(max(0.0, span - 1e-6) / step) * step
        if scan_end - last_tick > 0.05:
            tail_start = max(eff_origin, last_tick - min(0.25, step * 0.5))
            tail_hits = scene_seconds(
                media, threshold, start=tail_start, end=scan_end,
                sample_fps=None, timeout=min(timeout, 30),
            )
            merged = set(result_times)
            for hit in tail_hits:
                if hit >= last_tick - 1e-6 and all(abs(hit - existing) > 0.15 for existing in merged):
                    merged.add(hit)
            result_times = sorted(merged)
    return result_times


def _frame_signature(path):
    """Return a compact 16x16 RGB vector for color-aware perceptual dedup, or None without Pillow."""
    if Image is None:
        return None
    with Image.open(path) as im:
        thumb = im.convert('RGB').resize((16, 16))
        return list(thumb.tobytes())


def _is_perceptually_same(sig_a, sig_b, *, mad_threshold=3.0, max_diff_threshold=20):
    if sig_a is None or sig_b is None or len(sig_a) != len(sig_b):
        return False
    diffs = [abs(a - b) for a, b in zip(sig_a, sig_b)]
    mad = sum(diffs) / len(diffs)
    return mad < mad_threshold and max(diffs) < max_diff_threshold


def _extract_png(media, second, target, width, remaining_bytes, timeout, *, is_mpegts=False, fmt_start=0.0):
    """Extract a single frame safely (using container-clock -copyts trim on MPEG-TS)."""
    if is_mpegts:
        last_res = None
        last_cmd = None
        for vf_prefix in ('', 'tpad=stop_mode=clone:stop_duration=2,fps=10,'):
            target.unlink(missing_ok=True)
            last_cmd = [
                'ffmpeg', '-nostdin', '-hide_banner', '-v', 'error',
                *MEDIA_INPUT_OPTIONS, '-copyts', '-i', str(media),
                '-map', '0:v:0', '-an', '-sn', '-frames:v', '1',
                '-vf', f'{vf_prefix}trim=start={fmt_start + second:.6f},setpts=PTS-STARTPTS,scale=min({width}\\,iw):-2',
                '-fs', str(remaining_bytes), '-update', '1', '-n', str(target),
            ]
            last_res = run_media(last_cmd, timeout=timeout, check=False)
            if last_res.returncode == 0 and target.is_file() and target.stat().st_size > 0:
                break
        if last_res and last_res.returncode != 0 and (not target.is_file() or target.stat().st_size == 0):
            target.unlink(missing_ok=True)
            raise subprocess.CalledProcessError(last_res.returncode, last_cmd, last_res.stdout, last_res.stderr)
    else:
        def run_extract(two_stage):
            if two_stage:
                coarse = max(0.0, second - 3.0)
                fine = second - coarse
                pre_input = ['-ss', f'{coarse:.6f}'] if coarse > 0 else []
                post_input = ['-ss', f'{fine:.6f}'] if fine > 0 else []
            else:
                pre_input = []
                post_input = ['-ss', f'{second:.6f}'] if second > 0 else []
            run_media(
                ['ffmpeg', '-nostdin', '-hide_banner', '-v', 'error',
                 *MEDIA_INPUT_OPTIONS, *pre_input, '-i', str(media), *post_input,
                 '-map', '0:v:0', '-an', '-sn', '-frames:v', '1',
                 '-vf', f'scale=min({width}\\,iw):-2',
                 '-fs', str(remaining_bytes), '-update', '1', '-n', str(target)],
                timeout=timeout,
                check=True,
            )

        run_extract(two_stage=True)
        if not target.is_file() or target.stat().st_size == 0:
            target.unlink(missing_ok=True)
            run_extract(two_stage=False)
    if not target.is_file() or target.stat().st_size == 0:
        raise ValueError(f'No video frame decoded at {second:.3f}s')


def _collapse_change_bursts(raw_changes, min_gap):
    """Collapse bursts of rapid changes (<min_gap apart) to each burst's LAST (settled) timestamp.

    Returns (settled_states, omitted_candidates) where each settled state is
    (burst_start, settled_onset) and burst_start marks where the previous state ended.
    """
    if not raw_changes:
        return [], []
    if min_gap <= 0:
        return [(t, t) for t in raw_changes], []

    max_burst_span = max(min_gap * 3.0, 10.0)
    settled = []
    omitted = []
    burst = [raw_changes[0]]

    for t in raw_changes[1:]:
        if (t - burst[-1] < min_gap) and (t - burst[0] <= max_burst_span):
            burst.append(t)
        else:
            for skipped in burst[:-1]:
                omitted.append({'local_seconds': round(skipped, 6), 'reason': 'collapsed_transition_burst'})
            settled.append((burst[0], burst[-1]))
            burst = [t]

    for skipped in burst[:-1]:
        omitted.append({'local_seconds': round(skipped, 6), 'reason': 'collapsed_transition_burst'})
    settled.append((burst[0], burst[-1]))
    return settled, omitted


def capture(media, output, times, reason, source_origin=0, width=1920,
            max_bytes=50_000_000, timeout=120, *, scene_threshold=None,
            scene_times=None, start=0.0, end=None, max_frames=12, min_gap=3.0,
            settle_seconds=0.5, sample_fps=1.0, seed_start=True, exact_dedup=False):
    media, output = Path(media).resolve(), Path(output).resolve()
    scene_mode = scene_threshold is not None or scene_times is not None
    if not scene_mode and (not times or not 1 <= len(times) <= 12 or len(set(times)) != len(times)):
        raise ValueError('Use 1–12 distinct timestamps per reviewed batch')
    if any(not math.isfinite(t) or t < 0 for t in [*(times or ()), *(scene_times or ()), source_origin]):
        raise ValueError('Timestamps and source origin must be finite and nonnegative')
    if not math.isfinite(start) or start < 0:
        raise ValueError('Start must be finite and nonnegative')
    if end is not None and (not math.isfinite(end) or end <= start):
        raise ValueError('End must be finite and later than start')
    if scene_mode and (times is not None or max_frames < 1 or not math.isfinite(min_gap) or min_gap < 0):
        raise ValueError('Scene mode needs a positive frame limit and finite nonnegative gap')
    if not math.isfinite(settle_seconds) or settle_seconds < 0:
        raise ValueError('settle_seconds must be finite and nonnegative')
    if not 1 <= width <= 3840 or not 1 <= timeout <= 600 or not 1 <= max_bytes <= 100_000_000:
        raise ValueError('Capture bounds exceeded')
    if not reason.strip():
        raise ValueError('A teaching/review purpose is required')
    before = media.stat()
    # A fresh batch prevents stale receipts or unreviewed overwrite on failure.
    output.mkdir(parents=True, exist_ok=False)
    receipt = {
        'status': 'capture_incomplete',
        'media': str(media),
        'source_bytes': before.st_size,
        'source_mtime_ns': before.st_mtime_ns,
        'source_origin_seconds': source_origin,
        'reason': reason,
        'frames': [],
        'timing': 'Requested local seek plus supplied source origin; approximate, not exact decoded PTS.',
        'perceptually_reviewed': False,
        'semantic_coverage_verified': False,
    }
    used = 0
    try:
        vid_duration, is_mpegts, video_clock_offset, fmt_start = _probe_video_meta(media)
        if scene_mode:
            window_end = vid_duration if end is None else min(float(end), vid_duration)
            if not math.isfinite(window_end) or window_end <= start:
                raise ValueError('Scene window end must exceed start and lie within media duration')
            receipt['window_local_seconds'] = [round(start, 6), round(window_end, 6)]
            if scene_threshold is not None:
                receipt['scene_threshold'] = scene_threshold
            if scene_times is not None:
                raw_changes = sorted(t for t in scene_times if start <= t < window_end)
                receipt['scene_source'] = 'precomputed_manifest'
            else:
                effective_fps = sample_fps if (sample_fps and sample_fps > 0) else None
                raw_changes = scene_seconds(
                    media, scene_threshold, start=start, end=window_end,
                    sample_fps=effective_fps, timeout=timeout,
                )
                receipt['scene_source'] = 'ffmpeg_scenedetect'

            # Collapse rapid bursts (crossfades, quick slide flips) to their LAST settled state,
            # and keep the seeded opening state WITHOUT letting it suppress real cuts.
            settled_bursts, omitted_candidates = _collapse_change_bursts(raw_changes, min_gap)
            effective_start = max(start, video_clock_offset)
            states = []  # list of (state_start, state_end, is_opener)
            if seed_start and effective_start < window_end:
                first_boundary = settled_bursts[0][0] if settled_bursts else window_end
                # Preserve even brief opening slides (e.g., 3 frames at 25fps = 0.12s) rather than silently dropping them.
                if first_boundary > effective_start + 1e-3:
                    states.append((round(effective_start, 6), round(first_boundary, 6), True))
            for idx, (_burst_start, onset) in enumerate(settled_bursts):
                next_boundary = settled_bursts[idx + 1][0] if idx + 1 < len(settled_bursts) else window_end
                if next_boundary > onset:
                    states.append((round(onset, 6), round(next_boundary, 6), False))

            receipt['total_candidates'] = len(states)
            receipt['omitted_candidates'] = omitted_candidates
            receipt['truncated'] = False
            receipt['scanned_until_seconds'] = round(window_end, 6)
            receipt['slide_timeline'] = []

            saved_signatures = []  # list of (frame_name, sha256, sig)

            for state_start, state_end, is_opener in states:
                # Never clamp capture_t earlier than state_start (prevents sampling the prior slide near EOF).
                # Sample the seeded opening state directly at state_start (already on screen, not a transition cut)
                # so brief openers (e.g. 0.12s) are not settled past under default settle_seconds.
                state_ceiling = max(state_start, min(state_end - 0.02, window_end - 0.02))
                if not is_opener and settle_seconds > 0:
                    capture_t = min(state_start + settle_seconds, max(state_start, state_end - 0.1), state_ceiling)
                else:
                    capture_t = min(state_start, state_ceiling)
                capture_t = round(max(state_start, capture_t), 6)

                next_index = len(receipt['frames']) + 1
                target = output / f'frame-{next_index:03d}.png'
                _extract_png(media, capture_t, target, width, max_bytes - used, timeout,
                             is_mpegts=is_mpegts, fmt_start=fmt_start)
                size = target.stat().st_size
                if size <= 0 or used + size > max_bytes:
                    target.unlink(missing_ok=True)
                    raise ValueError('Captured image exceeds batch storage bound')
                probe = run_media(['ffprobe', '-v', 'error', '-show_streams', '-of', 'json', str(target)],
                                  timeout=10, check=True)
                streams = json.loads(probe.stdout)['streams']
                if not streams or streams[0].get('codec_name') != 'png':
                    target.unlink(missing_ok=True)
                    raise ValueError('Capture is not a decodable PNG')
                run_media(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-i', str(target), '-f', 'null', '-'],
                          timeout=10, check=True)
                digest = hashlib.sha256(target.read_bytes()).hexdigest()
                sig = None if exact_dedup else _frame_signature(target)

                matched_file = None
                for prev_file, prev_digest, prev_sig in saved_signatures:
                    if digest == prev_digest or (not exact_dedup and _is_perceptually_same(sig, prev_sig)):
                        matched_file = prev_file
                        break

                if matched_file is not None:
                    # Slide returned to a previously captured state: drop duplicate PNG but record timeline!
                    target.unlink(missing_ok=True)
                    receipt['slide_timeline'].append({
                        'start_local_seconds': round(state_start, 3),
                        'end_local_seconds': round(state_end, 3),
                        'start_source_seconds': round(source_origin + state_start, 3),
                        'end_source_seconds': round(source_origin + state_end, 3),
                        'frame': matched_file,
                        'is_return': True,
                    })
                    continue

                if len(receipt['frames']) >= max_frames:
                    target.unlink(missing_ok=True)
                    receipt['truncated'] = True
                    receipt['scanned_until_seconds'] = round(state_start, 6)
                    break

                saved_signatures.append((target.name, digest, sig))
                used += size
                receipt['frames'].append({
                    'file': target.name,
                    'requested_local_seconds': capture_t,
                    'requested_source_seconds': round(source_origin + capture_t, 6),
                    'state_start_local_seconds': round(state_start, 6),
                    'actual_source_seconds': None,
                    'width': streams[0]['width'],
                    'height': streams[0]['height'],
                    'bytes': size,
                    'sha256': digest,
                    'review': 'pending',
                })
                receipt['slide_timeline'].append({
                    'start_local_seconds': round(state_start, 3),
                    'end_local_seconds': round(state_end, 3),
                    'start_source_seconds': round(source_origin + state_start, 3),
                    'end_source_seconds': round(source_origin + state_end, 3),
                    'frame': target.name,
                    'is_return': False,
                })

            # Guard against a missed distinct closing slide near window_end (works for both direct
            # ffmpeg_scenedetect and precomputed manifest scene_times passed from slice_batch).
            last_floor = max(
                receipt['frames'][-1]['requested_local_seconds'],
                receipt['slide_timeline'][-1]['start_local_seconds'] if receipt['slide_timeline'] else 0.0,
            ) if receipt['frames'] else 0.0
            if (
                not receipt['truncated']
                and seed_start
                and receipt['frames']
                and (window_end - last_floor) > 0.25
            ):
                tail_candidates = [
                    round(max(effective_start, window_end - 0.04), 6),
                    round(max(effective_start, window_end - 0.25), 6),
                ]
                next_index = len(receipt['frames']) + 1
                target = output / f'frame-{next_index:03d}.png'
                tail_t = None
                for cand_t in tail_candidates:
                    if cand_t <= last_floor + 0.05:
                        continue
                    try:
                        _extract_png(media, cand_t, target, width, max_bytes - used, timeout,
                                     is_mpegts=is_mpegts, fmt_start=fmt_start)
                        tail_t = cand_t
                        break
                    except (OSError, ValueError, subprocess.SubprocessError):
                        target.unlink(missing_ok=True)
                if tail_t is not None and target.is_file():
                    size = target.stat().st_size
                    if 0 < size <= max_bytes - used:
                        probe = run_media(['ffprobe', '-v', 'error', '-show_streams', '-of', 'json', str(target)],
                                          timeout=10, check=True)
                        streams = json.loads(probe.stdout)['streams']
                        if streams and streams[0].get('codec_name') == 'png':
                            run_media(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-i', str(target), '-f', 'null', '-'],
                                      timeout=10, check=True)
                            digest = hashlib.sha256(target.read_bytes()).hexdigest()
                            sig = None if exact_dedup else _frame_signature(target)
                            matched_file = None
                            for prev_file, prev_digest, prev_sig in saved_signatures:
                                if digest == prev_digest or (not exact_dedup and _is_perceptually_same(sig, prev_sig)):
                                    matched_file = prev_file
                                    break
                            last_frame = receipt['slide_timeline'][-1]['frame'] if receipt['slide_timeline'] else None
                            if matched_file == last_frame:
                                # Unchanged closing slide: discard probe silently without inflating timeline.
                                target.unlink(missing_ok=True)
                            elif matched_file is not None:
                                target.unlink(missing_ok=True)
                                receipt['total_candidates'] += 1
                                if receipt['slide_timeline'] and receipt['slide_timeline'][-1]['end_local_seconds'] > round(tail_t, 3):
                                    receipt['slide_timeline'][-1]['end_local_seconds'] = round(tail_t, 3)
                                    receipt['slide_timeline'][-1]['end_source_seconds'] = round(source_origin + tail_t, 3)
                                receipt['slide_timeline'].append({
                                    'start_local_seconds': round(tail_t, 3),
                                    'end_local_seconds': round(window_end, 3),
                                    'start_source_seconds': round(source_origin + tail_t, 3),
                                    'end_source_seconds': round(source_origin + window_end, 3),
                                    'frame': matched_file,
                                    'is_return': True,
                                })
                            elif len(receipt['frames']) >= max_frames:
                                target.unlink(missing_ok=True)
                                receipt['truncated'] = True
                                receipt['scanned_until_seconds'] = round(tail_t, 6)
                            else:
                                saved_signatures.append((target.name, digest, sig))
                                used += size
                                receipt['total_candidates'] += 1
                                if receipt['slide_timeline'] and receipt['slide_timeline'][-1]['end_local_seconds'] > round(tail_t, 3):
                                    receipt['slide_timeline'][-1]['end_local_seconds'] = round(tail_t, 3)
                                    receipt['slide_timeline'][-1]['end_source_seconds'] = round(source_origin + tail_t, 3)
                                receipt['frames'].append({
                                    'file': target.name,
                                    'requested_local_seconds': tail_t,
                                    'requested_source_seconds': round(source_origin + tail_t, 6),
                                    'state_start_local_seconds': round(tail_t, 6),
                                    'actual_source_seconds': None,
                                    'width': streams[0]['width'],
                                    'height': streams[0]['height'],
                                    'bytes': size,
                                    'sha256': digest,
                                    'review': 'pending',
                                })
                                receipt['slide_timeline'].append({
                                    'start_local_seconds': round(tail_t, 3),
                                    'end_local_seconds': round(window_end, 3),
                                    'start_source_seconds': round(source_origin + tail_t, 3),
                                    'end_source_seconds': round(source_origin + window_end, 3),
                                    'frame': target.name,
                                    'is_return': False,
                                })
                        else:
                            target.unlink(missing_ok=True)
                    else:
                        target.unlink(missing_ok=True)

            if not receipt['frames']:
                raise ValueError('No frames were captured from the requested scene window')
        else:
            for second in times:
                index = len(receipt['frames']) + 1
                target = output / f'frame-{index:03d}.png'
                _extract_png(media, second, target, width, max_bytes - used, timeout,
                             is_mpegts=is_mpegts, fmt_start=fmt_start)
                size = target.stat().st_size
                if size <= 0 or used + size > max_bytes:
                    target.unlink(missing_ok=True)
                    raise ValueError('Captured image exceeds batch storage bound')
                probe = run_media(['ffprobe', '-v', 'error', '-show_streams', '-of', 'json', str(target)],
                                  timeout=10, check=True)
                streams = json.loads(probe.stdout)['streams']
                if not streams or streams[0].get('codec_name') != 'png':
                    target.unlink(missing_ok=True)
                    raise ValueError('Capture is not a decodable PNG')
                run_media(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-i', str(target), '-f', 'null', '-'],
                          timeout=10, check=True)
                digest = hashlib.sha256(target.read_bytes()).hexdigest()
                used += size
                receipt['frames'].append({
                    'file': target.name,
                    'requested_local_seconds': second,
                    'requested_source_seconds': source_origin + second,
                    'actual_source_seconds': None,
                    'width': streams[0]['width'],
                    'height': streams[0]['height'],
                    'bytes': size,
                    'sha256': digest,
                    'review': 'pending',
                })
        receipt['status'] = 'captured_candidates_not_reviewed'
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        receipt['status'] = 'blocked'
        receipt['error'] = type(exc).__name__ + ': ' + str(exc)[:600]
    finally:
        after = media.stat()
        receipt['source_size_mtime_unchanged'] = (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns)
        if not receipt['source_size_mtime_unchanged']:
            receipt['status'], receipt['error'] = 'blocked', 'Source changed during capture'
        receipt['captured_bytes'] = used
        (output / 'capture.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('media', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--times', type=float, nargs='+')
    modes.add_argument('--scene-threshold', type=float)
    modes.add_argument('--scene-times', type=float, nargs='+',
                       help='Precomputed scene-change timestamps (e.g. from map_timeline.py)')
    parser.add_argument('--start', type=float, default=0.0, help='Scene scan start in local seconds')
    parser.add_argument('--end', type=float, help='Scene scan end in local seconds')
    parser.add_argument('--max-frames', type=int, default=12)
    parser.add_argument('--min-gap', type=float, default=3.0)
    parser.add_argument('--settle-seconds', type=float, default=0.5,
                        help='Delay after each scene cut so crossfades/builds settle before capture (0 disables)')
    parser.add_argument('--sample-fps', type=float, default=1.0,
                        help='Sampling FPS during scene detection (0 uses native source FPS)')
    parser.add_argument('--no-seed-start', action='store_true',
                        help='Do not automatically capture the opening visual state at --start')
    parser.add_argument('--exact-dedup', action='store_true',
                        help='Deduplicate only identical PNG SHA-256 hashes instead of perceptual similarity')
    parser.add_argument('--reason', required=True)
    parser.add_argument('--source-origin', type=float, default=0)
    parser.add_argument('--width', type=int, default=1920)
    parser.add_argument('--max-bytes', type=int, default=50_000_000)
    parser.add_argument('--timeout', type=int, default=120)
    args = parser.parse_args()
    try:
        result = capture(
            args.media, args.output, args.times, args.reason, args.source_origin,
            args.width, args.max_bytes, args.timeout,
            scene_threshold=args.scene_threshold, scene_times=args.scene_times,
            start=args.start, end=args.end, max_frames=args.max_frames,
            min_gap=args.min_gap, settle_seconds=args.settle_seconds,
            sample_fps=args.sample_fps, seed_start=not args.no_seed_start,
            exact_dedup=args.exact_dedup,
        )
        print(json.dumps(result, indent=2))
        return 0 if result['status'] == 'captured_candidates_not_reviewed' else 1
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
