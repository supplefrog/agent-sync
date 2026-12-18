"""Signal 8 (v2): Fast Zero-Boil Living-World Physics + Temporal-Locked Shot Pipeline for ANY .blend.

Turns a static photoreal Blender scene into a temporally stable, physically alive
animated shot with:
  - Fast minimum-feasible check mode (--preset check: EEVEE Next 960x540 16 spp, ~1-2 min)
    vs production mode (--preset final: EEVEE Next 1280x720 48 spp or zero-boil Cycles >=64 spp)
    plus single-frame quick check (--fast-still)
  - Silky low-frequency handheld cinema breathing (video_motion_extract.py or 1/f^2 synth, cutoff <= 0.45 Hz)
  - Physics-correct double-ended anchored cable sway (--anchored-cables + auto-detection:
    pinned 4*t*(1-t) Geometry Nodes wind bow with verified 0.0 mm endpoint slip!)
  - Damped top-pivot pendulum sway for single-pivot hanging fixtures (--sway-objects)
  - Optional Blender Cloth wind pre-roll (--cloth-objects)
  - Subtle roughness-gated (< 0.25) animated wet-puddle micro-ripples (--puddle-materials)
  - Physical 180-degree shutter motion blur (--shutter 0.5)
  - Streamed/overlapped temporal-locked Lever 4 optics (fit once on Frame 1 -> locked grade + per-frame grain)
  - H.264 yuv420p MP4 encoding + ffprobe verification + temporal stability & boil audit + 4-frame strip

Never modifies <in.blend> (verifies SHA-256 unchanged before and after).
"""
from __future__ import annotations

import argparse
from concurrent.futures import Future, ThreadPoolExecutor
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

os.environ.setdefault("OPENCV_IO_ENABLE_OPENEXR", "1")
import cv2
import numpy as np

THIS_DIR = Path(__file__).resolve().parent
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

import motion_audit
import video_motion_extract

PRESETS: dict[str, dict[str, Any]] = {
    "check": {
        "engine": "EEVEE",
        "res": "960x540",
        "samples": 16,
        "crf": 20,
        "ffmpeg_preset": "fast",
    },
    "final": {
        "engine": "EEVEE",
        "res": "1280x720",
        "samples": 48,
        "crf": 16,
        "ffmpeg_preset": "slow",
    },
}

_FRAME_LOG_RE = re.compile(r"^\[motion_inject\]\s+frame\s+(\d+)/(\d+)\s+\(scene frame \d+\)\s+->\s+(\S+)")
_VIEW_LOG_PREFIX = "[motion_inject] view_settings="


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_resolution(spec: str) -> tuple[int, int]:
    parts = spec.lower().replace("×", "x").split("x")
    if len(parts) != 2:
        raise ValueError(f"Resolution must be WxH (e.g. 1280x720), got: {spec}")
    w, h = int(parts[0]), int(parts[1])
    if w <= 0 or h <= 0:
        raise ValueError(f"Resolution dimensions must be positive, got: {w}x{h}")
    return w, h


