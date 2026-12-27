"""Local caption, frame and clip tools. Inputs stay read-only; outputs must be new."""
import argparse
import csv
from fractions import Fraction
import hashlib
import html
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


def stamp(t, precise=False):
    sec, ms = divmod(round(t * 1000), 1000)
    return f'{sec // 3600:02}:{sec // 60 % 60:02}:{sec % 60:02}' + (f'.{ms:03}' if precise else '')


def read_cues(path):
    text = path.read_text(encoding='utf-8-sig')
    if path.suffix.lower() == '.json3':
        for event in json.loads(text)['events']:
            if event.get('segs'):
                start = event['tStartMs'] / 1000
                yield start, start + event.get('dDurationMs', 0) / 1000, ''.join(
                    seg.get('utf8', '') for seg in event['segs'])
    elif path.suffix.lower() in ('.vtt', '.srt'):
        def seconds(ts):
            fields = ts.replace(',', '.').split(':')
            return round(sum(float(n) * 60**i for i, n in enumerate(reversed(fields))), 3)

        # YouTube uses space-only lines inside rolling cues. Only empty lines separate blocks.
        for block in re.split(r'\n\n+', text):
            match = re.search(r'(?m)^([\d:.,]+)\s+-->\s+([\d:.,]+).*\n', block)
            if match:
                yield seconds(match[1]), seconds(match[2]), block[match.end():]
    else:
        raise ValueError('Expected .vtt, .srt or .json3 captions')


def transcript(cues, start, end):
    previous, words = [], []
    anchor, cursor = None, start
    for t, stop, line in cues:
        if (stop <= start and t < start) or t >= end:
            continue
        t = max(start, t)
        if t - cursor >= 30:
            if words:
                print(f'[{stamp(anchor)}]', *words)
                words.clear()
            print(f'[caption gap {stamp(cursor)} - {stamp(t)}]')
        tokens = line.split()
        # Rolling captions repeat a suffix of the last cue. Do not deduplicate across silence.
        if t - cursor <= 0.5:
            for n in range(min(len(previous), len(tokens)), 0, -1):
                if previous[-n:] == tokens[:n]:
                    tokens = tokens[n:]
                    break
        previous, cursor = line.split(), max(cursor, stop)
        if words and t - anchor >= 30:
            print(f'[{stamp(anchor)}]', *words)
            words.clear()
        if not words:
            anchor = t
        words.extend(tokens)
    if words:
        print(f'[{stamp(anchor)}]', *words)
    if math.isfinite(end) and end - cursor >= 30:
        print(f'[caption gap {stamp(cursor)} - {stamp(end)}]')


def captions(a):
    cues = []
    for t, stop, raw in read_cues(a.file):
        line = ' '.join(html.unescape(re.sub(r'<[^>]*>', '', raw)).split())
        if line:
            cues.append((t, stop, line))
    if not cues:
        raise ValueError('No readable caption cues')
    end = min(x for x in (a.duration, a.end, math.inf) if x is not None)
    if end <= a.start:
        raise ValueError('Empty caption window')
    if not a.find:
        return transcript(cues, a.start, end)
    windows = []
    for t, stop, line in cues:
        if t >= end or stop < a.start or not any(s.casefold() in line.casefold() for s in a.find):
            continue
        left, right = max(a.start, t - a.context), min(end, max(stop, t + .001) + a.context)
        if windows and left <= windows[-1][1]:
            windows[-1][1] = max(windows[-1][1], right)
        else:
            windows.append([left, right])
    for left, right in windows:
        transcript(cues, left, right)


def run(*args, cwd=None, stdout=subprocess.PIPE, timeout=180, binary=False):
    try:
        proc = subprocess.run(list(map(str, args)), cwd=cwd, stdout=stdout, stderr=subprocess.PIPE,
                              encoding=None if binary else 'utf-8', errors=None if binary else 'replace',
                              timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f'{args[0]} timed out after {timeout:g}s') from exc
    if proc.returncode:
        raise ValueError(proc.stderr[-1600:] or f'{args[0]} failed')
    return proc


def probe(path, intervals=None):
    options = []
    if intervals:
        options = ['-select_streams', 'V:0', '-read_intervals', intervals, '-show_data_hash', 'sha256',
                   '-show_entries', 'packet=pts,flags,data_hash']
    return json.loads(run('ffprobe', '-v', 'error', '-show_format', '-show_streams',
                          *options, '-of', 'json', path.resolve()).stdout)


