"""Generalized NVIDIA FLIP perceptual visual regression gate with strict manifest freshness & integrity verification.

Works both from system Python (PIL) and inside Blender's bundled Python (OpenImageIO / bpy fallback).
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for ch in iter(lambda: fh.read(4 * 1024 * 1024), b""):
            h.update(ch)
    return h.hexdigest()


def _load_rgb01(path: Path):
    """Load RGB float32 [0..1] array using PIL, OpenImageIO, or bpy (works inside Blender batch without Pillow!)."""
    import numpy as np  # type: ignore

    try:
        from PIL import Image  # type: ignore

        return np.asarray(Image.open(path).convert("RGB"), dtype=np.float32) / 255.0
    except ImportError:
        pass
    try:
        import OpenImageIO as oiio  # type: ignore

        inp = oiio.ImageInput.open(str(path))
        if inp is None:
            raise RuntimeError(f"OpenImageIO failed to open {path}: {oiio.geterror()}")
        try:
            spec = inp.spec()
            arr = inp.read_image(format="float")
        finally:
            inp.close()
        arr = np.asarray(arr, dtype=np.float32).reshape((spec.height, spec.width, spec.nchannels))
        if spec.nchannels == 1:
            return np.repeat(arr, 3, axis=-1)
        return arr[:, :, :3].copy()
    except ImportError:
        pass
    import bpy  # type: ignore

    im = bpy.data.images.load(str(path), check_existing=False)
    try:
        im.colorspace_settings.name = "Non-Color"
        w, h = im.size[0], im.size[1]
        buf = np.empty(w * h * 4, dtype=np.float32)
        im.pixels.foreach_get(buf)
        return buf.reshape((h, w, 4))[::-1, :, :3].copy()
    finally:
        bpy.data.images.remove(im, do_unlink=True)


def _save_rgb_u8(path: Path, rgb_u8: Any) -> None:
    """Save HxWx3 uint8 RGB PNG using PIL, OpenImageIO, or bpy."""
    import numpy as np  # type: ignore

    path.parent.mkdir(parents=True, exist_ok=True)
    arr = np.ascontiguousarray(rgb_u8, dtype=np.uint8)
    try:
        from PIL import Image  # type: ignore

        Image.fromarray(arr).save(path)
        return
    except ImportError:
        pass
    try:
        import OpenImageIO as oiio  # type: ignore

        h, w, c = arr.shape
        out = oiio.ImageOutput.create(str(path))
        if out is None:
            raise RuntimeError(f"OpenImageIO failed to create {path}")
        spec = oiio.ImageSpec(w, h, c, oiio.UINT8)
        out.open(str(path), spec)
        try:
            out.write_image(arr)
        finally:
            out.close()
        return
    except ImportError:
        pass
    import bpy  # type: ignore

    h, w, _ = arr.shape
    rgba = np.ones((h, w, 4), dtype=np.float32)
    rgba[:, :, :3] = arr[::-1].astype(np.float32) / 255.0
    im = bpy.data.images.new("__Flip_Diff_Tmp__", width=w, height=h, alpha=False)
    try:
        im.colorspace_settings.name = "Non-Color"
        im.pixels.foreach_set(rgba.reshape(-1))
        im.filepath_raw = str(path)
        im.file_format = "PNG"
        im.save()
    finally:
        bpy.data.images.remove(im, do_unlink=True)


def _colormap_turbo(err):
    import numpy as np  # type: ignore

    v = np.clip(err, 0.0, 1.0)
    r = np.clip(1.5 - np.abs(4.0 * v - 3.0), 0.0, 1.0)
    g = np.clip(1.5 - np.abs(4.0 * v - 2.0), 0.0, 1.0)
    b = np.clip(1.5 - np.abs(4.0 * v - 1.0), 0.0, 1.0)
    return (np.stack([r, g, b], axis=-1) * 255.0 + 0.5).astype(np.uint8)


def compute_error_map(ref_rgb: Any, cand_rgb: Any, backend: str = "auto") -> tuple[str, str, Any]:
    """Return `(backend_name, backend_version, scalar_error_map_float32)`.

    Passes `applyMagma=False` to NVIDIA `flip_evaluator` so thresholds evaluate raw scalar FLIP
    error in [0, 1] rather than averaging Magma colormap RGB channels.
    """
    import numpy as np  # type: ignore

    if ref_rgb.shape != cand_rgb.shape:
        raise ValueError(f"Resolution mismatch: ref={ref_rgb.shape} vs cand={cand_rgb.shape}")
    if backend in ("auto", "flip"):
        try:
            import flip_evaluator as flip  # type: ignore

            err_map, _, _ = flip.evaluate(ref_rgb, cand_rgb, "LDR", applyMagma=False)
            arr = np.asarray(err_map, dtype=np.float32)
            if arr.ndim == 3:
                arr = arr[:, :, 0]
            ver = str(getattr(flip, "__version__", "installed"))
            return "nvidia-flip", ver, np.squeeze(arr).astype(np.float32)
        except Exception:
            if backend == "flip":
                raise
    l_ref = 0.2126 * ref_rgb[:, :, 0] + 0.7152 * ref_rgb[:, :, 1] + 0.0722 * ref_rgb[:, :, 2]
    l_cnd = 0.2126 * cand_rgb[:, :, 0] + 0.7152 * cand_rgb[:, :, 1] + 0.0722 * cand_rgb[:, :, 2]
    dl = np.abs(l_ref - l_cnd)
    dc = np.linalg.norm(ref_rgb - cand_rgb, axis=-1) / np.sqrt(3.0)
    gx_r = np.abs(np.diff(l_ref, axis=1, prepend=l_ref[:, :1]))
    gx_c = np.abs(np.diff(l_cnd, axis=1, prepend=l_cnd[:, :1]))
    gy_r = np.abs(np.diff(l_ref, axis=0, prepend=l_ref[:1, :]))
    gy_c = np.abs(np.diff(l_cnd, axis=0, prepend=l_cnd[:1, :]))
    dg = np.abs(gx_r - gx_c) + np.abs(gy_r - gy_c)
    return "numpy-luma-grad", "1.0", np.clip(0.45 * dl + 0.35 * dc + 0.20 * dg, 0.0, 1.0).astype(np.float32)


def _load_zones(zones_file: Path | None, preview_dir: Path) -> dict[str, list[int]]:
    if zones_file is not None:
        if not zones_file.is_file():
            raise FileNotFoundError(f"Zones file not found: {zones_file}")
        raw = json.loads(zones_file.read_text(encoding="utf-8"))
        z = raw.get("zones", raw) if isinstance(raw, dict) else {}
        return {str(k): [int(f) for f in v] for k, v in z.items() if isinstance(v, list)}
    # Include review-only frames so a mixed folder cannot silently pass a partial golden check.
    frames = sorted({int(p.stem) for pat in ("*.png", "*.jpg") for p in preview_dir.glob(pat) if p.stem.isdigit()})
    return {"all": frames} if frames else {}


def _expand_zones(zone_csv: str, zones: dict[str, list[int]]) -> list[int]:
    names = [z.strip() for z in zone_csv.split(",") if z.strip()]
    if "all" in names:
        names = list(zones.keys())
    frames: list[int] = []
    for nm in names:
        if nm not in zones:
            raise ValueError(f"Unknown zone {nm!r}. Valid zones: {', '.join(zones.keys())}")
        frames.extend(zones[nm])
    return sorted(set(frames))


def _load_render_manifest(preview_dir: Path) -> tuple[bool, dict[str, Any]]:
    mp = preview_dir / ".render-manifest.json"
    if not mp.is_file():
        return False, {}
    try:
        return True, json.loads(mp.read_text(encoding="utf-8"))
    except Exception:
        return False, {}


def read_staging_provenance(blend_path: Path | None) -> dict[str, Any]:
    """Single source of truth for `.blend` provenance & fallback `build_id` (matches `blender_preview.py`)."""
    if blend_path is None or not blend_path.is_file():
        return {}
    st = blend_path.stat()
    info: dict[str, Any] = {
        "path": str(blend_path.resolve()),
        "size": st.st_size,
        "mtime_ns": st.st_mtime_ns,
    }
    prov_p = blend_path.with_suffix(".provenance.json")
    if prov_p.is_file():
        try:
            prov = json.loads(prov_p.read_text(encoding="utf-8"))
            for k in ("build_id", "mode", "bvh_scope"):
                if prov.get(k):
                    info[k] = prov[k]
        except Exception:
            pass
    if "build_id" not in info:
        info["build_id"] = hashlib.sha1(f"{st.st_size}:{st.st_mtime_ns}".encode("ascii")).hexdigest()[:12]
    return info


def validate_frame_freshness(
    frame: int,
    c_path: Path,
    has_manifest: bool,
    rm_frames: dict[str, Any],
    staging_info: dict[str, Any],
    *,
    golden_meta_entry: dict[str, Any] | None = None,
    require_blend: bool = False,
) -> list[str]:
    """Fail-closed freshness, PNG SHA-256, & settings-hash validator shared across `bless`, `check`, and `qa-brief`."""
    reasons: list[str] = []
    if not has_manifest:
        reasons.append("missing .render-manifest.json (re-render via blender_preview.py or pass --allow-stale)")
        return reasons
    rm_f = rm_frames.get(str(frame))
    if not isinstance(rm_f, dict):
        reasons.append("frame missing from .render-manifest.json")
        return reasons
    if not rm_f.get("build_id"):
        reasons.append("manifest entry missing build_id")
    if not rm_f.get("settings_hash"):
        reasons.append("manifest entry missing settings_hash")
    # Only QA accepts JPEG candidates. Golden comparisons still require the PNG hash.
    kind = "jpeg" if c_path.suffix.lower() == ".jpg" else "png"
    digest = rm_f.get(f"{kind}_sha256")
    if not digest:
        reasons.append(f"manifest entry missing {kind}_sha256 (re-render via blender_preview.py or pass --allow-stale)")
    else:
        actual_c_sha = _sha256_file(c_path)
        if actual_c_sha != str(digest):
            reasons.append(f"candidate {kind.upper()} SHA-256 mismatch ({actual_c_sha[:12]} != manifest {str(digest)[:12]})")

    eff_staging = staging_info
    if not eff_staging and rm_f.get("blend_path"):
        cand_bp = Path(str(rm_f["blend_path"]))
        if cand_bp.is_file():
            eff_staging = read_staging_provenance(cand_bp)
        else:
            reasons.append(f"recorded blend_path no longer exists on disk: {cand_bp}")
    if require_blend and not eff_staging:
        reasons.append("no live .blend provenance available to verify freshness (pass --blend <scene.blend>)")

    if eff_staging:
        if eff_staging.get("build_id") and rm_f.get("build_id") and str(rm_f["build_id"]) != str(eff_staging["build_id"]):
            reasons.append(f"build_id mismatch ({rm_f['build_id']} != {eff_staging['build_id']})")
        if eff_staging.get("mtime_ns") and rm_f.get("blend_mtime_ns") and int(rm_f["blend_mtime_ns"]) != int(eff_staging["mtime_ns"]):
            reasons.append(f"blend_mtime_ns mismatch ({rm_f['blend_mtime_ns']} != {eff_staging['mtime_ns']})")
        elif eff_staging.get("mtime_ns") and c_path.stat().st_mtime_ns < int(eff_staging["mtime_ns"]):
            reasons.append("candidate PNG older than staging .blend")

    if golden_meta_entry is not None:
        g_sh = golden_meta_entry.get("settings_hash")
        c_sh = rm_f.get("settings_hash")
        if not g_sh or not c_sh:
            reasons.append(f"render settings_hash unverified (candidate={c_sh!r}, golden={g_sh!r})")
        elif str(g_sh) != str(c_sh):
            reasons.append(f"render settings_hash mismatch ({c_sh} != golden {g_sh})")
    return reasons


def run_bless(args: Any) -> dict[str, Any]:
    preview_dir = Path(args.preview_dir).resolve()
    golden_dir = Path(args.golden_dir).resolve()
    diff_dir = Path(args.diff_dir).resolve() if getattr(args, "diff_dir", None) else (preview_dir.parent / "diffs")
    zones_file = Path(args.zones_file).resolve() if getattr(args, "zones_file", None) else None
    zones = _load_zones(zones_file, preview_dir)

    golden_dir.mkdir(parents=True, exist_ok=True)
    if getattr(args, "frames", None):
        frames = sorted(set(int(x) for x in args.frames.split(",") if x.strip()))
    else:
        frames = _expand_zones(getattr(args, "zones", "all") or "all", zones)

    has_manifest, render_manifest = _load_render_manifest(preview_dir)
    rm_frames = render_manifest.get("frames", {})
    blend_path = Path(args.blend).resolve() if getattr(args, "blend", None) else None
    if blend_path is not None and not blend_path.is_file():
        raise FileNotFoundError(f"Staging .blend not found: {blend_path}")
    staging_info = read_staging_provenance(blend_path)
    check_freshness = not bool(getattr(args, "allow_stale", False))

    manifest_path = golden_dir.parent / "manifest.json"
    prev_meta = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
    frame_meta: dict[str, Any] = dict(prev_meta.get("frame_meta", {}))

    blessed: list[int] = []
    missing: list[int] = []
    stale_rejected: list[dict[str, Any]] = []
    cleared_diffs: list[str] = []

    # Atomic pre-flight: validate ALL requested frames BEFORE copying or overwriting ANY golden!
    valid_sources: list[tuple[int, Path]] = []
    for f in frames:
        src = preview_dir / f"{f}.png"
        if not src.is_file():
            missing.append(f)
            continue
        if check_freshness:
            stale = validate_frame_freshness(f, src, has_manifest, rm_frames, staging_info)
            if stale:
                stale_rejected.append({"frame": f, "reasons": stale})
                continue
        valid_sources.append((f, src))

    if missing or stale_rejected or not valid_sources:
        return {
            "mode": "golden-flip-bless",
            "passed": False,
            "blessed_count": 0,
            "blessed_frames": [],
            "missing_frames": missing,
            "stale_rejected": stale_rejected,
            "cleared_stale_diffs": [],
            "golden_dir": str(golden_dir),
            "manifest": str(manifest_path),
            "error": "Atomic pre-flight failed; no goldens were modified",
        }

    for f, src in valid_sources:
        dst = golden_dir / f"{f}.png"
        shutil.copy2(src, dst)
        blessed.append(f)
        rm_f = rm_frames.get(str(f), {})
        frame_meta[str(f)] = {
            "sha256": _sha256_file(dst),
            "settings_hash": rm_f.get("settings_hash"),
            "build_id": rm_f.get("build_id") or staging_info.get("build_id"),
            "blend_mtime_ns": rm_f.get("blend_mtime_ns") or staging_info.get("mtime_ns"),
        }
        stale_diff = diff_dir / f"flip_{f}.png"
        if stale_diff.is_file():
            stale_diff.unlink()
            cleared_diffs.append(stale_diff.name)

    if getattr(args, "zones", "") == "all" and not getattr(args, "frames", None) and not stale_rejected and not missing and diff_dir.is_dir():
        for stale_p in diff_dir.glob("flip_*.png"):
            stale_p.unlink()
            if stale_p.name not in cleared_diffs:
                cleared_diffs.append(stale_p.name)

    meta = {
        "schema": "blender-golden-flip/v3",
        "blessed_frames": sorted(int(p.stem) for p in golden_dir.glob("*.png") if p.stem.isdigit()),
        "last_blessed": blessed,
        "zones": zones,
        "staging": staging_info,
        "frame_meta": frame_meta,
    }
    manifest_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    passed = (len(blessed) > 0) and (len(missing) == 0) and (len(stale_rejected) == 0)
    return {
        "mode": "golden-flip-bless",
        "passed": passed,
        "blessed_count": len(blessed),
        "blessed_frames": blessed,
        "missing_frames": missing,
        "stale_rejected": stale_rejected,
        "cleared_stale_diffs": sorted(cleared_diffs),
        "golden_dir": str(golden_dir),
        "manifest": str(manifest_path),
    }


def run_check(args: Any) -> dict[str, Any]:
    import numpy as np  # type: ignore

    preview_dir = Path(args.preview_dir).resolve()
    golden_dir = Path(args.golden_dir).resolve()
    diff_dir = Path(args.diff_dir).resolve() if getattr(args, "diff_dir", None) else (preview_dir.parent / "diffs")
    diff_dir.mkdir(parents=True, exist_ok=True)
    zones_file = Path(args.zones_file).resolve() if getattr(args, "zones_file", None) else None
    manifest_path = golden_dir.parent / "manifest.json"
    golden_meta = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
    g_frame_meta = golden_meta.get("frame_meta", {})

    if zones_file is None:
        if isinstance(golden_meta.get("zones"), dict) and golden_meta["zones"] and not (
            list(golden_meta["zones"].keys()) == ["all"] and not golden_meta["zones"]["all"]
        ):
            zones = {str(k): [int(x) for x in v] for k, v in golden_meta["zones"].items()}
        elif golden_meta.get("blessed_frames"):
            zones = {"all": sorted(set(int(x) for x in golden_meta["blessed_frames"]))}
        elif g_frame_meta:
            zones = {"all": sorted(int(k) for k in g_frame_meta.keys() if str(k).isdigit())}
        else:
            zones = _load_zones(None, preview_dir)
    else:
        zones = _load_zones(zones_file, preview_dir)

    has_manifest, render_manifest = _load_render_manifest(preview_dir)
    rm_frames = render_manifest.get("frames", {})
    blend_path = Path(args.blend).resolve() if getattr(args, "blend", None) else None
    if blend_path is not None and not blend_path.is_file():
        raise FileNotFoundError(f"Staging .blend not found: {blend_path}")
    staging_info = read_staging_provenance(blend_path)
    check_freshness = not bool(getattr(args, "allow_stale", False))

    if getattr(args, "frames", None):
        frames = sorted(set(int(x) for x in args.frames.split(",") if x.strip()))
    else:
        excluded = set(_expand_zones(args.exclude_zones, zones)) if getattr(args, "exclude_zones", "") else set()
        target_zones = _expand_zones(getattr(args, "zones", "all") or "all", zones)
        frames = [f for f in target_zones if f not in excluded]

    req_backend = getattr(args, "backend", "auto") or "auto"
    max_mean = float(getattr(args, "max_mean", 0.045))
    max_p95 = float(getattr(args, "max_p95", 0.14))
    raw_np_mean = getattr(args, "numpy_max_mean", None)
    raw_np_p95 = getattr(args, "numpy_max_p95", None)
    np_max_mean = float(raw_np_mean) if raw_np_mean is not None else round(max_mean * 0.65, 6)
    np_max_p95 = float(raw_np_p95) if raw_np_p95 is not None else round(max_p95 * 0.70, 6)

    results: list[dict[str, Any]] = []
    failed = False
    compared_count = 0
    used_backend = "none"
    used_ver = ""
    allow_missing_golden = bool(getattr(args, "allow_missing_golden", False))
    allow_unverified_golden = bool(getattr(args, "allow_unverified_golden", False))
    has_golden_manifest = manifest_path.is_file()
    oom_recovered_frames: list[int] = []

    for f in frames:
        g_path = golden_dir / f"{f}.png"
        c_path = preview_dir / f"{f}.png"
        if not g_path.exists():
            results.append({"frame": f, "status": "NO_GOLDEN"})
            if not allow_missing_golden:
                failed = True
            continue
        if not c_path.exists():
            results.append({"frame": f, "status": "MISSING_CANDIDATE"})
            failed = True
            continue

        g_fm = g_frame_meta.get(str(f)) if isinstance(g_frame_meta.get(str(f)), dict) else None
        if not has_golden_manifest or not g_fm or not g_fm.get("sha256"):
            if not allow_unverified_golden:
                failed = True
                results.append({
                    "frame": f,
                    "status": "GOLDEN_UNVERIFIED",
                    "reasons": ["missing golden manifest.json or recorded sha256 (re-bless or pass --allow-unverified-golden)"],
                })
                continue
        else:
            actual_g_sha = _sha256_file(g_path)
            if actual_g_sha != str(g_fm["sha256"]):
                failed = True
                results.append({"frame": f, "status": "GOLDEN_TAMPERED", "reasons": [f"golden SHA-256 mismatch ({actual_g_sha[:12]} != {str(g_fm['sha256'])[:12]})"]})
                continue

        if check_freshness:
            stale_reasons = validate_frame_freshness(
                f, c_path, has_manifest, rm_frames, staging_info,
                golden_meta_entry=(g_fm if not allow_unverified_golden else None),
            )
            if stale_reasons:
                failed = True
                results.append({"frame": f, "status": "STALE_OR_MISMATCH", "reasons": stale_reasons})
                continue
        if isinstance(rm_frames.get(str(f)), dict) and rm_frames[str(f)].get("recovered_from_oom"):
            oom_recovered_frames.append(f)

        ref = _load_rgb01(g_path)
        cnd = _load_rgb01(c_path)
        if ref.shape != cnd.shape:
            failed = True
            results.append({"frame": f, "status": "SHAPE_MISMATCH", "golden_shape": list(ref.shape), "candidate_shape": list(cnd.shape)})
            continue

        used_backend, used_ver, err = compute_error_map(ref, cnd, backend=req_backend)
        compared_count += 1
        mean_e = float(err.mean())
        p95_e = float(np.percentile(err, 95))
        max_e = float(err.max())
        eff_mean = max_mean if used_backend == "nvidia-flip" else np_max_mean
        eff_p95 = max_p95 if used_backend == "nvidia-flip" else np_max_p95
        ok = (mean_e <= eff_mean) and (p95_e <= eff_p95)
        diff_out = diff_dir / f"flip_{f}.png"
        if (not ok) or getattr(args, "save_all_diffs", False):
            _save_rgb_u8(diff_out, _colormap_turbo(err))
        elif diff_out.is_file():
            diff_out.unlink()
        if not ok:
            failed = True
        results.append({
            "frame": f,
            "status": "PASS" if ok else "FAIL",
            "mean": round(mean_e, 5),
            "p95": round(p95_e, 5),
            "max": round(max_e, 5),
            "diff_png": str(diff_out) if diff_out.exists() else None,
        })

    if compared_count == 0:
        failed = True

    failed_frames = [
        r["frame"] for r in results
        if r["status"] != "PASS" and not (allow_missing_golden and r["status"] == "NO_GOLDEN")
    ]
    report = {
        "schema": "blender-golden-flip-report/v3",
        "mode": "golden-flip-check",
        "backend": used_backend,
        "backend_version": used_ver,
        "thresholds": {
            "max_mean": max_mean if used_backend == "nvidia-flip" else np_max_mean,
            "max_p95": max_p95 if used_backend == "nvidia-flip" else np_max_p95,
        },
        "passed": (not failed) and (compared_count > 0),
        "checked": len(results),
        "compared": compared_count,
        "failed_frames": failed_frames,
        "oom_recovered_frames": oom_recovered_frames,
        "error": "No frames compared (0 checked)" if compared_count == 0 else None,
        "results": results,
    }
    out_p = Path(args.out).resolve() if getattr(args, "out", None) else (diff_dir / "golden_flip_report.json")
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
