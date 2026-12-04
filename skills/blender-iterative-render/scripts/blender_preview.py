"""Fast iterative Blender preview, interactive review HTML, and workspace hygiene helper."""
from __future__ import annotations

import argparse
import base64
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def _cli_args(argv: list[str]) -> list[str]:
    if "--" in argv:
        return argv[argv.index("--") + 1 :]
    return argv[1:]


def _natural_key(path: Path) -> tuple[int, int | str, str]:
    stem = path.stem
    if stem.isdigit():
        return (0, int(stem), path.name)
    m = re.search(r"(\d+)$", stem)
    if m:
        return (1, int(m.group(1)), path.name)
    return (2, stem.lower(), path.name)


def _parse_frames(spec: str) -> list[int]:
    frames: list[int] = []
    seen: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            lo_s, hi_s = part.split("-", 1)
            lo, hi = int(lo_s), int(hi_s)
            if lo > hi:
                raise ValueError(f"Invalid frame range {part!r}: start > end")
            seq = range(lo, hi + 1)
        else:
            seq = (int(part),)
        for f in seq:
            if f < 0:
                raise ValueError(f"Frame number must be >= 0: {f}")
            if f not in seen:
                seen.add(f)
                frames.append(f)
    if not frames:
        raise ValueError("No frames specified")
    return frames


def _parse_crop(spec: str, res_x: int, res_y: int) -> tuple[int, int, int, int]:
    parts = [int(v.strip()) for v in spec.split(",")]
    if len(parts) != 4:
        raise ValueError(f"Crop must be x,y,w,h (got {spec!r})")
    x, y, w, h = parts
    if w <= 0 or h <= 0 or x < 0 or y < 0 or x + w > res_x or y + h > res_y:
        raise ValueError(f"Crop {x},{y},{w},{h} out of bounds for {res_x}x{res_y}")
    return x, y, w, h


def _default_preview_current(bpy_mod) -> Path:
    fp = bpy_mod.data.filepath
    if not fp:
        return Path.cwd() / "preview" / "current"
    parent = Path(fp).resolve().parent
    base = parent.parent if parent.name.lower() in ("scene", "work", "scenes") else parent
    return base / "preview" / "current"


def _configure_temp_driver_caches() -> Path:
    cache_root = Path(tempfile.gettempdir()) / "blender-cycles-cache"
    for key in ("OPTIX_CACHE_PATH", "CUDA_CACHE_PATH"):
        sub = cache_root / key.lower()
        sub.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault(key, str(sub))
    return cache_root


def _require_bpy():
    try:
        import bpy  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "This subcommand must run inside Blender: "
            "blender --factory-startup -b <scene.blend> --python blender_preview.py -- <cmd>"
        ) from exc
    return bpy


def _set_engine(scene, engine_arg: str) -> str:
    if engine_arg == "auto":
        return scene.render.engine
    if engine_arg == "cycles":
        scene.render.engine = "CYCLES"
        return "CYCLES"
    if engine_arg == "workbench":
        scene.render.engine = "BLENDER_WORKBENCH"
        return "BLENDER_WORKBENCH"
    if engine_arg == "eevee":
        for candidate in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
            try:
                scene.render.engine = candidate
                return candidate
            except TypeError:
                continue
        raise RuntimeError("Neither BLENDER_EEVEE nor BLENDER_EEVEE_NEXT is supported")
    raise ValueError(f"Unsupported engine {engine_arg!r}")


def _set_cycles_device(bpy_mod, scene, device_arg: str) -> str:
    prefs = bpy_mod.context.preferences.addons["cycles"].preferences
    if device_arg == "cpu":
        scene.cycles.device = "CPU"
        return "CPU"
    backends = ("OPTIX", "CUDA") if device_arg == "auto" else (device_arg.upper(),)
    for backend in backends:
        try:
            prefs.compute_device_type = backend
            prefs.refresh_devices()
            matched = False
            for entry in prefs.devices:
                use = entry.type == backend
                entry.use = use
                matched = matched or use
            if matched:
                scene.cycles.device = "GPU"
                return backend
        except Exception:
            continue
    if device_arg in ("optix", "cuda"):
        raise RuntimeError(f"Requested Cycles GPU backend {device_arg.upper()} unavailable")
    scene.cycles.device = "CPU"
    return "CPU"


def _prepare_output_dir(out_dir: Path, save_before: bool, keep_existing: bool) -> Path | None:
    out_dir.mkdir(parents=True, exist_ok=True)
    existing = list(out_dir.glob("*.png"))
    before_dir: Path | None = None
    if save_before:
        before_dir = out_dir.parent / "before"
        before_dir.mkdir(parents=True, exist_ok=True)
        if existing:
            for stale in before_dir.glob("*.png"):
                stale.unlink()
            for png in existing:
                png.replace(before_dir / png.name)
    elif not keep_existing:
        for png in existing:
            png.unlink()
    return before_dir


