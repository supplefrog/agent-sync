"""Fast iterative Blender inspection, anti-regression diff-audit, lookdev preview, VRAM-safe clip streaming, and hygiene helper."""
from __future__ import annotations

import argparse
import copy
import fnmatch
import importlib.util
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

# Ensure sibling helper modules import reliably under `blender --factory-startup --python ...`
_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import blender_assets  # noqa: E402
import blender_audit  # noqa: E402
import blender_review_html  # noqa: E402


GPU_FAULT_PATTERNS = (
    "out of memory in cuda",
    "cuda_error_out_of_memory",
    "illegal address in cuda queue",
    "illegal memory access was encountered",
    "optix_error",
    "cuda_error_",
    "failed to allocate",
)


def _cli_args(argv: list[str]) -> list[str]:
    if "--" in argv:
        return argv[argv.index("--") + 1 :]
    return argv[1:]


def _in_blender() -> bool:
    try:
        import bpy  # type: ignore  # noqa: F401
        return True
    except ImportError:
        return False


def _require_bpy():
    try:
        import bpy  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "This subcommand requires Blender (either pass --blend <scene.blend> from Python, "
            "or run: blender --factory-startup -b <scene.blend> --python blender_preview.py -- <cmd>)"
        ) from exc
    return bpy


def _version_sort_key(path: Path) -> tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", str(path))]
    return tuple(nums) if nums else (0,)


def find_blender_executable(explicit: str | None = None) -> str:
    """Locate Blender binary automatically across Windows, macOS, and Linux."""
    if explicit:
        p = Path(explicit)
        if p.is_file():
            return str(p.resolve())
        found = shutil.which(explicit)
        if found:
            return found
        raise FileNotFoundError(f"Specified Blender executable not found: {explicit}")

    if _in_blender():
        import bpy  # type: ignore
        if getattr(bpy.app, "binary_path", None):
            return str(bpy.app.binary_path)

    for env_key in ("BLENDER_BIN", "BLENDER_PATH", "BLENDER_EXE"):
        ev = os.environ.get(env_key)
        if ev and Path(ev).is_file():
            return str(Path(ev).resolve())

    on_path = shutil.which("blender")
    if on_path:
        return on_path

    candidates: list[Path] = []
    if sys.platform == "win32":
        roots = [
            Path(r"C:\Program Files\Blender Foundation"),
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Blender Foundation",
            Path.home() / "scoop" / "apps" / "blender",
        ]
        for root in roots:
            if root.is_dir():
                candidates.extend(root.glob("*/blender.exe"))
                candidates.extend(root.glob("blender.exe"))
    elif sys.platform == "darwin":
        mac = Path("/Applications/Blender.app/Contents/MacOS/Blender")
        if mac.is_file():
            candidates.append(mac)
    else:
        for lp in ("/usr/bin/blender", "/usr/local/bin/blender", "/snap/bin/blender"):
            if Path(lp).is_file():
                candidates.append(Path(lp))

    candidates = [c.resolve() for c in candidates if c.is_file()]
    if candidates:
        candidates.sort(key=_version_sort_key, reverse=True)
        return str(candidates[0])

    raise FileNotFoundError(
        "Could not locate Blender executable. Pass --blender <path>, set BLENDER_BIN, or add blender to PATH."
    )


def _run_self_in_blender(
    blender_bin: str,
    blend_path: Path | None,
    sub_args: list[str],
    capture_output: bool = False,
) -> subprocess.CompletedProcess:
    cmd = [blender_bin, "--factory-startup", "-b"]
    if blend_path is not None:
        cmd.append(str(blend_path.resolve()))
    cmd += ["--python-exit-code", "7", "--python", str(Path(__file__).resolve()), "--", *sub_args]
    env = _worker_env()
    return subprocess.run(cmd, env=env, capture_output=capture_output, text=True, check=False)


def _worker_env() -> dict[str, str]:
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    cache_root = _configure_temp_driver_caches()
    env.setdefault("OPTIX_CACHE_PATH", str(cache_root / "optix_cache_path"))
    env.setdefault("CUDA_CACHE_PATH", str(cache_root / "cuda_cache_path"))
    return env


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


def _default_preview_base(blend_path: Path | None) -> Path:
    if not blend_path:
        return Path.cwd() / "preview"
    parent = blend_path.resolve().parent
    base = parent.parent if parent.name.lower() in ("scene", "work", "scenes", "outputs") else parent
    return base / "preview"


def _default_preview_current(bpy_mod) -> Path:
    fp = Path(bpy_mod.data.filepath) if bpy_mod.data.filepath else None
    return _default_preview_base(fp) / "current"


def _configure_temp_driver_caches() -> Path:
    cache_root = Path(tempfile.gettempdir()) / "blender-cycles-cache"
    for key in ("OPTIX_CACHE_PATH", "CUDA_CACHE_PATH"):
        sub = cache_root / key.lower()
        sub.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault(key, str(sub))
    return cache_root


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
        if scene.cycles.use_denoising:
            if device_used == "OPTIX":
                try:
                    scene.cycles.denoiser = "OPTIX"
                except (AttributeError, TypeError, ValueError):
                    pass
            elif device_used == "CPU":
                try:
                    scene.cycles.denoiser = "OPENIMAGEDENOISE"
                except (AttributeError, TypeError, ValueError):
                    pass
        if getattr(args, "safe_bvh", False):
            try:
                scene.cycles.debug_bvh_type = "STATIC_BVH"
                scene.cycles.debug_use_spatial_splits = False
                scene.cycles.debug_use_texture_cache_eviction = False
            except Exception:
                pass
            scene.cycles.use_auto_tile = bool(getattr(args, "tile_size", 0))
            if getattr(args, "tile_size", 0):
                scene.cycles.tile_size = int(args.tile_size)
            scene.render.use_persistent_data = False
        elif getattr(args, "tile_size", 0):
            scene.cycles.use_auto_tile = True
            scene.cycles.tile_size = int(args.tile_size)
        if getattr(args, "fast", False):
            scene.cycles.max_bounces = min(scene.cycles.max_bounces, 4)
            scene.cycles.diffuse_bounces = min(scene.cycles.diffuse_bounces, 2)
            scene.cycles.glossy_bounces = min(scene.cycles.glossy_bounces, 2)
            scene.cycles.transmission_bounces = min(scene.cycles.transmission_bounces, 4)
            scene.cycles.transparent_max_bounces = min(scene.cycles.transparent_max_bounces, 6)
            scene.cycles.volume_bounces = 0
            scene.cycles.use_adaptive_sampling = True
            scene.cycles.adaptive_threshold = max(scene.cycles.adaptive_threshold, 0.1)
    elif engine in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT") and getattr(args, "fast", False):
        if hasattr(scene, "eevee") and hasattr(scene.eevee, "taa_render_samples"):
            scene.eevee.taa_render_samples = min(int(scene.eevee.taa_render_samples), max(4, int(args.samples)))

    scene.render.resolution_percentage = args.scale
    scene.render.use_sequencer = False
    if args.compositor == "on":
        scene.render.use_compositing = True
    elif args.compositor == "off":
        scene.render.use_compositing = False
    elif args.compositor == "keep" and getattr(args, "fast", False) and engine in ("BLENDER_WORKBENCH", "BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
        # Playblast speed win: skip heavy compositor stacks unless explicitly turned on
        scene.render.use_compositing = False

    crop_spec = getattr(args, "crop", None)
    crop_center = getattr(args, "crop_center", None)
    if crop_center is not None and not crop_spec:
        frac = float(crop_center)
        if not (0.1 <= frac <= 1.0):
            raise ValueError(f"--crop-center must be in [0.1, 1.0] (got {frac})")
        w = max(16, int(round(res_x * frac)))
        h = max(16, int(round(res_y * frac)))
        x = (res_x - w) // 2
        y = (res_y - h) // 2
        crop_spec = f"{x},{y},{w},{h}"

    if crop_spec:
        x, y, w, h = _parse_crop(crop_spec, res_x, res_y)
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
        "safe_bvh": bool(getattr(args, "safe_bvh", False)),
        "fast": bool(getattr(args, "fast", False)),
        "scale": args.scale,
        "samples": args.samples if engine == "CYCLES" else None,
        "crop": crop_spec,
        "compositor": scene.render.use_compositing,
        "fps": round(scene.render.fps / scene.render.fps_base, 6),
        "frame_start": int(scene.frame_start),
        "frame_end": int(scene.frame_end),
    }


def _render_frames(bpy_mod, frames: list[int], out_dir: Path, emit_events: bool = False) -> list[str]:
    scene = bpy_mod.context.scene
    out_dir.mkdir(parents=True, exist_ok=True)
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


# ---------------------------------------------------------------------------
# Subcommand: inspect (summary or --deep)
# ---------------------------------------------------------------------------
def cmd_inspect(args: argparse.Namespace) -> int:
    if not _in_blender():
        if not args.blend:
            raise RuntimeError("Pass --blend <scene.blend> when running inspect outside Blender.")
        blender_bin = find_blender_executable(args.blender)
        sub_args = ["inspect"]
        if args.deep:
            sub_args.append("--deep")
        if args.compact:
            sub_args.append("--compact")
        if args.frame is not None:
            sub_args += ["--frame", str(args.frame)]
        if args.objects:
            sub_args += ["--objects", args.objects]
        if args.out:
            sub_args += ["--out", str(Path(args.out).resolve())]
        res = _run_self_in_blender(blender_bin, Path(args.blend), sub_args)
        return res.returncode

    bpy_mod = _require_bpy()
    if args.deep:
        info = blender_audit.collect_deep_inspect(
            bpy_mod,
            frame=args.frame,
            object_filter=args.objects,
        )
    else:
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

    text = json.dumps(info, separators=(",", ":")) if getattr(args, "compact", False) else json.dumps(info, indent=2)
    if args.out:
        out_p = Path(args.out).resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(text, encoding="utf-8")
        print(json.dumps({"written": str(out_p), "mode": info.get("mode", "inspect"), "objects": len(info.get("objects", [])), "size_kb": round(len(text.encode("utf-8")) / 1024, 1)}, indent=2))
    else:
        print(text)
    return 0


# ---------------------------------------------------------------------------
# Subcommand: snapshot & diff-audit (Anti-Regression Contract)
# ---------------------------------------------------------------------------
def cmd_snapshot(args: argparse.Namespace) -> int:
    if not _in_blender():
        if not args.blend:
            raise RuntimeError("Pass --blend <scene.blend> when running snapshot outside Blender.")
        blender_bin = find_blender_executable(args.blender)
        sub_args = ["snapshot", "--sample-count", str(args.sample_count)]
        if args.frames:
            sub_args += ["--frames", args.frames]
        if args.contract:
            sub_args += ["--contract", str(Path(args.contract).resolve())]
        if getattr(args, "full_hash", False):
            sub_args.append("--full-hash")
        if args.out:
            sub_args += ["--out", str(Path(args.out).resolve())]
        res = _run_self_in_blender(blender_bin, Path(args.blend), sub_args)
        return res.returncode

    bpy_mod = _require_bpy()
    frames = _parse_frames(args.frames) if args.frames else None
    snap = blender_audit.collect_snapshot(
        bpy_mod,
        frames=frames,
        sample_count=args.sample_count,
        contract_path=args.contract,
        full_hash=bool(getattr(args, "full_hash", False)),
    )
    text = json.dumps(snap, indent=2)
    if args.out:
        out_p = Path(args.out).resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(text, encoding="utf-8")
        print(json.dumps({
            "snapshot": str(out_p),
            "sampled_frames": snap["sampled_frames"],
            "objects": len(snap["objects_static"]),
            "envelope_objects": len(snap["objects_envelope"]),
        }, indent=2))
    else:
        print(text)
    return 0


def _load_or_build_snapshot(
    target: str,
    blender_bin: str | None,
    frames_spec: str | None,
    sample_count: int,
    contract_path: str | None,
    tmp_dir: Path,
    tag: str,
) -> dict[str, Any]:
    p = Path(target).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"{tag} file not found: {p}")
    if p.suffix.lower() == ".json":
        return json.loads(p.read_text(encoding="utf-8"))
    if p.suffix.lower() != ".blend":
        raise ValueError(f"{tag} must be a .blend or snapshot .json file: {p}")

    # If we are already inside Blender with this exact .blend open, collect in-process!
    if _in_blender():
        import bpy  # type: ignore
        cur_fp = Path(bpy.data.filepath).resolve() if bpy.data.filepath else None
        if cur_fp == p:
            frames = _parse_frames(frames_spec) if frames_spec else None
            return blender_audit.collect_snapshot(
                bpy, frames=frames, sample_count=sample_count, contract_path=contract_path
            )

    bin_path = find_blender_executable(blender_bin)
    snap_out = tmp_dir / f"snap_{tag}.json"
    sub_args = ["snapshot", "--sample-count", str(sample_count), "--out", str(snap_out)]
    if frames_spec:
        sub_args += ["--frames", frames_spec]
    if contract_path:
        sub_args += ["--contract", str(Path(contract_path).resolve())]
    res = _run_self_in_blender(bin_path, p, sub_args, capture_output=True)
    if res.returncode != 0 or not snap_out.is_file():
        raise RuntimeError(
            f"Snapshot failed for {tag} ({p}) rc={res.returncode}:\n{res.stderr or res.stdout}"
        )
    return json.loads(snap_out.read_text(encoding="utf-8"))