def media_duration(info):
    duration = info['format'].get('duration') or max(
        (float(s['duration']) for s in info['streams'] if 'duration' in s), default=0)
    if not float(duration) > 0:
        raise ValueError('Missing media duration. Fast remux first: ffmpeg -i INPUT -c copy indexed.mkv')
    return float(duration)


def video(info, required=True):
    for s in info['streams']:
        if s['codec_type'] == 'video' and not s['disposition'].get('attached_pic'):
            return s
    if required:
        raise ValueError('No video stream')


def check_new(path):
    if path.exists() or path.is_symlink():
        raise FileExistsError(f'Choose a new output path: {path}')


def publish(pairs):
    for _, dest in pairs:
        check_new(dest)
    for src, dest in pairs:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with src.open('rb') as f, dest.open('xb') as out:
            shutil.copyfileobj(f, out)


def ffmpeg(media, info, *args, start=0, cwd=None, verbose=False, timeout=180):
    # TS seeks can land at the next keyframe. Decode from the beginning and
    # pin time zero to the first picture, even when mapping earlier audio too.
    if info['format']['format_name'] == 'mpegts':
        reference = video(info, required=False) or info['format']
        timing = ['-itsoffset', f"{-float(reference.get('start_time', 0)):.6f}"]
    else:
        timing = ['-start_at_zero']
        if start:
            # Keep preroll: the last frame before a cut can stay on screen for minutes.
            timing += ['-noaccurate_seek', '-ss', f'{start:.6f}']
    return run('ffmpeg', '-nostdin', '-hide_banner', '-nostats', '-n', '-xerror',
               '-v', 'info' if verbose else 'error', '-copyts', *timing,
               '-i', media.resolve(), *args, cwd=cwd, timeout=timeout).stderr


def render_frames(a, info, path, start, vf, count):
    log = ffmpeg(a.media, info, '-map', '0:V:0', '-vf', ','.join(['settb=AVTB', *vf]),
                 '-fps_mode', 'passthrough', '-frames:v', count, '-threads:v', 1,
                 '-compression_level', 1, path.name, cwd=path.parent,
                 start=start, verbose=True)
    return [int(t) / 1e6 + a.source_origin for t in re.findall(r'showinfo[^\r\n]*\bpts:\s*(-?\d+)', log)]


def displayed(a, info, path, t, filters=()):
    # Collapse preroll onto one tick: fps keeps its last frame. Pad a tick to flush
    # it even at EOF. Capture PTS before retiming and only scale/encode the winner.
    vf = [f'trim=end_pts={round(t * 1e6) + 1}', 'showinfo=checksum=0', 'setpts=0',
          'tpad=stop_mode=clone:stop=1', 'fps=1:round=up', *filters]
    pts = render_frames(a, info, path, t, vf, 1)
    if not path.is_file():
        return None
    if not pts:
        raise ValueError('Cannot establish source timestamp')
    return pts[-1], path


def decode(a, info, folder, end, filters):
    vf = []
    if not a.every_frame:
        span = round((end - a.start) * 1e6)
        scale = f'*{a.tiles}/{span}'
        first = round(a.start * 1e6)
        vf.append(f"select='isnan(prev_selected_pts)+gt(floor((pts-{first}){scale}),floor((prev_selected_pts-{first}){scale}))'")
    vf = [f'trim=start={a.start:.6f}:end={end:.6f}', *vf, *filters, 'showinfo=checksum=0']
    pts = render_frames(a, info, folder / '%06d.png', a.start, vf, a.tiles + int(a.every_frame))
    paths = sorted(folder.glob('[0-9]*.png'))
    if len(paths) > a.tiles:
        raise ValueError('More frames than --tiles. Raise --tiles or shorten the window.')
    if len(paths) > len(pts):
        raise ValueError('Cannot establish source timestamps')
    decoded = list(zip(pts, paths))
    if not decoded and (a.start or a.every_frame):
        held = displayed(a, info, folder / 'held.png', a.start, filters)
        return [held] if held else []
    if a.every_frame or not a.start:
        return decoded
    delay = decoded[0][0] - (a.source_origin + a.start)
    if a.tiles == 1 or delay > .001:
        held = displayed(a, info, folder / 'held.png', a.start, filters)
        if held:
            # Keep early slide changes when there is room. On a full sheet,
            # replace a near-duplicate first frame, never the final bucket.
            if len(decoded) < a.tiles:
                return [held, *decoded]
            if a.tiles == 1 or delay <= .15:
                decoded[0] = held
    return decoded