def _configure_render(bpy_mod, args: argparse.Namespace) -> dict:
    _configure_temp_driver_caches()
    bpy_mod.context.preferences.filepaths.save_version = 0
    scene = bpy_mod.context.scene
    res_x = scene.render.resolution_x
    res_y = scene.render.resolution_y

    engine = _set_engine(scene, args.engine)
    device_used = "N/A"
    if engine == "CYCLES":
        device_used = _set_cycles_device(bpy_mod, scene, args.device)
        scene.cycles.samples = args.samples
        scene.cycles.use_denoising = not args.no_denoise
        scene.render.use_persistent_data = bool(getattr(args, "persistent_data", False))
        if scene.cycles.use_denoising and device_used == "OPTIX":
            try:
                scene.cycles.denoiser = "OPTIX"
            except (AttributeError, TypeError, ValueError):
                pass
        if getattr(args, "fast", False):
            scene.cycles.max_bounces = min(scene.cycles.max_bounces, 4)
            scene.cycles.diffuse_bounces = min(scene.cycles.diffuse_bounces, 2)
            scene.cycles.glossy_bounces = min(scene.cycles.glossy_bounces, 2)
            scene.cycles.transmission_bounces = min(scene.cycles.transmission_bounces, 4)
            scene.cycles.transparent_max_bounces = min(scene.cycles.transparent_max_bounces, 6)
            scene.cycles.volume_bounces = 0
            scene.cycles.use_adaptive_sampling = True
            scene.cycles.adaptive_threshold = max(scene.cycles.adaptive_threshold, 0.1)

    scene.render.resolution_percentage = args.scale
    scene.render.use_sequencer = False
    if args.compositor == "on":
        scene.render.use_compositing = True
    elif args.compositor == "off":
        scene.render.use_compositing = False

    if args.crop:
        x, y, w, h = _parse_crop(args.crop, res_x, res_y)
        scene.render.use_border = True
        scene.render.use_crop_to_border = True
        scene.render.border_min_x = x / res_x
        scene.render.border_max_x = (x + w) / res_x
        scene.render.border_min_y = (res_y - y - h) / res_y
        scene.render.border_max_y = (res_y - y) / res_y
    else:
        scene.render.use_border = False
        scene.render.use_crop_to_border = False

    if hasattr(scene.render.image_settings, "media_type"):
        scene.render.image_settings.media_type = "IMAGE"
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_depth = "8"
    scene.render.image_settings.compression = 0 if getattr(args, "fast", False) else 15

    return {
        "engine": engine,
        "device": device_used,
        "denoiser": getattr(scene.cycles, "denoiser", None) if (engine == "CYCLES" and scene.cycles.use_denoising) else None,
        "persistent_data": scene.render.use_persistent_data,
        "fast": bool(getattr(args, "fast", False)),
        "scale": args.scale,
        "samples": args.samples if engine == "CYCLES" else None,
        "crop": args.crop,
        "compositor": scene.render.use_compositing,
        "fps": round(scene.render.fps / scene.render.fps_base, 6),
    }


def _render_frames(bpy_mod, frames: list[int], out_dir: Path, emit_events: bool = False) -> list[str]:
    scene = bpy_mod.context.scene
    rendered: list[str] = []
    total = len(frames)
    for idx, frame in enumerate(frames, start=1):
        target = out_dir / f"{frame}.png"
        partial = out_dir / f".{frame}-partial.png"
        scene.frame_set(frame)
        scene.render.filepath = str(partial)
        try:
            bpy_mod.ops.render.render(write_still=True)
            partial.replace(target)
        finally:
            if partial.exists():
                partial.unlink(missing_ok=True)
        rendered.append(str(target))
        if emit_events:
            print(
                json.dumps({"event": "still_ready", "frame": frame, "path": str(target), "index": idx, "total": total}),
                flush=True,
            )
    return rendered


def cmd_inspect(args: argparse.Namespace) -> int:
    bpy_mod = _require_bpy()
    scene = bpy_mod.context.scene
    fp = Path(bpy_mod.data.filepath) if bpy_mod.data.filepath else None
    unpacked_images = [
        {"name": img.name, "filepath": img.filepath}
        for img in bpy_mod.data.images
        if not img.packed_file and img.source == "FILE"
    ]
    unpacked_sounds = [
        {"name": snd.name, "filepath": snd.filepath}
        for snd in bpy_mod.data.sounds
        if not snd.packed_file
    ]
    info = {
        "blender_version": bpy_mod.app.version_string,
        "filepath": str(fp) if fp else "",
        "file_size_mb": round(fp.stat().st_size / 1_048_576, 2) if fp and fp.is_file() else 0.0,
        "engine": scene.render.engine,
        "resolution": [
            scene.render.resolution_x,
            scene.render.resolution_y,
            scene.render.resolution_percentage,
        ],
        "fps": round(scene.render.fps / scene.render.fps_base, 4),
        "frame_range": [scene.frame_start, scene.frame_end, scene.frame_current],
        "cycles_samples": scene.cycles.samples if scene.render.engine == "CYCLES" else None,
        "use_compositing": scene.render.use_compositing,
        "view_transform": scene.view_settings.view_transform,
        "active_camera": scene.camera.name if scene.camera else None,
        "object_count": len(scene.objects),
        "images": {
            "total": len(bpy_mod.data.images),
            "packed": sum(1 for img in bpy_mod.data.images if img.packed_file is not None),
            "unpacked": unpacked_images,
        },
        "sounds": {
            "total": len(bpy_mod.data.sounds),
            "packed": sum(1 for snd in bpy_mod.data.sounds if snd.packed_file is not None),
            "unpacked": unpacked_sounds,
        },
        "libraries": [lib.filepath for lib in bpy_mod.data.libraries],
    }
    print(json.dumps(info, indent=2))
    return 0