def cmd_diff_audit(args: argparse.Namespace) -> int:
    working_arg = args.working
    if not working_arg and _in_blender():
        import bpy  # type: ignore
        working_arg = bpy.data.filepath
    if not working_arg:
        raise RuntimeError("--working <working.blend|snapshot.json> is required.")

    contract_data = None
    if args.contract:
        c_path = Path(args.contract).resolve()
        if not c_path.is_file():
            raise FileNotFoundError(f"Contract JSON not found: {c_path}")
        contract_data = json.loads(c_path.read_text(encoding="utf-8"))

    with tempfile.TemporaryDirectory(prefix="blender_diff_audit_") as td:
        tmp_dir = Path(td)
        # If any cached JSON snapshot exists, align sampled frames to it when --frames wasn't specified
        frames_spec = args.frames
        if not frames_spec:
            for cand in (args.orig, args.prev, working_arg):
                if cand and Path(cand).suffix.lower() == ".json" and Path(cand).is_file():
                    s_frames = json.loads(Path(cand).read_text(encoding="utf-8")).get("sampled_frames")
                    if s_frames:
                        frames_spec = ",".join(str(int(x)) for x in s_frames)
                        break

        working_snap = _load_or_build_snapshot(
            working_arg, args.blender, frames_spec, args.sample_count, args.contract, tmp_dir, "working"
        )
        if not frames_spec and working_snap.get("sampled_frames"):
            frames_spec = ",".join(str(int(x)) for x in working_snap["sampled_frames"])

        prev_snap = (
            _load_or_build_snapshot(
                args.prev, args.blender, frames_spec, args.sample_count, args.contract, tmp_dir, "prev"
            )
            if args.prev
            else None
        )
        orig_snap = (
            _load_or_build_snapshot(
                args.orig, args.blender, frames_spec, args.sample_count, args.contract, tmp_dir, "orig"
            )
            if args.orig
            else None
        )

    allowed_objs = {s.strip() for s in args.allowed_objects.split(",") if s.strip()} if args.allowed_objects else None
    allowed_cats = {s.strip() for s in args.allowed_categories.split(",") if s.strip()} if args.allowed_categories else None

    report = blender_audit.diff_snapshots(
        working=working_snap,
        prev=prev_snap,
        orig=orig_snap,
        allowed_objects=allowed_objs,
        allowed_categories=allowed_cats,
        size_tol_pct=args.size_tol_pct,
        pos_tol=args.pos_tol,
        motion_flatten_pct=args.motion_flatten_pct,
        contract=contract_data,
    )

    # Enforce contract["source_lock"] full SHA-256 directly + optional --check-freshness on sidecars
    extra_crits: list[dict[str, Any]] = []

    def _make_contract_crit(code: str, msg: str) -> dict[str, Any]:
        return {
            "severity": "CRITICAL",
            "code": code,
            "category": "contract",
            "baseline": "contract",
            "object": None,
            "expected": False,
            "message": msg,
            "details": {},
        }

    if contract_data:
        slock = contract_data.get("source_lock") or {}
        if slock.get("orig_path") and slock.get("orig_sha256"):
            op = Path(slock["orig_path"])
            if not op.is_file():
                extra_crits.append(_make_contract_crit("SOURCE_LOCK_MISSING", f"Locked ORIG file missing: {op}"))
            else:
                import hashlib as _hl
                h = _hl.sha256()
                with op.open("rb") as _fh:
                    for _ch in iter(lambda: _fh.read(4 * 1024 * 1024), b""):
                        h.update(_ch)
                if h.hexdigest().lower() != str(slock["orig_sha256"]).lower():
                    extra_crits.append(_make_contract_crit("SOURCE_LOCK_MODIFIED", f"Locked ORIG SHA-256 mismatch: {h.hexdigest()} != {slock['orig_sha256']}"))
        if getattr(args, "check_freshness", False) and Path(working_arg).suffix.lower() == ".blend" and Path(working_arg).is_file():
            w_mtime = Path(working_arg).stat().st_mtime
            base_dir = Path(args.contract).resolve().parents[1] if args.contract else Path.cwd()
            checked_sidecars: set[str] = set()
            all_rules = (
                list(contract_data.get("hard_user_rules") or [])
                + list(contract_data.get("soft_assumptions") or [])
                + list(contract_data.get("custom_invariants") or [])
            )
            for r_spec in all_rules:
                for k_path in ("path", "audit_json"):
                    rel_p = r_spec.get(k_path)
                    if not rel_p or rel_p in checked_sidecars:
                        continue
                    checked_sidecars.add(rel_p)
                    sp_file = Path(rel_p) if Path(rel_p).is_absolute() else (base_dir / rel_p)
                    if not sp_file.is_file():
                        extra_crits.append(_make_contract_crit("STALE_SIDECAR_MISSING", f"Sidecar missing: {sp_file}"))
                    elif sp_file.stat().st_mtime + 2.0 < w_mtime:
                        extra_crits.append(_make_contract_crit("STALE_SIDECAR", f"Sidecar {rel_p} is older than {Path(working_arg).name} (re-run full build/audit)"))
    if extra_crits:
        report.setdefault("findings", []).extend(extra_crits)
        report["summary"]["passed"] = False
        report["summary"]["critical_unintended"] = int(report["summary"].get("critical_unintended", 0)) + len(extra_crits)
        report["summary"]["total_findings"] = int(report["summary"].get("total_findings", 0)) + len(extra_crits)

    md = blender_audit.format_diff_markdown(report)

    if args.out:
        out_p = Path(args.out).resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(report, indent=2), encoding="utf-8")
    if args.markdown:
        md_p = Path(args.markdown).resolve()
        md_p.parent.mkdir(parents=True, exist_ok=True)
        md_p.write_text(md, encoding="utf-8")

    if args.json_out:
        print(json.dumps(report, indent=2))
    else:
        print(md)

    if args.fail_on_regression and not report["summary"]["passed"]:
        return 2
    return 0


# ---------------------------------------------------------------------------
# Subcommand: still
# ---------------------------------------------------------------------------
def cmd_still(args: argparse.Namespace) -> int:
    if not _in_blender():
        if not args.blend:
            raise RuntimeError("Pass --blend <scene.blend> when running still outside Blender.")
        blender_bin = find_blender_executable(args.blender)
        sub_args = ["still", "--frames", args.frames] + _forward_render_flags(args)
        res = _run_self_in_blender(blender_bin, Path(args.blend), sub_args)
        return res.returncode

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


# ---------------------------------------------------------------------------
# Subcommand: style-preview (Fast Lookdev & In-Process Parameter Sweep)
# ---------------------------------------------------------------------------
def _parse_sweep_spec(spec: str) -> tuple[str, list[str]]:
    if "=" not in spec:
        raise ValueError(f"--sweep must be '<target>=v1,v2,...' (got {spec!r})")
    target, raw_vals = spec.split("=", 1)
    vals = [v.strip() for v in raw_vals.split(",") if v.strip()]
    if not vals:
        raise ValueError(f"--sweep has no values: {spec!r}")
    return target.strip(), vals


def _mute_matching_anim(anim_data: Any, path_substrings: tuple[str, ...]) -> list[tuple[Any, bool]]:
    """Temporarily mute F-curves/drivers targeting an overridden lookdev property so render() respects --sweep."""
    saved: list[tuple[Any, bool]] = []
    if anim_data is None:
        return saved
    action = getattr(anim_data, "action", None)
    slot = getattr(anim_data, "action_slot", None)
    for fc in blender_audit._iter_action_fcurves(action, slot):
        dp = getattr(fc, "data_path", "") or ""
        if any(sub in dp for sub in path_substrings):
            saved.append((fc, bool(fc.mute)))
            fc.mute = True
    for drv_fc in getattr(anim_data, "drivers", []) or []:
        dp = getattr(drv_fc, "data_path", "") or ""
        if any(sub in dp for sub in path_substrings):
            saved.append((drv_fc, bool(drv_fc.mute)))
            drv_fc.mute = True
    return saved


def _restore_muted_anim(saved: list[tuple[Any, bool]]) -> None:
    for fc, was_muted in saved:
        fc.mute = was_muted


def _apply_style_override(bpy_mod: Any, target: str, raw_val: str) -> tuple[Any, str]:
    """Apply one non-destructive lookdev override in memory (muting conflicting F-curves/drivers during render)."""
    scene = bpy_mod.context.scene
    tl = target.lower()

    if tl == "exposure":
        muted = _mute_matching_anim(scene.animation_data, ("view_settings.exposure",))
        old = float(scene.view_settings.exposure)
        val = float(raw_val)
        scene.view_settings.exposure = val
        def _undo():
            scene.view_settings.exposure = old
            _restore_muted_anim(muted)
        return _undo, f"exposure={val:+.2f}"

    if tl == "gamma":
        muted = _mute_matching_anim(scene.animation_data, ("view_settings.gamma",))
        old = float(scene.view_settings.gamma)
        val = float(raw_val)
        scene.view_settings.gamma = val
        def _undo():
            scene.view_settings.gamma = old
            _restore_muted_anim(muted)
        return _undo, f"gamma={val:.2f}"

    if tl == "look":
        old = scene.view_settings.look
        scene.view_settings.look = raw_val
        return (lambda: setattr(scene.view_settings, "look", old)), f"look={raw_val}"

    if tl in ("cam.fstop", "camera.fstop", "dof.fstop"):
        cam = scene.camera
        if cam is None or cam.data is None:
            raise RuntimeError("No active camera for cam.fstop sweep")
        muted = _mute_matching_anim(cam.data.animation_data, ("dof.aperture_fstop", "dof.use_dof"))
        old_use = bool(cam.data.dof.use_dof)
        old_fstop = float(cam.data.dof.aperture_fstop)
        val = float(raw_val)
        cam.data.dof.use_dof = True
        cam.data.dof.aperture_fstop = val
        def _undo_dof():
            cam.data.dof.use_dof = old_use
            cam.data.dof.aperture_fstop = old_fstop
            _restore_muted_anim(muted)
        return _undo_dof, f"f/{val:.2g}"

    if target.startswith("light:"):
        rest = target[len("light:"):]
        if "." not in rest:
            raise ValueError(f"Expected light:<name|*>.<energy|energy_scale|temp_tint> (got {target!r})")
        lname, attr = rest.rsplit(".", 1)
        lights = [
            o.data for o in scene.objects
            if o.type == "LIGHT" and o.data is not None and (lname == "*" or o.name == lname or o.data.name == lname)
        ]
        if not lights:
            raise KeyError(f"No matching light found for {lname!r}")
        val = float(raw_val)
        if attr == "energy":
            muted = [m for lt in lights for m in _mute_matching_anim(lt.animation_data, ("energy",))]
            saved = [(lt, float(lt.energy)) for lt in lights]
            for lt in lights:
                lt.energy = val
            def _undo_e():
                for lt, v in saved:
                    lt.energy = v
                _restore_muted_anim(muted)
            return _undo_e, f"{lname}.energy={val:g}"
        if attr == "energy_scale":
            muted = [m for lt in lights for m in _mute_matching_anim(lt.animation_data, ("energy",))]
            saved = [(lt, float(lt.energy)) for lt in lights]
            for lt, orig_e in saved:
                lt.energy = orig_e * val
            def _undo_es():
                for lt, v in saved:
                    lt.energy = v
                _restore_muted_anim(muted)
            return _undo_es, f"light_x{val:.2f}"
        if attr == "temp_tint":
            muted = [m for lt in lights for m in _mute_matching_anim(lt.animation_data, ("color",))]
            saved = [(lt, tuple(lt.color)) for lt in lights]
            for lt, orig_c in saved:
                lt.color = (
                    max(0.0, min(2.0, orig_c[0] * (1.0 + val))),
                    max(0.0, min(2.0, orig_c[1])),
                    max(0.0, min(2.0, orig_c[2] * (1.0 - val))),
                )
            def _undo_c():
                for lt, c in saved:
                    lt.color = c
                _restore_muted_anim(muted)
            return _undo_c, f"temp={val:+.2f}"
        raise ValueError(f"Unsupported light sweep attr {attr!r}")

    if target.startswith("mat:"):
        rest = target[len("mat:"):]
        if "." not in rest:
            raise ValueError(f"Expected mat:<MatName[:NodeName]|*>.<SocketName> (got {target!r})")
        mat_part, sock_name = rest.rsplit(".", 1)
        node_filter = None
        if ":" in mat_part:
            mat_name, node_filter = mat_part.split(":", 1)
        else:
            mat_name = mat_part
        mats = [
            m for m in bpy_mod.data.materials
            if getattr(m, "node_tree", None) is not None and (mat_name == "*" or m.name == mat_name)
        ]
        if not mats:
            raise KeyError(f"No matching node material found for {mat_name!r}")
        val = float(raw_val)
        saved_socks = []
        muted = []
        for mat in mats:
            for node in mat.node_tree.nodes:
                if node_filter:
                    if node.name != node_filter:
                        continue
                elif node.type != "BSDF_PRINCIPLED":
                    continue
                for idx, inp in enumerate(node.inputs):
                    if inp.name.lower() == sock_name.lower() and hasattr(inp, "default_value"):
                        old_v = inp.default_value
                        if isinstance(old_v, (int, float)):
                            muted.extend(_mute_matching_anim(mat.node_tree.animation_data, (f'nodes["{node.name}"].inputs[{idx}]', f"nodes['{node.name}'].inputs[{idx}]")))
                            saved_socks.append((inp, float(old_v)))
                            inp.default_value = val
        if not saved_socks:
            raise KeyError(f"No matching scalar socket {sock_name!r} found on {mat_part!r}")
        def _undo_mat():
            for inp, v in saved_socks:
                inp.default_value = v
            _restore_muted_anim(muted)
        return _undo_mat, f"{sock_name}={val:g}"

    if target.startswith("prop:"):
        expr = target[len("prop:"):].strip()
        if "." not in expr:
            raise ValueError(f"Invalid prop path: {expr!r}")
        owner_path, attr = expr.rsplit(".", 1)
        ns = {"bpy": bpy_mod, "scene": scene}
        owner = eval(owner_path, {"__builtins__": {}}, ns)  # noqa: S307
        old = getattr(owner, attr)
        new_v: Any = float(raw_val) if isinstance(old, float) else (int(raw_val) if isinstance(old, int) and not isinstance(old, bool) else raw_val)
        setattr(owner, attr, new_v)
        return (lambda: setattr(owner, attr, old)), f"{attr}={raw_val}"

    raise ValueError(
        f"Unsupported --sweep target {target!r}. Supported: exposure, gamma, look, cam.fstop, "
        "light:<name|*>.<energy|energy_scale|temp_tint>, mat:<name[:node]|*>.<socket>, prop:<path>"
    )