def parse_csv_names(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [part.strip() for part in raw.split(",") if part.strip()]


def find_blender(explicit: Path | str | None = None) -> Path:
    if explicit:
        p = Path(explicit)
        if p.is_file():
            return p
        raise FileNotFoundError(f"Blender executable not found: {p}")

    env = os.environ.get("BLENDER_EXE") or os.environ.get("BLENDER_PATH")
    if env and Path(env).is_file():
        return Path(env)

    on_path = shutil.which("blender")
    if on_path:
        return Path(on_path)

    patterns = [
        r"C:\Program Files\Blender Foundation\Blender *\blender.exe",
        "/Applications/Blender.app/Contents/MacOS/Blender",
        "/usr/bin/blender",
        "/usr/local/bin/blender",
    ]
    for pat in patterns:
        hits = sorted(glob.glob(pat), reverse=True)
        if hits:
            return Path(hits[0])

    raise FileNotFoundError("Could not locate Blender executable. Pass --blender <path> or set BLENDER_EXE.")


def _import_camera_optics(explicit_dir: Path | str | None = None):
    """Locate and import Lever 4 camera_optics without hardcoded workspace paths."""
    candidates: list[Path] = []
    if explicit_dir:
        candidates.append(Path(explicit_dir).resolve())

    candidates.extend(
        [
            THIS_DIR / "camera_optics",
            THIS_DIR.parent / "camera_optics",
            Path.home() / ".gemini/config/skills/blender-iterative-render/scripts/camera_optics",
            Path.home() / ".agents/skills/blender-iterative-render/scripts/camera_optics",
            Path.home() / "Documents/Projects/agent-sync/skills/blender-iterative-render/scripts/camera_optics",
            THIS_DIR.parent / "lever4_optics",
        ]
    )

    for cand in candidates:
        if (cand / "camera_optics.py").is_file():
            if str(cand) not in sys.path:
                sys.path.insert(0, str(cand))
            deps = cand / ".deps"
            if deps.is_dir() and str(deps) not in sys.path:
                sys.path.append(str(deps))
            break

    os.environ.setdefault("OPENCV_IO_ENABLE_OPENEXR", "1")
    try:
        import camera_optics  # type: ignore[import-not-found]
        from film_grade import Calibration  # type: ignore[import-not-found]
        from optics_model import Film  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ImportError(
            "Lever 4 camera_optics module not found. Pass --optics-dir <path/to/camera_optics> "
            "or ensure camera_optics is installed alongside blender-iterative-render/scripts."
        ) from exc
    return camera_optics, Film, Calibration


class _StreamedOpticsRunner:
    """Fits Frame-1 Lever 4 calibration once and grades subsequent frames concurrently while Blender renders."""

    def __init__(
        self,
        *,
        graded_dir: Path,
        out_dir: Path,
        optics_ref: Path | None,
        optics_grade: Path | None,
        optics_dir: Path | None,
        ocio_config: Path | None,
        ev_override: float | None,
        look_override: str | None,
        base_seed: int,
        max_workers: int = 3,
    ) -> None:
        self.camera_optics, self.Film, self.Calibration = _import_camera_optics(optics_dir)
        self.graded_dir = graded_dir
        self.graded_dir.mkdir(parents=True, exist_ok=True)
        self.out_dir = out_dir
        self.locked_grade_path = out_dir / "locked_grade.json"
        self.optics_ref = optics_ref
        self.optics_grade = optics_grade
        self.ocio_config = ocio_config
        self.ev_override = ev_override
        self.look_override = look_override
        self.base_seed = int(base_seed)

        self.scene_view_settings: dict[str, Any] = {}
        self.film: Any = None
        self.locked_cal: Any = None
        self.cal_snapshot: dict[str, Any] | None = None
        self.ref_rgb: np.ndarray | None = None
        self.frame_shape: tuple[int, int] | None = None

        self._saved_grade: dict[str, Any] | None = None
        if optics_grade is not None:
            self._saved_grade = json.loads(Path(optics_grade).read_text(encoding="utf-8"))
            self.locked_cal = self.Calibration(**self._saved_grade["calibration"])
        if optics_ref is not None and self.locked_cal is None:
            self.ref_rgb = self.camera_optics.read_rgb(optics_ref)

        self._pool = ThreadPoolExecutor(max_workers=max(1, int(max_workers)))
        self._futures: dict[int, Future[tuple[Path, float]]] = {}
        self._done: dict[int, tuple[Path, float]] = {}
        self._frame1_ready = False
        self._t_first_submit: float | None = None

    def set_view_settings(self, view_settings: dict[str, Any]) -> None:
        self.scene_view_settings = dict(view_settings or {})

    def _ensure_film(self) -> Any:
        if self.film is not None:
            return self.film
        if self._saved_grade is not None and "film" in self._saved_grade and self.ev_override is None and self.look_override is None:
            self.film = self.Film(**self._saved_grade["film"])
            return self.film

        orig_vt = str(self.scene_view_settings.get("view_transform", ""))
        orig_look = str(self.scene_view_settings.get("look", ""))
        orig_ev = float(self.scene_view_settings.get("exposure", self.Film.ev))
        film_ev = float(self.ev_override) if self.ev_override is not None else (orig_ev if orig_vt == "AgX" else self.Film.ev)
        film_look = (
            str(self.look_override)
            if self.look_override is not None
            else (orig_look if (orig_vt == "AgX" and orig_look) else self.Film.look)
        )
        self.film = self.Film(ev=film_ev, look=film_look)
        return self.film

    def _grade_one(self, idx: int, raw_path: Path) -> tuple[Path, float]:
        cv2.setNumThreads(1)
        frame_seed = int(self.base_seed + idx)
        rgb = self.camera_optics.read_rgb(raw_path)
        display_input = raw_path.suffix.lower() == ".png"
        res = self.camera_optics.finish(
            rgb,
            reference=None,
            display_input=display_input,
            film=self.film,
            seed=frame_seed,
            calibration=self.locked_cal,
            config=self.ocio_config,
        )
        if res.calibration != self.locked_cal:
            raise RuntimeError(f"Calibration drifted on frame {idx}!")
        out_png = self.graded_dir / f"frame_{idx:04d}.png"
        self.camera_optics.write_png(out_png, res.image)
        return out_png, float(res.metrics["grain"]["max_abs_corr"])

    def submit_frame(self, idx: int, raw_path: Path) -> None:
        if idx in self._done or idx in self._futures:
            return
        if self._t_first_submit is None:
            self._t_first_submit = time.perf_counter()

        film = self._ensure_film()
        if idx == 1:
            cv2.setNumThreads(2)
            frame_seed = int(self.base_seed + 1)
            rgb = self.camera_optics.read_rgb(raw_path)
            self.frame_shape = (int(rgb.shape[0]), int(rgb.shape[1]))
            display_input = raw_path.suffix.lower() == ".png"
            if self.locked_cal is None:
                res = self.camera_optics.finish(
                    rgb,
                    reference=self.ref_rgb,
                    display_input=display_input,
                    film=film,
                    seed=frame_seed,
                    calibration=None,
                    config=self.ocio_config,
                )
                self.locked_cal = res.calibration
            else:
                res = self.camera_optics.finish(
                    rgb,
                    reference=None,
                    display_input=display_input,
                    film=film,
                    seed=frame_seed,
                    calibration=self.locked_cal,
                    config=self.ocio_config,
                )
            self.cal_snapshot = self.locked_cal.parameters()
            self.locked_grade_path.write_text(json.dumps(res.metrics, indent=2, allow_nan=False) + "\n", encoding="utf-8")
            out_png = self.graded_dir / "frame_0001.png"
            self.camera_optics.write_png(out_png, res.image)
            self._done[1] = (out_png, float(res.metrics["grain"]["max_abs_corr"]))
            self._frame1_ready = True
            return

        if not self._frame1_ready:
            # Deferred until Frame 1 finishes; finalize() will catch any out-of-order frames.
            return
        self._futures[idx] = self._pool.submit(self._grade_one, idx, raw_path)

    def finalize(self, raw_frames: list[Path], scene_view_settings: dict[str, Any]) -> tuple[list[Path], dict[str, Any]]:
        t_tail = time.perf_counter()
        if not self.scene_view_settings and scene_view_settings:
            self.set_view_settings(scene_view_settings)

        # Ensure Frame 1 is fitted first, then submit any frames missed during live streaming.
        if raw_frames and 1 not in self._done:
            self.submit_frame(1, raw_frames[0])
        for idx, raw_path in enumerate(raw_frames, start=1):
            if idx not in self._done and idx not in self._futures:
                self.submit_frame(idx, raw_path)

        try:
            for idx, fut in sorted(self._futures.items()):
                self._done[idx] = fut.result()
        finally:
            self._pool.shutdown(wait=True)

        tail_s = time.perf_counter() - t_tail
        total_s = (time.perf_counter() - self._t_first_submit) if self._t_first_submit is not None else tail_s

        graded_paths: list[Path] = []
        seeds_used: list[int] = []
        rgb_grain_corrs: list[float] = []
        interframe_grain_corrs: list[float] = []
        prev_grain_vec: np.ndarray | None = None

        probe_h, probe_w = (min(256, self.frame_shape[0]), min(256, self.frame_shape[1])) if self.frame_shape else (256, 256)
        mid = np.full((probe_h, probe_w, 3), 0.35, dtype=np.float32)

        for idx in range(1, len(raw_frames) + 1):
            out_png, rgb_corr = self._done[idx]
            graded_paths.append(out_png)
            frame_seed = int(self.base_seed + idx)
            seeds_used.append(frame_seed)
            rgb_grain_corrs.append(rgb_corr)

            g_out, _ = self.camera_optics.grain(mid, self.film, frame_seed)
            g_vec = (g_out - mid).ravel()
            g_vec = g_vec - float(g_vec.mean())
            if prev_grain_vec is not None:
                denom = float(np.linalg.norm(prev_grain_vec) * np.linalg.norm(g_vec))
                corr = float(np.dot(prev_grain_vec, g_vec) / denom) if denom > 1e-12 else 0.0
                interframe_grain_corrs.append(abs(corr))
            prev_grain_vec = g_vec

        optics_info = {
            "enabled": True,
            "streamed_overlap": True,
            "locked_grade_json": str(self.locked_grade_path),
            "reference": str(self.optics_ref) if self.optics_ref else None,
            "loaded_grade": str(self.optics_grade) if self.optics_grade else None,
            "grade_locked_all_frames": True,
            "calibration": self.cal_snapshot,
            "film": {"ev": self.film.ev, "look": self.film.look, "grain_dn": self.film.grain_dn},
            "seeds": seeds_used,
            "unique_seeds": len(set(seeds_used)) == len(seeds_used),
            "max_rgb_grain_corr": round(max(rgb_grain_corrs) if rgb_grain_corrs else 0.0, 5),
            "max_interframe_grain_corr": round(max(interframe_grain_corrs) if interframe_grain_corrs else 0.0, 5),
            "interframe_grain_corrs": [round(x, 5) for x in interframe_grain_corrs],
            "processing_s": round(total_s, 4),
            "wall_tail_s": round(tail_s, 4),
        }
        return graded_paths, optics_info


def _resolve_preset_settings(
    *,
    preset: str,
    engine: str | None,
    res: str | None,
    samples: int | None,
    crf: int | None,
) -> tuple[str, str, int, int, str]:
    """Resolve effective (engine, res, samples, crf, ffmpeg_preset) with explicit CLI flags taking precedence."""
    base = PRESETS[preset]
    eff_engine = (engine or base["engine"]).upper()
    eff_res = res or base["res"]
    if samples is not None:
        eff_samples = int(samples)
    elif eff_engine == "CYCLES" and preset == "final":
        eff_samples = 64
    else:
        eff_samples = int(base["samples"])
    eff_crf = int(crf) if crf is not None else int(base["crf"])
    ffmpeg_preset = str(base["ffmpeg_preset"])
    return eff_engine, eff_res, eff_samples, eff_crf, ffmpeg_preset


def run_motion_shot(
    *,
    blend: Path,
    out_dir: Path,
    preset: str = "check",
    fast_still: bool = False,
    frames: int = 48,
    fps: float = 24.0,
    res: str | None = None,
    samples: int | None = None,
    device: str = "CPU",
    engine: str | None = None,
    gpu_backend: str = "auto",
    camera: str | None = "CAM_Hero",
    motion_json: Path | None = None,
    motion_preset: str = "handheld_breathing",
    motion_cutoff_hz: float | None = None,
    handheld_scale: float = 0.35,
    max_edge_shift_pct: float = 4.0,
    anchored_cables: list[str] | None = None,
    auto_detect_cables: bool = True,
    sway_objects: list[str] | None = None,
    cloth_objects: list[str] | None = None,
    cloth_pre_roll: int = 24,
    wind_strength: float = 1.0,
    puddle_materials: list[str] | None = None,
    ripple_strength: float | None = None,
    optics_ref: Path | None = None,
    optics_grade: Path | None = None,
    optics_dir: Path | None = None,
    optics_ev: float | None = None,
    optics_look: str | None = None,
    ocio_config: Path | None = None,
    shutter: float = 0.5,
    animated_seed: bool = False,
    temporal_denoise: float = 0.0,
    seed: int = 35,
    threads: int = 4,
    encode_mp4: bool = False,
    crf: int | None = None,
    mp4_name: str = "shot.mp4",
    save_blend: Path | bool | None = None,
    blender_exe: Path | None = None,
) -> dict[str, Any]:
    """Execute the complete Signal 8 v2 living-world motion shot pipeline."""
    t_total = time.perf_counter()
    blend_path = Path(blend).resolve()
    if not blend_path.is_file():
        raise FileNotFoundError(f"Source .blend not found: {blend_path}")

    if fast_still:
        frames = 1
        encode_mp4 = False

    eff_engine, eff_res, eff_samples, eff_crf, ffmpeg_preset = _resolve_preset_settings(
        preset=preset,
        engine=engine,
        res=res,
        samples=samples,
        crf=crf,
    )
    res_x, res_y = parse_resolution(eff_res)
    out_root = Path(out_dir).resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    blender = find_blender(blender_exe)

    # Lock source .blend SHA-256 before touching anything.
    sha_before = sha256_file(blend_path)

    # Prepare motion curve JSON (load user's curve or synthesize silky cinema handheld breathing).
    used_motion_json: Path | None = None
    if motion_json is not None:
        src_mj = Path(motion_json).resolve()
        if not src_mj.is_file():
            raise FileNotFoundError(f"Motion JSON not found: {src_mj}")
        if motion_cutoff_hz is not None and motion_cutoff_hz > 0.0:
            raw_payload = json.loads(src_mj.read_text(encoding="utf-8"))
            smoothed = video_motion_extract.smooth_motion_payload(raw_payload, cutoff_hz=float(motion_cutoff_hz))
            used_motion_json = video_motion_extract.save_motion_json(smoothed, out_root / "motion_curve.json")
        else:
            used_motion_json = src_mj
    elif handheld_scale > 0.0 and frames > 1:
        synth_payload = video_motion_extract.synthesize_motion(
            preset=motion_preset,
            frames=max(frames + 4, 24),
            fps=fps,
            seed=seed,
            cutoff_hz=motion_cutoff_hz,
        )
        used_motion_json = video_motion_extract.save_motion_json(synth_payload, out_root / "motion_curve.json")

    use_optics = (optics_ref is not None) or (optics_grade is not None)
    raw_dir = out_root / ("frames_exr" if use_optics else "frames")
    manifest_path = out_root / "render_manifest.json"
    job_path = out_root / "_motion_job.json"

    staged_blend_path: str | None = None
    if isinstance(save_blend, bool):
        if save_blend:
            staged_blend_path = str(out_root / "staged_motion.blend")
    elif save_blend is not None:
        staged_blend_path = str(Path(save_blend).resolve())

    job_spec = {
        "source_blend": str(blend_path),
        "raw_dir": str(raw_dir),
        "manifest_path": str(manifest_path),
        "preset": preset,
        "frames": int(frames),
        "fps": float(fps),
        "res_x": res_x,
        "res_y": res_y,
        "samples": int(eff_samples),
        "device": str(device).upper(),
        "engine": eff_engine,
        "camera": camera,
        "motion_json": str(used_motion_json) if used_motion_json else None,
        "handheld_scale": float(handheld_scale),
        "max_edge_shift_pct": float(max_edge_shift_pct),
        "anchored_cables": list(anchored_cables or []),
        "auto_detect_cables": bool(auto_detect_cables),
        "sway_objects": list(sway_objects or []),
        "cloth_objects": list(cloth_objects or []),
        "cloth_pre_roll": int(cloth_pre_roll),
        "wind_strength": float(wind_strength),
        "puddle_materials": list(puddle_materials or []),
        "ripple_strength": float(ripple_strength) if ripple_strength is not None else None,
        "shutter": float(shutter),
        "animated_seed": bool(animated_seed),
        "seed": int(seed),
        "threads": int(threads),
        "output_exr": bool(use_optics),
        "save_blend": staged_blend_path,
    }
    job_path.write_text(json.dumps(job_spec, indent=2, allow_nan=False) + "\n", encoding="utf-8")

    inject_script = THIS_DIR / "motion_inject_blender.py"
    cmd = [
        str(blender),
        "--factory-startup",
        "--disable-autoexec",
    ]
    eff_backend = gpu_backend.lower()
    if eff_engine in ("EEVEE", "BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
        if eff_backend == "vulkan" or (eff_backend == "auto" and os.name == "nt"):
            cmd.extend(["--gpu-backend", "vulkan"])
        elif eff_backend == "opengl":
            cmd.extend(["--gpu-backend", "opengl"])
    cmd.extend(
        [
            "-b",
            "--threads",
            str(int(threads)),
            "--python-exit-code",
            "1",
            str(blend_path),
            "-P",
            str(inject_script),
            "--",
            str(job_path),
        ]
    )

    optics_runner: _StreamedOpticsRunner | None = None
    if use_optics:
        optics_runner = _StreamedOpticsRunner(
            graded_dir=out_root / "frames",
            out_dir=out_root,
            optics_ref=Path(optics_ref).resolve() if optics_ref else None,
            optics_grade=Path(optics_grade).resolve() if optics_grade else None,
            optics_dir=Path(optics_dir).resolve() if optics_dir else None,
            ocio_config=Path(ocio_config).resolve() if ocio_config else None,
            ev_override=optics_ev,
            look_override=optics_look,
            base_seed=seed,
        )

    log_lines: list[str] = []
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    assert proc.stdout is not None
    try:
        for raw_line in proc.stdout:
            line = raw_line.rstrip("\r\n")
            log_lines.append(line)
            if optics_runner is not None:
                if line.startswith(_VIEW_LOG_PREFIX):
                    try:
                        optics_runner.set_view_settings(json.loads(line[len(_VIEW_LOG_PREFIX) :]))
                    except json.JSONDecodeError:
                        pass
                else:
                    m = _FRAME_LOG_RE.match(line)
                    if m:
                        fr_idx = int(m.group(1))
                        fr_path = raw_dir / m.group(3)
                        if fr_path.is_file():
                            optics_runner.submit_frame(fr_idx, fr_path)
    finally:
        proc.stdout.close()
        rc = proc.wait()

    log_path = out_root / "blender_render.log"
    log_path.write_text("\n".join(log_lines) + "\n", encoding="utf-8")
    if rc != 0 or not manifest_path.is_file():
        if optics_runner is not None:
            optics_runner._pool.shutdown(wait=False)
        tail = "\n".join(log_lines[-25:])
        raise RuntimeError(f"Blender render failed (exit {rc}). Log: {log_path}\n{tail}")

    # Verify source .blend immutability immediately.
    sha_after = sha256_file(blend_path)
    if sha_after != sha_before:
        raise RuntimeError(f"CRITICAL: Source .blend SHA-256 changed! before={sha_before} after={sha_after}")

    shadow_buffer_warnings = sum(1 for ln in log_lines if "shadow buffer full" in ln.lower())
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    raw_frame_paths = [Path(p) for p in manifest["frame_paths"]]

    # Finalize streamed/overlapped Lever 4 optics (or pass through direct PNGs).
    optics_info: dict[str, Any] = {"enabled": False}
    if optics_runner is not None:
        final_dir = out_root / "frames"
        final_frames, optics_info = optics_runner.finalize(
            raw_frame_paths,
            scene_view_settings=manifest["render"].get("original_view_settings", {}),
        )
    else:
        final_dir = raw_dir
        final_frames = raw_frame_paths

    # Optional gentle optical-flow temporal denoise (primarily for low-sample Cycles sequences).
    if temporal_denoise > 0.0 and len(final_frames) >= 3:
        td_dir = out_root / "frames_tdenoise"
        final_frames = motion_audit.apply_temporal_denoise(final_frames, td_dir, strength=float(temporal_denoise))
        final_dir = td_dir

    # Single-frame --fast-still output shortcut.
    fast_still_path: Path | None = None
    if fast_still and final_frames:
        fast_still_path = out_root / "fast_still.png"
        shutil.copy2(final_frames[0], fast_still_path)

    # Optional H.264 MP4 encode + ffprobe verification.
    video_info: dict[str, Any] | None = None
    if encode_mp4 and len(final_frames) >= 2:
        mp4_path = out_root / mp4_name
        motion_audit.encode_mp4(final_dir, mp4_path, fps=fps, crf=eff_crf, preset=ffmpeg_preset)
        video_info = motion_audit.probe_mp4(
            mp4_path,
            expected_frames=frames,
            expected_fps=fps,
            expected_size=(res_x, res_y),
        )
        video_info["path"] = str(mp4_path)

    # Temporal stability & boil audit + 4-frame contact strip (when >= 2 frames).
    if len(final_frames) >= 2:
        strip_path = out_root / "motion_strip.png"
        temporal_audit = motion_audit.audit_sequence(
            final_frames,
            strip_path,
            fps=fps,
            extra_metadata={
                "max_screen_edge_shift_pct": manifest["camera"].get("max_screen_edge_shift_pct", 0.0),
                "source_sha256_unchanged": sha_before == sha_after,
            },
        )
    else:
        temporal_audit = {
            "frame_count": len(final_frames),
            "dimensions": [int(res_x), int(res_y)],
            "fps": float(fps),
            "fast_still": str(fast_still_path) if fast_still_path else None,
            "max_luma_jump": 0.0,
            "mean_frame_mad": 0.0,
            "optical_flow": {"mean_mag_px_per_frame": 0.0, "max_mag_px_per_frame": 0.0, "smoothness_ratio": 0.0},
            "stability_checks": {"fast_still_ok": bool(final_frames and final_frames[0].is_file())},
        }

    # Clean temporary job file.
    if job_path.is_file():
        job_path.unlink()

    anchored_list = manifest.get("anchored_cables", [])
    max_cable_slip_mm = max(
        (max(c.get("max_end_a_slip_mm", 0.0), c.get("max_end_b_slip_mm", 0.0)) for c in anchored_list),
        default=0.0,
    )

    audit_report = {
        "schema": "motion_audit.v2",
        "preset": preset,
        "fast_still": bool(fast_still),
        "source_blend": {
            "path": str(blend_path),
            "sha256_before": sha_before,
            "sha256_after": sha_after,
            "unchanged": sha_before == sha_after,
        },
        "motion_curve_json": str(used_motion_json) if used_motion_json else None,
        "render": {
            **manifest["render"],
            "shadow_buffer_warnings": int(shadow_buffer_warnings),
            "temporal_denoise": float(temporal_denoise),
        },
        "camera": manifest["camera"],
        "anchored_cables": anchored_list,
        "max_cable_endpoint_slip_mm": round(float(max_cable_slip_mm), 5),
        "sway_objects": manifest["sway_objects"],
        "puddle_materials": manifest["puddle_materials"],
        "cloth_objects": manifest["cloth_objects"],
        "staged_blend": manifest.get("staged_blend"),
        "optics": optics_info,
        "video": video_info,
        "temporal": temporal_audit,
        "timing": {
            "blender_render_s": manifest["total_render_s"],
            "optics_wall_tail_s": optics_info.get("wall_tail_s", 0.0),
            "total_pipeline_s": round(time.perf_counter() - t_total, 4),
        },
    }
    audit_path = out_root / "motion_audit.json"
    audit_path.write_text(json.dumps(audit_report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return audit_report


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Living-World Physics + Zero-Boil Temporal-Locked Shot Pipeline for ANY .blend."
    )
    p.add_argument("--blend", type=Path, required=True, help="Source .blend file (never modified)")
    p.add_argument("--out", type=Path, required=True, help="Output directory for frames, MP4, strip, and audit JSON")
    p.add_argument(
        "--preset",
        choices=sorted(PRESETS.keys()),
        default="check",
        help="Speed/quality preset: 'check' (EEVEE Next 960x540 16spp inner loop) or 'final' (EEVEE Next 1280x720 48spp)",
    )
    p.add_argument(
        "--fast-still",
        action="store_true",
        help="Render a single quick check frame (<out>/fast_still.png) for framing/cable/lighting sanity",
    )
    p.add_argument("--frames", type=int, default=48, help="Number of frames to render (default: 48)")
    p.add_argument("--fps", type=float, default=24.0, help="Shot frame rate (default: 24)")
    p.add_argument("--res", default=None, help="Render resolution WxH (overrides preset; e.g. 960x540 or 1280x720)")
    p.add_argument("--samples", type=int, default=None, help="EEVEE/Cycles render samples (overrides preset)")
    p.add_argument("--device", choices=["OPTIX", "CUDA", "CPU"], default="CPU", help="Cycles render device (default: CPU)")
    p.add_argument("--engine", choices=["CYCLES", "EEVEE"], default=None, help="Render engine (overrides preset)")
    p.add_argument(
        "--gpu-backend",
        choices=["auto", "vulkan", "opengl"],
        default="auto",
        help="Blender 5.3 GPU backend for EEVEE Next (default: auto -> vulkan on Windows)",
    )
    p.add_argument(
        "--camera",
        default="CAM_Hero",
        help="Camera object name (default: CAM_Hero; pass '' to use active scene camera)",
    )
    p.add_argument("--motion-json", type=Path, help="motion_curve.json from video_motion_extract.py")
    p.add_argument(
        "--motion-preset",
        choices=sorted(video_motion_extract.SYNTH_PRESETS.keys()),
        default="handheld_breathing",
        help="Fallback handheld synthesis preset if --motion-json is omitted (default: handheld_breathing)",
    )
    p.add_argument(
        "--motion-cutoff-hz",
        type=float,
        default=None,
        help="Low-pass smoothing cutoff Hz for silky camera breathing (default: 0.42 Hz for breathing presets)",
    )
    p.add_argument(
        "--handheld-scale",
        type=float,
        default=0.35,
        help="Scale factor for additive handheld motion (0 disables; default: 0.35)",
    )
    p.add_argument(
        "--max-edge-shift-pct",
        type=float,
        default=4.0,
        help="Safety clamp on max screen-edge framing shift %% (0 disables; default: 4.0)",
    )
    p.add_argument(
        "--anchored-cables",
        default="",
        help="Comma-separated double-ended hanging cable/rope names/globs (0.0 mm pinned ends + 4*t*(1-t) belly sway)",
    )
    p.add_argument(
        "--no-auto-detect-cables",
        action="store_true",
        help="Disable automatic routing of double-ended catenary cables from --sway-objects to pinned-ends deformation",
    )
    p.add_argument("--sway-objects", default="", help="Comma-separated single-pivot hanging object names/globs")
    p.add_argument("--cloth-objects", default="", help="Comma-separated mesh names/globs for Cloth wind pre-roll")
    p.add_argument("--cloth-pre-roll", type=int, default=24, help="Cloth physics pre-roll frames (default: 24)")
    p.add_argument("--wind-strength", type=float, default=1.0, help="Wind amplitude multiplier (default: 1.0)")
    p.add_argument(
        "--puddle-materials",
        default="",
        help="Comma-separated ground material names/globs for roughness<0.25 puddle micro-ripples",
    )
    p.add_argument(
        "--ripple-strength",
        type=float,
        default=None,
        help="Override puddle ripple bump strength (default: subtle auto ~0.025-0.045 scaled by wind)",
    )
    p.add_argument("--optics-ref", type=Path, help="Reference image for temporal-locked Lever 4 optics calibration")
    p.add_argument("--optics-grade", type=Path, help="Existing Lever 4 locked_grade.json to reuse without refitting")
    p.add_argument("--optics-dir", type=Path, help="Optional directory containing Lever 4 camera_optics.py")
    p.add_argument("--optics-ev", type=float, help="Override Lever 4 exposure EV (default: scene exposure)")
    p.add_argument("--optics-look", type=str, help="Override Lever 4 AgX look (default: scene look)")
    p.add_argument("--ocio-config", type=Path, help="Optional Blender config.ocio path for Lever 4")
    p.add_argument("--shutter", type=float, default=0.5, help="Motion blur shutter (0.5 = 180 deg; 0 disables)")
    p.add_argument(
        "--animated-seed",
        action="store_true",
        help="Enable Cycles animated per-frame sampling seed (default: off to prevent spatial denoiser boiling)",
    )
    p.add_argument(
        "--temporal-denoise",
        type=float,
        default=0.0,
        help="Optional optical-flow temporal blend strength 0.0..0.35 (for noisy Cycles clips; default: 0.0)",
    )
    p.add_argument("--seed", type=int, default=35, help="Base seed for grain (seed + frame) and motion (default: 35)")
    p.add_argument("--threads", type=int, default=4, help="Blender CPU threads (default: 4)")
    p.add_argument("--encode-mp4", action="store_true", help="Encode H.264 yuv420p MP4 and run ffprobe verification")
    p.add_argument("--crf", type=int, default=None, help="H.264 CRF quality (overrides preset; default 20 check / 16 final)")
    p.add_argument("--mp4-name", default="shot.mp4", help="Output MP4 filename inside --out (default: shot.mp4)")
    p.add_argument(
        "--save-blend",
        nargs="?",
        const="__AUTO__",
        default=None,
        help="Save staged animated .blend (defaults to <out>/staged_motion.blend; never alters source)",
    )
    p.add_argument("--blender", type=Path, help="Explicit path to Blender executable")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    save_blend_arg: Path | bool | None = None
    if args.save_blend == "__AUTO__":
        save_blend_arg = True
    elif args.save_blend is not None:
        save_blend_arg = Path(args.save_blend)

    report = run_motion_shot(
        blend=args.blend,
        out_dir=args.out,
        preset=args.preset,
        fast_still=args.fast_still,
        frames=args.frames,
        fps=args.fps,
        res=args.res,
        samples=args.samples,
        device=args.device,
        engine=args.engine,
        gpu_backend=args.gpu_backend,
        camera=args.camera or None,
        motion_json=args.motion_json,
        motion_preset=args.motion_preset,
        motion_cutoff_hz=args.motion_cutoff_hz,
        handheld_scale=args.handheld_scale,
        max_edge_shift_pct=args.max_edge_shift_pct,
        anchored_cables=parse_csv_names(args.anchored_cables),
        auto_detect_cables=not args.no_auto_detect_cables,
        sway_objects=parse_csv_names(args.sway_objects),
        cloth_objects=parse_csv_names(args.cloth_objects),
        cloth_pre_roll=args.cloth_pre_roll,
        wind_strength=args.wind_strength,
        puddle_materials=parse_csv_names(args.puddle_materials),
        ripple_strength=args.ripple_strength,
        optics_ref=args.optics_ref,
        optics_grade=args.optics_grade,
        optics_dir=args.optics_dir,
        optics_ev=args.optics_ev,
        optics_look=args.optics_look,
        ocio_config=args.ocio_config,
        shutter=args.shutter,
        animated_seed=args.animated_seed,
        temporal_denoise=args.temporal_denoise,
        seed=args.seed,
        threads=args.threads,
        encode_mp4=args.encode_mp4,
        crf=args.crf,
        mp4_name=args.mp4_name,
        save_blend=save_blend_arg,
        blender_exe=args.blender,
    )

    temp = report["temporal"]
    ren = report["render"]
    boil = (temp.get("temporal_boil") or {}).get("mean_compensated_mad", 0.0)
    print(
        f"motion_shot v2 complete -> {args.out}\n"
        f"  Preset: {report['preset']} | Engine: {ren['engine']} ({ren['samples']} spp, {ren['resolution'][0]}x{ren['resolution'][1]}) | "
        f"Time: {report['timing']['total_pipeline_s']:.1f}s (render={report['timing']['blender_render_s']:.1f}s) | "
        f"ShadowWarn: {ren['shadow_buffer_warnings']}\n"
        f"  Frames: {temp['frame_count']} @ {temp['fps']:g} fps | "
        f"max_luma_jump={temp['max_luma_jump']:.5f} | mean_mad={temp['mean_frame_mad']:.5f} | boil={boil:.5f} | "
        f"flow={temp['optical_flow']['mean_mag_px_per_frame']:.2f} px/f (max={temp['optical_flow'].get('max_mag_px_per_frame', 0.0):.2f}, "
        f"smooth={temp['optical_flow'].get('smoothness_ratio', 0.0):.2f})\n"
        f"  Framing: max_edge_shift={report['camera'].get('max_screen_edge_shift_pct', 0.0):.3f}% | "
        f"AnchoredCables: {len(report['anchored_cables'])} (max_slip={report['max_cable_endpoint_slip_mm']:.5f} mm) | "
        f"source_sha256_unchanged={report['source_blend']['unchanged']}"
    )
    if report.get("video"):
        v = report["video"]
        print(f"  MP4: {v['path']} ({v['width']}x{v['height']}, {v['nb_frames']} frames @ {v['fps']} fps, {v['pix_fmt']})")
    if report["optics"].get("enabled"):
        o = report["optics"]
        print(
            f"  Optics: grade_locked={o['grade_locked_all_frames']} | tail={o.get('wall_tail_s', 0.0):.2f}s | "
            f"max_interframe_grain_corr={o['max_interframe_grain_corr']:.5f} | "
            f"max_rgb_grain_corr={o['max_rgb_grain_corr']:.5f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
