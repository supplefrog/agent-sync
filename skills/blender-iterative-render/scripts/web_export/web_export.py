#!/usr/bin/env python3
"""
Signal 7 (v3): Game-Engine Tiling UV0 PBR + UV2 Cycles GI Lightmap + 60-144 FPS Three.js WebGL2 Export CLI.

Dual-mode Python host / Blender 5.3+ worker CLI that converts any photoreal
Blender `.blend` master (strictly read-only, SHA-256 verified) into a
self-contained, high-sharpness playable Three.js WebGL2 walkthrough with:
  - High-Frequency Tiling UV0 PBR Extraction (--tiling-pbr, default ON):
    Preserves repeating UV0 coordinates, Mapping/VectorMath tiling transforms
    (KHR_texture_transform), and crisp 1K-2K BaseColor + Normal + Roughness +
    Metallic + Emission + Alpha textures directly instead of collapsing big
    walls & roads onto blurry unique Smart-UV atlases. Supports optional
    --material-overrides <json> for swapping in seamless PBR texture sets.
  - Separate Low-Frequency UV2 (TEXCOORD_1) Cycles GI Lightmap + AO Baking:
    Bakes Cycles AO (glTF occlusionTexture on TEXCOORD_1) and HDR-normalized
    Diffuse/Indirect GI lightmaps (`lightmaps/lm_*.png`) plus world-space wet
    floor puddle masks (`lightmaps/puddle_*.png`) onto non-overlapping UV2.
  - Bulletproof Alpha-Masked Decals & Fences:
    Detects alpha-linked / Transparent-mixed / decal / chainlink materials,
    packs RGB+Alpha cleanly, preserves alphaMode MASK (alphaCutoff=0.35) or
    BLEND with DoubleSide, and never bakes alpha materials opaque.
  - Non-Shredding Architectural Skyline LODs:
    Uses planar DISSOLVE decimation on far architectural walls/boxes so
    distant silhouettes stay crisp and solid (zero Swiss-cheese collapse).
  - Real-Time Planar Wet-Road Reflections + Restrained AgX Viewer (`index.html`).

Usage:
  python web_export.py --blend <in.blend> --out <outdir> [options]
"""

from __future__ import annotations

import argparse
import fnmatch
import functools
import hashlib
import http.server
import json
import math
import mimetypes
import os
import re
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


CDN_THREE_VERSION = "0.187.0"
DEFAULT_VENDOR_REQUIRED = (
    "build/three.module.js",
    "build/three.core.js",
    "examples/jsm/loaders/GLTFLoader.js",
    "examples/jsm/loaders/DRACOLoader.js",
    "examples/jsm/libs/draco/gltf/draco_decoder.wasm",
)


# ---------------------------------------------------------------------------
# Shared Utilities (Host + Worker)
# ---------------------------------------------------------------------------

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read_png_dimensions(path: Path) -> tuple[int, int] | None:
    """Read PNG (width, height) from IHDR without requiring Pillow."""
    try:
        with path.open("rb") as fh:
            header = fh.read(24)
        if len(header) >= 24 and header[:8] == b"\x89PNG\r\n\x1a\n" and header[12:16] == b"IHDR":
            w, h = struct.unpack(">II", header[16:24])
            return int(w), int(h)
    except OSError:
        pass
    try:
        from PIL import Image  # type: ignore
        with Image.open(path) as im:
            return int(im.width), int(im.height)
    except Exception:
        return None


def safe_slug(name: str, max_len: int = 48) -> str:
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("_.")
    return (slug or "mesh")[:max_len]


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="web_export.py",
        description="Export a photoreal Blender 5.3+ .blend scene to a Cycles-baked, Draco-compressed glTF + 60 FPS Three.js WebGL2 walkthrough.",
    )
    p.add_argument("--blend", required=True, help="Input .blend file (never modified).")
    p.add_argument("--out", required=True, help="Output directory for scene.glb, scene_meta.json, index.html, etc.")
    p.add_argument("--target-tris", type=int, default=250_000, help="Target max total triangles for real-time WebGL2 (default: 250000).")
    p.add_argument("--max-obj-tris", type=int, default=15_000, help="Per-object triangle threshold before proportional DECIMATE (default: 15000).")
    p.add_argument("--bake-lightmap", action="store_true", help="Bake Cycles AO (and optional diffuse/combined GI lightmap) onto UV_Lightmap.")
    p.add_argument(
        "--bake-mode",
        choices=("ao", "indirect", "diffuse", "combined"),
        default="ao",
        help="Cycles bake mode when --bake-lightmap is enabled: 'ao' (packed glTF occlusionTexture), 'indirect' (AO + indirect GI lightmap), 'diffuse' (AO + direct+indirect lightmap), or 'combined' (AO + combined GI lightmap). Default: ao.",
    )
    pbr_grp = p.add_mutually_exclusive_group()
    pbr_grp.add_argument("--bake-pbr", dest="bake_pbr", action="store_true", help="Auto-bake pure procedural Blender shaders (BaseColor/Roughness/Normal/Metallic) to glTF-native PBR textures (default: ON when --bake-lightmap is set).")
    pbr_grp.add_argument("--no-bake-pbr", dest="bake_pbr", action="store_false", help="Disable procedural PBR shader baking.")
    p.set_defaults(bake_pbr=None)
    tiling_grp = p.add_mutually_exclusive_group()
    tiling_grp.add_argument("--tiling-pbr", dest="tiling_pbr", action="store_true", help="Preserve repeating UV0 coordinates & crisp 1K-2K TEX_IMAGE PBR maps on wrapped/weathered architectural & prop materials instead of collapsing to unique Smart-UV bakes (default: ON).")
    tiling_grp.add_argument("--no-tiling-pbr", dest="tiling_pbr", action="store_false", help="Disable UV0 tiling PBR extraction and fall back to unique Smart-UV baking.")
    p.set_defaults(tiling_pbr=True)
    p.add_argument("--material-overrides", default=None, help="Optional JSON file specifying seamless PBR texture overrides per material name/pattern.")
    p.add_argument("--bake-pbr-max", type=int, default=48, help="Max hero/near pure-procedural materials baked at full resolution (near hero materials always keep >=512px + normals). Default: 48.")
    p.add_argument("--bake-size", type=int, default=1024, help="Max UV2 lightmap / baked procedural PBR resolution in pixels (default: 1024).")
    p.add_argument("--bake-samples", type=int, default=16, help="Cycles samples for UV2 AO/GI lightmap baking (default: 16).")
    p.add_argument("--bake-max-meshes", type=int, default=32, help="Max hero static near meshes to bake UV2 AO/GI lightmaps for (default: 32).")
    merge_grp = p.add_mutually_exclusive_group()
    merge_grp.add_argument("--merge-by-material", dest="merge_by_material", action="store_true", help="Batch-merge static meshes by (zone, material) to collapse draw calls to <250 (default: ON).")
    merge_grp.add_argument("--no-merge-by-material", dest="merge_by_material", action="store_false", help="Disable static mesh merging by material.")
    p.set_defaults(merge_by_material=True)
    p.add_argument("--near-radius", type=float, default=35.0, help="Hero-near distance radius (meters from CAM_Hero) separating foreground yard from distant skyline for LOD, baking, and shadows (default: 35.0).")
    p.add_argument("--max-light-watts", type=float, default=2500.0, help="Drop oversized non-sun Cycles fill/bounce cheat lights exceeding this energy in Watts (default: 2500).")
    p.add_argument("--tex-max", type=int, default=1024, help="Max width/height for material textures packed into .glb (default: 1024).")
    p.add_argument("--env-size", type=int, default=1024, help="Max width of extracted equirectangular env.hdr (default: 1024 -> 1024x512).")
    p.add_argument("--device", default="CPU", choices=("OPTIX", "CUDA", "CPU", "optix", "cuda", "cpu"), help="Cycles bake compute device: OPTIX, CUDA, or CPU (default: CPU).")
    p.add_argument("--threads", type=int, default=0, help="Blender CPU thread limit (0 = Blender auto; e.g. 2 for low-impact CPU runs).")
    draco_grp = p.add_mutually_exclusive_group()
    draco_grp.add_argument("--draco", dest="draco", action="store_true", help="Enable Draco mesh compression in exported .glb (default: enabled).")
    draco_grp.add_argument("--no-draco", dest="draco", action="store_false", help="Disable Draco mesh compression.")
    p.set_defaults(draco=True)
    p.add_argument("--image-format", choices=("WEBP", "JPEG", "AUTO"), default="WEBP", help="glTF embedded texture format (default: WEBP with AUTO fallback).")
    p.add_argument("--camera", default="CAM_Hero", help="Primary hero camera name in .blend (default: CAM_Hero; falls back to scene.camera).")
    p.add_argument("--alt-camera", default="CAM_Alt", help="Optional elevated/alternate camera name (default: CAM_Alt).")
    p.add_argument("--ref-render", default=None, help="Optional reference Cycles PNG copied into output for live Split-Wipe comparison (W).")
    p.add_argument("--blender", default=None, help="Explicit path to Blender 5.3+ executable.")
    p.add_argument("--vendor-dir", default=None, help="Path to local Three.js web runtime directory.")
    p.add_argument("--cdn", action="store_true", help="Force CDN importmap instead of bundling local vendor/three.")
    p.add_argument("--serve", action="store_true", help="Start a local HTTP server for the exported directory after export completes.")
    p.add_argument("--port", type=int, default=8080, help="Port for --serve (default: 8080).")
    p.add_argument("--_worker", action="store_true", help=argparse.SUPPRESS)
    return p


# ---------------------------------------------------------------------------
# Host Mode (Standard Python Orchestrator)
# ---------------------------------------------------------------------------

def find_blender_executable(explicit: str | None = None) -> Path:
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env_bin = os.environ.get("BLENDER_BIN") or os.environ.get("BLENDER_EXE")
    if env_bin:
        candidates.append(Path(env_bin))
    which_bin = shutil.which("blender")
    if which_bin:
        candidates.append(Path(which_bin))

    if os.name == "nt":
        bf_root = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Blender Foundation"
        if bf_root.is_dir():
            def _ver_key(p: Path) -> tuple[int, ...]:
                nums = [int(x) for x in re.findall(r"\d+", p.parent.name)]
                return tuple(nums) if nums else (0,)
            found = sorted(bf_root.glob("Blender */blender.exe"), key=_ver_key, reverse=True)
            candidates.extend(found)
    else:
        for p in (
            Path("/Applications/Blender.app/Contents/MacOS/Blender"),
            Path("/usr/local/bin/blender"),
            Path("/usr/bin/blender"),
        ):
            candidates.append(p)

    for cand in candidates:
        if cand and cand.is_file():
            return cand.resolve()

    raise FileNotFoundError(
        "Could not locate Blender 5.3+ executable. Pass --blender <path> or set BLENDER_BIN."
    )


def find_local_three_runtime(explicit: str | None = None) -> Path | None:
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env_dir = os.environ.get("AGENT_SYNC_WEB_RUNTIME")
    if env_dir:
        p = Path(env_dir)
        candidates.append(p / "three" if (p / "three").is_dir() else p)
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        candidates.append(Path(local_app) / "agent-sync" / "web-runtime" / "three")
    xdg_data = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    candidates.append(Path(xdg_data) / "agent-sync" / "web-runtime" / "three")

    for cand in candidates:
        if cand.is_dir() and all((cand / rel).is_file() for rel in DEFAULT_VENDOR_REQUIRED):
            return cand.resolve()
    return None


