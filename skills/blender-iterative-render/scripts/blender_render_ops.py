#!/usr/bin/env python3
"""Render, style-preview, progressive clip, playblast-audit, and choice-sheet operations.

Extracted from blender_preview.py to keep the CLI entrypoint lean and modular.
All functions accept `bp` (the blender_preview module) for shared host/config/manifest helpers.
"""

from __future__ import annotations

import argparse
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

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import blender_audit
import blender_review_html


# ---------------------------------------------------------------------------
# Subcommand: still
# ---------------------------------------------------------------------------
def cmd_still(bp: Any, args: argparse.Namespace) -> int:
    rc = bp._relaunch_if_outside_blender(args, "still")
    if rc is not None:
        return rc
    bpy_mod = bp._require_bpy()
    frames = bp._parse_frames(args.frames)
    out_dir = Path(args.out).resolve() if args.out else bp._default_preview_current(bpy_mod)
    before_dir = bp._prepare_output_dir(out_dir, args.save_before, bool(getattr(args, "clean_out", False)))
    settings = bp._configure_render(bpy_mod, args)
    fp = Path(bpy_mod.data.filepath) if bpy_mod.data.filepath else None
    bmeta_start = bp._blend_provenance_meta(fp)
    rendered = bp._render_frames(
        bpy_mod, frames, out_dir,
        emit_events=(not bool(getattr(args, "json_out", False))),
        blend_path=fp, settings=settings, blend_meta=bmeta_start,
    )
    manifest_p = out_dir / ".render-manifest.json"
    receipt = {
        "mode": "still",
        "out_dir": str(out_dir),
        "before_dir": str(before_dir) if before_dir else None,
        "frames": frames,
        "rendered_files": rendered,
        "manifest": str(manifest_p) if manifest_p.is_file() else None,
        "settings": settings,
    }
    bp._emit_result(receipt, out_path=args.receipt, json_full=bool(getattr(args, "json_out", False)))
    return 0


# ---------------------------------------------------------------------------
# Style overrides & fast photometry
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
    saved: list[tuple[Any, bool]] = []
    if anim_data is None:
        return saved
    for fc in blender_audit._iter_action_fcurves(getattr(anim_data, "action", None), getattr(anim_data, "action_slot", None)):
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
    scene = bpy_mod.context.scene
    tl = target.lower()
    if tl == "exposure":
        muted = _mute_matching_anim(scene.animation_data, ("view_settings.exposure",))
        old = float(scene.view_settings.exposure)
        val = float(raw_val)
        scene.view_settings.exposure = val
        return (lambda: (setattr(scene.view_settings, "exposure", old), _restore_muted_anim(muted))), f"exposure={val:+.2f}"
    if tl == "gamma":
        muted = _mute_matching_anim(scene.animation_data, ("view_settings.gamma",))
        old = float(scene.view_settings.gamma)
        val = float(raw_val)
        scene.view_settings.gamma = val
        return (lambda: (setattr(scene.view_settings, "gamma", old), _restore_muted_anim(muted))), f"gamma={val:.2f}"
    if tl == "look":
        old = scene.view_settings.look
        scene.view_settings.look = raw_val
        return (lambda: setattr(scene.view_settings, "look", old)), f"look={raw_val}"
    if tl in ("cam.fstop", "camera.fstop", "dof.fstop"):
        cam = scene.camera
        if cam is None or cam.data is None:
            raise RuntimeError("No active camera for cam.fstop sweep")
        muted = _mute_matching_anim(cam.data.animation_data, ("dof.aperture_fstop", "dof.use_dof"))
        old_use, old_fstop = bool(cam.data.dof.use_dof), float(cam.data.dof.aperture_fstop)
        val = float(raw_val)
        cam.data.dof.use_dof = True
        cam.data.dof.aperture_fstop = val
        return (lambda: (setattr(cam.data.dof, "use_dof", old_use), setattr(cam.data.dof, "aperture_fstop", old_fstop), _restore_muted_anim(muted))), f"f/{val:.2g}"
    if target.startswith("light:"):
        rest = target[len("light:"):]
        lname, attr = rest.rsplit(".", 1)
        lights = [o.data for o in scene.objects if o.type == "LIGHT" and o.data is not None and (lname == "*" or o.name == lname or o.data.name == lname)]
        if not lights:
            raise KeyError(f"No matching light found for {lname!r}")
        val = float(raw_val)
        if attr in ("energy", "energy_scale"):
            muted = [m for lt in lights for m in _mute_matching_anim(lt.animation_data, ("energy",))]
            saved = [(lt, float(lt.energy)) for lt in lights]
            for lt, orig_e in saved:
                lt.energy = val if attr == "energy" else orig_e * val
            return (lambda: ([setattr(lt, "energy", v) for lt, v in saved], _restore_muted_anim(muted))), (f"{lname}.energy={val:g}" if attr == "energy" else f"light_x{val:.2f}")
        if attr == "temp_tint":
            muted = [m for lt in lights for m in _mute_matching_anim(lt.animation_data, ("color",))]
            saved = [(lt, tuple(lt.color)) for lt in lights]
            for lt, orig_c in saved:
                lt.color = (max(0.0, min(2.0, orig_c[0] * (1.0 + val))), max(0.0, min(2.0, orig_c[1])), max(0.0, min(2.0, orig_c[2] * (1.0 - val))))
            return (lambda: ([setattr(lt, "color", c) for lt, c in saved], _restore_muted_anim(muted))), f"temp={val:+.2f}"
        raise ValueError(f"Unsupported light sweep attr {attr!r}")
    if target.startswith("mat:"):
        rest = target[len("mat:"):]
        mat_part, sock_name = rest.rsplit(".", 1)
        mat_name, node_filter = mat_part.split(":", 1) if ":" in mat_part else (mat_part, None)
        mats = [m for m in bpy_mod.data.materials if getattr(m, "node_tree", None) is not None and (mat_name == "*" or m.name == mat_name)]
        if not mats:
            raise KeyError(f"No matching node material found for {mat_name!r}")
        val = float(raw_val)
        saved_socks, muted = [], []
        for mat in mats:
            for node in mat.node_tree.nodes:
                if (node_filter and node.name != node_filter) or (not node_filter and node.type != "BSDF_PRINCIPLED"):
                    continue
                for idx, inp in enumerate(node.inputs):
                    if inp.name.lower() == sock_name.lower() and hasattr(inp, "default_value") and isinstance(inp.default_value, (int, float)):
                        muted.extend(_mute_matching_anim(mat.node_tree.animation_data, (f'nodes["{node.name}"].inputs[{idx}]', f"nodes['{node.name}'].inputs[{idx}]")))
                        saved_socks.append((inp, float(inp.default_value)))
                        inp.default_value = val
        if not saved_socks:
            raise KeyError(f"No matching scalar socket {sock_name!r} found on {mat_part!r}")
        return (lambda: ([setattr(inp, "default_value", v) for inp, v in saved_socks], _restore_muted_anim(muted))), f"{sock_name}={val:g}"
    if target.startswith("prop:"):
        owner_path, attr = target[len("prop:"):].strip().rsplit(".", 1)
        owner = eval(owner_path, {"__builtins__": {}}, {"bpy": bpy_mod, "scene": scene})  # noqa: S307
        old = getattr(owner, attr)
        new_v: Any = float(raw_val) if isinstance(old, float) else (int(raw_val) if isinstance(old, int) and not isinstance(old, bool) else raw_val)
        setattr(owner, attr, new_v)
        return (lambda: setattr(owner, attr, old)), f"{attr}={raw_val}"
    raise ValueError(f"Unsupported --sweep target {target!r}")


def _compute_photometry(bpy_mod: Any, rendered_paths: list[Path], out_dir: Path, merge_existing: bool) -> Path | None:
    import numpy as _np

    phot_entries: dict[str, Any] = {}
    for rp in rendered_paths:
        if not rp.is_file():
            continue
        im = bpy_mod.data.images.load(str(rp), check_existing=False)
        try:
            iw, ih = im.size[0], im.size[1]
            if iw > 0 and ih > 0:
                buf = _np.empty(iw * ih * 4, dtype=_np.float32)
                im.pixels.foreach_get(buf)
                arr = buf.reshape((ih, iw, 4))[::-1, :, :3]
                lum = 0.2126 * arr[:, :, 0] + 0.7152 * arr[:, :, 1] + 0.0722 * arr[:, :, 2]
                sat = arr.max(axis=2) - arr.min(axis=2)
                bx, by = max(1, int(iw * 0.08)), max(1, int(ih * 0.08))
                border_mask = _np.ones((ih, iw), dtype=bool)
                border_mask[by:-by, bx:-bx] = False
                ctr = lum[int(ih * 0.42):int(ih * 0.58), int(iw * 0.42):int(iw * 0.58)]
                ctr_sat = sat[int(ih * 0.42):int(ih * 0.58), int(iw * 0.42):int(iw * 0.58)]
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
                    "center_luma_p50": round(float(_np.median(ctr)), 4),
                    "center_chroma_p90": round(float(_np.percentile(ctr_sat, 90)), 4),
                }
        finally:
            bpy_mod.data.images.remove(im, do_unlink=True)
    if not phot_entries:
        return None
    phot_p = out_dir / "photometry.json"
    merged = {}
    if merge_existing and phot_p.is_file():
        try:
            merged = json.loads(phot_p.read_text(encoding="utf-8"))
        except Exception:
            merged = {}
    merged.update(phot_entries)
    tmp_p = out_dir / ".photometry.json.tmp"
    tmp_p.write_text(json.dumps(merged, indent=2), encoding="utf-8")
    tmp_p.replace(phot_p)
    return phot_p


