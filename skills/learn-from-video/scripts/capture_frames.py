"""Capture a bounded batch of review candidates from read-only local media.

Requires ffmpeg and ffprobe on PATH. Requested timestamps are approximate seek
positions, NOT exact PTS or proof that a demonstrated state was captured.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys

from source_ready import MEDIA_INPUT_OPTIONS


def scene_seconds(media, threshold, *, start=0.0, end=None, sample_fps=None, timeout=None):
    """Return scene timestamps on the local source timeline."""
    if not math.isfinite(threshold) or not 0 <= threshold <= 1:
        raise ValueError('Scene threshold must be between 0 and 1')
    if not math.isfinite(start) or start < 0:
        raise ValueError('Scene start must be finite and nonnegative')
    if end is not None and (not math.isfinite(end) or end <= start):
        raise ValueError('Scene end must be finite and later than start')
    # Give the first in-range frame a predecessor so a cut at start can be detected.
    scan_start = max(0, start - 1)
    bounds = ['-ss', f'{scan_start:.9f}'] if scan_start else []
    if end is not None:
        bounds.extend(['-t', f'{end - scan_start + 1:.9f}'])
    filters = [f'fps={sample_fps}'] if sample_fps else []
    filters.extend([r'scale=min(320\,iw):-2', f"select='gt(scene,{threshold})'", 'settb=AVTB', 'showinfo'])
    result = subprocess.run(
        ['ffmpeg', '-nostdin', '-hide_banner', '-v', 'info', '-nostats', '-xerror',
         *MEDIA_INPUT_OPTIONS, *bounds, '-i', str(media), '-map', '0:v:0',
         '-an', '-sn', '-vf', ','.join(filters), '-f', 'null', '-'],
        capture_output=True, text=True, encoding='utf-8', errors='replace',
        timeout=timeout, check=True,
    )
    timestamps = {round(scan_start + int(match) / 1_000_000, 6) for match in
                  re.findall(r'showinfo[^\r\n]*\bpts:\s*(-?\d+)', result.stderr)}
    return sorted(second for second in timestamps if second >= start and (end is None or second < end))


def capture(media, output, times, reason, source_origin=0, width=1920,
            max_bytes=50_000_000, timeout=60, *, scene_threshold=None, start=0.0,
            end=None, max_frames=12, min_gap=3.0):
    media, output = Path(media).resolve(), Path(output).resolve()
    scene_mode = scene_threshold is not None
    if not scene_mode and (not 1 <= len(times) <= 12 or len(set(times)) != len(times)):
        raise ValueError('Use 1–12 distinct timestamps per reviewed batch')
    if any(not math.isfinite(t) or t < 0 for t in [*(times or ()), source_origin]):
        raise ValueError('Timestamps and source origin must be finite and nonnegative')
    if scene_mode and (times is not None or max_frames < 1 or not math.isfinite(min_gap) or min_gap < 0):
        raise ValueError('Scene mode needs a positive frame limit and finite nonnegative gap')
    if not 1 <= width <= 3840 or not 1 <= timeout <= 120 or not 1 <= max_bytes <= 100_000_000:
        raise ValueError('Capture bounds exceeded')
    if not reason.strip():
        raise ValueError('A teaching/review purpose is required')
    before = media.stat()
    # A fresh batch prevents stale receipts or unreviewed overwrite on failure.
    output.mkdir(parents=True, exist_ok=False)
    receipt = {'status':'capture_incomplete','media':str(media),
               'source_bytes':before.st_size,'source_mtime_ns':before.st_mtime_ns,
               'source_origin_seconds':source_origin,'reason':reason,'frames':[],
               'timing':'Requested local seek plus supplied source origin; approximate, not exact decoded PTS.',
               'perceptually_reviewed':False,'semantic_coverage_verified':False}
    used = 0
    try:
        if scene_mode:
            receipt['scene_threshold'] = scene_threshold
            times = scene_seconds(media, scene_threshold, start=start, end=end, timeout=timeout)
        seen = set()
        previous = -math.inf
        for second in times:
            if scene_mode and (second - previous < min_gap):
                continue
            index = len(receipt['frames']) + 1
            target = output / f'frame-{index:03d}.png'
            subprocess.run(['ffmpeg','-nostdin','-hide_banner','-v','error',
                            *MEDIA_INPUT_OPTIONS,'-ss',str(second),'-i',str(media),'-map','0:v:0','-an','-sn',
                            '-frames:v','1','-vf',f'scale=min({width}\\,iw):-2',
                            '-fs',str(max_bytes-used),'-update','1','-n',str(target)],
                           capture_output=True, text=True, timeout=timeout, check=True)
            size = target.stat().st_size
            if size <= 0 or used + size > max_bytes:
                target.unlink()
                raise ValueError('Captured image exceeds batch storage bound')
            probe = subprocess.run(['ffprobe','-v','error','-show_streams','-of','json',str(target)],
                                   capture_output=True,text=True,timeout=10,check=True)
            streams = json.loads(probe.stdout)['streams']
            if not streams or streams[0].get('codec_name') != 'png':
                raise ValueError('Capture is not a decodable PNG')
            # Full single-image decode catches partial PNG writes at the file cap.
            subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror','-i',str(target),
                            '-f','null','-'],capture_output=True,text=True,timeout=10,check=True)
            digest = hashlib.sha256(target.read_bytes()).hexdigest()
            if scene_mode and digest in seen:
                target.unlink()
                continue
            seen.add(digest)
            previous = second
            used += size
            receipt['frames'].append({'file':target.name,'requested_local_seconds':second,
                                     'requested_source_seconds':source_origin+second,
                                     'actual_source_seconds':None,
                                     'width':streams[0]['width'],'height':streams[0]['height'],
                                     'bytes':size,'sha256':digest,
                                     'review':'pending'})
            if scene_mode and index >= max_frames:
                break
        receipt['status'] = 'captured_candidates_not_reviewed'
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        receipt['status'] = 'blocked'
        receipt['error'] = type(exc).__name__ + ': ' + str(exc)[:600]
    finally:
        after = media.stat()
        receipt['source_size_mtime_unchanged'] = (before.st_size,before.st_mtime_ns) == (after.st_size,after.st_mtime_ns)
        if not receipt['source_size_mtime_unchanged']:
            receipt['status'], receipt['error'] = 'blocked', 'Source changed during capture'
        receipt['captured_bytes'] = used
        (output/'capture.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8')
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('media', type=Path)
    parser.add_argument('--output',type=Path,required=True)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--times',type=float,nargs='+')
    modes.add_argument('--scene-threshold',type=float)
    parser.add_argument('--start',type=float,default=0.0,help='Scene scan start in local seconds')
    parser.add_argument('--end',type=float,help='Scene scan end in local seconds')
    parser.add_argument('--max-frames',type=int,default=12)
    parser.add_argument('--min-gap',type=float,default=3.0)
    parser.add_argument('--reason',required=True)
    parser.add_argument('--source-origin',type=float,default=0)
    parser.add_argument('--width',type=int,default=1920)
    parser.add_argument('--max-bytes',type=int,default=50_000_000)
    parser.add_argument('--timeout',type=int,default=60)
    args=parser.parse_args()
    try:
        result=capture(args.media,args.output,args.times,args.reason,args.source_origin,args.width,args.max_bytes,args.timeout,
                       scene_threshold=args.scene_threshold,start=args.start,end=args.end,
                       max_frames=args.max_frames,min_gap=args.min_gap)
        print(json.dumps(result,indent=2))
        return 0 if result['status']=='captured_candidates_not_reviewed' else 1
    except (OSError,ValueError) as exc:
        print(str(exc),file=sys.stderr)
        return 1


if __name__=='__main__':
    sys.exit(main())