def _build_contact_strip(png_paths: list[Path], out_strip: Path) -> bool:
    """Build a horizontal contact strip PNG via ffmpeg (zero extra Python deps)."""
    if not png_paths:
        return False
    out_strip.parent.mkdir(parents=True, exist_ok=True)
    if len(png_paths) == 1:
        shutil.copy2(png_paths[0], out_strip)
        return True
    cmd = ["ffmpeg", "-v", "error", "-y"]
    for p in png_paths:
        cmd += ["-i", str(p)]
    cmd += ["-filter_complex", f"hstack=inputs={len(png_paths)}", str(out_strip)]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    return res.returncode == 0 and out_strip.is_file()


def cmd_style_preview(args: argparse.Namespace) -> int:
    if not _in_blender():
        if not args.blend:
            raise RuntimeError("Pass --blend <scene.blend> when running style-preview outside Blender.")
        blender_bin = find_blender_executable(args.blender)
        # VRAM-safe batch recycling for 6 GB GPUs: when rendering > 6 stills without --sweep,
        # split into 6-frame fresh Blender launches so CUDA/OptiX never fragments mid-strip!
        batch_sz = int(getattr(args, "batch_frames", 6) or 6)
        if (not args.sweep) and args.frames and args.frames.lower() not in ("auto", "current") and batch_sz > 0:
            all_fs = _parse_frames(args.frames)
            if len(all_fs) > batch_sz:
                out_dir = Path(args.out).resolve() if args.out else (_default_preview_base(Path(args.blend)) / "style")
                out_dir.mkdir(parents=True, exist_ok=True)
                if not args.keep_existing:
                    _prepare_output_dir(out_dir, args.save_before, False)
                    photo_p = out_dir / "photometry.json"
                    if photo_p.is_file():
                        photo_p.unlink()
                chunks = [all_fs[i : i + batch_sz] for i in range(0, len(all_fs), batch_sz)]
                fwd = [a for a in _forward_render_flags(args, skip_fast=True) if a not in ("--save-before", "--keep-existing")]
                for ch in chunks:
                    sub_args = ["style-preview", "--frames", ",".join(str(x) for x in ch), "--keep-existing", "--no-html"]
                    if args.crop_center is not None:
                        sub_args += ["--crop-center", str(args.crop_center)]
                    if args.no_fast:
                        sub_args.append("--no-fast")
                    sub_args += fwd
                    res = _run_self_in_blender(blender_bin, Path(args.blend), sub_args)
                    if res.returncode != 0:
                        for sf in ch:
                            if (out_dir / f"{sf}.png").is_file():
                                continue
                            s_args = ["style-preview", "--frames", str(sf), "--keep-existing", "--no-html"]
                            if args.crop_center is not None:
                                s_args += ["--crop-center", str(args.crop_center)]
                            if args.no_fast:
                                s_args.append("--no-fast")
                            s_args += fwd
                            r1 = _run_self_in_blender(blender_bin, Path(args.blend), s_args)
                            if r1.returncode != 0:
                                return r1.returncode
                if args.strip:
                    _build_contact_strip([out_dir / f"{f}.png" for f in all_fs], Path(args.strip).resolve())
                return 0
        sub_args = ["style-preview"]
        if args.frames:
            sub_args += ["--frames", args.frames]
        if args.sweep:
            sub_args += ["--sweep", args.sweep]
        if args.crop_center is not None:
            sub_args += ["--crop-center", str(args.crop_center)]
        if args.strip:
            sub_args += ["--strip", str(Path(args.strip).resolve())]
        if args.html:
            sub_args += ["--html", str(Path(args.html).resolve())]
        if args.no_html:
            sub_args.append("--no-html")
        if args.title:
            sub_args += ["--title", args.title]
        if args.no_fast:
            sub_args.append("--no-fast")
        sub_args += _forward_render_flags(args, skip_fast=True)
        res = _run_self_in_blender(blender_bin, Path(args.blend), sub_args)
        return res.returncode

    bpy_mod = _require_bpy()
    scene = bpy_mod.context.scene
    t0 = time.perf_counter()

    # style-preview defaults to --fast unless --no-fast is explicitly passed
    args.fast = not getattr(args, "no_fast", False)
    settings = _configure_render(bpy_mod, args)
    # Use balanced PNG compression for style-preview so embedded lookdev.html stays small
    scene.render.image_settings.compression = 6

    start_f, end_f = int(scene.frame_start), int(scene.frame_end)
    if args.frames and args.frames.lower() not in ("auto", "current"):
        frames = _parse_frames(args.frames)
    elif args.frames and args.frames.lower() == "current":
        frames = [int(scene.frame_current)]
    elif args.sweep:
        # 1 hero frame (midpoint) so N sweep variants stay sub-10s in one Blender process
        frames = [int(round((start_f + end_f) * 0.5))]
    else:
        # 1-3 representative hero frames across the shot
        if end_f - start_f <= 2:
            frames = [start_f]
        else:
            frames = sorted(set([
                int(round(start_f + (end_f - start_f) * 0.2)),
                int(round(start_f + (end_f - start_f) * 0.5)),
                int(round(start_f + (end_f - start_f) * 0.8)),
            ]))

    fp = Path(bpy_mod.data.filepath) if bpy_mod.data.filepath else None
    out_dir = Path(args.out).resolve() if args.out else (_default_preview_base(fp) / "style")
    before_dir = _prepare_output_dir(out_dir, args.save_before, args.keep_existing)

    rendered_items: list[dict[str, Any]] = []
    rendered_paths: list[Path] = []

    if args.sweep:
        target, vals = _parse_sweep_spec(args.sweep)
        # Apply override AFTER scene.frame_set(f) so keyframed lights/materials/exposure stay overridden!
        for f in frames:
            for v_idx, raw_v in enumerate(vals):
                scene.frame_set(f)
                undo_fn, label = _apply_style_override(bpy_mod, target, raw_v)
                try:
                    safe_slug = re.sub(r"[^A-Za-z0-9._-]+", "_", label).strip("_")
                    fname = f"f{f}_{v_idx:02d}_{safe_slug}.png"
                    target_p = out_dir / fname
                    partial = out_dir / f".{fname}.partial.png"
                    scene.render.filepath = str(partial)
                    t_f = time.perf_counter()
                    try:
                        bpy_mod.ops.render.render(write_still=True)
                        partial.replace(target_p)
                    finally:
                        if partial.exists():
                            partial.unlink(missing_ok=True)
                    dt = round(time.perf_counter() - t_f, 3)
                    rendered_paths.append(target_p)
                    rendered_items.append({
                        "name": fname,
                        "label": f"{label}" + (f" (f{f})" if len(frames) > 1 else ""),
                        "meta": f"{dt}s",
                        "params": {"target": target, "value": raw_v, "frame": f},
                        "path": str(target_p),
                    })
                    print(json.dumps({"event": "style_variant_ready", "label": label, "frame": f, "path": str(target_p), "sec": dt}), flush=True)
                finally:
                    undo_fn()
    else:
        for f in frames:
            scene.frame_set(f)
            fname = f"{f}.png"
            target_p = out_dir / fname
            partial = out_dir / f".{f}-partial.png"
            scene.render.filepath = str(partial)
            t_f = time.perf_counter()
            try:
                bpy_mod.ops.render.render(write_still=True)
                partial.replace(target_p)
            finally:
                if partial.exists():
                    partial.unlink(missing_ok=True)
            dt = round(time.perf_counter() - t_f, 3)
            rendered_paths.append(target_p)
            rendered_items.append({
                "name": fname,
                "label": f"Frame {f}",
                "meta": f"{dt}s",
                "params": {"frame": f},
                "path": str(target_p),
            })
            print(json.dumps({"event": "still_ready", "frame": f, "path": str(target_p), "sec": dt}), flush=True)

    strip_path: Path | None = None
    if args.strip:
        sp = Path(args.strip).resolve()
        if _build_contact_strip(rendered_paths, sp):
            strip_path = sp

    html_path: Path | None = None
    want_html = (not args.no_html) and (bool(args.html) or bool(args.sweep))
    if want_html and rendered_items:
        hp = Path(args.html).resolve() if args.html else (out_dir / "lookdev.html")
        html_items = []
        for it in rendered_items:
            p = Path(it["path"])
            entry: dict[str, Any] = {
                "name": it["name"],
                "label": it["label"],
                "meta": it["meta"],
                "params": it["params"],
                "current": blender_review_html.png_data_uri(p),
            }
            if before_dir and (before_dir / p.name).is_file():
                entry["before"] = blender_review_html.png_data_uri(before_dir / p.name)
            html_items.append(entry)
        html_path = blender_review_html.write_review_html(
            html_items,
            hp,
            title=args.title or ("Lookdev Sweep: " + args.sweep if args.sweep else "Style Preview & Live Grade"),
            meta={"default_grid": bool(args.sweep and len(html_items) > 1)},
        )

    # Auto-compute lightweight pure-NumPy photometry.json in-process (0 extra Blender launch!)
    photometry_path: Path | None = None
    if rendered_paths:
        try:
            import numpy as _np
            phot_entries: dict[str, Any] = {}
            for rp in rendered_paths:
                if not rp.is_file():
                    continue
                im = bpy_mod.data.images.load(str(rp), check_existing=False)
                try:
                    iw, ih = im.size[0], im.size[1]
                    if iw > 0 and ih > 0:
                        arr = _np.array(im.pixels[:], dtype=_np.float32).reshape(ih, iw, 4)[::-1, :, :3]
                        lum = 0.2126 * arr[:, :, 0] + 0.7152 * arr[:, :, 1] + 0.0722 * arr[:, :, 2]
                        sat = arr.max(axis=2) - arr.min(axis=2)
                        bx, by = max(1, int(iw * 0.08)), max(1, int(ih * 0.08))
                        border_mask = _np.ones((ih, iw), dtype=bool)
                        border_mask[by:-by, bx:-bx] = False
                        ctr = lum[int(ih * 0.42):int(ih * 0.58), int(iw * 0.42):int(iw * 0.58)]
                        ctr_sat = sat[int(ih * 0.42):int(ih * 0.58), int(iw * 0.42):int(iw * 0.58)]
                        ur = lum[:int(ih * 0.30), int(iw * 0.75):]
                        b_med = float(_np.median(lum[border_mask]))
                        i_med = float(_np.median(lum[~border_mask]))
                        phot_entries[rp.name] = {
                            "size": [iw, ih],
                            "luma_p05": round(float(_np.percentile(lum, 5)), 4),
                            "luma_p50": round(float(_np.percentile(lum, 50)), 4),
                            "luma_p95": round(float(_np.percentile(lum, 95)), 4),
                            "luma_max": round(float(lum.max()), 4),
                            "crushed_black_pct": round(float((lum < 0.015).mean() * 100.0), 2),
                            "blown_white_pct": round(float((lum > 0.96).mean() * 100.0), 2),
                            "border_vs_interior_luma_ratio": round(b_med / max(i_med, 1e-4), 3),
                            "upper_right_p95": round(float(_np.percentile(ur, 95)), 4),
                            "center_luma_p50": round(float(_np.median(ctr)), 4),
                            "center_chroma_p90": round(float(_np.percentile(ctr_sat, 90)), 4),
                        }
                finally:
                    bpy_mod.data.images.remove(im, do_unlink=True)
            if phot_entries:
                photometry_path = out_dir / "photometry.json"
                # Merge with existing photometry.json if --keep-existing so full-strip telemetry stays complete
                merged = {}
                if args.keep_existing and photometry_path.is_file():
                    try:
                        merged = json.loads(photometry_path.read_text(encoding="utf-8"))
                    except Exception:
                        merged = {}
                merged.update(phot_entries)
                photometry_path.write_text(json.dumps(merged, indent=2), encoding="utf-8")
        except Exception as _pe:
            print(f"[photometry] advisory skip: {_pe}", file=sys.stderr)

    receipt = {
        "mode": "style-preview",
        "elapsed_sec": round(time.perf_counter() - t0, 3),
        "out_dir": str(out_dir),
        "before_dir": str(before_dir) if before_dir else None,
        "frames": frames,
        "sweep": args.sweep,
        "rendered_items": rendered_items,
        "strip_png": str(strip_path) if strip_path else None,
        "lookdev_html": str(html_path) if html_path else None,
        "photometry_json": str(photometry_path) if photometry_path else None,
        "settings": settings,
    }
    if args.receipt:
        Path(args.receipt).write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    print(json.dumps(receipt, indent=2))
    return 0


