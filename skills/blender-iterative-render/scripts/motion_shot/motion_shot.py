"""Signal 8: Living-World Physics + Temporal-Locked Cinematic Shot Pipeline for ANY .blend.

Turns a static photoreal Blender scene into a temporally stable, physically alive
animated shot with:
  - Additive handheld camera dynamics from real video (video_motion_extract.py) or 1/f^2 synth
  - Physics-driven damped pendulum sway around top pivot points (--sway-objects)
  - Optional Blender Cloth wind pre-roll (--cloth-objects)
  - Roughness-gated (< 0.25) animated wet-puddle micro-ripples (--puddle-materials)
  - Physical 180-degree shutter motion blur (--shutter 0.5)
  - Temporal-locked Lever 4 optics (fit once on Frame 1, locked grade + per-frame grain seeds)
  - H.264 yuv420p MP4 encoding + ffprobe verification + temporal stability audit + 4-frame strip

Never modifies <in.blend> (verifies SHA-256 unchanged before and after).
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import replace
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

    # Ensure OpenEXR decoding is enabled before camera_optics imports cv2.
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


def _apply_temporal_locked_optics(
    raw_frames: list[Path],
    graded_dir: Path,
    *,
    optics_ref: Path | None,
    optics_grade: Path | None,
    optics_dir: Path | None,
    ocio_config: Path | None,
    ev_override: float | None,
    look_override: str | None,
    scene_view_settings: dict[str, Any],
    base_seed: int,
    out_dir: Path,
) -> tuple[list[Path], dict[str, Any]]:
    """Fit Lever 4 optics ONCE on Frame 1 (or load --optics-grade), then apply locked grade + per-frame grain."""
    camera_optics, Film, Calibration = _import_camera_optics(optics_dir)
    cv2.setNumThreads(2)
    graded_dir.mkdir(parents=True, exist_ok=True)

    # Match scene's AgX exposure/look automatically unless explicitly overridden.
    orig_vt = str(scene_view_settings.get("view_transform", ""))
    orig_look = str(scene_view_settings.get("look", ""))
    orig_ev = float(scene_view_settings.get("exposure", Film.ev))

    film_ev = float(ev_override) if ev_override is not None else (orig_ev if orig_vt == "AgX" else Film.ev)
    film_look = (
        str(look_override)
        if look_override is not None
        else (orig_look if (orig_vt == "AgX" and orig_look) else Film.look)
    )
    film = Film(ev=film_ev, look=film_look)

    locked_cal = None
    if optics_grade is not None:
        saved = json.loads(Path(optics_grade).read_text(encoding="utf-8"))
        locked_cal = Calibration(**saved["calibration"])
        if "film" in saved and ev_override is None and look_override is None:
            film = Film(**saved["film"])

    ref_rgb = camera_optics.read_rgb(optics_ref) if (optics_ref is not None and locked_cal is None) else None
    locked_grade_path = out_dir / "locked_grade.json"

    graded_paths: list[Path] = []
    seeds_used: list[int] = []
    rgb_grain_corrs: list[float] = []
    interframe_grain_corrs: list[float] = []
    prev_grain_vec: np.ndarray | None = None
    cal_snapshot: dict[str, Any] | None = None
    t0 = time.perf_counter()

    for idx, raw_path in enumerate(raw_frames, start=1):
        frame_seed = int(base_seed + idx)
        seeds_used.append(frame_seed)
        rgb = camera_optics.read_rgb(raw_path)
        display_input = raw_path.suffix.lower() == ".png"

        if idx == 1 and locked_cal is None:
            res = camera_optics.finish(
                rgb,
                reference=ref_rgb,
                display_input=display_input,
                film=film,
                seed=frame_seed,
                calibration=None,
                config=ocio_config,
            )
            locked_cal = res.calibration
            cal_snapshot = locked_cal.parameters()
            locked_grade_path.write_text(json.dumps(res.metrics, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        else:
            res = camera_optics.finish(
                rgb,
                reference=None,
                display_input=display_input,
                film=film,
                seed=frame_seed,
                calibration=locked_cal,
                config=ocio_config,
            )
            if idx == 1:
                cal_snapshot = locked_cal.parameters()
                locked_grade_path.write_text(
                    json.dumps(res.metrics, indent=2, allow_nan=False) + "\n", encoding="utf-8"
                )
            elif res.calibration != locked_cal:
                raise RuntimeError(f"Calibration drifted on frame {idx}!")

        out_png = graded_dir / f"frame_{idx:04d}.png"
        camera_optics.write_png(out_png, res.image)
        graded_paths.append(out_png)
        rgb_grain_corrs.append(float(res.metrics["grain"]["max_abs_corr"]))

        # Measure exact inter-frame grain field decorrelation for this frame's seed on a uniform midtone probe.
        probe_h, probe_w = min(256, rgb.shape[0]), min(256, rgb.shape[1])
        mid = np.full((probe_h, probe_w, 3), 0.35, dtype=np.float32)
        g_out, _ = camera_optics.grain(mid, film, frame_seed)
        g_vec = (g_out - mid).ravel()
        g_vec = g_vec - float(g_vec.mean())
        if prev_grain_vec is not None:
            denom = float(np.linalg.norm(prev_grain_vec) * np.linalg.norm(g_vec))
            corr = float(np.dot(prev_grain_vec, g_vec) / denom) if denom > 1e-12 else 0.0
            interframe_grain_corrs.append(abs(corr))
        prev_grain_vec = g_vec

    optics_info = {
        "enabled": True,
        "locked_grade_json": str(locked_grade_path),
        "reference": str(optics_ref) if optics_ref else None,
        "loaded_grade": str(optics_grade) if optics_grade else None,
        "grade_locked_all_frames": True,
        "calibration": cal_snapshot,
        "film": {"ev": film.ev, "look": film.look, "grain_dn": film.grain_dn},
        "seeds": seeds_used,
        "unique_seeds": len(set(seeds_used)) == len(seeds_used),
        "max_rgb_grain_corr": round(max(rgb_grain_corrs) if rgb_grain_corrs else 0.0, 5),
        "max_interframe_grain_corr": round(max(interframe_grain_corrs) if interframe_grain_corrs else 0.0, 5),
        "interframe_grain_corrs": [round(x, 5) for x in interframe_grain_corrs],
        "processing_s": round(time.perf_counter() - t0, 4),
    }
    return graded_paths, optics_info


def run_motion_shot(
    *,
    blend: Path,
    out_dir: Path,
    frames: int = 48,
    fps: float = 24.0,
    res: str = "1280x720",
    samples: int = 24,
    device: str = "CPU",
    engine: str = "CYCLES",
    camera: str | None = "CAM_Hero",
    motion_json: Path | None = None,
    motion_preset: str = "handheld_breathing",
    handheld_scale: float = 0.35,
    max_edge_shift_pct: float = 4.0,
    sway_objects: list[str] | None = None,
    cloth_objects: list[str] | None = None,
    cloth_pre_roll: int = 24,
    wind_strength: float = 1.0,
    puddle_materials: list[str] | None = None,
    optics_ref: Path | None = None,
    optics_grade: Path | None = None,
    optics_dir: Path | None = None,
    optics_ev: float | None = None,
    optics_look: str | None = None,
    ocio_config: Path | None = None,
    shutter: float = 0.5,
    seed: int = 35,
    threads: int = 4,
    encode_mp4: bool = False,
    crf: int = 16,
    mp4_name: str = "shot.mp4",
    save_blend: Path | bool | None = None,
    blender_exe: Path | None = None,
) -> dict[str, Any]:
    """Execute the complete Signal 8 living-world motion shot pipeline."""
    t_total = time.perf_counter()
    blend_path = Path(blend).resolve()
    if not blend_path.is_file():
        raise FileNotFoundError(f"Source .blend not found: {blend_path}")

    res_x, res_y = parse_resolution(res)
    out_root = Path(out_dir).resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    blender = find_blender(blender_exe)

    # Lock source .blend SHA-256 before touching anything.
    sha_before = sha256_file(blend_path)

    # Prepare motion curve JSON (load user's curve or synthesize default handheld breathing).
    used_motion_json: Path | None = None
    if motion_json is not None:
        used_motion_json = Path(motion_json).resolve()
        if not used_motion_json.is_file():
            raise FileNotFoundError(f"Motion JSON not found: {used_motion_json}")
    elif handheld_scale > 0.0:
        synth_payload = video_motion_extract.synthesize_motion(
            preset=motion_preset,
            frames=max(frames + 4, 24),
            fps=fps,
            seed=seed,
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
        "frames": int(frames),
        "fps": float(fps),
        "res_x": res_x,
        "res_y": res_y,
        "samples": int(samples),
        "device": str(device).upper(),
        "engine": str(engine).upper(),
        "camera": camera,
        "motion_json": str(used_motion_json) if used_motion_json else None,
        "handheld_scale": float(handheld_scale),
        "max_edge_shift_pct": float(max_edge_shift_pct),
        "sway_objects": list(sway_objects or []),
        "cloth_objects": list(cloth_objects or []),
        "cloth_pre_roll": int(cloth_pre_roll),
        "wind_strength": float(wind_strength),
        "puddle_materials": list(puddle_materials or []),
        "shutter": float(shutter),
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
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    log_path = out_root / "blender_render.log"
    log_path.write_text(proc.stdout + ("\n--- STDERR ---\n" + proc.stderr if proc.stderr else ""), encoding="utf-8")
    if proc.returncode != 0 or not manifest_path.is_file():
        tail = "\n".join((proc.stderr or proc.stdout).splitlines()[-25:])
        raise RuntimeError(f"Blender render failed (exit {proc.returncode}). Log: {log_path}\n{tail}")

    # Verify source .blend immutability immediately.
    sha_after = sha256_file(blend_path)
    if sha_after != sha_before:
        raise RuntimeError(f"CRITICAL: Source .blend SHA-256 changed! before={sha_before} after={sha_after}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    raw_frame_paths = [Path(p) for p in manifest["frame_paths"]]

    # Temporal-locked Lever 4 optics (or pass through direct PNGs).
    optics_info: dict[str, Any] = {"enabled": False}
    if use_optics:
        final_dir = out_root / "frames"
        final_frames, optics_info = _apply_temporal_locked_optics(
            raw_frame_paths,
            final_dir,
            optics_ref=Path(optics_ref).resolve() if optics_ref else None,
            optics_grade=Path(optics_grade).resolve() if optics_grade else None,
            optics_dir=Path(optics_dir).resolve() if optics_dir else None,
            ocio_config=Path(ocio_config).resolve() if ocio_config else None,
            ev_override=optics_ev,
            look_override=optics_look,
            scene_view_settings=manifest["render"].get("original_view_settings", {}),
            base_seed=seed,
            out_dir=out_root,
        )
    else:
        final_dir = raw_dir
        final_frames = raw_frame_paths

    # Optional H.264 MP4 encode + ffprobe verification.
    video_info: dict[str, Any] | None = None
    if encode_mp4:
        mp4_path = out_root / mp4_name
        motion_audit.encode_mp4(final_dir, mp4_path, fps=fps, crf=crf)
        video_info = motion_audit.probe_mp4(
            mp4_path,
            expected_frames=frames,
            expected_fps=fps,
            expected_size=(res_x, res_y),
        )
        video_info["path"] = str(mp4_path)

    # Temporal stability audit + 4-frame contact strip.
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

    # Clean temporary job file.
    if job_path.is_file():
        job_path.unlink()

    audit_report = {
        "schema": "motion_audit.v1",
        "source_blend": {
            "path": str(blend_path),
            "sha256_before": sha_before,
            "sha256_after": sha_after,
            "unchanged": sha_before == sha_after,
        },
        "motion_curve_json": str(used_motion_json) if used_motion_json else None,
        "render": manifest["render"],
        "camera": manifest["camera"],
        "sway_objects": manifest["sway_objects"],
        "puddle_materials": manifest["puddle_materials"],
        "cloth_objects": manifest["cloth_objects"],
        "staged_blend": manifest.get("staged_blend"),
        "optics": optics_info,
        "video": video_info,
        "temporal": temporal_audit,
        "timing": {
            "blender_render_s": manifest["total_render_s"],
            "total_pipeline_s": round(time.perf_counter() - t_total, 4),
        },
    }
    audit_path = out_root / "motion_audit.json"
    audit_path.write_text(json.dumps(audit_report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return audit_report


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Living-World Physics + Temporal-Locked Shot Pipeline for ANY .blend.")
    p.add_argument("--blend", type=Path, required=True, help="Source .blend file (never modified)")
    p.add_argument("--out", type=Path, required=True, help="Output directory for frames, MP4, strip, and audit JSON")
    p.add_argument("--frames", type=int, default=48, help="Number of frames to render (default: 48)")
    p.add_argument("--fps", type=float, default=24.0, help="Shot frame rate (default: 24)")
    p.add_argument("--res", default="1280x720", help="Render resolution WxH (default: 1280x720)")
    p.add_argument("--samples", type=int, default=24, help="Cycles/EEVEE render samples (default: 24)")
    p.add_argument("--device", choices=["OPTIX", "CUDA", "CPU"], default="CPU", help="Render device (default: CPU)")
    p.add_argument("--engine", choices=["CYCLES", "EEVEE"], default="CYCLES", help="Render engine (default: CYCLES)")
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
    p.add_argument("--sway-objects", default="", help="Comma-separated hanging object names/globs for pendulum sway")
    p.add_argument("--cloth-objects", default="", help="Comma-separated mesh names/globs for Cloth wind pre-roll")
    p.add_argument("--cloth-pre-roll", type=int, default=24, help="Cloth physics pre-roll frames (default: 24)")
    p.add_argument("--wind-strength", type=float, default=1.0, help="Wind amplitude multiplier (default: 1.0)")
    p.add_argument(
        "--puddle-materials",
        default="",
        help="Comma-separated ground material names/globs for roughness<0.25 puddle ripples",
    )
    p.add_argument("--optics-ref", type=Path, help="Reference image for temporal-locked Lever 4 optics calibration")
    p.add_argument("--optics-grade", type=Path, help="Existing Lever 4 locked_grade.json to reuse without refitting")
    p.add_argument("--optics-dir", type=Path, help="Optional directory containing Lever 4 camera_optics.py")
    p.add_argument("--optics-ev", type=float, help="Override Lever 4 exposure EV (default: scene exposure)")
    p.add_argument("--optics-look", type=str, help="Override Lever 4 AgX look (default: scene look)")
    p.add_argument("--ocio-config", type=Path, help="Optional Blender config.ocio path for Lever 4")
    p.add_argument("--shutter", type=float, default=0.5, help="Motion blur shutter (0.5 = 180 deg; 0 disables)")
    p.add_argument("--seed", type=int, default=35, help="Base seed for grain (seed + frame) and motion (default: 35)")
    p.add_argument("--threads", type=int, default=4, help="Blender CPU threads (default: 4)")
    p.add_argument("--encode-mp4", action="store_true", help="Encode H.264 yuv420p MP4 and run ffprobe verification")
    p.add_argument("--crf", type=int, default=16, help="H.264 CRF quality (default: 16)")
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
        frames=args.frames,
        fps=args.fps,
        res=args.res,
        samples=args.samples,
        device=args.device,
        engine=args.engine,
        camera=args.camera or None,
        motion_json=args.motion_json,
        motion_preset=args.motion_preset,
        handheld_scale=args.handheld_scale,
        max_edge_shift_pct=args.max_edge_shift_pct,
        sway_objects=parse_csv_names(args.sway_objects),
        cloth_objects=parse_csv_names(args.cloth_objects),
        cloth_pre_roll=args.cloth_pre_roll,
        wind_strength=args.wind_strength,
        puddle_materials=parse_csv_names(args.puddle_materials),
        optics_ref=args.optics_ref,
        optics_grade=args.optics_grade,
        optics_dir=args.optics_dir,
        optics_ev=args.optics_ev,
        optics_look=args.optics_look,
        ocio_config=args.ocio_config,
        shutter=args.shutter,
        seed=args.seed,
        threads=args.threads,
        encode_mp4=args.encode_mp4,
        crf=args.crf,
        mp4_name=args.mp4_name,
        save_blend=save_blend_arg,
        blender_exe=args.blender,
    )

    temp = report["temporal"]
    print(
        f"motion_shot complete -> {args.out}\n"
        f"  Frames: {temp['frame_count']} @ {temp['fps']:g} fps ({temp['dimensions'][0]}x{temp['dimensions'][1]})\n"
        f"  Temporal: max_luma_jump={temp['max_luma_jump']:.5f} | mean_mad={temp['mean_frame_mad']:.5f} | "
        f"flow={temp['optical_flow']['mean_mag_px_per_frame']:.2f} px/f\n"
        f"  Framing: max_edge_shift={report['camera'].get('max_screen_edge_shift_pct', 0.0):.3f}% | "
        f"source_sha256_unchanged={report['source_blend']['unchanged']}"
    )
    if report.get("video"):
        v = report["video"]
        print(f"  MP4: {v['path']} ({v['width']}x{v['height']}, {v['nb_frames']} frames @ {v['fps']} fps, {v['pix_fmt']})")
    if report["optics"].get("enabled"):
        o = report["optics"]
        print(
            f"  Optics: grade_locked={o['grade_locked_all_frames']} | "
            f"max_interframe_grain_corr={o['max_interframe_grain_corr']:.5f} | "
            f"max_rgb_grain_corr={o['max_rgb_grain_corr']:.5f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