def cmd_still(args: argparse.Namespace) -> int:
    bpy_mod = _require_bpy()
    frames = _parse_frames(args.frames)
    out_dir = Path(args.out).resolve() if args.out else _default_preview_current(bpy_mod)
    before_dir = _prepare_output_dir(out_dir, args.save_before, args.keep_existing)
    settings = _configure_render(bpy_mod, args)
    rendered = _render_frames(bpy_mod, frames, out_dir, emit_events=True)
    receipt = {
        "mode": "still",
        "out_dir": str(out_dir),
        "before_dir": str(before_dir) if before_dir else None,
        "frames": frames,
        "rendered_files": rendered,
        "settings": settings,
    }
    if args.receipt:
        Path(args.receipt).write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    print(json.dumps(receipt, indent=2))
    return 0


def _atomic_replace_clip(tmp_clip: Path, clip_out: Path, is_final: bool) -> Path | None:
    if not is_final:
        try:
            tmp_clip.replace(clip_out)
            return clip_out
        except PermissionError:
            tmp_clip.unlink(missing_ok=True)
            return None
    for attempt in range(4):
        try:
            tmp_clip.replace(clip_out)
            return clip_out
        except PermissionError:
            if attempt < 3:
                time.sleep(0.5)
    fallback = clip_out.with_name(f"{clip_out.stem}-latest{clip_out.suffix}")
    tmp_clip.replace(fallback)
    return fallback


def _encode_video_chunk(png_paths: list[str], chunk_out: Path, fps_in: float, fast: bool) -> None:
    crf = "21" if fast else "18"
    preset = "ultrafast" if fast else "fast"
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-f",
        "image2pipe",
        "-framerate",
        f"{fps_in:.6f}",
        "-c:v",
        "png",
        "-i",
        "pipe:0",
        "-vf",
        "pad=ceil(iw/2)*2:ceil(ih/2)*2,format=yuv420p",
        "-c:v",
        "libx264",
        "-crf",
        crf,
        "-preset",
        preset,
        "-video_track_timescale",
        "90000",
        str(chunk_out),
    ]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
        assert proc.stdin is not None
        for png_str in png_paths:
            proc.stdin.write(Path(png_str).read_bytes())
        proc.stdin.close()
        rc = proc.wait()
        if rc != 0:
            raise subprocess.CalledProcessError(rc, cmd)