# ---------------------------------------------------------------------------
# Subcommand: clip (Progressive MP4 + VRAM-Safe Batch Recycling & OOM Recovery)
# ---------------------------------------------------------------------------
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


def _forward_render_flags(args: argparse.Namespace, skip_fast: bool = False) -> list[str]:
    out: list[str] = [
        "--engine", str(args.engine),
        "--scale", str(args.scale),
        "--samples", str(args.samples),
        "--device", str(args.device),
        "--compositor", str(args.compositor),
    ]
    if getattr(args, "out", None):
        out += ["--out", str(Path(args.out).resolve())]
    if getattr(args, "save_before", False):
        out.append("--save-before")
    if getattr(args, "keep_existing", False):
        out.append("--keep-existing")
    if getattr(args, "crop", None):
        out += ["--crop", args.crop]
    if getattr(args, "no_denoise", False):
        out.append("--no-denoise")
    if not skip_fast and getattr(args, "fast", False):
        out.append("--fast")
    if getattr(args, "persistent_data", False):
        out.append("--persistent-data")
    if getattr(args, "safe_bvh", False):
        out.append("--safe-bvh")
    if getattr(args, "tile_size", 0):
        out += ["--tile-size", str(args.tile_size)]
    if getattr(args, "receipt", None):
        out += ["--receipt", str(Path(args.receipt).resolve())]
    return out


def cmd_render_worker(args: argparse.Namespace) -> int:
    """Internal recycled worker invoked by batched clip coordinator."""
    bpy_mod = _require_bpy()
    frames = _parse_frames(args.frames)
    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    settings = _configure_render(bpy_mod, args)
    print(json.dumps({"event": "worker_started", "frames": len(frames), "settings": settings}), flush=True)
    _render_frames(bpy_mod, frames, out_dir, emit_events=True)
    return 0