# ---------------------------------------------------------------------------
# Subcommand: style-preview (VRAM-safe default chunk=8, per-frame manifest, smart OOM retry)
# ---------------------------------------------------------------------------
def _parse_still_ready_frames(stdout_text: str, sentinel: str) -> set[int]:
    done: set[int] = set()
    for line in (stdout_text or "").splitlines():
        if '"still_ready"' in line:
            try:
                ev = json.loads(line.split(sentinel, 1)[-1])
                if ev.get("event") == "still_ready":
                    done.add(int(ev["frame"]))
            except Exception:
                pass
    return done


def _strip_chunk_controlled_flags(argv_in: list[str]) -> list[str]:
    val_flags = ("--frames", "--strip", "--batch-frames", "--html", "--receipt", "--expected-blend-mtime", "--oom-fallback-from", "--oom-fallback-hash")
    bool_flags = ("--clean-out", "--save-before", "--no-html", "--json")
    out_l, i = [], 0
    while i < len(argv_in):
        a = argv_in[i]
        if a in val_flags:
            i += 2
            continue
        if any(a.startswith(f + "=") for f in val_flags):
            i += 1
            continue
        if a in bool_flags:
            i += 1
            continue
        out_l.append(a)
        i += 1
    return out_l


_GPU_OOM_MARKERS = (
    "out of memory",
    "cuda_error",
    "optix_error",
    "cuda error",
    "optix error",
    "illegal address",
    "failed to allocate",
    "system is out of gpu",
    "exception_access_violation",
    "sigsegv",
)


def _is_retryable_gpu_failure(rc: int, raw_out: str, rendered_any: bool) -> bool:
    """Return True only for concrete GPU/OOM/crash failures.
    Handles Cycles scripted OOM tracebacks (`RuntimeError: Error: System is out of GPU memory`) while rejecting ordinary Python script bugs!"""
    if rc == 2:
        return False
    low = (raw_out or "").lower()
    if "traceback (most recent call last):" in low:
        # Check ONLY the final non-empty exception line: retry iff Blender's render operator raised a Cycles GPU/OOM error!
        non_empty = [ln.strip().lower() for ln in (raw_out or "").splitlines() if ln.strip()]
        last_err = next((ln for ln in reversed(non_empty) if ln.startswith("runtimeerror:")), "")
        return last_err.startswith("runtimeerror: error:") and any(pat in last_err for pat in _GPU_OOM_MARKERS)
    if any(pat in low for pat in _GPU_OOM_MARKERS):
        return True
    # Process crashed mid-render (e.g. Windows access violation / segfault / killed after partial progress)
    return rendered_any or (rc < 0) or (rc > 128)