def _publish_chunks(
    chunk_paths: list[Path],
    clip_out: Path,
    start: int,
    rendered_count: int,
    step: int,
    fps: float,
    audio_arg: str | None,
    is_final: bool,
) -> Path | None:
    clip_out.parent.mkdir(parents=True, exist_ok=True)
    concat_file = chunk_paths[0].parent / "chunks.txt"
    concat_lines = ["file '" + str(p.resolve()).replace("'", "'\\''") + "'" for p in chunk_paths]
    concat_file.write_text("\n".join(concat_lines) + "\n", encoding="utf-8")
    tmp_clip = clip_out.with_name(f".{clip_out.stem}-partial.mp4")

    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_file),
    ]
    if audio_arg:
        audio_path = Path(audio_arg).resolve()
        if not audio_path.is_file():
            raise FileNotFoundError(audio_path)
        ss = max(0.0, (start - 1) / fps)
        dur = (rendered_count * step) / fps
        cmd += ["-ss", f"{ss:.6f}", "-t", f"{dur:.6f}", "-i", str(audio_path), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest"]
    else:
        cmd += ["-map", "0:v:0", "-c:v", "copy"]
    cmd += ["-movflags", "+faststart", str(tmp_clip)]

    try:
        subprocess.run(cmd, check=True)
        return _atomic_replace_clip(tmp_clip, clip_out, is_final=is_final)
    finally:
        if tmp_clip.exists():
            tmp_clip.unlink(missing_ok=True)


def cmd_clip(args: argparse.Namespace) -> int:
    bpy_mod = _require_bpy()
    scene = bpy_mod.context.scene
    range_spec = (args.range or "full").strip()
    if range_spec.lower() == "full":
        start, end = int(scene.frame_start), int(scene.frame_end)
    else:
        if "-" not in range_spec:
            raise ValueError(f"--range must be start-end or 'full' (got {args.range!r})")
        lo_s, hi_s = range_spec.split("-", 1)
        start, end = int(lo_s), int(hi_s)
    if start < 0 or end < start or args.step < 1:
        raise ValueError(f"Invalid range/step: {args.range} step={args.step}")
    frames = list(range(start, end + 1, args.step))

    base_out_dir = Path(args.out).resolve() if args.out else _default_preview_current(bpy_mod)
    clip_out = Path(args.clip_out).resolve() if args.clip_out else (base_out_dir.parent / "clip.mp4")

    before_dir = None if args.delete_frames else _prepare_output_dir(base_out_dir, args.save_before, args.keep_existing)
    settings = _configure_render(bpy_mod, args)
    fps_in = settings["fps"] / args.step
    chunk_size = args.flush_every if args.flush_every > 0 else len(frames)
    chunks = [frames[i : i + chunk_size] for i in range(0, len(frames), chunk_size)]

    chunk_paths: list[Path] = []
    rendered_so_far = 0
    final_out = clip_out
    with tempfile.TemporaryDirectory(prefix="blender_chunks_") as chunks_dir_str:
        chunks_dir = Path(chunks_dir_str)
        for idx, chunk_frames in enumerate(chunks):
            is_final = idx == len(chunks) - 1
            if args.delete_frames:
                with tempfile.TemporaryDirectory(prefix="blender_clip_") as tmp_png_str:
                    chunk_pngs = _render_frames(bpy_mod, chunk_frames, Path(tmp_png_str))
                    chunk_mp4 = chunks_dir / f"chunk_{idx:04d}.mp4"
                    _encode_video_chunk(chunk_pngs, chunk_mp4, fps_in, getattr(args, "fast", False))
            else:
                chunk_pngs = _render_frames(bpy_mod, chunk_frames, base_out_dir)
                chunk_mp4 = chunks_dir / f"chunk_{idx:04d}.mp4"
                _encode_video_chunk(chunk_pngs, chunk_mp4, fps_in, getattr(args, "fast", False))
            chunk_paths.append(chunk_mp4)
            rendered_so_far += len(chunk_frames)

            actual_out = _publish_chunks(
                chunk_paths,
                clip_out,
                start,
                rendered_so_far,
                args.step,
                settings["fps"],
                args.audio,
                is_final=is_final,
            )
            if actual_out is not None:
                final_out = actual_out
                print(
                    json.dumps(
                        {
                            "event": "preview_updated",
                            "clip_out": str(actual_out),
                            "rendered": rendered_so_far,
                            "total": len(frames),
                            "frame_range_so_far": [frames[0], chunk_frames[-1]],
                            "final": is_final,
                        }
                    ),
                    flush=True,
                )
            else:
                print(
                    json.dumps(
                        {
                            "event": "preview_locked",
                            "clip_out": str(clip_out),
                            "rendered": rendered_so_far,
                            "total": len(frames),
                        }
                    ),
                    flush=True,
                )

    receipt = {
        "mode": "clip",
        "range": [start, end],
        "step": args.step,
        "flush_every": args.flush_every,
        "frames": frames,
        "out_dir": None if args.delete_frames else str(base_out_dir),
        "before_dir": str(before_dir) if before_dir else None,
        "frames_deleted": bool(args.delete_frames),
        "clip_out": str(final_out),
        "audio": str(Path(args.audio).resolve()) if args.audio else None,
        "settings": settings,
    }
    if args.receipt:
        Path(args.receipt).write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    print(json.dumps(receipt, indent=2))
    return 0


_HTML_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title>
<style>
  :root {
    --bg: #0f1116; --panel: #171a22; --border: #2a303d;
    --text: #e6e9ef; --muted: #939bb0; --accent: #5b9cf6;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: ui-sans-serif, system-ui, -apple-system, sans-serif;
         background: var(--bg); color: var(--text); display: grid;
         grid-template-columns: 1fr 310px; min-height: 100vh; }
  main { display: flex; flex-direction: column; min-width: 0; padding: 14px; gap: 10px; }
  header { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
  header h1 { font-size: 16px; margin: 0; font-weight: 600; }
  .pillbar { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
  button { background: #222734; color: var(--text); border: 1px solid var(--border);
           border-radius: 6px; padding: 5px 10px; cursor: pointer; font-size: 12px; }
  button:hover { border-color: var(--accent); }
  button.active { background: var(--accent); color: #08101c; border-color: var(--accent); font-weight: 600; }
  .stage { position: relative; flex: 1; background: #090b0f; border: 1px solid var(--border);
           border-radius: 8px; overflow: auto; display: flex; align-items: center; justify-content: center; min-height: 420px; }
  canvas#view { display: block; image-rendering: auto; }
  aside { background: var(--panel); border-left: 1px solid var(--border); padding: 14px;
          display: flex; flex-direction: column; gap: 12px; overflow-y: auto; }
  .group { border: 1px solid var(--border); border-radius: 8px; padding: 10px; display: flex; flex-direction: column; gap: 8px; }
  .group h2 { font-size: 12px; text-transform: uppercase; letter-spacing: .06em; color: var(--muted); margin: 0; }
  label.row { display: grid; grid-template-columns: 78px 1fr 44px; align-items: center; gap: 8px; font-size: 12px; }
  input[type=range] { width: 100%; accent-color: var(--accent); }
  .val { text-align: right; font-variant-numeric: tabular-nums; color: var(--muted); }
  canvas#curve { width: 100%; height: 170px; background: #0d1016; border: 1px solid var(--border); border-radius: 6px; cursor: crosshair; }
  .note { font-size: 11px; color: var(--muted); line-height: 1.4; }
  pre#jsonOut { margin: 0; font-size: 11px; background: #0d1016; border: 1px solid var(--border);
                border-radius: 6px; padding: 8px; overflow-x: auto; max-height: 120px; color: #b7c3d9; }
</style>
</head>
<body>
<main>
  <header>
    <h1>__TITLE__</h1>
    <div class="pillbar" id="framePills"></div>
  </header>
  <div class="pillbar">
    <button id="prevBtn" title="Left Arrow">Prev</button>
    <button id="nextBtn" title="Right Arrow">Next</button>
    <span class="note" id="frameInfo"></span>
    <span style="flex:1"></span>
    <span>Zoom:</span>
    <button class="zoomBtn active" data-z="1">1&times;</button>
    <button class="zoomBtn" data-z="1.5">1.5&times;</button>
    <button class="zoomBtn" data-z="2">2&times;</button>
  </div>
  <div class="stage">
    <canvas id="view"></canvas>
  </div>
</main>
<aside>
  <div class="group" id="compareGroup">
    <h2>Before / After</h2>
    <div class="pillbar">
      <button class="modeBtn active" data-m="split">Split</button>
      <button class="modeBtn" data-m="current">Current</button>
      <button class="modeBtn" data-m="before">Before</button>
    </div>
    <label class="row"><span>Wipe</span><input type="range" id="wipe" min="0" max="100" value="50"><span class="val" id="wipeVal">50%</span></label>
  </div>
  <div class="group">
    <h2>Tone &amp; Color</h2>
    <label class="row"><span>Exposure</span><input type="range" id="exposure" min="-2" max="2" step="0.05" value="0"><span class="val" id="exposureVal">0.00</span></label>
    <label class="row"><span>Contrast</span><input type="range" id="contrast" min="0.5" max="2" step="0.02" value="1"><span class="val" id="contrastVal">1.00</span></label>
    <label class="row"><span>Saturation</span><input type="range" id="saturation" min="0" max="2" step="0.02" value="1"><span class="val" id="saturationVal">1.00</span></label>
    <label class="row"><span>Gamma</span><input type="range" id="gamma" min="0.5" max="2.2" step="0.02" value="1"><span class="val" id="gammaVal">1.00</span></label>
  </div>
  <div class="group">
    <h2>Interactive Curve</h2>
    <div class="pillbar">
      <button class="chBtn active" data-ch="luma">Luma</button>
      <button class="chBtn" data-ch="r">Red</button>
      <button class="chBtn" data-ch="g">Green</button>
      <button class="chBtn" data-ch="b">Blue</button>
    </div>
    <canvas id="curve" width="260" height="170"></canvas>
    <div class="note">Drag any point to shape the curve. Double-click canvas to reset active channel.</div>
  </div>
  <div class="group">
    <h2>Parameters</h2>
    <div class="pillbar">
      <button id="copyBtn">Copy JSON</button>
      <button id="resetBtn">Reset All</button>
    </div>
    <pre id="jsonOut"></pre>
  </div>
</aside>
<script>
const FRAMES = __FRAMES_JSON__;
const defaultPts = () => [[0,0],[0.25,0.25],[0.5,0.5],[0.75,0.75],[1,1]];
const state = {
  idx: 0, zoom: 1, mode: "split", wipe: 0.5,
  exposure: 0, contrast: 1, saturation: 1, gamma: 1,
  ch: "luma",
  curves: { luma: defaultPts(), r: defaultPts(), g: defaultPts(), b: defaultPts() }
};
const loaded = [];
const view = document.getElementById("view");
const vctx = view.getContext("2d", { willReadFrequently: true });
const offA = document.createElement("canvas");
const offB = document.createElement("canvas");

function buildLut(pts) {
  const lut = new Uint8Array(256);
  for (let i = 0; i < 256; i++) {
    const x = i / 255;
    let y = x;
    for (let k = 0; k < pts.length - 1; k++) {
      const [x0, y0] = pts[k], [x1, y1] = pts[k + 1];
      if (x <= x1 || k === pts.length - 2) {
        const t = x1 > x0 ? Math.max(0, Math.min(1, (x - x0) / (x1 - x0))) : 0;
        y = y0 + t * (y1 - y0);
        break;
      }
    }
    lut[i] = Math.max(0, Math.min(255, Math.round(y * 255)));
  }
  return lut;
}

function gradeCanvas(img, target) {
  target.width = img.naturalWidth;
  target.height = img.naturalHeight;
  const ctx = target.getContext("2d", { willReadFrequently: true });
  ctx.drawImage(img, 0, 0);
  const im = ctx.getImageData(0, 0, target.width, target.height);
  const d = im.data;
  const gain = Math.pow(2, state.exposure);
  const c = state.contrast;
  const sat = state.saturation;
  const invG = 1 / state.gamma;
  const lutL = buildLut(state.curves.luma);
  const lutR = buildLut(state.curves.r);
  const lutG = buildLut(state.curves.g);
  const lutB = buildLut(state.curves.b);
  for (let i = 0; i < d.length; i += 4) {
    let r = (d[i] / 255) * gain;
    let g = (d[i + 1] / 255) * gain;
    let b = (d[i + 2] / 255) * gain;
    r = (r - 0.5) * c + 0.5;
    g = (g - 0.5) * c + 0.5;
    b = (b - 0.5) * c + 0.5;
    const lum = 0.2126 * r + 0.7152 * g + 0.0722 * b;
    r = lum + (r - lum) * sat;
    g = lum + (g - lum) * sat;
    b = lum + (b - lum) * sat;
    r = Math.pow(Math.max(0, Math.min(1, r)), invG);
    g = Math.pow(Math.max(0, Math.min(1, g)), invG);
    b = Math.pow(Math.max(0, Math.min(1, b)), invG);
    d[i]     = lutL[lutR[Math.round(r * 255)]];
    d[i + 1] = lutL[lutG[Math.round(g * 255)]];
    d[i + 2] = lutL[lutB[Math.round(b * 255)]];
  }
  ctx.putImageData(im, 0, 0);
}

function renderView() {
  const entry = loaded[state.idx];
  if (!entry || !entry.cur.complete) return;
  const hasBefore = Boolean(entry.bef && entry.bef.complete);
  document.getElementById("compareGroup").style.display = hasBefore ? "flex" : "none";
  gradeCanvas(entry.cur, offA);
  const w = offA.width, h = offA.height;
  view.width = w; view.height = h;
  view.style.width = Math.round(w * state.zoom) + "px";
  view.style.height = Math.round(h * state.zoom) + "px";
  if (!hasBefore || state.mode === "current") {
    vctx.drawImage(offA, 0, 0);
  } else if (state.mode === "before") {
    gradeCanvas(entry.bef, offB);
    vctx.drawImage(offB, 0, 0);
  } else {
    gradeCanvas(entry.bef, offB);
    const cut = Math.round(w * state.wipe);
    vctx.drawImage(offB, 0, 0);
    if (cut < w) {
      vctx.save();
      vctx.beginPath();
      vctx.rect(cut, 0, w - cut, h);
      vctx.clip();
      vctx.drawImage(offA, 0, 0);
      vctx.restore();
    }
    vctx.strokeStyle = "rgba(255,255,255,0.85)";
    vctx.lineWidth = 2;
    vctx.beginPath(); vctx.moveTo(cut, 0); vctx.lineTo(cut, h); vctx.stroke();
  }
  document.getElementById("frameInfo").textContent =
    `${FRAMES[state.idx].name} (${w}x${h})` + (hasBefore ? " · before/after ready" : " · current only");
  document.getElementById("jsonOut").textContent = JSON.stringify({
    frame: FRAMES[state.idx].name,
    exposure: state.exposure, contrast: state.contrast,
    saturation: state.saturation, gamma: state.gamma,
    curves: state.curves
  }, null, 2);
}

const curveCanvas = document.getElementById("curve");
const cctx = curveCanvas.getContext("2d");
const chColors = { luma: "#e6e9ef", r: "#ef6c6c", g: "#66d18f", b: "#6ea8fe" };
function drawCurve() {
  const W = curveCanvas.width, H = curveCanvas.height, pad = 12;
  cctx.clearRect(0, 0, W, H);
  cctx.strokeStyle = "#242a36"; cctx.lineWidth = 1;
  for (let i = 1; i < 4; i++) {
    const gx = pad + (W - 2 * pad) * (i / 4);
    const gy = pad + (H - 2 * pad) * (i / 4);
    cctx.beginPath(); cctx.moveTo(gx, pad); cctx.lineTo(gx, H - pad); cctx.stroke();
    cctx.beginPath(); cctx.moveTo(pad, gy); cctx.lineTo(W - pad, gy); cctx.stroke();
  }
  const pts = state.curves[state.ch];
  cctx.strokeStyle = chColors[state.ch]; cctx.lineWidth = 2;
  cctx.beginPath();
  pts.forEach(([x, y], idx) => {
    const px = pad + x * (W - 2 * pad), py = H - pad - y * (H - 2 * pad);
    idx === 0 ? cctx.moveTo(px, py) : cctx.lineTo(px, py);
  });
  cctx.stroke();
  pts.forEach(([x, y]) => {
    const px = pad + x * (W - 2 * pad), py = H - pad - y * (H - 2 * pad);
    cctx.fillStyle = chColors[state.ch];
    cctx.beginPath(); cctx.arc(px, py, 4.5, 0, Math.PI * 2); cctx.fill();
  });
}

let dragging = -1;
function canvasToNorm(ev) {
  const rect = curveCanvas.getBoundingClientRect(), pad = 12;
  const sx = (ev.clientX - rect.left) * (curveCanvas.width / rect.width);
  const sy = (ev.clientY - rect.top) * (curveCanvas.height / rect.height);
  return [
    Math.max(0, Math.min(1, (sx - pad) / (curveCanvas.width - 2 * pad))),
    Math.max(0, Math.min(1, (curveCanvas.height - pad - sy) / (curveCanvas.height - 2 * pad)))
  ];
}
curveCanvas.addEventListener("mousedown", (ev) => {
  const [nx, ny] = canvasToNorm(ev);
  const pts = state.curves[state.ch];
  let best = -1, bestD = 0.09;
  pts.forEach(([x, y], i) => {
    const d = Math.hypot(x - nx, y - ny);
    if (d < bestD) { best = i; bestD = d; }
  });
  dragging = best;
});
window.addEventListener("mousemove", (ev) => {
  if (dragging < 0) return;
  const [nx, ny] = canvasToNorm(ev);
  const pts = state.curves[state.ch];
  const minX = dragging === 0 ? 0 : dragging === pts.length - 1 ? 1 : pts[dragging - 1][0] + 0.02;
  const maxX = dragging === 0 ? 0 : dragging === pts.length - 1 ? 1 : pts[dragging + 1][0] - 0.02;
  pts[dragging] = [Math.round(Math.max(minX, Math.min(maxX, nx)) * 100) / 100, Math.round(ny * 100) / 100];
  drawCurve(); renderView();
});
window.addEventListener("mouseup", () => { dragging = -1; });
curveCanvas.addEventListener("dblclick", () => {
  state.curves[state.ch] = defaultPts();
  drawCurve(); renderView();
});

const pills = document.getElementById("framePills");
FRAMES.forEach((item, idx) => {
  const cur = new Image(); cur.onload = () => { if (idx === state.idx) renderView(); }; cur.src = item.current;
  let bef = null;
  if (item.before) { bef = new Image(); bef.onload = () => { if (idx === state.idx) renderView(); }; bef.src = item.before; }
  loaded.push({ cur, bef });
  const b = document.createElement("button");
  b.textContent = item.name;
  if (idx === 0) b.classList.add("active");
  b.onclick = () => selectFrame(idx);
  pills.appendChild(b);
});

function selectFrame(idx) {
  state.idx = (idx + FRAMES.length) % FRAMES.length;
  Array.from(pills.children).forEach((b, i) => b.classList.toggle("active", i === state.idx));
  renderView();
}
document.getElementById("prevBtn").onclick = () => selectFrame(state.idx - 1);
document.getElementById("nextBtn").onclick = () => selectFrame(state.idx + 1);
window.addEventListener("keydown", (ev) => {
  if (ev.key === "ArrowLeft") selectFrame(state.idx - 1);
  if (ev.key === "ArrowRight") selectFrame(state.idx + 1);
});

document.querySelectorAll(".zoomBtn").forEach((b) => b.onclick = () => {
  state.zoom = parseFloat(b.dataset.z);
  document.querySelectorAll(".zoomBtn").forEach((x) => x.classList.toggle("active", x === b));
  renderView();
});
document.querySelectorAll(".modeBtn").forEach((b) => b.onclick = () => {
  state.mode = b.dataset.m;
  document.querySelectorAll(".modeBtn").forEach((x) => x.classList.toggle("active", x === b));
  renderView();
});
document.querySelectorAll(".chBtn").forEach((b) => b.onclick = () => {
  state.ch = b.dataset.ch;
  document.querySelectorAll(".chBtn").forEach((x) => x.classList.toggle("active", x === b));
  drawCurve();
});

document.getElementById("wipe").oninput = (e) => {
  state.wipe = e.target.value / 100;
  document.getElementById("wipeVal").textContent = e.target.value + "%";
  renderView();
};
["exposure", "contrast", "saturation", "gamma"].forEach((id) => {
  document.getElementById(id).oninput = (e) => {
    state[id] = parseFloat(e.target.value);
    document.getElementById(id + "Val").textContent = state[id].toFixed(2);
    renderView();
  };
});
document.getElementById("resetBtn").onclick = () => {
  state.exposure = 0; state.contrast = 1; state.saturation = 1; state.gamma = 1;
  state.curves = { luma: defaultPts(), r: defaultPts(), g: defaultPts(), b: defaultPts() };
  [["exposure", "0.00", 0], ["contrast", "1.00", 1], ["saturation", "1.00", 1], ["gamma", "1.00", 1]].forEach(([id, txt, val]) => {
    document.getElementById(id).value = val;
    document.getElementById(id + "Val").textContent = txt;
  });
  drawCurve(); renderView();
};
document.getElementById("copyBtn").onclick = async () => {
  try { await navigator.clipboard.writeText(document.getElementById("jsonOut").textContent); } catch {}
};
drawCurve();
</script>
</body>
</html>
"""


def _png_data_uri(path: Path) -> str:
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def cmd_compare_html(args: argparse.Namespace) -> int:
    current_dir = Path(args.current).resolve()
    if not current_dir.is_dir():
        raise FileNotFoundError(current_dir)
    before_dir = Path(args.before).resolve() if args.before else (current_dir.parent / "before")
    has_before = before_dir.is_dir()

    pngs = sorted(current_dir.glob("*.png"), key=_natural_key)
    if not pngs:
        raise RuntimeError(f"No PNG files found in {current_dir}")

    items = []
    for p in pngs:
        entry = {"name": p.name, "current": _png_data_uri(p)}
        bp = before_dir / p.name if has_before else None
        if bp and bp.is_file():
            entry["before"] = _png_data_uri(bp)
        items.append(entry)

    out_html = Path(args.out).resolve() if args.out else (current_dir.parent / "review.html")
    out_html.parent.mkdir(parents=True, exist_ok=True)
    rendered = _HTML_TEMPLATE.replace("__TITLE__", html.escape(args.title)).replace(
        "__FRAMES_JSON__", json.dumps(items)
    )
    out_html.write_text(rendered, encoding="utf-8")
    print(json.dumps({"html": str(out_html), "frames": len(items), "has_before_matches": any("before" in i for i in items)}, indent=2))
    return 0


def _dir_size_bytes(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def _is_env_path(path: Path) -> bool:
    return any(part.lower().endswith(("env", "venv")) or part == "site-packages" for part in path.parts)


def cmd_clean(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    if not root.is_dir():
        raise FileNotFoundError(root)

    files = [p for p in root.rglob("*") if p.is_file()]
    total_bytes = sum(p.stat().st_size for p in files)

    blend_files = [
        {"path": str(p.relative_to(root)), "mb": round(p.stat().st_size / 1_048_576, 2)}
        for p in files
        if p.suffix.lower() == ".blend" and not _is_env_path(p.relative_to(root))
    ]
    working_blends = [b for b in blend_files if Path(b["path"]).parts[0].lower() != "outputs"]

    backup_blends = [
        p for p in files
        if re.fullmatch(r"\.blend\d+", p.suffix.lower()) and not _is_env_path(p.relative_to(root))
    ]
    optix_files = [p for p in files if p.name.lower().startswith("optix7cache.db")]
    pycache_dirs = [
        p for p in root.rglob("__pycache__") if p.is_dir() and not _is_env_path(p.relative_to(root))
    ]
    preview_dirs = [p for p in root.rglob("preview") if p.is_dir() and not _is_env_path(p.relative_to(root))]

    removed: list[str] = []
    if args.apply:
        for p in backup_blends + optix_files:
            if p.exists():
                p.unlink()
                removed.append(str(p.relative_to(root)))
        for d in pycache_dirs:
            if d.exists():
                shutil.rmtree(d)
                removed.append(str(d.relative_to(root)))
        if args.prune_preview:
            for d in preview_dirs:
                if d.exists():
                    shutil.rmtree(d)
                    removed.append(str(d.relative_to(root)))

    warnings: list[str] = []
    if len(working_blends) > 2:
        warnings.append(f"{len(working_blends)} working .blend files outside outputs/ (cap is 2: working.blend + prev.blend)")
    if backup_blends and not args.apply:
        warnings.append(f"{len(backup_blends)} Blender backup file(s) (.blend1/.blend2) found")
    if optix_files and not args.apply:
        warnings.append(f"{len(optix_files)} optix7cache.db* file(s) found inside project")

    report = {
        "root": str(root),
        "mode": "apply" if args.apply else "check",
        "total_files": len(files),
        "total_mb": round(total_bytes / 1_048_576, 2),
        "blend_files": blend_files,
        "working_blend_count": len(working_blends),
        "backup_blends": [str(p.relative_to(root)) for p in backup_blends],
        "optix_cache_files": [str(p.relative_to(root)) for p in optix_files],
        "pycache_dirs": [str(p.relative_to(root)) for p in pycache_dirs],
        "preview_dirs": [
            {"path": str(d.relative_to(root)), "mb": round(_dir_size_bytes(d) / 1_048_576, 2)}
            for d in preview_dirs
        ],
        "removed": removed,
        "warnings": warnings,
    }
    print(json.dumps(report, indent=2))
    return 0


def _add_render_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--out", help="Output PNG directory (default: preview/current)")
    parser.add_argument("--save-before", action="store_true", help="Move existing out/*.png to sibling before/")
    parser.add_argument("--keep-existing", action="store_true", help="Keep existing PNGs in --out")
    parser.add_argument("--engine", default="auto", choices=("auto", "cycles", "eevee", "workbench"))
    parser.add_argument("--scale", type=int, default=50, help="Resolution percentage (default: 50)")
    parser.add_argument("--samples", type=int, default=8, help="Cycles samples (default: 8)")
    parser.add_argument("--device", default="auto", choices=("auto", "optix", "cuda", "cpu"))
    parser.add_argument("--crop", help="Top-left pixel crop at native res: x,y,w,h")
    parser.add_argument("--compositor", default="keep", choices=("keep", "on", "off"))
    parser.add_argument("--no-denoise", action="store_true", help="Disable Cycles denoising")
    parser.add_argument("--fast", action="store_true", help="Preview speedups: lower Cycles bounces, adaptive threshold 0.1, PNG compression=0, ultrafast encode")
    parser.add_argument("--persistent-data", action="store_true", help="Enable Blender persistent render data across frames (opt-in; can OOM 6-8 GB GPUs on animated GeoNodes)")
    parser.add_argument("--receipt", help="Optional JSON receipt output path")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_inspect = sub.add_parser("inspect", help="Print scene summary JSON without rendering")
    p_inspect.set_defaults(func=cmd_inspect)

    p_still = sub.add_parser("still", help="Render targeted keyframes or border crops")
    p_still.add_argument("--frames", required=True, help="Comma-separated frames or ranges, e.g. 1,569,573-577")
    _add_render_flags(p_still)
    p_still.set_defaults(func=cmd_still)

    p_clip = sub.add_parser("clip", help="Render a short or full frame window and encode clip.mp4")
    p_clip.add_argument("--range", default="full", help="Inclusive frame range start-end, or 'full' for entire scene timeline (default: full)")
    p_clip.add_argument("--step", type=int, default=1, help="Frame step (default: 1)")
    p_clip.add_argument("--clip-out", help="Output MP4 path (default: sibling clip.mp4)")
    p_clip.add_argument("--audio", help="Optional audio WAV/file aligned to scene timeline")
    p_clip.add_argument("--delete-frames", action="store_true", help="Render frames in a temp directory and delete them after encoding the MP4")
    p_clip.add_argument("--flush-every", type=int, default=24, help="Progressively update the output MP4 every N rendered frames (0 = encode once at end; default: 24)")
    _add_render_flags(p_clip)
    p_clip.set_defaults(func=cmd_clip)

    p_html = sub.add_parser("compare-html", help="Build standalone interactive before/after review HTML")
    p_html.add_argument("--current", required=True, help="Directory of current preview PNGs")
    p_html.add_argument("--before", help="Optional directory of before preview PNGs")
    p_html.add_argument("--out", help="Output HTML path (default: sibling review.html)")
    p_html.add_argument("--title", default="Blender Preview Review", help="Page title")
    p_html.set_defaults(func=cmd_compare_html)

    p_clean = sub.add_parser("clean", help="Audit or prune Blender backup/cache clutter")
    p_clean.add_argument("--root", required=True, help="Project root directory")
    mode = p_clean.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Report clutter without deleting (default)")
    mode.add_argument("--apply", action="store_true", help="Delete .blendN backups, optix caches, and __pycache__")
    p_clean.add_argument("--prune-preview", action="store_true", help="With --apply, also remove preview/ directories")
    p_clean.set_defaults(func=cmd_clean)

    return parser


def main() -> int:
    args = build_parser().parse_args(_cli_args(sys.argv))
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