def _run_recycled_worker_batch(
    blender_bin: str,
    blend_path: Path,
    batch_frames: list[int],
    png_out_dir: Path,
    args: argparse.Namespace,
    device_override: str | None = None,
    safe_bvh_override: bool = False,
    frame_timeout: int = 180,
    on_frame_ready=None,
) -> tuple[list[int], bool, str]:
    """Run one isolated Blender worker subprocess; detects CUDA/OptiX faults and stalls."""
    worker_args = [
        "_render-worker",
        "--frames", ",".join(str(f) for f in batch_frames),
        "--out", str(png_out_dir),
        "--engine", str(args.engine),
        "--scale", str(args.scale),
        "--samples", str(args.samples),
        "--device", str(device_override or args.device),
        "--compositor", str(args.compositor),
    ]
    if args.crop:
        worker_args += ["--crop", args.crop]
    if args.no_denoise:
        worker_args.append("--no-denoise")
    if args.fast:
        worker_args.append("--fast")
    if args.persistent_data and not safe_bvh_override:
        worker_args.append("--persistent-data")
    if args.safe_bvh or safe_bvh_override:
        worker_args.append("--safe-bvh")
    if args.tile_size:
        worker_args += ["--tile-size", str(args.tile_size)]

    cmd = [
        blender_bin,
        "--factory-startup",
        "-b",
        str(blend_path.resolve()),
        "--python-exit-code",
        "7",
        "--python",
        str(Path(__file__).resolve()),
        "--",
        *worker_args,
    ]
    proc = subprocess.Popen(
        cmd,
        env=_worker_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    line_q: queue.Queue[str | None] = queue.Queue()

    def _reader():
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                line_q.put(line)
        finally:
            line_q.put(None)

    t = threading.Thread(target=_reader, daemon=True)
    t.start()

    gpu_fault = False
    fault_reason = ""
    last_progress = time.monotonic()
    eof = False
    reported_frames: set[int] = set()

    while not eof:
        try:
            line = line_q.get(timeout=1.0)
        except queue.Empty:
            if time.monotonic() - last_progress > frame_timeout:
                fault_reason = f"worker_stalled>{frame_timeout}s"
                proc.kill()
                break
            if proc.poll() is not None and line_q.empty():
                break
            continue

        if line is None:
            eof = True
            break

        low = line.lower()
        if any(pat in low for pat in GPU_FAULT_PATTERNS):
            gpu_fault = True
            fault_reason = line.strip()[:200]
            proc.kill()
            break

        s = line.strip()
        if s.startswith("{") and '"still_ready"' in s:
            try:
                ev = json.loads(s)
                if ev.get("event") == "still_ready":
                    fr = int(ev["frame"])
                    reported_frames.add(fr)
                    last_progress = time.monotonic()
                    if on_frame_ready is not None:
                        on_frame_ready(fr, Path(ev["path"]))
            except Exception:
                pass

    rc = proc.wait()
    missing = [f for f in batch_frames if f not in reported_frames and not (png_out_dir / f"{f}.png").is_file()]
    if rc != 0 and not fault_reason:
        fault_reason = f"exit_code={rc}"
    return missing, gpu_fault, fault_reason


def _run_batched_clip_coordinator(
    args: argparse.Namespace,
    blender_bin: str,
    blend_path: Path,
    start: int,
    end: int,
    fps: float,
    engine_label: str,
) -> int:
    frames = list(range(start, end + 1, args.step))
    base_out_dir = Path(args.out).resolve() if args.out else (_default_preview_base(blend_path) / "current")
    clip_out = Path(args.clip_out).resolve() if args.clip_out else (base_out_dir.parent / "clip.mp4")
    before_dir = None if args.delete_frames else _prepare_output_dir(base_out_dir, args.save_before, args.keep_existing)

    fps_in = fps / args.step
    flush_every = args.flush_every if args.flush_every > 0 else len(frames)
    batch_size = args.batch_frames if args.batch_frames > 0 else len(frames)

    chunk_paths: list[Path] = []
    ready_frame_paths: dict[int, Path] = {}
    published_idx = 0
    final_out = clip_out
    batches_run = 0
    gpu_recoveries = 0
    cpu_fallback_frames: list[int] = []

    with tempfile.TemporaryDirectory(prefix="blender_chunks_") as chunks_dir_str, tempfile.TemporaryDirectory(prefix="blender_batch_png_") as tmp_png_str:
        chunks_dir = Path(chunks_dir_str)
        png_dir = Path(tmp_png_str) if args.delete_frames else base_out_dir
        png_dir.mkdir(parents=True, exist_ok=True)

        def _maybe_flush(force_final: bool = False) -> None:
            nonlocal published_idx, final_out
            # Advance contiguous ready frames from published_idx
            while published_idx < len(frames):
                avail = 0
                while (published_idx + avail) < len(frames) and frames[published_idx + avail] in ready_frame_paths:
                    avail += 1
                remaining_total = len(frames) - published_idx
                if avail == 0:
                    break
                if avail < flush_every and not (force_final and avail == remaining_total) and (published_idx + avail) < len(frames):
                    break
                take = remaining_total if (published_idx + avail == len(frames) and avail <= flush_every) else min(avail, flush_every)
                slice_frames = frames[published_idx : published_idx + take]
                slice_pngs = [str(ready_frame_paths[f]) for f in slice_frames]
                chunk_mp4 = chunks_dir / f"chunk_{len(chunk_paths):04d}.mp4"
                _encode_video_chunk(slice_pngs, chunk_mp4, fps_in, args.fast)
                chunk_paths.append(chunk_mp4)
                if args.delete_frames:
                    for f in slice_frames:
                        ready_frame_paths[f].unlink(missing_ok=True)
                published_idx += take
                is_final = published_idx == len(frames)
                actual_out = _publish_chunks(
                    chunk_paths,
                    clip_out,
                    start,
                    published_idx,
                    args.step,
                    fps,
                    args.audio,
                    is_final=is_final,
                )
                if actual_out is not None:
                    final_out = actual_out
                    print(json.dumps({
                        "event": "preview_updated",
                        "clip_out": str(actual_out),
                        "rendered": published_idx,
                        "total": len(frames),
                        "frame_range_so_far": [frames[0], slice_frames[-1]],
                        "final": is_final,
                    }), flush=True)
                else:
                    print(json.dumps({
                        "event": "preview_locked",
                        "clip_out": str(clip_out),
                        "rendered": published_idx,
                        "total": len(frames),
                    }), flush=True)

        def _on_ready(f: int, p: Path) -> None:
            ready_frame_paths[f] = p
            _maybe_flush(force_final=False)

        pending = list(frames)
        while pending:
            batch = pending[:batch_size]
            pending = pending[batch_size:]
            batches_run += 1
            if batches_run > 1:
                print(json.dumps({"event": "worker_recycled", "batch": batches_run, "frames": [batch[0], batch[-1]]}), flush=True)

            missing, gpu_fault, reason = _run_recycled_worker_batch(
                blender_bin,
                blend_path,
                batch,
                png_dir,
                args,
                frame_timeout=args.frame_timeout,
                on_frame_ready=_on_ready,
            )
            # Mark any completed frames that finished right before exit
            for f in batch:
                p = png_dir / f"{f}.png"
                if f not in ready_frame_paths and p.is_file():
                    ready_frame_paths[f] = p
            _maybe_flush(force_final=False)

            if missing:
                if not args.recover_oom:
                    raise RuntimeError(f"Render worker failed on frames {missing[:5]} ({reason})")
                gpu_recoveries += 1
                bad_frame = missing[0]
                rest_missing = missing[1:]
                print(json.dumps({"event": "worker_fault_recovery", "frame": bad_frame, "reason": reason, "gpu_fault": gpu_fault}), flush=True)

                # Step 1: Retry trigger frame on alternate GPU backend with safe BVH + 192px tiles
                alt_device = "cuda" if args.device in ("auto", "optix") else "optix"
                still_missing, _, alt_reason = _run_recycled_worker_batch(
                    blender_bin,
                    blend_path,
                    [bad_frame],
                    png_dir,
                    args,
                    device_override=alt_device if args.device != "cpu" else "cpu",
                    safe_bvh_override=True,
                    frame_timeout=args.frame_timeout,
                    on_frame_ready=_on_ready,
                )
                if not still_missing:
                    print(json.dumps({"event": "frame_fallback", "frame": bad_frame, "backend": alt_device.upper()}), flush=True)
                elif args.cpu_fallback and args.device != "cpu":
                    # Step 2: Guaranteed CPU fallback for that single stubborn frame
                    still_missing, _, cpu_reason = _run_recycled_worker_batch(
                        blender_bin,
                        blend_path,
                        [bad_frame],
                        png_dir,
                        args,
                        device_override="cpu",
                        safe_bvh_override=True,
                        frame_timeout=max(args.frame_timeout, 300),
                        on_frame_ready=_on_ready,
                    )
                    if still_missing:
                        raise RuntimeError(f"Frame {bad_frame} failed on GPU ({reason} / {alt_reason}) and CPU ({cpu_reason})")
                    cpu_fallback_frames.append(bad_frame)
                    print(json.dumps({"event": "frame_fallback", "frame": bad_frame, "backend": "CPU"}), flush=True)
                else:
                    raise RuntimeError(f"Frame {bad_frame} failed GPU recovery ({reason} / {alt_reason})")

                # Re-queue remaining frames from that interrupted batch onto a fresh GPU worker
                if rest_missing:
                    pending = rest_missing + pending
                _maybe_flush(force_final=False)

        _maybe_flush(force_final=True)

    receipt = {
        "mode": "clip",
        "batched": True,
        "batch_frames": batch_size,
        "batches_run": batches_run,
        "gpu_recoveries": gpu_recoveries,
        "cpu_fallback_frames": cpu_fallback_frames,
        "range": [start, end],
        "step": args.step,
        "flush_every": args.flush_every,
        "frames": frames,
        "out_dir": None if args.delete_frames else str(base_out_dir),
        "before_dir": str(before_dir) if before_dir else None,
        "frames_deleted": bool(args.delete_frames),
        "clip_out": str(final_out),
        "audio": str(Path(args.audio).resolve()) if args.audio else None,
        "settings": {
            "engine": engine_label,
            "device": args.device,
            "scale": args.scale,
            "samples": args.samples,
            "fast": bool(args.fast),
            "safe_bvh": bool(args.safe_bvh),
            "fps": fps,
        },
    }
    if args.receipt:
        Path(args.receipt).write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    print(json.dumps(receipt, indent=2))
    return 0


def cmd_clip(args: argparse.Namespace) -> int:
    # Plain Python invocation: auto-inspect timeline metadata once, then run recycled worker coordinator!
    if not _in_blender():
        if not args.blend:
            raise RuntimeError("Pass --blend <scene.blend> when running clip outside Blender.")
        blend_path = Path(args.blend).resolve()
        blender_bin = find_blender_executable(args.blender)
        # Lightweight inspect to get exact fps & frame_start/frame_end
        with tempfile.TemporaryDirectory(prefix="blender_clip_meta_") as td:
            meta_json = Path(td) / "meta.json"
            res = _run_self_in_blender(blender_bin, blend_path, ["inspect", "--out", str(meta_json)], capture_output=True)
            if res.returncode != 0 or not meta_json.is_file():
                raise RuntimeError(f"Failed to inspect {blend_path}: {res.stderr or res.stdout}")
            meta = json.loads(meta_json.read_text(encoding="utf-8"))
        fps = float(meta["fps"])
        range_spec = (args.range or "full").strip()
        if range_spec.lower() == "full":
            start, end = int(meta["frame_range"][0]), int(meta["frame_range"][1])
        else:
            lo_s, hi_s = range_spec.split("-", 1)
            start, end = int(lo_s), int(hi_s)
        if start < 0 or end < start or args.step < 1:
            raise ValueError(f"Invalid range/step: {args.range} step={args.step}")
        engine_label = meta["engine"] if args.engine == "auto" else args.engine.upper()
        # Default auto-batching on Cycles for VRAM safety when caller left --batch-frames unset
        if args.batch_frames is None:
            args.batch_frames = 48 if "CYCLES" in engine_label else 0
        return _run_batched_clip_coordinator(args, blender_bin, blend_path, start, end, fps, engine_label)

    # Inside Blender invocation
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

    eff_engine = scene.render.engine if args.engine == "auto" else args.engine.upper()
    batch_frames = args.batch_frames
    if batch_frames is None:
        # Auto-enable VRAM-safe subprocess recycling on long Cycles clips (> 48 frames)
        batch_frames = 48 if ("CYCLES" in eff_engine and len(frames) > 48) else 0

    if batch_frames > 0 and len(frames) > batch_frames and bpy_mod.data.filepath:
        args.batch_frames = batch_frames
        fps = round(scene.render.fps / scene.render.fps_base, 6)
        return _run_batched_clip_coordinator(
            args,
            find_blender_executable(args.blender),
            Path(bpy_mod.data.filepath),
            start,
            end,
            fps,
            eff_engine,
        )

    # Fast single-process path (short clips, playblasts, or --batch-frames 0)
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
        "batched": False,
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


# ---------------------------------------------------------------------------
# Subcommand: playblast-audit (Fast Workbench Clay-Cavity + Flat Color-ID Gate)
# ---------------------------------------------------------------------------
def _render_single_png(bpy_mod: Any, scene: Any, frame: int, out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    partial = out_path.with_name(f".{out_path.stem}-partial.png")
    scene.frame_set(frame)
    scene.render.filepath = str(partial)
    try:
        bpy_mod.ops.render.render(write_still=True)
        partial.replace(out_path)
    finally:
        if partial.exists():
            partial.unlink(missing_ok=True)
    return out_path


def _count_color_id_pixels(bpy_mod: Any, png_path: Path, color_rules: list[dict[str, Any]], tol: int = 4) -> dict[str, Any]:
    import numpy as np  # type: ignore

    img = bpy_mod.data.images.load(str(png_path), check_existing=False)
    try:
        try:
            img.colorspace_settings.name = "Non-Color"
        except Exception:
            pass
        w, h = int(img.size[0]), int(img.size[1])
        pix = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(pix)
        rgb = np.clip(np.rint(pix.reshape((h, w, 4))[:, :, :3] * 255.0), 0, 255).astype(np.int16)
        total = max(w * h, 1)
        groups: dict[str, Any] = {}
        for rule in color_rules:
            grp = rule["group"]
            tr, tg, tb = [int(c) for c in rule["rgb"]]
            m = (np.abs(rgb[:, :, 0] - tr) <= tol) & (np.abs(rgb[:, :, 1] - tg) <= tol) & (np.abs(rgb[:, :, 2] - tb) <= tol)
            cnt = int(np.count_nonzero(m))
            entry: dict[str, Any] = {"pixels": cnt, "pct": round((cnt / total) * 100.0, 4)}
            if cnt > 0:
                ys, xs = np.nonzero(m)
                entry["bbox_norm"] = [
                    round(float(xs.min()) / w, 4),
                    round(float(ys.min()) / h, 4),
                    round(float(xs.max()) / w, 4),
                    round(float(ys.max()) / h, 4),
                ]
            groups[grp] = entry
        return {"width": w, "height": h, "total_pixels": total, "groups": groups}
    finally:
        bpy_mod.data.images.remove(img)


def cmd_playblast_audit(args: argparse.Namespace) -> int:
    if not _in_blender():
        if not args.blend:
            raise RuntimeError("Pass --blend <scene.blend> when running playblast-audit outside Blender.")
        blender_bin = find_blender_executable(args.blender)
        sub_args = ["playblast-audit", "--mode", args.mode, "--scale", str(args.scale)]
        if args.frames:
            sub_args += ["--frames", args.frames]
        if args.range:
            sub_args += ["--range", args.range, "--step", str(args.step)]
        if args.color_map:
            sub_args += ["--color-map", str(Path(args.color_map).resolve())]
        if args.out:
            sub_args += ["--out", str(Path(args.out).resolve())]
        if args.strip:
            sub_args += ["--strip", str(Path(args.strip).resolve())]
        if args.clip_out:
            sub_args += ["--clip-out", str(Path(args.clip_out).resolve())]
        if args.audit_out:
            sub_args += ["--audit-out", str(Path(args.audit_out).resolve())]
        res = _run_self_in_blender(blender_bin, Path(args.blend), sub_args)
        return res.returncode

    bpy_mod = _require_bpy()
    scene = bpy_mod.context.scene
    t0 = time.perf_counter()
    start_f, end_f = int(scene.frame_start), int(scene.frame_end)
    if args.frames:
        frames = _parse_frames(args.frames)
    else:
        rspec = (args.range or "full").strip()
        if rspec.lower() == "full":
            s0, s1 = start_f, end_f
        else:
            lo_s, hi_s = rspec.split("-", 1)
            s0, s1 = int(lo_s), int(hi_s)
        frames = list(range(s0, s1 + 1, max(1, int(args.step))))

    fp = Path(bpy_mod.data.filepath) if bpy_mod.data.filepath else None
    out_dir = Path(args.out).resolve() if args.out else (_default_preview_base(fp) / "audit")
    out_dir.mkdir(parents=True, exist_ok=True)
    color_rules: list[dict[str, Any]] = []
    if args.color_map:
        raw_cm = json.loads(Path(args.color_map).read_text(encoding="utf-8"))
        color_rules = raw_cm.get("groups", raw_cm) if isinstance(raw_cm, dict) else raw_cm

    # Configure Workbench fast settings in memory (never saves .blend)
    if scene.animation_data:
        scene.animation_data_clear()
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.resolution_percentage = int(args.scale)
    scene.render.use_compositing = False
    scene.render.use_sequencer = False
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_depth = "8"
    scene.render.image_settings.compression = 0
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    scene.view_settings.exposure = 0.0
    scene.view_settings.gamma = 1.0

    clay_paths: list[Path] = []
    id_paths: list[Path] = []
    frame_audits: list[dict[str, Any]] = []

    if args.mode in ("clay-cavity", "both"):
        scene.display.shading.light = "STUDIO"
        scene.display.shading.color_type = "SINGLE"
        scene.display.shading.single_color = (0.72, 0.70, 0.68)
        scene.display.shading.show_cavity = True
        scene.display.shading.cavity_type = "BOTH"
        scene.display.shading.cavity_ridge_factor = 1.5
        scene.display.shading.cavity_valley_factor = 1.5
        scene.display.shading.curvature_ridge_factor = 1.5
        scene.display.shading.curvature_valley_factor = 1.5
        scene.display.render_aa = "FXAA"
        for f in frames:
            clay_paths.append(_render_single_png(bpy_mod, scene, f, out_dir / f"clay_{f:04d}.png"))

    if args.mode in ("color-id", "both"):
        scene.view_settings.view_transform = "Raw"
        scene.display.shading.light = "FLAT"
        scene.display.shading.color_type = "MATERIAL"
        scene.display.shading.show_cavity = False
        scene.display.render_aa = "OFF"
        # Assign flat RGB diffuse_color per matched object/material in memory
        default_mat = bpy_mod.data.materials.new("__ColorID_Default__")
        default_mat.diffuse_color = (0.08, 0.08, 0.10, 1.0)
        rule_mats: list[tuple[dict[str, Any], Any]] = []
        for rule in color_rules:
            rm = bpy_mod.data.materials.new(f"__ColorID_{rule['group']}__")
            r, g, b = [int(c) / 255.0 for c in rule["rgb"]]
            rm.diffuse_color = (r, g, b, 1.0)
            rule_mats.append((rule, rm))

        for obj in scene.objects:
            if obj.type != "MESH" or obj.data is None:
                continue
            mat_names = [m.name for m in obj.data.materials if m]
            chosen_mat = default_mat
            for rule, rm in rule_mats:
                o_pats = rule.get("match_objects", [])
                m_pats = rule.get("match_materials", [])
                if any(fnmatch.fnmatch(obj.name, p) for p in o_pats) or any(
                    fnmatch.fnmatch(mn, p) for mn in mat_names for p in m_pats
                ):
                    chosen_mat = rm
                    break
            if len(obj.data.materials) == 0:
                obj.data.materials.append(chosen_mat)
            else:
                for si in range(len(obj.data.materials)):
                    obj.data.materials[si] = chosen_mat
            # Also override GeometryNodeSetMaterial nodes on this object's GeoNodes modifiers in memory!
            for mod in getattr(obj, "modifiers", []):
                if mod.type == "NODES" and getattr(mod, "node_group", None):
                    for nd in mod.node_group.nodes:
                        if nd.bl_idname == "GeometryNodeSetMaterial" and "Material" in nd.inputs:
                            nd.inputs["Material"].default_value = chosen_mat

        for f in frames:
            p = _render_single_png(bpy_mod, scene, f, out_dir / f"id_{f:04d}.png")
            id_paths.append(p)
            if color_rules:
                stats = _count_color_id_pixels(bpy_mod, p, color_rules)
                frame_audits.append({"frame": f, **stats})

    # Combine side-by-side pairs when mode == both
    final_frames: list[Path] = []
    if args.mode == "both" and len(clay_paths) == len(id_paths):
        for f, cp, ip in zip(frames, clay_paths, id_paths):
            comb = out_dir / f"both_{f:04d}.png"
            _build_contact_strip([cp, ip], comb)
            final_frames.append(comb)
    else:
        final_frames = clay_paths or id_paths

    strip_out: Path | None = None
    if args.strip and final_frames:
        sp = Path(args.strip).resolve()
        if _build_contact_strip(final_frames[:12], sp):
            strip_out = sp

    clip_out: Path | None = None
    if args.clip_out and final_frames:
        cp_out = Path(args.clip_out).resolve()
        fps_eff = (scene.render.fps / scene.render.fps_base) / max(1, int(args.step))
        with tempfile.TemporaryDirectory(prefix="pb_audit_") as td:
            ch = Path(td) / "chunk.mp4"
            _encode_video_chunk([str(p) for p in final_frames], ch, fps_eff, fast=True)
            _publish_chunks([ch], cp_out, frames[0], len(final_frames), max(1, int(args.step)), scene.render.fps / scene.render.fps_base, None, is_final=True)
            clip_out = cp_out

    audit_report = {
        "schema": "blender-color-id-audit/v1",
        "mode": args.mode,
        "elapsed_sec": round(time.perf_counter() - t0, 3),
        "frames": frame_audits,
        "strip_png": str(strip_out) if strip_out else None,
        "clip_out": str(clip_out) if clip_out else None,
    }
    if args.audit_out:
        ap = Path(args.audit_out).resolve()
        ap.parent.mkdir(parents=True, exist_ok=True)
        ap.write_text(json.dumps(audit_report, indent=2), encoding="utf-8")
    print(json.dumps(audit_report, indent=2))
    return 0


# ---------------------------------------------------------------------------
# Subcommand: choice-sheet (Fast Side-by-Side Object/Style/Animation Picker)
# ---------------------------------------------------------------------------
def _apply_choice_variant(bpy_mod: Any, variant: dict[str, Any]):
    """Apply an in-memory artistic variant (visibility, sweeps, props, or hook) and return undo fn."""
    scene = bpy_mod.context.scene
    undos: list[Any] = []

    for pat in variant.get("hide_objects", []):
        for o in scene.objects:
            if fnmatch.fnmatch(o.name, pat):
                old_r, old_v = o.hide_render, o.hide_viewport
                o.hide_render = o.hide_viewport = True
                undos.append(lambda obj=o, r=old_r, v=old_v: (setattr(obj, "hide_render", r), setattr(obj, "hide_viewport", v)))

    for pat in variant.get("show_objects", []):
        for o in scene.objects:
            if fnmatch.fnmatch(o.name, pat):
                old_r, old_v = o.hide_render, o.hide_viewport
                o.hide_render = o.hide_viewport = False
                undos.append(lambda obj=o, r=old_r, v=old_v: (setattr(obj, "hide_render", r), setattr(obj, "hide_viewport", v)))

    for spec in variant.get("sweeps", []):
        target, raw_val = spec.split("=", 1)
        undo_fn, _ = _apply_style_override(bpy_mod, target.strip(), raw_val.strip())
        undos.append(undo_fn)

    hook = variant.get("python_hook")
    if hook:
        mod_path, func_name = hook.rsplit(":", 1)
        mspec = importlib.util.spec_from_file_location("_choice_hook", mod_path)
        if mspec is None or mspec.loader is None:
            raise RuntimeError(f"Cannot load python_hook module: {mod_path}")
        mod = importlib.util.module_from_spec(mspec)
        mspec.loader.exec_module(mod)
        fn = getattr(mod, func_name)
        hook_undo = fn(bpy_mod, variant.get("params", {}))
        if callable(hook_undo):
            undos.append(hook_undo)

    def _restore():
        for fn in reversed(undos):
            fn()

    return _restore


def _hstack_labelled_videos(clips: list[tuple[str, Path]], out_mp4: Path) -> None:
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    if len(clips) == 1:
        shutil.copy2(clips[0][1], out_mp4)
        return
    cmd = ["ffmpeg", "-v", "error", "-y"]
    for _, p in clips:
        cmd += ["-i", str(p)]
    filt_parts = []
    labels = []
    for i, (lbl, _) in enumerate(clips):
        safe_lbl = lbl.replace(":", " ").replace("'", "").replace("\\", "")[:32]
        # Clean top label bar using drawtext if available; fallback handled below
        filt_parts.append(f"[{i}:v]pad=ceil(iw/2)*2:ceil(ih/2)*2,drawbox=x=0:y=0:w=iw:h=26:color=black@0.72:t=fill,drawtext=text='{safe_lbl}':fontcolor=white:fontsize=16:x=8:y=5[v{i}]")
        labels.append(f"[v{i}]")
    filt_parts.append("".join(labels) + f"hstack=inputs={len(clips)}[outv]")
    cmd_lbl = cmd + ["-filter_complex", ";".join(filt_parts), "-map", "[outv]", "-c:v", "libx264", "-crf", "20", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out_mp4)]
    res = subprocess.run(cmd_lbl, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        # Fallback without drawtext (in case ffmpeg lacks libfreetype)
        cmd_plain = cmd + ["-filter_complex", f"hstack=inputs={len(clips)}", "-c:v", "libx264", "-crf", "20", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out_mp4)]
        subprocess.run(cmd_plain, check=True)


def cmd_choice_sheet(args: argparse.Namespace) -> int:
    if not _in_blender():
        if not args.blend:
            raise RuntimeError("Pass --blend <scene.blend> when running choice-sheet outside Blender.")
        blender_bin = find_blender_executable(args.blender)
        sub_args = ["choice-sheet", "--variants", str(Path(args.variants).resolve())]
        if args.frames:
            sub_args += ["--frames", args.frames]
        if args.range:
            sub_args += ["--range", args.range, "--step", str(args.step)]
        if args.strip:
            sub_args += ["--strip", str(Path(args.strip).resolve())]
        if args.clip_out:
            sub_args += ["--clip-out", str(Path(args.clip_out).resolve())]
        if args.html:
            sub_args += ["--html", str(Path(args.html).resolve())]
        sub_args += _forward_render_flags(args)
        res = _run_self_in_blender(blender_bin, Path(args.blend), sub_args)
        return res.returncode

    bpy_mod = _require_bpy()
    scene = bpy_mod.context.scene
    t0 = time.perf_counter()
    raw_v = json.loads(Path(args.variants).read_text(encoding="utf-8"))
    variants = raw_v.get("variants", raw_v) if isinstance(raw_v, dict) else raw_v
    if not variants:
        raise ValueError("No variants found in --variants JSON")

    args.fast = True
    settings = _configure_render(bpy_mod, args)
    fp = Path(bpy_mod.data.filepath) if bpy_mod.data.filepath else None
    out_dir = Path(args.out).resolve() if args.out else (_default_preview_base(fp) / "choices")
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.range:
        lo_s, hi_s = args.range.split("-", 1)
        frames = list(range(int(lo_s), int(hi_s) + 1, max(1, int(args.step))))
        clips: list[tuple[str, Path]] = []
        fps_eff = settings["fps"] / max(1, int(args.step))
        with tempfile.TemporaryDirectory(prefix="choice_clips_") as td:
            troot = Path(td)
            for idx, var in enumerate(variants):
                lbl = str(var.get("label", f"Option {chr(65 + idx)}"))
                slug = re.sub(r"[^A-Za-z0-9._-]+", "_", lbl).strip("_")
                undo_fn = _apply_choice_variant(bpy_mod, var)
                try:
                    vdir = troot / f"v_{idx:02d}_{slug}"
                    pngs = _render_frames(bpy_mod, frames, vdir)
                    vmp4 = troot / f"v_{idx:02d}_{slug}.mp4"
                    _encode_video_chunk(pngs, vmp4, fps_eff, fast=True)
                    clips.append((lbl, vmp4))
                finally:
                    undo_fn()
            clip_out = Path(args.clip_out).resolve() if args.clip_out else (out_dir / "choices.mp4")
            _hstack_labelled_videos(clips, clip_out)
        receipt = {
            "mode": "choice-sheet-animation",
            "elapsed_sec": round(time.perf_counter() - t0, 3),
            "variants": [v.get("label") for v in variants],
            "frames": frames,
            "clip_out": str(clip_out),
            "settings": settings,
        }
        print(json.dumps(receipt, indent=2))
        return 0

    frames = _parse_frames(args.frames) if args.frames else [int(scene.frame_current)]
    items: list[dict[str, Any]] = []
    png_paths: list[Path] = []
    for idx, var in enumerate(variants):
        lbl = str(var.get("label", f"Option {chr(65 + idx)}"))
        slug = re.sub(r"[^A-Za-z0-9._-]+", "_", lbl).strip("_")
        for f in frames:
            scene.frame_set(f)
            undo_fn = _apply_choice_variant(bpy_mod, var)
            try:
                p = _render_single_png(bpy_mod, scene, f, out_dir / f"{idx:02d}_{slug}_f{f}.png")
                png_paths.append(p)
                items.append({
                    "name": p.name,
                    "label": lbl if len(frames) == 1 else f"{lbl} (f{f})",
                    "params": var,
                    "current": blender_review_html.png_data_uri(p),
                    "path": str(p),
                })
            finally:
                undo_fn()

    strip_out: Path | None = None
    if args.strip and png_paths:
        sp = Path(args.strip).resolve()
        if _build_contact_strip(png_paths, sp):
            strip_out = sp
    html_out = Path(args.html).resolve() if args.html else (out_dir / "choices.html")
    blender_review_html.write_review_html(items, html_out, title="Artistic Choice Sheet", meta={"default_grid": True})
    receipt = {
        "mode": "choice-sheet-still",
        "elapsed_sec": round(time.perf_counter() - t0, 3),
        "variants": [v.get("label") for v in variants],
        "frames": frames,
        "strip_png": str(strip_out) if strip_out else None,
        "choices_html": str(html_out),
        "settings": settings,
    }
    print(json.dumps(receipt, indent=2))
    return 0


# ---------------------------------------------------------------------------
# Subcommand: assets (CC0 Poly Haven / ambientCG / Blender Extensions)
# ---------------------------------------------------------------------------
def cmd_assets(args: argparse.Namespace) -> int:
    if args.action == "search":
        results: list[dict[str, Any]] = []
        if args.source in ("all", "polyhaven"):
            results.extend(blender_assets.search_polyhaven(args.query, asset_type=args.asset_type, limit=args.limit))
        if args.source in ("all", "ambientcg"):
            results.extend(blender_assets.search_ambientcg(args.query, asset_type=args.asset_type if args.asset_type != "all" else "", limit=args.limit))
        if args.source == "extensions":
            blender_bin = find_blender_executable(args.blender)
            print(json.dumps(blender_assets.search_blender_extensions(blender_bin, args.query), indent=2))
            return 0
        print(json.dumps({"query": args.query, "count": len(results), "results": results}, indent=2))
        return 0
    if args.action == "fetch":
        out_dir = Path(args.out).resolve()
        if args.source == "polyhaven":
            rec = blender_assets.fetch_polyhaven(args.id, out_dir, fmt=args.format, resolution=args.res)
        elif args.source == "ambientcg":
            rec = blender_assets.fetch_ambientcg(args.id, out_dir, resolution=args.res)
        else:
            raise ValueError(f"Unsupported fetch source: {args.source!r}")
        print(json.dumps(rec, indent=2))
        return 0
    raise ValueError(f"Unsupported assets action: {args.action!r}")


# ---------------------------------------------------------------------------
# Subcommand: compare-html & clean
# ---------------------------------------------------------------------------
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
        entry: dict[str, Any] = {
            "name": p.name,
            "label": p.stem,
            "current": blender_review_html.png_data_uri(p),
        }
        bp = before_dir / p.name if has_before else None
        if bp and bp.is_file():
            entry["before"] = blender_review_html.png_data_uri(bp)
        items.append(entry)

    out_html = Path(args.out).resolve() if args.out else (current_dir.parent / "review.html")
    blender_review_html.write_review_html(items, out_html, title=args.title)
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


# ---------------------------------------------------------------------------
# CLI Parser
# ---------------------------------------------------------------------------
def _add_blender_host_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--blend", help="Path to .blend file (when invoking from plain Python instead of inside Blender)")
    parser.add_argument("--blender", help="Explicit path to Blender executable (auto-discovered if omitted)")


def _add_render_flags(parser: argparse.ArgumentParser) -> None:
    _add_blender_host_flags(parser)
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
    parser.add_argument("--safe-bvh", action="store_true", help="6 GB VRAM safety mode: STATIC_BVH, auto-tile 192px, persistent_data=False")
    parser.add_argument("--tile-size", type=int, default=0, help="Explicit Cycles auto-tile size in px (0 = default)")
    parser.add_argument("--receipt", help="Optional JSON receipt output path")


# ---------------------------------------------------------------------------
# Subcommand: lint (Fast <2s Pre-Render Static Scene & Shader Hygiene Gate)
# ---------------------------------------------------------------------------
def cmd_lint(args: argparse.Namespace) -> int:
    if not _in_blender():
        if not args.blend:
            raise RuntimeError("Pass --blend <scene.blend> when running lint outside Blender.")
        blender_bin = find_blender_executable(args.blender)
        sub_args = ["lint"]
        if args.waive_sss:
            sub_args += ["--waive-sss", args.waive_sss]
        if args.strict:
            sub_args.append("--strict")
        if args.out:
            sub_args += ["--out", str(Path(args.out).resolve())]
        res = _run_self_in_blender(blender_bin, Path(args.blend), sub_args)
        return res.returncode

    bpy_mod = _require_bpy()
    scene = bpy_mod.context.scene
    waive_sss = {s.strip() for s in (args.waive_sss or "").split(",") if s.strip()}
    blocking: list[dict[str, Any]] = []
    advisories: list[dict[str, Any]] = []

    # 1. Blender 5.3 Cycles GPU safety settings
    if scene.render.engine == "CYCLES":
        if getattr(scene.cycles, "debug_bvh_type", "") != "STATIC_BVH":
            advisories.append({"code": "CYCLES_BVH_NOT_STATIC", "detail": f"debug_bvh_type={getattr(scene.cycles, 'debug_bvh_type', None)}"})
        if getattr(scene.cycles, "debug_use_spatial_splits", False):
            advisories.append({"code": "CYCLES_SPATIAL_SPLITS_ON", "detail": "debug_use_spatial_splits=True risks CUDA 700 on animated meshes"})
        if getattr(scene.cycles, "use_auto_tile", False):
            advisories.append({"code": "CYCLES_AUTO_TILE_ON", "detail": "use_auto_tile=True can degrade stability on 6 GB Blender 5.3 CUDA"})
        if scene.render.use_persistent_data:
            blocking.append({"code": "PERSISTENT_DATA_ON", "detail": "use_persistent_data=True risks 6 GB VRAM OOM across batches"})
    # Note: `save_version` is a Blender user preference (not stored in .blend), so under `--factory-startup`
    # it always defaults to 1; only warn when not running in factory-startup mode so `lint --strict` stays clean!
    if "--factory-startup" not in sys.argv and bpy_mod.context.preferences.filepaths.save_version != 0:
        advisories.append({"code": "SAVE_VERSION_NONZERO", "detail": f"save_version={bpy_mod.context.preferences.filepaths.save_version}"})

    # 2. Recursive SSS check on shadowless meshes + vertex-attribute -> Bump.Height hazard check
    def _scan_nt(nt, mat_name: str, check_sss: bool, seen: set):
        if not nt or nt in seen:
            return
        seen.add(nt)
        for nd in nt.nodes:
            if nd.type == "GROUP" and nd.node_tree:
                _scan_nt(nd.node_tree, mat_name, check_sss, seen)
            elif check_sss and nd.type == "BSDF_PRINCIPLED" and "Subsurface Weight" in nd.inputs:
                inp = nd.inputs["Subsurface Weight"]
                if inp.is_linked or float(inp.default_value) > 1e-4:
                    blocking.append({"code": "SSS_ON_SHADOWLESS_MESH", "material": mat_name, "node": nd.name, "linked": inp.is_linked, "value": round(float(inp.default_value), 4)})
            elif nd.type == "BUMP" and "Height" in nd.inputs and nd.inputs["Height"].is_linked:
                # BFS upstream from Bump.Height looking for scalar/color ShaderNodeAttribute ramps (e.g. vertex fade
                # feeding Height creates faceted triangle-gradient terraces; ignore Vector coordinate attributes like Rest position!).
                q = [(lk.from_node, lk.from_socket.name) for lk in nd.inputs["Height"].links]
                vis_b = set()
                while q:
                    cur, sock_nm = q.pop(0)
                    if (cur, sock_nm) in vis_b:
                        continue
                    vis_b.add((cur, sock_nm))
                    if cur.type == "ATTRIBUTE":
                        if sock_nm != "Vector":
                            blocking.append({"code": "VERTEX_ATTR_IN_BUMP_HEIGHT", "material": mat_name, "bump_node": nd.name, "attribute": cur.attribute_name})
                            break
                        continue
                    for i_s in cur.inputs:
                        if i_s.name == "Vector":
                            continue  # Texture coordinates driving procedural noise are safe!
                        for lk in i_s.links:
                            q.append((lk.from_node, lk.from_socket.name))

    for ob in bpy_mod.data.objects:
        if ob.type == "MESH":
            chk_sss = (not ob.visible_shadow) and (ob.name not in waive_sss)
            for slot in ob.material_slots:
                if slot.material and slot.material.use_nodes and slot.material.node_tree:
                    _scan_nt(slot.material.node_tree, f"{ob.name}:{slot.material.name}", chk_sss, set())
        # 3. Non-CONSTANT visibility / hide F-curves
        if ob.animation_data and ob.animation_data.action:
            for fc in blender_audit._iter_action_fcurves(ob.animation_data.action, ob.animation_data.action_slot):
                dp = getattr(fc, "data_path", "") or ""
                if dp in ("hide_render", "hide_viewport", "visible_camera", "visible_glossy", "visible_shadow", "visible_diffuse", "visible_transmission"):
                    non_const = [kp.interpolation for kp in fc.keyframe_points if kp.interpolation != "CONSTANT"]
                    if non_const:
                        blocking.append({"code": "NON_CONSTANT_VIS_FCURVE", "object": ob.name, "data_path": dp, "interpolations": sorted(set(non_const))})
        # 4. Invalid drivers
        if ob.animation_data:
            for drv in getattr(ob.animation_data, "drivers", []) or []:
                if not getattr(drv, "is_valid", True):
                    blocking.append({"code": "INVALID_DRIVER", "object": ob.name, "data_path": drv.data_path})

    # 5. Suspicious .001 material collisions
    mat_names = {m.name for m in bpy_mod.data.materials}
    for mn in sorted(mat_names):
        if mn.endswith(".001") and mn[:-4] in mat_names:
            advisories.append({"code": "MATERIAL_001_COLLISION", "material": mn})

    payload = {
        "mode": "lint",
        "blend": bpy_mod.data.filepath,
        "passed": len(blocking) == 0,
        "blocking_count": len(blocking),
        "advisory_count": len(advisories),
        "blocking": blocking,
        "advisories": advisories,
    }
    if args.out:
        op = Path(args.out).resolve()
        op.parent.mkdir(parents=True, exist_ok=True)
        op.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(payload, indent=2))
    if blocking:
        return 2
    if args.strict and advisories:
        return 1
    return 0


