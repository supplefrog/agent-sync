"""Rank inspection frames in a short, constant-rate preview. Never a quality gate."""
from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
import time
from fractions import Fraction
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from blender_review_image import lossless, save_review


def _decode(video, filters, width, height, count):
    cmd = ["ffmpeg", "-v", "error", "-xerror", "-nostdin", "-noautorotate", "-i", str(video),
           "-map", "0:v:0", "-vf", filters, "-fps_mode", "passthrough", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    raw = subprocess.check_output(cmd)
    if len(raw) != width * height * 3 * count:
        raise ValueError("Decoded frame count or dimensions changed")
    return np.frombuffer(raw, dtype=np.uint8).reshape(count, height, width, 3)


def probe(video):
    entries = "stream=width,height,avg_frame_rate,time_base:frame=best_effort_timestamp"
    info = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", entries, "-of", "json", str(video)]))
    stream = info["streams"][0]
    width, height = stream["width"], stream["height"]
    fps = Fraction(stream["avg_frame_rate"])
    pts = np.array([int(f["best_effort_timestamp"]) for f in info["frames"]])
    if not 5 <= len(pts) <= 600 or fps <= 0:
        raise ValueError("Use a 5–600 frame preview of one shot")
    period = float(1 / fps / Fraction(stream["time_base"]))
    if np.any(np.diff(pts) <= 0) or np.max(np.abs(pts - pts[0] - np.arange(len(pts)) * period)) > 1.01:
        raise ValueError("Use a constant-rate preview with no timestamp gaps")
    return width, height, len(pts), float(fps)


def preview(video):
    width, height, count, fps = probe(video)
    scale = min(1, 320 / width, 240 / height)
    w, h = max(1, round(width*scale)), max(1, round(height*scale))
    rgb = _decode(video, f"scale={w}:{h}:flags=area", w, h, count)
    return rgb, [width, height], fps


def _signature(rgb, size, fps):
    h = hashlib.sha256(memoryview(rgb))
    h.update(str((rgb.shape, size, fps)).encode())
    return h.hexdigest()


def _cached(video, digest, out, sha256):
    cache = out / "preview.npz"
    key = f"rgb-v1-{digest}"
    if cache.exists():
        with np.load(cache, allow_pickle=False) as z:
            if str(z["key"]) == key:
                rgb, size, fps = z["rgb"], z["size"].tolist(), float(z["fps"])
                if str(z["signature"]) != _signature(rgb, size, fps):
                    raise ValueError("Preview cache damaged. Use a fresh output directory")
                return rgb, size, fps, True
    rgb, size, fps = preview(video)
    if sha256(video) != digest:
        raise ValueError("Video changed during decode")
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        path = Path(tmp) / "preview.npz"
        np.savez(path, key=key, rgb=rgb, size=size, fps=fps, signature=_signature(rgb, size, fps))
        path.replace(cache)
    return rgb, size, fps, False


def activity(rgb, first):
    """Index by destination frame. Rank relative to nearby activity, not an assumed speed."""
    # Average spatially before comparing, to attenuate single-pixel grain.
    values = np.array([np.abs(np.subtract(b, a, dtype=np.int16)).mean() for a, b in zip(rgb, rgb[1:])])
    local = np.array([np.median(values[max(i-5, 0):i+6]) for i in range(len(values))])
    ratio = (values + .1) / (local + .1)
    holds = np.flatnonzero((ratio < .35) & (local > .5))
    return dict(quiet_steps=(holds + first + 1).tolist(),
                largest_relative_step=int(np.argmax(ratio)) + first + 1,
                peak_ratio=round(float(ratio.max()), 2),
                delta_rgb=values.round(4).tolist())


def paths(track):
    """Split each pixel step into subject motion and a residual from the camera."""
    rows = track["rows"]
    px = np.array([r["px"] for r in rows], dtype=float)
    subject = np.array([[0., 0.]] + [r["subject_dpx"] for r in rows[1:]]).cumsum(axis=0)
    return px, subject, px - subject


def summarize(scan):
    results = []
    for track in scan["tracks"]:
        rows = track["rows"]
        flags = [r["frame"] for p, r in zip(rows, rows[1:]) if p["hide_render"] != r["hide_render"]]
        item = {k: track[k] for k in ("object", "bone", "vertex") if track.get(k) is not None}
        item.update(index=len(results)+1, hide_changes=flags)
        if [r["frame"] for r in rows] != list(range(scan["first"], scan["last"]+1)):
            raise ValueError("Non-contiguous track")
        # Never join across a gap behind the lens. An off-screen point can still project.
        if all(r["px"] is not None for r in rows) and all(r["subject_dpx"] is not None for r in rows[1:]):
            screen, path, camera = paths(track)
            axis = int(np.ptp(path, axis=0).argmax())
            acceleration = np.linalg.norm(np.diff(path, n=2, axis=0), axis=1)
            peak = float(acceleration.max(initial=0.))
            item.update(screen_span_px=np.ptp(screen, axis=0).round(2).tolist(),
                        subject_span_px=np.ptp(path, axis=0).round(2).tolist(),
                        camera_span_px=np.ptp(camera, axis=0).round(2).tolist(),
                        major_axis="xy"[axis],
                        extrema=[int(scan["first"] + j) for j in (path[:, axis].argmin(), path[:, axis].argmax())],
                        peak_accel_px=round(peak, 3),
                        strongest_turn=scan["first"] + int(acceleration.argmax()) + 1 if peak > .001 else None)
        else:
            item["projection_gap"] = True
        results.append(item)
    return results


def _strip(frames, ids, first, fps):
    n, h, w, _ = frames.shape
    sheet = Image.new("RGB", (n * (w + 2) - 2, h + 24), "#14161b")
    draw = ImageDraw.Draw(sheet)
    for col, index in enumerate(ids):
        x = col * (w + 2)
        sheet.paste(Image.fromarray(frames[col]), (x, 24))
        label = f"f{first+index}" + (f"   {index/fps:.3f} s" if w >= 130 else "")
        draw.text((x + 3, 5), label, fill="white")
    return sheet


def _camera_offsets(scan, index, ids, center, size):
    """Translate the crop with the local camera drift, leaving the subject's motion in view."""
    if not scan or not 1 <= index <= len(scan["tracks"]):
        raise ValueError("--stabilize requires a 1-based track index from a paired motion scan")
    rows = scan["tracks"][index-1]["rows"][ids[0]:ids[-1]+1]
    if any(r["px"] is None for r in rows) or any(r["subject_dpx"] is None for r in rows[1:]):
        raise ValueError("Cannot stabilize across a projection gap")
    _, _, drift = paths({"rows": rows})
    return np.rint((drift - drift[center-ids[0]]) * size / np.array(scan["size"])).astype(int)


def run(args, sha256):
    t0 = time.perf_counter()
    video, out = Path(args.video).resolve(), Path(args.out).resolve()
    inputs = {Path(x).resolve() for x in (args.video, args.blend, args.scan) if x}
    if inputs & {(out / name).resolve() for name in ("preview.npz", "strip.png", "strip.jpg", "motion.json")}:
        raise ValueError("Keep inputs separate from the inspection output")
    out.mkdir(parents=True, exist_ok=True)
    digest = sha256(video)
    rgb, size, fps, hit = _cached(video, digest, out, sha256)
    scan = None
    if bool(args.scan) != bool(args.blend):
        raise ValueError("Supply --scan and its --blend together")
    if args.scan:
        raw_scan = Path(args.scan).read_bytes()
        scan = json.loads(raw_scan)
        if scan.get("mode") != "motion-scan" or scan["blend_sha256"] != sha256(Path(args.blend)):
            raise ValueError("Trace is from another scene revision")
        if scan.get("video_sha256") != digest:
            raise ValueError("Re-run motion-scan with --video for this exact preview")
        if abs(size[0] * scan["size"][1] / scan["size"][0] - size[1]) > 1:
            raise ValueError("Clip and scene have different aspect ratios")
        if scan["last"] - scan["first"] + 1 != len(rgb) or abs(scan["fps"] - fps) > .001:
            raise ValueError("Trace and clip must span the same frames at the same rate")
        if args.first is None or args.first != scan["first"]:
            raise ValueError("Explicit --first must match the scan's first Blender frame")
    first = 1 if args.first is None else args.first
    report = dict(video_sha256=digest, frames=len(rgb), first=first, fps=fps, size=size, cache_hit=hit,
                  activity=activity(rgb, first))
    if scan:
        report.update(tracks=summarize(scan), overlaps=scan["overlaps"], warnings=scan["warnings"],
                      scene_size=scan["size"],
                      blend_sha256=scan["blend_sha256"], scan_sha256=hashlib.sha256(raw_scan).hexdigest())
    steps = report["activity"]
    # Surface intersections and visibility changes deserve a look even if tiny on screen.
    candidates = [f for p in report.get("overlaps", []) for f in p["frames"][:1]]
    candidates += [f for t in report.get("tracks", []) for f in t["hide_changes"]]
    turns = [t for t in report.get("tracks", []) if t.get("strongest_turn") is not None]
    if turns:
        candidates.append(max(turns, key=lambda t: t["peak_accel_px"])["strongest_turn"])
    at = args.at if args.at is not None else (steps["quiet_steps"] or candidates or [steps["largest_relative_step"]])[0]
    if not first <= at < first + len(rgb):
        raise ValueError("Requested frame outside clip")
    start = min(max(0, at - first - 2), len(rgb) - 5)
    ids = list(range(start, start + 5))
    # The cache is a motion sensor, not review evidence. Decode only the five selected native frames.
    frames = rgb[start:start+5]
    if list(frames.shape[1:3]) != size[::-1]:
        frames = _decode(video, f"select='between(n,{start},{start+4})',format=rgb24", *size, 5)
    sheet = _strip(frames, ids, first, fps)
    if args.stabilize is not None and not args.crop:
        raise ValueError("--stabilize requires --crop")
    if args.crop:
        x, y, w, h = map(int, args.crop.split(","))
        if min(x, y) < 0 or min(w, h) < 1 or x+w > size[0] or y+h > size[1]:
            raise ValueError("Crop must fit source pixels (x,y,width,height)")
        if args.stabilize is not None:
            shifts = _camera_offsets(scan, args.stabilize, ids, at-first, size)
            if any(x+u < 0 or y+v < 0 or x+w+u > size[0] or y+h+v > size[1] for u, v in shifts):
                raise ValueError("Stabilized crop leaves frame; move the crop inward")
            report.update(stabilize=args.stabilize, camera_offsets_px=shifts.tolist())
            crops = np.stack([np.asarray(Image.fromarray(frame).crop((x+u, y+v, x+w+u, y+h+v)))
                              for frame, (u, v) in zip(frames, shifts)])
        else:
            crops = frames[:, y:y+h, x:x+w]
        detail = _strip(crops, ids, first, fps)
        joined = Image.new("RGB", (max(sheet.width, detail.width), sheet.height + detail.height), "#14161b")
        joined.paste(sheet)
        joined.paste(detail, (0, sheet.height))
        sheet = joined
    if sha256(video) != digest or (scan and sha256(Path(args.scan)) != report["scan_sha256"]):
        raise ValueError("Inputs changed during inspection")
    report.update(at=at, crop=args.crop, strip_frames=[first+i for i in ids])
    strip = save_review(sheet, out / "strip.jpg", exact=lossless(args))
    report["strip"] = str(strip)
    report["strip_sha256"] = sha256(strip)
    report["elapsed_sec"] = round(time.perf_counter()-t0, 3)
    (out / "motion.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