def bundle_viewer(
    outdir: Path,
    title: str,
    vendor_dir: str | None,
    force_cdn: bool,
) -> dict[str, Any]:
    template_path = Path(__file__).with_name("viewer_template.html")
    if not template_path.is_file():
        raise FileNotFoundError(f"Missing viewer template alongside web_export.py: {template_path}")

    local_runtime = None if force_cdn else find_local_three_runtime(vendor_dir)
    if local_runtime is not None:
        dest_vendor = outdir / "vendor" / "three"
        if dest_vendor.exists():
            shutil.rmtree(dest_vendor)
        shutil.copytree(local_runtime, dest_vendor)
        import_map = {
            "imports": {
                "three": "./vendor/three/build/three.module.js",
                "three/addons/": "./vendor/three/examples/jsm/",
            }
        }
        draco_path = "./vendor/three/examples/jsm/libs/draco/gltf/"
        vendor_mode = "local"
        vendor_source = str(local_runtime)
    else:
        base = f"https://cdn.jsdelivr.net/npm/three@{CDN_THREE_VERSION}"
        import_map = {
            "imports": {
                "three": f"{base}/build/three.module.js",
                "three/addons/": f"{base}/examples/jsm/",
            }
        }
        draco_path = f"{base}/examples/jsm/libs/draco/gltf/"
        vendor_mode = "cdn"
        vendor_source = base

    safe_title = (
        title.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    html = template_path.read_text(encoding="utf-8")
    html = html.replace("__TITLE__", safe_title)
    html = html.replace("__IMPORT_MAP__", json.dumps(import_map, indent=4))
    html = html.replace("__DRACO_PATH__", draco_path)

    index_path = outdir / "index.html"
    index_path.write_text(html, encoding="utf-8")
    return {
        "index_html": str(index_path),
        "vendor_mode": vendor_mode,
        "vendor_source": vendor_source,
    }


def serve_directory(outdir: Path, port: int = 8080) -> None:
    """Serve exported WebGL2 walkthrough with proper WASM/GLB/WebP MIME types."""
    mimetypes.add_type("application/wasm", ".wasm")
    mimetypes.add_type("model/gltf-binary", ".glb")
    mimetypes.add_type("image/webp", ".webp")
    mimetypes.add_type("application/octet-stream", ".hdr")
    mimetypes.add_type("text/javascript", ".js")
    mimetypes.add_type("text/javascript", ".mjs")

    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(outdir))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    url = f"http://127.0.0.1:{port}/index.html"
    print(f"[web_export] Serving {outdir} at {url} (Ctrl+C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


def run_host(args: argparse.Namespace) -> int:
    t0 = time.perf_counter()
    blend_path = Path(args.blend).expanduser().resolve()
    if not blend_path.is_file():
        raise FileNotFoundError(f"Input .blend file not found: {blend_path}")

    outdir = Path(args.out).expanduser().resolve()
    outdir.mkdir(parents=True, exist_ok=True)

    sha_before = sha256_file(blend_path)
    blender_exe = find_blender_executable(args.blender)

    cmd = [
        str(blender_exe),
        "--background",
        "--factory-startup",
    ]
    if args.threads and args.threads > 0:
        cmd.extend(["--threads", str(args.threads)])
    cmd.extend([
        "--python-exit-code", "1",
        "--python", str(Path(__file__).resolve()),
        "--",
        "--_worker",
        "--blend", str(blend_path),
        "--out", str(outdir),
        "--target-tris", str(args.target_tris),
        "--max-obj-tris", str(args.max_obj_tris),
        "--bake-mode", args.bake_mode,
        "--bake-pbr-max", str(args.bake_pbr_max),
        "--bake-size", str(args.bake_size),
        "--bake-samples", str(args.bake_samples),
        "--bake-max-meshes", str(args.bake_max_meshes),
        "--near-radius", str(args.near_radius),
        "--max-light-watts", str(args.max_light_watts),
        "--tex-max", str(args.tex_max),
        "--env-size", str(args.env_size),
        "--device", args.device.upper(),
        "--threads", str(args.threads),
        "--image-format", args.image_format,
        "--camera", args.camera,
        "--alt-camera", args.alt_camera,
    ])
    if args.bake_lightmap:
        cmd.append("--bake-lightmap")
    bake_pbr_eff = bool(args.bake_lightmap) if args.bake_pbr is None else bool(args.bake_pbr)
    cmd.append("--bake-pbr" if bake_pbr_eff else "--no-bake-pbr")
    cmd.append("--tiling-pbr" if args.tiling_pbr else "--no-tiling-pbr")
    if args.material_overrides:
        override_path = Path(args.material_overrides).expanduser().resolve()
        if not override_path.is_file():
            raise FileNotFoundError(f"Material overrides JSON not found: {override_path}")
        cmd.extend(["--material-overrides", str(override_path)])
    cmd.append("--merge-by-material" if args.merge_by_material else "--no-merge-by-material")
    cmd.append("--draco" if args.draco else "--no-draco")

    print(
        f"[web_export] Launching Blender worker: {blender_exe.name} "
        f"(device={args.device.upper()}, draco={args.draco}, bake_lm={args.bake_lightmap}[{args.bake_mode}], "
        f"tiling_pbr={args.tiling_pbr}, bake_pbr={bake_pbr_eff}, merge={args.merge_by_material})"
    )
    proc = subprocess.run(cmd, check=False)
    sha_after = sha256_file(blend_path)
    if sha_before != sha_after:
        raise RuntimeError(
            f"SAFETY VIOLATION: Source .blend SHA-256 changed! before={sha_before} after={sha_after}"
        )
    if proc.returncode != 0:
        raise RuntimeError(f"Blender worker exited with code {proc.returncode}")

    meta_path = outdir / "scene_meta.json"
    if not meta_path.is_file():
        raise RuntimeError(f"Blender worker did not produce {meta_path}")

    meta = json.loads(meta_path.read_text(encoding="utf-8"))

    # Copy optional Cycles reference render for Split-Wipe comparison
    if args.ref_render:
        ref_src = Path(args.ref_render).expanduser().resolve()
        if not ref_src.is_file():
            raise FileNotFoundError(f"Reference render not found: {ref_src}")
        ref_ext = ref_src.suffix.lower() or ".png"
        ref_name = f"ref_hero{ref_ext}"
        ref_dst = outdir / ref_name
        if ref_src != ref_dst:
            shutil.copy2(ref_src, ref_dst)
        dims = read_png_dimensions(ref_dst)
        meta["ref_render"] = {
            "file": ref_name,
            "source_name": ref_src.name,
            "width": dims[0] if dims else None,
            "height": dims[1] if dims else None,
        }

    # Bundle viewer HTML + local Three.js vendor runtime (or CDN fallback)
    viewer_info = bundle_viewer(
        outdir=outdir,
        title=f"{blend_path.stem} — WebGL2 Walkthrough",
        vendor_dir=args.vendor_dir,
        force_cdn=args.cdn,
    )

    elapsed = round(time.perf_counter() - t0, 2)
    meta["source_blend"] = {
        "name": blend_path.name,
        "sha256": sha_after,
        "immutable_verified": True,
    }
    meta["viewer"] = {
        "index_file": "index.html",
        "vendor_mode": viewer_info["vendor_mode"],
        "three_version": CDN_THREE_VERSION,
    }
    meta["export_duration_s"] = elapsed
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    glb_size_mb = meta.get("stats", {}).get("glb_bytes", 0) / (1024 * 1024)
    st = meta["stats"]
    bk = meta.get("bake", {})
    print(
        f"[web_export] Done in {elapsed:.2f}s | "
        f"tris={st['exported_triangles']:,} (raw~{st['raw_triangles_est']:,}) | "
        f"meshes={st['mesh_objects']} (pre-merge {st.get('pre_merge_mesh_objects', st['mesh_objects'])}) | "
        f"tiling_uv0={bk.get('tiling_extracted_count', 0)} pbr_baked={bk.get('pbr_baked_count', 0)} "
        f"uv2_lm={bk.get('baked_meshes', 0)} reflectors={len(meta.get('planar_reflectors', []))} | "
        f"glb={glb_size_mb:.2f} MB | vendor={viewer_info['vendor_mode']} | SHA-256 verified"
    )
    print(f'[web_export] Serve locally: python -m http.server --directory "{outdir}" 8000')

    if args.serve:
        serve_directory(outdir, args.port)
    return 0


# ---------------------------------------------------------------------------
# Blender 5.3+ Worker Mode
# ---------------------------------------------------------------------------

def run_worker(args: argparse.Namespace) -> int:
    import bpy  # type: ignore
    import numpy as np  # type: ignore
    from mathutils import Matrix, Vector  # type: ignore

    blend_path = Path(args.blend).resolve()
    outdir = Path(args.out).resolve()
    outdir.mkdir(parents=True, exist_ok=True)

    # Open strictly read-only in memory — NEVER call save_mainfile anywhere!
    bpy.ops.wm.open_mainfile(filepath=str(blend_path), load_ui=False)
    scene = bpy.context.scene
    device = args.device.upper()

    # Exact Blender Z-up -> glTF / Three.js Y-up basis rotation Rx(-90 deg)
    M_YUP = Matrix((
        (1.0, 0.0, 0.0, 0.0),
        (0.0, 0.0, 1.0, 0.0),
        (0.0, -1.0, 0.0, 0.0),
        (0.0, 0.0, 0.0, 1.0),
    ))

    def vec_yup(v: Vector) -> list[float]:
        return [float(v.x), float(v.z), float(-v.y)]

    def configure_cycles(dev: str, threads: int) -> str:
        scene.render.engine = "CYCLES"
        if threads and threads > 0:
            scene.render.threads_mode = "FIXED"
            scene.render.threads = threads
        if dev == "CPU":
            scene.cycles.device = "CPU"
            try:
                prefs = bpy.context.preferences.addons["cycles"].preferences
                prefs.compute_device_type = "NONE"
            except Exception:
                pass
            return "CPU"

        # OPTIX / CUDA requested explicitly
        try:
            prefs = bpy.context.preferences.addons["cycles"].preferences
            prefs.compute_device_type = dev
            prefs.get_devices()
            gpu_found = False
            for d in prefs.devices:
                if d.type == dev:
                    d.use = True
                    gpu_found = True
                else:
                    d.use = False
            if gpu_found:
                scene.cycles.device = "GPU"
                return dev
        except Exception as exc:
            print(f"[web_export] WARN: Failed to initialize Cycles {dev}, falling back to CPU: {exc}")
        scene.cycles.device = "CPU"
        return "CPU"

    active_device = configure_cycles(device, args.threads)

    # --- 1. Capture exact original camera, sun, and color management metadata ---
    def extract_camera(cam_obj) -> dict[str, Any] | None:
        if cam_obj is None or cam_obj.type != "CAMERA":
            return None
        cam = cam_obj.data
        m_world = cam_obj.matrix_world.copy()
        m_g = M_YUP @ m_world
        loc_g, rot_g, _ = m_g.decompose()
        # Camera looks along local -Z, up is local +Y
        fwd_b = (m_world.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized()
        up_b = (m_world.to_3x3() @ Vector((0.0, 1.0, 0.0))).normalized()

        res_x = max(1, int(scene.render.resolution_x))
        res_y = max(1, int(scene.render.resolution_y))
        px = float(scene.render.pixel_aspect_x or 1.0)
        py = float(scene.render.pixel_aspect_y or 1.0)
        aspect = (res_x * px) / (res_y * py)

        # Compute exact vertical FOV via view_frame (handles AUTO / HORIZONTAL / VERTICAL sensor_fit)
        frame = cam.view_frame(scene=scene)
        z_dist = abs(float(frame[0].z))
        half_h = 0.5 * abs(float(frame[0].y) - float(frame[1].y))
        fov_y_deg = math.degrees(2.0 * math.atan2(half_h, max(1e-8, z_dist)))

        return {
            "name": cam_obj.name,
            "position": [float(loc_g.x), float(loc_g.y), float(loc_g.z)],
            # Three.js Quaternion order: [x, y, z, w]
            "quaternion": [float(rot_g.x), float(rot_g.y), float(rot_g.z), float(rot_g.w)],
            "forward": vec_yup(fwd_b),
            "up": vec_yup(up_b),
            "fov_y_deg": round(fov_y_deg, 5),
            "lens_mm": float(cam.lens),
            "sensor_width": float(cam.sensor_width),
            "sensor_height": float(cam.sensor_height),
            "sensor_fit": str(cam.sensor_fit),
            "shift_x": float(cam.shift_x),
            "shift_y": float(cam.shift_y),
            "clip_start": float(cam.clip_start),
            "clip_end": float(cam.clip_end),
            "render_resolution": [res_x, res_y],
            "render_aspect": round(aspect, 6),
        }

    def collect_renderable_objects() -> set:
        """Return all objects reachable through render-enabled, non-excluded collections."""
        keep: set = set()
        vl = bpy.context.view_layer

        def walk_layer(layer_coll) -> None:
            coll = layer_coll.collection
            if layer_coll.exclude or coll.hide_render:
                return
            for obj in coll.objects:
                if not obj.hide_render:
                    keep.add(obj)
            for child in layer_coll.children:
                walk_layer(child)

        walk_layer(vl.layer_collection)
        return keep

    renderable_init = collect_renderable_objects()

    def find_camera_by_name(name: str, fallback_scene_cam: bool = False):
        if name:
            obj = bpy.data.objects.get(name)
            if obj and obj.type == "CAMERA":
                return obj
            # Case-insensitive fallback
            low = name.lower()
            for o in bpy.data.objects:
                if o.type == "CAMERA" and o.name.lower() == low:
                    return o
        if fallback_scene_cam and scene.camera and scene.camera.type == "CAMERA":
            return scene.camera
        if fallback_scene_cam:
            for o in bpy.data.objects:
                if o.type == "CAMERA":
                    return o
        return None

    hero_cam_obj = find_camera_by_name(args.camera, fallback_scene_cam=True)
    alt_cam_obj = find_camera_by_name(args.alt_camera, fallback_scene_cam=False)
    if alt_cam_obj is hero_cam_obj:
        alt_cam_obj = None

    cameras_meta: dict[str, Any] = {
        "hero": extract_camera(hero_cam_obj),
        "alt": extract_camera(alt_cam_obj),
    }

    # Primary Sun Light metadata
    def extract_sun() -> dict[str, Any] | None:
        suns = [
            o for o in renderable_init
            if o.type == "LIGHT" and o.data and o.data.type == "SUN"
        ]
        if not suns:
            return None
        suns.sort(
            key=lambda o: float(o.data.energy) * (2.0 ** float(getattr(o.data, "exposure", 0.0))),
            reverse=True,
        )
        sun_obj = suns[0]
        sun = sun_obj.data
        # Blender SUN shines along local -Z -> +Z points toward the sun
        to_sun_b = (sun_obj.matrix_world.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
        sx, sy, sz = vec_yup(to_sun_b)
        elev_deg = math.degrees(math.asin(max(-1.0, min(1.0, sy))))
        azim_deg = math.degrees(math.atan2(sx, sz))
        energy_eff = float(sun.energy) * (2.0 ** float(getattr(sun, "exposure", 0.0)))
        col = list(sun.color)
        if getattr(sun, "use_temperature", False):
            tc = list(sun.temperature_color)
            col = [col[0] * tc[0], col[1] * tc[1], col[2] * tc[2]]
        return {
            "name": sun_obj.name,
            "direction_to_sun": [round(sx, 6), round(sy, 6), round(sz, 6)],
            "azimuth_deg": round(azim_deg, 3),
            "elevation_deg": round(elev_deg, 3),
            "color": [round(float(c), 5) for c in col[:3]],
            "energy": round(energy_eff, 4),
            "angle_deg": round(math.degrees(float(getattr(sun, "angle", 0.00918))), 4),
        }

    sun_meta = extract_sun()

    # Color management metadata
    vs = scene.view_settings
    color_mgmt_meta = {
        "view_transform": str(vs.view_transform),
        "look": str(vs.look),
        "exposure": round(float(vs.exposure), 4),
        "gamma": round(float(vs.gamma), 4),
    }

    # --- 2. Extract World HDRI / Sky to compact Radiance RGBE env.hdr ---
    def write_radiance_hdr_numpy(hdr_path: Path, rgb_top_down: np.ndarray) -> None:
        """Write linear float32 RGB image (H, W, 3) top-down as RLE-valid Radiance .hdr."""
        h, w, _ = rgb_top_down.shape
        rgb = np.clip(np.nan_to_num(rgb_top_down, nan=0.0, posinf=65000.0, neginf=0.0), 0.0, 65000.0)
        max_c = np.max(rgb, axis=2)
        rgbe = np.zeros((h, w, 4), dtype=np.uint8)
        mask = max_c > 1e-32
        if np.any(mask):
            mantissa, exp = np.frexp(max_c[mask])
            scale = (mantissa * 256.0) / max_c[mask]
            rgbe[mask, 0] = np.clip(rgb[mask, 0] * scale, 0, 255).astype(np.uint8)
            rgbe[mask, 1] = np.clip(rgb[mask, 1] * scale, 0, 255).astype(np.uint8)
            rgbe[mask, 2] = np.clip(rgb[mask, 2] * scale, 0, 255).astype(np.uint8)
            rgbe[mask, 3] = np.clip(exp + 128, 0, 255).astype(np.uint8)

        with hdr_path.open("wb") as fh:
            fh.write(f"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y {h} +X {w}\n".encode("ascii"))
            scan_hdr = bytes((2, 2, (w >> 8) & 0xFF, w & 0xFF))
            for y in range(h):
                fh.write(scan_hdr)
                row = rgbe[y]
                for ch in range(4):
                    col_bytes = row[:, ch].tobytes()
                    # Emit RLE literal chunks (<=128 bytes each) — 100% compatible with Three.js HDRLoader
                    pos = 0
                    while pos < w:
                        chunk_len = min(128, w - pos)
                        fh.write(bytes((chunk_len,)))
                        fh.write(col_bytes[pos : pos + chunk_len])
                        pos += chunk_len

    world_env_images: set[str] = set()

    def extract_world_env() -> dict[str, Any]:
        info: dict[str, Any] = {
            "env_file": None,
            "source_type": "none",
            "strength": 1.0,
            "background_color": [0.05, 0.05, 0.06],
            "horizon_color": [0.18, 0.16, 0.15],
            "mean_luminance": 0.0,
            "env_intensity_hint": 0.55,
            "rotation_z_rad": 0.0,
        }
        world = scene.world
        if world is None:
            return info

        nt = world.node_tree
        if nt is None:
            c = list(world.color)
            info["background_color"] = [round(float(x), 5) for x in c[:3]]
            info["horizon_color"] = info["background_color"]
            info["source_type"] = "solid"
            return info

        env_node = None
        sky_node = None
        bg_node = None
        world_out_node = None

        visited_w: set[int] = set()
        def _walk_world(tree) -> None:
            nonlocal env_node, sky_node, bg_node, world_out_node
            if tree is None or id(tree) in visited_w:
                return
            visited_w.add(id(tree))
            for node in tree.nodes:
                if node.type == "TEX_ENVIRONMENT" and node.image is not None:
                    env_node = node
                    world_env_images.add(node.image.name)
                elif node.type == "TEX_SKY":
                    sky_node = node
                elif node.type == "BACKGROUND" and bg_node is None:
                    bg_node = node
                elif node.type == "OUTPUT_WORLD" and getattr(node, "is_active_output", True):
                    world_out_node = node
                elif node.type == "GROUP" and node.node_tree is not None:
                    _walk_world(node.node_tree)

        _walk_world(nt)

        if bg_node is not None:
            info["strength"] = round(float(bg_node.inputs["Strength"].default_value), 4)
            bc = bg_node.inputs["Color"].default_value
            info["background_color"] = [round(float(bc[0]), 5), round(float(bc[1]), 5), round(float(bc[2]), 5)]

        has_complex_world = (
            env_node is not None
            or sky_node is not None
            or (bg_node is not None and bg_node.inputs["Color"].is_linked)
        )
        if not has_complex_world:
            info["horizon_color"] = info["background_color"]
            info["source_type"] = "solid"
            return info

        env_w = max(128, int(args.env_size))
        if active_device == "CPU":
            env_w = min(env_w, 512)
        env_h = max(64, env_w // 2)
        hdr_path = outdir / "env.hdr"
        tmp_exr = outdir / "_tmp_world_pano.exr"

        def _populate_env_stats(rgb_top_down: np.ndarray) -> None:
            lum = (
                0.2126 * rgb_top_down[:, :, 0]
                + 0.7152 * rgb_top_down[:, :, 1]
                + 0.0722 * rgb_top_down[:, :, 2]
            )
            mean_l = float(np.mean(lum))
            p95_l = float(np.percentile(lum, 95))
            h_img = rgb_top_down.shape[0]
            h0, h1 = int(h_img * 0.44), max(int(h_img * 0.44) + 1, int(h_img * 0.56))
            horiz = np.median(rgb_top_down[h0:h1, :, :], axis=(0, 1))
            # Soft shoulder so horizon fog color stays balanced in linear space
            horiz = np.clip(horiz, 0.0, 2.5)
            info["mean_luminance"] = round(mean_l, 4)
            info["p95_luminance"] = round(p95_l, 4)
            info["horizon_color"] = [round(float(horiz[0]), 4), round(float(horiz[1]), 4), round(float(horiz[2]), 4)]
            # Calibrate Three.js unoccluded hemisphere IBL intensity cleanly
            # Outdoor alleys receive ~45-60% sky visibility vs unoccluded PMREM
            if mean_l > 0.9:
                hint = max(0.32, min(0.55, 0.42 / max(0.2, mean_l)))
            elif mean_l > 0.35:
                hint = 0.52
            else:
                hint = 0.68
            info["env_intensity_hint"] = round(hint, 3)

        # Evaluate FULL Blender World shader (Mapping rotation, Color tint, Strength, TexSky, Mix)
        # via fast 1-sample equirectangular panoramic Cycles render aligned 1:1 with Three.js equirectUv!
        # Blender pano camera rot=(90 deg, 0, -90 deg) looks along Blender +X == Three.js +X (u=0.5),
        # with Blender +Y == Three.js -Z at u=0.25 and Blender -Y == Three.js +Z at u=0.75.
        prev_cam = scene.camera
        prev_res = (scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage)
        prev_samples = scene.cycles.samples
        prev_denoise = scene.cycles.use_denoising
        prev_fmt = scene.render.image_settings.file_format
        prev_cm = scene.render.image_settings.color_mode
        prev_depth = scene.render.image_settings.color_depth
        prev_filepath = scene.render.filepath
        prev_comp = scene.render.use_compositing
        prev_seq = scene.render.use_sequencer
        prev_transp = scene.render.film_transparent
        hidden_prev: list[tuple[Any, bool]] = []
        vol_links_prev: list[tuple[Any, Any]] = []

        pano_cam_data = bpy.data.cameras.new("_WebExport_PanoCam")
        pano_cam_data.type = "PANO"
        if hasattr(pano_cam_data, "panorama_type"):
            pano_cam_data.panorama_type = "EQUIRECTANGULAR"
        elif hasattr(pano_cam_data, "cycles") and hasattr(pano_cam_data.cycles, "panorama_type"):
            pano_cam_data.cycles.panorama_type = "EQUIRECTANGULAR"
        pano_cam_obj = bpy.data.objects.new("_WebExport_PanoCam", pano_cam_data)
        scene.collection.objects.link(pano_cam_obj)
        pano_cam_obj.rotation_euler = (math.radians(90.0), 0.0, math.radians(-90.0))

        baked_ok = False
        try:
            for o in scene.objects:
                if o.type not in {"CAMERA"}:
                    hidden_prev.append((o, o.hide_render))
                    o.hide_render = True
            # Temporarily disconnect World Volume so infinite distance doesn't black out the HDRI sky
            if world_out_node is not None and world_out_node.inputs.get("Volume"):
                vol_in = world_out_node.inputs["Volume"]
                for lk in list(vol_in.links):
                    vol_links_prev.append((lk.from_socket, vol_in))
                    nt.links.remove(lk)

            scene.camera = pano_cam_obj
            scene.render.resolution_x = env_w
            scene.render.resolution_y = env_h
            scene.render.resolution_percentage = 100
            scene.render.use_compositing = False
            scene.render.use_sequencer = False
            scene.render.film_transparent = False
            scene.cycles.samples = 1
            scene.cycles.use_denoising = False
            scene.render.image_settings.file_format = "OPEN_EXR"
            scene.render.image_settings.color_mode = "RGB"
            scene.render.image_settings.color_depth = "32"
            scene.render.filepath = str(tmp_exr)
            bpy.ops.render.render(write_still=True)

            if tmp_exr.is_file() and tmp_exr.stat().st_size > 100:
                loaded = bpy.data.images.load(str(tmp_exr))
                try:
                    lw, lh = int(loaded.size[0]), int(loaded.size[1])
                    pix = np.empty(lw * lh * 4, dtype=np.float32)
                    loaded.pixels.foreach_get(pix)
                    rgb = pix.reshape((lh, lw, 4))[:, :, :3]
                    rgb_top_down = np.flip(rgb, axis=0)
                    write_radiance_hdr_numpy(hdr_path, rgb_top_down)
                    _populate_env_stats(rgb_top_down)
                    info["env_file"] = "env.hdr"
                    info["source_type"] = "world_pano_baked"
                    info["strength"] = 1.0  # Strength & rotation already baked into env.hdr!
                    info["rotation_z_rad"] = 0.0
                    info["resolution"] = [lw, lh]
                    if env_node is not None and env_node.image is not None:
                        info["source_image"] = env_node.image.name
                    baked_ok = True
                finally:
                    bpy.data.images.remove(loaded)
        except Exception as exc:
            print(f"[web_export] WARN: World panoramic bake failed ({exc}); trying direct HDRI fallback")
        finally:
            for from_s, to_s in vol_links_prev:
                nt.links.new(from_s, to_s)
            for o, prev_h in hidden_prev:
                o.hide_render = prev_h
            scene.camera = prev_cam
            scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = prev_res
            scene.cycles.samples = prev_samples
            scene.cycles.use_denoising = prev_denoise
            scene.render.image_settings.file_format = prev_fmt
            scene.render.image_settings.color_mode = prev_cm
            scene.render.image_settings.color_depth = prev_depth
            scene.render.filepath = prev_filepath
            scene.render.use_compositing = prev_comp
            scene.render.use_sequencer = prev_seq
            scene.render.film_transparent = prev_transp
            bpy.data.objects.remove(pano_cam_obj, do_unlink=True)
            bpy.data.cameras.remove(pano_cam_data)
            tmp_exr.unlink(missing_ok=True)

        if baked_ok:
            return info

        # Direct image fallback if panoramic bake failed
        if env_node is not None and env_node.image is not None:
            src_img = env_node.image
            if src_img.size[0] > 0 and src_img.size[1] > 0:
                tw = min(int(src_img.size[0]), env_w)
                th = min(int(src_img.size[1]), env_h)
                tmp_img = src_img.copy()
                try:
                    if tmp_img.size[0] != tw or tmp_img.size[1] != th:
                        tmp_img.scale(tw, th)
                    pix = np.empty(tw * th * 4, dtype=np.float32)
                    tmp_img.pixels.foreach_get(pix)
                    rgb = pix.reshape((th, tw, 4))[:, :, :3]
                    rgb_top_down = np.flip(rgb, axis=0)
                    write_radiance_hdr_numpy(hdr_path, rgb_top_down)
                    _populate_env_stats(rgb_top_down)
                    info["env_file"] = "env.hdr"
                    info["source_type"] = "hdri_image"
                    info["resolution"] = [tw, th]
                    info["source_image"] = src_img.name
                finally:
                    bpy.data.images.remove(tmp_img)
                return info

        info["source_type"] = "solid"
        return info

    world_meta = extract_world_env()

    # --- 3. Smart Real-Time LOD & Geometry Prep ---
    def mesh_tri_count(mesh) -> int:
        if mesh is None:
            return 0
        return sum(max(0, len(p.vertices) - 2) for p in mesh.polygons)

    def estimate_obj_raw_tris(obj) -> int:
        if obj.type != "MESH" or obj.data is None:
            return 0
        tris = mesh_tri_count(obj.data)
        for mod in obj.modifiers:
            if not mod.show_render:
                continue
            if mod.type in {"SUBSURF", "MULTIRES"}:
                lvl = max(0, int(getattr(mod, "render_levels", getattr(mod, "levels", 0))))
                tris *= 4 ** min(lvl, 7)
            elif mod.type == "ARRAY":
                tris *= max(1, int(getattr(mod, "count", 1)))
            elif mod.type == "MIRROR":
                axes = sum(1 for x in getattr(mod, "use_axis", (False, False, False)) if x)
                tris *= 2 ** axes
            elif mod.type == "SOLIDIFY":
                tris *= 2
        return tris

    # Ensure renderable collections are viewport-accessible in memory for Edit/Bake ops
    def unhide_renderable_view_layer() -> None:
        def _walk(lc) -> None:
            coll = lc.collection
            if lc.exclude or coll.hide_render:
                return
            lc.hide_viewport = False
            coll.hide_viewport = False
            for ch in lc.children:
                _walk(ch)
        _walk(bpy.context.view_layer.layer_collection)

    unhide_renderable_view_layer()

    # Realize Collection Instances before pruning so instanced architectural assets survive
    instancers = [
        o for o in list(renderable_init)
        if o.type == "EMPTY" and o.instance_type == "COLLECTION" and o.instance_collection is not None
    ]
    if instancers:
        bpy.ops.object.select_all(action="DESELECT")
        for inst in instancers:
            if inst.name in scene.objects:
                inst.hide_viewport = False
                try:
                    inst.hide_set(False)
                    inst.select_set(True)
                except RuntimeError:
                    pass
        if bpy.context.selected_objects:
            bpy.context.view_layer.objects.active = bpy.context.selected_objects[0]
            try:
                bpy.ops.object.duplicates_make_real(use_base_parent=False, use_hierarchy=False)
            except Exception as exc:
                print(f"[web_export] WARN: duplicates_make_real partial error: {exc}")
        for inst in instancers:
            if inst.name in bpy.data.objects:
                bpy.data.objects.remove(inst, do_unlink=True)
        bpy.context.view_layer.update()

    renderable_now = collect_renderable_objects()

    # Keep cameras, physical exportable lights (excluding AREA/HEMI & huge Cycles fill cheats), and visible geometry
    KEEP_GEOM_TYPES = {"MESH", "CURVE", "SURFACE", "FONT", "META"}
    KEEP_LIGHT_TYPES = {"SUN", "POINT", "SPOT"}
    max_light_watts = max(50.0, float(args.max_light_watts))
    keep_objs: set = set()
    dropped_count = 0
    dropped_lights = 0

    for obj in list(scene.objects):
        if obj.type == "CAMERA":
            keep_objs.add(obj)
            continue
        if obj not in renderable_now:
            dropped_count += 1
            continue
        if obj.type == "LIGHT" and obj.data:
            if obj.data.type not in KEEP_LIGHT_TYPES:
                dropped_lights += 1
                dropped_count += 1
                continue
            if obj.data.type in {"POINT", "SPOT"}:
                eff_w = float(obj.data.energy) * (2.0 ** float(getattr(obj.data, "exposure", 0.0)))
                if eff_w > max_light_watts:
                    # Drop giant non-physical Cycles bounce/fill cheat lights (e.g., 8190 W city fill)
                    dropped_lights += 1
                    dropped_count += 1
                    continue
            keep_objs.add(obj)
            continue
        if obj.type in KEEP_GEOM_TYPES:
            if not getattr(obj, "visible_camera", True):
                dropped_count += 1
                continue
            keep_objs.add(obj)
            continue
        dropped_count += 1

    # Preserve parent empties of kept objects so hierarchies remain intact
    parents_needed: set = set()
    for obj in list(keep_objs):
        p = obj.parent
        while p is not None:
            parents_needed.add(p)
            p = p.parent
    keep_objs.update(parents_needed)

    # Remove dropped objects cleanly from memory scene & ensure kept objects are viewport-visible for ops
    for obj in list(scene.objects):
        if obj not in keep_objs:
            bpy.data.objects.remove(obj, do_unlink=True)
        else:
            obj.hide_viewport = False
            try:
                obj.hide_set(False)
            except RuntimeError:
                pass

    # Estimate raw pre-LOD triangle count analytically (avoids OOM on 10M-tri subdiv grids)
    raw_tris_est = sum(estimate_obj_raw_tris(o) for o in scene.objects if o.type == "MESH")

    # Convert CURVE / SURFACE / FONT / META to MESH cleanly (capping dense curve resolutions first)
    non_meshes = [o for o in scene.objects if o.type in {"CURVE", "SURFACE", "FONT", "META"}]
    for obj in non_meshes:
        if obj.type == "CURVE" and obj.data:
            obj.data.resolution_u = min(int(obj.data.resolution_u), 10)
            obj.data.bevel_resolution = min(int(obj.data.bevel_resolution), 3)
    if non_meshes:
        depsgraph = bpy.context.evaluated_depsgraph_get()
        for obj in non_meshes:
            try:
                eval_obj = obj.evaluated_get(depsgraph)
                new_mesh = bpy.data.meshes.new_from_object(
                    eval_obj, preserve_all_data_layers=True, depsgraph=depsgraph
                )
                if new_mesh is None or len(new_mesh.polygons) == 0:
                    bpy.data.objects.remove(obj, do_unlink=True)
                    continue
                new_obj = bpy.data.objects.new(obj.name, new_mesh)
                new_obj.matrix_world = obj.matrix_world.copy()
                for coll in obj.users_collection:
                    coll.objects.link(new_obj)
                bpy.data.objects.remove(obj, do_unlink=True)
            except Exception as exc:
                print(f"[web_export] WARN: Skipping non-mesh conversion for {obj.name}: {exc}")
                bpy.data.objects.remove(obj, do_unlink=True)

    # Strip/clamp heavy SUBSURF / MULTIRES / BEVEL modifiers before baking static modifier stacks
    max_obj_tris = max(500, int(args.max_obj_tris))
    target_tris = max(1000, int(args.target_tris))
    subsurf_stripped_count = 0

    for obj in [o for o in scene.objects if o.type == "MESH" and o.modifiers]:
        base_tris = max(1, mesh_tri_count(obj.data))
        has_displace = any(m.type == "DISPLACE" and m.show_render for m in obj.modifiers)
        for mod in list(obj.modifiers):
            if not mod.show_render:
                obj.modifiers.remove(mod)
                continue
            mod.show_viewport = True
            if mod.type == "SUBSURF":
                rl = int(mod.render_levels)
                projected = base_tris * (4 ** min(rl, 7))
                if projected > max_obj_tris or (has_displace and rl >= 2):
                    new_lvl = 0 if (base_tris * 4 > max_obj_tris or base_tris >= 2000) else 1
                    mod.levels = min(int(mod.levels), new_lvl)
                    mod.render_levels = new_lvl
                    subsurf_stripped_count += 1
                    if new_lvl == 0:
                        obj.modifiers.remove(mod)
                else:
                    mod.levels = rl
            elif mod.type == "MULTIRES":
                if int(mod.render_levels) > 1:
                    mod.levels = min(int(mod.levels), 1)
                    mod.render_levels = 1
                    subsurf_stripped_count += 1
            elif mod.type == "BEVEL":
                if base_tris > 1500 and int(mod.segments) > 2:
                    mod.segments = 2

    # Evaluate and bake static modifier stacks (preserve shared meshes on unmodified instances!)
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    for obj in [o for o in scene.objects if o.type == "MESH" and o.modifiers]:
        has_armature = any(m.type == "ARMATURE" for m in obj.modifiers)
        if has_armature or (obj.data and obj.data.shape_keys):
            continue
        try:
            eval_obj = obj.evaluated_get(depsgraph)
            baked_mesh = bpy.data.meshes.new_from_object(
                eval_obj, preserve_all_data_layers=True, depsgraph=depsgraph
            )
            if baked_mesh is not None:
                baked_mesh.name = f"{obj.data.name}_rt"
                obj.data = baked_mesh
                obj.modifiers.clear()
        except Exception as exc:
            print(f"[web_export] WARN: Modifier bake skipped on {obj.name}: {exc}")

    # --- 3B. Camera-Proximity Zone Classification & Instanced LOD Budget ---
    cam_pos_b = hero_cam_obj.matrix_world.translation.copy() if hero_cam_obj else Vector((0.0, -5.0, 1.6))
    cam_fwd_b = (
        (hero_cam_obj.matrix_world.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized()
        if hero_cam_obj
        else Vector((0.0, 1.0, 0.0))
    )
    near_radius = max(5.0, float(args.near_radius))

    def obj_world_bounds(obj) -> tuple[Vector, float, float]:
        """Return (center_world, radius, closest_dist_to_cam) in Blender Z-up space."""
        corners = [obj.matrix_world @ Vector(b) for b in obj.bound_box]
        c = sum(corners, Vector((0.0, 0.0, 0.0))) / 8.0
        r = max((pt - c).length for pt in corners)
        dist = max(0.1, (c - cam_pos_b).length - r)
        return c, r, dist

    def obj_zone(obj) -> str:
        _c, _r, dist = obj_world_bounds(obj)
        return "near" if dist <= near_radius else "far"

    def obj_screen_importance(obj) -> float:
        """Camera-weighted screen importance: near foreground surfaces outrank distant 100m towers."""
        c, r, dist = obj_world_bounds(obj)
        ang = r / max(0.5, dist)
        in_front = 1.6 if (c - cam_pos_b).dot(cam_fwd_b) > -r * 1.25 else 0.35
        zone_boost = 4.0 if dist <= near_radius else 0.15
        sx, sy, sz = obj.matrix_world.to_scale()
        scale_area = (abs(sx * sy) + abs(sy * sz) + abs(sz * sx)) / 3.0
        area = sum(p.area for p in obj.data.polygons) * max(1e-6, scale_area)
        return zone_boost * in_front * ang * math.sqrt(max(1e-4, area))

    def is_static_mesh_obj(obj) -> bool:
        return (
            obj.type == "MESH"
            and obj.data is not None
            and len(obj.data.polygons) > 0
            and not obj.data.shape_keys
            and not any(m.type == "ARMATURE" for m in obj.modifiers)
            and obj.animation_data is None
        )

    ARCH_NAME_TOKENS = (
        "wall", "facade", "building", "bank", "tower", "pier", "roof", "floor",
        "ceiling", "slab", "box", "column", "cornice", "crown", "setback",
        "window", "door", "frame", "sill", "lintel", "exchange", "skyline",
        "parapet", "balcony", "curb", "arch", "block", "apartment", "factory",
        "warehouse", "shed", "garage", "bay", "wearing", "court",
    )

    def is_architectural_mesh(mesh, users: list[Any] | None = None) -> bool:
        """True if mesh is a planar/boxy architectural wall, building, or shell that COLLAPSE would shred."""
        if mesh is None or len(mesh.polygons) == 0:
            return False
        names = [mesh.name.lower()]
        if users:
            names.extend(u.name.lower() for u in users[:6])
        names.extend(m.name.lower() for m in mesh.materials if m is not None)
        if any(tok in nm for nm in names for tok in ARCH_NAME_TOKENS):
            return True
        tris = mesh_tri_count(mesh)
        if tris <= 2500:
            # Rotation-invariant planarity test: boxes/walls have <= 14 distinct quantized face normals
            uniq_normals: set[tuple[int, int, int]] = set()
            n_polys = len(mesh.polygons)
            sample_step = max(1, n_polys // 400)
            for idx in range(0, n_polys, sample_step):
                n = mesh.polygons[idx].normal
                uniq_normals.add((int(round(n.x * 8.0)), int(round(n.y * 8.0)), int(round(n.z * 8.0))))
                if len(uniq_normals) > 16:
                    return False
            return len(uniq_normals) <= 14
        return False

    def apply_planar_decimate_to_mesh_users(mesh, angle_deg: float = 10.0, delimit_uv: bool = False) -> int:
        """Apply non-shredding PLANAR DISSOLVE + clean triangulation to flat architectural geometry."""
        users = [o for o in scene.objects if o.type == "MESH" and o.data == mesh]
        if not users:
            return 0
        orig_tris = mesh_tri_count(mesh)
        if orig_tris <= 12:
            return orig_tris
        rep = users[0]
        mod_d = rep.modifiers.new(name="_WebExport_PlanarDissolve", type="DECIMATE")
        mod_d.decimate_type = "DISSOLVE"
        mod_d.angle_limit = math.radians(max(2.0, min(30.0, float(angle_deg))))
        if hasattr(mod_d, "delimit"):
            try:
                mod_d.delimit = {"MATERIAL", "UV"} if delimit_uv else {"MATERIAL"}
            except Exception:
                pass
        mod_t = rep.modifiers.new(name="_WebExport_PlanarTri", type="TRIANGULATE")
        mod_t.quad_method = "BEAUTY"
        mod_t.ngon_method = "BEAUTY"
        bpy.context.view_layer.update()
        dg = bpy.context.evaluated_depsgraph_get()
        try:
            new_mesh = bpy.data.meshes.new_from_object(
                rep.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg
            )
        finally:
            rep.modifiers.remove(mod_t)
            rep.modifiers.remove(mod_d)
        if new_mesh is None or len(new_mesh.polygons) == 0:
            return orig_tris
        new_tris = mesh_tri_count(new_mesh)
        if new_tris >= orig_tris:
            bpy.data.meshes.remove(new_mesh)
            return orig_tris
        new_mesh.name = f"{mesh.name}_plod"
        for u in users:
            u.data = new_mesh
        return new_tris

    def apply_decimate_to_mesh_users(mesh, ratio: float, preserve_uv: bool = True) -> int:
        """Apply COLLAPSE decimation once to a mesh datablock (preserving UV/material borders)."""
        users = [o for o in scene.objects if o.type == "MESH" and o.data == mesh]
        if not users:
            return 0
        rep = users[0]
        mod = rep.modifiers.new(name="_WebExport_Decimate", type="DECIMATE")
        mod.decimate_type = "COLLAPSE"
        mod.ratio = max(0.02, min(0.98, float(ratio)))
        mod.use_collapse_triangulate = False
        if preserve_uv and hasattr(mod, "delimit"):
            try:
                mod.delimit = {"UV", "MATERIAL"}
            except Exception:
                pass
        bpy.context.view_layer.update()
        dg = bpy.context.evaluated_depsgraph_get()
        try:
            new_mesh = bpy.data.meshes.new_from_object(
                rep.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg
            )
        finally:
            rep.modifiers.remove(mod)
        if new_mesh is None or len(new_mesh.polygons) == 0:
            return mesh_tri_count(mesh)
        new_mesh.name = f"{mesh.name}_lod"
        for u in users:
            u.data = new_mesh
        return mesh_tri_count(new_mesh)

    def total_scene_tris() -> int:
        return sum(mesh_tri_count(o.data) for o in scene.objects if o.type == "MESH" and o.data)

    # Pass A: Cap extreme single-mesh outliers (> max_obj_tris), preserving UV/material seams
    decimated_meshes = 0
    seen_meshes: set = set()
    for obj in list(scene.objects):
        if not is_static_mesh_obj(obj) or obj.data in seen_meshes:
            continue
        mesh = obj.data
        seen_meshes.add(mesh)
        tris = mesh_tri_count(mesh)
        if tris > max_obj_tris:
            ratio = max_obj_tris / float(tris)
            apply_decimate_to_mesh_users(mesh, ratio, preserve_uv=True)
            decimated_meshes += 1

    # Pass B1: Cull sub-pixel distant NON-ARCHITECTURAL clutter (e.g. far rooftop AC units 50m away)
    # Never culls skyline buildings/towers/walls!
    culled_far_micro = 0
    if total_scene_tris() > target_tris:
        for obj in list(scene.objects):
            if not is_static_mesh_obj(obj):
                continue
            c, r, dist = obj_world_bounds(obj)
            if dist <= near_radius:
                continue
            is_arch = is_architectural_mesh(obj.data, [obj])
            if not is_arch and r < 1.35 and (r / dist) < 0.015:
                bpy.data.objects.remove(obj, do_unlink=True)
                culled_far_micro += 1
            elif r < 0.55 and (r / dist) < 0.003:
                bpy.data.objects.remove(obj, do_unlink=True)
                culled_far_micro += 1

    # Pass B2a: Non-shredding PLANAR DISSOLVE on Far architectural buildings & modular facades FIRST!
    # Collapses coplanar wall/window tessellation cleanly into crisp solid planes with ZERO Swiss-cheese holes.
    if total_scene_tris() > target_tris:
        for angle_deg in (10.0, 18.0):
            if total_scene_tris() <= target_tris:
                break
            far_mesh_users: dict[Any, list[Any]] = {}
            for o in scene.objects:
                if is_static_mesh_obj(o):
                    far_mesh_users.setdefault(o.data, []).append(o)
            for mesh, users in list(far_mesh_users.items()):
                if mesh.users == 0:
                    continue
                if not all(obj_zone(u) == "far" for u in users):
                    continue
                t = mesh_tri_count(mesh)
                if t <= 24:
                    continue
                if is_architectural_mesh(mesh, users):
                    new_t = apply_planar_decimate_to_mesh_users(mesh, angle_deg=angle_deg, delimit_uv=False)
                    if new_t < t:
                        decimated_meshes += 1

    # Pass B2b: Instanced COLLAPSE reduction ONLY on non-architectural Far/high-instance meshes
    # (and extreme >2500-tri Far meshes with a safe solid floor).
    # Protects low/mid-poly architectural walls/boxes (<=2500 tris) from Swiss-cheese COLLAPSE shredding!
    if total_scene_tris() > target_tris:
        mesh_users_map: dict[Any, list[Any]] = {}
        for o in scene.objects:
            if is_static_mesh_obj(o):
                mesh_users_map.setdefault(o.data, []).append(o)

        bg_or_inst: list[tuple[int, Any, int, int, bool]] = []
        for mesh, users in mesh_users_map.items():
            t = mesh_tri_count(mesh)
            cnt = len(users)
            all_far = all(obj_zone(u) == "far" for u in users)
            is_arch = is_architectural_mesh(mesh, users)
            # CRITICAL: Protect <=2500-tri Far architectural walls/boxes from COLLAPSE!
            if all_far and is_arch and t <= 2500:
                continue
            if all_far or (cnt >= 6 and not is_arch):
                if all_far and is_arch:
                    floor_m = max(400, int(t * 0.30))
                elif all_far:
                    floor_m = 48 if cnt >= 12 else 96
                elif cnt >= 40:
                    floor_m = 36
                elif cnt >= 12:
                    floor_m = 64
                else:
                    floor_m = 120
                if t > floor_m:
                    bg_or_inst.append((t * cnt, mesh, cnt, floor_m, is_arch))

        bg_or_inst.sort(key=lambda x: x[0], reverse=True)
        for _pass in range(2):
            cur = total_scene_tris()
            if cur <= target_tris:
                break
            reducible_bg = sum(max(0, mesh_tri_count(m) - fl) * cnt for _, m, cnt, fl, _ in bg_or_inst)
            if reducible_bg <= 0:
                break
            excess = cur - target_tris
            cut_frac = min(0.90, (excess / float(reducible_bg)) * 1.10)
            for _, m, cnt, fl, is_arch in list(bg_or_inst):
                if m.users == 0:
                    continue
                t = mesh_tri_count(m)
                if t <= fl:
                    continue
                tgt_m = max(fl, int(t - (t - fl) * cut_frac))
                ratio = tgt_m / float(t)
                if ratio < 0.96:
                    apply_decimate_to_mesh_users(m, ratio, preserve_uv=is_arch)
                    decimated_meshes += 1

    # Pass B3: Gentle proportional reduction of heavy NEAR hero meshes ONLY if STILL over target_tris
    # Protects low/mid-poly hero props (<= 1,800 tris) and architectural walls from ever being shredded!
    if total_scene_tris() > target_tris:
        for _pass in range(2):
            cur = total_scene_tris()
            if cur <= target_tris:
                break
            mesh_usage: dict[Any, list[Any]] = {}
            for o in scene.objects:
                if is_static_mesh_obj(o):
                    mesh_usage.setdefault(o.data, []).append(o)
            reducible = 0
            plans: list[tuple[Any, int, int]] = []
            for m, users in mesh_usage.items():
                t = mesh_tri_count(m)
                if t <= 1800:
                    continue
                if all(obj_zone(u) == "far" for u in users) and is_architectural_mesh(m, users) and t <= 2500:
                    continue
                fl = max(1000, int(t * 0.45))
                if t > fl:
                    reducible += (t - fl) * len(users)
                    plans.append((m, t, fl))
            if reducible <= 0:
                break
            excess = cur - target_tris
            cut_frac = min(0.85, (excess / float(reducible)) * 1.05)
            for m, t, fl in plans:
                tgt_m = max(fl, int(t - (t - fl) * cut_frac))
                ratio = tgt_m / float(t)
                if ratio < 0.96:
                    apply_decimate_to_mesh_users(m, ratio, preserve_uv=True)
                    decimated_meshes += 1

    # Compute tight hero_near bounding sphere (Y-up!) for shadow frustum calibration
    near_pts_b: list[Vector] = []
    all_pts_b: list[Vector] = []
    for o in scene.objects:
        if o.type == "MESH" and o.data and len(o.data.polygons) > 0:
            c, r, dist = obj_world_bounds(o)
            corners = [o.matrix_world @ Vector(b) for b in o.bound_box]
            all_pts_b.extend(corners)
            if dist <= near_radius:
                near_pts_b.extend(corners)

    def _bounds_from_pts(pts: list[Vector]) -> dict[str, Any]:
        if not pts:
            return {"center": [0.0, 1.0, 0.0], "radius": 10.0}
        mn = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
        mx = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
        ctr = (mn + mx) * 0.5
        rad = max(1.0, (mx - ctr).length)
        return {
            "center": [round(x, 4) for x in vec_yup(ctr)],
            "radius": round(float(rad), 4),
        }

    hero_bounds_meta = _bounds_from_pts(near_pts_b if near_pts_b else all_pts_b)
    scene_bounds_meta = _bounds_from_pts(all_pts_b)

    # Suggest subtle atmospheric dusk fog density for large outdoor scenes (0 for small indoor rooms)
    if scene_bounds_meta["radius"] > 28.0:
        world_meta["fog_density"] = round(min(0.0075, max(0.0022, 0.32 / scene_bounds_meta["radius"])), 5)
    else:
        world_meta["fog_density"] = 0.0

    # --- 3C. Smart Static Batch-Merge by (Zone, Material) (--merge-by-material) ---
    # Collapses thousands of static objects/instances into ~60-200 single-material meshes (<250 draw calls!)
    merged_by_material_applied = False
    pre_merge_mesh_objs = sum(1 for o in scene.objects if o.type == "MESH" and o.data)

    def normalize_uv_names_for_merge(objs: list[Any]) -> None:
        """Ensure primary render UV is named 'UVMap' across all merged objects so join never splits UV layers."""
        for obj in objs:
            mesh = obj.data
            if not mesh or len(mesh.uv_layers) == 0:
                continue
            active_uv = next((uv for uv in mesh.uv_layers if uv.active_render), mesh.uv_layers[0])
            if active_uv.name == "UVMap":
                continue
            old_name = active_uv.name
            existing = mesh.uv_layers.get("UVMap")
            if existing is not None and existing != active_uv:
                existing.name = "_UVMap_Alt"
            active_uv.name = "UVMap"
            # Update any ShaderNodeUVMap on this object's materials referencing old_name
            for slot in obj.material_slots:
                m = slot.material
                if m and m.node_tree:
                    for n in m.node_tree.nodes:
                        if n.type == "UVMAP" and n.uv_map == old_name:
                            n.uv_map = "UVMap"

    def batch_merge_zone_by_material(zone_objs: list[Any], zone_tag: str) -> list[Any]:
        if not zone_objs:
            return []
        default_mat = bpy.data.materials.get("_WebExport_Default")
        if default_mat is None:
            default_mat = bpy.data.materials.new("_WebExport_Default")
            if default_mat.node_tree is None:
                default_mat.use_nodes = True

        # Detach from parent hierarchy preserving world transform, fix negative-scale mirrors, ensure material
        for obj in zone_objs:
            mw = obj.matrix_world.copy()
            if obj.parent is not None:
                obj.parent = None
                obj.matrix_world = mw
            if mw.determinant() < 0.0:
                if obj.data.users > 1:
                    obj.data = obj.data.copy()
                bpy.ops.object.select_all(action="DESELECT")
                obj.select_set(True)
                bpy.context.view_layer.objects.active = obj
                try:
                    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
                    obj.data.flip_normals()
                except Exception:
                    pass
            if len(obj.material_slots) == 0 or all(s.material is None for s in obj.material_slots):
                if obj.data.users > 1:
                    obj.data = obj.data.copy()
                obj.data.materials.clear()
                obj.data.materials.append(default_mat)

        normalize_uv_names_for_merge(zone_objs)

        # Chunked C++ join into 1 zone mesh (fast even for 6,000+ objects)
        def _join_list(items: list[Any]) -> Any:
            if len(items) == 1:
                return items[0]
            lead = items[0]
            if lead.data.users > 1:
                lead.data = lead.data.copy()
            bpy.ops.object.select_all(action="DESELECT")
            for it in items:
                it.select_set(True)
            bpy.context.view_layer.objects.active = lead
            bpy.ops.object.join()
            return lead

        chunks = [zone_objs[i : i + 400] for i in range(0, len(zone_objs), 400)]
        joined_chunks = [_join_list(ch) for ch in chunks if ch]
        # Join into a clean identity-transform world-origin anchor so merged zone meshes never inherit
        # an arbitrary object's non-uniform scale (prevents Draco axis skew & normal distortion!)
        anchor_mesh = bpy.data.meshes.new(f"_WebExport_Anchor_{zone_tag}")
        anchor_obj = bpy.data.objects.new(f"_WebExport_Anchor_{zone_tag}", anchor_mesh)
        scene.collection.objects.link(anchor_obj)
        zone_master = _join_list([anchor_obj] + joined_chunks)

        # Separate ONCE by material in C++ -> 1 clean mesh per material in this zone!
        bpy.ops.object.select_all(action="DESELECT")
        zone_master.select_set(True)
        bpy.context.view_layer.objects.active = zone_master
        if len(zone_master.data.materials) > 1:
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.select_all(action="SELECT")
            bpy.ops.mesh.separate(type="MATERIAL")
            bpy.ops.object.mode_set(mode="OBJECT")
            parts = list(bpy.context.selected_objects)
        else:
            parts = [zone_master]

        prefix = "Near" if zone_tag == "near" else "Far"
        cleaned: list[Any] = []
        for idx_p, part in enumerate(parts):
            if part.type != "MESH" or not part.data or len(part.data.polygons) == 0:
                bpy.data.objects.remove(part, do_unlink=True)
                continue
            bpy.ops.object.select_all(action="DESELECT")
            part.select_set(True)
            bpy.context.view_layer.objects.active = part
            try:
                bpy.ops.object.material_slot_remove_unused()
            except Exception:
                pass
            mat_name = part.data.materials[0].name if len(part.data.materials) > 0 and part.data.materials[0] else f"Mat{idx_p}"
            part.name = f"{prefix}_{safe_slug(mat_name, 40)}"
            if part.data.users == 1:
                part.data.name = part.name
            part["web_zone"] = zone_tag
            cleaned.append(part)
        return cleaned

    if args.merge_by_material:
        near_static = [o for o in list(scene.objects) if is_static_mesh_obj(o) and obj_zone(o) == "near"]
        far_static = [o for o in list(scene.objects) if is_static_mesh_obj(o) and obj_zone(o) == "far"]
        if len(near_static) + len(far_static) > 0:
            batch_merge_zone_by_material(near_static, "near")
            batch_merge_zone_by_material(far_static, "far")
            merged_by_material_applied = True
            # Drop now-unused empty parents
            used_parents: set = set()
            for o in scene.objects:
                p = o.parent
                while p is not None:
                    used_parents.add(p)
                    p = p.parent
            for o in list(scene.objects):
                if o.type == "EMPTY" and o not in used_parents:
                    bpy.data.objects.remove(o, do_unlink=True)

    # Tag any remaining unmerged mesh objects with their zone
    for o in scene.objects:
        if o.type == "MESH" and "web_zone" not in o:
            o["web_zone"] = obj_zone(o)

    # Post-merge Far-zone safety cap: ONLY use non-shredding PLANAR DISSOLVE on architectural Far meshes,
    # and only COLLAPSE high-poly (>2500 tri) non-architectural Far meshes so skyline silhouettes never turn Swiss-cheese!
    if total_scene_tris() > target_tris:
        far_meshes = [o for o in scene.objects if is_static_mesh_obj(o) and o.get("web_zone") == "far"]
        for o in far_meshes:
            if total_scene_tris() <= target_tris:
                break
            if is_architectural_mesh(o.data, [o]) and mesh_tri_count(o.data) > 64:
                old_t = mesh_tri_count(o.data)
                new_t = apply_planar_decimate_to_mesh_users(o.data, angle_deg=15.0, delimit_uv=False)
                if new_t < old_t:
                    decimated_meshes += 1
        if total_scene_tris() > target_tris:
            far_non_arch = [
                o for o in far_meshes
                if not is_architectural_mesh(o.data, [o]) and mesh_tri_count(o.data) > 2500
            ]
            cur_t = total_scene_tris()
            far_t = sum(mesh_tri_count(o.data) for o in far_non_arch)
            if far_t > 500:
                excess = cur_t - target_tris
                keep_far = max(500, far_t - int(excess * 1.08))
                far_ratio = max(0.15, min(0.95, keep_far / float(far_t)))
                for o in far_non_arch:
                    apply_decimate_to_mesh_users(o.data, far_ratio, preserve_uv=False)
                    decimated_meshes += 1

    # --- 4. Material Overrides, Surface Unwrap, UV2 Cycles GI/AO Baking, & UV0 Tiling PBR Pipeline ---
    baked_image_names: set[str] = set()
    bake_stats: list[dict[str, Any]] = []
    external_lightmaps: list[dict[str, Any]] = []
    planar_reflectors: list[dict[str, Any]] = []
    tiling_extracted_materials: list[dict[str, Any]] = []
    overrides_applied: list[dict[str, Any]] = []
    pbr_baked_materials: list[dict[str, Any]] = []
    baked_ao_by_obj: dict[str, Any] = {}
    overridden_mat_names: set[str] = set()
    tex_max = max(64, int(args.tex_max))

    def get_or_create_gltf_material_output_group():
        try:
            from io_scene_gltf2.blender.com.material_helpers import (  # type: ignore
                create_settings_group,
                get_gltf_node_name,
            )
            gname = get_gltf_node_name()
            return bpy.data.node_groups.get(gname) or create_settings_group(gname)
        except Exception:
            gname = "glTF Material Output"
            grp = bpy.data.node_groups.get(gname)
            if grp is None:
                grp = bpy.data.node_groups.new(gname, "ShaderNodeTree")
                grp.interface.new_socket("Occlusion", socket_type="NodeSocketFloat")
                grp.nodes.new("NodeGroupOutput")
                grp.nodes.new("NodeGroupInput")
            return grp

    gltf_group = get_or_create_gltf_material_output_group()

    GLASS_NAME_TOKENS = ("glass", "window_glass", "lens", "pane", "crystal")
    MASK_NAME_TOKENS = ("fence", "wire", "chainlink", "grate", "net", "foliage", "leaf", "grille", "barbed")
    DECAL_NAME_TOKENS = ("roadline", "road_line", "transfer", "decal", "warning", "stripe", "stencil", "sign", "manhole", "screen")
    FLOOR_NAME_TOKENS = ("court", "asphalt", "road", "floor", "ground", "wearing", "wet", "puddle", "pavement", "tarmac", "deck", "slab")

    def _get_active_output_node(nt):
        if nt is None:
            return None
        return next(
            (n for n in nt.nodes if n.type == "OUTPUT_MATERIAL" and getattr(n, "is_active_output", True)),
            next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None),
        )

    def _unwrap_surface_wrappers(mat) -> bool:
        """Unwrap Cycles surface-wrapper node groups (e.g. atmospheric transmittance) & MixShader+Transparent."""
        if mat is None or mat.node_tree is None:
            return False
        nt = mat.node_tree
        out = _get_active_output_node(nt)
        if out is None or not out.inputs["Surface"].is_linked:
            return False
        changed = False
        # 1) Unwrap pass-through surface groups (e.g., Exchange atmospheric transmittance -> Surface)
        for _ in range(4):
            if not out.inputs["Surface"].is_linked:
                break
            surf_node = out.inputs["Surface"].links[0].from_node
            if surf_node.type == "REROUTE" and surf_node.inputs[0].is_linked:
                src_sock = surf_node.inputs[0].links[0].from_socket
                for lk in list(out.inputs["Surface"].links):
                    nt.links.remove(lk)
                nt.links.new(src_sock, out.inputs["Surface"])
                changed = True
                continue
            if surf_node.type == "GROUP" and surf_node.node_tree is not None:
                surf_in = next(
                    (inp for inp in surf_node.inputs if inp.type == "SHADER" and inp.is_linked),
                    None,
                )
                if surf_in is not None:
                    src_sock = surf_in.links[0].from_socket
                    for lk in list(out.inputs["Surface"].links):
                        nt.links.remove(lk)
                    nt.links.new(src_sock, out.inputs["Surface"])
                    changed = True
                    continue
            break

        # 2) Convert MixShader(BSDF_TRANSPARENT, BSDF_PRINCIPLED) -> BSDF_PRINCIPLED with Alpha wired!
        if out.inputs["Surface"].is_linked:
            surf_node = out.inputs["Surface"].links[0].from_node
            if surf_node.type == "MIX_SHADER":
                sh1 = surf_node.inputs[1].links[0].from_node if surf_node.inputs[1].is_linked else None
                sh2 = surf_node.inputs[2].links[0].from_node if surf_node.inputs[2].is_linked else None
                fac_in = surf_node.inputs[0]
                bsdf_n = None
                transp_slot = 0
                if sh1 and sh1.type == "BSDF_TRANSPARENT" and sh2 and sh2.type == "BSDF_PRINCIPLED":
                    bsdf_n = sh2
                    transp_slot = 1
                elif sh2 and sh2.type == "BSDF_TRANSPARENT" and sh1 and sh1.type == "BSDF_PRINCIPLED":
                    bsdf_n = sh1
                    transp_slot = 2
                if bsdf_n is not None:
                    alpha_in = bsdf_n.inputs.get("Alpha")
                    if alpha_in is not None:
                        if fac_in.is_linked:
                            fac_src = fac_in.links[0].from_socket
                            if transp_slot == 1:
                                for lk in list(alpha_in.links):
                                    nt.links.remove(lk)
                                nt.links.new(fac_src, alpha_in)
                            else:
                                inv = nt.nodes.new("ShaderNodeMath")
                                inv.operation = "SUBTRACT"
                                inv.use_clamp = True
                                inv.inputs[0].default_value = 1.0
                                nt.links.new(fac_src, inv.inputs[1])
                                for lk in list(alpha_in.links):
                                    nt.links.remove(lk)
                                nt.links.new(inv.outputs["Value"], alpha_in)
                        else:
                            fv = float(fac_in.default_value)
                            alpha_in.default_value = fv if transp_slot == 1 else (1.0 - fv)
                    for lk in list(out.inputs["Surface"].links):
                        nt.links.remove(lk)
                    nt.links.new(bsdf_n.outputs["BSDF"], out.inputs["Surface"])
                    mat["web_had_transparent_mix"] = True
                    changed = True
        return changed

    def _get_surface_bsdf(mat):
        if mat is None or mat.node_tree is None:
            return None
        nt = mat.node_tree
        out = _get_active_output_node(nt)
        if out and out.inputs["Surface"].is_linked:
            sn = out.inputs["Surface"].links[0].from_node
            if sn.type == "BSDF_PRINCIPLED":
                return sn
        return next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)

    def _image_has_real_alpha(img) -> bool:
        if img is None or img.size[0] <= 0 or img.size[1] <= 0:
            return False
        try:
            n = int(img.size[0]) * int(img.size[1])
            pix = np.empty(n * 4, dtype=np.float32)
            img.pixels.foreach_get(pix)
            a = pix[3::4]
            return bool(float(a.min()) < 0.95)
        except Exception:
            return False

    def _socket_reaches_alpha_source(sock) -> bool:
        if sock is None:
            return False
        if not sock.is_linked:
            return float(sock.default_value) < 0.98
        seen: set[int] = set()
        stack = [sock.links[0].from_node]
        while stack:
            nd = stack.pop()
            if nd is None or id(nd) in seen:
                continue
            seen.add(id(nd))
            if nd.type in {"TEX_IMAGE", "BSDF_TRANSPARENT", "TEX_NOISE", "TEX_CHECKER", "TEX_WAVE", "TEX_GRADIENT", "VALTORGB", "MAP_RANGE", "MATH"}:
                if nd.type == "TEX_IMAGE" and nd.image is None:
                    continue
                return True
            if nd.type == "GROUP" and nd.node_tree is not None:
                for gn in nd.node_tree.nodes:
                    if gn.type in {"TEX_IMAGE", "BSDF_TRANSPARENT"}:
                        return True
            for inp in getattr(nd, "inputs", []):
                for lk in getattr(inp, "links", []):
                    stack.append(lk.from_node)
        return False

    def classify_material_alpha(mat) -> str:
        """Classify material alpha mode: 'OPAQUE', 'MASK', 'DECAL', or 'GLASS'."""
        if mat is None or mat.node_tree is None:
            return "OPAQUE"
        explicit = mat.get("web_alpha_mode")
        if explicit in {"MASK", "DECAL", "GLASS", "OPAQUE"}:
            return str(explicit)
        low = mat.name.lower()
        nt = mat.node_tree
        out = _get_active_output_node(nt)
        if out and out.inputs["Surface"].is_linked:
            sn = out.inputs["Surface"].links[0].from_node
            if sn.type == "BSDF_GLASS":
                return "GLASS"
            if sn.type == "BSDF_TRANSPARENT":
                return "MASK" if any(t in low for t in MASK_NAME_TOKENS) else "DECAL"
        bsdf = _get_surface_bsdf(mat)
        has_transp_node = any(n.type == "BSDF_TRANSPARENT" for n in nt.nodes) or bool(mat.get("web_had_transparent_mix"))
        has_alpha_input = False
        has_transmission = False
        if bsdf is not None:
            trans = bsdf.inputs.get("Transmission Weight") or bsdf.inputs.get("Transmission")
            if trans and not trans.is_linked and float(trans.default_value) > 0.25:
                has_transmission = True
            alpha_in = bsdf.inputs.get("Alpha")
            if alpha_in is not None:
                has_alpha_input = _socket_reaches_alpha_source(alpha_in)

        if has_transmission or (any(t in low for t in GLASS_NAME_TOKENS) and (has_alpha_input or has_transp_node)):
            return "GLASS"
        if has_alpha_input or has_transp_node:
            if any(t in low for t in MASK_NAME_TOKENS):
                return "MASK"
            if any(t in low for t in DECAL_NAME_TOKENS):
                return "DECAL"
            if getattr(mat, "blend_method", "") == "CLIP":
                return "MASK"
            return "MASK" if "alpha" in low or "cutout" in low else "DECAL"
        return "OPAQUE"

    def _is_glass_or_pure_emissive(mat) -> bool:
        if mat is None or mat.node_tree is None:
            return False
        out = _get_active_output_node(mat.node_tree)
        if out is None or not out.inputs["Surface"].is_linked:
            return False
        surf = out.inputs["Surface"].links[0].from_node
        if surf.type in {"EMISSION", "BSDF_GLASS", "BSDF_TRANSPARENT"}:
            return True
        if surf.type == "BSDF_PRINCIPLED":
            trans = surf.inputs.get("Transmission Weight") or surf.inputs.get("Transmission")
            alpha = surf.inputs.get("Alpha")
            t_val = float(trans.default_value) if (trans and not trans.is_linked) else 0.0
            a_val = float(alpha.default_value) if (alpha and not alpha.is_linked) else 1.0
            if t_val >= 0.55 or a_val <= 0.35:
                return True
        return False

    def _is_simple_gltf_image_socket(sock, allow_normal_map: bool = False, allow_sep_color: bool = False) -> bool:
        """True if socket is unlinked OR driven directly by a glTF-native TEX_IMAGE (no procedural mix/noise/ramp)."""
        if sock is None or not sock.is_linked:
            return True
        from_node = sock.links[0].from_node
        if from_node.type == "TEX_IMAGE":
            return from_node.image is not None
        if allow_normal_map and from_node.type == "NORMAL_MAP":
            c_in = from_node.inputs.get("Color")
            return c_in is not None and c_in.is_linked and c_in.links[0].from_node.type == "TEX_IMAGE" and c_in.links[0].from_node.image is not None
        if allow_sep_color and from_node.type in {"SEPARATE_COLOR", "SEPRGB"}:
            c_in = from_node.inputs.get("Color") or from_node.inputs.get("Image")
            return c_in is not None and c_in.is_linked and c_in.links[0].from_node.type == "TEX_IMAGE" and c_in.links[0].from_node.image is not None
        return False

    def _is_native_gltf_alpha_socket(sock) -> bool:
        if sock is None or not sock.is_linked:
            return True
        fn = sock.links[0].from_node
        if fn.type == "TEX_IMAGE" and fn.image is not None and sock.links[0].from_socket.name == "Alpha":
            return True
        if fn.type == "MATH" and fn.operation == "GREATER_THAN" and fn.inputs[0].is_linked:
            inner = fn.inputs[0].links[0]
            return inner.from_node.type == "TEX_IMAGE" and inner.from_node.image is not None and inner.from_socket.name == "Alpha"
        return False

    def is_procedural_pbr_material(mat) -> bool:
        """True if material uses procedural/wrapped Cycles nodes that Blender's glTF exporter would drop or mis-handle."""
        if mat is None or mat.node_tree is None:
            return False
        if mat.name in overridden_mat_names:
            return False
        if _is_glass_or_pure_emissive(mat):
            return False
        nt = mat.node_tree
        out = _get_active_output_node(nt)
        if out is None or not out.inputs["Surface"].is_linked:
            return False
        surf = out.inputs["Surface"].links[0].from_node
        if surf.type != "BSDF_PRINCIPLED":
            return True
        if not _is_simple_gltf_image_socket(surf.inputs.get("Base Color")):
            return True
        if not _is_simple_gltf_image_socket(surf.inputs.get("Roughness"), allow_sep_color=True):
            return True
        if not _is_simple_gltf_image_socket(surf.inputs.get("Metallic"), allow_sep_color=True):
            return True
        if not _is_simple_gltf_image_socket(surf.inputs.get("Normal"), allow_normal_map=True):
            return True
        if not _is_native_gltf_alpha_socket(surf.inputs.get("Alpha")):
            return True
        em_col = surf.inputs.get("Emission Color")
        if em_col is not None and em_col.is_linked and not _is_simple_gltf_image_socket(em_col):
            return True
        disp = out.inputs.get("Displacement")
        if disp is not None and disp.is_linked and not (surf.inputs.get("Normal") and surf.inputs["Normal"].is_linked):
            return True
        return False

    def _trace_uv_transform(vec_sock) -> tuple[str, tuple[tuple[float, float], float, tuple[float, float]]]:
        """Trace a TEX_IMAGE Vector input to ('UV'|'WORLD', ((lx, ly), rot_z, (sx, sy)))."""
        if vec_sock is None or not vec_sock.is_linked:
            return "UV", ((0.0, 0.0), 0.0, (1.0, 1.0))
        loc = [0.0, 0.0]
        rot_z = 0.0
        scale = [1.0, 1.0]
        cur = vec_sock.links[0]
        seen: set[int] = set()
        for _ in range(16):
            nd = cur.from_node
            sname = cur.from_socket.name
            if nd is None or id(nd) in seen:
                break
            seen.add(id(nd))
            if nd.type == "REROUTE":
                if nd.inputs[0].is_linked:
                    cur = nd.inputs[0].links[0]
                    continue
                break
            if nd.type == "NEW_GEOMETRY":
                return "WORLD", ((0.0, 0.0), 0.0, (1.0, 1.0))
            if nd.type == "TEX_COORD":
                if sname == "UV":
                    return "UV", ((loc[0], loc[1]), rot_z, (scale[0], scale[1]))
                return "WORLD", ((0.0, 0.0), 0.0, (1.0, 1.0))
            if nd.type == "UVMAP":
                return "UV", ((loc[0], loc[1]), rot_z, (scale[0], scale[1]))
            if nd.type == "COMBXYZ":
                # Check if any X/Y/Z input traces back to NEW_GEOMETRY (world projection like BAY 04 decals!)
                c_seen: set[int] = set()
                c_stack = [lk.from_node for inp in nd.inputs for lk in inp.links]
                while c_stack:
                    cn = c_stack.pop()
                    if cn is None or id(cn) in c_seen:
                        continue
                    c_seen.add(id(cn))
                    if cn.type == "NEW_GEOMETRY":
                        return "WORLD", ((0.0, 0.0), 0.0, (1.0, 1.0))
                    if cn.type == "TEX_COORD":
                        return "WORLD", ((0.0, 0.0), 0.0, (1.0, 1.0))
                    for ci in getattr(cn, "inputs", []):
                        for clk in getattr(ci, "links", []):
                            c_stack.append(clk.from_node)
                return "WORLD", ((0.0, 0.0), 0.0, (1.0, 1.0))
            if nd.type == "MAPPING":
                m_loc = nd.inputs["Location"].default_value
                m_rot = nd.inputs["Rotation"].default_value
                m_sc = nd.inputs["Scale"].default_value
                sx_m = float(m_sc[0]) if abs(float(m_sc[0])) > 1e-6 else 1.0
                sy_m = float(m_sc[1]) if abs(float(m_sc[1])) > 1e-6 else 1.0
                if getattr(nd, "vector_type", "POINT") == "TEXTURE":
                    sx_m = 1.0 / sx_m
                    sy_m = 1.0 / sy_m
                scale[0] *= sx_m
                scale[1] *= sy_m
                loc[0] = loc[0] * sx_m + float(m_loc[0])
                loc[1] = loc[1] * sy_m + float(m_loc[1])
                rot_z += float(m_rot[2])
                if nd.inputs["Vector"].is_linked:
                    cur = nd.inputs["Vector"].links[0]
                    continue
                break
            if nd.type == "VECT_MATH":
                op = nd.operation
                if op == "SCALE":
                    sv = float(nd.inputs[3].default_value) if len(nd.inputs) > 3 else 1.0
                    scale[0] *= sv
                    scale[1] *= sv
                    if nd.inputs[0].is_linked:
                        cur = nd.inputs[0].links[0]
                        continue
                    break
                elif op == "MULTIPLY":
                    if nd.inputs[0].is_linked and not nd.inputs[1].is_linked:
                        mv = nd.inputs[1].default_value
                        scale[0] *= float(mv[0])
                        scale[1] *= float(mv[1])
                        cur = nd.inputs[0].links[0]
                        continue
                    elif nd.inputs[1].is_linked and not nd.inputs[0].is_linked:
                        mv = nd.inputs[0].default_value
                        scale[0] *= float(mv[0])
                        scale[1] *= float(mv[1])
                        cur = nd.inputs[1].links[0]
                        continue
                elif op in {"ADD", "SUBTRACT"}:
                    sgn = 1.0 if op == "ADD" else -1.0
                    if nd.inputs[0].is_linked and not nd.inputs[1].is_linked:
                        av = nd.inputs[1].default_value
                        loc[0] += sgn * float(av[0])
                        loc[1] += sgn * float(av[1])
                        cur = nd.inputs[0].links[0]
                        continue
                break
            # Any unknown coordinate generator node -> conservative WORLD
            return "WORLD", ((0.0, 0.0), 0.0, (1.0, 1.0))
        return "UV", ((loc[0], loc[1]), rot_z, (scale[0], scale[1]))

    def _trace_socket_images(root_sock, root_nt) -> dict[str, Any]:
        """Recursively trace upstream TEX_IMAGE nodes (crossing GROUP boundaries!), world deps, and tint factors."""
        results: list[dict[str, Any]] = []
        meta_flags = {
            "has_world_dep": False,
            "has_anti_roblox": False,
            "normal_strength": 1.0,
            "tint_rgb": [1.0, 1.0, 1.0],
        }
        if root_sock is None or not root_sock.is_linked:
            return {"images": results, **meta_flags}

        visited: set[tuple[int, int, str]] = set()

        def _walk(sock, cur_nt, group_stack: list[tuple[Any, Any]], priority: int) -> None:
            if sock is None or not sock.is_linked:
                return
            for lk in sock.links:
                nd = lk.from_node
                out_sname = lk.from_socket.name
                key = (id(cur_nt), id(nd), out_sname)
                if key in visited:
                    continue
                visited.add(key)

                if nd.type == "TEX_IMAGE":
                    if nd.image is not None and nd.image.size[0] > 0 and nd.image.size[1] > 0:
                        coord_kind, uv_xform = _trace_uv_transform(nd.inputs.get("Vector"))
                        if coord_kind == "WORLD":
                            meta_flags["has_world_dep"] = True
                        results.append({
                            "node": nd,
                            "image": nd.image,
                            "socket_name": out_sname,
                            "priority": priority,
                            "coord_kind": coord_kind,
                            "uv_xform": uv_xform,
                        })
                    continue

                if nd.type == "NEW_GEOMETRY":
                    meta_flags["has_world_dep"] = True
                    continue

                if nd.type == "NORMAL_MAP":
                    st_in = nd.inputs.get("Strength")
                    if st_in is not None and not st_in.is_linked:
                        meta_flags["normal_strength"] = max(0.05, min(2.0, float(st_in.default_value)))
                    _walk(nd.inputs.get("Color"), cur_nt, group_stack, priority)
                    continue

                if nd.type == "GROUP" and nd.node_tree is not None:
                    gname_low = nd.node_tree.name.lower()
                    if "antiroblox" in gname_low or "weathering" in gname_low:
                        meta_flags["has_anti_roblox"] = True
                    g_out = next((gn for gn in nd.node_tree.nodes if gn.type == "GROUP_OUTPUT" and getattr(gn, "is_active_output", True)), None)
                    if g_out is None:
                        g_out = next((gn for gn in nd.node_tree.nodes if gn.type == "GROUP_OUTPUT"), None)
                    if g_out is not None:
                        target_in = g_out.inputs.get(out_sname)
                        if target_in is not None and target_in.is_linked:
                            _walk(target_in, nd.node_tree, group_stack + [(nd, cur_nt)], priority)
                    continue

                if nd.type == "GROUP_INPUT" and group_stack:
                    outer_grp, outer_nt = group_stack[-1]
                    ext_in = outer_grp.inputs.get(out_sname)
                    if ext_in is not None and ext_in.is_linked:
                        _walk(ext_in, outer_nt, group_stack[:-1], priority)
                    continue

                if nd.type == "REROUTE":
                    _walk(nd.inputs[0], cur_nt, group_stack, priority)
                    continue

                if nd.type == "MIX_RGB":
                    btype = getattr(nd, "blend_type", "MIX")
                    fac_in, c1_in, c2_in = nd.inputs[0], nd.inputs[1], nd.inputs[2]
                    if btype == "MULTIPLY" and c1_in.is_linked and not c2_in.is_linked and not fac_in.is_linked:
                        fv = max(0.0, min(1.0, float(fac_in.default_value)))
                        c2 = c2_in.default_value
                        for ch in range(3):
                            meta_flags["tint_rgb"][ch] *= (1.0 - fv) + fv * max(0.05, min(1.0, float(c2[ch])))
                    _walk(c1_in, cur_nt, group_stack, priority)
                    _walk(c2_in, cur_nt, group_stack, priority + 2)
                    # Follow Factor only to detect world dependency (don't treat mask as primary albedo)
                    if fac_in.is_linked:
                        f_seen: set[int] = set()
                        f_st = [fac_in.links[0].from_node]
                        while f_st:
                            fn = f_st.pop()
                            if fn is None or id(fn) in f_seen:
                                continue
                            f_seen.add(id(fn))
                            if fn.type == "NEW_GEOMETRY":
                                meta_flags["has_world_dep"] = True
                                break
                            for fi in getattr(fn, "inputs", []):
                                for flk in getattr(fi, "links", []):
                                    f_st.append(flk.from_node)
                    continue

                if nd.type == "MIX":
                    btype = getattr(nd, "blend_type", "MIX")
                    # RGBA Mix inputs: Factor(0), A(6), B(7) or A/B by name
                    a_in = next((i for i in nd.inputs if i.name == "A" and i.enabled), None) or (nd.inputs[6] if len(nd.inputs) > 6 else None)
                    b_in = next((i for i in nd.inputs if i.name == "B" and i.enabled), None) or (nd.inputs[7] if len(nd.inputs) > 7 else None)
                    fac_in = nd.inputs[0]
                    if btype == "MULTIPLY" and a_in and b_in and a_in.is_linked and not b_in.is_linked and not fac_in.is_linked and hasattr(b_in.default_value, "__len__"):
                        fv = max(0.0, min(1.0, float(fac_in.default_value)))
                        c2 = b_in.default_value
                        for ch in range(3):
                            meta_flags["tint_rgb"][ch] *= (1.0 - fv) + fv * max(0.05, min(1.0, float(c2[ch])))
                    if a_in:
                        _walk(a_in, cur_nt, group_stack, priority)
                    if b_in:
                        _walk(b_in, cur_nt, group_stack, priority + 2)
                    continue

                if nd.type == "HUE_SAT":
                    v_in = nd.inputs.get("Value")
                    if v_in is not None and not v_in.is_linked:
                        vv = max(0.25, min(1.2, float(v_in.default_value)))
                        for ch in range(3):
                            meta_flags["tint_rgb"][ch] *= vv
                    _walk(nd.inputs.get("Color"), cur_nt, group_stack, priority)
                    continue

                if nd.type == "BUMP":
                    _walk(nd.inputs.get("Normal"), cur_nt, group_stack, priority)
                    _walk(nd.inputs.get("Height"), cur_nt, group_stack, priority + 3)
                    continue

                # Generic pass-through (MATH, MAP_RANGE, VALTORGB, RGBTOBW, SEPARATE_COLOR, BRIGHTCONTRAST, GAMMA, INVERT)
                for idx_i, inp in enumerate(nd.inputs):
                    if inp.is_linked:
                        _walk(inp, cur_nt, group_stack, priority + (0 if idx_i == 0 else 1))

        _walk(root_sock, root_nt, [], 0)
        return {"images": results, **meta_flags}

    def _pick_primary_image(
        cands: list[dict[str, Any]],
        prefer_tokens: tuple[str, ...],
        avoid_tokens: tuple[str, ...] = ("runoff", "basins", "disp", "height", "mask"),
        require_uv: bool = True,
    ) -> dict[str, Any] | None:
        if not cands:
            return None
        pool = [c for c in cands if c["coord_kind"] == "UV"] if require_uv else list(cands)
        if not pool and not require_uv:
            pool = list(cands)
        if not pool:
            return None

        def _score(c: dict[str, Any]) -> tuple[int, int, int, int]:
            nm = c["image"].name.lower()
            avoid = 1 if any(t in nm for t in avoid_tokens) else 0
            pref = 1 if any(t in nm for t in prefer_tokens) else 0
            res_max = max(int(c["image"].size[0]), int(c["image"].size[1]))
            # Higher tuple is better: not avoided, preferred token, lower branch priority, higher res
            return (-avoid, pref, -int(c["priority"]), res_max)

        pool.sort(key=_score, reverse=True)
        return pool[0]

    def _read_image_rgba_resized(img, target_w: int, target_h: int) -> np.ndarray:
        """Read image pixels resized to (target_h, target_w, 4) float32 cleanly in memory without mutating source."""
        w, h = int(img.size[0]), int(img.size[1])
        if w == target_w and h == target_h:
            pix = np.empty(w * h * 4, dtype=np.float32)
            img.pixels.foreach_get(pix)
            return pix.reshape((h, w, 4))
        tmp = img.copy()
        try:
            tmp.scale(target_w, target_h)
            pix = np.empty(target_w * target_h * 4, dtype=np.float32)
            tmp.pixels.foreach_get(pix)
            return pix.reshape((target_h, target_w, 4))
        finally:
            bpy.data.images.remove(tmp)

    def _pack_rgba_base_and_alpha(
        base_img,
        base_color_rgba: tuple[float, float, float, float],
        alpha_img,
        alpha_socket_name: str,
        out_name: str,
        max_dim: int,
    ):
        """Combine BaseColor RGB + Alpha/Opacity mask into a single crisp packed RGBA image (never opaque!)."""
        w0 = int(base_img.size[0]) if base_img is not None else 0
        h0 = int(base_img.size[1]) if base_img is not None else 0
        w1 = int(alpha_img.size[0]) if alpha_img is not None else 0
        h1 = int(alpha_img.size[1]) if alpha_img is not None else 0
        tw = max(w0, w1, 64)
        th = max(h0, h1, 64)
        if max(tw, th) > max_dim:
            sc = max_dim / float(max(tw, th))
            tw = max(4, int(round(tw * sc)))
            th = max(4, int(round(th * sc)))

        out = np.ones((th, tw, 4), dtype=np.float32)
        if base_img is not None:
            bc_arr = _read_image_rgba_resized(base_img, tw, th)
            out[:, :, :3] = bc_arr[:, :, :3]
        else:
            # Convert linear BSDF default_value to sRGB encoding for 8-bit sRGB image buffer
            for ch in range(3):
                lin = max(0.0, min(1.0, float(base_color_rgba[ch])))
                srgb = 12.92 * lin if lin <= 0.0031308 else (1.055 * (lin ** (1.0 / 2.4)) - 0.055)
                out[:, :, ch] = srgb

        if alpha_img is not None:
            a_arr = _read_image_rgba_resized(alpha_img, tw, th)
            if alpha_socket_name == "Alpha":
                a_ch = a_arr[:, :, 3]
            else:
                a_ch = 0.299 * a_arr[:, :, 0] + 0.587 * a_arr[:, :, 1] + 0.114 * a_arr[:, :, 2]
            out[:, :, 3] = np.clip(a_ch, 0.0, 1.0)
        else:
            out[:, :, 3] = max(0.0, min(1.0, float(base_color_rgba[3])))

        new_img = bpy.data.images.new(name=out_name, width=tw, height=th, alpha=True, float_buffer=False)
        new_img.colorspace_settings.name = "sRGB"
        new_img.pixels.foreach_set(out.ravel())
        new_img.pack()
        baked_image_names.add(new_img.name)
        return new_img

    def _attach_gltf_ao_on_uv2(mat, ao_img, uv_name: str = "UV_Lightmap") -> None:
        """Attach baked Cycles AO texture on UV_Lightmap (TEXCOORD_1) to glTF Material Output -> Occlusion."""
        if mat is None or mat.node_tree is None or ao_img is None:
            return
        nt = mat.node_tree
        gltf_node = next((n for n in nt.nodes if n.type == "GROUP" and n.node_tree == gltf_group), None)
        if gltf_node is None:
            gltf_node = nt.nodes.new("ShaderNodeGroup")
            gltf_node.node_tree = gltf_group
            gltf_node.location = (240, -560)
        occ_in = gltf_node.inputs.get("Occlusion")
        if occ_in is None:
            return
        for lk in list(occ_in.links):
            nt.links.remove(lk)
        uv_n = nt.nodes.new("ShaderNodeUVMap")
        uv_n.uv_map = uv_name
        uv_n.location = (-440, -560)
        t_ao = nt.nodes.new("ShaderNodeTexImage")
        t_ao.image = ao_img
        t_ao.location = (-160, -560)
        nt.links.new(uv_n.outputs["UV"], t_ao.inputs["Vector"])
        nt.links.new(t_ao.outputs["Color"], occ_in)

    def _wire_uv_mapping(nt, uv_name: str, uv_xform: tuple[tuple[float, float], float, tuple[float, float]]):
        """Create ShaderNodeUVMap -> optional ShaderNodeMapping (exports natively as KHR_texture_transform)."""
        uv_n = nt.nodes.new("ShaderNodeUVMap")
        uv_n.uv_map = uv_name
        uv_n.location = (-860, 0)
        (lx, ly), rz, (sx, sy) = uv_xform
        needs_map = (
            abs(lx) > 1e-4 or abs(ly) > 1e-4 or abs(rz) > 1e-4
            or abs(sx - 1.0) > 1e-4 or abs(sy - 1.0) > 1e-4
        )
        if not needs_map:
            return uv_n.outputs["UV"]
        mp = nt.nodes.new("ShaderNodeMapping")
        mp.vector_type = "POINT"
        mp.location = (-660, 0)
        mp.inputs["Location"].default_value = (float(lx), float(ly), 0.0)
        mp.inputs["Rotation"].default_value = (0.0, 0.0, float(rz))
        mp.inputs["Scale"].default_value = (float(sx), float(sy), 1.0)
        nt.links.new(uv_n.outputs["UV"], mp.inputs["Vector"])
        return mp.outputs["Vector"]

    def _build_clean_gltf_material(
        mat,
        uv_name: str,
        uv_xform: tuple[tuple[float, float], float, tuple[float, float]],
        bc_img=None,
        bc_default: tuple[float, float, float, float] = (0.5, 0.5, 0.5, 1.0),
        tint_rgb: tuple[float, float, float] = (1.0, 1.0, 1.0),
        rgh_img=None,
        rgh_default: float = 0.6,
        met_img=None,
        met_default: float = 0.0,
        nrm_img=None,
        nrm_strength: float = 1.0,
        emit_img=None,
        emit_color: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 1.0),
        emit_strength: float = 0.0,
        alpha_kind: str = "OPAQUE",
        alpha_default: float = 1.0,
        ao_img=None,
        ao_uv_name: str = "UV_Lightmap",
    ) -> None:
        """Rebuild material node tree as a spotless glTF-native Principled BSDF preserving UV0 tiling & UV2 AO."""
        if mat.node_tree is None:
            mat.use_nodes = True
        nt = mat.node_tree
        nt.nodes.clear()
        m_out = nt.nodes.new("ShaderNodeOutputMaterial")
        m_out.location = (460, 0)
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        bsdf.location = (120, 0)
        nt.links.new(bsdf.outputs["BSDF"], m_out.inputs["Surface"])

        vec_out = _wire_uv_mapping(nt, uv_name, uv_xform)

        # Base Color (+ optional restrained baseColorFactor tint via Mix MULTIPLY)
        bc_node = None
        if bc_img is not None:
            bc_node = nt.nodes.new("ShaderNodeTexImage")
            bc_node.image = bc_img
            bc_node.location = (-380, 280)
            nt.links.new(vec_out, bc_node.inputs["Vector"])
            tr, tg, tb = [max(0.35, min(1.0, float(c))) for c in tint_rgb]
            if tr < 0.99 or tg < 0.99 or tb < 0.99:
                mx = nt.nodes.new("ShaderNodeMix")
                mx.data_type = "RGBA"
                mx.blend_type = "MULTIPLY"
                mx.inputs["Factor"].default_value = 1.0
                mx.inputs["B"].default_value = (tr, tg, tb, 1.0)
                mx.location = (-100, 280)
                nt.links.new(bc_node.outputs["Color"], mx.inputs["A"])
                nt.links.new(mx.outputs["Result"], bsdf.inputs["Base Color"])
            else:
                nt.links.new(bc_node.outputs["Color"], bsdf.inputs["Base Color"])
        else:
            tr, tg, tb = [max(0.35, min(1.0, float(c))) for c in tint_rgb]
            bsdf.inputs["Base Color"].default_value = (
                max(0.0, min(1.0, float(bc_default[0]) * tr)),
                max(0.0, min(1.0, float(bc_default[1]) * tg)),
                max(0.0, min(1.0, float(bc_default[2]) * tb)),
                1.0,
            )

        # Roughness
        if rgh_img is not None:
            rgh_img.colorspace_settings.name = "Non-Color"
            t_rgh = nt.nodes.new("ShaderNodeTexImage")
            t_rgh.image = rgh_img
            t_rgh.location = (-380, 40)
            nt.links.new(vec_out, t_rgh.inputs["Vector"])
            nt.links.new(t_rgh.outputs["Color"], bsdf.inputs["Roughness"])
        else:
            bsdf.inputs["Roughness"].default_value = max(0.04, min(1.0, float(rgh_default)))

        # Metallic
        if met_img is not None:
            met_img.colorspace_settings.name = "Non-Color"
            t_met = nt.nodes.new("ShaderNodeTexImage")
            t_met.image = met_img
            t_met.location = (-380, -200)
            nt.links.new(vec_out, t_met.inputs["Vector"])
            nt.links.new(t_met.outputs["Color"], bsdf.inputs["Metallic"])
        else:
            bsdf.inputs["Metallic"].default_value = max(0.0, min(1.0, float(met_default)))

        # Tangent-space Normal Map
        if nrm_img is not None:
            nrm_img.colorspace_settings.name = "Non-Color"
            t_nrm = nt.nodes.new("ShaderNodeTexImage")
            t_nrm.image = nrm_img
            t_nrm.location = (-380, -440)
            nt.links.new(vec_out, t_nrm.inputs["Vector"])
            nmap = nt.nodes.new("ShaderNodeNormalMap")
            nmap.location = (-120, -440)
            nmap.inputs["Strength"].default_value = max(0.1, min(2.0, float(nrm_strength)))
            nt.links.new(t_nrm.outputs["Color"], nmap.inputs["Color"])
            nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])

        # Emission
        if emit_img is not None:
            t_em = nt.nodes.new("ShaderNodeTexImage")
            t_em.image = emit_img
            t_em.location = (-380, -680)
            nt.links.new(vec_out, t_em.inputs["Vector"])
            nt.links.new(t_em.outputs["Color"], bsdf.inputs["Emission Color"])
            bsdf.inputs["Emission Strength"].default_value = max(1.0, float(emit_strength) if emit_strength > 0.01 else 2.5)
        elif emit_strength > 0.01:
            bsdf.inputs["Emission Color"].default_value = tuple(emit_color[:4]) if len(emit_color) >= 4 else (emit_color[0], emit_color[1], emit_color[2], 1.0)
            bsdf.inputs["Emission Strength"].default_value = float(emit_strength)

        # Alpha (MASK vs DECAL/GLASS vs OPAQUE — NEVER flatten alpha materials to opaque!)
        if alpha_kind == "MASK":
            if bc_node is not None:
                gt = nt.nodes.new("ShaderNodeMath")
                gt.operation = "GREATER_THAN"
                gt.inputs[1].default_value = 0.35
                gt.location = (-100, -60)
                nt.links.new(bc_node.outputs["Alpha"], gt.inputs[0])
                nt.links.new(gt.outputs["Value"], bsdf.inputs["Alpha"])
            else:
                bsdf.inputs["Alpha"].default_value = max(0.0, min(1.0, float(alpha_default)))
            mat["web_alpha_mode"] = "MASK"
            if hasattr(mat, "blend_method"):
                try:
                    mat.blend_method = "CLIP"
                except Exception:
                    pass
            if hasattr(mat, "alpha_threshold"):
                mat.alpha_threshold = 0.35
        elif alpha_kind in {"DECAL", "GLASS"}:
            if bc_node is not None:
                nt.links.new(bc_node.outputs["Alpha"], bsdf.inputs["Alpha"])
            else:
                bsdf.inputs["Alpha"].default_value = max(0.05, min(0.95, float(alpha_default)))
            mat["web_alpha_mode"] = alpha_kind
            if hasattr(mat, "blend_method"):
                try:
                    mat.blend_method = "BLEND"
                except Exception:
                    pass
        else:
            bsdf.inputs["Alpha"].default_value = 1.0
            mat["web_alpha_mode"] = "OPAQUE"

        mat.use_backface_culling = False
        if ao_img is not None:
            _attach_gltf_ao_on_uv2(mat, ao_img, ao_uv_name)

    def _collect_principled_nodes(nt, visited: set[int] | None = None) -> list[Any]:
        if visited is None:
            visited = set()
        if nt is None or id(nt) in visited:
            return []
        visited.add(id(nt))
        found: list[Any] = []
        for n in nt.nodes:
            if n.type == "BSDF_PRINCIPLED":
                found.append((nt, n))
            elif n.type == "GROUP" and n.node_tree is not None:
                found.extend(_collect_principled_nodes(n.node_tree, visited))
        return found

    def _setup_bake_target(mat, img, uv_name: str):
        nt = mat.node_tree
        for n in nt.nodes:
            n.select = False
        uv_node = nt.nodes.new("ShaderNodeUVMap")
        uv_node.uv_map = uv_name
        tex_node = nt.nodes.new("ShaderNodeTexImage")
        tex_node.image = img
        nt.links.new(uv_node.outputs["UV"], tex_node.inputs["Vector"])
        tex_node.select = True
        nt.nodes.active = tex_node
        return uv_node, tex_node

    def _bake_socket_via_emission(obj, mat, from_socket, res: int, margin: int, uv_name: str, img_name: str, cs: str = "Non-Color"):
        """Bake any scalar/color node socket cleanly via temporary Emission -> Output (1 sample, exact)."""
        nt = mat.node_tree
        out = _get_active_output_node(nt)
        if out is None:
            return None
        orig_links = [(lk.from_socket, out.inputs["Surface"]) for lk in list(out.inputs["Surface"].links)]
        emit = nt.nodes.new("ShaderNodeEmission")
        emit.inputs["Strength"].default_value = 1.0
        img = bpy.data.images.new(name=img_name, width=res, height=res, alpha=False, float_buffer=False)
        img.colorspace_settings.name = cs
        uv_n, tex_n = _setup_bake_target(mat, img, uv_name)
        prev_samples = scene.cycles.samples
        try:
            for lk in list(out.inputs["Surface"].links):
                nt.links.remove(lk)
            nt.links.new(from_socket, emit.inputs["Color"])
            nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])
            scene.cycles.samples = 1
            scene.cycles.bake_type = "EMIT"
            bpy.ops.object.bake(type="EMIT", uv_layer=uv_name, margin=margin, use_clear=True)
            img.pack()
            baked_image_names.add(img.name)
            return img
        finally:
            scene.cycles.samples = prev_samples
            for lk in list(out.inputs["Surface"].links):
                nt.links.remove(lk)
            for fs, ts in orig_links:
                nt.links.new(fs, ts)
            nt.nodes.remove(emit)
            nt.nodes.remove(tex_n)
            nt.nodes.remove(uv_n)

    def _smart_project_uv(obj, uv_name: str, margin_uv: float = 0.018):
        mesh = obj.data
        uv = mesh.uv_layers.get(uv_name) or mesh.uv_layers.new(name=uv_name)
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        mesh.uv_layers.active = uv
        bpy.ops.object.mode_set(mode="EDIT")
        try:
            bpy.ops.mesh.select_all(action="SELECT")
            bpy.ops.uv.smart_project(
                angle_limit=math.radians(66.0),
                island_margin=margin_uv,
                area_weight=0.0,
                correct_aspect=True,
                scale_to_bounds=True,
            )
        finally:
            if bpy.context.mode != "OBJECT":
                bpy.ops.object.mode_set(mode="OBJECT")
        return uv

    def _ensure_uv0_and_uv2(obj, create_uv2: bool = True) -> tuple[str, str | None]:
        """Guarantee UVMap at index 0 (TEXCOORD_0) and optional non-overlapping UV_Lightmap at index 1 (TEXCOORD_1)."""
        mesh = obj.data
        if len(mesh.uv_layers) == 0:
            _smart_project_uv(obj, "UVMap", margin_uv=0.015)
        else:
            active_uv = next((uv for uv in mesh.uv_layers if uv.active_render), mesh.uv_layers[0])
            if active_uv.name != "UVMap":
                old_nm = active_uv.name
                ex = mesh.uv_layers.get("UVMap")
                if ex is not None and ex != active_uv:
                    ex.name = "_UV_Old"
                active_uv.name = "UVMap"
                for slot in obj.material_slots:
                    if slot.material and slot.material.node_tree:
                        for nd in slot.material.node_tree.nodes:
                            if nd.type == "UVMAP" and nd.uv_map == old_nm:
                                nd.uv_map = "UVMap"
            # Remove extraneous secondary UV layers (except UVMap and UV_Lightmap) so indices stay strictly 0 & 1!
            for uvl in list(mesh.uv_layers):
                if uvl.name not in {"UVMap", "UV_Lightmap"}:
                    mesh.uv_layers.remove(uvl)

        uv2_name = None
        if create_uv2:
            if "UV_Lightmap" not in mesh.uv_layers:
                _smart_project_uv(obj, "UV_Lightmap", margin_uv=0.02)
            uv2_name = "UV_Lightmap"

        # Restore UVMap as active + active_render so Cycles evaluates UV0 textures properly during bake
        if "UVMap" in mesh.uv_layers:
            mesh.uv_layers["UVMap"].active = True
            mesh.uv_layers["UVMap"].active_render = True
        return "UVMap", uv2_name

    # --- 4.0A. Unwrap Surface Wrapper Groups (e.g. atmospheric transmittance, MixShader+Transparent) ---
    for m in list(bpy.data.materials):
        if m.users > 0 and m.node_tree is not None:
            _unwrap_surface_wrappers(m)

    # --- 4.0B. Configure Cycles Baking Settings (if any baking will occur) ---
    bake_pbr_enabled = bool(args.bake_lightmap) if args.bake_pbr is None else bool(args.bake_pbr)
    tiling_pbr_enabled = bool(args.tiling_pbr)

    if bake_pbr_enabled or args.bake_lightmap or tiling_pbr_enabled:
        configure_cycles(device, args.threads)
        scene.cycles.use_adaptive_sampling = True
        scene.cycles.adaptive_threshold = 0.05
        scene.cycles.use_denoising = (int(args.bake_samples) >= 12 and active_device != "CPU")
        scene.cycles.max_bounces = 4
        scene.cycles.diffuse_bounces = 3
        scene.cycles.glossy_bounces = 1
        scene.cycles.transmission_bounces = 2
        scene.cycles.volume_bounces = 0
        scene.render.bake.target = "IMAGE_TEXTURES"
        scene.render.bake.use_clear = True
        scene.render.bake.margin_type = "EXTEND"

    # --- 4.0C. Detect Planar Wet-Floor Reflectors & Bake Optional UV2 World-Space Puddle Mask ---
    # Must happen BEFORE --material-overrides or UV0 tiling extraction simplifies the floor shader!
    puddle_baked_objs: set[str] = set()
    for obj in scene.objects:
        if not is_static_mesh_obj(obj) or obj.get("web_zone") != "near":
            continue
        corners = [obj.matrix_world @ Vector(b) for b in obj.bound_box]
        xs = [p.x for p in corners]
        ys = [p.y for p in corners]
        zs = [p.z for p in corners]
        x_span = max(xs) - min(xs)
        y_span = max(ys) - min(ys)
        z_span = max(zs) - min(zs)
        horiz_span = max(x_span, y_span)
        footprint = x_span * y_span
        if footprint < 4.0 or horiz_span < 2.0:
            continue
        if z_span > max(0.38, 0.08 * horiz_span):
            continue
        mats = [s.material for s in obj.material_slots if s.material is not None]
        if not mats:
            continue
        prim_mat = mats[0]
        if classify_material_alpha(prim_mat) != "OPAQUE":
            continue
        nm_comb = f"{obj.name} {prim_mat.name}".lower()
        is_floor_named = any(tok in nm_comb for tok in FLOOR_NAME_TOKENS)
        bsdf_f = _get_surface_bsdf(prim_mat)
        low_rough = False
        has_world_puddle = False
        if bsdf_f is not None:
            r_in = bsdf_f.inputs.get("Roughness")
            if r_in is not None:
                if not r_in.is_linked and float(r_in.default_value) < 0.45:
                    low_rough = True
                elif r_in.is_linked:
                    r_trace = _trace_socket_images(r_in, prim_mat.node_tree)
                    has_world_puddle = bool(r_trace["has_world_dep"])
                    if "wet" in nm_comb or "puddle" in nm_comb or "court" in nm_comb or "asphalt" in nm_comb:
                        low_rough = True
        if not (is_floor_named or low_rough):
            continue

        # Median top vertex height in Blender Z -> Three.js Y
        n_verts = len(obj.data.vertices)
        sample_step = max(1, n_verts // 2000)
        vz = [(obj.matrix_world @ obj.data.vertices[idx].co).z for idx in range(0, n_verts, sample_step)]
        plane_y = float(np.median(vz)) if vz else float(max(zs))
        bmin_g = vec_yup(Vector((min(xs), max(ys), min(zs))))
        bmax_g = vec_yup(Vector((max(xs), min(ys), max(zs))))
        puddle_rel = None
        puddle_uv_ch = 1

        if has_world_puddle and (args.bake_lightmap or tiling_pbr_enabled):
            if obj.data.users > 1:
                obj.data = obj.data.copy()
            _ensure_uv0_and_uv2(obj, create_uv2=True)
            p_res = min(512, max(256, int(args.bake_size) // 2 if int(args.bake_size) >= 512 else int(args.bake_size)))
            p_margin = max(4, p_res // 64)
            p_slug = safe_slug(obj.name)
            p_img = bpy.data.images.new(name=f"PUDDLE_RGH_{p_slug}", width=p_res, height=p_res, alpha=False, float_buffer=False)
            p_img.colorspace_settings.name = "Non-Color"
            baked_image_names.add(p_img.name)
            tmp_pn = [_setup_bake_target(m, p_img, "UV_Lightmap") for m in mats if m.node_tree]
            try:
                bpy.ops.object.select_all(action="DESELECT")
                obj.select_set(True)
                bpy.context.view_layer.objects.active = obj
                scene.cycles.samples = 1
                scene.cycles.bake_type = "ROUGHNESS"
                bpy.ops.object.bake(type="ROUGHNESS", uv_layer="UV_Lightmap", margin=p_margin, use_clear=True)
                ppix = np.empty(p_res * p_res * 4, dtype=np.float32)
                p_img.pixels.foreach_get(ppix)
                pr = ppix.reshape((p_res, p_res, 4))[:, :, 0]
                if float(pr.std()) > 0.015 and float(pr.min()) < 0.60:
                    lm_dir = outdir / "lightmaps"
                    lm_dir.mkdir(parents=True, exist_ok=True)
                    puddle_rel = f"lightmaps/puddle_{p_slug}.png"
                    p_img.filepath_raw = str(outdir / puddle_rel)
                    p_img.file_format = "PNG"
                    p_img.save()
                    puddle_baked_objs.add(obj.name)
            except Exception as exc:
                print(f"[web_export] WARN: Puddle roughness mask bake skipped on {obj.name}: {exc}")
            finally:
                for m, (uv_n, tn) in zip([m for m in mats if m.node_tree], tmp_pn):
                    m.node_tree.nodes.remove(tn)
                    m.node_tree.nodes.remove(uv_n)
                bpy.data.images.remove(p_img)

        planar_reflectors.append({
            "object": obj.name,
            "material": prim_mat.name,
            "plane_y": round(plane_y, 5),
            "bounds_min": [round(min(bmin_g[i], bmax_g[i]), 4) for i in range(3)],
            "bounds_max": [round(max(bmin_g[i], bmax_g[i]), 4) for i in range(3)],
            "puddle_map": puddle_rel,
            "puddle_uv_channel": puddle_uv_ch if puddle_rel else 0,
            "strength": 0.88 if puddle_rel else 0.72,
        })

    # --- 4.0D. Apply Optional --material-overrides <json> (Seamless Concept-Matched PBR Swaps!) ---
    def _load_override_image(path_str: str | None, base_dir: Path, cs: str) -> Any | None:
        if not path_str:
            return None
        p = Path(path_str).expanduser()
        if not p.is_absolute():
            p = (base_dir / p).resolve()
        if not p.is_file():
            print(f"[web_export] WARN: Material override image not found: {p}")
            return None
        img = bpy.data.images.load(str(p), check_existing=True)
        img.colorspace_settings.name = cs
        try:
            img.pack()
        except Exception:
            pass
        return img

    def _discover_dir_pbr(dir_path: Path) -> dict[str, str]:
        found: dict[str, str] = {}
        if not dir_path.is_dir():
            return found
        files = sorted(f for f in dir_path.iterdir() if f.is_file() and f.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".exr"})
        patterns = {
            "albedo": ("albedo", "basecolor", "base_color", "diff", "diffuse", "color"),
            "normal": ("normal_gl", "nor_gl", "normal", "norm"),
            "roughness": ("roughness", "rough"),
            "metallic": ("metallic", "metal"),
            "alpha": ("alpha", "opacity"),
            "emissive": ("emissive", "emit"),
        }
        for key, toks in patterns.items():
            for f in files:
                stem = f.stem.lower()
                if any(stem == t or stem.startswith(t + "_") or stem.endswith("_" + t) or t in stem for t in toks):
                    found[key] = str(f)
                    break
        return found

    if args.material_overrides:
        ov_path = Path(args.material_overrides).expanduser().resolve()
        ov_raw = json.loads(ov_path.read_text(encoding="utf-8"))
        ov_base = ov_path.parent
        rules: list[dict[str, Any]] = []
        if isinstance(ov_raw, dict) and isinstance(ov_raw.get("overrides"), list):
            rules = [r for r in ov_raw["overrides"] if isinstance(r, dict)]
        elif isinstance(ov_raw, dict):
            for pat, cfg in ov_raw.items():
                if isinstance(cfg, dict):
                    r = dict(cfg)
                    r.setdefault("match", pat)
                    rules.append(r)
        elif isinstance(ov_raw, list):
            rules = [r for r in ov_raw if isinstance(r, dict)]

        for rule in rules:
            pat = str(rule.get("match", "")).strip()
            if not pat:
                continue
            dir_maps: dict[str, str] = {}
            if rule.get("dir"):
                dp = Path(str(rule["dir"])).expanduser()
                if not dp.is_absolute():
                    dp = (ov_base / dp).resolve()
                dir_maps = _discover_dir_pbr(dp)

            albedo_p = rule.get("albedo") or rule.get("base_color") or dir_maps.get("albedo")
            normal_p = rule.get("normal") or dir_maps.get("normal")
            rough_p = rule.get("roughness") or dir_maps.get("roughness")
            metal_p = rule.get("metallic") or dir_maps.get("metallic")
            alpha_p = rule.get("alpha") or dir_maps.get("alpha")
            emit_p = rule.get("emissive") or dir_maps.get("emissive")

            bc_ov = _load_override_image(albedo_p, ov_base, "sRGB")
            nrm_ov = _load_override_image(normal_p, ov_base, "Non-Color")
            rgh_ov = _load_override_image(rough_p, ov_base, "Non-Color")
            met_ov = _load_override_image(metal_p, ov_base, "Non-Color")
            alp_ov = _load_override_image(alpha_p, ov_base, "Non-Color")
            em_ov = _load_override_image(emit_p, ov_base, "sRGB")

            matched_mats = [
                m for m in bpy.data.materials
                if m.users > 0 and (
                    fnmatch.fnmatchcase(m.name.lower(), pat.lower())
                    or pat.lower() in m.name.lower()
                )
            ]
            for m in matched_mats:
                # Preserve existing UV scale unless rule explicitly supplies uv_scale
                existing_xform = ((0.0, 0.0), 0.0, (1.0, 1.0))
                bsdf_old = _get_surface_bsdf(m)
                if bsdf_old and bsdf_old.inputs.get("Base Color") and bsdf_old.inputs["Base Color"].is_linked:
                    tr_old = _trace_socket_images(bsdf_old.inputs["Base Color"], m.node_tree)
                    best_old = _pick_primary_image(tr_old["images"], ("diff", "albedo", "color"))
                    if best_old is not None:
                        existing_xform = best_old["uv_xform"]
                if "uv_scale" in rule:
                    uvs = rule["uv_scale"]
                    if isinstance(uvs, (int, float)):
                        existing_xform = ((0.0, 0.0), 0.0, (float(uvs), float(uvs)))
                    elif isinstance(uvs, list) and len(uvs) >= 2:
                        existing_xform = ((0.0, 0.0), 0.0, (float(uvs[0]), float(uvs[1])))

                tint = tuple(rule.get("albedo_tint", (1.0, 1.0, 1.0)))[:3]
                n_str = float(rule.get("normal_strength", 1.0))
                met_val = float(rule.get("metallic_value", 0.0))
                rgh_val = float(rule.get("roughness_value", 0.6))
                a_kind = str(rule.get("alpha_mode", "MASK" if alp_ov is not None else "OPAQUE")).upper()
                bc_final = bc_ov
                if alp_ov is not None and a_kind != "OPAQUE":
                    bc_final = _pack_rgba_base_and_alpha(bc_ov, (0.5, 0.5, 0.5, 1.0), alp_ov, "Color", f"OV_RGBA_{safe_slug(m.name)}", tex_max)

                _build_clean_gltf_material(
                    mat=m,
                    uv_name="UVMap",
                    uv_xform=existing_xform,
                    bc_img=bc_final,
                    tint_rgb=(float(tint[0]), float(tint[1]), float(tint[2])),
                    rgh_img=rgh_ov,
                    rgh_default=rgh_val,
                    met_img=met_ov,
                    met_default=met_val,
                    nrm_img=nrm_ov,
                    nrm_strength=n_str,
                    emit_img=em_ov,
                    alpha_kind=a_kind,
                )
                overridden_mat_names.add(m.name)
                overrides_applied.append({
                    "material": m.name,
                    "pattern": pat,
                    "albedo": bc_ov.name if bc_ov else None,
                    "normal": nrm_ov.name if nrm_ov else None,
                    "roughness": rgh_ov.name if rgh_ov else None,
                    "uv_scale": list(existing_xform[2]),
                })

    # --- 4A. Cycles UV2 (TEXCOORD_1) AO + Diffuse/Indirect GI Lightmap Baking (--bake-lightmap) ---
    # Runs BEFORE Step 4B simplifies complex Cycles shaders so true Cycles radiosity, bounce colors,
    # and emissive fixtures illuminate the UV2 lightmap! Skips decals, chainlink wire, and glass!
    def _bake_optional_gi_lightmap(obj, obj_mats: list[Any], uv_name: str, slug: str, res: int, margin: int) -> None:
        if args.bake_mode not in {"indirect", "diffuse", "combined"}:
            return
        lm_dir = outdir / "lightmaps"
        lm_dir.mkdir(parents=True, exist_ok=True)
        # Bake in float32 linear HDR buffer so bright sunlit zones never clip flat white before normalization!
        diff_img = bpy.data.images.new(
            name=f"LM_GI_{slug}", width=res, height=res, alpha=False, float_buffer=True
        )
        diff_img.colorspace_settings.name = "Linear Rec.709"
        baked_image_names.add(diff_img.name)

        tmp_nodes: list[tuple[Any, Any, Any]] = []
        for m in obj_mats:
            uv_n, tn = _setup_bake_target(m, diff_img, uv_name)
            tmp_nodes.append((m.node_tree, uv_n, tn))

        scene.cycles.samples = max(1, int(args.bake_samples))
        try:
            if args.bake_mode == "combined":
                scene.cycles.bake_type = "COMBINED"
                scene.render.bake.use_pass_direct = True
                scene.render.bake.use_pass_indirect = True
                scene.render.bake.use_pass_diffuse = True
                scene.render.bake.use_pass_glossy = False
                scene.render.bake.use_pass_transmission = False
                scene.render.bake.use_pass_emit = True
                bpy.ops.object.bake(
                    type="COMBINED",
                    uv_layer=uv_name,
                    margin=margin,
                    use_clear=True,
                )
            else:
                scene.cycles.bake_type = "DIFFUSE"
                scene.render.bake.use_pass_color = False
                scene.render.bake.use_pass_direct = (args.bake_mode == "diffuse")
                scene.render.bake.use_pass_indirect = True
                pass_filter = {"DIRECT", "INDIRECT"} if args.bake_mode == "diffuse" else {"INDIRECT"}
                bpy.ops.object.bake(
                    type="DIFFUSE",
                    pass_filter=pass_filter,
                    uv_layer=uv_name,
                    margin=margin,
                    use_clear=True,
                )

            dpix = np.empty(res * res * 4, dtype=np.float32)
            diff_img.pixels.foreach_get(dpix)
            rgb = np.clip(np.nan_to_num(dpix.reshape((res, res, 4))[:, :, :3], nan=0.0, posinf=4.0, neginf=0.0), 0.0, 8.0)
            p99 = float(np.percentile(rgb, 99.5))
            hdr_scale = max(1.0, min(4.0, p99))
            norm_lin = np.clip(rgb / hdr_scale, 0.0, 1.0)
            # Encode normalized linear irradiance to sRGB 8-bit PNG (decoded back to linear by Three.js SRGBColorSpace)
            srgb_rgb = np.where(
                norm_lin <= 0.0031308,
                norm_lin * 12.92,
                1.055 * np.power(np.maximum(norm_lin, 1e-8), 1.0 / 2.4) - 0.055,
            )
            out_rgba = np.ones((res, res, 4), dtype=np.float32)
            out_rgba[:, :, :3] = np.clip(srgb_rgb, 0.0, 1.0)

            save_img = bpy.data.images.new(name=f"LM_GI_SAVE_{slug}", width=res, height=res, alpha=False, float_buffer=False)
            save_img.colorspace_settings.name = "sRGB"
            save_img.pixels.foreach_set(out_rgba.ravel())
            lm_rel = f"lightmaps/lm_{slug}.png"
            save_img.filepath_raw = str(outdir / lm_rel)
            save_img.file_format = "PNG"
            save_img.save()
            bpy.data.images.remove(save_img)

            dlum = norm_lin.mean(axis=2)
            bake_stats.append({
                "object": obj.name,
                "resolution": res,
                "type": args.bake_mode.upper(),
                "file": lm_rel,
                "hdr_scale": round(hdr_scale, 4),
                "min": round(float(dlum.min()), 4),
                "max": round(float(dlum.max()), 4),
                "mean": round(float(dlum.mean()), 4),
                "std": round(float(dlum.std()), 4),
            })
            lm_uv_idx = next((i for i, uv in enumerate(obj.data.uv_layers) if uv.name == uv_name), 1)
            # Compensate Three.js lightMap RECIPROCAL_PI factor cleanly
            mode_gain = 2.15 if args.bake_mode == "indirect" else (1.65 if args.bake_mode == "diffuse" else 1.25)
            for m in obj_mats:
                external_lightmaps.append({
                    "object": obj.name,
                    "material": m.name,
                    "file": lm_rel,
                    "uv_channel": lm_uv_idx,
                    "mode": args.bake_mode,
                    "hdr_scale": round(hdr_scale, 4),
                    "intensity": round(hdr_scale * mode_gain, 4),
                })
        finally:
            for nt_m, uv_n, tn in tmp_nodes:
                nt_m.nodes.remove(tn)
                nt_m.nodes.remove(uv_n)
            bpy.data.images.remove(diff_img)

    def is_lightmap_eligible(obj) -> bool:
        if obj.type != "MESH" or obj.data is None or len(obj.data.polygons) == 0:
            return False
        mats = [s.material for s in obj.material_slots if s.material is not None]
        if not mats:
            return True
        if all(_is_glass_or_pure_emissive(m) for m in mats):
            return False
        # Skip decals, chainlink wire, grates, and glass from Cycles AO/GI baking (avoids self-occlusion blackening!)
        if all(classify_material_alpha(m) != "OPAQUE" for m in mats):
            return False
        return True

    if args.bake_lightmap:
        candidates = [o for o in scene.objects if is_lightmap_eligible(o)]
        near_cands = [o for o in candidates if o.get("web_zone") == "near"]
        chosen_pool = near_cands if near_cands else candidates
        chosen_pool.sort(key=obj_screen_importance, reverse=True)
        hero_meshes = chosen_pool[: max(1, int(args.bake_max_meshes))]
        max_imp = obj_screen_importance(hero_meshes[0]) if hero_meshes else 1.0

        for idx, obj in enumerate(hero_meshes):
            if obj.data.users > 1:
                obj.data = obj.data.copy()
            mesh = obj.data

            if len(obj.material_slots) == 0 or all(s.material is None for s in obj.material_slots):
                default_mat = bpy.data.materials.new(name=f"Mat_{safe_slug(obj.name)}")
                if default_mat.node_tree is None:
                    default_mat.use_nodes = True
                obj.data.materials.append(default_mat)

            mat_remap: dict[Any, Any] = {}
            obj_mats: list[Any] = []
            for slot in obj.material_slots:
                m = slot.material
                if m is None:
                    continue
                if m in mat_remap:
                    slot.material = mat_remap[m]
                else:
                    if m.users > 1:
                        mc = m.copy()
                        mc.name = f"{m.name}_lm{idx}"
                        slot.material = mc
                        mat_remap[m] = mc
                        if m.name in overridden_mat_names:
                            overridden_mat_names.add(mc.name)
                    else:
                        mat_remap[m] = m
                if slot.material not in obj_mats:
                    obj_mats.append(slot.material)

            imp_ratio = obj_screen_importance(obj) / max(1e-6, max_imp)
            base_sz = max(64, int(args.bake_size))
            if base_sz <= 256 or imp_ratio >= 0.22:
                res = base_sz
            elif imp_ratio >= 0.05:
                res = max(256, base_sz // 2)
            else:
                res = max(256, base_sz // 4)
            margin = max(4, res // 64)

            _ensure_uv0_and_uv2(obj, create_uv2=True)
            bpy.ops.object.select_all(action="DESELECT")
            obj.select_set(True)
            bpy.context.view_layer.objects.active = obj

            slug = safe_slug(f"{idx:02d}_{obj.name}")
            ao_img = bpy.data.images.new(
                name=f"LM_AO_{slug}", width=res, height=res, alpha=False, float_buffer=False
            )
            ao_img.colorspace_settings.name = "Non-Color"
            baked_image_names.add(ao_img.name)

            tmp_ao: list[tuple[Any, Any, Any]] = []
            for mat in obj_mats:
                if mat.node_tree is None:
                    mat.use_nodes = True
                uv_n, tn = _setup_bake_target(mat, ao_img, "UV_Lightmap")
                tmp_ao.append((mat.node_tree, uv_n, tn))

            try:
                scene.cycles.samples = max(1, int(args.bake_samples))
                scene.cycles.bake_type = "AO"
                bpy.ops.object.bake(
                    type="AO",
                    uv_layer="UV_Lightmap",
                    margin=margin,
                    use_clear=True,
                )
                ao_pix = np.empty(res * res * 4, dtype=np.float32)
                ao_img.pixels.foreach_get(ao_pix)
                ao_r = ao_pix.reshape((res, res, 4))[:, :, 0]
                bake_stats.append({
                    "object": obj.name,
                    "resolution": res,
                    "type": "AO",
                    "min": round(float(ao_r.min()), 4),
                    "max": round(float(ao_r.max()), 4),
                    "mean": round(float(ao_r.mean()), 4),
                    "std": round(float(ao_r.std()), 4),
                })
                ao_img.pack()
                baked_ao_by_obj[obj.name] = ao_img
            finally:
                for nt_m, uv_n, tn in tmp_ao:
                    nt_m.nodes.remove(tn)
                    nt_m.nodes.remove(uv_n)

            for mat in obj_mats:
                _attach_gltf_ao_on_uv2(mat, ao_img, "UV_Lightmap")

            _bake_optional_gi_lightmap(obj, obj_mats, "UV_Lightmap", slug, res, margin)

            if "UVMap" in mesh.uv_layers:
                mesh.uv_layers["UVMap"].active = True
                mesh.uv_layers["UVMap"].active_render = True

        bpy.ops.object.select_all(action="DESELECT")

    # --- 4B. High-Frequency UV0 Tiling PBR Extraction (--tiling-pbr) + Pure-Procedural PBR Baking (--bake-pbr) ---
    def _mesh_uv0_stats(mesh) -> tuple[float, float, float]:
        """Return (u_span, v_span, total_uv_area) for UV0 to detect tiling or overlapping merged panels."""
        if mesh is None or len(mesh.uv_layers) == 0 or len(mesh.loops) == 0:
            return (0.0, 0.0, 0.0)
        uv = mesh.uv_layers.get("UVMap") or mesh.uv_layers[0]
        n = len(uv.data)
        buf = np.empty(n * 2, dtype=np.float32)
        uv.data.foreach_get("uv", buf)
        us = buf[0::2]
        vs = buf[1::2]
        u_span = float(us.max() - us.min())
        v_span = float(vs.max() - vs.min())
        mesh.calc_loop_triangles()
        n_tris = len(mesh.loop_triangles)
        if n_tris == 0:
            return (u_span, v_span, 0.0)
        l_idx = np.empty(n_tris * 3, dtype=np.int32)
        mesh.loop_triangles.foreach_get("loops", l_idx)
        tri_uv = buf.reshape((-1, 2))[l_idx].reshape((n_tris, 3, 2))
        e1 = tri_uv[:, 1, :] - tri_uv[:, 0, :]
        e2 = tri_uv[:, 2, :] - tri_uv[:, 0, :]
        uv_area = float(0.5 * np.abs(e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]).sum())
        return (u_span, v_span, uv_area)

    if tiling_pbr_enabled or bake_pbr_enabled:
        proc_objs: list[Any] = []
        for obj in scene.objects:
            if obj.type != "MESH" or obj.data is None or len(obj.data.polygons) == 0:
                continue
            mats = [s.material for s in obj.material_slots if s.material is not None]
            if any(is_procedural_pbr_material(m) or (classify_material_alpha(m) != "OPAQUE" and m.name not in overridden_mat_names) for m in mats):
                proc_objs.append(obj)

        proc_objs.sort(key=obj_screen_importance, reverse=True)
        base_pbr_sz = min(max(64, int(args.tex_max)), max(64, int(args.bake_size)))
        top_imp = obj_screen_importance(proc_objs[0]) if proc_objs else 1.0
        pure_proc_near_idx = 0

        for idx, obj in enumerate(proc_objs):
            if obj.data.users > 1:
                obj.data = obj.data.copy()
            mesh = obj.data
            is_near = (obj.get("web_zone") == "near")
            obj_ao_img = baked_ao_by_obj.get(obj.name)

            # Isolate shared materials cleanly so edits on Near don't collide with Far or other objects
            obj_target_mats: list[Any] = []
            mat_remap: dict[Any, Any] = {}
            for slot in obj.material_slots:
                m = slot.material
                if m is None or m.name in overridden_mat_names:
                    continue
                if not (is_procedural_pbr_material(m) or classify_material_alpha(m) != "OPAQUE"):
                    continue
                if m in mat_remap:
                    slot.material = mat_remap[m]
                else:
                    if m.users > 1:
                        old_nm = m.name
                        mc = m.copy()
                        mc.name = f"{m.name}_rt{idx}"
                        slot.material = mc
                        mat_remap[m] = mc
                        for lm_e in external_lightmaps:
                            if lm_e.get("object") == obj.name and lm_e.get("material") == old_nm:
                                lm_e["material"] = mc.name
                        for pr_e in planar_reflectors:
                            if pr_e.get("object") == obj.name and pr_e.get("material") == old_nm:
                                pr_e["material"] = mc.name
                    else:
                        mat_remap[m] = m
                if slot.material not in obj_target_mats:
                    obj_target_mats.append(slot.material)
            if not obj_target_mats:
                continue

            u_span, v_span, uv0_area = _mesh_uv0_stats(mesh)
            has_uv0 = (len(mesh.uv_layers) > 0)

            # Step 4B.1: Try Tiling UV0 PBR Extraction on each material that has UV-mapped TEX_IMAGEs!
            pure_proc_mats: list[Any] = []
            for mat in obj_target_mats:
                if mat.node_tree is None:
                    continue
                alpha_kind = classify_material_alpha(mat)
                bsdf = _get_surface_bsdf(mat)
                nt = mat.node_tree

                bc_trace = _trace_socket_images(bsdf.inputs.get("Base Color"), nt) if bsdf else {"images": [], "has_world_dep": False, "has_anti_roblox": False, "tint_rgb": [1.0, 1.0, 1.0]}
                rgh_trace = _trace_socket_images(bsdf.inputs.get("Roughness"), nt) if bsdf else {"images": []}
                met_trace = _trace_socket_images(bsdf.inputs.get("Metallic"), nt) if bsdf else {"images": []}
                nrm_trace = _trace_socket_images(bsdf.inputs.get("Normal"), nt) if bsdf else {"images": [], "normal_strength": 1.0}
                alp_trace = _trace_socket_images(bsdf.inputs.get("Alpha"), nt) if bsdf else {"images": []}
                em_trace = _trace_socket_images(bsdf.inputs.get("Emission Color"), nt) if bsdf else {"images": []}

                best_bc = _pick_primary_image(bc_trace["images"], ("diff", "albedo", "color", "base"))
                best_rgh = _pick_primary_image(rgh_trace["images"], ("rough",))
                best_met = _pick_primary_image(met_trace["images"], ("metal",))
                best_nrm = _pick_primary_image(nrm_trace["images"], ("nor_gl", "normal", "nor"))
                best_alp = _pick_primary_image(alp_trace["images"], ("alpha", "opacity", "mask"), avoid_tokens=("disp", "height"))
                best_em = _pick_primary_image(em_trace["images"], ("emissive", "emit"), avoid_tokens=("disp", "height", "rough", "nor"))

                # Detect world-projected hero color decals composited onto a compact [0..1] UV0 wall (e.g. BAY 04 stencil + stripes!)
                world_color_decals = [
                    c for c in bc_trace["images"]
                    if c["coord_kind"] == "WORLD"
                    and c["image"].colorspace_settings.name == "sRGB"
                    and not any(tok in c["image"].name.lower() for tok in ("runoff", "basins", "noise", "grunge"))
                ]

                can_extract_uv0 = (
                    tiling_pbr_enabled
                    and has_uv0
                    and bsdf is not None
                    and (best_bc is not None or best_alp is not None or (alpha_kind != "OPAQUE" and not is_procedural_pbr_material(mat)))
                )

                if can_extract_uv0:
                    uv0_name = (mesh.uv_layers.get("UVMap") or mesh.uv_layers[0]).name
                    primary_ref = best_bc or best_alp or best_nrm or best_rgh
                    uv_xform = primary_ref["uv_xform"] if primary_ref else ((0.0, 0.0), 0.0, (1.0, 1.0))

                    bc_default = tuple(bsdf.inputs["Base Color"].default_value) if bsdf.inputs.get("Base Color") else (0.5, 0.5, 0.5, 1.0)
                    rgh_default = float(bsdf.inputs["Roughness"].default_value) if (bsdf.inputs.get("Roughness") and not bsdf.inputs["Roughness"].is_linked) else 0.58
                    met_default = float(bsdf.inputs["Metallic"].default_value) if (bsdf.inputs.get("Metallic") and not bsdf.inputs["Metallic"].is_linked) else 0.0
                    alpha_default = float(bsdf.inputs["Alpha"].default_value) if (bsdf.inputs.get("Alpha") and not bsdf.inputs["Alpha"].is_linked) else 1.0

                    # Preserve restrained Cycles tint (AntiRobloxWeathering ~0.87 + explicit Multiply tint)
                    tint = list(bc_trace.get("tint_rgb", [1.0, 1.0, 1.0]))
                    if bc_trace.get("has_anti_roblox"):
                        tint = [c * 0.88 for c in tint]
                    tint_rgb = (max(0.40, min(1.0, tint[0])), max(0.40, min(1.0, tint[1])), max(0.40, min(1.0, tint[2])))

                    # Emission values (preserve glowing floodlights & signage!)
                    em_strength = 0.0
                    em_color = (0.0, 0.0, 0.0, 1.0)
                    es_in = bsdf.inputs.get("Emission Strength")
                    ec_in = bsdf.inputs.get("Emission Color")
                    if es_in is not None:
                        if es_in.is_linked:
                            em_strength = 3.0 if ("flood" in mat.name.lower() or "light" in mat.name.lower() or "bulb" in mat.name.lower()) else 1.2
                        else:
                            em_strength = float(es_in.default_value)
                    if ec_in is not None and not ec_in.is_linked:
                        em_color = tuple(ec_in.default_value)
                    elif best_em is not None:
                        em_color = (1.0, 1.0, 1.0, 1.0)
                        if em_strength < 0.1:
                            em_strength = 2.5

                    bc_img_final = best_bc["image"] if best_bc is not None else None

                    # Special hero case: single non-overlapping [0..1] UV0 wall with world-projected color decals (e.g. BAY 04 + stripes)!
                    # Rejects multi-panel overlapping merged walls via uv0_area <= 1.25 so tiled walls never collide!
                    is_hero_world_decal_wall = (
                        is_near
                        and alpha_kind == "OPAQUE"
                        and len(world_color_decals) >= 1
                        and 0.1 <= u_span <= 1.25
                        and 0.1 <= v_span <= 1.25
                        and 0.05 <= uv0_area <= 1.25
                    )
                    if is_hero_world_decal_wall:
                        decal_res = min(tex_max, max(1024, base_pbr_sz))
                        decal_margin = max(4, decal_res // 64)
                        slug_d = safe_slug(f"decal_{idx:02d}_{mat.name}")
                        d_img = bpy.data.images.new(name=f"PBR_DECAL_BC_{slug_d}", width=decal_res, height=decal_res, alpha=False, float_buffer=False)
                        d_img.colorspace_settings.name = "sRGB"
                        baked_image_names.add(d_img.name)
                        saved_s: list[tuple[Any, Any, float, list[Any]]] = []
                        uv_dn, t_dn = _setup_bake_target(mat, d_img, uv0_name)
                        try:
                            for tree_ref, p_node in _collect_principled_nodes(mat.node_tree):
                                for sname, fval in (("Metallic", 0.0), ("Transmission Weight", 0.0), ("Transmission", 0.0), ("Alpha", 1.0)):
                                    inp = p_node.inputs.get(sname)
                                    if inp is None:
                                        continue
                                    lks = [lk.from_socket for lk in list(inp.links)]
                                    saved_s.append((tree_ref, inp, float(inp.default_value), lks))
                                    for lk in list(inp.links):
                                        tree_ref.links.remove(lk)
                                    inp.default_value = fval
                            bpy.ops.object.select_all(action="DESELECT")
                            obj.select_set(True)
                            bpy.context.view_layer.objects.active = obj
                            scene.cycles.samples = 2
                            scene.cycles.bake_type = "DIFFUSE"
                            scene.render.bake.use_pass_direct = False
                            scene.render.bake.use_pass_indirect = False
                            scene.render.bake.use_pass_color = True
                            bpy.ops.object.bake(type="DIFFUSE", pass_filter={"COLOR"}, uv_layer=uv0_name, margin=decal_margin, use_clear=True)
                            d_img.pack()
                            bc_img_final = d_img
                            tint_rgb = (1.0, 1.0, 1.0)  # Already baked into BaseColor!
                        except Exception as exc:
                            print(f"[web_export] WARN: Hero world-decal UV0 bake fallback on {mat.name}: {exc}")
                            bpy.data.images.remove(d_img)
                        finally:
                            for tree_ref, inp, ov, lks in saved_s:
                                inp.default_value = ov
                                for fs in lks:
                                    tree_ref.links.new(fs, inp)
                            nt.nodes.remove(t_dn)
                            nt.nodes.remove(uv_dn)

                    # Alpha-masked / decal / glass RGBA packing (NEVER opaque!)
                    if alpha_kind != "OPAQUE":
                        if best_alp is not None:
                            bc_img_final = _pack_rgba_base_and_alpha(
                                base_img=bc_img_final,
                                base_color_rgba=bc_default,
                                alpha_img=best_alp["image"],
                                alpha_socket_name=best_alp["socket_name"],
                                out_name=f"RGBA_{safe_slug(mat.name)}_{idx}",
                                max_dim=tex_max,
                            )
                        elif bc_img_final is not None and not _image_has_real_alpha(bc_img_final) and alpha_default < 0.98:
                            bc_img_final = _pack_rgba_base_and_alpha(
                                base_img=bc_img_final,
                                base_color_rgba=(bc_default[0], bc_default[1], bc_default[2], alpha_default),
                                alpha_img=None,
                                alpha_socket_name="Alpha",
                                out_name=f"RGBA_{safe_slug(mat.name)}_{idx}",
                                max_dim=tex_max,
                            )

                    _build_clean_gltf_material(
                        mat=mat,
                        uv_name=uv0_name,
                        uv_xform=uv_xform,
                        bc_img=bc_img_final,
                        bc_default=bc_default,
                        tint_rgb=tint_rgb,
                        rgh_img=best_rgh["image"] if best_rgh is not None else None,
                        rgh_default=rgh_default,
                        met_img=best_met["image"] if best_met is not None else None,
                        met_default=met_default,
                        nrm_img=best_nrm["image"] if best_nrm is not None else None,
                        nrm_strength=float(nrm_trace.get("normal_strength", 1.0)),
                        emit_img=best_em["image"] if best_em is not None else None,
                        emit_color=em_color,
                        emit_strength=em_strength,
                        alpha_kind=alpha_kind,
                        alpha_default=alpha_default,
                        ao_img=obj_ao_img,
                        ao_uv_name="UV_Lightmap",
                    )

                    tiling_extracted_materials.append({
                        "object": obj.name,
                        "material": mat.name,
                        "zone": obj.get("web_zone", "near"),
                        "mode": "uv0_world_decal_composite" if is_hero_world_decal_wall else "uv0_tiling_pbr",
                        "alpha_mode": alpha_kind,
                        "uv_scale": [round(float(uv_xform[2][0]), 4), round(float(uv_xform[2][1]), 4)],
                        "base_image": bc_img_final.name if bc_img_final else None,
                        "base_resolution": list(bc_img_final.size) if bc_img_final else None,
                        "has_normal": best_nrm is not None,
                        "has_roughness": best_rgh is not None,
                        "has_metallic": best_met is not None,
                        "has_emission": (best_em is not None or em_strength > 0.01),
                        "has_uv2_ao": obj_ao_img is not None,
                    })
                    continue

                if bake_pbr_enabled and is_procedural_pbr_material(mat):
                    pure_proc_mats.append(mat)

            if not pure_proc_mats or not bake_pbr_enabled:
                continue

            # Step 4B.2: Pure-Procedural PBR Baking (NO TEX_IMAGE at all!)
            # NEVER drop Near hero materials to 128px without normals!
            if is_near:
                pure_proc_near_idx += 1
                imp_ratio = obj_screen_importance(obj) / max(1e-6, top_imp)
                near_floor = min(512, base_pbr_sz)
                if base_pbr_sz <= 256 or imp_ratio >= 0.15 or pure_proc_near_idx <= 16:
                    res = base_pbr_sz
                else:
                    res = max(near_floor, base_pbr_sz // 2)
                is_full = True
            else:
                res = min(256, base_pbr_sz)
                is_full = False

            margin = max(4, res // 64)
            uv_tmp = "UV_BakedPBR"
            had_uv2 = ("UV_Lightmap" in mesh.uv_layers)
            _ensure_uv0_and_uv2(obj, create_uv2=had_uv2)
            _smart_project_uv(obj, uv_tmp, margin_uv=0.015)
            # Keep UVMap active_render during bake so any UV-driven procedural inputs read original UV0
            if "UVMap" in mesh.uv_layers:
                mesh.uv_layers["UVMap"].active_render = True

            slug = safe_slug(f"pbr_{idx:02d}_{obj.name}")
            primary_mat = pure_proc_mats[0]
            alpha_kind_p = classify_material_alpha(primary_mat)
            nt0 = primary_mat.node_tree
            out0 = _get_active_output_node(nt0)
            bsdf0 = _get_surface_bsdf(primary_mat)

            has_linked_metal = bool(bsdf0 and bsdf0.inputs.get("Metallic") and bsdf0.inputs["Metallic"].is_linked)
            scalar_metal = float(bsdf0.inputs["Metallic"].default_value) if (bsdf0 and bsdf0.inputs.get("Metallic") and not has_linked_metal) else 0.0
            scalar_rough = float(bsdf0.inputs["Roughness"].default_value) if (bsdf0 and bsdf0.inputs.get("Roughness") and not bsdf0.inputs["Roughness"].is_linked) else 0.55
            need_rough_bake = (bsdf0 is None) or bool(bsdf0.inputs.get("Roughness") and bsdf0.inputs["Roughness"].is_linked)
            need_norm_bake = is_full and (
                (bsdf0 is None)
                or bool(bsdf0.inputs.get("Normal") and bsdf0.inputs["Normal"].is_linked)
                or bool(out0 and out0.inputs.get("Displacement") and out0.inputs["Displacement"].is_linked)
            )
            emit_strength_val = 0.0
            emit_color_val = (0.0, 0.0, 0.0, 1.0)
            need_emit_bake = False
            if bsdf0:
                es = bsdf0.inputs.get("Emission Strength")
                ec = bsdf0.inputs.get("Emission Color")
                if es is not None:
                    if es.is_linked:
                        need_emit_bake = True
                    elif float(es.default_value) > 0.01:
                        emit_strength_val = float(es.default_value)
                        if ec is not None and ec.is_linked:
                            need_emit_bake = True
                        elif ec is not None:
                            emit_color_val = tuple(ec.default_value)

            bpy.ops.object.select_all(action="DESELECT")
            obj.select_set(True)
            bpy.context.view_layer.objects.active = obj

            # 1) Bake Alpha via Emission if alpha_kind != OPAQUE (NEVER bake alpha material opaque!)
            alp_bake_img = None
            if alpha_kind_p != "OPAQUE" and bsdf0 and bsdf0.inputs.get("Alpha") and bsdf0.inputs["Alpha"].is_linked:
                try:
                    alp_bake_img = _bake_socket_via_emission(
                        obj, primary_mat, bsdf0.inputs["Alpha"].links[0].from_socket,
                        res, margin, uv_tmp, f"PBR_ALP_{slug}", cs="Non-Color",
                    )
                except Exception as exc:
                    print(f"[web_export] WARN: Procedural alpha bake skipped on {obj.name}: {exc}")

            # 2) Bake Metallic if linked
            met_img = None
            if is_full and has_linked_metal and bsdf0 is not None:
                try:
                    met_img = _bake_socket_via_emission(
                        obj, primary_mat, bsdf0.inputs["Metallic"].links[0].from_socket,
                        res, margin, uv_tmp, f"PBR_MET_{slug}", cs="Non-Color",
                    )
                except Exception as exc:
                    print(f"[web_export] WARN: Metallic bake skipped on {obj.name}: {exc}")

            # 3) Bake Emission if linked
            emit_img = None
            if is_full and need_emit_bake:
                emit_img = bpy.data.images.new(name=f"PBR_EMIT_{slug}", width=res, height=res, alpha=False, float_buffer=False)
                emit_img.colorspace_settings.name = "sRGB"
                tmp_en = [_setup_bake_target(m, emit_img, uv_tmp) for m in pure_proc_mats]
                scene.cycles.samples = 1
                scene.cycles.bake_type = "EMIT"
                try:
                    bpy.ops.object.bake(type="EMIT", uv_layer=uv_tmp, margin=margin, use_clear=True)
                    emit_img.pack()
                    baked_image_names.add(emit_img.name)
                except Exception:
                    bpy.data.images.remove(emit_img)
                    emit_img = None
                finally:
                    for m, (uv_n, tn) in zip(pure_proc_mats, tmp_en):
                        m.node_tree.nodes.remove(tn)
                        m.node_tree.nodes.remove(uv_n)

            # 4) Bake Base Color (Metallic zeroed so metals never bake pitch black!)
            bc_img = bpy.data.images.new(name=f"PBR_BC_{slug}", width=res, height=res, alpha=False, float_buffer=False)
            bc_img.colorspace_settings.name = "sRGB"
            baked_image_names.add(bc_img.name)
            saved_sockets: list[tuple[Any, Any, float, list[Any]]] = []
            tmp_bc_nodes = [_setup_bake_target(m, bc_img, uv_tmp) for m in pure_proc_mats]
            try:
                for m in pure_proc_mats:
                    for tree_ref, p_node in _collect_principled_nodes(m.node_tree):
                        for sname, forced_val in (("Metallic", 0.0), ("Transmission Weight", 0.0), ("Transmission", 0.0), ("Alpha", 1.0)):
                            inp = p_node.inputs.get(sname)
                            if inp is None:
                                continue
                            lks = [lk.from_socket for lk in list(inp.links)]
                            saved_sockets.append((tree_ref, inp, float(inp.default_value), lks))
                            for lk in list(inp.links):
                                tree_ref.links.remove(lk)
                            inp.default_value = forced_val

                scene.cycles.samples = 2 if is_full else 1
                scene.cycles.bake_type = "DIFFUSE"
                scene.render.bake.use_pass_direct = False
                scene.render.bake.use_pass_indirect = False
                scene.render.bake.use_pass_color = True
                bpy.ops.object.bake(
                    type="DIFFUSE",
                    pass_filter={"COLOR"},
                    uv_layer=uv_tmp,
                    margin=margin,
                    use_clear=True,
                )
                bc_pix = np.empty(res * res * 4, dtype=np.float32)
                bc_img.pixels.foreach_get(bc_pix)
                bc_rgb = bc_pix.reshape((res, res, 4))[:, :, :3]
                if float(bc_rgb.mean()) < 0.003:
                    scene.cycles.bake_type = "GLOSSY"
                    bpy.ops.object.bake(
                        type="GLOSSY",
                        pass_filter={"COLOR"},
                        uv_layer=uv_tmp,
                        margin=margin,
                        use_clear=True,
                    )
                    bc_img.pixels.foreach_get(bc_pix)
                    bc_rgb = bc_pix.reshape((res, res, 4))[:, :, :3]
                bc_img.pack()
            finally:
                for tree_ref, inp, orig_v, lks in saved_sockets:
                    inp.default_value = orig_v
                    for fs in lks:
                        tree_ref.links.new(fs, inp)
                for m, (uv_n, tn) in zip(pure_proc_mats, tmp_bc_nodes):
                    m.node_tree.nodes.remove(tn)
                    m.node_tree.nodes.remove(uv_n)

            # Pack baked procedural Alpha into RGBA BaseColor if alpha_kind != OPAQUE
            if alp_bake_img is not None:
                bc_rgba = _pack_rgba_base_and_alpha(
                    base_img=bc_img,
                    base_color_rgba=(0.5, 0.5, 0.5, 1.0),
                    alpha_img=alp_bake_img,
                    alpha_socket_name="Color",
                    out_name=f"PBR_RGBA_{slug}",
                    max_dim=res,
                )
                bpy.data.images.remove(bc_img)
                bpy.data.images.remove(alp_bake_img)
                bc_img = bc_rgba

            # 5) Bake Roughness
            rgh_img = None
            if need_rough_bake:
                rgh_img = bpy.data.images.new(name=f"PBR_RGH_{slug}", width=res, height=res, alpha=False, float_buffer=False)
                rgh_img.colorspace_settings.name = "Non-Color"
                baked_image_names.add(rgh_img.name)
                tmp_rn = [_setup_bake_target(m, rgh_img, uv_tmp) for m in pure_proc_mats]
                try:
                    scene.cycles.samples = 2 if is_full else 1
                    scene.cycles.bake_type = "ROUGHNESS"
                    bpy.ops.object.bake(type="ROUGHNESS", uv_layer=uv_tmp, margin=margin, use_clear=True)
                    rgh_img.pack()
                finally:
                    for m, (uv_n, tn) in zip(pure_proc_mats, tmp_rn):
                        m.node_tree.nodes.remove(tn)
                        m.node_tree.nodes.remove(uv_n)

            # 6) Bake Tangent-Space Normal (ALWAYS baked on Near hero procedural materials with Bump/Normal/Disp!)
            nrm_img = None
            if need_norm_bake:
                nrm_img = bpy.data.images.new(name=f"PBR_NRM_{slug}", width=res, height=res, alpha=False, float_buffer=False)
                nrm_img.colorspace_settings.name = "Non-Color"
                baked_image_names.add(nrm_img.name)
                tmp_nn = [_setup_bake_target(m, nrm_img, uv_tmp) for m in pure_proc_mats]
                try:
                    scene.cycles.samples = 2
                    scene.cycles.bake_type = "NORMAL"
                    scene.render.bake.normal_space = "TANGENT"
                    bpy.ops.object.bake(type="NORMAL", normal_space="TANGENT", uv_layer=uv_tmp, margin=margin, use_clear=True)
                    nrm_img.pack()
                finally:
                    for m, (uv_n, tn) in zip(pure_proc_mats, tmp_nn):
                        m.node_tree.nodes.remove(tn)
                        m.node_tree.nodes.remove(uv_n)

            # Copy UV_BakedPBR coords cleanly into UVMap (index 0) while preserving UV_Lightmap untouched at index 1!
            all_pure_proc = all(s.material in pure_proc_mats for s in obj.material_slots if s.material)
            target_pbr_uv = "UVMap" if all_pure_proc else uv_tmp
            if all_pure_proc and uv_tmp in mesh.uv_layers and "UVMap" in mesh.uv_layers:
                n_loops = len(mesh.loops)
                if n_loops > 0:
                    uv_buf = np.empty(n_loops * 2, dtype=np.float32)
                    mesh.uv_layers[uv_tmp].data.foreach_get("uv", uv_buf)
                    mesh.uv_layers["UVMap"].data.foreach_set("uv", uv_buf)
                mesh.uv_layers.remove(mesh.uv_layers[uv_tmp])
            if "UVMap" in mesh.uv_layers:
                mesh.uv_layers["UVMap"].active = True
                mesh.uv_layers["UVMap"].active_render = True

            # Rebuild pure-procedural materials as clean glTF-native Principled BSDFs with UV2 AO preserved!
            for m in pure_proc_mats:
                _build_clean_gltf_material(
                    mat=m,
                    uv_name=target_pbr_uv,
                    uv_xform=((0.0, 0.0), 0.0, (1.0, 1.0)),
                    bc_img=bc_img,
                    rgh_img=rgh_img,
                    rgh_default=scalar_rough,
                    met_img=met_img,
                    met_default=scalar_metal,
                    nrm_img=nrm_img,
                    nrm_strength=1.0,
                    emit_img=emit_img,
                    emit_color=emit_color_val,
                    emit_strength=emit_strength_val,
                    alpha_kind=alpha_kind_p,
                    ao_img=obj_ao_img,
                    ao_uv_name="UV_Lightmap",
                )

            pbr_baked_materials.append({
                "object": obj.name,
                "material": primary_mat.name,
                "zone": obj.get("web_zone", "near"),
                "resolution": res,
                "alpha_mode": alpha_kind_p,
                "bc_mean_rgb": [round(float(bc_rgb[:, :, ch].mean()), 4) for ch in range(3)],
                "has_roughness": rgh_img is not None,
                "has_normal": nrm_img is not None,
                "has_metallic_map": met_img is not None,
                "has_ao": obj_ao_img is not None,
            })

        bpy.ops.object.select_all(action="DESELECT")

    # --- 4C. Sanitize Spurious Alpha Links ONLY on Solid Opaque Materials (NEVER touch MASK/DECAL/GLASS!) ---
    for obj in scene.objects:
        if obj.type != "MESH" or not obj.data:
            continue
        for mat in obj.data.materials:
            if mat is None or mat.node_tree is None:
                continue
            mat.use_backface_culling = False
            if classify_material_alpha(mat) == "OPAQUE":
                bsdf = _get_surface_bsdf(mat)
                if bsdf is not None:
                    alpha_in = bsdf.inputs.get("Alpha")
                    if alpha_in is not None:
                        for lk in list(alpha_in.links):
                            mat.node_tree.links.remove(lk)
                        alpha_in.default_value = 1.0

    # --- 5. In-Memory Material Texture Downscaling (--tex-max) ---
    tex_max = max(64, int(args.tex_max))
    img_to_nodes: dict[Any, list[Any]] = {}
    visited_trees: set[int] = set()

    def collect_tex_nodes(nt) -> None:
        if nt is None or id(nt) in visited_trees:
            return
        visited_trees.add(id(nt))
        for node in nt.nodes:
            if node.type == "TEX_IMAGE" and node.image is not None:
                img_to_nodes.setdefault(node.image, []).append(node)
            elif node.type == "GROUP" and node.node_tree is not None:
                collect_tex_nodes(node.node_tree)

    for obj in scene.objects:
        if obj.type != "MESH" or not obj.data:
            continue
        for mat in obj.data.materials:
            if mat and mat.node_tree:
                collect_tex_nodes(mat.node_tree)

    downscaled_textures = 0
    for img, nodes in list(img_to_nodes.items()):
        if img.name in world_env_images or img.name in baked_image_names:
            continue
        if img.source not in {"FILE", "GENERATED"}:
            continue
        w, h = int(img.size[0]), int(img.size[1])
        if w <= 0 or h <= 0 or max(w, h) <= tex_max:
            continue
        scale = tex_max / float(max(w, h))
        nw = max(4, int(round(w * scale)))
        nh = max(4, int(round(h * scale)))
        cs_name = img.colorspace_settings.name
        alpha_mode = img.alpha_mode
        orig_name = img.name
        try:
            # Copy, scale in memory, and rebuild a clean packed image so io_scene_gltf2
            # never reads stale original packed_file bytes (and source disk files are never touched).
            tmp = img.copy()
            tmp.scale(nw, nh)
            pix = np.empty(nw * nh * 4, dtype=np.float32)
            tmp.pixels.foreach_get(pix)
            has_alpha = bool(np.any(pix[3::4] < 0.999))
            bpy.data.images.remove(tmp)

            new_img = bpy.data.images.new(
                name=f"{orig_name}_ds",
                width=nw,
                height=nh,
                alpha=has_alpha,
                float_buffer=False,
            )
            new_img.colorspace_settings.name = cs_name
            new_img.alpha_mode = alpha_mode
            new_img.pixels.foreach_set(pix)
            new_img.pack()
            for node in nodes:
                node.image = new_img
            downscaled_textures += 1
        except Exception as exc:
            print(f"[web_export] WARN: Texture downscale skipped for {orig_name}: {exc}")

    # --- 6. Export Draco-Compressed WebP/AUTO .glb ---
    glb_path = outdir / "scene.glb"
    export_img_fmt = args.image_format

    def do_gltf_export(img_fmt: str) -> None:
        bpy.ops.export_scene.gltf(
            filepath=str(glb_path),
            export_format="GLB",
            export_yup=True,
            export_apply=True,
            export_texcoords=True,
            export_normals=True,
            export_materials="EXPORT",
            export_cameras=True,
            export_lights=True,
            export_import_convert_lighting_mode="COMPAT",
            export_extras=True,
            export_image_format=img_fmt,
            export_image_quality=82,
            export_jpeg_quality=82,
            export_draco_mesh_compression_enable=bool(args.draco),
            export_draco_mesh_compression_level=6,
            export_draco_position_quantization=14,
            export_draco_normal_quantization=10,
            export_draco_texcoord_quantization=12,
        )

    try:
        do_gltf_export(export_img_fmt)
    except Exception as exc:
        if export_img_fmt != "AUTO":
            print(f"[web_export] WARN: glTF export with image_format={export_img_fmt} failed ({exc}); falling back to AUTO")
            export_img_fmt = "AUTO"
            do_gltf_export("AUTO")
        else:
            raise

    # Sanitize Blender 5.x glTF quirks: (1) sourceless WebP texture slots, (2) corrupt Draco primitives
    if glb_path.is_file():
        import struct as _struct
        _raw = glb_path.read_bytes()
        _magic, _ver, _ = _struct.unpack_from("<III", _raw, 0)
        _jlen, _jtype = _struct.unpack_from("<II", _raw, 12)
        if _magic == 0x46546C67 and _ver == 2 and _jtype == 0x4E4F534A:
            _gj = json.loads(_raw[20 : 20 + _jlen].decode("utf-8"))
            _rest = _raw[20 + _jlen :]
            _bin = _rest[8:]
            _dirty = False
            _imgs = _gj.get("images", [])
            _texs = _gj.get("textures", [])
            _bad = {
                _i
                for _i, _t in enumerate(_texs)
                if not (isinstance(_t.get("source"), int) and 0 <= _t["source"] < len(_imgs))
                and not (
                    isinstance((_t.get("extensions", {}).get("EXT_texture_webp") or {}).get("source"), int)
                    and 0 <= _t["extensions"]["EXT_texture_webp"]["source"] < len(_imgs)
                )
            }
            if _bad:
                _dirty = True
                def _strip_bad(_obj):
                    if isinstance(_obj, dict):
                        for _k in list(_obj.keys()):
                            _v = _obj[_k]
                            if (
                                isinstance(_v, dict)
                                and isinstance(_v.get("index"), int)
                                and _v["index"] in _bad
                                and ("Texture" in _k or _k.endswith("texture"))
                            ):
                                del _obj[_k]
                            else:
                                _strip_bad(_v)
                    elif isinstance(_obj, list):
                        for _it in _obj:
                            _strip_bad(_it)
                _strip_bad(_gj.get("materials", []))
                for _i in _bad:
                    if _imgs:
                        _texs[_i] = {"extensions": {"EXT_texture_webp": {"source": 0}}, "sampler": _texs[_i].get("sampler", 0)}
                print(f"[web_export] Sanitized {len(_bad)} sourceless glTF texture slots in {glb_path.name}")

            # Check Draco primitives (header + optional DracoPy full decode)
            _bvs = _gj.get("bufferViews", [])
            try:
                import DracoPy as _DracoPy
            except Exception:
                _DracoPy = None
            _bad_meshes = set()
            _dropped_draco = 0
            for _mi, _m in enumerate(_gj.get("meshes", [])):
                _kept = []
                for _pr in _m.get("primitives", []):
                    _dr = (_pr.get("extensions") or {}).get("KHR_draco_mesh_compression")
                    if _dr is not None and 0 <= _dr.get("bufferView", -1) < len(_bvs):
                        _bv = _bvs[_dr["bufferView"]]
                        _off = _bv.get("byteOffset", 0)
                        _chunk = _bin[_off : _off + _bv["byteLength"]]
                        _ok = _chunk[:5] == b"DRACO"
                        if _ok and _DracoPy is not None:
                            try:
                                _DracoPy.decode(_chunk)
                            except Exception:
                                _ok = False
                        if not _ok:
                            _dropped_draco += 1
                            continue
                    _kept.append(_pr)
                if len(_kept) != len(_m.get("primitives", [])):
                    _dirty = True
                    _m["primitives"] = _kept
                    if not _kept:
                        _bad_meshes.add(_mi)
            if _bad_meshes:
                for _nd in _gj.get("nodes", []):
                    if _nd.get("mesh") in _bad_meshes:
                        del _nd["mesh"]
                _vp = next((_m["primitives"] for _m in _gj.get("meshes", []) if _m.get("primitives")), None)
                for _mi in _bad_meshes:
                    if _vp:
                        _gj["meshes"][_mi]["primitives"] = [_vp[0]]
                print(f"[web_export] Sanitized {_dropped_draco} corrupt Draco primitives ({len(_bad_meshes)} meshes)")

            # Guarantee MASK/BLEND/doubleSided parity on tagged alpha materials (chainlink fences, road decals, glass!)
            _alpha_fixed = 0
            for _mat_j in _gj.get("materials", []):
                _wmode = (_mat_j.get("extras") or {}).get("web_alpha_mode")
                if _wmode == "MASK":
                    if _mat_j.get("alphaMode") != "MASK" or abs(float(_mat_j.get("alphaCutoff", 0.5)) - 0.35) > 0.02 or not _mat_j.get("doubleSided"):
                        _mat_j["alphaMode"] = "MASK"
                        _mat_j["alphaCutoff"] = 0.35
                        _mat_j["doubleSided"] = True
                        _dirty = True
                        _alpha_fixed += 1
                elif _wmode in {"DECAL", "GLASS"}:
                    if _mat_j.get("alphaMode") != "BLEND" or not _mat_j.get("doubleSided"):
                        _mat_j["alphaMode"] = "BLEND"
                        _mat_j.pop("alphaCutoff", None)
                        _mat_j["doubleSided"] = True
                        _dirty = True
                        _alpha_fixed += 1
            if _alpha_fixed:
                print(f"[web_export] Enforced glTF alphaMode/doubleSided on {_alpha_fixed} decal/fence/glass materials")

            if _dirty:
                _jb = json.dumps(_gj, separators=(",", ":")).encode("utf-8")
                _jb += b" " * ((-len(_jb)) % 4)
                _tot = 12 + 8 + len(_jb) + len(_rest)
                glb_path.write_bytes(
                    _struct.pack("<III", _magic, _ver, _tot)
                    + _struct.pack("<II", len(_jb), _jtype)
                    + _jb
                    + _rest
                )

    # --- 7. Gather Final Stats & Write scene_meta.json ---
    exported_mesh_objs = [o for o in scene.objects if o.type == "MESH" and o.data]
    unique_meshes = {o.data for o in exported_mesh_objs}
    exported_mats = {
        m for o in exported_mesh_objs for m in o.data.materials if m is not None
    }
    exported_tris = sum(mesh_tri_count(o.data) for o in exported_mesh_objs)
    near_meshes_cnt = sum(1 for o in exported_mesh_objs if o.get("web_zone") == "near")
    far_meshes_cnt = len(exported_mesh_objs) - near_meshes_cnt
    glb_bytes = glb_path.stat().st_size if glb_path.is_file() else 0

    meta: dict[str, Any] = {
        "schema_version": 3,
        "scene_name": blend_path.stem,
        "glb_file": "scene.glb",
        "cameras": cameras_meta,
        "sun": sun_meta,
        "world": world_meta,
        "hero_bounds": hero_bounds_meta,
        "scene_bounds": scene_bounds_meta,
        "color_management": color_mgmt_meta,
        "lightmaps": external_lightmaps,
        "planar_reflectors": planar_reflectors,
        "bake": {
            "enabled": bool(args.bake_lightmap),
            "tiling_pbr_enabled": bool(tiling_pbr_enabled),
            "pbr_enabled": bool(bake_pbr_enabled),
            "mode": args.bake_mode if args.bake_lightmap else None,
            "device": active_device,
            "samples": int(args.bake_samples) if args.bake_lightmap else 0,
            "max_size": int(args.bake_size) if (args.bake_lightmap or bake_pbr_enabled) else 0,
            "baked_meshes": len({s["object"] for s in bake_stats}),
            "tiling_extracted_count": len(tiling_extracted_materials),
            "tiling_extracted_materials": tiling_extracted_materials,
            "overrides_applied": overrides_applied,
            "pbr_baked_count": len(pbr_baked_materials),
            "pbr_baked_materials": pbr_baked_materials,
            "stats": bake_stats,
        },
        "stats": {
            "raw_triangles_est": int(raw_tris_est),
            "exported_triangles": int(exported_tris),
            "target_triangles": int(target_tris),
            "max_obj_triangles": int(max_obj_tris),
            "pre_merge_mesh_objects": int(pre_merge_mesh_objs),
            "mesh_objects": len(exported_mesh_objs),
            "near_meshes": int(near_meshes_cnt),
            "far_meshes": int(far_meshes_cnt),
            "merged_by_material": bool(merged_by_material_applied),
            "unique_meshes": len(unique_meshes),
            "materials": len(exported_mats),
            "dropped_objects": int(dropped_count),
            "dropped_lights": int(dropped_lights),
            "culled_far_micro": int(culled_far_micro),
            "subsurf_stripped": int(subsurf_stripped_count),
            "decimated_meshes": int(decimated_meshes),
            "downscaled_textures": int(downscaled_textures),
            "draco_enabled": bool(args.draco),
            "image_format": export_img_fmt,
            "glb_bytes": int(glb_bytes),
        },
    }

    (outdir / "scene_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return 0


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        raw = sys.argv[1:]
        if "--" in raw:
            raw = raw[raw.index("--") + 1 :]
    else:
        raw = argv

    args = build_parser().parse_args(raw)
    if args._worker:
        return run_worker(args)
    return run_host(args)


if __name__ == "__main__":
    raise SystemExit(main())