# ---------------------------------------------------------------------------
# Subcommand: xray (Fast <3s Pixel-to-Raycast Multi-Hit Root-Cause Diagnostic)
# ---------------------------------------------------------------------------
def cmd_xray(args: argparse.Namespace) -> int:
    if not _in_blender():
        if not args.blend:
            raise RuntimeError("Pass --blend <scene.blend> when running xray outside Blender.")
        blender_bin = find_blender_executable(args.blender)
        sub_args = ["xray", "--frame", str(args.frame)]
        if args.images_dir:
            sub_args += ["--images-dir", str(Path(args.images_dir).resolve())]
        if args.at:
            sub_args += ["--at", args.at]
        if args.box:
            sub_args += ["--box", args.box]
        if args.grid:
            sub_args += ["--grid", str(args.grid)]
        if args.mirror:
            sub_args += ["--mirror", args.mirror]
        if args.out:
            sub_args += ["--out", str(Path(args.out).resolve())]
        res = _run_self_in_blender(blender_bin, Path(args.blend), sub_args)
        return res.returncode

    import numpy as _np
    bpy_mod = _require_bpy()
    scene = bpy_mod.context.scene
    scene.frame_set(int(args.frame))
    deps = bpy_mod.context.evaluated_depsgraph_get()
    deps.update()
    cam = scene.camera
    if cam is None:
        raise RuntimeError("Scene has no active camera for xray.")

    arr = None
    W, H = float(scene.render.resolution_x), float(scene.render.resolution_y)
    if args.images_dir:
        img_p = Path(args.images_dir) / f"{int(args.frame)}.png"
        if img_p.is_file():
            im = bpy_mod.data.images.load(str(img_p), check_existing=False)
            try:
                iw, ih = im.size[0], im.size[1]
                if iw > 0 and ih > 0:
                    W, H = float(iw), float(ih)
                    arr = _np.array(im.pixels[:], dtype=_np.float32).reshape(ih, iw, 4)[::-1, :, :3]
            finally:
                bpy_mod.data.images.remove(im, do_unlink=True)

    pts_px: list[tuple[float, float]] = []
    if args.at:
        for pair in args.at.split(";"):
            pair = pair.strip()
            if not pair:
                continue
            xs, ys = pair.split(",", 1)
            pts_px.append((float(xs), float(ys)))
    elif args.box:
        x0, y0, x1, y1 = [float(v) for v in args.box.split(",")]
        g = max(2, int(args.grid or 4))
        for vy in _np.linspace(y0, y1, g):
            for ux in _np.linspace(x0, x1, g):
                pts_px.append((float(ux), float(vy)))
    else:
        g = max(2, int(args.grid or 4))
        for vy in _np.linspace(H * 0.15, H * 0.85, g):
            for ux in _np.linspace(W * 0.15, W * 0.85, g):
                pts_px.append((float(ux), float(vy)))

    tr, br, bl, tl = [cam.matrix_world @ c for c in cam.data.view_frame(scene=scene)]
    orig = cam.matrix_world.translation

    def _trace(o_vec, d_vec, require_attr: str = "visible_camera", max_hits: int = 4):
        out_h = []
        cur = o_vec.copy()
        for _ in range(max_hits * 3):
            ok, loc, norm, idx, obj, _ = scene.ray_cast(deps, cur, d_vec)
            if not ok:
                break
            cur = loc + d_vec * 0.002
            if not getattr(obj, require_attr, True):
                continue
            me = obj.evaluated_get(deps).data
            poly = me.polygons[idx]
            mname = obj.material_slots[poly.material_index].name if (obj.material_slots and poly.material_index < len(obj.material_slots) and obj.material_slots[poly.material_index].material) else "NONE"
            uv_val = None
            if me.uv_layers.active and poly.loop_indices:
                c_uv = me.uv_layers.active.data[poly.loop_indices[0]].uv
                uv_val = [round(float(c_uv.x), 4), round(float(c_uv.y), 4)]
            out_h.append({
                "object": obj.name,
                "material": mname,
                "loc": [round(float(loc.x), 3), round(float(loc.y), 3), round(float(loc.z), 3)],
                "normal": [round(float(norm.x), 3), round(float(norm.y), 3), round(float(norm.z), 3)],
                "uv": uv_val,
                "poly_index": int(idx),
            })
            if len(out_h) >= max_hits:
                break
        return out_h

    samples = []
    for px, py in pts_px:
        u, v = px / max(W, 1.0), py / max(H, 1.0)
        pt = tl.lerp(tr, u).lerp(bl.lerp(br, u), v)
        d = (pt - orig).normalized()
        hits = _trace(orig, d, "visible_camera", max_hits=4)
        rec: dict[str, Any] = {"px": [round(px, 1), round(py, 1)], "hits": hits}
        if arr is not None:
            ix = min(arr.shape[1] - 1, max(0, int(round(px))))
            iy = min(arr.shape[0] - 1, max(0, int(round(py))))
            rgb = arr[iy, ix]
            rec["rgb"] = [round(float(rgb[0]), 3), round(float(rgb[1]), 3), round(float(rgb[2]), 3)]
            rec["luma"] = round(float(0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]), 4)
        if args.mirror and hits and hits[0]["object"] == args.mirror:
            from mathutils import Vector as _Vec
            mloc = _Vec(hits[0]["loc"])
            mnorm = _Vec(hits[0]["normal"])
            rd = d.reflect(mnorm).normalized()
            rec["mirror_hits"] = _trace(mloc + rd * 0.01, rd, "visible_glossy", max_hits=2)
        samples.append(rec)

    payload = {
        "mode": "xray",
        "frame": int(args.frame),
        "coord_space": [int(W), int(H)],
        "samples": samples,
    }
    if args.out:
        op = Path(args.out).resolve()
        op.parent.mkdir(parents=True, exist_ok=True)
        op.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(payload, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_inspect = sub.add_parser("inspect", help="Print scene summary or --deep blueprint JSON without rendering")
    _add_blender_host_flags(p_inspect)
    p_inspect.add_argument("--deep", action="store_true", help="Emit complete modifier stacks, GeoNodes inputs, material nodes, drivers, F-curve digests, and shared dependencies")
    p_inspect.add_argument("--compact", action="store_true", help="Minify JSON output to cut token footprint by ~45%%")
    p_inspect.add_argument("--frame", type=int, help="Optional frame to evaluate for --deep bounds")
    p_inspect.add_argument("--objects", help="Optional comma-separated substring filter for --deep objects")
    p_inspect.add_argument("--out", help="Optional JSON file path to write inspect output")
    p_inspect.set_defaults(func=cmd_inspect)

    p_snap = sub.add_parser("snapshot", help="Capture structural, animated envelope, material, and mesh-sanity JSON snapshot")
    _add_blender_host_flags(p_snap)
    p_snap.add_argument("--frames", help="Explicit frames to sample (e.g. 1,60,180,360,577,680)")
    p_snap.add_argument("--sample-count", type=int, default=9, help="Evenly spaced timeline samples when --frames is omitted (default: 9)")
    p_snap.add_argument("--contract", help="Optional custom numeric invariants JSON file to evaluate")
    p_snap.add_argument("--full-hash", action="store_true", help="Compute full-file SHA-256 for immutable source lock")
    p_snap.add_argument("--out", help="Output JSON snapshot path")
    p_snap.set_defaults(func=cmd_snapshot)

    p_diff = sub.add_parser("diff-audit", help="Compare working.blend vs prev.blend and/or immutable orig.blend; emit Side-Effects & Diff Report")
    p_diff.add_argument("--working", help="Working .blend or cached snapshot .json (defaults to open .blend inside Blender)")
    p_diff.add_argument("--prev", help="Previous pass .blend or cached snapshot .json")
    p_diff.add_argument("--orig", help="Immutable original user baseline .blend or cached snapshot .json")
    p_diff.add_argument("--blender", help="Explicit Blender executable path (auto-discovered if omitted)")
    p_diff.add_argument("--frames", help="Explicit frames to sample across baselines")
    p_diff.add_argument("--sample-count", type=int, default=9, help="Timeline samples when --frames omitted (default: 9)")
    p_diff.add_argument("--allowed-objects", help="Comma-separated object names intentionally edited in this pass")
    p_diff.add_argument("--allowed-categories", help="Comma-separated categories intentionally edited (mesh,modifiers,animation,camera,lighting,materials,compositor,lookdev)")
    p_diff.add_argument("--contract", help="Optional custom numeric invariants JSON file")
    p_diff.add_argument("--size-tol-pct", type=float, default=3.0, help="Bounding-box/scale drift tolerance %% (default: 3.0)")
    p_diff.add_argument("--pos-tol", type=float, default=0.02, help="Absolute centroid/camera position drift tolerance (default: 0.02)")
    p_diff.add_argument("--motion-flatten-pct", type=float, default=40.0, help="Authored motion/deform flattening threshold %% (default: 40.0)")
    p_diff.add_argument("--out", help="Optional JSON report path")
    p_diff.add_argument("--markdown", help="Optional Markdown Side-Effects Report path")
    p_diff.add_argument("--json", dest="json_out", action="store_true", help="Print JSON instead of Markdown to stdout")
    p_diff.add_argument("--check-freshness", action="store_true", help="Fail if contract-referenced JSON/CSV sidecars are older than --working .blend")
    p_diff.add_argument("--fail-on-regression", action="store_true", help="Exit with code 2 if critical unintended regressions are detected")
    p_diff.set_defaults(func=cmd_diff_audit)

    p_lint = sub.add_parser("lint", help="Fast <2s pre-render static lint for CUDA 5.3 SSS, Bump.Height vertex-attr hazards, non-CONSTANT visibility F-curves, and drivers")
    _add_blender_host_flags(p_lint)
    p_lint.add_argument("--waive-sss", default="", help="Comma-separated shadowless object names allowed to keep Subsurface Weight > 0")
    p_lint.add_argument("--strict", action="store_true", help="Exit 1 on advisories as well as exit 2 on blocking defects")
    p_lint.add_argument("--out", help="Optional JSON output path")
    p_lint.set_defaults(func=cmd_lint)

    p_xray = sub.add_parser("xray", help="Fast <3s pixel-to-raycast multi-hit + mirror-reflection + luminance root-cause diagnostic")
    _add_blender_host_flags(p_xray)
    p_xray.add_argument("--frame", type=int, required=True, help="Frame number to inspect")
    p_xray.add_argument("--images-dir", help="Optional directory containing <frame>.png to read exact pixel RGB/luma")
    p_xray.add_argument("--at", help="Semicolon-separated pixel coordinates 'x1,y1;x2,y2' (top-left origin)")
    p_xray.add_argument("--box", help="Top-left pixel ROI 'x0,y0,x1,y1' sampled on a --grid x --grid lattice")
    p_xray.add_argument("--grid", type=int, default=4, help="Grid samples per axis for --box or default frame scan (default: 4)")
    p_xray.add_argument("--mirror", help="Optional mirror object name to trace secondary glossy reflection rays")
    p_xray.add_argument("--out", help="Optional JSON output path")
    p_xray.set_defaults(func=cmd_xray)

    p_still = sub.add_parser("still", help="Render targeted keyframes or border crops")
    p_still.add_argument("--frames", required=True, help="Comma-separated frames or ranges, e.g. 1,569,573-577")
    _add_render_flags(p_still)
    p_still.set_defaults(func=cmd_still)

    p_style = sub.add_parser("style-preview", help="Sub-10s lookdev fast path: hero frames, border crop, in-process parameter sweep, strip, and live-grade HTML")
    p_style.add_argument("--frames", default="auto", help="Hero frame(s), 'current', or 'auto' (default: 1 midpoint for --sweep, 3 keyframes otherwise)")
    p_style.add_argument("--sweep", help="In-process non-destructive parameter sweep, e.g. 'exposure=-0.4,0,0.4' or 'mat:Skin.Roughness=0.2,0.35,0.5'")
    p_style.add_argument("--crop-center", type=float, help="Centered border crop fraction in [0.1..1.0] (e.g. 0.5 = 25%% area at native scale)")
    p_style.add_argument("--strip", help="Optional contact-strip PNG output path")
    p_style.add_argument("--html", help="Optional interactive lookdev/live-grade HTML output path (auto-generated on --sweep unless --no-html)")
    p_style.add_argument("--no-html", action="store_true", help="Skip generating lookdev HTML")
    p_style.add_argument("--no-fast", action="store_true", help="Disable default fast Cycles bounce caps")
    p_style.add_argument("--title", default="", help="Custom Lookdev HTML title")
    _add_render_flags(p_style)
    p_style.set_defaults(func=cmd_style_preview, scale=60, samples=6)

    p_clip = sub.add_parser("clip", help="Render a short or full frame window with live progressive MP4 streaming & VRAM-safe worker recycling")
    p_clip.add_argument("--range", default="full", help="Inclusive frame range start-end, or 'full' for entire scene timeline (default: full)")
    p_clip.add_argument("--step", type=int, default=1, help="Frame step (default: 1)")
    p_clip.add_argument("--clip-out", help="Output MP4 path (default: sibling clip.mp4)")
    p_clip.add_argument("--audio", help="Optional audio WAV/file aligned to scene timeline")
    p_clip.add_argument("--delete-frames", action="store_true", help="Render frames in a temp directory and delete them after encoding the MP4")
    p_clip.add_argument("--flush-every", type=int, default=24, help="Progressively update the output MP4 every N rendered frames (0 = encode once at end; default: 24)")
    p_clip.add_argument("--batch-frames", type=int, default=None, help="Recycle Blender subprocess every N frames to prevent 6 GB GPU OOM (default: auto 48 on Cycles > 48 frames; 0 = single process)")
    p_clip.add_argument("--no-recover-oom", dest="recover_oom", action="store_false", help="Disable automatic CUDA/OptiX OOM recovery in batched mode")
    p_clip.add_argument("--no-cpu-fallback", dest="cpu_fallback", action="store_false", help="Disable CPU fallback for single GPU-crashing frames")
    p_clip.add_argument("--frame-timeout", type=int, default=180, help="Kill & recover a stalled worker if no frame lands within N seconds (default: 180)")
    _add_render_flags(p_clip)
    p_clip.set_defaults(func=cmd_clip, recover_oom=True, cpu_fallback=True)

    p_worker = sub.add_parser("_render-worker", help=argparse.SUPPRESS)
    p_worker.add_argument("--frames", required=True)
    _add_render_flags(p_worker)
    p_worker.set_defaults(func=cmd_render_worker)

    p_pb = sub.add_parser("playblast-audit", help="5-12s Workbench Clay-Cavity + Flat Color-ID pre-Cycles visibility & topology gate")
    _add_blender_host_flags(p_pb)
    p_pb.add_argument("--mode", default="both", choices=("color-id", "clay-cavity", "both"))
    p_pb.add_argument("--frames", help="Comma-separated beat frames (e.g. 1,30,120,345,626,960)")
    p_pb.add_argument("--range", help="Optional frame range start-end or 'full'")
    p_pb.add_argument("--step", type=int, default=4, help="Frame step for --range (default: 4)")
    p_pb.add_argument("--color-map", help="JSON mapping semantic groups to object/material globs and RGB triples")
    p_pb.add_argument("--scale", type=int, default=50, help="Resolution percentage (default: 50)")
    p_pb.add_argument("--out", help="Output directory for audit frames")
    p_pb.add_argument("--strip", help="Optional side-by-side contact strip PNG")
    p_pb.add_argument("--clip-out", help="Optional side-by-side MP4 playblast")
    p_pb.add_argument("--audit-out", help="Optional color_id_audit.json output path")
    p_pb.set_defaults(func=cmd_playblast_audit)

    p_ch = sub.add_parser("choice-sheet", help="Fast multi-option visual/animation choice sheet (Option A/B/C) to resolve artistic ambiguity before full renders")
    p_ch.add_argument("--variants", required=True, help="JSON list of artistic option specs (label, show_objects, hide_objects, sweeps, python_hook)")
    p_ch.add_argument("--frames", help="Hero frame(s) for still choice sheet")
    p_ch.add_argument("--range", help="Short animation range start-end for side-by-side labelled MP4 choices")
    p_ch.add_argument("--step", type=int, default=2, help="Frame step for animation choice sheet (default: 2)")
    p_ch.add_argument("--strip", help="Optional contact strip PNG path")
    p_ch.add_argument("--clip-out", help="Output side-by-side MP4 path when --range is set")
    p_ch.add_argument("--html", help="Interactive choices.html output path")
    _add_render_flags(p_ch)
    p_ch.set_defaults(func=cmd_choice_sheet, scale=50, samples=4)

    p_as = sub.add_parser("assets", help="Search and fetch free CC0 Blender assets (Poly Haven, ambientCG, Blender Extensions)")
    p_as.add_argument("action", choices=("search", "fetch"))
    p_as.add_argument("--source", default="polyhaven", choices=("all", "polyhaven", "ambientcg", "extensions"))
    p_as.add_argument("--query", default="", help="Search keywords")
    p_as.add_argument("--type", dest="asset_type", default="all", help="Asset type filter (e.g. models, textures, hdris)")
    p_as.add_argument("--limit", type=int, default=12)
    p_as.add_argument("--id", default="", help="Asset ID for fetch")
    p_as.add_argument("--format", default="blend", help="Poly Haven format (blend, gltf, hdr, etc.)")
    p_as.add_argument("--res", default="1k", help="Resolution (1k, 2k, 4k)")
    p_as.add_argument("--out", default="assets", help="Destination assets directory")
    p_as.add_argument("--blender", help="Explicit Blender executable path for extensions")
    p_as.set_defaults(func=cmd_assets)

    p_html = sub.add_parser("compare-html", help="Build standalone interactive before/after & live-grade review HTML")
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