def sheet(images):
    from PIL import Image, ImageDraw
    if not images:
        raise ValueError('No frames in window')
    with Image.open(images[0][1]) as img:
        w, h = max(112, img.width), img.height + 20
    cols = max(1, round(math.sqrt(len(images) * h / w)))
    out = Image.new('RGB', (cols * w, math.ceil(len(images) / cols) * h), '#141414')
    draw = ImageDraw.Draw(out)
    for i, (t, path) in enumerate(images):
        x, y = i % cols * w, i // cols * h
        with Image.open(path) as img:
            out.paste(img, (x + (w - img.width) // 2, y))
        draw.text((x + 4, y + h - 17), stamp(t, True), fill='white')
    return out


def frames(a, tmp, info, duration):
    ext = {'.jpeg': 'jpeg', '.jpg': 'jpeg', '.png': 'png'}.get(a.output.suffix.lower())
    fmt = a.format or ext
    if not fmt:
        raise ValueError('Use .jpg/.jpeg/.png or specify --format')
    path = a.output if fmt == ext else a.output.with_suffix('.jpg' if fmt == 'jpeg' else '.png')
    check_new(path)
    stream = video(info)
    rotation = next((s['rotation'] for s in stream.get('side_data_list', []) if 'rotation' in s),
                    stream.get('tags', {}).get('rotate', 0))
    w, h = stream['width'], stream['height']
    if int(rotation) % 180 == 90:
        w, h = h, w
    print(f'source {w}x{h}')
    if a.pair and not a.crop:
        raise ValueError('--pair requires --crop')
    regions = []
    for x, y, width, height in filter(None, [a.crop, a.pair]):
        if min(x, y) < 0 or min(width, height) <= 0 or x + width > w or y + height > h:
            raise ValueError('Crop outside displayed source')
        regions.append(f'crop={width}:{height}:{x}:{y}:exact=1')
    if a.pair:
        pad = f'format=rgb24,pad=iw:{max(a.crop[3], a.pair[3])}'
        regions = [f'split[l][r];[l]{regions[0]},{pad}[a];[r]{regions[1]},{pad}[b];[a][b]hstack']
    size = a.size
    if size is None:
        crops = [c for c in (a.crop, a.pair) if c]
        size = min(1280, max(sum(c[2] for c in crops), max(c[3] for c in crops))) if crops else 320
    regions.append(f'scale={size}:{size}:force_original_aspect_ratio=decrease')
    end = duration if a.end is None else a.end
    if end <= a.start or min(a.tiles, size) < 1:
        raise ValueError('Choose a positive interval, tile count and size')
    if a.every_frame and end - a.start > 180:
        raise ValueError('--every-frame requires a window <= 180s')
    sparse = not a.every_frame and (a.end is None or end - a.start > 180)
    end = min(duration, end)
    if sparse:
        images = []
        for i in range(a.tiles):
            t = a.start + (end - a.start) * i / a.tiles
            result = displayed(a, info, tmp / f'{i}.png', t, regions)
            if result and (not images or images[-1][0] != result[0]):
                images.append(result)
    else:
        images = decode(a, info, tmp, end, regions)
    sheet(images).save(tmp / 'sheet', format=fmt, quality=90, subsampling=0)
    publish([(tmp / 'sheet', path)])
    print(f'{len(images)} frames:', ' '.join(stamp(t, True) for t, _ in images))
    print(f'wrote {path.resolve()}')


def still(a, tmp, info, duration):
    items, files = [], []
    for i, t in enumerate(a.times, 1):
        name = f'frame-{i:03}.png'
        image, dest = tmp / name, a.output / name
        check_new(dest)
        if not 0 <= t < duration:
            raise ValueError('Still time outside media')
        frame = displayed(a, info, image, t)
        if frame is None:
            raise ValueError(f'No video frame at {t:g}s')
        try:
            from PIL import Image
        except ImportError:
            s = video(probe(image))
            w, h = s['width'], s['height']
        else:
            with Image.open(image) as img:
                w, h = img.size
                img.verify()
        items.append(dict(file=str(dest), requested_source_seconds=a.source_origin + t,
                          actual_source_seconds=frame[0],
                          width=w, height=h, bytes=image.stat().st_size,
                          sha256=hashlib.sha256(image.read_bytes()).hexdigest()))
        files.append((image, dest))
    publish(files)
    print(json.dumps(dict(frames=items)))


def receipt(path, output, start, limit):
    size = path.stat().st_size
    if limit is not None and size > limit:
        raise ValueError(f'{path.name}: {size} bytes exceeds {limit}; shorten clip or allow larger parts')
    duration = media_duration(probe(path))
    return dict(output=str(output), source_origin_seconds=start, actual_duration_seconds=duration, bytes=size)


def scan_timeout(path):
    # Full packet scans and stream copies can run for minutes on slow storage.
    return 180 + path.stat().st_size // (4 * 1024 * 1024)


def plan_cuts(path, index, budget):
    # Accumulate complete GOPs (single packets for audio), not mean bitrate.
    cuts, frame, total, group, first = [], 0, 0, 0, 0
    preload = 0
    with tempfile.TemporaryFile('w+', encoding='utf-8') as packets:
        run('ffprobe', '-v', 'error', '-show_entries', 'packet=stream_index,pts_time,dts_time,size,flags',
            '-of', 'csv=p=0', path.resolve(), stdout=packets, timeout=scan_timeout(path))
        packets.seek(0)
        for row in csv.reader(packets):
            if len(row) < 5 or not row[0].isdigit():
                continue
            if int(row[0]) == index:
                if 'K' in row[4]:
                    # The segment muxer cuts by video DTS but resets to PTS. Interleave
                    # audio earlier by the reorder delay or MP4 edits discard it.
                    if 'N/A' not in row[1:3]:
                        preload = max(preload, round((float(row[1]) - float(row[2])) * 1e6))
                    if frame:
                        if total and total + group > budget:
                            cuts.append(first)
                            total = 0
                        total, group, first = total + group, 0, frame
                frame += 1
            group += int(row[3])
    if total and total + group > budget:
        cuts.append(first)
    return cuts, preload


def audio_at_cut(path):
    # A silent tail can still advertise an audio stream. Only a packet near zero needs priming.
    data = run('ffprobe', '-v', 'error', '-select_streams', 'a:0', '-show_entries', 'packet=pts_time',
               '-read_intervals', '%+#1', '-of', 'json', path.resolve())
    packets = json.loads(data.stdout)['packets']
    return bool(packets) and float(packets[0].get('pts_time', math.inf)) <= .1


def require_idr(path, codec):
    if codec not in ('h264', 'hevc'):
        return
    # A sync flag also marks open-GOP recovery points. Decoding there can silently
    # discard leading pictures even though every packet survived the stream copy.
    data = run('ffmpeg', '-nostdin', '-v', 'error', '-i', path.resolve(), '-map', '0:V:0',
               '-c', 'copy', '-frames:v', 1, '-bsf:v', f'{codec}_mp4toannexb',
               '-f', 'data', '-', binary=True).stdout
    for unit in data.split(b'\x00\x00\x01')[1:]:
        if not unit:
            continue
        if codec == 'hevc':
            kind = (unit[0] >> 1) & 63
            if kind > 31:
                continue
            if kind in (19, 20):
                return
        else:
            kind = unit[0] & 31
            if not 1 <= kind <= 5:
                continue
            if kind == 5:
                return
        break
    raise ValueError(f'{path.name}: open GOP or unverified {codec} cut (no IDR); independent playback '
                     'may drop frames. Use the intact original or a closed-GOP source.')


def split(a, tmp, info):
    if a.start or a.duration is not None or a.audio_only or a.height:
        raise ValueError('--split-mb copies the entire recording, not a bounded clip')
    limit = int(a.split_mb * 1_000_000)
    if a.max_bytes:
        limit = min(limit, a.max_bytes)
    picture = video(info, required=False)
    audio = [s for s in info['streams'] if s['codec_type'] == 'audio']
    if not picture and not audio:
        raise ValueError('No video or audio stream')
    if picture:
        codec = picture['codec_name']
        audio_codecs = {s['codec_name'] for s in audio}
        webm = codec in ('vp8', 'vp9', 'av1') and audio_codecs <= {'opus', 'vorbis'}
        suffix = '.webm' if webm else '.mp4'
    else:
        codec = audio[0]['codec_name']
        suffix = {'aac': '.m4a', 'alac': '.m4a', 'vorbis': '.ogg', 'opus': '.opus'}.get(
            codec, '.wav' if codec.startswith('pcm_') else a.media.suffix.lower())

    # Reserve headers and decoder preroll for codecs that depend on the preceding packets.
    preroll = any(s['codec_name'] in ('vorbis', 'opus', 'mp3') for s in audio)
    budget = limit * .95 - 1500 - sum(s.get('extradata_size', 0) for s in audio)
    if preroll:
        budget -= 2000
    if budget <= 0:
        raise ValueError('Part size too small for headers and packet data')
    index = (picture or audio[0])['index']
    cuts, preload = plan_cuts(a.media, index, budget)
    options = ['-segment_frames', ','.join(map(str, cuts))] if cuts else ['-segment_time', media_duration(info) + 1]
    if suffix == '.mp4':
        # The default millisecond edit list truncates delayed stream starts.
        options += ['-segment_format_options', 'movie_timescale=1000000']
    maps = ['-map', '0:V:0'] if picture else []
    ffmpeg(a.media, info, *maps, '-map', '0:a?', '-c', 'copy', '-avoid_negative_ts', 'disabled',
           '-audio_preload', preload, '-f', 'segment', *options, '-segment_list', 'parts.csv',
           '-reset_timestamps', 1, '-segment_start_number', 1, 'part-%03d' + suffix, cwd=tmp, timeout=scan_timeout(a.media))
    parts, files = [], []
    with (tmp / 'parts.csv').open() as listing:
        rows = list(csv.reader(listing))
    for i, (name, begin, _) in enumerate(rows):
        src, dest = tmp / name, a.output / name
        start = float(begin)
        # Packet durations can run past the next picture or stop short of it.
        # Only the start of the next GOP determines ownership.
        end = float(rows[i + 1][1]) if i + 1 < len(rows) else None
        origin = start
        if i and preroll and audio_at_cut(src):
            # Copy a short overlap so independent decoders can prime without eating speech.
            lead = min(.1, start)
            origin -= lead
            bound = ['-t', end - origin] if end is not None else []
            primed = tmp / ('primed-' + name)
            primed_a = tmp / f'primed-audio-{i:03}.mka' if picture else primed
            # Output seeking must not drop the opening video GOP when B-frames give it negative DTS.
            run('ffmpeg', '-nostdin', '-v', 'error', '-n', '-ss', origin, '-i', a.media.resolve(),
                '-ss', 0, *bound, '-map', '0:a', '-c', 'copy', primed_a, timeout=scan_timeout(a.media))
            if picture:
                run('ffmpeg', '-nostdin', '-v', 'error', '-n', '-itsoffset', lead, '-i', src, '-i', primed_a,
                    '-map', '0:v', '-map', '1:a', '-c', 'copy', primed, timeout=scan_timeout(src))
            src = primed
        if i and picture:
            require_idr(src, codec)
        item = receipt(src, dest, origin, limit)
        if end is None:
            # The last video packet can precede the audio tail.
            end = min(media_duration(info), round(origin + item['actual_duration_seconds'], 6))
        parts.append(dict(item, start_seconds=start, end_seconds=end))
        files.append((src, dest))
    if not files:
        raise ValueError('No parts produced')
    publish(files)
    print(json.dumps(dict(parts=parts)))


def clip(a, tmp, info, duration):
    if a.max_bytes is not None and a.max_bytes <= 0:
        raise ValueError('--max-bytes must be positive')
    if a.split_mb is not None:
        return split(a, tmp, info)
    check_new(a.output)
    if a.height is not None and (a.height < 2 or a.height % 2):
        raise ValueError('--height must be a positive even number')
    if not 0 <= a.crf <= 51:
        raise ValueError('--crf must be between 0 and 51')
    suffix = '.m4a' if a.audio_only else '.mp4'
    if a.output.suffix.lower() != suffix:
        raise ValueError(f'Use {suffix} output')
    target = tmp / ('clip' + suffix)
    length = min(a.duration or 60, duration - a.start)
    end = a.start + length
    opts = ['-map', '0:a:0', '-vn']
    if not a.audio_only:
        scale = rf'scale=-2:min({a.height or 720}\,trunc(ih/2)*2)'
        # Collapse preroll onto time zero, sample only at or after each PTS,
        # and hold the last picture through video gaps and trailing audio.
        vf = (f'settb=AVTB,trim=end={end:.6f},setpts=max(0\\,PTS-{round(a.start * 1e6)}),'
              f"tpad=stop_mode=clone:stop=-1,fps='min(max(source_fps,10),60)':round=up,trim=duration={length:.6f},{scale}")
        opts = ['-map', '0:V:0', '-map', '0:a:0?', '-vf', vf, '-c:v', 'libx264',
                '-pix_fmt', 'yuv420p', '-crf', a.crf, '-preset', 'fast']
    af = f'atrim=start={a.start:.6f}:end={end:.6f},asetpts=PTS-{a.start:.6f}/TB'
    ffmpeg(a.media, info, *opts, '-af', af, '-t', f'{length:.6f}', '-c:a', 'aac', '-b:a', '96k',
           '-movflags', '+faststart', target, start=a.start)
    item = receipt(target, a.output, a.start, a.max_bytes)
    publish([(target, a.output)])
    print(json.dumps(item))


def micros(seconds):
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
        raise ValueError('Expected finite nonnegative seconds')
    ticks = round(seconds * 1e6)
    if abs(seconds - ticks / 1e6) > 1e-10:
        raise ValueError('Use at most six decimal places for seconds')
    return ticks


def native_size(path):
    if not path.is_file():
        raise ValueError(f'Expected a local video file: {path}')
    size = path.stat().st_size
    if size > 512 * 1024**2 or path.suffix.lower() not in ('.mp4', '.webm'):
        raise ValueError('Expected MP4/WebM up to 512 MiB. Split the original without re-encoding: '
                         'python video_tools.py clip MEDIA --output PARTS --split-mb 500 > parts.json; '
                         'then use windows MEDIA --receipt parts.json')
    return size


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError('Duplicate field in split receipt')
    return fields


def verify_timeline(path, info, duration, anchors=(), mux_tick=None):
    # Match the splitter's -start_at_zero shift in source ticks. WebM rounds
    # PTS to milliseconds; seek at the end of that bin, then check exact PTS.
    tick = Fraction(video(info)['time_base'])
    zero = round(Fraction(info['format']['start_time']) / tick)
    offset = float(zero * tick)
    skew = float(mux_tick / 2) if mux_tick and mux_tick > tick else 0
    # Some ffprobe builds intermittently return no packets for a bare TIME%.
    # Use an explicit packet count to read to EOF without clipping high PTS.
    to_eof = f'+#{sys.maxsize}'
    seeks = []
    for i, (expected, _, _, last_gop) in enumerate(anchors):
        at = f'{offset + expected / 1e6 + skew:.6f}' if i else ''
        stop = '+#1'
        if last_gop:
            # Fragment indexes use DTS. Seeking just before the next PTS can
            # return the next GOP. Start at the actual copied anchor instead,
            # checking for omitted keyframes through the cut (or EOF).
            stop = to_eof
            if i + 1 < len(anchors):
                next_start = anchors[i + 1][0]
                stop = f'{offset + (next_start - 1) / 1e6 - skew:.6f}'
        seeks.append(f'{at}%{stop}')
    extra_tail = not anchors or not anchors[-1][3]
    if extra_tail:
        seeks.append(f'{offset + duration / 1e6:.6f}%{to_eof}')
    packets = probe(path, ','.join(seeks))['packets']
    if not packets or (extra_tail and len(packets) <= len(anchors)):
        raise ValueError('Cannot verify final picture timestamps; use an indexed stream copy')
    # A B-frame stream can advertise a decode duration of seconds while
    # presenting a final picture hours later. The last packet need not be it.
    latest = (max(p['pts'] for p in packets) - zero) * tick
    if round(latest * 1_000_000) >= duration:
        raise ValueError(f'Unreachable picture at {float(latest):.6f}s outside reported duration '
                         f'{duration / 1e6}s; verify the source clock before planning')
    anchor_packets = packets[:len(anchors)] if extra_tail else packets
    keys = [p for p in anchor_packets if 'K' in p['flags']]
    if len(keys) != len(anchors):
        raise ValueError('Source gap or unverified keyframes; use an indexed stream copy')
    for (expected, digest, error, _), packet in zip(anchors, keys):
        stamp_ticks = (packet['pts'] - zero) * tick / mux_tick
        pts = round(int(stamp_ticks + Fraction(1, 2)) * mux_tick * 1_000_000)
        if packet['data_hash'] != digest or pts != expected:
            raise ValueError(f'{error}: split picture does not match original at {expected / 1e6}s')


def course_parts(receipt_path, media, original, duration, gaps):
    source = video(original)
    anchors, frame_counts = [], []
    mux_tick = None
    data = json.loads(receipt_path.read_bytes(), object_pairs_hook=unique_fields)
    parts = data['parts']
    if not isinstance(parts, list) or not parts:
        raise ValueError('Expected a nonempty clip --split-mb receipt')
    cursor = file_end = 0
    for i, part in enumerate(parts, 1):
        start, end, origin, length = (micros(part[k]) for k in (
            'start_seconds', 'end_seconds', 'source_origin_seconds', 'actual_duration_seconds'))
        if start > cursor:
            raise ValueError(f'Source gap [{cursor / 1e6}, {start / 1e6})')
        if start < cursor or not origin <= start < end <= duration:
            raise ValueError(f'Overlapping or invalid source interval at part {i}')
        path = Path(part['output']).resolve()
        size = native_size(path)
        if path.stem != f'part-{i:03}' or type(part['bytes']) is not int or size != part['bytes']:
            raise ValueError(f'Wrong part order or byte size at part {i}')
        # With no sample count, match the last indexed GOP too, so
        # an omitted part cannot masquerade as a held slide or short file.
        check_last = 'nb_frames' not in source or path.suffix.lower() == '.webm'
        intervals = '%+#1' + (f',{length / 1e6:.6f}%+#1' if check_last else '')
        info = probe(path, intervals)
        picture = video(info)
        if length != micros(media_duration(info)) or any(
                picture[k] != source[k] for k in ('codec_name', 'width', 'height')):
            raise ValueError(f'Media differs from split receipt or source at part {i}')
        part_tick = Fraction(picture['time_base'])
        if mux_tick is not None and part_tick != mux_tick:
            raise ValueError(f'Inconsistent split time base at part {i}')
        mux_tick = part_tick
        packets = info['packets']
        if (len(packets) != 1 + check_last or 'K' not in packets[0]['flags'] or
                packets[0]['pts'] != picture['start_pts'] or float(info['format']['start_time']) != 0):
            raise ValueError(f'Unverified local time origin at part {i}')
        # Only the splitter's priming pass moves a later GOP away from local zero.
        local = micros(float(picture['start_time']))
        if i > 1:
            if local != start - origin or local not in (0, min(start, 100_000)):
                raise ValueError(f'Incorrect preroll at part {i}')
            require_idr(path, picture['codec_name'])
        error = 'Unexplained overlap' if file_end > start else 'Source gap'
        anchors.append((origin + local, packets[0]['data_hash'], error, False))
        if check_last:
            last = round(packets[-1]['pts'] * mux_tick * 1_000_000)
            anchors.append((origin + last, packets[-1]['data_hash'], 'Source gap', True))
        else:
            frame_counts.append(int(picture['nb_frames']))
        # Never read beyond the file or count an overhang twice.
        file_end = origin + length
        available = min(end, file_end)
        if available <= start:
            raise ValueError(f'Source gap [{available / 1e6}, {end / 1e6}) at part {i}')
        if available < end:
            gaps.append([available / 1e6, end / 1e6])
        yield path, start, available, origin, min(duration, file_end)
        cursor = end
    if cursor != min(duration, file_end):
        raise ValueError(f'Source gap [{cursor / 1e6}, {duration / 1e6})')
    if cursor < duration:
        gaps.append([cursor / 1e6, duration / 1e6])
    if frame_counts and sum(frame_counts) != int(source['nb_frames']):
        raise ValueError('Source gap or duplicate pictures: split frame count differs from original')
    verify_timeline(media, original, duration, anchors, mux_tick)


def interval(left, right, origin):
    return dict(start=(left - origin) / 1e6, end=(right - origin) / 1e6,
                source_start=left / 1e6, source_end=right / 1e6)


def windows(a):
    span, resume = micros(a.window), micros(a.resume)
    if not span or a.limit < 1:
        raise ValueError('Choose a positive window and limit')
    path = a.media.resolve()
    if not a.receipt:
        native_size(path)
    info = probe(path)
    video(info)
    duration = micros(media_duration(info))
    if resume > duration:
        raise ValueError('Resume outside source')
    gaps, work = [], []
    if a.receipt:
        parts = course_parts(a.receipt, path, info, duration, gaps)
    else:
        verify_timeline(path, info, duration)
        parts = [(path, 0, duration, 0, duration)]
    total = remaining = 0
    for path, start, end, origin, tail in parts:
        count = (end - start + span - 1) // span
        total += count
        # Keep the original grid on resume, clipping just the first pending window.
        if resume >= end:
            continue
        first = max(0, (resume - start) // span)
        remaining += count - first
        for n in range(first, min(count, first + a.limit - len(work))):
            left = max(resume, start + n * span)
            right = min(end, start + (n + 1) * span)
            item = dict(path=str(path), **interval(left, right, origin))
            if right == end and tail > end:
                item['tail_overlap'] = interval(end, tail, origin)
            work.append(item)
    print(json.dumps(dict(duration_seconds=duration / 1e6, total_windows=total, remaining_windows=remaining,
                          windows=work, next_resume=work[-1]['source_end'] if work else None, gaps=gaps)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    descriptions = {
        windows: 'Plan local video_view windows in seconds and original [source_start, source_end) times. No uploads.',
        captions: 'Read VTT, SRT or JSON3 captions with 30-second anchors and gap markers.',
        frames: 'Make a timestamped sheet, using fast seeks for open or >180s windows.',
        still: 'Save clean full-resolution PNGs into a directory and print a JSON receipt.',
        clip: 'Cut an MP4 or M4A, or split by keyframe without re-encoding. Print a JSON receipt.',
    }
    for action, desc in descriptions.items():
        cmd = commands.add_parser(action.__name__, help=desc, description=desc)
        cmd.set_defaults(action=action)
        if action == windows:
            cmd.add_argument('media', type=Path, help='Original recording')
            cmd.add_argument('--receipt', type=Path, help='clip --split-mb JSON, run from the split working directory')
            cmd.add_argument('--window', type=float, default=60, help='Maximum window seconds (default: 60)')
            cmd.add_argument('--resume', type=float, default=0, help='First unreviewed original second (default: 0)')
            cmd.add_argument('--limit', type=int, default=1, help='How many upcoming windows to print (default: 1)')
            continue
        if action != captions:
            cmd.add_argument('media', type=Path)
            cmd.add_argument('--output', type=Path, required=True)
        if action != still:
            cmd.add_argument('--start', type=float, default=0, help='Start in local seconds (default: 0)')
        if action in (captions, frames):
            cmd.add_argument('--end', type=float, help='Exclusive end in local seconds')
        if action in (captions, clip):
            cmd.add_argument('--duration', type=float,
                             help='Source duration for tail gaps' if action == captions else 'Clip seconds (default: 60)')
        if action in (frames, still):
            cmd.add_argument('--source-origin', type=float, default=0, help='Add this offset to reported times')
        if action == captions:
            cmd.add_argument('file', type=Path)
            cmd.add_argument('--find', nargs='+')
            cmd.add_argument('--context', type=float, default=30, help='Seconds on either side of matches (default: 30)')
        elif action == frames:
            cmd.add_argument('--tiles', type=int, default=12, help='Maximum number of frames (default: 12)')
            cmd.add_argument('--size', type=int, help='Longest tile side (default: 320, or native crop up to 1280)')
            cmd.add_argument('--crop', nargs=4, type=int, metavar=('X', 'Y', 'W', 'H'), help='Displayed pixels')
            cmd.add_argument('--pair', nargs=4, type=int, metavar=('X', 'Y', 'W', 'H'), help='Second region beside crop')
            cmd.add_argument('--every-frame', action='store_true', help='Require all frames (<=180s, must fit --tiles)')
            cmd.add_argument('--format', choices=['jpeg', 'png'])
        elif action == still:
            cmd.add_argument('--times', type=float, nargs='+', required=True)
        else:
            cmd.add_argument('--audio-only', action='store_true')
            cmd.add_argument('--split-mb', type=float, help='Output directory of video GOPs or audio chunks up to MB (decimal)')
            cmd.add_argument('--max-bytes', type=int, help='Reject oversized output before publishing')
            cmd.add_argument('--height', type=int, help='Maximum even height in pixels (default: 720)')
            cmd.add_argument('--crf', type=int, default=26)
    a = parser.parse_args()
    try:
        for k, v in vars(a).items():
            if isinstance(v, float) and (v < 0 or not math.isfinite(v) or (k in ('duration', 'split_mb') and not v)):
                raise ValueError(f'Invalid {k}')
        if a.action in (captions, windows):
            return a.action(a)
        info = probe(a.media)
        duration = media_duration(info)
        if getattr(a, 'start', 0) >= duration:
            raise ValueError('Start outside media')
        with tempfile.TemporaryDirectory() as folder:
            a.action(a, Path(folder), info, duration)
    except (ValueError, TypeError, KeyError, OSError, ImportError, OverflowError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()