def cmd_style_preview(bp: Any, args: argparse.Namespace) -> int:
    # Outside Blender: VRAM-safe chunked execution (default --batch-frames 8) with smart
    # bad_frame isolation + tail re-queuing, clean --json output, and full manifest/strip/html/receipt parity.
    if not bp._in_blender():
        if not args.blend:
            raise RuntimeError("Pass --blend <scene.blend> when running style-preview outside Blender.")
        t0_host = time.perf_counter()
        blender_bin = bp.find_blender_executable(args.blender)
        blend_path = Path(args.blend).resolve()
        raw_cli = bp._strip_host_flags(bp._cli_args(sys.argv))
        batch_sz = int(getattr(args, "batch_frames", 8) if getattr(args, "batch_frames", None) is not None else 8)
        want_json = bool(getattr(args, "json_out", False))
        req_dev = str(getattr(args, "device", "auto") or "auto")

        # Sweeps or dynamic auto/current frames run directly in one launch
        if args.sweep or (not args.frames) or args.frames.lower() in ("auto", "current"):
            res = bp._run_self_in_blender(blender_bin, blend_path, raw_cli, op_name="style-preview", verbose=bool(args.verbose))
            return res.returncode

        all_fs = bp._parse_frames(args.frames)
        out_dir = Path(args.out).resolve() if args.out else (bp._default_preview_base(blend_path) / "style")
        eff_batch = batch_sz if (batch_sz > 0 and len(all_fs) > batch_sz) else len(all_fs)
        clean_cli = _strip_chunk_controlled_flags(raw_cli)
        pre_meta = bp._blend_provenance_meta(blend_path)
        pre_mtime_args = ["--expected-blend-mtime", str(pre_meta["blend_mtime_ns"])] if pre_meta.get("blend_mtime_ns") else []

        def _resolved_manifest_hash() -> str | None:
            mp = out_dir / ".render-manifest.json"
            if not mp.is_file():
                return None
            try:
                m_f = json.loads(mp.read_text(encoding="utf-8")).get("frames") or {}
                for rf in rendered_this_run:
                    e = m_f.get(str(rf))
                    if isinstance(e, dict) and (not e.get("recovered_from_oom")) and e.get("settings_hash"):
                        return str(e["settings_hash"])
            except Exception:
                return None
            return None

        def _retry_single_frame(bad_f: int) -> int:
            r1 = bp._run_self_in_blender(
                blender_bin, blend_path,
                clean_cli + pre_mtime_args + ["--frames", str(bad_f), "--safe-bvh", "--no-html"],
                op_name=f"style_retry_f{bad_f}", verbose=bool(args.verbose), capture_only=want_json,
            )
            if r1.returncode == 0:
                return 0
            if not _is_retryable_gpu_failure(r1.returncode, r1.stdout or "", False):
                return r1.returncode
            # CPU fallback preserves resolved primary settings_hash while recording recovered_from_oom metadata!
            oom_flags = ["--oom-fallback-from", req_dev]
            res_h = _resolved_manifest_hash()
            if res_h:
                oom_flags += ["--oom-fallback-hash", res_h]
            r2 = bp._run_self_in_blender(
                blender_bin, blend_path,
                clean_cli + pre_mtime_args + ["--frames", str(bad_f), "--device", "cpu", *oom_flags, "--safe-bvh", "--no-html"],
                op_name=f"style_cpu_f{bad_f}", verbose=bool(args.verbose), capture_only=want_json,
            )
            return r2.returncode

        if eff_batch == len(all_fs):
            before_dir = bp._prepare_output_dir(out_dir, bool(args.save_before), bool(args.clean_out))
            sub_cli = clean_cli + pre_mtime_args + ["--frames", ",".join(str(x) for x in all_fs)]
            if args.no_html:
                sub_cli.append("--no-html")
            if args.html:
                sub_cli += ["--html", str(args.html)]
            if args.strip:
                sub_cli += ["--strip", str(args.strip)]
            if args.receipt:
                sub_cli += ["--receipt", str(args.receipt)]
            if want_json:
                sub_cli.append("--json")
            res = bp._run_self_in_blender(blender_bin, blend_path, sub_cli, op_name="style-preview", verbose=bool(args.verbose))
            if res.returncode == 0:
                return 0
            rendered_this_run = _parse_still_ready_frames(res.stdout or "", bp.EVENT_SENTINEL)
            missing_fs = [f for f in all_fs if f not in rendered_this_run]
            if not missing_fs or not _is_retryable_gpu_failure(res.returncode, res.stdout or "", bool(rendered_this_run)):
                return res.returncode
            pending = list(missing_fs)
            cur_chunk_sz = max(1, min(4, len(pending)))
            recoveries = 1
            bad_f = pending.pop(0)
            rc_bad = _retry_single_frame(bad_f)
            if rc_bad != 0:
                return rc_bad
            rendered_this_run.add(bad_f)
        else:
            before_dir = bp._prepare_output_dir(out_dir, bool(args.save_before), bool(args.clean_out))
            rendered_this_run = set()
            pending = list(all_fs)
            cur_chunk_sz = eff_batch
            recoveries = 0

        # Execute pending chunks with smart isolated bad_frame retry + chunked tail resumption
        while pending:
            ch = pending[:cur_chunk_sz]
            pending = pending[cur_chunk_sz:]
            c_args = clean_cli + pre_mtime_args + ["--frames", ",".join(str(x) for x in ch), "--no-html"]
            res = bp._run_self_in_blender(
                blender_bin, blend_path, c_args,
                op_name="style_preview_chunk", verbose=bool(args.verbose), capture_only=want_json,
            )
            rendered_this_run |= _parse_still_ready_frames(res.stdout or "", bp.EVENT_SENTINEL)
            if res.returncode != 0:
                ch_missing = [f for f in ch if f not in rendered_this_run]
                if not ch_missing or not _is_retryable_gpu_failure(res.returncode, res.stdout or "", len(ch_missing) < len(ch)):
                    return res.returncode
                recoveries += 1
                bad_f, tail_missing = ch_missing[0], ch_missing[1:]
                rc_bad = _retry_single_frame(bad_f)
                if rc_bad != 0:
                    return rc_bad
                rendered_this_run.add(bad_f)
                if tail_missing:
                    pending = tail_missing + pending
                    cur_chunk_sz = max(1, min(cur_chunk_sz, max(2, cur_chunk_sz // 2)))

        # Verify every requested frame rendered fresh in this run AND harmonize frame-0 OOM fallback hashes
        still_unrendered = [f for f in all_fs if f not in rendered_this_run or not (out_dir / f"{f}.png").is_file()]
        if still_unrendered:
            raise RuntimeError(f"style-preview incomplete: unrendered frames {still_unrendered}")
        if recoveries > 0:
            bp._harmonize_oom_manifest_hashes(out_dir, all_fs)

        rendered_paths = [out_dir / f"{f}.png" for f in all_fs]
        strip_path: Path | None = None
        if args.strip:
            strip_path = bp._review_strip(rendered_paths, args)
            bp._record_strip_in_manifest(out_dir, strip_path, all_fs)

        html_path: Path | None = None
        want_html = (not args.no_html) and bool(args.html)
        if want_html:
            hp = Path(args.html).resolve()
            html_items = []
            for f, p in zip(all_fs, rendered_paths):
                entry: dict[str, Any] = {"name": p.name, "label": f"Frame {f}", "meta": "", "params": {"frame": f}, "current": blender_review_html.png_data_uri(p)}
                if before_dir and (before_dir / p.name).is_file():
                    entry["before"] = blender_review_html.png_data_uri(before_dir / p.name)
                html_items.append(entry)
            html_path = blender_review_html.write_review_html(html_items, hp, title=args.title or "Style Preview & Live Grade", meta={"default_grid": False})

        elapsed_total = round(time.perf_counter() - t0_host, 3)
        receipt = {
            "mode": "style-preview",
            "chunked": True,
            "batch_frames": eff_batch,
            "gpu_recoveries": recoveries,
            "elapsed_sec": elapsed_total,
            "out_dir": str(out_dir),
            "frames": all_fs,
            "manifest": str(out_dir / ".render-manifest.json"),
            "strip": str(strip_path) if strip_path else None,
            "strip_png": str(strip_path) if strip_path and strip_path.suffix.lower() == ".png" else None,
            "lookdev_html": str(html_path) if html_path else None,
            "photometry_json": str(out_dir / "photometry.json") if (out_dir / "photometry.json").is_file() else None,
        }
        summary = f"STYLE-PREVIEW OK ({elapsed_total}s, batch={eff_batch}, recoveries={recoveries}) | {len(all_fs)} frame(s) -> {out_dir}"
        bp._emit_result(receipt, out_path=args.receipt, json_full=want_json, compact_summary=summary)
        return 0

    bpy_mod = bp._require_bpy()
    scene = bpy_mod.context.scene
    t0 = time.perf_counter()

    # Capture .blend provenance ONCE at render start & verify against pre-launch mtime (prevents TOCTOU mislabeling!)
    fp = Path(bpy_mod.data.filepath) if bpy_mod.data.filepath else None
    bmeta_start = bp._blend_provenance_meta(fp)
    exp_mtime = getattr(args, "expected_blend_mtime", None)
    if exp_mtime is not None and bmeta_start.get("blend_mtime_ns") and int(bmeta_start["blend_mtime_ns"]) != int(exp_mtime):
        raise RuntimeError(
            f"TOCTOU blend change detected during render launch: expected mtime_ns={exp_mtime}, observed={bmeta_start['blend_mtime_ns']}"
        )

    args.fast = not getattr(args, "no_fast", False)
    settings = bp._configure_render(bpy_mod, args)
    # If this worker is an OOM CPU fallback, keep settings_hash aligned with primary resolved run while recording recovery metadata!
    oom_from = getattr(args, "oom_fallback_from", None)
    oom_hash = getattr(args, "oom_fallback_hash", None)
    if oom_from or oom_hash:
        settings["actual_device"] = settings.get("device")
        settings["actual_denoiser"] = settings.get("denoiser")
        if oom_hash:
            settings["override_settings_hash"] = str(oom_hash)
        elif oom_from:
            settings["device"] = str(oom_from).upper()
        settings["recovered_from_oom"] = True
    scene.render.image_settings.compression = 6

    start_f, end_f = int(scene.frame_start), int(scene.frame_end)
    if args.frames and args.frames.lower() not in ("auto", "current"):
        frames = bp._parse_frames(args.frames)
    elif args.frames and args.frames.lower() == "current":
        frames = [int(scene.frame_current)]
    elif args.sweep:
        frames = [int(round((start_f + end_f) * 0.5))]
    else:
        frames = [start_f] if (end_f - start_f <= 2) else sorted({int(round(start_f + (end_f - start_f) * p)) for p in (0.2, 0.5, 0.8)})

    out_dir = Path(args.out).resolve() if args.out else (bp._default_preview_base(fp) / "style")
    if args.sweep:
        out_dir = out_dir / "sweeps"
        before_dir = bp._prepare_output_dir(out_dir, bool(args.save_before), clean_out=True)
    else:
        before_dir = bp._prepare_output_dir(out_dir, bool(args.save_before), clean_out=bool(getattr(args, "clean_out", False)))

    rendered_items: list[dict[str, Any]] = []
    rendered_paths: list[Path] = []
    rendered_frames: list[int] = []
    manifest_path: Path | None = None

    if args.sweep:
        target, vals = _parse_sweep_spec(args.sweep)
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
                    rendered_items.append({"name": fname, "label": f"{label}" + (f" (f{f})" if len(frames) > 1 else ""), "meta": f"{dt}s", "params": {"target": target, "value": raw_v, "frame": f}, "path": str(target_p)})
                    bp._emit_event({"event": "style_variant_ready", "label": label, "frame": f, "path": str(target_p), "sec": dt})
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
                # Atomically swap target PNG + hash + manifest update under the SAME lock (prevents same-frame provenance swap!)
                manifest_path = bp._update_render_manifest(
                    out_dir, [f], fp, settings, blend_meta=bmeta_start, replace_partials={f: partial}
                )
            finally:
                if partial.exists():
                    partial.unlink(missing_ok=True)
            dt = round(time.perf_counter() - t_f, 3)
            rendered_paths.append(target_p)
            rendered_frames.append(f)
            rendered_items.append({"name": fname, "label": f"Frame {f}", "meta": f"{dt}s", "params": {"frame": f}, "path": str(target_p)})
            # Always emit still_ready so host coordinator tracks completed frames even under --json (_run_self_in_blender strips EVENT_SENTINEL!)
            bp._emit_event({"event": "still_ready", "frame": f, "path": str(target_p), "sec": dt})

    photometry_path = _compute_photometry(bpy_mod, rendered_paths, out_dir, merge_existing=(not args.sweep and not getattr(args, "clean_out", False)))

    strip_path: Path | None = None
    if args.strip:
        strip_path = bp._review_strip(rendered_paths, args)
        if not args.sweep:
            bp._record_strip_in_manifest(out_dir, strip_path, rendered_frames)

    html_path: Path | None = None
    want_html = (not args.no_html) and (bool(args.html) or bool(args.sweep))
    if want_html and rendered_items:
        hp = Path(args.html).resolve() if args.html else (out_dir / "lookdev.html")
        html_items = []
        for it in rendered_items:
            p = Path(it["path"])
            entry: dict[str, Any] = {"name": it["name"], "label": it["label"], "meta": it["meta"], "params": it["params"], "current": blender_review_html.png_data_uri(p)}
            if before_dir and (before_dir / p.name).is_file():
                entry["before"] = blender_review_html.png_data_uri(before_dir / p.name)
            html_items.append(entry)
        html_path = blender_review_html.write_review_html(html_items, hp, title=args.title or ("Lookdev Sweep: " + args.sweep if args.sweep else "Style Preview & Live Grade"), meta={"default_grid": bool(args.sweep and len(html_items) > 1)})

    receipt = {
        "mode": "style-preview",
        "elapsed_sec": round(time.perf_counter() - t0, 3),
        "out_dir": str(out_dir),
        "frames": frames,
        "sweep": args.sweep,
        "manifest": str(manifest_path) if manifest_path else None,
        "strip": str(strip_path) if strip_path else None,
        "strip_png": str(strip_path) if strip_path and strip_path.suffix.lower() == ".png" else None,
        "lookdev_html": str(html_path) if html_path else None,
        "photometry_json": str(photometry_path) if photometry_path else None,
        "settings": settings,
    }
    summary = f"STYLE-PREVIEW OK ({receipt['elapsed_sec']}s) | {len(rendered_paths)} frame(s) @ {settings['scale']}%/{settings['samples']}spp ({settings['device']}) -> {out_dir}"
    bp._emit_result(receipt, out_path=args.receipt, json_full=bool(getattr(args, "json_out", False)), compact_summary=summary)
    return 0


# ---------------------------------------------------------------------------
# Subcommand: clip (Progressive MP4 + VRAM-Safe Batch Recycling & Bounded Remux)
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
    cmd = [
        "ffmpeg", "-v", "error", "-y", "-f", "image2pipe", "-framerate", f"{fps_in:.6f}",
        "-c:v", "png", "-i", "pipe:0", "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2,format=yuv420p",
        "-c:v", "libx264", "-crf", "21" if fast else "18", "-preset", "ultrafast" if fast else "fast",
        "-video_track_timescale", "90000", str(chunk_out),
    ]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
        assert proc.stdin is not None
        for png_str in png_paths:
            proc.stdin.write(Path(png_str).read_bytes())
        proc.stdin.close()
        rc = proc.wait()
        if rc != 0:
            raise subprocess.CalledProcessError(rc, cmd)


def _publish_chunks(chunk_paths: list[Path], clip_out: Path, start: int, rendered_count: int, step: int, fps: float, audio_arg: str | None, is_final: bool) -> Path | None:
    clip_out.parent.mkdir(parents=True, exist_ok=True)
    concat_file = chunk_paths[0].parent / "chunks.txt"
    concat_file.write_text("\n".join("file '" + str(p.resolve()).replace("'", "'\\''") + "'" for p in chunk_paths) + "\n", encoding="utf-8")
    tmp_clip = clip_out.with_name(f".{clip_out.stem}-partial.mp4")
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_file)]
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


def cmd_render_worker(bp: Any, args: argparse.Namespace) -> int:
    bpy_mod = bp._require_bpy()
    frames = bp._parse_frames(args.frames)
    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    settings = bp._configure_render(bpy_mod, args)
    bp._emit_event({"event": "worker_started", "frames": len(frames), "settings": settings})
    bp._render_frames(bpy_mod, frames, out_dir, emit_events=True)
    return 0


def _run_recycled_worker_batch(
    bp: Any,
    blender_bin: str,
    blend_path: Path,
    batch_frames: list[int],
    png_out_dir: Path,
    args: argparse.Namespace,
    device_override: str | None = None,
    safe_bvh_override: bool = False,
    frame_timeout: int = 180,
    on_frame_ready=None,
    on_worker_started=None,
) -> tuple[list[int], bool, str]:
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

    cmd = [blender_bin, "--factory-startup", "-b", str(blend_path.resolve()), "--python-exit-code", "7", "--python", str(Path(bp.__file__).resolve()), "--", *worker_args]
    proc = subprocess.Popen(cmd, env=bp._worker_env(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    line_q: queue.Queue[str | None] = queue.Queue()

    def _reader():
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                line_q.put(line)
        finally:
            line_q.put(None)

    threading.Thread(target=_reader, daemon=True).start()
    gpu_fault, fault_reason, last_progress, reported_frames = False, "", time.monotonic(), set()

    try:
        while True:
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
                break
            low = line.lower()
            if any(pat in low for pat in bp.GPU_FAULT_PATTERNS):
                gpu_fault, fault_reason = True, line.strip()[:200]
                proc.kill()
                break
            s = line.strip()
            if s.startswith(bp.EVENT_SENTINEL):
                s = s[len(bp.EVENT_SENTINEL):]
            if s.startswith("{") and '"event"' in s:
                try:
                    ev = json.loads(s)
                except json.JSONDecodeError:
                    ev = None
                if isinstance(ev, dict):
                    # Run callbacks OUTSIDE JSON-parse try/except so encoder/publisher failures propagate loudly!
                    if ev.get("event") == "worker_started" and on_worker_started is not None:
                        on_worker_started(ev.get("settings") or {})
                    elif ev.get("event") == "still_ready":
                        fr = int(ev["frame"])
                        reported_frames.add(fr)
                        last_progress = time.monotonic()
                        if on_frame_ready is not None:
                            on_frame_ready(fr, Path(ev["path"]))
    finally:
        if proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass
        rc = proc.wait()
    missing = [f for f in batch_frames if f not in reported_frames]
    if rc != 0 and not fault_reason:
        fault_reason = f"exit_code={rc}"
    return missing, gpu_fault, fault_reason


def _run_batched_clip_coordinator(bp: Any, args: argparse.Namespace, blender_bin: str, blend_path: Path, start: int, end: int, fps: float, engine_label: str) -> int:
    frames = list(range(start, end + 1, args.step))
    base_out_dir = Path(args.out).resolve() if args.out else (bp._default_preview_base(blend_path) / "current")
    clip_out = Path(args.clip_out).resolve() if args.clip_out else (base_out_dir.parent / "clip.mp4")
    if not args.delete_frames:
        bp._prepare_output_dir(base_out_dir, bool(args.save_before), bool(getattr(args, "clean_out", False)))

    eff_fps = [fps]
    flush_every = args.flush_every if args.flush_every > 0 else len(frames)
    batch_size = args.batch_frames if args.batch_frames > 0 else len(frames)

    chunk_paths: list[Path] = []
    ready_frame_paths: dict[int, Path] = {}
    published_idx, final_out, batches_run, gpu_recoveries = 0, clip_out, 0, 0
    cpu_fallback_frames: list[int] = []
    last_publish_t = [0.0]

    recovery_png_dir: Path | None = None
    with tempfile.TemporaryDirectory(prefix="blender_chunks_") as chunks_dir_str:
        chunks_dir = Path(chunks_dir_str)
        if args.delete_frames:
            # Persistent recovery dir — deleted ONLY AFTER final publish & ffprobe verification succeed!
            recovery_png_dir = clip_out.parent / f".clip_frames_{os.getpid()}_{time.time_ns()}"
            png_dir = recovery_png_dir
        else:
            png_dir = base_out_dir
        png_dir.mkdir(parents=True, exist_ok=True)

        def _on_worker_started(st: dict[str, Any]) -> None:
            if st.get("fps"):
                eff_fps[0] = float(st["fps"])

        def _maybe_flush(force_final: bool = False) -> None:
            nonlocal published_idx, final_out
            fps_in = eff_fps[0] / args.step
            while published_idx < len(frames):
                avail = 0
                while (published_idx + avail) < len(frames) and frames[published_idx + avail] in ready_frame_paths:
                    avail += 1
                remaining = len(frames) - published_idx
                if avail == 0:
                    break
                if avail < flush_every and not (force_final and avail == remaining) and (published_idx + avail) < len(frames):
                    break
                take = remaining if (published_idx + avail == len(frames) and avail <= flush_every) else min(avail, flush_every)
                slice_frames = frames[published_idx : published_idx + take]
                chunk_mp4 = chunks_dir / f"chunk_{len(chunk_paths):04d}.mp4"
                _encode_video_chunk([str(ready_frame_paths[f]) for f in slice_frames], chunk_mp4, fps_in, args.fast)
                chunk_paths.append(chunk_mp4)
                is_final = (published_idx + take) == len(frames)
                now_m = time.monotonic()
                if is_final or (now_m - last_publish_t[0] >= 5.0):
                    actual_out = _publish_chunks(chunk_paths, clip_out, start, published_idx + take, args.step, eff_fps[0], args.audio, is_final=is_final)
                    last_publish_t[0] = time.monotonic()
                    if is_final and (actual_out is None or not actual_out.is_file()):
                        raise RuntimeError(f"Final clip publish failed for {clip_out}")
                    if actual_out is not None:
                        final_out = actual_out
                        print(json.dumps({"event": "preview_updated", "clip_out": str(actual_out), "rendered": published_idx + take, "total": len(frames), "final": is_final}), flush=True)
                published_idx += take

        def _on_ready(f: int, p: Path) -> None:
            ready_frame_paths[f] = p
            _maybe_flush(force_final=False)

        pending = list(frames)
        keep_recovery = bool(getattr(args, "keep_recovery_frames", False))
        aborted = True
        audio_truncated = False
        ffprobe_error: str | None = None
        try:
            while pending:
                batch = pending[:batch_size]
                pending = pending[batch_size:]
                batches_run += 1
                missing, gpu_fault, reason = _run_recycled_worker_batch(
                    bp, blender_bin, blend_path, batch, png_dir, args,
                    frame_timeout=args.frame_timeout, on_frame_ready=_on_ready, on_worker_started=_on_worker_started,
                )
                _maybe_flush(force_final=False)
                if missing:
                    if not args.recover_oom:
                        raise RuntimeError(f"Render worker failed on frames {missing[:5]} ({reason})")
                    gpu_recoveries += 1
                    bad_frame, rest_missing = missing[0], missing[1:]
                    print(json.dumps({"event": "worker_fault_recovery", "frame": bad_frame, "reason": reason}), flush=True)
                    alt_device = "cuda" if args.device != "cpu" else "cpu"
                    still_missing, _, alt_reason = _run_recycled_worker_batch(
                        bp, blender_bin, blend_path, [bad_frame], png_dir, args,
                        device_override=alt_device,
                        safe_bvh_override=True, frame_timeout=args.frame_timeout, on_frame_ready=_on_ready,
                    )
                    if still_missing and args.cpu_fallback and args.device != "cpu":
                        still_missing, _, cpu_reason = _run_recycled_worker_batch(
                            bp, blender_bin, blend_path, [bad_frame], png_dir, args,
                            device_override="cpu", safe_bvh_override=True, frame_timeout=max(args.frame_timeout, 300), on_frame_ready=_on_ready,
                        )
                        if still_missing:
                            raise RuntimeError(f"Frame {bad_frame} failed on GPU ({reason}/{alt_reason}) and CPU ({cpu_reason})")
                        cpu_fallback_frames.append(bad_frame)
                    elif still_missing:
                        raise RuntimeError(f"Frame {bad_frame} failed GPU recovery ({reason}/{alt_reason})")
                    if rest_missing:
                        pending = rest_missing + pending
                    _maybe_flush(force_final=False)
            _maybe_flush(force_final=True)
            if published_idx != len(frames) or not final_out.is_file():
                raise RuntimeError(f"Clip incomplete: published {published_idx}/{len(frames)} frames, output={final_out}")
            if args.audio:
                pr = subprocess.run(
                    ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", str(final_out)],
                    capture_output=True, text=True, check=False,
                )
                if pr.returncode != 0 or not pr.stdout.strip().isdigit():
                    ffprobe_error = f"ffprobe verification failed (rc={pr.returncode}, out={pr.stdout.strip()!r})"
                else:
                    nb_pkts = int(pr.stdout.strip())
                    if nb_pkts < len(frames):
                        audio_truncated = True
            aborted = False
        finally:
            should_clean = args.delete_frames and (not keep_recovery) and (aborted or ((not audio_truncated) and (ffprobe_error is None)))
            if should_clean and recovery_png_dir is not None and recovery_png_dir.is_dir():
                shutil.rmtree(recovery_png_dir, ignore_errors=True)
                recovery_png_dir = None

    passed_clip = (not audio_truncated) and (ffprobe_error is None)
    receipt = {
        "mode": "clip",
        "passed": passed_clip,
        "batched": True,
        "batches_run": batches_run,
        "gpu_recoveries": gpu_recoveries,
        "cpu_fallback_frames": cpu_fallback_frames,
        "range": [start, end],
        "step": args.step,
        "clip_out": str(final_out),
        "fps": eff_fps[0],
        "audio_truncated": audio_truncated,
        "ffprobe_error": ffprobe_error,
        "recovery_frames_dir": str(recovery_png_dir) if (recovery_png_dir is not None and recovery_png_dir.is_dir()) else None,
    }
    summary_c = (
        f"CLIP {'PASS' if passed_clip else 'FAIL'} | frames={len(frames)} batches={batches_run} -> {final_out}"
        + (" [AUDIO_TRUNCATED]" if audio_truncated else "")
        + (f" [{ffprobe_error}]" if ffprobe_error else "")
    )
    bp._emit_result(receipt, out_path=args.receipt, json_full=bool(getattr(args, "json_out", False)), compact_summary=summary_c)
    return 0 if passed_clip else 2


def cmd_clip(bp: Any, args: argparse.Namespace) -> int:
    if not bp._in_blender():
        if not args.blend:
            raise RuntimeError("Pass --blend <scene.blend> when running clip outside Blender.")
        blend_path = Path(args.blend).resolve()
        blender_bin = bp.find_blender_executable(args.blender)
        range_spec = (args.range or "full").strip()
        if range_spec.lower() != "full" and args.engine != "auto":
            lo_s, hi_s = range_spec.split("-", 1)
            start, end = int(lo_s), int(hi_s)
            fps = float(getattr(args, "fps", 24.0) or 24.0)
            engine_label = args.engine.upper()
        else:
            with tempfile.TemporaryDirectory(prefix="blender_clip_meta_") as td:
                meta_json = Path(td) / "meta.json"
                res = bp._run_self_in_blender(blender_bin, blend_path, ["inspect", "--out", str(meta_json)], op_name="clip_meta", capture_only=True)
                if res.returncode != 0 or not meta_json.is_file():
                    raise RuntimeError(f"Failed to inspect {blend_path}")
                meta = json.loads(meta_json.read_text(encoding="utf-8"))
            fps = float(meta["fps"])
            start, end = (int(meta["frame_range"][0]), int(meta["frame_range"][1])) if range_spec.lower() == "full" else tuple(int(x) for x in range_spec.split("-", 1))
            engine_label = meta["engine"] if args.engine == "auto" else args.engine.upper()
        if args.batch_frames is None:
            args.batch_frames = 48 if "CYCLES" in engine_label else 0
        return _run_batched_clip_coordinator(bp, args, blender_bin, blend_path, start, end, fps, engine_label)

    bpy_mod = bp._require_bpy()
    scene = bpy_mod.context.scene
    range_spec = (args.range or "full").strip()
    start, end = (int(scene.frame_start), int(scene.frame_end)) if range_spec.lower() == "full" else tuple(int(x) for x in range_spec.split("-", 1))
    eff_engine = scene.render.engine if args.engine == "auto" else args.engine.upper()
    if args.batch_frames is None:
        args.batch_frames = 48 if ("CYCLES" in eff_engine and ((end - start) // max(1, args.step) + 1) > 48) else 0
    if bpy_mod.data.filepath:
        return _run_batched_clip_coordinator(bp, args, bp.find_blender_executable(args.blender), Path(bpy_mod.data.filepath), start, end, round(scene.render.fps / scene.render.fps_base, 6), eff_engine)
    raise RuntimeError("clip inside Blender requires a saved .blend filepath")


# ---------------------------------------------------------------------------
# Subcommand: playblast-audit (100% Non-Destructive Material/GeoNodes/Anim Restoration)
# ---------------------------------------------------------------------------
def _render_single_png(bpy_mod: Any, scene: Any, frame: int, out_png: Path) -> Path:
    out_png.parent.mkdir(parents=True, exist_ok=True)
    partial = out_png.with_name(f".{out_png.stem}-partial{out_png.suffix}")
    scene.frame_set(frame)
    scene.render.filepath = str(partial)
    try:
        bpy_mod.ops.render.render(write_still=True)
        partial.replace(out_png)
    finally:
        if partial.exists():
            partial.unlink(missing_ok=True)
    return out_png


def _count_color_id_pixels(bpy_mod: Any, png_path: Path, color_rules: list[dict[str, Any]]) -> dict[str, Any]:
    import numpy as _np

    img = bpy_mod.data.images.load(str(png_path), check_existing=False)
    try:
        w, h = img.size[0], img.size[1]
        buf = _np.empty(w * h * 4, dtype=_np.float32)
        img.pixels.foreach_get(buf)
        rgb = _np.round(buf.reshape((h, w, 4))[:, :, :3] * 255.0).astype(_np.int16)
    finally:
        bpy_mod.data.images.remove(img, do_unlink=True)
    total = int(w * h)
    counts: dict[str, Any] = {}
    for rule in color_rules:
        tr, tg, tb = [int(c) for c in rule["rgb"]]
        tol = int(rule.get("tol", 12))
        mask = (_np.abs(rgb[:, :, 0] - tr) <= tol) & (_np.abs(rgb[:, :, 1] - tg) <= tol) & (_np.abs(rgb[:, :, 2] - tb) <= tol)
        n = int(mask.sum())
        counts[rule["group"]] = {"pixels": n, "pct": round(100.0 * n / max(1, total), 4)}
    return {"resolution": [w, h], "total_pixels": total, "groups": counts}


def _run_playblast_audit_in_blender(bp: Any, bpy_mod: Any, args: argparse.Namespace) -> dict[str, Any]:
    scene = bpy_mod.context.scene
    t0 = time.perf_counter()
    start_f, end_f = int(scene.frame_start), int(scene.frame_end)
    if args.frames:
        frames = bp._parse_frames(args.frames)
    else:
        rspec = (args.range or "full").strip()
        s0, s1 = (start_f, end_f) if rspec.lower() == "full" else tuple(int(x) for x in rspec.split("-", 1))
        frames = list(range(s0, s1 + 1, max(1, int(args.step))))

    fp = Path(bpy_mod.data.filepath) if bpy_mod.data.filepath else None
    out_dir = Path(args.out).resolve() if args.out else (bp._default_preview_base(fp) / "audit")
    out_dir.mkdir(parents=True, exist_ok=True)
    color_rules: list[dict[str, Any]] = []
    if args.color_map:
        raw_cm = json.loads(Path(args.color_map).read_text(encoding="utf-8"))
        color_rules = raw_cm.get("groups", raw_cm) if isinstance(raw_cm, dict) else raw_cm

    muted_sc = _mute_matching_anim(scene.animation_data, ("view_settings.",))
    saved_frame = int(scene.frame_current)
    r = scene.render
    im_s = r.image_settings
    saved_engine = r.engine
    saved_scale = r.resolution_percentage
    saved_comp = bool(r.use_compositing)
    saved_seq = bool(r.use_sequencer)
    saved_border = (bool(r.use_border), bool(r.use_crop_to_border))
    saved_filepath = str(r.filepath)
    saved_im = (
        getattr(im_s, "media_type", None),
        im_s.file_format,
        im_s.color_depth,
        im_s.compression,
    )
    saved_vt, saved_look, saved_exp, saved_gam = scene.view_settings.view_transform, scene.view_settings.look, scene.view_settings.exposure, scene.view_settings.gamma
    sh = scene.display.shading
    saved_shading = (
        sh.light,
        sh.color_type,
        tuple(sh.single_color),
        bool(sh.show_cavity),
        sh.cavity_type,
        float(sh.cavity_ridge_factor),
        float(sh.cavity_valley_factor),
        float(sh.curvature_ridge_factor),
        float(sh.curvature_valley_factor),
        scene.display.render_aa,
    )

    saved_slot_overrides: list[tuple[Any, str, Any]] = []
    appended_empty_meshes: list[Any] = []
    saved_mod_ngs: list[tuple[Any, Any]] = []
    saved_hidden_objs: list[tuple[Any, bool, list[tuple[Any, bool]]]] = []
    temp_ngs: list[Any] = []
    temp_mats: list[Any] = []
    clay_paths: list[Path] = []
    id_paths: list[Path] = []
    frame_audits: list[dict[str, Any]] = []

    try:
        # Workbench ignores Cycles `visible_camera = False`; hide camera-invisible meshes (e.g. mirror-only
        # exteriors/probes) in-memory during playblast-audit so Workbench honors Cycles primary-ray visibility!
        for obj in scene.objects:
            if obj.type == "MESH" and not getattr(obj, "visible_camera", True):
                m_ob = _mute_matching_anim(getattr(obj, "animation_data", None), ("hide_render",))
                saved_hidden_objs.append((obj, bool(obj.hide_render), m_ob))
                obj.hide_render = True
        r.engine = "BLENDER_WORKBENCH"
        r.resolution_percentage = int(args.scale)
        r.use_compositing = False
        r.use_sequencer = False
        r.use_border = False
        r.use_crop_to_border = False
        if hasattr(im_s, "media_type"):
            im_s.media_type = "IMAGE"
        im_s.file_format = "PNG"
        im_s.color_depth = "8"
        im_s.compression = 0
        scene.view_settings.view_transform = "Standard"
        scene.view_settings.look = "None"
        scene.view_settings.exposure = 0.0
        scene.view_settings.gamma = 1.0

        if args.mode in ("clay-cavity", "both"):
            sh.light = "STUDIO"
            sh.color_type = "SINGLE"
            sh.single_color = (0.72, 0.70, 0.68)
            sh.show_cavity = True
            sh.cavity_type = "BOTH"
            sh.cavity_ridge_factor = 1.5
            sh.cavity_valley_factor = 1.5
            sh.curvature_ridge_factor = 1.5
            sh.curvature_valley_factor = 1.5
            scene.display.render_aa = "FXAA"
            for f in frames:
                clay_paths.append(_render_single_png(bpy_mod, scene, f, out_dir / f"clay_{f:04d}.png"))

        if args.mode in ("color-id", "both"):
            scene.view_settings.view_transform = "Raw"
            sh.light = "FLAT"
            sh.color_type = "MATERIAL"
            sh.show_cavity = False
            scene.display.render_aa = "OFF"
            default_mat = bpy_mod.data.materials.new("__ColorID_Default__")
            default_mat.diffuse_color = (0.08, 0.08, 0.10, 1.0)
            temp_mats.append(default_mat)
            rule_mats = []
            for rule in color_rules:
                rm = bpy_mod.data.materials.new(f"__ColorID_{rule['group']}__")
                rm.diffuse_color = (*[int(c) / 255.0 for c in rule["rgb"]], 1.0)
                temp_mats.append(rm)
                rule_mats.append((rule, rm))

            seen_empty_me: set[int] = set()
            for obj in scene.objects:
                if obj.type != "MESH" or obj.data is None:
                    continue
                mat_names = [ms.material.name for ms in obj.material_slots if ms.material]
                chosen_mat = default_mat
                for rule, rm in rule_mats:
                    if any(fnmatch.fnmatch(obj.name, p) for p in rule.get("match_objects", [])) or any(fnmatch.fnmatch(mn, p) for mn in mat_names for p in rule.get("match_materials", [])):
                        chosen_mat = rm
                        break
                # Per-object slot override (slot.link='OBJECT') preserves multi-material poly.material_index
                # AND prevents shared-mesh Color-ID collisions across different objects!
                if len(obj.material_slots) == 0:
                    if id(obj.data) not in seen_empty_me:
                        seen_empty_me.add(id(obj.data))
                        obj.data.materials.append(None)
                        appended_empty_meshes.append(obj.data)
                    if len(obj.material_slots) > 0:
                        sl = obj.material_slots[0]
                        saved_slot_overrides.append((sl, sl.link, sl.material))
                        sl.link = "OBJECT"
                        sl.material = chosen_mat
                else:
                    for sl in obj.material_slots:
                        saved_slot_overrides.append((sl, sl.link, sl.material))
                        sl.link = "OBJECT"
                        sl.material = chosen_mat
                # Recursively clone GeoNodes node_groups temporarily per object so shared & nested trees never collide on Color-ID!
                def _tree_has_set_mat(ng_check: Any, seen_chk: set[int]) -> bool:
                    if not ng_check or id(ng_check) in seen_chk:
                        return False
                    seen_chk.add(id(ng_check))
                    for nd in getattr(ng_check, "nodes", []):
                        if nd.bl_idname == "GeometryNodeSetMaterial" and "Material" in nd.inputs:
                            return True
                        if nd.type == "GROUP" and getattr(nd, "node_tree", None) and _tree_has_set_mat(nd.node_tree, seen_chk):
                            return True
                    return False

                def _clone_override_gn(ng_src: Any, mat_target: Any, memo: dict[int, Any]) -> Any:
                    if id(ng_src) in memo:
                        return memo[id(ng_src)]
                    tmp_g = ng_src.copy()
                    tmp_g.name = f"__ColorID_GN_{len(temp_ngs)}__"
                    temp_ngs.append(tmp_g)
                    memo[id(ng_src)] = tmp_g
                    for nd in tmp_g.nodes:
                        if nd.bl_idname == "GeometryNodeSetMaterial" and "Material" in nd.inputs:
                            # Disconnect any incoming link so linked Material inputs are also overridden cleanly!
                            for lk in list(nd.inputs["Material"].links):
                                tmp_g.links.remove(lk)
                            nd.inputs["Material"].default_value = mat_target
                        elif nd.type == "GROUP" and getattr(nd, "node_tree", None) and _tree_has_set_mat(nd.node_tree, set()):
                            nd.node_tree = _clone_override_gn(nd.node_tree, mat_target, memo)
                    return tmp_g

                for mod in getattr(obj, "modifiers", []):
                    if mod.type == "NODES" and getattr(mod, "node_group", None):
                        if _tree_has_set_mat(mod.node_group, set()):
                            orig_ng = mod.node_group
                            tmp_ng = _clone_override_gn(orig_ng, chosen_mat, {})
                            saved_mod_ngs.append((mod, orig_ng))
                            mod.node_group = tmp_ng

            for f in frames:
                p = _render_single_png(bpy_mod, scene, f, out_dir / f"id_{f:04d}.png")
                id_paths.append(p)
                if color_rules:
                    frame_audits.append({"frame": f, **_count_color_id_pixels(bpy_mod, p, color_rules)})
    finally:
        for obj, orig_hr, m_ob in reversed(saved_hidden_objs):
            try:
                _restore_muted_anim(m_ob)
                obj.hide_render = orig_hr
            except Exception:
                pass
        # Restore every per-object slot override cleanly (clear OBJECT slot before restoring DATA to avoid user-count inflation!)
        for sl, orig_link, orig_mat in reversed(saved_slot_overrides):
            try:
                if orig_link == "DATA":
                    sl.material = None
                    sl.link = "DATA"
                else:
                    sl.link = orig_link
                    sl.material = orig_mat
            except Exception:
                pass
        for me in appended_empty_meshes:
            try:
                if len(me.materials) > 0:
                    me.materials.pop()
            except Exception:
                pass
        for mod, orig_ng in reversed(saved_mod_ngs):
            try:
                mod.node_group = orig_ng
            except Exception:
                pass
        for tng in temp_ngs:
            try:
                bpy_mod.data.node_groups.remove(tng, do_unlink=True)
            except Exception:
                pass
        for tm in temp_mats:
            try:
                bpy_mod.data.materials.remove(tm, do_unlink=True)
            except Exception:
                pass
        r.engine = saved_engine
        r.resolution_percentage = saved_scale
        r.use_compositing = saved_comp
        r.use_sequencer = saved_seq
        r.use_border, r.use_crop_to_border = saved_border
        r.filepath = saved_filepath
        if saved_im[0] is not None and hasattr(im_s, "media_type"):
            im_s.media_type = saved_im[0]
        im_s.file_format, im_s.color_depth, im_s.compression = saved_im[1], saved_im[2], saved_im[3]
        scene.view_settings.view_transform, scene.view_settings.look, scene.view_settings.exposure, scene.view_settings.gamma = saved_vt, saved_look, saved_exp, saved_gam
        (
            sh.light, sh.color_type, sh.single_color, sh.show_cavity, sh.cavity_type,
            sh.cavity_ridge_factor, sh.cavity_valley_factor, sh.curvature_ridge_factor, sh.curvature_valley_factor,
            scene.display.render_aa,
        ) = saved_shading
        _restore_muted_anim(muted_sc)
        scene.frame_set(saved_frame)

    final_frames: list[Path] = []
    if args.mode == "both" and len(clay_paths) == len(id_paths):
        for f, cp, ip in zip(frames, clay_paths, id_paths):
            comb = out_dir / f"both_{f:04d}.png"
            if not bp._build_contact_strip([cp, ip], comb):
                raise RuntimeError(f"playblast-audit failed to assemble side-by-side frame {comb}")
            final_frames.append(comb)
    else:
        final_frames = [p for p in (clay_paths or id_paths) if p.is_file()]

    strip_out: Path | None = None
    if args.strip:
        sp_target = Path(args.strip).resolve().with_suffix(".png")
        if not final_frames or not bp._build_contact_strip(final_frames[:12], sp_target):
            raise RuntimeError(f"playblast-audit failed to assemble contact strip {sp_target}")
        strip_out = sp_target
    clip_out: Path | None = None
    if args.clip_out and final_frames:
        cp_out = Path(args.clip_out).resolve()
        fps_eff = (scene.render.fps / scene.render.fps_base) / max(1, int(args.step))
        with tempfile.TemporaryDirectory(prefix="pb_audit_") as td:
            ch = Path(td) / "chunk.mp4"
            _encode_video_chunk([str(p) for p in final_frames], ch, fps_eff, fast=True)
            _publish_chunks([ch], cp_out, frames[0], len(final_frames), max(1, int(args.step)), scene.render.fps / scene.render.fps_base, None, is_final=True)
            clip_out = cp_out

    # Delete temporary Color-ID PNGs ONLY AFTER both_*.png / --strip / --clip-out have succeeded!
    if getattr(args, "delete_id_pngs", False):
        for ip in id_paths:
            ip.unlink(missing_ok=True)

    report = {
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
        ap.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def cmd_playblast_audit(bp: Any, args: argparse.Namespace) -> int:
    rc = bp._relaunch_if_outside_blender(args, "playblast-audit")
    if rc is not None:
        return rc
    bpy_mod = bp._require_bpy()
    report = _run_playblast_audit_in_blender(bp, bpy_mod, args)
    want_json = bool(getattr(args, "json_out", False))
    eff_out = args.audit_out or (None if (want_json or bp._IN_BATCH) else str(bp._auto_json_out("playblast_audit")))
    summary = f"PLAYBLAST-AUDIT ({report['mode']}) OK in {report['elapsed_sec']}s | audited_frames={len(report['frames'])}" + (f" -> {eff_out}" if eff_out else "")
    bp._emit_result(report, out_path=(None if args.audit_out else eff_out), json_full=want_json, compact_summary=summary)
    return 0


# ---------------------------------------------------------------------------
# Subcommand: choice-sheet
# ---------------------------------------------------------------------------
def _apply_choice_variant(bpy_mod: Any, variant: dict[str, Any]):
    scene = bpy_mod.context.scene
    undos: list[Any] = []
    for pat in variant.get("hide_objects", []):
        for o in scene.objects:
            if fnmatch.fnmatch(o.name, pat):
                muted = _mute_matching_anim(o.animation_data, ("hide_render", "hide_viewport"))
                old_r, old_v = o.hide_render, o.hide_viewport
                o.hide_render = o.hide_viewport = True
                undos.append(lambda obj=o, r=old_r, v=old_v, m=muted: (setattr(obj, "hide_render", r), setattr(obj, "hide_viewport", v), _restore_muted_anim(m)))
    for pat in variant.get("show_objects", []):
        for o in scene.objects:
            if fnmatch.fnmatch(o.name, pat):
                muted = _mute_matching_anim(o.animation_data, ("hide_render", "hide_viewport"))
                old_r, old_v = o.hide_render, o.hide_viewport
                o.hide_render = o.hide_viewport = False
                undos.append(lambda obj=o, r=old_r, v=old_v, m=muted: (setattr(obj, "hide_render", r), setattr(obj, "hide_viewport", v), _restore_muted_anim(m)))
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
        hook_undo = getattr(mod, func_name)(bpy_mod, variant.get("params", {}))
        if callable(hook_undo):
            undos.append(hook_undo)
    return lambda: [fn() for fn in reversed(undos)]


def _hstack_labelled_videos(
    clips: list[tuple[str, Path]],
    out_mp4: Path,
    audio_path: Path | None = None,
    audio_start_sec: float = 0.0,
    audio_dur_sec: float | None = None,
) -> None:
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-v", "error", "-y"]
    for _, p in clips:
        cmd += ["-i", str(p)]
    audio_idx: int | None = None
    if audio_path is not None and audio_path.is_file():
        audio_idx = len(clips)
        if audio_start_sec > 0.0:
            cmd += ["-ss", f"{audio_start_sec:.4f}"]
        if audio_dur_sec is not None and audio_dur_sec > 0.0:
            cmd += ["-t", f"{audio_dur_sec:.4f}"]
        cmd += ["-i", str(audio_path)]
    filt_parts, labels = [], []
    target_h: int | None = None
    if len(clips) > 1:
        heights = []
        for _, p in clips:
            pr_h = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=height", "-of", "csv=p=0", str(p)],
                capture_output=True, text=True, check=False,
            )
            if pr_h.returncode == 0 and pr_h.stdout.strip().isdigit():
                heights.append(int(pr_h.stdout.strip()))
        if heights and len(set(heights)) > 1:
            target_h = max(heights)
            target_h += target_h % 2
    for i, (lbl, _) in enumerate(clips):
        safe_lbl = lbl.replace(":", " ").replace("'", "").replace("\\", "")[:48]
        color = "0x88ff88" if i == len(clips) - 1 and len(clips) == 2 else "white"
        scale_f = f"scale=-2:{target_h}," if target_h else ""
        filt_parts.append(
            f"[{i}:v]{scale_f}pad=ceil(iw/2)*2:ceil(ih/2)*2,"
            f"drawbox=x=0:y=0:w=iw:h=40:color=black@0.68:t=fill,"
            f"drawtext=text='{safe_lbl}':fontcolor={color}:fontsize=22:x=14:y=9[v{i}]"
        )
        labels.append(f"[v{i}]")
    if len(clips) == 1:
        v_map = "[v0]"
    else:
        filt_parts.append("".join(labels) + f"hstack=inputs={len(clips)}[outv]")
        v_map = "[outv]"
    enc = ["-map", v_map]
    if audio_idx is not None:
        enc += ["-map", f"{audio_idx}:a", "-c:a", "aac", "-b:a", "160k", "-shortest"]
    enc += ["-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out_mp4)]
    res = subprocess.run(cmd + ["-filter_complex", ";".join(filt_parts)] + enc, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        # Fallback without drawtext (in case fontconfig is missing on headless Linux)
        scale_f = f"scale=-2:{target_h}," if target_h else ""
        fb = [f"[{i}:v]{scale_f}pad=ceil(iw/2)*2:ceil(ih/2)*2[v{i}]" for i in range(len(clips))]
        if len(clips) > 1:
            fb.append("".join(f"[v{i}]" for i in range(len(clips))) + f"hstack=inputs={len(clips)}[outv]")
        subprocess.run(cmd + ["-filter_complex", ";".join(fb)] + enc, check=True)


def _render_fast_engine_clip(
    bp: Any,
    blender_bin: str,
    blend_path: Path,
    start_f: int,
    end_f: int,
    step: int,
    scale: int,
    engine: str,
    out_mp4: Path,
    fps_override: float | None = None,
) -> float:
    """Fast single-process Workbench or EEVEE motion-check render (10-25 s for 60 frames)."""
    with tempfile.TemporaryDirectory(prefix=f"ab_{engine}_") as td:
        tdir = Path(td)
        worker_py = tdir / "fast_worker.py"
        worker_py.write_text(
            "import bpy, json, sys\n"
            "from pathlib import Path\n"
            "cfg = json.loads(sys.argv[sys.argv.index('--') + 1])\n"
            "sc = bpy.context.scene\n"
            "eng = cfg['engine']\n"
            "if eng == 'workbench':\n"
            "    sc.render.engine = 'BLENDER_WORKBENCH'\n"
            "    sc.display.shading.light = 'MATCAP'\n"
            "    sc.display.shading.color_type = 'MATERIAL'\n"
            "    sc.display.shading.show_cavity = True\n"
            "else:\n"
            "    for cand in ('BLENDER_EEVEE', 'BLENDER_EEVEE_NEXT'):\n"
            "        try:\n"
            "            sc.render.engine = cand; break\n"
            "        except Exception:\n"
            "            pass\n"
            "    if hasattr(sc, 'eevee'):\n"
            "        if hasattr(sc.eevee, 'taa_render_samples'):\n"
            "            sc.eevee.taa_render_samples = int(cfg.get('eevee_samples', 8))\n"
            "        if hasattr(sc.eevee, 'use_raytracing'):\n"
            "            sc.eevee.use_raytracing = True\n"
            "sc.render.resolution_percentage = int(cfg['scale'])\n"
            "if hasattr(sc.render.image_settings, 'media_type'):\n"
            "    sc.render.image_settings.media_type = 'IMAGE'\n"
            "sc.render.image_settings.file_format = 'PNG'\n"
            "sc.render.image_settings.color_mode = 'RGB'\n"
            "fps = float(sc.render.fps) / max(float(sc.render.fps_base), 1e-6)\n"
            "out_d = Path(cfg['out_dir'])\n"
            "for fr in range(int(cfg['start']), int(cfg['end']) + 1, int(cfg['step'])):\n"
            "    sc.frame_set(fr)\n"
            "    sc.render.filepath = str(out_d / f'{fr:05d}.png')\n"
            "    bpy.ops.render.render(write_still=True)\n"
            "print('__AB_FPS__:' + str(fps), flush=True)\n",
            encoding="utf-8",
        )
        cfg = {
            "engine": engine,
            "start": int(start_f),
            "end": int(end_f),
            "step": max(1, int(step)),
            "scale": int(scale),
            "eevee_samples": 8,
            "out_dir": str(tdir),
        }
        res = subprocess.run(
            [blender_bin, "--factory-startup", "-b", "--python-exit-code", "7", str(blend_path), "--python", str(worker_py), "--", json.dumps(cfg)],
            capture_output=True, text=True, check=False, env=bp._worker_env(), timeout=300,
        )
        if res.returncode != 0:
            raise RuntimeError(f"Fast {engine} render failed (rc={res.returncode}):\n{(res.stderr or res.stdout)[-1200:]}")
        fps = float(fps_override or 24.0)
        for ln in res.stdout.splitlines():
            if ln.startswith("__AB_FPS__:"):
                try:
                    fps = float(ln.split(":", 1)[1].strip())
                except ValueError:
                    pass
        pngs = sorted(tdir.glob("*.png"))
        if not pngs:
            raise RuntimeError(f"Fast {engine} render produced 0 PNGs")
        _encode_video_chunk([str(p) for p in pngs], out_mp4, fps / max(1, int(step)), fast=False)
        return fps


def cmd_ab_clip(bp: Any, args: argparse.Namespace) -> int:
    """One-command labelled side-by-side comparison clip (--engine eevee|workbench|cycles) with cached prev support."""
    t0 = time.perf_counter()
    if not args.range or "-" not in str(args.range):
        raise ValueError("ab-clip requires --range START-END")
    lo_s, hi_s = str(args.range).split("-", 1)
    start_f, end_f = int(lo_s), int(hi_s)
    step = max(1, int(getattr(args, "step", 1) or 1))
    engine = str(getattr(args, "engine", "eevee") or "eevee").lower()
    scale = int(getattr(args, "scale", 100 if engine == "cycles" else 70) or 100)
    blender_bin = bp.find_blender_executable(getattr(args, "blender", None))
    out_mp4 = Path(args.out).resolve()
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    audio_p = Path(args.audio).resolve() if getattr(args, "audio", None) else None
    fps_eff = float(getattr(args, "fps", 24.0) or 24.0)

    sources: list[dict[str, Any]] = []

    def _obtain_side(src_str: str, dest_mp4: Path, save_cache_str: str | None = None) -> Path:
        p = Path(src_str).resolve()
        if not p.is_file():
            raise FileNotFoundError(f"ab-clip input not found: {p}")
        if p.suffix.lower() in (".mp4", ".mov", ".mkv", ".webm"):
            sources.append({"input": "video", "timing": "as_supplied"})
            return p
        source: dict[str, Any] = {"input": "blend", "engine": engine}
        sources.append(source)
        if engine in ("eevee", "workbench"):
            nonlocal fps_eff
            fps_eff = _render_fast_engine_clip(bp, blender_bin, p, start_f, end_f, step, scale, engine, dest_mp4, fps_eff)
        else:
            clip_args = argparse.Namespace(
                blend=str(p), blender=blender_bin, range=f"{start_f}-{end_f}", step=step,
                fps=fps_eff, scale=scale, samples=int(getattr(args, "samples", 4) or 4),
                fast=True, device=str(getattr(args, "device", "cuda") or "cuda"),
                safe_bvh=True, batch_frames=int(getattr(args, "batch_frames", 12) or 12),
                delete_frames=True, keep_recovery_frames=False, recover_oom=True, cpu_fallback=True,
                frame_timeout=180, clip_out=str(dest_mp4), out=None, audio=None,
                flush_every=12, verbose=False, json_out=False,
            )
            source.update(fast=clip_args.fast, cpu_fallback_allowed=clip_args.cpu_fallback)
            rc = cmd_clip(bp, clip_args)
            if rc != 0:
                raise RuntimeError(f"Cycles side render failed for {p} (rc={rc})")
        if save_cache_str:
            cp = Path(save_cache_str).resolve()
            cp.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dest_mp4, cp)
        return dest_mp4

    with tempfile.TemporaryDirectory(prefix="ab_clip_stack_") as td:
        troot = Path(td)
        clips: list[tuple[str, Path]] = []
        if getattr(args, "prev", None):
            prev_mp4 = _obtain_side(args.prev, troot / "prev.mp4")
            clips.append((str(getattr(args, "prev_label", "BEFORE") or "BEFORE"), prev_mp4))
        new_mp4 = _obtain_side(args.new, troot / "new.mp4", save_cache_str=getattr(args, "save_new", None))
        clips.append((str(getattr(args, "new_label", "AFTER") or "AFTER"), new_mp4))

        n_frames = len(range(start_f, end_f + 1, step))
        aud_start = max(0.0, (start_f - 1) / fps_eff)
        aud_dur = n_frames / (fps_eff / step)
        _hstack_labelled_videos(clips, out_mp4, audio_path=audio_p, audio_start_sec=aud_start, audio_dur_sec=aud_dur)

    bp._emit_result({
        "mode": "ab-clip",
        "engine": engine,
        "range": f"{start_f}-{end_f}",
        "step": step,
        "scale": scale,
        "sides": [lbl for lbl, _ in clips],
        "sources": sources,
        "out": str(out_mp4),
        "elapsed_sec": round(time.perf_counter() - t0, 3),
    })
    return 0


def cmd_choice_sheet(bp: Any, args: argparse.Namespace) -> int:
    rc = bp._relaunch_if_outside_blender(args, "choice-sheet")
    if rc is not None:
        return rc
    bpy_mod = bp._require_bpy()
    scene = bpy_mod.context.scene
    t0 = time.perf_counter()
    raw_v = json.loads(Path(args.variants).read_text(encoding="utf-8"))
    variants = raw_v.get("variants", raw_v) if isinstance(raw_v, dict) else raw_v
    if not variants:
        raise ValueError("No variants found in --variants JSON")
    args.fast = True
    settings = bp._configure_render(bpy_mod, args)
    fp = Path(bpy_mod.data.filepath) if bpy_mod.data.filepath else None
    out_dir = Path(args.out).resolve() if args.out else (bp._default_preview_base(fp) / "choices")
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
                    pngs = bp._render_frames(bpy_mod, frames, troot / f"v_{idx:02d}_{slug}")
                    vmp4 = troot / f"v_{idx:02d}_{slug}.mp4"
                    _encode_video_chunk(pngs, vmp4, fps_eff, fast=True)
                    clips.append((lbl, vmp4))
                finally:
                    undo_fn()
            clip_out = Path(args.clip_out).resolve() if args.clip_out else (out_dir / "choices.mp4")
            _hstack_labelled_videos(clips, clip_out)
        bp._emit_result({"mode": "choice-sheet-animation", "elapsed_sec": round(time.perf_counter() - t0, 3), "variants": [v.get("label") for v in variants], "clip_out": str(clip_out)})
        return 0

    frames = bp._parse_frames(args.frames) if args.frames else [int(scene.frame_current)]
    ext = ".jpg" if settings["image_format"] == "JPEG" else ".png"
    items, image_paths = [], []
    for idx, var in enumerate(variants):
        lbl = str(var.get("label", f"Option {chr(65 + idx)}"))
        slug = re.sub(r"[^A-Za-z0-9._-]+", "_", lbl).strip("_")
        for f in frames:
            scene.frame_set(f)
            undo_fn = _apply_choice_variant(bpy_mod, var)
            try:
                p = _render_single_png(bpy_mod, scene, f, out_dir / f"{idx:02d}_{slug}_f{f}{ext}")
                image_paths.append(p)
                items.append({"name": p.name, "label": lbl if len(frames) == 1 else f"{lbl} (f{f})", "params": var, "current": blender_review_html.png_data_uri(p), "path": str(p)})
            finally:
                undo_fn()
    strip_out = bp._review_strip(image_paths, args) if args.strip else None
    html_out = Path(args.html).resolve() if args.html else (out_dir / "choices.html")
    blender_review_html.write_review_html(items, html_out, title="Artistic Choice Sheet", meta={"default_grid": True})
    bp._emit_result({"mode": "choice-sheet-still", "elapsed_sec": round(time.perf_counter() - t0, 3), "strip": str(strip_out) if strip_out else None,
                     "strip_png": str(strip_out) if strip_out and strip_out.suffix.lower() == ".png" else None, "choices_html": str(html_out)})
    return 0
