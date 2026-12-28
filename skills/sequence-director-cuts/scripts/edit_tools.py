"""Local, read-only source checks and disposable viewing aids. No network or uploads."""
import argparse
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

import check_cuts

MIB = 1024 ** 2


def run(*args, graph=None, logs=False):
    result = subprocess.run(args, input=graph, capture_output=True, encoding="utf-8", errors="replace")
    if result.returncode:
        raise ValueError(result.stderr.strip() or f"{args[0]} failed")
    return result.stderr if logs else result.stdout


def ff(*args, **opts):
    return run("ffmpeg", "-nostdin", "-n", "-v", "info" if opts.get("logs") else "error",
               "-xerror", *args, **opts)


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def size(path):
    n = path.stat().st_size
    return dict(size_bytes=n, size_mib=n / MIB, exceeds_512_mib=n > 512 * MIB)


def guard(args, sources):
    roots = os.environ.get("VIDEO_PIPELINE_PROTECTED_ROOTS", "").split(os.pathsep)
    if args.protected_roots:
        for line in args.protected_roots.read_text(encoding="utf-8-sig").splitlines():
            value = line.strip()
            if value and not value.startswith("#"):
                roots.append(value)
    forbidden = [Path(r.strip()).resolve() for r in roots if r.strip()]
    for src in sources:
        forbidden.extend((src.absolute().parent.resolve(), src.resolve(strict=True).parent))
    paths = [(args.output, ".png" if args.command == "strip" else ".mp4")]
    if getattr(args, "map_output", None):
        paths.append((args.map_output, ".json"))
        if args.output in args.map_output.parents or args.map_output in args.output.parents:
            raise ValueError("output paths must be separate files")
    for path, ext in paths:
        if (not path.is_absolute() or str(path).startswith(("\\\\", "//")) or ".." in path.parts
                or path.suffix.lower() != ext or os.path.lexists(path)):
            raise ValueError(f"expected new absolute local {ext} output")
        for part in (path, *path.parents):
            if os.name == "nt" and (part.is_reserved() or ":" in part.name or part.name.endswith((" ", "."))):
                raise ValueError("invalid Windows path")
            try:
                attr = part.lstat()
            except FileNotFoundError:
                continue
            if (stat.S_ISLNK(attr.st_mode) or
                    getattr(attr, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise ValueError("linked output path")
        if any(path.resolve().is_relative_to(root) for root in forbidden):
            raise ValueError("output in source or protected directory")
    for path, _ in paths:
        path.parent.mkdir(parents=True, exist_ok=True)


def media(src):
    data = json.loads(run("ffprobe", "-v", "error", "-protocol_whitelist", "file", "-show_streams",
                          "-show_format", "-of", "json", src))
    def stream(kind):
        return next((s for s in data["streams"] if s["codec_type"] == kind), {})
    video, audio = stream("video"), stream("audio")
    duration = float(data["format"].get("duration", 0))
    if not video or not 0 < duration < math.inf:
        raise ValueError("missing video or finite duration")
    origin = float(data["format"].get("start_time", 0))
    container = data["format"]["format_name"].split(",")
    clock, fps, count, end = packet_timing(src, video, "v:0")
    video.update(clock=clock, verified_fps=fps, frame_count=count, origin=origin, container=container,
                 origin_pts=round(Fraction(str(origin)) / Fraction(video["time_base"])))
    if origin > 0 and {"matroska", "webm"}.intersection(container):
        # Matroska duration can be an absolute endpoint, not the playable span.
        audio_end = packet_timing(src, audio, "a:0")[-1] if audio else end
        if end is None or audio_end is None or max(end, audio_end) <= origin:
            raise ValueError("cannot verify offset container duration")
        duration = max(end, audio_end) - origin
    elif end is not None:
        duration = max(duration, end - origin)
    return video, audio, duration


def nominal(rate):
    # Recover NTSC from a rounded container rate. The packet grid must still verify it.
    ntsc = Fraction(round(rate * Fraction(1001, 1000)) * 1000, 1001)
    return ntsc if ntsc and abs(rate / ntsc - 1) < Fraction(1, 10**6) else rate


def packet_timing(src, stream, track):
    raw = run("ffprobe", "-v", "error", "-protocol_whitelist", "file", "-select_streams", track, "-show_entries",
              "packet=pts,pts_time,duration,duration_time", "-of", "csv=p=0", src)
    rows = (line.split(",") for line in raw.splitlines() if line.strip())
    try:
        packets = sorted((int(row[0]), int(row[2])) for row in rows)
    except (IndexError, ValueError):
        return "unverified", None, raw.count("\n"), None
    base = Fraction(stream["time_base"])
    end = float(max(p + d for p, d in packets) * base) if packets else None
    if track != "v:0" or len(packets) < 2:
        return "unverified", None, len(packets), end
    origin = packets[0][0]
    stream.setdefault("start_pts", origin)
    for value in dict.fromkeys((stream["avg_frame_rate"], stream["r_frame_rate"])):
        if value == "0/0" or Fraction(value) <= 0:
            continue
        rate = nominal(Fraction(value))
        step = float(1 / (rate * base))
        if all(abs(pts - origin - i * step) <= 0.500001 and abs(span - step) < 1
               for i, (pts, span) in enumerate(packets)):
            stream["grid_fps"] = rate
            label = f"{rate.numerator}/{rate.denominator}"
            return ("offset-cfr" if origin else "zero-based-cfr"), label, len(packets), end
        # Gaps can preserve the capture grid without establishing constant playback cadence.
        if step > 4 and all(abs(math.remainder(pts - origin, step)) <= 1.000001 for pts, _ in packets):
            stream["grid_fps"] = rate
    return "vfr", None, len(packets), end


def probe(src):
    v, a, duration = media(src)
    def seconds(stream, key):
        return float(stream[key]) if key in stream else None
    vs, aus = seconds(v, "start_time"), seconds(a, "start_time")
    video = {k: v.get(k) for k in ("width", "height", "time_base", "r_frame_rate", "avg_frame_rate",
                                   "clock", "verified_fps", "frame_count")}
    video.update(codec=v["codec_name"], start_time=vs)
    audio = dict(present=bool(a), codec=a.get("codec_name"), sample_rate=int(a["sample_rate"]) if a else None,
                 channels=a.get("channels"), start_time=aus, duration=seconds(a, "duration"),
                 av_start_offset=aus - vs if None not in (vs, aus) else None)
    return dict(sha256=digest(src), **size(src), video=video, audio=audio, duration=duration,
                limits="First streams only. Packet grid and count do not certify decoded pictures, sync or coverage.")


def verified(path, frames=None):
    ff("-threads", "1", "-i", path, "-map", "0:v:0", "-map", "0:a:0?", "-f", "null", "-")
    video, audio, duration = media(path)
    if frames is not None and (video["frame_count"] != frames or int(video.get("nb_frames", frames)) != frames):
        raise ValueError("preview frame count mismatch")
    return dict(duration=duration, decode_ok=True, has_audio=bool(audio), **size(path))


def display(video):
    # FFmpeg autorotates before filters. Size the square-pixel canvas in that orientation.
    sar = video.get("sample_aspect_ratio", "1:1")
    ratio = Fraction(sar.replace(":", "/")) if sar not in ("N/A", "0:1") else 1
    w, h = video["width"] * ratio, video["height"]
    angle = next((s["rotation"] for s in video.get("side_data_list", []) if "rotation" in s),
                 video.get("tags", {}).get("rotate", 0))
    if float(angle) % 90 or min(w, h) <= 0:
        raise ValueError("unsupported rotation or pixel aspect ratio")
    return (h, w) if float(angle) % 180 else (w, h)


def even(dims, scale):
    return tuple(2 * int(n * scale / 2) for n in dims)


def proxy(args, out):
    src = args.source
    v, a, duration = media(src)
    dims = display(v)
    w, h = even(dims, min(1, Fraction(args.short_side) / min(dims)))
    kb = min(8000, int(args.max_mib * MIB * 8 * .92 / duration / 1000) - (128 if a else 0))
    if kb < 400 or min(w, h) < 2:
        raise ValueError("insufficient proxy size budget")
    ff("-protocol_whitelist", "file", "-i", src, "-map", "0:v:0", "-map", "0:a:0?", "-vf", f"scale={w}:{h},setsar=1",
       "-fps_mode", "passthrough", "-enc_time_base:v", "demux", "-c:v", "libx264", "-preset", "veryfast",
       "-pix_fmt", "yuv420p", "-b:v", f"{kb}k", "-c:a", "aac", "-b:a", "128k", "-map_metadata", "-1",
       "-metadata", "comment=viewing-proxy-not-source", out)
    info = verified(out)
    if info["size_mib"] > args.max_mib:
        raise ValueError("proxy exceeds size budget")
    return dict(info, source_sha256=digest(src), proxy_sha256=digest(out), source_duration=duration,
                duration_delta_sec=info["duration"] - duration,
                warning="Viewing proxy only. Run strip and preview on the untouched original.")


def strip(args, out):
    src = args.source
    v, a, duration = media(src)
    t0, t1 = max(0, args.at - args.window / 2), min(duration, args.at + args.window / 2)
    if not (0 <= args.at <= duration and math.isfinite(args.window) and t1 > t0 and args.max_frames > 0):
        raise ValueError("invalid strip window")
    base = Fraction(v["time_base"])
    # Use one explicit file clock even when a pass maps only video. MPEG seeking can skip the needed GOP.
    seek = [] if {"mpegts", "mpeg"}.intersection(v["container"]) else ["-ss", f"{t0:.6f}"]
    inputs = ["-copyts", *seek, "-protocol_whitelist", "file", "-i", src]
    trim = (f"setpts=PTS-({v['origin_pts']}),trim=start_pts={math.ceil(t0/base-1e-7)}:"
            f"end_pts={math.floor(t1/base+1e-7)+1}")
    logs = ff(*inputs, "-map", "0:v:0", "-vf", trim + ",showinfo", "-f", "null", "-", logs=True)
    times = [float(int(p) * base) for p in re.findall(r"showinfo.*?\bn:\s*\d+\s+pts:\s*(-?\d+)", logs)]
    if not times:
        raise ValueError("no decoded frames in window")
    count = min(len(times), args.max_frames)
    indices = ([min(range(len(times)), key=lambda i: abs(times[i] - args.at))] if count == 1 else
               [round(i * (len(times) - 1) / (count - 1)) for i in range(count)])
    chosen = [times[i] for i in indices]
    select = "+".join(f"eq(n,{i})" for i in indices)
    graph = f"[0:v:0]{trim},select='{select}',scale=224:-2,setsar=1"
    font = r"fontfile='C\:/Windows/Fonts/consola.ttf':" if os.name == "nt" else ""
    for i, pts in enumerate(chosen):
        graph += (f",drawtext={font}text='{pts:.9f}':enable='eq(n,{i})':fontsize=16:x=4:y=h-24:"
                  "fontcolor=white:box=1:boxcolor=black@0.8")
    graph += f",tile={count}x1"
    if a:
        graph += (f"[pics];[0:a:0]asetpts=PTS-({v['origin']+t0:.9f})/TB,aresample=48000:async=1:first_pts=0,"
                  f"apad=whole_len={round((t1-t0)*48000)},atrim=end={t1-t0:.9f},"
                  f"showwavespic=s={224*count}x90:colors=cyan[wave];"
                  "[pics][wave]vstack=inputs=2")
    ff(*inputs, "-/filter_complex", "pipe:0", "-map", "[strip]", "-frames:v", "1", "-update", "1",
       out, graph=graph + "[strip]")
    return dict(source_sha256=digest(src), window_seconds=[t0, t1], frame_times=chosen,
                all_frames=count == len(times), has_audio=bool(a), output=str(args.output))


def plan_for(path):
    plan = check_cuts.load_plan(path)
    if isinstance(plan, dict):
        return plan
    (sha, fps, count), keep = plan
    src = dict(sha256=sha, clock="zero-based-cfr", fps=f"{fps.numerator}/{fps.denominator}", frames=count)
    return check_cuts.timeline(dict(version=2, sources={"source": src},
                                    clips=[dict(source_id="source", video=v) for v in keep]))


def bindings(args, plan):
    sources = plan["sources"]
    paths = {}
    for arg in args.source:
        key, sep, value = arg.partition("=")
        if len(sources) == 1 and (not sep or (key not in sources and Path(arg).is_file())):
            key, value = next(iter(sources)), arg
        if key not in sources or key in paths or not value:
            raise ValueError("expected unique source_id=path")
        path = Path(value).absolute()
        if digest(path) != sources[key]["sha256"]:
            raise ValueError(f"sha256 mismatch for {key}")
        paths[key] = path
    if paths.keys() != sources.keys() or not plan["clips"]:
        raise ValueError("need all declared sources and at least one clip")
    return paths


def tick(seconds, base):
    # A strip label is rounded to nine decimal places. Recover the exact tick on round-trip.
    position = Fraction(str(seconds)) / base
    nearest = round(position)
    return nearest if abs(position - nearest) * base <= Fraction(1, 10**9) else math.ceil(position)


def preview(args, out, plan, paths):
    ids = list(paths)
    inputs = [arg for path in paths.values() for arg in ("-protocol_whitelist", "file", "-i", path)]
    streams = {key: media(path) for key, path in paths.items()}
    for key, (v, _, duration) in streams.items():
        src = plan["sources"][key]
        tolerance = max(.05, 1 / Fraction(v["verified_fps"] or 30))
        if src["clock"] == "source-seconds" and src["duration"] > duration + tolerance:
            raise ValueError(f"declared duration exceeds media duration for {key}")
        if src["clock"] == "zero-based-cfr" and (
                v["clock"] != src["clock"] or Fraction(v["verified_fps"]) != Fraction(src["fps"])
                or v["frame_count"] != src["frames"]):
            raise ValueError(f"CFR declaration disagrees with packet grid for {key}")
    dims = {key: display(v) for key, (v, _, _) in streams.items()}
    first = dims[plan["clips"][0]["source_id"]]
    scale = 1 if args.preserve_resolution else min(1, Fraction(1920) / max(first), Fraction(1080) / min(first))
    w, h = even(first, scale)
    fps = min(60, max(Fraction(streams[c["source_id"]][0]["verified_fps"] or 60) for c in plan["clips"]))
    graph, tracks, clips = [], [], []
    total = plan["total_seconds"]
    for i, c in enumerate(plan["clips"]):
        key, aid = c["source_id"], c["audio_source_id"]
        video, audio = c["video_seconds"], c["audio_seconds"]
        start, end = c["output_video_seconds"]
        n = round(end * fps) - round(start * fps)
        if n < 1:
            raise ValueError("cut shorter than preview frame grid")
        if plan["sources"][key]["clock"] == "zero-based-cfr":
            rate = plan["sources"][key]["fps"]
            timing = (f"trim=start_frame={c['video'][0]}:end_frame={c['video'][1]},"
                      f"settb=AVTB,setpts=N/(({rate})*TB)")
            pad, rounding = end - start, "near"
        else:
            # Retain the picture already on screen at the in-point, even during a long hold.
            stream = streams[key][0]
            base = Fraction(stream["time_base"])
            lo, hi = (stream["origin_pts"] + tick(t, base) for t in video)
            if stream.get("grid_fps"):
                # Undo container quantization before resampling. Two AVTB ticks cover conversion
                # and setpts rounding so round=up never advances an on-grid picture a full slot.
                rate, first = stream["grid_fps"], stream["start_pts"] * base
                at_in = lo * base - first
                slot = round(at_in * rate) / rate
                if abs(at_in - slot) <= base:
                    at_in = slot
                timing = (f"trim=end_pts={hi},settb=AVTB,"
                          f"setpts='(round((PTS*TB-({float(first):.9f}))*({rate}))/({rate})"
                          f"-({float(at_in):.9f}))/TB-2'")
            else:
                slack = min(1, round(Fraction(1, 4) / (fps * base)))
                timing = f"trim=end_pts={hi},setpts=PTS-({lo + slack})"
            pad, rounding = video[1], "up"
        dw, dh = dims[key]
        sw, sh = even((dw, dh), min(Fraction(w) / dw, Fraction(h) / dh))
        graph.append(f"[{ids.index(key)}:v:0]{timing},tpad=stop_mode=clone:stop_duration={pad+1:.9f},"
                     f"fps={fps}:start_time=0:round={rounding},trim=end_frame={n},setpts=PTS-STARTPTS,"
                     f"scale={sw}:{sh},setsar=1,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,format=yuv420p[v{i}]")
        active = audio and streams[aid][1] and c["output_audio_seconds"][0] < total
        if active:
            at = c["output_audio_seconds"][0]
            length = audio[1] - audio[0]
            fade = min(length / 2, c["fade_ms"] / 1000)
            fades = (f"afade=t=in:d={fade:.9f},afade=t=out:st={length-fade:.9f}:d={fade:.9f}," if fade else "")
            # Seconds use file start; CFR slots use the start of video, possibly after audio preroll.
            origin = streams[aid][0]["origin"] if plan["sources"][aid]["clock"] == "source-seconds" else 0
            graph.append(f"[{ids.index(aid)}:a:0]asetpts=PTS-({origin:.9f})/TB,aresample=48000:async=1:first_pts=0,"
                         f"aformat=channel_layouts=stereo,atrim=start={audio[0]:.9f}:end={audio[1]:.9f},"
                         f"asetpts=PTS-STARTPTS,{fades}adelay={round(at*48000)}S:all=1[a{i}]")
            tracks.append(f"[a{i}]")
        clips.append(dict(source_id=key, audio_source_id=aid, source_video=video, source_audio=audio,
                          output_video=[start, end], output_audio=c["output_audio_seconds"] if active else None,
                          reuse=c["reuse"]))
    # Concat cannot infer the duration of a one-frame segment. Restore the common grid.
    graph.append("".join(f"[v{i}]" for i in range(len(clips))) +
                 f"concat=n={len(clips)}:v=1:a=0,setpts=N/(({fps})*TB)[v]")
    sound = []
    if tracks:
        graph.append("".join(tracks) + f"amix=inputs={len(tracks)}:duration=longest:dropout_transition=0:"
                     f"normalize=0,apad=whole_len={round(total*48000)},asetpts=N/SR/TB,atrim=end={total:.9f}[a]")
        sound = ["-map", "[a]", "-c:a", "aac", "-b:a", "160k"]
    ff("-copyts", *inputs, "-/filter_complex", "pipe:0", "-map", "[v]", *sound, "-c:v", "libx264", "-preset",
       "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-r", str(fps), "-map_metadata", "-1",
       "-map_chapters", "-1", "-movflags", "+faststart", out, graph=";".join(graph))
    info = verified(out, round(total * fps))
    if abs(info["duration"] - total) > .1 or info["has_audio"] != bool(tracks):
        raise ValueError("preview duration or audio mismatch")
    return dict(info, output=str(args.output), output_sha256=digest(out), expected_duration=total,
                clips=clips, joins=plan["joins_seconds"])


def execute(args):
    if args.command != "preview":
        args.source = args.source.absolute()
    if args.command == "probe":
        return probe(args.source)
    if args.command == "preview":
        plan = plan_for(args.timeline)
        paths = bindings(args, plan)
        guard(args, paths.values())
    else:
        guard(args, [args.source])
    # Publish only complete outputs. A hard link cannot clobber a concurrent writer.
    with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
        out = Path(tmp) / ("media" + args.output.suffix)
        if args.command == "preview":
            result = preview(args, out, plan, paths)
        else:
            result = (proxy if args.command == "proxy" else strip)(args, out)
        os.link(out, args.output)
    if getattr(args, "map_output", None):
        with args.map_output.open("x", encoding="utf-8") as f:
            json.dump(result, f)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("probe", "proxy", "strip", "preview"):
        cmd = commands.add_parser(name)
        if name != "probe":
            cmd.add_argument("--output", type=Path, required=True)
            cmd.add_argument("--protected-roots", type=Path)
        if name == "preview":
            cmd.add_argument("timeline", type=Path)
            cmd.add_argument("--source", action="append", required=True)
            cmd.add_argument("--map-output", type=Path)
            cmd.add_argument("--preserve-resolution", action="store_true")
        else:
            cmd.add_argument("source", type=Path)
        if name == "proxy":
            cmd.add_argument("--max-mib", type=float, default=480)
            cmd.add_argument("--short-side", type=int, default=720)
        if name == "strip":
            cmd.add_argument("--at", type=float, required=True)
            cmd.add_argument("--window", type=float, default=.8)
            cmd.add_argument("--max-frames", type=int, default=12)
    try:
        print(json.dumps(execute(parser.parse_args()), allow_nan=False))
    except (OSError, ValueError, OverflowError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
