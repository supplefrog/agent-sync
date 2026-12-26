"""Lean iterative Blender CLI orchestrator: diagnostics, anti-regression audits, lookdev previews, VRAM-safe clips, and hygiene.

Heavy logic lives in single-responsibility sibling modules:
- blender_render_ops.py        : still, style-preview, clip, playblast-audit, choice-sheet (VRAM-safe recycling)
- blender_diagnostics.py       : render_visible, WorldBVHProxy, 3-tier lint, hardened xray, ab-crop, surface-profile
- blender_audit.py             : inspect --deep, snapshot, diff-audit, diff_parity, compute_dirty_scope
- blender_contract_v2.py       : two-tier hard_user_rules / soft_assumptions contract evaluators
- blender_golden_flip.py       : NVIDIA FLIP perceptual golden-zone gate with manifest freshness checks
- blender_lightgroup_relight.py: native MULTI_LAYER_IMAGE OpenEXR capture + OCIO 3D LUT + 60 FPS workbench
- blender_qa_brief.py          : spec-locked anti-drift VLM brief generator
- blender_assets.py            : CC0 Poly Haven / ambientCG / Blender Extensions search & fetch
- blender_review_html.py       : standalone unified interactive review & live-grade HTML
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Ensure sibling helper modules import reliably under `blender --factory-startup --python ...`
_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import importlib  # noqa: E402
import blender_review_image as review_image  # noqa: E402


class _LazyMod:
    """Defer heavy sibling imports until first attribute access (keeps fast CLI subcommands <30 ms)."""

    def __init__(self, mod_name: str) -> None:
        self._name = mod_name
        self._mod: Any = None

    def _load(self) -> Any:
        if self._mod is None:
            self._mod = importlib.import_module(self._name)
        return self._mod

    def __getattr__(self, item: str) -> Any:
        return getattr(self._load(), item)


blender_assets = _LazyMod("blender_assets")
blender_audit = _LazyMod("blender_audit")
blender_diagnostics = _LazyMod("blender_diagnostics")
blender_golden_flip = _LazyMod("blender_golden_flip")
blender_lightgroup_relight = _LazyMod("blender_lightgroup_relight")
blender_qa_brief = _LazyMod("blender_qa_brief")
blender_render_ops = _LazyMod("blender_render_ops")
blender_review_html = _LazyMod("blender_review_html")


RESULT_SENTINEL = "__BP_RESULT__:"
EVENT_SENTINEL = "__BP_EVENT__:"
METRIC_SENTINEL = "__BP_METRIC__:"
_IN_BATCH = False
_LAST_OP_RESULT: dict[str, Any] | None = None

GPU_FAULT_PATTERNS = (
    "out of memory in cuda",
    "system is out of gpu and shared host memory",
    "cuda_error_out_of_memory",
    "illegal address in cuda queue",
    "illegal memory access was encountered",
    "optix_error",
    "cuda_error_",
    "failed to allocate",
)


_NEG_VALUE_FLAGS = {"--band", "--box", "--at", "--crop", "--sweep"}


def _cli_args(argv: list[str]) -> list[str]:
    raw = argv[argv.index("--") + 1 :] if "--" in argv else argv[1:]
    # Normalize `--band -1.0,0.8` -> `--band=-1.0,0.8` so argparse never misreads negative coordinates as flags!
    out: list[str] = []
    i = 0
    while i < len(raw):
        a = raw[i]
        if a in _NEG_VALUE_FLAGS and i + 1 < len(raw) and raw[i + 1].startswith("-"):
            out.append(f"{a}={raw[i + 1]}")
            i += 2
            continue
        out.append(a)
        i += 1
    return out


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
            "This subcommand requires Blender (pass --blend <scene.blend> from Python, "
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

    raise FileNotFoundError("Could not locate Blender executable. Pass --blender <path>, set BLENDER_BIN, or add blender to PATH.")


def _configure_temp_driver_caches() -> Path:
    cache_root = Path(tempfile.gettempdir()) / "blender-cycles-cache"
    for key in ("OPTIX_CACHE_PATH", "CUDA_CACHE_PATH"):
        sub = cache_root / key.lower()
        sub.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault(key, str(sub))
    return cache_root


def _worker_env() -> dict[str, str]:
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    cache_root = _configure_temp_driver_caches()
    env.setdefault("OPTIX_CACHE_PATH", str(cache_root / "optix_cache_path"))
    env.setdefault("CUDA_CACHE_PATH", str(cache_root / "cuda_cache_path"))
    return env


def _default_preview_base(blend_path: Path | None) -> Path:
    if not blend_path:
        return Path.cwd() / "preview"
    parent = blend_path.resolve().parent
    # If staging .blend lives in system TEMP, prefer CWD/preview over polluting %TEMP%
    try:
        if Path(tempfile.gettempdir()).resolve() in parent.parents or parent == Path(tempfile.gettempdir()).resolve():
            return Path.cwd() / "preview"
    except Exception:
        pass
    base = parent.parent if parent.name.lower() in ("scene", "work", "scenes", "outputs") else parent
    return base / "preview"


def _default_preview_current(bpy_mod) -> Path:
    fp = Path(bpy_mod.data.filepath) if bpy_mod.data.filepath else None
    return _default_preview_base(fp) / "current"


def _log_timing(preview_base: Path, op: str, total_s: float, rc: int, stdout_bytes: int, extra: dict[str, Any] | None = None) -> None:
    try:
        preview_base.mkdir(parents=True, exist_ok=True)
        entry: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "op": op,
            "total_s": round(total_s, 3),
            "rc": rc,
            "stdout_bytes": stdout_bytes,
        }
        if extra:
            entry.update(extra)
        with (preview_base / "timings.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
    except Exception:
        pass


def _strip_host_flags(raw_args: list[str]) -> list[str]:
    """Generic argv passthrough: strip --blend and --blender (plus their values) for in-Blender relaunch."""
    out: list[str] = []
    i = 0
    while i < len(raw_args):
        a = raw_args[i]
        if a in ("--blend", "--blender"):
            i += 2
            continue
        if a.startswith("--blend=") or a.startswith("--blender="):
            i += 1
            continue
        out.append(a)
        i += 1
    return out


def _run_self_in_blender(
    blender_bin: str,
    blend_path: Path | None,
    sub_args: list[str],
    *,
    op_name: str = "op",
    log_base: Path | None = None,
    verbose: bool = False,
    capture_only: bool = False,
    timeout_sec: int | None = None,
) -> subprocess.CompletedProcess:
    """Run this script inside headless Blender (`--factory-startup -b --python-exit-code 7`).

    Redirects raw Blender/Cycles chatter into `<log_base>/logs/<op>.log` and `<log_base>/last.log`,
    records `<log_base>/timings.jsonl` with `{total_s, work_s, overhead_s, rc, stdout_bytes}`,
    enforces a subprocess timeout against hung GPU kernels, and surfaces only clean structured
    results/events to stdout unless `--verbose` is set.
    """
    t0 = time.perf_counter()
    cmd = [blender_bin, "--factory-startup", "-b"]
    if blend_path is not None:
        cmd.append(str(blend_path.resolve()))
    cmd += ["--python-exit-code", "7", "--python", str(Path(__file__).resolve()), "--", *sub_args]
    eff_timeout = timeout_sec if timeout_sec is not None else (600 if op_name in ("style-preview", "style_preview_chunk", "batch", "relight-capture", "ab-crop", "choice-sheet", "still", "clip") else 180)
    try:
        res = subprocess.run(cmd, env=_worker_env(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False, timeout=eff_timeout)
    except subprocess.TimeoutExpired as exc:
        elapsed = time.perf_counter() - t0
        raw_partial = (exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or ""))
        res = subprocess.CompletedProcess(cmd, returncode=124, stdout=raw_partial + f"\nERROR: Blender worker timed out after {eff_timeout}s\n")
    else:
        elapsed = time.perf_counter() - t0
    raw_out = res.stdout or ""

    if log_base is not None:
        base = log_base
    else:
        tmp_root = Path(tempfile.gettempdir()).resolve()
        in_tmp = False
        if blend_path is not None:
            try:
                bp_p = blend_path.resolve().parent
                in_tmp = (bp_p == tmp_root) or (tmp_root in bp_p.parents)
            except Exception:
                in_tmp = False
        if in_tmp:
            inferred = None
            for idx_a, tok in enumerate(sub_args):
                if tok in ("--out", "--audit-out", "--receipt") and idx_a + 1 < len(sub_args):
                    cand = Path(sub_args[idx_a + 1]).resolve()
                    if tmp_root not in cand.parents and cand.parent != tmp_root:
                        inferred = cand.parent if cand.suffix else cand
                        break
            if inferred is not None:
                base = inferred
            elif capture_only:
                base = tmp_root / "blender-preview-logs"
            else:
                base = _default_preview_base(blend_path)
        else:
            base = _default_preview_base(blend_path)
    try:
        logs_dir = base / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        safe_op = re.sub(r"[^A-Za-z0-9._-]+", "_", op_name)
        (logs_dir / f"{safe_op}.log").write_text(raw_out, encoding="utf-8", errors="replace")
        (base / "last.log").write_text(raw_out, encoding="utf-8", errors="replace")
    except Exception:
        pass

    work_s: float | None = None
    for line in raw_out.splitlines():
        if line.startswith(METRIC_SENTINEL):
            try:
                md = json.loads(line[len(METRIC_SENTINEL):])
                if md.get("work_s") is not None:
                    work_s = float(md["work_s"])
            except Exception:
                pass
    t_extra: dict[str, Any] = {}
    if work_s is not None:
        t_extra["work_s"] = round(work_s, 3)
        t_extra["overhead_s"] = round(max(0.0, elapsed - work_s), 3)

    if capture_only:
        _log_timing(base, op_name, elapsed, res.returncode, 0, extra=t_extra)
        return res

    if verbose:
        sys.stdout.write(raw_out)
        sys.stdout.flush()
        _log_timing(base, op_name, elapsed, res.returncode, len(raw_out.encode("utf-8", errors="replace")), extra=t_extra)
        return res

    want_json = ("--json" in sub_args)
    emitted_lines: list[str] = []
    for line in raw_out.splitlines():
        if line.startswith(RESULT_SENTINEL):
            txt = line[len(RESULT_SENTINEL):]
            print(txt)
            emitted_lines.append(txt)
        elif (not want_json) and line.startswith(EVENT_SENTINEL):
            txt = line[len(EVENT_SENTINEL):]
            print(txt, flush=True)
            emitted_lines.append(txt)

    emitted_bytes = len("\n".join(emitted_lines).encode("utf-8", errors="replace"))
    _log_timing(base, op_name, elapsed, res.returncode, emitted_bytes, extra=t_extra)

    if res.returncode != 0 and not emitted_lines:
        tail = [ln for ln in raw_out.splitlines() if ln.strip()][-20:]
        sys.stderr.write("\n".join(tail) + "\n")
        sys.stderr.flush()
    return res


def _auto_json_out(op_name: str) -> Path:
    """Default on-disk JSON sink when an op runs without --out so stdout stays concise <= 25 lines."""
    fp = None
    if _in_blender():
        import bpy  # type: ignore
        fp = Path(bpy.data.filepath) if bpy.data.filepath else None
    base = _default_preview_base(fp)
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", op_name)
    return base / f"{safe}.json"


def _emit_result(payload: dict[str, Any], *, out_path: str | None = None, json_full: bool = False, compact_summary: str | None = None) -> None:
    """Emit structured output cleanly both inside Blender (with sentinel) and plain Python."""
    global _LAST_OP_RESULT
    _LAST_OP_RESULT = payload

    if out_path:
        op = Path(out_path).resolve()
        op.parent.mkdir(parents=True, exist_ok=True)
        op.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if _in_blender() and not _IN_BATCH and payload.get("elapsed_sec") is not None:
        print(f"{METRIC_SENTINEL}{json.dumps({'work_s': payload['elapsed_sec']})}", flush=True)

    if compact_summary and not json_full:
        out_str = compact_summary
    else:
        out_str = json.dumps(payload, separators=(",", ":")) if not json_full else json.dumps(payload, indent=2)

    if _IN_BATCH:
        return
    if _in_blender():
        for ln in out_str.splitlines():
            print(f"{RESULT_SENTINEL}{ln}", flush=True)
    else:
        print(out_str, flush=True)


def _emit_event(event_obj: dict[str, Any]) -> None:
    line = json.dumps(event_obj)
    if _in_blender():
        print(f"{EVENT_SENTINEL}{line}", flush=True)
    else:
        print(line, flush=True)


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


def _review_files(folder: Path):
    # Do not broaden --clean-out to unrelated JPEGs in the working folder.
    yield from folder.glob("*.png")
    yield from (p for p in folder.glob("*.jpg") if p.stem.lstrip("-").isdigit())


def _prepare_output_dir(out_dir: Path, save_before: bool, clean_out: bool) -> Path | None:
    out_dir.mkdir(parents=True, exist_ok=True)
    existing = list(_review_files(out_dir))
    before_dir: Path | None = None
    if save_before:
        before_dir = out_dir.parent / "before"
        before_dir.mkdir(parents=True, exist_ok=True)
        if existing:
            for stale in _review_files(before_dir):
                stale.unlink()
            for png in existing:
                png.replace(before_dir / png.name)
    elif clean_out:
        for png in existing:
            png.unlink()
        for meta_nm in ("photometry.json", ".render-manifest.json"):
            mp = out_dir / meta_nm
            if mp.is_file():
                mp.unlink()
    return before_dir


def _configure_render(bpy_mod, args: argparse.Namespace) -> dict[str, Any]:
    _configure_temp_driver_caches()
    bpy_mod.context.preferences.filepaths.save_version = 0
    scene = bpy_mod.context.scene
    res_x = scene.render.resolution_x
    res_y = scene.render.resolution_y

    engine = _set_engine(scene, getattr(args, "engine", "auto"))
    device_used = "N/A"
    if engine == "CYCLES":
        device_used = _set_cycles_device(bpy_mod, scene, getattr(args, "device", "auto"))
        scene.cycles.samples = int(getattr(args, "samples", 8))
        scene.cycles.use_denoising = not bool(getattr(args, "no_denoise", False))
        scene.render.use_persistent_data = bool(getattr(args, "persistent_data", False))
        if getattr(args, "fixed_seed", False):
            scene.cycles.use_animated_seed = False
            scene.cycles.seed = 0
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
            scene.eevee.taa_render_samples = min(int(scene.eevee.taa_render_samples), max(4, int(getattr(args, "samples", 8))))

    scene.render.resolution_percentage = int(getattr(args, "scale", 50))
    scene.render.use_sequencer = False
    comp_mode = getattr(args, "compositor", "keep")
    if comp_mode == "on":
        scene.render.use_compositing = True
    elif comp_mode == "off":
        scene.render.use_compositing = False
    elif comp_mode == "keep" and getattr(args, "fast", False) and engine in ("BLENDER_WORKBENCH", "BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
        scene.render.use_compositing = False

    crop_spec = getattr(args, "crop", None)
    crop_center = getattr(args, "crop_center", None)
    if crop_center is not None and not crop_spec:
        frac = float(crop_center)
        if not (0.1 <= frac <= 1.0):
            raise ValueError(f"--crop-center must be in [0.1, 1.0] (got {frac})")
        w = max(16, int(round(res_x * frac)))
        h = max(16, int(round(res_y * frac)))
        crop_spec = f"{(res_x - w) // 2},{(res_y - h) // 2},{w},{h}"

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
    # Photometry, fixed-seed golden tests, clip intermediates and diagnostic passes stay lossless.
    review = getattr(args, "func", None) in (cmd_still, cmd_choice_sheet) and not getattr(args, "range", None)
    has_alpha = scene.render.film_transparent or (scene.render.use_compositing and (
        getattr(scene, "compositing_node_group", None) or getattr(scene, "node_tree", None)
    ))
    strip = getattr(args, "strip", None)
    if review and not (has_alpha or review_image.lossless(args) or (strip and Path(strip).suffix.lower() == ".png")):
        scene.render.image_settings.file_format = "JPEG"
        scene.render.image_settings.quality = 88
    elif scene.render.film_transparent:
        scene.render.image_settings.color_mode = "RGBA"

    return {
        "blender_version": bpy_mod.app.version_string,
        "image_format": scene.render.image_settings.file_format,
        "engine": engine,
        "device": device_used,
        "denoiser": getattr(scene.cycles, "denoiser", None) if (engine == "CYCLES" and scene.cycles.use_denoising) else None,
        "fixed_seed": bool(getattr(args, "fixed_seed", False)),
        "persistent_data": scene.render.use_persistent_data,
        "safe_bvh": bool(getattr(args, "safe_bvh", False)),
        "fast": bool(getattr(args, "fast", False)),
        "scale": int(getattr(args, "scale", 50)),
        "samples": int(getattr(args, "samples", 8)) if engine == "CYCLES" else None,
        "crop": crop_spec,
        "compositor": scene.render.use_compositing,
        "fps": round(scene.render.fps / scene.render.fps_base, 6),
        "frame_start": int(scene.frame_start),
        "frame_end": int(scene.frame_end),
    }


def _settings_hash(settings: dict[str, Any]) -> str:
    if settings.get("override_settings_hash"):
        return str(settings["override_settings_hash"])
    # Exclude non-visual memory-management flags (safe_bvh, persistent_data) so VRAM-safe retries keep stable hashes!
    keys = ("blender_version", "engine", "device", "denoiser", "fixed_seed", "fast", "scale", "samples", "crop", "compositor")
    if settings.get("image_format") == "JPEG":
        keys += ("image_format",)
    payload = json.dumps({k: settings.get(k) for k in keys}, sort_keys=True)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def _sha256_path(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1_048_576), b""):
            h.update(chunk)
    return h.hexdigest()


def _acquire_file_lock(lock_path: Path, timeout_s: float = 10.0, stale_s: float = 30.0) -> int | None:
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f"{os.getpid()}\n".encode("ascii"))
            return fd
        except FileExistsError:
            try:
                if lock_path.is_file() and (time.time() - lock_path.stat().st_mtime) > stale_s:
                    lock_path.unlink(missing_ok=True)
                    continue
            except OSError:
                pass
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Timed out waiting for manifest lock {lock_path}")
            time.sleep(0.02)


def _release_file_lock(fd: int | None, lock_path: Path) -> None:
    if fd is not None:
        try:
            os.close(fd)
        except OSError:
            pass
    try:
        lock_path.unlink(missing_ok=True)
    except OSError:
        pass


def _blend_provenance_meta(blend_path: Path | None) -> dict[str, Any]:
    raw = blender_golden_flip.read_staging_provenance(blend_path)
    if not raw:
        return {}
    info: dict[str, Any] = {
        "blend_path": raw["path"],
        "blend_size": raw["size"],
        "blend_mtime_ns": raw["mtime_ns"],
        "build_id": raw["build_id"],
    }
    for k in ("mode", "bvh_scope"):
        if k in raw:
            info[k] = raw[k]
    return info


def _update_render_manifest(
    out_dir: Path,
    frames: list[int],
    blend_path: Path | None,
    settings: dict[str, Any],
    *,
    blend_meta: dict[str, Any] | None = None,
    replace_partials: dict[int, Path] | None = None,
) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    mp = out_dir / ".render-manifest.json"
    lock_p = out_dir / ".render-manifest.lock"
    bmeta = blend_meta if blend_meta is not None else _blend_provenance_meta(blend_path)
    shash = _settings_hash(settings)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    fd = _acquire_file_lock(lock_p)
    try:
        cur = json.loads(mp.read_text(encoding="utf-8")) if mp.is_file() else {"schema": "blender-render-manifest/v2", "frames": {}}
        for f in frames:
            jpeg = settings.get("image_format") == "JPEG"
            p = out_dir / (f"{f}.jpg" if jpeg else f"{f}.png")
            if replace_partials and f in replace_partials:
                replace_partials[f].replace(p)
            if p.is_file():
                entry: dict[str, Any] = {
                    "frame": f,
                    "rendered_at": ts,
                    "settings_hash": shash,
                    ("jpeg_sha256" if jpeg else "png_sha256"): _sha256_path(p),
                    "scale": settings.get("scale"),
                    "samples": settings.get("samples"),
                    "device": settings.get("device"),
                    **bmeta,
                }
                if settings.get("recovered_from_oom"):
                    entry["recovered_from_oom"] = True
                    entry["actual_device"] = settings.get("actual_device")
                    entry["actual_denoiser"] = settings.get("actual_denoiser")
                cur.setdefault("frames", {})[str(f)] = entry
        tmp_mp = out_dir / f".render-manifest.{os.getpid()}.{time.time_ns()}.tmp"
        tmp_mp.write_text(json.dumps(cur, indent=2), encoding="utf-8")
        tmp_mp.replace(mp)
    finally:
        _release_file_lock(fd, lock_p)
    return mp


def _harmonize_oom_manifest_hashes(out_dir: Path, frames: list[int]) -> None:
    """Align any frame-0 CPU OOM fallback entry to the primary resolved GPU settings_hash in this run."""
    mp = out_dir / ".render-manifest.json"
    if not mp.is_file():
        return
    lock_p = out_dir / ".render-manifest.lock"
    fd = _acquire_file_lock(lock_p)
    try:
        cur = json.loads(mp.read_text(encoding="utf-8"))
        fmap = cur.get("frames") or {}
        primary_hash = None
        for f in frames:
            e = fmap.get(str(f))
            if isinstance(e, dict) and (not e.get("recovered_from_oom")) and e.get("settings_hash"):
                primary_hash = str(e["settings_hash"])
                break
        if not primary_hash:
            return
        changed = False
        for f in frames:
            e = fmap.get(str(f))
            if isinstance(e, dict) and e.get("recovered_from_oom") and e.get("settings_hash") != primary_hash:
                e["settings_hash"] = primary_hash
                changed = True
        if changed:
            tmp_mp = out_dir / f".render-manifest.{os.getpid()}.{time.time_ns()}.tmp"
            tmp_mp.write_text(json.dumps(cur, indent=2), encoding="utf-8")
            tmp_mp.replace(mp)
    finally:
        _release_file_lock(fd, lock_p)


def _record_strip_in_manifest(out_dir: Path, strip_path: Path, frames: list[int]) -> None:
    if not strip_path.is_file():
        return
    mp = out_dir / ".render-manifest.json"
    lock_p = out_dir / ".render-manifest.lock"
    fd = _acquire_file_lock(lock_p)
    try:
        cur = json.loads(mp.read_text(encoding="utf-8")) if mp.is_file() else {"schema": "blender-render-manifest/v2", "frames": {}}
        cur["strip"] = {
            "path": str(strip_path.resolve()),
            "frames": list(frames),
            "sha256": _sha256_path(strip_path),
            "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        tmp_mp = out_dir / f".render-manifest.{os.getpid()}.{time.time_ns()}.tmp"
        tmp_mp.write_text(json.dumps(cur, indent=2), encoding="utf-8")
        tmp_mp.replace(mp)
    finally:
        _release_file_lock(fd, lock_p)


def _render_frames(
    bpy_mod,
    frames: list[int],
    out_dir: Path,
    emit_events: bool = False,
    blend_path: Path | None = None,
    settings: dict[str, Any] | None = None,
    blend_meta: dict[str, Any] | None = None,
) -> list[str]:
    scene = bpy_mod.context.scene
    out_dir.mkdir(parents=True, exist_ok=True)
    rendered: list[str] = []
    total = len(frames)
    bmeta = blend_meta if blend_meta is not None else (_blend_provenance_meta(blend_path) if settings is not None else None)
    for idx, frame in enumerate(frames, start=1):
        ext = ".jpg" if settings and settings.get("image_format") == "JPEG" else ".png"
        target = out_dir / f"{frame}{ext}"
        partial = out_dir / f".{frame}-partial{ext}"
        scene.frame_set(frame)
        scene.render.filepath = str(partial)
        try:
            bpy_mod.ops.render.render(write_still=True)
            if settings is None:
                partial.replace(target)
            else:
                _update_render_manifest(out_dir, [frame], blend_path, settings, blend_meta=bmeta,
                                        replace_partials={frame: partial})
        finally:
            partial.unlink(missing_ok=True)
        rendered.append(str(target))
        if emit_events:
            _emit_event({"event": "still_ready", "frame": frame, "path": str(target), "index": idx, "total": total})
    return rendered


def _review_strip(paths: list[Path], args: argparse.Namespace) -> Path:
    output = review_image.review_path(Path(args.strip).resolve(), exact=review_image.lossless(args))
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.suffix.lower() == ".png":
        if not _build_contact_strip(paths, output):
            raise RuntimeError(f"Cannot assemble strip: {output}")
        return output
    if not _in_blender():
        return review_image.contact_strip(paths, output)
    # Encode in system Python, not Blender's Pillow-free interpreter.
    result = subprocess.check_output(["python", "-I", review_image.__file__, str(output), *map(str, paths)], text=True)
    return output.with_suffix(result.strip())


def _build_contact_strip(png_paths: list[Path], out_strip: Path) -> bool:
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


def _relaunch_if_outside_blender(args: argparse.Namespace, op_name: str) -> int | None:
    """Generic relaunch helper for Blender-hosted subcommands. Returns exit code if relaunched, None if already inside Blender."""
    if _in_blender():
        return None
    if not getattr(args, "blend", None):
        raise RuntimeError(f"Pass --blend <scene.blend> when running {op_name} outside Blender.")
    blender_bin = find_blender_executable(getattr(args, "blender", None))
    raw_cli = _strip_host_flags(_cli_args(sys.argv))
    blend_p = Path(args.blend)
    log_base: Path | None = None
    # When --blend lives in %TEMP% and caller specified an explicit --out path, keep logs beside --out instead of polluting CWD!
    out_hint = getattr(args, "out", None) or getattr(args, "out_json", None) or getattr(args, "audit_out", None)
    try:
        in_tmp = Path(tempfile.gettempdir()).resolve() in blend_p.resolve().parents
    except Exception:
        in_tmp = False
    if in_tmp and out_hint:
        oh = Path(out_hint).resolve()
        log_base = oh.parent if oh.suffix else oh
    res = _run_self_in_blender(
        blender_bin,
        blend_p,
        raw_cli,
        op_name=op_name,
        log_base=log_base,
        verbose=bool(getattr(args, "verbose", False)),
    )
    return res.returncode


# ---------------------------------------------------------------------------
# Subcommand: inspect
# ---------------------------------------------------------------------------
def cmd_inspect(args: argparse.Namespace) -> int:
    rc = _relaunch_if_outside_blender(args, "inspect")
    if rc is not None:
        return rc

    bpy_mod = _require_bpy()
    if args.deep:
        info = blender_audit.collect_deep_inspect(bpy_mod, frame=args.frame, object_filter=args.objects)
    else:
        scene = bpy_mod.context.scene
        fp = Path(bpy_mod.data.filepath) if bpy_mod.data.filepath else None
        info = {
            "blender_version": bpy_mod.app.version_string,
            "filepath": str(fp) if fp else "",
            "file_size_mb": round(fp.stat().st_size / 1_048_576, 2) if fp and fp.is_file() else 0.0,
            "engine": scene.render.engine,
            "resolution": [scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage],
            "fps": round(scene.render.fps / scene.render.fps_base, 4),
            "frame_range": [scene.frame_start, scene.frame_end, scene.frame_current],
            "cycles_samples": scene.cycles.samples if scene.render.engine == "CYCLES" else None,
            "use_compositing": scene.render.use_compositing,
            "view_transform": scene.view_settings.view_transform,
            "active_camera": scene.camera.name if scene.camera else None,
            "object_count": len(scene.objects),
        }

    text = json.dumps(info, separators=(",", ":")) if getattr(args, "compact", False) else json.dumps(info, indent=2)
    want_json = bool(getattr(args, "json_out", False))
    eff_out = str(Path(args.out).resolve()) if args.out else (None if want_json else str(_auto_json_out("inspect")))
    if eff_out:
        out_p = Path(eff_out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(text, encoding="utf-8")
    obj_n = len(info.get("objects", [])) if isinstance(info.get("objects"), list) else info.get("object_count", 0)
    summary = f"INSPECT ({info.get('mode', 'summary')}) | engine={info.get('engine') or info.get('scene', {}).get('engine')} objects={obj_n} size={round(len(text.encode('utf-8'))/1024, 1)}KB -> {eff_out or 'stdout'}"
    _emit_result(info, json_full=want_json, compact_summary=summary)
    return 0


# ---------------------------------------------------------------------------
# Subcommand: lint, xray (ray-probe), ab-crop, surface-profile
# ---------------------------------------------------------------------------
def cmd_lint(args: argparse.Namespace) -> int:
    rc = _relaunch_if_outside_blender(args, "lint")
    if rc is not None:
        return rc
    bpy_mod = _require_bpy()
    payload = blender_diagnostics.run_lint(bpy_mod, args)
    want_json = bool(getattr(args, "json_out", False))
    eff_out = args.out or (None if (want_json or _IN_BATCH) else str(_auto_json_out("lint")))
    lines = [
        f"LINT {'PASS' if payload['passed'] else 'FAIL'} ({payload['elapsed_sec']}s) | blocking={payload['blocking_count']} advisory={payload['advisory_count']} info={payload['info_count']} baseline_suppressed={payload['inherited_baseline_count']} waived={payload['waived_count']}" + (f" -> {eff_out}" if eff_out else ""),
    ]
    for b in payload["blocking"][:10]:
        lines.append(f"  [BLOCK] {b['code']}: {b.get('object') or b.get('material') or b.get('detail', '')}")
    for a in payload["advisories"][:10]:
        lines.append(f"  [ADV]   {a['code']}: {a.get('object') or a.get('material') or a.get('detail', '')}")
    if payload["stale_waivers"]:
        lines.append(f"  [WARN]  {len(payload['stale_waivers'])} stale waiver(s) matched nothing")
    _emit_result(payload, out_path=eff_out, json_full=want_json, compact_summary="\n".join(lines[:25]))
    if payload["blocking_count"] > 0:
        return 2
    if args.strict and payload["advisory_count"] > 0:
        return 1
    return 0


def cmd_xray(args: argparse.Namespace) -> int:
    rc = _relaunch_if_outside_blender(args, "xray")
    if rc is not None:
        return rc
    bpy_mod = _require_bpy()
    payload = blender_diagnostics.run_xray(bpy_mod, args)
    want_json = bool(getattr(args, "json_out", False))
    eff_out = args.out or (None if (want_json or _IN_BATCH) else str(_auto_json_out("xray")))
    lines = [f"XRAY ({payload['elapsed_sec']}s, {payload['ray_type']}, space={payload['geometry_space']}) | frames={list(payload['frames'].keys())}" + (f" -> {eff_out}" if eff_out else "")]
    for fk, fv in payload["frames"].items():
        if fv.get("depth_summary"):
            top = ", ".join(f"{r['object']}@{r['depth_m'][1]}m({r['hit_pct']}%)" for r in fv["depth_summary"][:5])
            lines.append(f"  f{fk} ({fv.get('camera')} {fv.get('coord_space')}): {top}")
        else:
            for s in (fv.get("samples") or [])[:8]:
                h0 = s["hits"][0] if s.get("hits") else None
                h_txt = f"{h0['object']} [{h0['material']}] d={h0['dist']}m bf={h0['backface']} uv={h0['uv']}" if h0 else "MISS"
                lines.append(f"  f{fk} px={s['px']}: {h_txt} (+{max(0, len(s.get('hits', []))-1)} behind)")
    _emit_result(payload, out_path=eff_out, json_full=want_json, compact_summary="\n".join(lines[:25]))
    return 0


def cmd_ab_crop(args: argparse.Namespace) -> int:
    rc = _relaunch_if_outside_blender(args, "ab-crop")
    if rc is not None:
        return rc
    bpy_mod = _require_bpy()
    payload = blender_diagnostics.run_ab_crop(bpy_mod, args, _configure_render)
    want_json = bool(getattr(args, "json_out", False))
    eff_out = args.out_json or (None if (want_json or _IN_BATCH) else str(_auto_json_out("ab_crop")))
    lines = [f"AB-CROP f{payload['frame']} crop={payload['native_crop']} ({payload['elapsed_sec']}s) | top_suspect={payload['top_suspect']} | clay_delta={payload['clay_mean_delta']} | strip={payload['strip_png']}"]
    for v in payload["variants"]:
        lines.append(f"  {v['label']:24s} luma={v['mean_luma']:.3f} delta_mean={v['mean_abs_delta']:.4f} delta_p95={v['p95_abs_delta']:.4f} ({v['sec']}s)")
    _emit_result(payload, out_path=eff_out, json_full=want_json, compact_summary="\n".join(lines[:25]))
    return 0


def cmd_surface_profile(args: argparse.Namespace) -> int:
    rc = _relaunch_if_outside_blender(args, "surface-profile")
    if rc is not None:
        return rc
    bpy_mod = _require_bpy()
    payload = blender_diagnostics.run_surface_profile(bpy_mod, args)
    want_json = bool(getattr(args, "json_out", False))
    eff_out = args.out or (None if (want_json or _IN_BATCH) else str(_auto_json_out("surface_profile")))
    ap = payload.get("axial_profile") or {}
    lines = [
        f"SURFACE-PROFILE {payload['object']} f{payload['frame']} ({payload['elapsed_sec']}s) | active={payload['active_verts']}/{payload['raw_verts']} (collapsed={payload['collapsed_verts']}, parked={payload['parked_verts']})" + (f" -> {eff_out}" if eff_out else ""),
    ]
    if ap:
        lines.append(f"  axis={payload['axis']} range={ap.get('range')} r=[{ap.get('r_min')}..{ap.get('r_max')}] slope_deg={ap.get('slope_deg_range')} creases={len(ap.get('creases', []))}")
    _emit_result(payload, out_path=eff_out, json_full=want_json, compact_summary="\n".join(lines[:25]))
    return 0


# ---------------------------------------------------------------------------
# Subcommand: snapshot & diff-audit (including --parity and --dirty-scope)
# ---------------------------------------------------------------------------
def cmd_snapshot(args: argparse.Namespace) -> int:
    rc = _relaunch_if_outside_blender(args, "snapshot")
    if rc is not None:
        return rc
    bpy_mod = _require_bpy()
    frames = _parse_frames(args.frames) if args.frames else None
    orig_snap = None
    if getattr(args, "orig", None):
        op_file = Path(args.orig)
        if not op_file.is_file():
            raise FileNotFoundError(f"--orig snapshot not found: {op_file}")
        orig_snap = json.loads(op_file.read_text(encoding="utf-8"))
    snap = blender_audit.collect_snapshot(
        bpy_mod,
        frames=frames,
        sample_count=args.sample_count,
        contract_path=args.contract,
        orig_snap=orig_snap,
        full_hash=bool(getattr(args, "full_hash", False)),
    )
    want_json = bool(getattr(args, "json_out", False))
    eff_out = args.out or (None if (want_json or _IN_BATCH) else str(_auto_json_out("snapshot")))
    if eff_out:
        out_p = Path(eff_out).resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(snap, indent=2), encoding="utf-8")
        summary = f"SNAPSHOT OK -> {out_p} | objects={len(snap['objects_static'])} frames={snap['sampled_frames']}"
        _emit_result({
            "snapshot": str(out_p),
            "sampled_frames": snap["sampled_frames"],
            "objects": len(snap["objects_static"]),
            "envelope_objects": len(snap["objects_envelope"]),
        }, json_full=want_json, compact_summary=summary)
    else:
        _emit_result(snap, json_full=True)
    return 0


def _infer_contract_base_dir(contract_path: Path | None) -> Path:
    """Resolve project root cleanly regardless of whether contract lives at `<root>/invariants.json` or `<root>/scripts/invariants.json`."""
    if contract_path is None:
        return Path.cwd()
    cp = contract_path.resolve()
    p = cp.parent
    for cand in [p, *list(p.parents)[:3]]:
        if any((cand / marker).exists() for marker in (".git", "DESIGN_SPEC.md", "preview", "work")):
            return cand
    if p.name.lower() in ("scripts", "contracts", "config") and p.parent != p:
        return p.parent
    return p


def _load_or_build_snapshot(
    target: str,
    blender_bin: str | None,
    frames_spec: str | None,
    sample_count: int,
    contract_path: str | None,
    tmp_dir: Path,
    tag: str,
    orig_json_path: str | None = None,
) -> dict[str, Any]:
    p = Path(target).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"{tag} file not found: {p}")
    if p.suffix.lower() == ".json":
        return json.loads(p.read_text(encoding="utf-8"))
    if p.suffix.lower() != ".blend":
        raise ValueError(f"{tag} must be a .blend or snapshot .json file: {p}")

    if _in_blender():
        import bpy  # type: ignore
        cur_fp = Path(bpy.data.filepath).resolve() if bpy.data.filepath else None
        if cur_fp == p:
            frames = _parse_frames(frames_spec) if frames_spec else None
            o_snap = json.loads(Path(orig_json_path).read_text(encoding="utf-8")) if (orig_json_path and Path(orig_json_path).is_file()) else None
            return blender_audit.collect_snapshot(bpy, frames=frames, sample_count=sample_count, contract_path=contract_path, orig_snap=o_snap)

    bin_path = find_blender_executable(blender_bin)
    snap_out = tmp_dir / f"snap_{tag}.json"
    sub_args = ["snapshot", "--sample-count", str(sample_count), "--out", str(snap_out)]
    if frames_spec:
        sub_args += ["--frames", frames_spec]
    if contract_path:
        sub_args += ["--contract", str(Path(contract_path).resolve())]
    if orig_json_path and Path(orig_json_path).is_file():
        sub_args += ["--orig", str(Path(orig_json_path).resolve())]
    res = _run_self_in_blender(bin_path, p, sub_args, op_name=f"snapshot_{tag}", capture_only=True)
    if res.returncode != 0 or not snap_out.is_file():
        raise RuntimeError(f"Snapshot failed for {tag} ({p}) rc={res.returncode}:\n{(res.stdout or '')[-800:]}")
    return json.loads(snap_out.read_text(encoding="utf-8"))


def cmd_diff_audit(args: argparse.Namespace) -> int:
    from concurrent.futures import ThreadPoolExecutor

    t0 = time.perf_counter()
    working_arg = args.working
    if not working_arg and _in_blender():
        if _IN_BATCH:
            raise RuntimeError("Phase 3 diff-audit inside batch requires a Phase 1 snapshot (add a `snapshot --out ...` op or pass --working <snap.json>)")
        import bpy  # type: ignore
        working_arg = bpy.data.filepath
    if not working_arg:
        raise RuntimeError("--working <working.blend|snapshot.json> is required.")

    c_path = Path(args.contract).resolve() if args.contract else None
    contract_data = None
    if c_path is not None:
        if not c_path.is_file():
            raise FileNotFoundError(f"Contract JSON not found: {c_path}")
        contract_data = json.loads(c_path.read_text(encoding="utf-8"))
    base_dir = _infer_contract_base_dir(c_path)

    with tempfile.TemporaryDirectory(prefix="blender_diff_audit_") as td:
        tmp_dir = Path(td)
        frames_spec = args.frames
        if not frames_spec:
            for cand in (args.orig, args.prev, getattr(args, "parity", None), working_arg):
                if cand and Path(cand).suffix.lower() == ".json" and Path(cand).is_file():
                    s_frames = json.loads(Path(cand).read_text(encoding="utf-8")).get("sampled_frames")
                    if s_frames:
                        frames_spec = ",".join(str(int(x)) for x in s_frames)
                        break

        # Fast FullBuild vs Patch parity mode (parallelizes dual-.blend snapshotting!)
        if getattr(args, "parity", None):
            w_is_blend = Path(working_arg).suffix.lower() == ".blend"
            p_is_blend = Path(args.parity).suffix.lower() == ".blend"
            if w_is_blend and p_is_blend and not _in_blender():
                with ThreadPoolExecutor(max_workers=2) as pool:
                    fw = pool.submit(_load_or_build_snapshot, working_arg, args.blender, frames_spec, args.sample_count, None, tmp_dir, "working")
                    fp_t = pool.submit(_load_or_build_snapshot, args.parity, args.blender, frames_spec, args.sample_count, None, tmp_dir, "parity")
                    working_snap = fw.result()
                    other_snap = fp_t.result()
            else:
                working_snap = _load_or_build_snapshot(working_arg, args.blender, frames_spec, args.sample_count, None, tmp_dir, "working")
                if not frames_spec and working_snap.get("sampled_frames"):
                    frames_spec = ",".join(str(int(x)) for x in working_snap["sampled_frames"])
                other_snap = _load_or_build_snapshot(args.parity, args.blender, frames_spec, args.sample_count, None, tmp_dir, "parity")
            rep = blender_audit.diff_parity(working_snap, other_snap, float_tol=float(getattr(args, "tol", 1e-4)))
            rep["elapsed_sec"] = round(time.perf_counter() - t0, 3)
            want_json = bool(getattr(args, "json_out", False))
            eff_out = args.out or (None if (want_json or _IN_BATCH) else str(_auto_json_out("diff_parity")))
            lines = [f"PARITY {'PASS' if rep['passed'] else 'FAIL'} ({rep['elapsed_sec']}s) | diffs={rep['diff_count']} (tol={rep['float_tol']})" + (f" -> {eff_out}" if eff_out else "")]
            for d in rep["diffs"][:20]:
                lines.append("  " + d)
            if rep["diff_count"] > 20:
                lines.append(f"  ... ({rep['diff_count'] - 20} more diffs; see JSON)")
            _emit_result(rep, out_path=eff_out, json_full=want_json, compact_summary="\n".join(lines[:25]))
            if not _IN_BATCH:
                dt_dp = time.perf_counter() - t0
                emitted_b = len((json.dumps(rep, indent=2) if want_json else "\n".join(lines[:25])).encode("utf-8"))
                _log_timing(base_dir / "preview", "diff-parity", dt_dp, 0 if rep["passed"] else 2, emitted_b, extra={"work_s": round(dt_dp, 3), "overhead_s": 0.0})
            return 0 if rep["passed"] else 2

        # Load/build orig_snap FIRST (without contract!) so relative_to_orig v2 rules receive orig_snap during working_snap!
        orig_snap = _load_or_build_snapshot(args.orig, args.blender, frames_spec, args.sample_count, None, tmp_dir, "orig") if args.orig else None
        orig_json_for_working = None
        if orig_snap is not None:
            if args.orig and Path(args.orig).suffix.lower() == ".json":
                orig_json_for_working = str(Path(args.orig).resolve())
            else:
                orig_tmp = tmp_dir / "orig_for_working.json"
                orig_tmp.write_text(json.dumps(orig_snap), encoding="utf-8")
                orig_json_for_working = str(orig_tmp)
            if not frames_spec and orig_snap.get("sampled_frames"):
                frames_spec = ",".join(str(int(x)) for x in orig_snap["sampled_frames"])

        working_snap = _load_or_build_snapshot(working_arg, args.blender, frames_spec, args.sample_count, args.contract, tmp_dir, "working", orig_json_path=orig_json_for_working)
        if not frames_spec and working_snap.get("sampled_frames"):
            frames_spec = ",".join(str(int(x)) for x in working_snap["sampled_frames"])
        prev_snap = _load_or_build_snapshot(args.prev, args.blender, frames_spec, args.sample_count, None, tmp_dir, "prev") if args.prev else None

    if getattr(args, "dirty_scope", False) and prev_snap is not None:
        scope = blender_audit.compute_dirty_scope(prev_snap, working_snap, float_tol=float(getattr(args, "tol", 1e-4)))
        want_json_ds = bool(getattr(args, "json_out", False))
        eff_out_ds = args.out or (None if (want_json_ds or _IN_BATCH) else str(_auto_json_out("dirty_scope")))
        summary_ds = (
            f"DIRTY-SCOPE | all_frames_dirty={scope['all_frames_dirty']} "
            f"global={scope['global_reasons']} objs={len(scope['changed_objects'])} mats={len(scope['changed_materials'])}"
            + (f" -> {eff_out_ds}" if eff_out_ds else "")
        )
        _emit_result(scope, out_path=eff_out_ds, json_full=want_json_ds, compact_summary=summary_ds)
        if not _IN_BATCH:
            dt_ds = time.perf_counter() - t0
            emitted_b = len((json.dumps(scope, indent=2) if want_json_ds else summary_ds).encode("utf-8"))
            _log_timing(base_dir / "preview", "dirty-scope", dt_ds, 0, emitted_b, extra={"work_s": round(dt_ds, 3), "overhead_s": 0.0})
        return 0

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
        contract_base_dir=base_dir,
    )

    extra_crits: list[dict[str, Any]] = []

    def _make_contract_crit(code: str, msg: str) -> dict[str, Any]:
        return {"severity": "CRITICAL", "code": code, "category": "contract", "baseline": "contract", "object": None, "expected": False, "message": msg, "details": {}}

    if contract_data:
        slock = contract_data.get("source_lock") or {}
        if slock.get("orig_path") and slock.get("orig_sha256"):
            raw_op = Path(slock["orig_path"])
            op = raw_op if raw_op.is_absolute() else (base_dir / raw_op)
            if not op.is_file():
                extra_crits.append(_make_contract_crit("SOURCE_LOCK_MISSING", f"Locked ORIG file missing: {op}"))
            else:
                h = hashlib.sha256()
                with op.open("rb") as _fh:
                    for _ch in iter(lambda: _fh.read(4 * 1024 * 1024), b""):
                        h.update(_ch)
                if h.hexdigest().lower() != str(slock["orig_sha256"]).lower():
                    extra_crits.append(_make_contract_crit("SOURCE_LOCK_MODIFIED", f"Locked ORIG SHA-256 mismatch: {h.hexdigest()} != {slock['orig_sha256']}"))
        if getattr(args, "check_freshness", False):
            w_mtime = None
            if Path(working_arg).suffix.lower() == ".blend" and Path(working_arg).is_file():
                w_mtime = Path(working_arg).stat().st_mtime
            elif working_snap.get("file", {}).get("mtime_ns"):
                w_mtime = float(working_snap["file"]["mtime_ns"]) / 1e9
            if w_mtime is not None:
                checked_sidecars: set[str] = set()
                all_rules = (
                    list(contract_data.get("hard_user_rules") or [])
                    + list(contract_data.get("soft_assumptions") or [])
                    + list(contract_data.get("custom_invariants") or [])
                    + list(contract_data.get("metrics") or [])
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
                            extra_crits.append(_make_contract_crit("STALE_SIDECAR", f"Sidecar {rel_p} is older than working .blend (re-run build/audit)"))

    if extra_crits:
        report.setdefault("findings", []).extend(extra_crits)
        report["summary"]["passed"] = False
        report["summary"]["contract_passed"] = False
        report["summary"]["critical_unintended"] = int(report["summary"].get("critical_unintended", 0)) + len(extra_crits)
        report["summary"]["total_findings"] = int(report["summary"].get("total_findings", 0)) + len(extra_crits)

    report["elapsed_sec"] = round(time.perf_counter() - t0, 3)
    md = blender_audit.format_diff_markdown(report)
    if args.markdown:
        md_p = Path(args.markdown).resolve()
        md_p.parent.mkdir(parents=True, exist_ok=True)
        md_p.write_text(md, encoding="utf-8")

    want_json = bool(getattr(args, "json_out", False))
    eff_out = args.out or (None if (want_json or _IN_BATCH) else str(_auto_json_out("diff_audit")))
    s = report["summary"]
    lines = [f"DIFF-AUDIT {'PASS' if s['passed'] else 'FAIL'} ({report['elapsed_sec']}s) | crit={s['critical_unintended']} warn={s['warning_unintended']} advisory={s['advisory_flexed']} contract_passed={s['contract_passed']}" + (f" -> {eff_out}" if eff_out else "")]
    for f in report["findings"]:
        if f["severity"] == "CRITICAL" and not f["expected"]:
            lines.append(f"  [CRIT] {f['code']}: {f['message']}")
    for r in report.get("contract_results", []):
        if not r["passed"]:
            lines.append(f"  [RULE FAIL] {r['name']}: {'; '.join(r.get('reasons', []))}")
    summary = "\n".join(lines[:25])
    _emit_result(report, out_path=eff_out, json_full=want_json, compact_summary=summary)
    rc_out = 2 if (args.fail_on_regression and not report["summary"]["passed"]) else 0
    if not _IN_BATCH:
        dt_da = time.perf_counter() - t0
        emitted_b = len((json.dumps(report, indent=2) if want_json else summary).encode("utf-8"))
        _log_timing(base_dir / "preview", "diff-audit", dt_da, rc_out, emitted_b, extra={"work_s": round(dt_da, 3), "overhead_s": 0.0})
    return rc_out


# ---------------------------------------------------------------------------
# Subcommand: still & style-preview (Per-Frame Manifest + Safe Preservation + OOM Retry)
# ---------------------------------------------------------------------------
def cmd_still(args: argparse.Namespace) -> int:
    return blender_render_ops.cmd_still(sys.modules[__name__], args)


def cmd_style_preview(args: argparse.Namespace) -> int:
    return blender_render_ops.cmd_style_preview(sys.modules[__name__], args)


def cmd_render_worker(args: argparse.Namespace) -> int:
    return blender_render_ops.cmd_render_worker(sys.modules[__name__], args)


def cmd_clip(args: argparse.Namespace) -> int:
    return blender_render_ops.cmd_clip(sys.modules[__name__], args)


def cmd_playblast_audit(args: argparse.Namespace) -> int:
    return blender_render_ops.cmd_playblast_audit(sys.modules[__name__], args)


# ---------------------------------------------------------------------------
# Subcommand: batch (Strict Phase-Isolated Ephemeral Single-Session Pipeline)
# ---------------------------------------------------------------------------
def _summarize_op_failure(op_name: str, payload: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    if op_name == "lint":
        from collections import Counter
        b_cnt = Counter(b.get("code") for b in (payload.get("blocking") or []) if b.get("code"))
        a_cnt = Counter(a.get("code") for a in (payload.get("advisories") or []) if a.get("code"))
        fmt = lambda c: [f"{k}x{v}" if v > 1 else k for k, v in c.most_common(6)]
        return {
            "codes": fmt(b_cnt) + fmt(a_cnt),
            "blocking_codes": fmt(b_cnt),
            "advisory_codes": fmt(a_cnt),
            "blocking": payload.get("blocking_count"),
            "advisory": payload.get("advisory_count"),
        }
    if op_name == "diff-audit":
        if payload.get("mode") == "diff-parity":
            return {"diff_count": payload.get("diff_count"), "sample": (payload.get("diffs") or [])[:3]}
        fails = [r.get("name") for r in (payload.get("contract_results") or []) if not r.get("passed")][:5]
        crits = [f.get("code") for f in (payload.get("findings") or []) if f.get("severity") == "CRITICAL" and not f.get("expected")][:5]
        return {"failed_rules": fails, "crit_codes": crits}
    if op_name == "golden-flip":
        return {"failed_frames": payload.get("failed_frames"), "error": payload.get("error")}
    if op_name == "qa-brief":
        return {"error": payload.get("error"), "stale_count": len(payload.get("stale_frames") or [])}
    return {}


def cmd_batch(args: argparse.Namespace) -> int:
    """Execute a multi-step pipeline in ONE Blender open with strict phase isolation:
    Phase 1 (Read-Only on untouched scene): lint, inspect, snapshot, xray, surface-profile, motion-scan, python-op
    Phase 2 (Mutating / Workbench): playblast-audit, ab-crop (full state restored in finally:)
    Phase 3 (Pure-Python post-ops): diff-audit (requires Phase 1 snapshot), golden-flip, qa-brief
    """
    rc = _relaunch_if_outside_blender(args, "batch")
    if rc is not None:
        return rc

    bpy_mod = _require_bpy()
    t0 = time.perf_counter()
    orig_frame = int(bpy_mod.context.scene.frame_current)
    ops_spec = json.loads(Path(args.ops_file).read_text(encoding="utf-8"))
    ops = ops_spec.get("ops", ops_spec) if isinstance(ops_spec, dict) else list(ops_spec)
    if not ops:
        want_json_e = bool(getattr(args, "json_out", False))
        eff_out_e = args.out or (None if want_json_e else str(_auto_json_out("batch")))
        verdict_e = {
            "mode": "batch", "blend": bpy_mod.data.filepath, "passed": False,
            "aborted_early": False, "elapsed_sec": round(time.perf_counter() - t0, 3),
            "error": "Batch ops list is empty (refusing to certify 0 ops as PASS)", "ops": [],
        }
        _emit_result(verdict_e, out_path=eff_out_e, json_full=want_json_e, compact_summary="BATCH FAIL: empty ops list (0 ops)")
        return 2

    READ_ONLY_OPS = {"lint", "inspect", "snapshot", "xray", "ray-probe", "surface-profile", "python-op", "motion-scan"}
    MUTATING_OPS = {"playblast-audit", "ab-crop"}
    PURE_PY_OPS = {"diff-audit", "golden-flip", "qa-brief"}

    p1 = [o for o in ops if o.get("op") in READ_ONLY_OPS]
    p1.sort(key=lambda o: 0 if o.get("op") == "lint" else 1)
    p2 = [o for o in ops if o.get("op") in MUTATING_OPS]
    p3 = [o for o in ops if o.get("op") in PURE_PY_OPS]
    unknown = [o.get("op") for o in ops if o.get("op") not in (READ_ONLY_OPS | MUTATING_OPS | PURE_PY_OPS)]
    if unknown:
        raise ValueError(f"Unsupported batch op(s): {unknown}")

    parser = build_parser()
    results: list[dict[str, Any]] = []
    any_failed = False
    abort_early = False
    cuda_crash_skip_phase2 = False
    cached_snapshots: dict[str, str] = {}
    cur_blend = str(Path(bpy_mod.data.filepath).resolve()) if bpy_mod.data.filepath else None
    want_json = bool(getattr(args, "json_out", False))
    eff_out = args.out or (None if want_json else str(_auto_json_out("batch")))

    def _checkpoint_verdict() -> None:
        if eff_out:
            op_p = Path(eff_out).resolve()
            op_p.parent.mkdir(parents=True, exist_ok=True)
            partial_v = {
                "mode": "batch",
                "blend": bpy_mod.data.filepath,
                "passed": (not any_failed) and (not abort_early),
                "aborted_early": abort_early,
                "elapsed_sec": round(time.perf_counter() - t0, 3),
                "ops": results,
            }
            op_p.write_text(json.dumps(partial_v, indent=2), encoding="utf-8")

    def _record_skipped(specs: list[dict[str, Any]], reason: str) -> None:
        for sp in specs:
            results.append({
                "id": str(sp.get("id") or sp["op"]),
                "op": str(sp["op"]),
                "rc": 2,
                "passed": False,
                "skipped": True,
                "elapsed_sec": 0.0,
                "detail": {"skipped_reason": reason},
            })

    def _run_op(spec: dict[str, Any]) -> None:
        nonlocal any_failed, abort_early, cuda_crash_skip_phase2
        global _LAST_OP_RESULT
        op_name = str(spec["op"])
        op_id = str(spec.get("id") or op_name)
        t_op = time.perf_counter()
        op_rc = 0
        detail: Any = {}
        _LAST_OP_RESULT = None
        bpy_mod.context.scene.frame_set(orig_frame)
        try:
            if op_name == "python-op":
                script_p = Path(spec["script"]).resolve()
                func_name = spec.get("func", "run_in_blender")
                mspec = importlib.util.spec_from_file_location(f"_batch_pyop_{op_id}", str(script_p))
                if mspec is None or mspec.loader is None:
                    raise RuntimeError(f"Cannot load python-op script: {script_p}")
                mod = importlib.util.module_from_spec(mspec)
                mspec.loader.exec_module(mod)
                fn = getattr(mod, func_name)
                res_obj = fn(bpy_mod, **(spec.get("kwargs") or {}))
                detail = res_obj if isinstance(res_obj, dict) else {"result": str(res_obj)}
                op_rc = 0 if detail.get("passed", True) else 2
            else:
                raw_cli = [op_name] + [str(x) for x in (spec.get("args") or [])]
                cli_list = _cli_args(["blender_preview.py", *raw_cli])
                parsed = parser.parse_args(cli_list)
                if op_name == "diff-audit" and not getattr(parsed, "working", None) and cached_snapshots.get("working"):
                    parsed.working = cached_snapshots["working"]
                if op_name == "diff-audit":
                    for ref_flag in ("working", "orig", "prev", "parity"):
                        rv = getattr(parsed, ref_flag, None)
                        if rv and Path(rv).suffix.lower() == ".blend":
                            raise RuntimeError(f"Phase 3 diff-audit inside batch requires JSON snapshots for --{ref_flag} (got .blend {rv}); pass pre-captured JSON to avoid nested Blender launches.")
                    # Authoritative gate inside batch: always fail on regression/hard-rule failure!
                    parsed.fail_on_regression = True
                if op_name == "snapshot" and not getattr(parsed, "out", None):
                    parsed.out = str(_auto_json_out(f"batch_snap_{op_id}"))
                if op_name in ("golden-flip", "qa-brief") and not getattr(parsed, "blend", None) and cur_blend:
                    parsed.blend = cur_blend
                op_rc = int(parsed.func(parsed))
                if op_name == "snapshot" and getattr(parsed, "out", None) and Path(parsed.out).is_file():
                    cached_snapshots["working"] = str(Path(parsed.out).resolve())
                if op_rc != 0:
                    detail = _summarize_op_failure(op_name, _LAST_OP_RESULT)
        except SystemExit as exc:
            op_rc = int(exc.code) if isinstance(exc.code, int) and exc.code != 0 else 2
            detail = {"error": f"argparse SystemExit({exc.code}) on {op_name}"}
        except Exception as exc:
            op_rc = 2
            detail = {"error": repr(exc)}

        dt_op = round(time.perf_counter() - t_op, 3)
        ok = (op_rc == 0)
        if not ok:
            any_failed = True
            if spec.get("stop_on_fail", False):
                abort_early = True
        if op_name == "lint" and isinstance(_LAST_OP_RESULT, dict) and _LAST_OP_RESULT.get("raw_cuda_crash_codes"):
            cuda_crash_skip_phase2 = True
            detail["cuda_crash_codes"] = _LAST_OP_RESULT["raw_cuda_crash_codes"]
        results.append({"id": op_id, "op": op_name, "rc": op_rc, "passed": ok, "elapsed_sec": dt_op, "detail": detail})

    global _IN_BATCH
    _IN_BATCH = True
    try:
        for i_p1, spec in enumerate(p1):
            _run_op(spec)
            if abort_early:
                _record_skipped(p1[i_p1 + 1 :], "stop_on_fail")
                break
        _checkpoint_verdict()
        if cuda_crash_skip_phase2 and p2:
            abort_early = True
            any_failed = True
            _record_skipped(p2, "cuda_crash_abort")
        elif abort_early and p2:
            _record_skipped(p2, "stop_on_fail")
        else:
            for i_p2, spec in enumerate(p2):
                _run_op(spec)
                if abort_early:
                    _record_skipped(p2[i_p2 + 1 :], "stop_on_fail")
                    break
            _checkpoint_verdict()
        if abort_early:
            if p3:
                _record_skipped(p3, "cuda_crash_abort" if cuda_crash_skip_phase2 else "stop_on_fail")
        else:
            for i_p3, spec in enumerate(p3):
                _run_op(spec)
                if abort_early:
                    _record_skipped(p3[i_p3 + 1 :], "stop_on_fail")
                    break
    finally:
        _IN_BATCH = False
        bpy_mod.context.scene.frame_set(orig_frame)

    total_s = round(time.perf_counter() - t0, 3)
    verdict = {
        "mode": "batch",
        "blend": bpy_mod.data.filepath,
        "passed": (not any_failed) and (not abort_early),
        "aborted_early": abort_early,
        "elapsed_sec": total_s,
        "ops": results,
    }
    lines = [f"BATCH {'PASS' if verdict['passed'] else 'FAIL'} ({total_s}s, 1 Blender open) | {sum(1 for r in results if r['passed'])}/{len(results)} ops passed" + (f" -> {eff_out}" if eff_out else "")]
    for r in results:
        tag = "SKIPPED" if r.get("skipped") else ("PASS" if r["passed"] else f"FAIL(rc={r['rc']})")
        d = r.get("detail") if isinstance(r.get("detail"), dict) else {}
        extra_s = ""
        if d.get("skipped_reason"):
            extra_s = f" — skipped ({d['skipped_reason']})"
        elif d.get("error"):
            extra_s = f" — {d['error']}"
        elif d.get("codes"):
            extra_s = f" — codes={d['codes']}"
        elif d.get("failed_rules") or d.get("crit_codes"):
            extra_s = f" — rules={d.get('failed_rules')} crits={d.get('crit_codes')}"
        elif d.get("failed_frames"):
            extra_s = f" — failed_frames={d['failed_frames']}"
        lines.append(f"  [{tag:10s}] {r['id']:22s} ({r['elapsed_sec']}s){extra_s}")
    _emit_result(verdict, out_path=eff_out, json_full=want_json, compact_summary="\n".join(lines[:25]))
    return 0 if verdict["passed"] else 2


# ---------------------------------------------------------------------------
# Subcommand: choice-sheet, golden-flip, relight, qa-brief, assets, compare-html, clean
# ---------------------------------------------------------------------------
def cmd_choice_sheet(args: argparse.Namespace) -> int:
    return blender_render_ops.cmd_choice_sheet(sys.modules[__name__], args)


def cmd_golden_flip(args: argparse.Namespace) -> int:
    t0 = time.perf_counter()
    if args.action == "bless":
        rep = blender_golden_flip.run_bless(args)
        summary = f"GOLDEN-FLIP BLESS {'OK' if rep['passed'] else 'FAIL'}: {rep['blessed_count']} frame(s) -> {rep['golden_dir']} | stale_rejected={len(rep.get('stale_rejected', []))} cleared_diffs={len(rep['cleared_stale_diffs'])}"
        _emit_result(rep, json_full=bool(getattr(args, "json_out", False)), compact_summary=summary)
        return 0 if rep["passed"] else 2
    rep = blender_golden_flip.run_check(args)
    lines = [f"GOLDEN-FLIP {'PASS' if rep['passed'] else 'FAIL'} ({rep['backend']} {rep['backend_version']}) | compared={rep.get('compared', 0)}/{rep['checked']} failed={len(rep['failed_frames'])}"]
    if rep.get("error"):
        lines.append(f"  [ERR]  {rep['error']}")
    for r in rep["results"]:
        if r["status"] != "PASS":
            lines.append(f"  [FAIL] f{r['frame']}: status={r['status']} mean={r.get('mean')} p95={r.get('p95')} reasons={r.get('reasons')}")
    summary = "\n".join(lines[:25])
    want_json = bool(getattr(args, "json_out", False))
    _emit_result(rep, json_full=want_json, compact_summary=summary)
    rc_out = 0 if rep["passed"] else 2
    if not _IN_BATCH:
        dt_gf = time.perf_counter() - t0
        emitted_b = len((json.dumps(rep, indent=2) if want_json else summary).encode("utf-8"))
        _log_timing(Path(args.preview_dir).resolve().parent, "golden-flip", dt_gf, rc_out, emitted_b, extra={"work_s": round(dt_gf, 3), "overhead_s": 0.0})
    return rc_out


def cmd_relight(args: argparse.Namespace) -> int:
    if args.action == "build-ui":
        rep = blender_lightgroup_relight.run_build_ui(args)
        _emit_result(rep, json_full=bool(getattr(args, "json_out", False)), compact_summary=f"RELIGHT UI -> {rep['html']} ({len(rep['frames'])} frames, {len(rep['groups'])} groups, {rep['ocio_transform']})")
        return 0
    rc = _relaunch_if_outside_blender(args, "relight-capture")
    if rc is not None:
        return rc
    bpy_mod = _require_bpy()
    rep = blender_lightgroup_relight.run_capture(bpy_mod, args, _configure_render)
    lines = [f"RELIGHT CAPTURE OK ({rep['elapsed_sec']}s) -> {rep['manifest']} | groups={len(rep['groups'])}"]
    for fk, fv in rep["frames"].items():
        lines.append(f"  f{fk}: raw_err={fv['raw_err']*100:.3f}% f16_err={fv.get('f16_err', 0)*100:.3f}% lut_ocio_err={fv.get('lut_err')} residual={fv['has_residual']}")
    _emit_result(rep, json_full=bool(getattr(args, "json_out", False)), compact_summary="\n".join(lines[:25]))
    return 0


def cmd_qa_brief(args: argparse.Namespace) -> int:
    t0 = time.perf_counter()
    rep = blender_qa_brief.run_qa_brief(args)
    want_json = bool(getattr(args, "json_out", False))
    if not rep["passed"]:
        lines = [f"QA-BRIEF FAIL: {rep.get('error')}"]
        for sf in (rep.get("stale_frames") or [])[:10]:
            lines.append(f"  f{sf.get('frame')}: {sf.get('reason')}")
        fail_s = "\n".join(lines)
        _emit_result(rep, json_full=want_json, compact_summary=fail_s)
        if not _IN_BATCH:
            dt_qa = time.perf_counter() - t0
            emitted_b = len((json.dumps(rep, indent=2) if want_json else fail_s).encode("utf-8"))
            _log_timing(Path(args.preview_dir).resolve().parent, "qa-brief", dt_qa, 2, emitted_b, extra={"work_s": round(dt_qa, 3), "overhead_s": 0.0})
        return 2
    summary = f"QA-BRIEF OK -> {rep['out']} ({len(rep['frames'])} frames verified, strip_fresh={rep.get('strip_fresh')})" if rep.get("out") else rep["brief"]
    _emit_result(rep, json_full=want_json, compact_summary=summary)
    if not _IN_BATCH:
        dt_qa = time.perf_counter() - t0
        emitted_b = len((json.dumps(rep, indent=2) if want_json else summary).encode("utf-8"))
        _log_timing(Path(args.preview_dir).resolve().parent, "qa-brief", dt_qa, 0, emitted_b, extra={"work_s": round(dt_qa, 3), "overhead_s": 0.0})
    return 0


def cmd_assets(args: argparse.Namespace) -> int:
    if args.action == "inventory" or args.source == "local":
        import blender_asset_shelf
        if args.action == "inventory":
            report = blender_asset_shelf.inventory(args, sys.modules[__name__])
        elif args.action == "search" and args.index:
            report = blender_asset_shelf.search(args.index, args.query, args.limit)
        else:
            raise ValueError("Local search requires --index; fetch is for online sources")
        print(json.dumps(report, indent=2))
        return 0
    if args.action == "search":
        results: list[dict[str, Any]] = []
        if args.source in ("all", "polyhaven"):
            results.extend(blender_assets.search_polyhaven(args.query, asset_type=args.asset_type, limit=args.limit))
        if args.source in ("all", "ambientcg"):
            results.extend(blender_assets.search_ambientcg(args.query, asset_type=args.asset_type if args.asset_type != "all" else "", limit=args.limit))
        if args.source == "extensions":
            print(json.dumps(blender_assets.search_blender_extensions(find_blender_executable(args.blender), args.query), indent=2))
            return 0
        print(json.dumps({"query": args.query, "count": len(results), "results": results}, indent=2))
        return 0
    if args.action == "fetch":
        out_dir = Path(args.out).resolve()
        if args.source == "polyhaven":
            rec = blender_assets.fetch_polyhaven(args.id, out_dir, fmt=args.format, resolution=args.res)
        else:
            rec = blender_assets.fetch_ambientcg(args.id, out_dir, resolution=args.res, extract=not args.no_extract)
        print(json.dumps(rec, indent=2))
        return 0
    raise ValueError(f"Unsupported assets action: {args.action!r}")


def cmd_crop_check(args: argparse.Namespace) -> int:
    proof_path = Path(args.proof).resolve()
    ref_paths: list[Path] = []
    for raw in args.ref or []:
        for part in str(raw).split(","):
            part = part.strip()
            if part:
                ref_paths.append(Path(part).resolve())
    crops: list[tuple[int, int, int, int]] | None = None
    if args.crops:
        crops = []
        for seg in str(args.crops).split(";"):
            seg = seg.strip()
            if not seg:
                continue
            vals = [int(v.strip()) for v in seg.split(",")]
            if len(vals) != 4:
                raise ValueError(f"Each --crops box must be x0,y0,x1,y1; got {seg!r}")
            crops.append((vals[0], vals[1], vals[2], vals[3]))
    regions: dict[str, tuple[int, int, int, int]] | None = None
    if getattr(args, "regions", ""):
        regions = {}
        for seg in str(args.regions).split(";"):
            seg = seg.strip()
            if not seg:
                continue
            if ":" not in seg:
                raise ValueError(f"Each --regions item must be 'name:x0,y0,x1,y1'; got {seg!r}")
            rname, coords = seg.split(":", 1)
            vals = [int(v.strip()) for v in coords.split(",")]
            if len(vals) != 4:
                raise ValueError(f"Each --regions box must have 4 ints; got {seg!r}")
            regions[rname.strip()] = (vals[0], vals[1], vals[2], vals[3])
    out_path = Path(args.out).resolve() if args.out else proof_path.with_name(f"{proof_path.stem}_crop_check.png")
    out_path = review_image.review_path(out_path, exact=True)
    rep = blender_review_html.build_crop_check(proof_path, out_path, ref_paths=ref_paths, crops=crops, regions=regions)
    print(json.dumps(rep, indent=2))
    return 0


def cmd_compare_html(args: argparse.Namespace) -> int:
    current_dir = Path(args.current).resolve()
    before_dir = Path(args.before).resolve() if args.before else (current_dir.parent / "before")
    has_before = before_dir.is_dir()
    images = sorted((p for p in current_dir.iterdir() if p.suffix.lower() in {".png", ".jpg", ".jpeg"} and p.is_file()),
                    key=_natural_key)
    if not images:
        raise RuntimeError(f"No review images found in {current_dir}")
    items = []
    for p in images:
        entry: dict[str, Any] = {"name": p.name, "label": p.stem, "current": blender_review_html.png_data_uri(p)}
        if has_before and (before_dir / p.name).is_file():
            entry["before"] = blender_review_html.png_data_uri(before_dir / p.name)
        items.append(entry)
    out_html = Path(args.out).resolve() if args.out else (current_dir.parent / "review.html")
    blender_review_html.write_review_html(items, out_html, title=args.title)
    print(json.dumps({"html": str(out_html), "frames": len(items), "has_before_matches": any("before" in i for i in items)}, indent=2))
    return 0


def cmd_scene_index(args: argparse.Namespace) -> int:
    rc = _relaunch_if_outside_blender(args, "scene-index")
    if rc is not None:
        return rc
    bpy_mod = _require_bpy()
    rep = blender_diagnostics.run_scene_index(bpy_mod, args)
    sc = rep.get("camera_sign_card") or {}
    summary = (
        f"SCENE-INDEX OK ({rep['elapsed_sec']}s) | objs={rep['object_count']} "
        f"frames={rep['frame_range'][0]}..{rep['frame_range'][1]}@{rep['fps']}fps "
        f"cam={sc.get('camera')} right={sc.get('screen_right')} up={sc.get('screen_up')} fwd={sc.get('look_forward')}"
    )
    if getattr(args, "out", None):
        summary += f" -> {args.out}"
    _emit_result(rep, json_full=bool(getattr(args, "json_out", False)), compact_summary=summary)
    return 0


def cmd_track(args: argparse.Namespace) -> int:
    rc = _relaunch_if_outside_blender(args, "track")
    if rc is not None:
        return rc
    bpy_mod = _require_bpy()
    rep = blender_diagnostics.run_track(bpy_mod, args)
    sc = rep.get("camera_sign_card") or {}
    lines = [
        f"TRACK {rep['object']!r} ({rep['frames']}f, {rep['elapsed_sec']}s) | "
        f"dir={rep['net_screen_dir']} dpx={rep['net_screen_dpx']} max_jump={rep['max_jump']}@f{rep['max_jump_frame']} "
        f"(cam right={sc.get('screen_right')} up={sc.get('screen_up')})"
        + (f" min_dist={rep['min_dist_to']} ({rep['dist_to_method']}, not surface clearance)" if rep.get("min_dist_to") is not None else "")
    ]
    for r in rep["rows"]:
        d_s = f" d={r['dist_to']:.3f}" if "dist_to" in r else ""
        lines.append(
            f"  f{r['frame']:4d}: hide={int(r['hide'])} uv=({r['uv'][0]:.2f},{r['uv'][1]:.2f}) "
            f"u=[{r['u_range'][0]:.2f},{r['u_range'][1]:.2f}] v=[{r['v_range'][0]:.2f},{r['v_range'][1]:.2f}] "
            f"dpx=({r['dpx'][0]:+.0f},{r['dpx'][1]:+.0f}) j={r['jump']:.2f} vis={r['vis_ray']}{d_s}"
        )
    _emit_result(rep, json_full=bool(getattr(args, "json_out", False)), compact_summary="\n".join(lines))
    return 0


def cmd_motion_scan(args: argparse.Namespace) -> int:
    import blender_motion_scan

    if not _in_blender():
        if not args.blend:
            raise ValueError("Pass --blend with the staged shot")
        return _run_self_in_blender(
            find_blender_executable(args.blender), Path(args.blend), _strip_host_flags(_cli_args(sys.argv)),
            op_name="motion-scan", log_base=Path(args.out).resolve().parent, verbose=args.verbose,
        ).returncode
    data = blender_motion_scan.scan(_require_bpy(), args, _sha256_path)
    summary = (f"Viewport scan f{data['first']}..{data['last']}, {len(data['tracks'])} tracks, "
               f"overlap frames per pair: {[len(o['frames']) for o in data['overlaps']]}, "
               f"warnings={data['warnings']} -> {args.out}")
    _emit_result(data, out_path=args.out, json_full=args.json_out, compact_summary=summary)
    return 0


def cmd_plate(args: argparse.Namespace) -> int:
    import blender_plate_fit

    if args.plate_op == "track":
        import blender_plate_track
        fn = blender_plate_track.track
    else:
        fn = blender_plate_fit.index_master if args.plate_op == "index" else blender_plate_fit.fit
    print(json.dumps(fn(args, sys.modules[__name__]), indent=2))
    return 0


def cmd_blind_pair(args: argparse.Namespace) -> int:
    import blender_blind_pair

    info = blender_blind_pair.run(args, _sha256_path)
    print(f"Give each judge only {args.out}/one OR {args.out}/two (A left, B right). Keep key.json private. {info}")
    return 0


def cmd_motion_proof(args: argparse.Namespace) -> int:
    import blender_motion_proof

    result = blender_motion_proof.run(args, _sha256_path)
    activity = result["activity"]
    summary = (f"Inspect f{result['at']} in {result['strip']} | {result['frames']} frames, "
               f"quiet steps={activity['quiet_steps'][:8]} peak change=f{activity['largest_relative_step']} "
               f"({activity['peak_ratio']}x local), cached={result['cache_hit']} ({result['elapsed_sec']}s)")
    if args.scan:
        summary += "\n" + json.dumps({k: result[k] for k in ("scene_size", "tracks", "overlaps", "warnings")})
    _emit_result(result, json_full=args.json_out, compact_summary=summary)
    return 0


def cmd_ab_clip(args: argparse.Namespace) -> int:
    return int(blender_render_ops.cmd_ab_clip(sys.modules[__name__], args))


def _is_env_path(path: Path) -> bool:
    return any(part.lower().endswith(("env", "venv")) or part == "site-packages" for part in path.parts)


def cmd_clean(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    files = [p for p in root.rglob("*") if p.is_file()]
    blend_files = [{"path": str(p.relative_to(root)), "mb": round(p.stat().st_size / 1_048_576, 2)} for p in files if p.suffix.lower() == ".blend" and not _is_env_path(p.relative_to(root))]
    working_blends = [b for b in blend_files if Path(b["path"]).parts[0].lower() != "outputs"]
    backup_blends = [p for p in files if re.fullmatch(r"\.blend\d+", p.suffix.lower()) and not _is_env_path(p.relative_to(root))]
    optix_files = [p for p in files if p.name.lower().startswith("optix7cache.db")]
    pycache_dirs = [p for p in root.rglob("__pycache__") if p.is_dir() and not _is_env_path(p.relative_to(root))]
    clip_orphan_dirs = [p for p in root.rglob(".clip_frames_*") if p.is_dir() and not _is_env_path(p.relative_to(root))]
    venv_dirs = sorted({p.parent for p in root.rglob("pyvenv.cfg") if p.is_file()})
    preview_dirs = [p for p in root.rglob("preview") if p.is_dir() and not _is_env_path(p.relative_to(root))]

    removed: list[str] = []
    if args.apply:
        for p in backup_blends + optix_files:
            if p.exists():
                p.unlink(); removed.append(str(p.relative_to(root)))
        for d in pycache_dirs + clip_orphan_dirs:
            if d.exists():
                shutil.rmtree(d); removed.append(str(d.relative_to(root)))
        if args.prune_preview:
            for d in preview_dirs:
                if d.exists():
                    shutil.rmtree(d); removed.append(str(d.relative_to(root)))

    warnings: list[str] = []
    if len(working_blends) > 2:
        warnings.append(f"{len(working_blends)} working .blend files outside outputs/ (cap is 2)")
    if backup_blends and not args.apply:
        warnings.append(f"{len(backup_blends)} .blendN backup file(s) found")
    if optix_files and not args.apply:
        warnings.append(f"{len(optix_files)} optix7cache.db* file(s) found inside project")
    if clip_orphan_dirs and not args.apply:
        warnings.append(f"{len(clip_orphan_dirs)} orphaned .clip_frames_* temp dir(s) found")
    if venv_dirs:
        warnings.append(f"{len(venv_dirs)} in-repo Python venv(s) found: {[str(v.relative_to(root)) for v in venv_dirs]}")

    report = {
        "root": str(root), "mode": "apply" if args.apply else "check",
        "total_mb": round(sum(p.stat().st_size for p in files if p.exists()) / 1_048_576, 2),
        "working_blend_count": len(working_blends), "blend_files": blend_files,
        "backup_blends": [str(p.relative_to(root)) for p in backup_blends],
        "optix_cache_files": [str(p.relative_to(root)) for p in optix_files],
        "clip_orphan_dirs": [str(d.relative_to(root)) for d in clip_orphan_dirs],
        "venv_dirs": [str(d.relative_to(root)) for d in venv_dirs],
        "pycache_dirs": [str(p.relative_to(root)) for p in pycache_dirs],
        "removed": removed, "warnings": warnings,
    }
    print(json.dumps(report, indent=2))
    return 0


# ---------------------------------------------------------------------------
# CLI Parser
# ---------------------------------------------------------------------------
def _add_blender_host_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--blend", help="Path to .blend file (when running outside Blender)")
    parser.add_argument("--blender", help="Explicit Blender executable path (auto-discovered if omitted)")
    parser.add_argument("--verbose", action="store_true", help="Echo raw Blender stdout instead of redirecting to preview/logs/")
    parser.add_argument("--json", dest="json_out", action="store_true", help="Print full JSON to stdout")


def _add_render_flags(parser: argparse.ArgumentParser) -> None:
    _add_blender_host_flags(parser)
    parser.add_argument("--out", help="Output frame directory (default: preview/current)")
    parser.add_argument("--save-before", action="store_true", help="Move existing PNGs and numbered JPEGs to sibling before/")
    parser.add_argument("--clean-out", action="store_true", help="Explicitly delete existing PNGs and numbered JPEGs before rendering")
    parser.add_argument("--keep-existing", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--engine", default="auto", choices=("auto", "cycles", "eevee", "workbench"))
    parser.add_argument("--scale", type=int, default=50, help="Resolution percentage (default: 50)")
    parser.add_argument("--samples", type=int, default=8, help="Cycles samples (default: 8)")
    parser.add_argument("--device", default="auto", choices=("auto", "optix", "cuda", "cpu"))
    parser.add_argument("--crop", help="Top-left pixel crop at native res: x,y,w,h")
    parser.add_argument("--compositor", default="keep", choices=("keep", "on", "off"))
    parser.add_argument("--no-denoise", action="store_true", help="Disable Cycles denoising")
    parser.add_argument("--fixed-seed", action="store_true", help="Use fixed Cycles seed (use_animated_seed=False, seed=0) for repeatable still FLIP/AB diffs")
    parser.add_argument("--fast", action="store_true", help="Preview speedups: lower Cycles bounces, adaptive threshold 0.1, PNG compression=0")
    parser.add_argument("--persistent-data", action="store_true", help="Opt-in persistent render data (risks 6 GB GPU OOM on animated scenes)")
    parser.add_argument("--safe-bvh", action="store_true", help="6 GB VRAM safety mode: STATIC_BVH, no spatial splits, persistent_data=False")
    parser.add_argument("--tile-size", type=int, default=0, help="Explicit Cycles auto-tile size in px (0 = off)")
    parser.add_argument("--receipt", help="Optional JSON receipt output path")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_inspect = sub.add_parser("inspect", help="Scene summary or --deep blueprint JSON without rendering")
    _add_blender_host_flags(p_inspect)
    p_inspect.add_argument("--deep", action="store_true")
    p_inspect.add_argument("--compact", action="store_true")
    p_inspect.add_argument("--frame", type=int)
    p_inspect.add_argument("--objects")
    p_inspect.add_argument("--out")
    p_inspect.set_defaults(func=cmd_inspect)

    p_snap = sub.add_parser("snapshot", help="Capture structural, ray-vis, light-linking, F-curve, material & mesh snapshot JSON")
    _add_blender_host_flags(p_snap)
    p_snap.add_argument("--frames")
    p_snap.add_argument("--sample-count", type=int, default=9)
    p_snap.add_argument("--contract")
    p_snap.add_argument("--orig", help="Optional orig-snap.json for relative_to_orig contract v2 rules")
    p_snap.add_argument("--full-hash", action="store_true")
    p_snap.add_argument("--out")
    p_snap.set_defaults(func=cmd_snapshot)

    p_diff = sub.add_parser("diff-audit", help="Compare working vs prev/orig, verify --parity full vs patch, or compute --dirty-scope")
    p_diff.add_argument("--working")
    p_diff.add_argument("--prev")
    p_diff.add_argument("--orig")
    p_diff.add_argument("--parity", help="Compare --working (full build) vs --parity (patched build) with float tolerance")
    p_diff.add_argument("--dirty-scope", action="store_true", help="Output conservative changed objects/globals vs --prev")
    p_diff.add_argument("--tol", type=float, default=1e-4, help="Float tolerance for --parity / --dirty-scope")
    p_diff.add_argument("--blender")
    p_diff.add_argument("--frames")
    p_diff.add_argument("--sample-count", type=int, default=9)
    p_diff.add_argument("--allowed-objects")
    p_diff.add_argument("--allowed-categories")
    p_diff.add_argument("--contract")
    p_diff.add_argument("--size-tol-pct", type=float, default=3.0)
    p_diff.add_argument("--pos-tol", type=float, default=0.02)
    p_diff.add_argument("--motion-flatten-pct", type=float, default=40.0)
    p_diff.add_argument("--out")
    p_diff.add_argument("--markdown")
    p_diff.add_argument("--json", dest="json_out", action="store_true")
    p_diff.add_argument("--check-freshness", action="store_true")
    p_diff.add_argument("--fail-on-regression", action="store_true")
    p_diff.set_defaults(func=cmd_diff_audit)

    p_lint = sub.add_parser("lint", help="3-tier fail-fast static lint (BLOCKING/ADVISORY/INFO) with --baseline & --waivers")
    _add_blender_host_flags(p_lint)
    p_lint.add_argument("--waive-sss", default="")
    p_lint.add_argument("--baseline", help="Suppress inherited ORIG advisories present in baseline lint JSON")
    p_lint.add_argument("--write-baseline", help="Write current lint output as a reusable baseline JSON")
    p_lint.add_argument("--waivers", help="Optional lint-waivers.json [{code, target, reason, owner}]")
    p_lint.add_argument("--strict", action="store_true", help="Exit 1 on new advisories as well as exit 2 on blocking defects")
    p_lint.add_argument("--out")
    p_lint.set_defaults(func=cmd_lint)

    p_xray = sub.add_parser("xray", aliases=["ray-probe"], help="Hardened geometric pixel-to-raycast probe (render_visible, barycentric UV, --depth-summary)")
    _add_blender_host_flags(p_xray)
    p_xray.add_argument("--frame", type=int, help="Single frame number")
    p_xray.add_argument("--frames", help="Comma-separated frame numbers for multi-frame probe")
    p_xray.add_argument("--images-dir")
    p_xray.add_argument("--at", help="Semicolon-separated pixel coords 'x1,y1;x2,y2' (top-left origin)")
    p_xray.add_argument("--box", help="Top-left pixel ROI 'x0,y0,x1,y1'")
    p_xray.add_argument("--crop", help="Optional native crop x,y,w,h if --at/--box coords are in cropped image space")
    p_xray.add_argument("--coord-space", default="native", choices=("native", "scaled"), help="Pixel space for --at/--box when --images-dir is omitted (default: native; pass scaled --scale 60 to match style-preview/ab-crop)")
    p_xray.add_argument("--scale", type=int, default=None, help="Explicit scale %% when using --coord-space scaled")
    p_xray.add_argument("--grid", type=int, default=None, help="Grid samples per axis (default: 8 for --depth-summary, 4 otherwise)")
    p_xray.add_argument("--max-hits", type=int, default=4)
    p_xray.add_argument("--ray-type", default="camera", choices=("camera", "transmission", "shadow", "glossy", "all"))
    p_xray.add_argument("--include-hidden", action="store_true")
    p_xray.add_argument("--mirror", help="Mirror object name for secondary glossy reflection trace")
    p_xray.add_argument("--depth-summary", action="store_true", help="Emit compact region depth/object provenance table for VLM QA briefs")
    p_xray.add_argument("--out")
    p_xray.set_defaults(func=cmd_xray)

    p_ab = sub.add_parser("ab-crop", help="6-10s single-launch border-crop A/B diagnostic (base vs clay vs --hide/--noshadow/--nolight)")
    _add_render_flags(p_ab)
    p_ab.add_argument("--frame", type=int, required=True)
    p_ab.add_argument("--box", help="ROI x0,y0,x1,y1")
    p_ab.add_argument("--at", help="Center pixel x,y (used with --pad)")
    p_ab.add_argument("--pad", type=int, default=48)
    p_ab.add_argument("--coord-space", default="scaled", choices=("scaled", "native"))
    p_ab.add_argument("--no-clay", action="store_true")
    p_ab.add_argument("--clay-include-transmissive", action="store_true", help="Also override transparent/transmissive materials in clay mode")
    p_ab.add_argument("--hide", action="append", default=[], help="Object glob to hide (repeatable)")
    p_ab.add_argument("--noshadow", action="append", default=[], help="Object glob to set visible_shadow=False (repeatable)")
    p_ab.add_argument("--nolight", action="append", default=[], help="Light glob to mute (repeatable)")
    p_ab.add_argument("--strip", help="Output labelled horizontal comparison strip PNG")
    p_ab.add_argument("--out-json", help="Output JSON diagnostics path")
    p_ab.set_defaults(func=cmd_ab_crop, scale=60, samples=8, compositor="off", fixed_seed=True)

    p_sp = sub.add_parser("surface-profile", help="<3s 1D/2D axial slope atan2(-dR, dS), crease detector & active-vs-collapsed vertex probe")
    _add_blender_host_flags(p_sp)
    p_sp.add_argument("--object", required=True)
    p_sp.add_argument("--frame", type=int)
    p_sp.add_argument("--axis", default="Y", choices=("X", "Y", "Z"))
    p_sp.add_argument("--band", help="Optional world band lo,hi along --axis")
    p_sp.add_argument("--bins", type=int, default=48)
    p_sp.add_argument("--max-radius", type=float, help="Optional radius filter to exclude far-parked off-screen verts")
    p_sp.add_argument("--harmonics", action="store_true")
    p_sp.add_argument("--out")
    p_sp.set_defaults(func=cmd_surface_profile)

    p_batch = sub.add_parser("batch", help="Single-session phase-isolated pipeline (Phase 1 read-only -> Phase 2 playblast/crop -> Phase 3 diff/flip)")
    _add_blender_host_flags(p_batch)
    p_batch.add_argument("--ops-file", "--ops", dest="ops_file", required=True, help="JSON file describing ordered ops")
    p_batch.add_argument("--out", help="Optional aggregated verdict JSON path")
    p_batch.set_defaults(func=cmd_batch)

    p_still = sub.add_parser("still", help="Render targeted keyframes or border crops")
    p_still.add_argument("--frames", required=True)
    _add_render_flags(p_still)
    review_image.add_flags(p_still)
    p_still.set_defaults(func=cmd_still, scale=100)

    p_style = sub.add_parser("style-preview", help="Fast lookdev hero frames, border crop, parameter sweep, strip, manifest & live-grade HTML")
    p_style.add_argument("--frames", default="auto")
    p_style.add_argument("--sweep")
    p_style.add_argument("--crop-center", type=float)
    p_style.add_argument("--strip")
    p_style.add_argument("--html")
    p_style.add_argument("--no-html", action="store_true")
    p_style.add_argument("--no-fast", action="store_true")
    p_style.add_argument("--batch-frames", type=int, default=8, help="Subprocess chunk size for VRAM-safe Cycles rendering (default: 8; pass 0 for single launch)")
    p_style.add_argument("--oom-fallback-from", default=None, help=argparse.SUPPRESS)
    p_style.add_argument("--oom-fallback-hash", default=None, help=argparse.SUPPRESS)
    p_style.add_argument("--expected-blend-mtime", type=int, default=None, help=argparse.SUPPRESS)
    p_style.add_argument("--title", default="")
    _add_render_flags(p_style)
    review_image.add_flags(p_style)
    p_style.set_defaults(func=cmd_style_preview, scale=60, samples=6)

    p_clip = sub.add_parser("clip", help="Render frame window with progressive MP4 streaming & VRAM-safe recycling")
    p_clip.add_argument("--range", default="full")
    p_clip.add_argument("--step", type=int, default=1)
    p_clip.add_argument("--fps", type=float, default=0.0, help="Optional explicit FPS to skip pre-flight inspect when --range and --engine are explicit")
    p_clip.add_argument("--clip-out")
    p_clip.add_argument("--audio")
    p_clip.add_argument("--delete-frames", action="store_true")
    p_clip.add_argument("--flush-every", type=int, default=24)
    p_clip.add_argument("--batch-frames", type=int, default=None)
    p_clip.add_argument("--no-recover-oom", dest="recover_oom", action="store_false")
    p_clip.add_argument("--no-cpu-fallback", dest="cpu_fallback", action="store_false")
    p_clip.add_argument("--frame-timeout", type=int, default=180)
    _add_render_flags(p_clip)
    p_clip.set_defaults(func=cmd_clip, recover_oom=True, cpu_fallback=True)

    p_worker = sub.add_parser("_render-worker", help=argparse.SUPPRESS)
    p_worker.add_argument("--frames", required=True)
    _add_render_flags(p_worker)
    p_worker.set_defaults(func=cmd_render_worker)

    p_pb = sub.add_parser("playblast-audit", help="Fast Workbench Clay-Cavity + Flat Color-ID pre-Cycles visibility & topology gate")
    _add_blender_host_flags(p_pb)
    p_pb.add_argument("--mode", default="both", choices=("color-id", "clay-cavity", "both"))
    p_pb.add_argument("--frames")
    p_pb.add_argument("--range")
    p_pb.add_argument("--step", type=int, default=4)
    p_pb.add_argument("--color-map")
    p_pb.add_argument("--scale", type=int, default=50)
    p_pb.add_argument("--out")
    p_pb.add_argument("--strip")
    p_pb.add_argument("--clip-out")
    p_pb.add_argument("--audit-out")
    p_pb.add_argument("--delete-id-pngs", action="store_true", help="Delete temporary id_XXXX.png files after counting pixels")
    p_pb.set_defaults(func=cmd_playblast_audit)

    p_ch = sub.add_parser("choice-sheet", help="Fast multi-option visual/animation choice sheet (Option A/B/C)")
    p_ch.add_argument("--variants", required=True)
    p_ch.add_argument("--frames")
    p_ch.add_argument("--range")
    p_ch.add_argument("--step", type=int, default=2)
    p_ch.add_argument("--strip")
    p_ch.add_argument("--clip-out")
    p_ch.add_argument("--html")
    _add_render_flags(p_ch)
    review_image.add_flags(p_ch)
    p_ch.set_defaults(func=cmd_choice_sheet, scale=100, samples=4)

    p_gf = sub.add_parser("golden-flip", help="NVIDIA FLIP golden-zone perceptual regression gate (bless | check)")
    p_gf.add_argument("action", choices=("bless", "check"))
    p_gf.add_argument("--preview-dir", default="preview/style")
    p_gf.add_argument("--golden-dir", default="work/goldens/frames")
    p_gf.add_argument("--diff-dir")
    p_gf.add_argument("--zones-file", help="Optional JSON mapping zone names to frame lists")
    p_gf.add_argument("--zones", default="all")
    p_gf.add_argument("--exclude-zones", default="")
    p_gf.add_argument("--frames", default="")
    p_gf.add_argument("--blend", help="Optional staging .blend path for freshness/build_id binding")
    p_gf.add_argument("--backend", default="auto", choices=("auto", "flip", "numpy"))
    p_gf.add_argument("--max-mean", type=float, default=0.045)
    p_gf.add_argument("--max-p95", type=float, default=0.14)
    p_gf.add_argument("--numpy-max-mean", type=float, default=None, help="Optional NumPy fallback mean threshold (default: 0.65 * --max-mean)")
    p_gf.add_argument("--numpy-max-p95", type=float, default=None, help="Optional NumPy fallback p95 threshold (default: 0.70 * --max-p95)")
    p_gf.add_argument("--save-all-diffs", action="store_true")
    p_gf.add_argument("--allow-stale", action="store_true")
    p_gf.add_argument("--allow-missing-golden", action="store_true")
    p_gf.add_argument("--allow-unverified-golden", action="store_true")
    p_gf.add_argument("--out")
    p_gf.add_argument("--json", dest="json_out", action="store_true")
    p_gf.set_defaults(func=cmd_golden_flip)

    p_rl = sub.add_parser("relight", help="Cycles Light-Group Multi-Layer EXR capture & interactive OCIO-LUT workbench (capture | build-ui)")
    p_rl.add_argument("action", choices=("capture", "build-ui"))
    p_rl.add_argument("--frames", default="1")
    p_rl.add_argument("--groups", help="Optional JSON mapping light group names to object lists")
    p_rl.add_argument("--in-dir", help="Input relight capture directory for build-ui (defaults to --out)")
    p_rl.add_argument("--html", help="Optional output HTML path for build-ui")
    p_rl.add_argument("--title", default="")
    _add_render_flags(p_rl)
    p_rl.set_defaults(func=cmd_relight, scale=40, samples=16)

    p_qa = sub.add_parser("qa-brief", help="Spec-locked anti-drift VLM QA brief generator with fail-closed manifest & depth provenance")
    p_qa.add_argument("--spec", default="DESIGN_SPEC.md")
    p_qa.add_argument("--preview-dir", default="preview/style")
    p_qa.add_argument("--blend", help="Staging .blend path for fail-closed build_id / mtime verification")
    p_qa.add_argument("--frames", default="")
    p_qa.add_argument("--label", default="Candidate Pass")
    p_qa.add_argument("--audit-json", default="")
    p_qa.add_argument("--depth-json", default="")
    p_qa.add_argument("--notes", default="")
    p_qa.add_argument("--allow-stale", action="store_true")
    p_qa.add_argument("--allow-no-spec", action="store_true")
    p_qa.add_argument("--allow-no-blend", action="store_true")
    p_qa.add_argument("--out", default="")
    p_qa.add_argument("--json", dest="json_out", action="store_true")
    p_qa.set_defaults(func=cmd_qa_brief)

    p_as = sub.add_parser("assets", help="Search public assets or inventory trusted local Blender, GLB and BVH files")
    p_as.add_argument("action", choices=("search", "fetch", "inventory"))
    p_as.add_argument("--source", default="polyhaven", choices=("all", "polyhaven", "ambientcg", "extensions", "local"))
    p_as.add_argument("--paths", nargs="+", help="Inventory these trusted files, replacing the index file list")
    p_as.add_argument("--index", help="Local inventory JSON to search")
    p_as.add_argument("--refresh", action="store_true", help="Reinspect even unchanged root files")
    p_as.add_argument("--query", default="")
    p_as.add_argument("--type", dest="asset_type", default="all")
    p_as.add_argument("--limit", type=int, default=12)
    p_as.add_argument("--id", default="")
    p_as.add_argument("--format", default="auto")
    p_as.add_argument("--res", default="1k")
    p_as.add_argument("--out", default="assets")
    p_as.add_argument("--no-extract", action="store_true", help="Do not extract ambientCG PBR zip files")
    p_as.add_argument("--blender")
    p_as.set_defaults(func=cmd_assets)

    p_cc = sub.add_parser("crop-check", help="Fast 1:1 native-pixel zoom, radiometric meter & reference sheet to spot CG/LOD tells")
    p_cc.add_argument("--proof", required=True, help="Rendered proof image path")
    p_cc.add_argument("--ref", action="append", default=[], help="Optional reference image path(s) (repeatable or comma-separated)")
    p_cc.add_argument("--crops", default="", help="Optional 1:1 crop boxes 'x0,y0,x1,y1;...' (defaults to 4 automatic zones)")
    p_cc.add_argument("--regions", default="", help="Optional named radiometric meter regions 'name:x0,y0,x1,y1;...'")
    p_cc.add_argument("--out", default="", help="Output contact-sheet PNG path")
    p_cc.set_defaults(func=cmd_crop_check)

    p_html = sub.add_parser("compare-html", help="Build standalone interactive before/after & live-grade review HTML")
    p_html.add_argument("--current", required=True)
    p_html.add_argument("--before")
    p_html.add_argument("--out")
    p_html.add_argument("--title", default="Blender Preview Review")
    p_html.set_defaults(func=cmd_compare_html)

    p_si = sub.add_parser("scene-index", help="Emit compact (<3 KB) scene object registry + camera axis sign card")
    _add_blender_host_flags(p_si)
    p_si.add_argument("--frame", type=int)
    p_si.add_argument("--visible-only", action="store_true")
    p_si.add_argument("--out", help="Optional JSON output path")
    p_si.set_defaults(func=cmd_scene_index)

    p_tr = sub.add_parser("track", help="Fast depsgraph screen-space trajectory, visibility & sampled vertex distances")
    _add_blender_host_flags(p_tr)
    p_tr.add_argument("--object", required=True, help="Exact name or glob/substring pattern")
    p_tr.add_argument("--dist-to", help="Second mesh for minimum sampled vertex distance (origin for non-mesh source); not surface clearance")
    p_tr.add_argument("--range", help="Frame range START-END")
    p_tr.add_argument("--frames", help="Comma-separated frame list")
    p_tr.add_argument("--step", type=int, default=1)
    p_tr.set_defaults(func=cmd_track)

    p_scan = sub.add_parser("motion-scan", help="Sample several evaluated targets and mesh intersections in one scene pass")
    _add_blender_host_flags(p_scan)
    p_scan.add_argument("--range", required=True, help="Contiguous Blender frames, e.g. 40-111")
    p_scan.add_argument("--object", action="append", default=[], help="Exact mesh (vertex mean) or object (origin) name")
    p_scan.add_argument("--bone", action="append", nargs=2, default=[], metavar=("RIG", "BONE"), help="Pose bone tail")
    p_scan.add_argument("--vertex", action="append", nargs=2, default=[], metavar=("MESH", "INDEX"), help="Evaluated vertex on a stable mesh")
    p_scan.add_argument("--video", help="Bind this scan to the corresponding preview clip for motion-proof")
    p_scan.add_argument("--overlap", action="append", nargs=2, default=[], metavar=("A", "B"), help="Mesh surface intersection candidates")
    p_scan.add_argument("--out", required=True, help="Motion trace JSON for motion-proof")
    p_scan.set_defaults(func=cmd_motion_scan)

    p_index = sub.add_parser("plate-index", help="Raycast a matched scene render into a reusable 3D feature index")
    p_index.add_argument("--blend", required=True)
    p_index.add_argument("--master", required=True, help="Exact matching full-frame image")
    p_index.add_argument("--frame", required=True, type=int)
    p_index.add_argument("--exclude", action="append", default=[], help="Exact moving object to ignore; repeatable")
    p_index.add_argument("--out", required=True, help="New .npz file")
    p_index.add_argument("--blender")
    p_index.set_defaults(func=cmd_plate, plate_op="index")

    p_fit = sub.add_parser("plate-fit", help="Fit a perspective camera to a new plate from a scene index or manual landmarks")
    p_fit.add_argument("--reference", required=True)
    source = p_fit.add_mutually_exclusive_group(required=True)
    source.add_argument("--index", help="plate-index .npz for this same set")
    source.add_argument("--marks", help="JSON list of at least 16 [X,Y,Z,x,y] landmark rows")
    p_fit.add_argument("--lens-mm", type=float, help="Known focal length on a 36mm horizontal film gate")
    p_fit.add_argument("--out", required=True, help="New folder for camera.json and check.png")
    p_fit.set_defaults(func=cmd_plate, plate_op="fit")

    p_ptr = sub.add_parser("plate-track", help="Recover a fixed-lens camera move for a continuous matched shot")
    p_ptr.add_argument("--index", required=True)
    p_ptr.add_argument("--video", required=True, help="5–600 constant-rate frames of the indexed set")
    p_ptr.add_argument("--first", type=int, default=1)
    p_ptr.add_argument("--lens-mm", type=float, help="Known focal length on a 36mm horizontal film gate")
    p_ptr.add_argument("--smooth", type=int, default=1, help="Optional odd local smoothing window in frames")
    p_ptr.add_argument("--out", required=True, help="New .json file containing editable poses")
    p_ptr.set_defaults(func=cmd_plate, plate_op="track")

    p_pair = sub.add_parser("blind-pair", help="Counterbalanced, anonymous review of two matched PNGs or MP4s")
    p_pair.add_argument("inputs", nargs=2, metavar="PATH")
    p_pair.add_argument("--out", required=True, help="New folder for two presentation orders and a private key")
    review_image.add_flags(p_pair)
    p_pair.set_defaults(func=cmd_blind_pair)

    p_proof = sub.add_parser("motion-proof", help="Inspect consecutive preview frames and optionally align a motion scan")
    p_proof.add_argument("--video", required=True, help="One continuous constant-rate shot, 5–600 frames")
    p_proof.add_argument("--out", required=True, help="Dedicated folder for preview cache, JSON and strip")
    p_proof.add_argument("--first", type=int, help="First Blender frame of the preview (default 1)")
    p_proof.add_argument("--scan", help="Optional motion-scan JSON for this shot")
    p_proof.add_argument("--blend", help="Source of the scan, checked by SHA-256")
    p_proof.add_argument("--at", type=int, help="Center strip on this Blender frame")
    p_proof.add_argument("--crop", help="Add a native top-left x,y,width,height detail strip")
    p_proof.add_argument("--stabilize", type=int, help="Move crop with camera drift at this scan track index (1-based)")
    p_proof.add_argument("--json", dest="json_out", action="store_true")
    review_image.add_flags(p_proof)
    p_proof.set_defaults(func=cmd_motion_proof)

    p_ab = sub.add_parser(
        "ab-clip", help="Side-by-side labelled preview clip (eevee | workbench | cycles)",
        description="Render settings, range and step apply to .blend inputs only. Supply videos already matched "
                    "for range and cadence. Cycles uses fast settings and permits CPU fallback even at 100% scale.",
    )
    p_ab.add_argument("--prev", help="Previous build (.mp4 cached or .blend)")
    p_ab.add_argument("--new", required=True, help="New build (.blend or .mp4)")
    p_ab.add_argument("--range", required=True, help="Frame range START-END")
    p_ab.add_argument("--step", type=int, default=1)
    p_ab.add_argument("--engine", default="eevee", choices=("eevee", "workbench", "cycles"))
    p_ab.add_argument("--scale", type=int, default=100)
    p_ab.add_argument("--samples", type=int, default=4)
    p_ab.add_argument("--device", default="cuda")
    p_ab.add_argument("--batch-frames", type=int, default=12)
    p_ab.add_argument("--fps", type=float, default=24.0)
    p_ab.add_argument("--audio", help="Optional full-film audio track (auto-sliced to --range)")
    p_ab.add_argument("--prev-label", default="BEFORE")
    p_ab.add_argument("--new-label", default="AFTER")
    p_ab.add_argument("--save-new", help="Optional cache path to save rendered new side .mp4 for future compares")
    p_ab.add_argument("--out", required=True, help="Output side-by-side .mp4 path")
    p_ab.add_argument("--blender")
    p_ab.set_defaults(func=cmd_ab_clip)

    p_clean = sub.add_parser("clean", help="Audit or prune Blender backup/cache clutter")
    p_clean.add_argument("--root", required=True)
    mode = p_clean.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--apply", action="store_true")
    p_clean.add_argument("--prune-preview", action="store_true")
    p_clean.set_defaults(func=cmd_clean)

    return parser


def main() -> int:
    args = build_parser().parse_args(_cli_args(sys.argv))
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
