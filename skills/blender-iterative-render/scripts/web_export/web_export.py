#!/usr/bin/env python3
"""
Signal 7: Cycles-Baked glTF + 60 FPS Three.js WebGL2 Export CLI.

Dual-mode Python host / Blender 5.3+ worker CLI that converts any photoreal
Blender `.blend` master (strictly read-only, SHA-256 verified) into a
self-contained, 60 FPS playable Three.js WebGL2 walkthrough with:
  - Smart real-time LOD & geometry prep (drops render/camera-hidden helpers,
    realizes collection instances, strips heavy SUBSURF/MULTIRES levels while
    preserving PBR Normal/Roughness maps, and applies proportional DECIMATE
    to fit within --target-tris and --max-obj-tris).
  - Optional Cycles AO + Indirect/Combined Diffuse Lightmap baking onto a
    non-overlapping UV_Lightmap (TEXCOORD_1) channel wired to Blender's
    `glTF Material Output -> Occlusion` (packed inside the `.glb`) and
    optional external indirect lightmaps.
  - In-memory texture downscaling (--tex-max) + Draco-compressed WebP/AUTO `.glb`
    with radiometric `COMPAT` lighting parity.
  - World HDRI / procedural sky extraction to compact `env.hdr` (1024x512).
  - Exact Blender Z-up -> glTF/Three.js Y-up camera & sun metadata (`scene_meta.json`).
  - Self-contained Three.js WebGL2 viewer (`index.html`) with local offline
    vendor runtime (auto-discovered from `%LOCALAPPDATA%/agent-sync/web-runtime/three`)
    and graceful CDN fallback.

Usage:
  python web_export.py --blend <in.blend> --out <outdir> [options]
"""

from __future__ import annotations

import argparse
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
    pbr_grp.add_argument("--bake-pbr", dest="bake_pbr", action="store_true", help="Auto-bake procedural Blender shaders (BaseColor/Roughness/Normal/Metallic) to glTF-native PBR textures (default: ON when --bake-lightmap is set).")
    pbr_grp.add_argument("--no-bake-pbr", dest="bake_pbr", action="store_false", help="Disable procedural PBR shader baking.")
    p.set_defaults(bake_pbr=None)
    p.add_argument("--bake-pbr-max", type=int, default=48, help="Max hero/near procedural materials baked at full resolution (remaining distant procedural materials get fast 128px bake). Default: 48.")
    p.add_argument("--bake-size", type=int, default=1024, help="Max lightmap / baked PBR resolution in pixels (default: 1024).")
    p.add_argument("--bake-samples", type=int, default=16, help="Cycles samples for AO/GI lightmap baking (default: 16).")
    p.add_argument("--bake-max-meshes", type=int, default=24, help="Max hero static glTF-native meshes to bake AO/lightmaps for (default: 24).")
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
    cmd.append("--merge-by-material" if args.merge_by_material else "--no-merge-by-material")
    cmd.append("--draco" if args.draco else "--no-draco")

    print(
        f"[web_export] Launching Blender worker: {blender_exe.name} "
        f"(device={args.device.upper()}, draco={args.draco}, bake_lm={args.bake_lightmap}, "
        f"bake_pbr={bake_pbr_eff}, merge={args.merge_by_material})"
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
        f"pbr_baked={bk.get('pbr_baked_count', 0)} ao_baked={bk.get('baked_meshes', 0)} | "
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

    # Pass B1: Cull sub-pixel distant micro-detail objects if total instanced tris exceed budget
    culled_far_micro = 0
    if total_scene_tris() > target_tris:
        for obj in list(scene.objects):
            if not is_static_mesh_obj(obj):
                continue
            c, r, dist = obj_world_bounds(obj)
            if dist > near_radius and r < 0.65 and (r / dist) < 0.003:
                bpy.data.objects.remove(obj, do_unlink=True)
                culled_far_micro += 1

    # Pass B2: Instanced budget reduction — aggressively decimate FAR / HIGH-INSTANCE meshes FIRST
    # so distant skyline & 200x repeated architectural trim absorb the budget WITHOUT shredding hero props!
    if total_scene_tris() > target_tris:
        mesh_users_map: dict[Any, list[Any]] = {}
        for o in scene.objects:
            if is_static_mesh_obj(o):
                mesh_users_map.setdefault(o.data, []).append(o)

        # Phase 1: Far-zone & high-instance (>=6 copies) meshes get low per-instance floor (16-64 tris)
        bg_or_inst: list[tuple[int, Any, int, int]] = []
        for mesh, users in mesh_users_map.items():
            t = mesh_tri_count(mesh)
            cnt = len(users)
            all_far = all(obj_zone(u) == "far" for u in users)
            any_near = not all_far
            if all_far or cnt >= 6:
                if all_far:
                    floor_m = 16 if cnt >= 12 else 40
                elif cnt >= 40:
                    floor_m = 28
                elif cnt >= 12:
                    floor_m = 48
                else:
                    floor_m = 96
                if t > floor_m:
                    bg_or_inst.append((t * cnt, mesh, cnt, floor_m))

        bg_or_inst.sort(key=lambda x: x[0], reverse=True)
        for _pass in range(2):
            cur = total_scene_tris()
            if cur <= target_tris:
                break
            reducible_bg = sum(max(0, mesh_tri_count(m) - fl) * cnt for _, m, cnt, fl in bg_or_inst)
            if reducible_bg <= 0:
                break
            excess = cur - target_tris
            cut_frac = min(0.95, (excess / float(reducible_bg)) * 1.12)
            for _, m, cnt, fl in list(bg_or_inst):
                # Re-lookup active mesh via users in case previous pass replaced it
                if m.users == 0:
                    continue
                t = mesh_tri_count(m)
                if t <= fl:
                    continue
                tgt_m = max(fl, int(t - (t - fl) * cut_frac))
                ratio = tgt_m / float(t)
                if ratio < 0.96:
                    # Far/high-instance small trims don't need strict UV delimit so COLLAPSE reaches target
                    apply_decimate_to_mesh_users(m, ratio, preserve_uv=False)
                    decimated_meshes += 1

    # Pass B3: Gentle proportional reduction of heavy NEAR hero meshes ONLY if STILL over target_tris
    # Protects low/mid-poly hero props (<= 1,800 tris) from ever being shredded!
    if total_scene_tris() > target_tris:
        for _pass in range(2):
            cur = total_scene_tris()
            if cur <= target_tris:
                break
            mesh_usage: dict[Any, int] = {}
            for o in scene.objects:
                if is_static_mesh_obj(o):
                    mesh_usage[o.data] = mesh_usage.get(o.data, 0) + 1
            reducible = 0
            plans: list[tuple[Any, int, int]] = []
            for m, cnt in mesh_usage.items():
                t = mesh_tri_count(m)
                if t <= 1800:
                    continue
                fl = max(1000, int(t * 0.40))
                if t > fl:
                    reducible += (t - fl) * cnt
                    plans.append((m, t, fl))
            if reducible <= 0:
                break
            excess = cur - target_tris
            cut_frac = min(0.90, (excess / float(reducible)) * 1.08)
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
        zone_master = _join_list(joined_chunks)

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

    # Post-merge Far-zone safety cap: guarantee final total triangles stay <= target_tris without touching Near hero props
    if total_scene_tris() > target_tris:
        far_meshes = [o for o in scene.objects if is_static_mesh_obj(o) and o.get("web_zone") == "far"]
        cur_t = total_scene_tris()
        far_t = sum(mesh_tri_count(o.data) for o in far_meshes)
        if far_t > 500:
            excess = cur_t - target_tris
            keep_far = max(500, far_t - int(excess * 1.08))
            far_ratio = max(0.05, min(0.95, keep_far / float(far_t)))
            for o in far_meshes:
                if mesh_tri_count(o.data) > 64:
                    apply_decimate_to_mesh_users(o.data, far_ratio, preserve_uv=False)
                    decimated_meshes += 1

    # --- 4. Procedural PBR Shader Auto-Baking (--bake-pbr) + Cycles Lightmap / AO Baking (--bake-lightmap) ---
    baked_image_names: set[str] = set()
    bake_stats: list[dict[str, Any]] = []
    external_lightmaps: list[dict[str, Any]] = []
    pbr_baked_materials: list[dict[str, Any]] = []
    pbr_baked_obj_names: set[str] = set()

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

    def _is_glass_or_pure_emissive(mat) -> bool:
        if mat is None or mat.node_tree is None:
            return False
        out = next((n for n in mat.node_tree.nodes if n.type == "OUTPUT_MATERIAL" and getattr(n, "is_active_output", True)), None)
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

    def is_procedural_pbr_material(mat) -> bool:
        """True if material uses procedural/complex Cycles nodes that Blender's glTF exporter would drop."""
        if mat is None or mat.node_tree is None:
            return False
        if _is_glass_or_pure_emissive(mat):
            return False
        nt = mat.node_tree
        out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL" and getattr(n, "is_active_output", True)), None)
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
        disp = out.inputs.get("Displacement")
        if disp is not None and disp.is_linked and not surf.inputs.get("Normal").is_linked:
            return True
        return False

    def _material_has_true_alpha(mat) -> bool:
        if mat is None or mat.node_tree is None:
            return False
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is None:
            return False
        trans = bsdf.inputs.get("Transmission Weight") or bsdf.inputs.get("Transmission")
        if trans and not trans.is_linked and float(trans.default_value) > 0.25:
            return True
        alpha = bsdf.inputs.get("Alpha")
        if alpha is None:
            return False
        if not alpha.is_linked:
            return float(alpha.default_value) < 0.98
        seen_alpha: set[int] = set()
        stack = [alpha.links[0].from_node]
        while stack:
            nd = stack.pop()
            if nd is None or id(nd) in seen_alpha:
                continue
            seen_alpha.add(id(nd))
            if nd.type == "TEX_IMAGE" and nd.image is not None:
                return True
            if nd.type == "BSDF_TRANSPARENT":
                return True
            for inp in getattr(nd, "inputs", []):
                for lk in getattr(inp, "links", []):
                    stack.append(lk.from_node)
        return False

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
        out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL" and getattr(n, "is_active_output", True)), None)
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

    def _smart_project_uv(obj, uv_name: str, margin_uv: float = 0.015):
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

    def _bake_optional_gi_lightmap(obj, obj_mats: list[Any], uv_name: str, slug: str, res: int, margin: int) -> None:
        if args.bake_mode not in {"indirect", "diffuse", "combined"}:
            return
        lm_dir = outdir / "lightmaps"
        lm_dir.mkdir(parents=True, exist_ok=True)
        diff_img = bpy.data.images.new(
            name=f"LM_GI_{slug}", width=res, height=res, alpha=False, float_buffer=False
        )
        diff_img.colorspace_settings.name = "sRGB"
        baked_image_names.add(diff_img.name)

        tmp_nodes: list[tuple[Any, Any, Any]] = []
        for m in obj_mats:
            uv_n, tn = _setup_bake_target(m, diff_img, uv_name)
            tmp_nodes.append((m.node_tree, uv_n, tn))

        scene.cycles.samples = max(1, int(args.bake_samples))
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

        lm_rel = f"lightmaps/lm_{slug}.png"
        diff_img.filepath_raw = str(outdir / lm_rel)
        diff_img.file_format = "PNG"
        diff_img.save()

        dpix = np.empty(res * res * 4, dtype=np.float32)
        diff_img.pixels.foreach_get(dpix)
        dlum = dpix.reshape((res, res, 4))[:, :, :3].mean(axis=2)
        bake_stats.append({
            "object": obj.name,
            "resolution": res,
            "type": args.bake_mode.upper(),
            "file": lm_rel,
            "min": round(float(dlum.min()), 4),
            "max": round(float(dlum.max()), 4),
            "mean": round(float(dlum.mean()), 4),
            "std": round(float(dlum.std()), 4),
        })
        lm_uv_idx = next((i for i, uv in enumerate(obj.data.uv_layers) if uv.name == uv_name), 0)
        for m in obj_mats:
            external_lightmaps.append({
                "object": obj.name,
                "material": m.name,
                "file": lm_rel,
                "uv_channel": lm_uv_idx,
                "intensity": 0.85 if args.bake_mode == "indirect" else 1.0,
            })

        for nt_m, uv_n, tn in tmp_nodes:
            nt_m.nodes.remove(tn)
            nt_m.nodes.remove(uv_n)
        bpy.data.images.remove(diff_img)

    bake_pbr_enabled = bool(args.bake_lightmap) if args.bake_pbr is None else bool(args.bake_pbr)
    gltf_group = get_or_create_gltf_material_output_group()

    if bake_pbr_enabled or args.bake_lightmap:
        configure_cycles(device, args.threads)
        scene.cycles.use_adaptive_sampling = True
        scene.cycles.adaptive_threshold = 0.05
        scene.cycles.use_denoising = False
        scene.cycles.max_bounces = 4
        scene.cycles.diffuse_bounces = 3
        scene.cycles.glossy_bounces = 1
        scene.cycles.transmission_bounces = 2
        scene.cycles.volume_bounces = 0
        scene.render.bake.target = "IMAGE_TEXTURES"
        scene.render.bake.use_clear = True
        scene.render.bake.margin_type = "EXTEND"

    # --- 4A. Auto-Bake Procedural Blender Shaders -> Pure glTF-Native PBR (--bake-pbr) ---
    if bake_pbr_enabled:
        proc_objs: list[Any] = []
        for obj in scene.objects:
            if obj.type != "MESH" or obj.data is None or len(obj.data.polygons) == 0:
                continue
            mats = [s.material for s in obj.material_slots if s.material is not None]
            if len(mats) == 1 and is_procedural_pbr_material(mats[0]):
                proc_objs.append(obj)
            elif len(mats) > 1 and any(is_procedural_pbr_material(m) for m in mats):
                proc_objs.append(obj)

        # Rank near hero surfaces first by camera-weighted screen importance!
        proc_objs.sort(key=obj_screen_importance, reverse=True)
        max_full_pbr = max(1, int(args.bake_pbr_max))
        base_pbr_sz = min(max(64, int(args.tex_max)), max(64, int(args.bake_size)))
        top_imp = obj_screen_importance(proc_objs[0]) if proc_objs else 1.0

        for idx, obj in enumerate(proc_objs):
            if obj.data.users > 1:
                obj.data = obj.data.copy()
            mesh = obj.data
            is_near = (obj.get("web_zone") == "near")
            is_full = is_near and (idx < max_full_pbr)

            # Isolate procedural material copies per object
            obj_proc_mats: list[Any] = []
            mat_remap: dict[Any, Any] = {}
            for slot in obj.material_slots:
                m = slot.material
                if m is None or not is_procedural_pbr_material(m):
                    continue
                if m in mat_remap:
                    slot.material = mat_remap[m]
                else:
                    if m.users > 1:
                        mc = m.copy()
                        mc.name = f"{m.name}_pbr{idx}"
                        slot.material = mc
                        mat_remap[m] = mc
                    else:
                        mat_remap[m] = m
                if slot.material not in obj_proc_mats:
                    obj_proc_mats.append(slot.material)
            if not obj_proc_mats:
                continue

            if is_full:
                imp_ratio = obj_screen_importance(obj) / max(1e-6, top_imp)
                if base_pbr_sz <= 256 or imp_ratio >= 0.25:
                    res = base_pbr_sz
                elif imp_ratio >= 0.06:
                    res = max(256, base_pbr_sz // 2)
                else:
                    res = max(256, base_pbr_sz // 4)
            else:
                # Fast 128px bake for distant skyline / overflow procedural materials so NOTHING turns flat white!
                res = min(128, base_pbr_sz)

            margin = max(4, res // 64)
            uv_name = "UV_BakedPBR"
            orig_uv_names = [u.name for u in mesh.uv_layers]
            _smart_project_uv(obj, uv_name, margin_uv=0.015)
            # Keep original UV active_render during bake so procedural UV-based inputs read original coords!
            if orig_uv_names and orig_uv_names[0] in mesh.uv_layers:
                mesh.uv_layers[orig_uv_names[0]].active_render = True

            slug = safe_slug(f"pbr_{idx:02d}_{obj.name}")
            primary_mat = obj_proc_mats[0]
            nt0 = primary_mat.node_tree
            out0 = next((n for n in nt0.nodes if n.type == "OUTPUT_MATERIAL" and getattr(n, "is_active_output", True)), None)
            bsdf0 = out0.inputs["Surface"].links[0].from_node if (out0 and out0.inputs["Surface"].is_linked and out0.inputs["Surface"].links[0].from_node.type == "BSDF_PRINCIPLED") else None

            # Check scalar/linked metallic, normal, roughness, emission on primary procedural material
            has_linked_metal = bool(bsdf0 and bsdf0.inputs.get("Metallic") and bsdf0.inputs["Metallic"].is_linked)
            scalar_metal = float(bsdf0.inputs["Metallic"].default_value) if (bsdf0 and bsdf0.inputs.get("Metallic") and not has_linked_metal) else 0.0
            scalar_rough = float(bsdf0.inputs["Roughness"].default_value) if (bsdf0 and bsdf0.inputs.get("Roughness") and not bsdf0.inputs["Roughness"].is_linked) else 0.5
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

            # 1) Bake Metallic map first if linked (1-sample Emission pass)
            met_img = None
            if is_full and has_linked_metal and bsdf0 is not None:
                try:
                    met_img = _bake_socket_via_emission(
                        obj, primary_mat, bsdf0.inputs["Metallic"].links[0].from_socket,
                        res, margin, uv_name, f"PBR_MET_{slug}", cs="Non-Color",
                    )
                except Exception as exc:
                    print(f"[web_export] WARN: Metallic bake skipped on {obj.name}: {exc}")

            # 2) Bake Emission if linked
            emit_img = None
            if is_full and need_emit_bake:
                emit_img = bpy.data.images.new(name=f"PBR_EMIT_{slug}", width=res, height=res, alpha=False, float_buffer=False)
                emit_img.colorspace_settings.name = "sRGB"
                tmp_en = [_setup_bake_target(m, emit_img, uv_name) for m in obj_proc_mats]
                scene.cycles.samples = 1
                scene.cycles.bake_type = "EMIT"
                try:
                    bpy.ops.object.bake(type="EMIT", uv_layer=uv_name, margin=margin, use_clear=True)
                    emit_img.pack()
                    baked_image_names.add(emit_img.name)
                except Exception:
                    bpy.data.images.remove(emit_img)
                    emit_img = None
                finally:
                    for m, (uv_n, tn) in zip(obj_proc_mats, tmp_en):
                        m.node_tree.nodes.remove(tn)
                        m.node_tree.nodes.remove(uv_n)

            # 3) Bake Base Color (DIFFUSE COLOR-ONLY, 2 samples) with Metallic temporarily zeroed so metals never bake black!
            bc_img = bpy.data.images.new(name=f"PBR_BC_{slug}", width=res, height=res, alpha=False, float_buffer=False)
            bc_img.colorspace_settings.name = "sRGB"
            baked_image_names.add(bc_img.name)

            saved_sockets: list[tuple[Any, Any, float, list[Any]]] = []
            tmp_bc_nodes = [_setup_bake_target(m, bc_img, uv_name) for m in obj_proc_mats]
            try:
                for m in obj_proc_mats:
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
                    uv_layer=uv_name,
                    margin=margin,
                    use_clear=True,
                )

                # Guard pure Glossy shaders (no Principled BSDF) whose DIFFUSE color might be black
                bc_pix = np.empty(res * res * 4, dtype=np.float32)
                bc_img.pixels.foreach_get(bc_pix)
                bc_rgb = bc_pix.reshape((res, res, 4))[:, :, :3]
                if float(bc_rgb.mean()) < 0.003:
                    scene.cycles.bake_type = "GLOSSY"
                    bpy.ops.object.bake(
                        type="GLOSSY",
                        pass_filter={"COLOR"},
                        uv_layer=uv_name,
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
                for m, (uv_n, tn) in zip(obj_proc_mats, tmp_bc_nodes):
                    m.node_tree.nodes.remove(tn)
                    m.node_tree.nodes.remove(uv_n)

            # 4) Bake Roughness (2 samples)
            rgh_img = None
            if need_rough_bake:
                rgh_img = bpy.data.images.new(name=f"PBR_RGH_{slug}", width=res, height=res, alpha=False, float_buffer=False)
                rgh_img.colorspace_settings.name = "Non-Color"
                baked_image_names.add(rgh_img.name)
                tmp_rn = [_setup_bake_target(m, rgh_img, uv_name) for m in obj_proc_mats]
                try:
                    scene.cycles.samples = 2 if is_full else 1
                    scene.cycles.bake_type = "ROUGHNESS"
                    bpy.ops.object.bake(type="ROUGHNESS", uv_layer=uv_name, margin=margin, use_clear=True)
                    rgh_img.pack()
                finally:
                    for m, (uv_n, tn) in zip(obj_proc_mats, tmp_rn):
                        m.node_tree.nodes.remove(tn)
                        m.node_tree.nodes.remove(uv_n)

            # 5) Bake Tangent-Space Normal (2 samples, full-res near materials with Bump/Normal/Displacement)
            nrm_img = None
            if need_norm_bake:
                nrm_img = bpy.data.images.new(name=f"PBR_NRM_{slug}", width=res, height=res, alpha=False, float_buffer=False)
                nrm_img.colorspace_settings.name = "Non-Color"
                baked_image_names.add(nrm_img.name)
                tmp_nn = [_setup_bake_target(m, nrm_img, uv_name) for m in obj_proc_mats]
                try:
                    scene.cycles.samples = 2
                    scene.cycles.bake_type = "NORMAL"
                    scene.render.bake.normal_space = "TANGENT"
                    bpy.ops.object.bake(type="NORMAL", normal_space="TANGENT", uv_layer=uv_name, margin=margin, use_clear=True)
                    nrm_img.pack()
                finally:
                    for m, (uv_n, tn) in zip(obj_proc_mats, tmp_nn):
                        m.node_tree.nodes.remove(tn)
                        m.node_tree.nodes.remove(uv_n)

            # 6) Bake Cycles AO (and optional GI lightmap) on the SAME UV_BakedPBR for near hero meshes
            ao_img = None
            if args.bake_lightmap and is_full:
                ao_img = bpy.data.images.new(name=f"LM_AO_{slug}", width=res, height=res, alpha=False, float_buffer=False)
                ao_img.colorspace_settings.name = "Non-Color"
                baked_image_names.add(ao_img.name)
                tmp_an = [_setup_bake_target(m, ao_img, uv_name) for m in obj_proc_mats]
                try:
                    scene.cycles.samples = max(1, int(args.bake_samples))
                    scene.cycles.bake_type = "AO"
                    bpy.ops.object.bake(type="AO", uv_layer=uv_name, margin=margin, use_clear=True)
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
                finally:
                    for m, (uv_n, tn) in zip(obj_proc_mats, tmp_an):
                        m.node_tree.nodes.remove(tn)
                        m.node_tree.nodes.remove(uv_n)

                _bake_optional_gi_lightmap(obj, obj_proc_mats, uv_name, slug, res, margin)

            # 7) Rebuild each baked procedural material as a spotless glTF-native Principled BSDF!
            for m in obj_proc_mats:
                nt = m.node_tree
                nt.nodes.clear()
                m_out = nt.nodes.new("ShaderNodeOutputMaterial")
                m_out.location = (420, 0)
                bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
                bsdf.location = (100, 0)
                nt.links.new(bsdf.outputs["BSDF"], m_out.inputs["Surface"])

                uv_node = nt.nodes.new("ShaderNodeUVMap")
                uv_node.uv_map = uv_name
                uv_node.location = (-720, 0)

                t_bc = nt.nodes.new("ShaderNodeTexImage")
                t_bc.image = bc_img
                t_bc.location = (-400, 260)
                nt.links.new(uv_node.outputs["UV"], t_bc.inputs["Vector"])
                nt.links.new(t_bc.outputs["Color"], bsdf.inputs["Base Color"])

                if rgh_img is not None:
                    t_rgh = nt.nodes.new("ShaderNodeTexImage")
                    t_rgh.image = rgh_img
                    t_rgh.location = (-400, 0)
                    nt.links.new(uv_node.outputs["UV"], t_rgh.inputs["Vector"])
                    nt.links.new(t_rgh.outputs["Color"], bsdf.inputs["Roughness"])
                else:
                    bsdf.inputs["Roughness"].default_value = scalar_rough

                if met_img is not None:
                    t_met = nt.nodes.new("ShaderNodeTexImage")
                    t_met.image = met_img
                    t_met.location = (-400, -240)
                    nt.links.new(uv_node.outputs["UV"], t_met.inputs["Vector"])
                    nt.links.new(t_met.outputs["Color"], bsdf.inputs["Metallic"])
                else:
                    bsdf.inputs["Metallic"].default_value = scalar_metal

                if nrm_img is not None:
                    t_nrm = nt.nodes.new("ShaderNodeTexImage")
                    t_nrm.image = nrm_img
                    t_nrm.location = (-400, -480)
                    nt.links.new(uv_node.outputs["UV"], t_nrm.inputs["Vector"])
                    nmap = nt.nodes.new("ShaderNodeNormalMap")
                    nmap.location = (-120, -480)
                    nt.links.new(t_nrm.outputs["Color"], nmap.inputs["Color"])
                    nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])

                if emit_img is not None:
                    t_em = nt.nodes.new("ShaderNodeTexImage")
                    t_em.image = emit_img
                    t_em.location = (-400, -720)
                    nt.links.new(uv_node.outputs["UV"], t_em.inputs["Vector"])
                    nt.links.new(t_em.outputs["Color"], bsdf.inputs["Emission Color"])
                    bsdf.inputs["Emission Strength"].default_value = 1.0
                elif emit_strength_val > 0.01:
                    bsdf.inputs["Emission Color"].default_value = emit_color_val
                    bsdf.inputs["Emission Strength"].default_value = emit_strength_val

                if ao_img is not None:
                    t_ao = nt.nodes.new("ShaderNodeTexImage")
                    t_ao.image = ao_img
                    t_ao.location = (-120, -720)
                    nt.links.new(uv_node.outputs["UV"], t_ao.inputs["Vector"])
                    g_out = nt.nodes.new("ShaderNodeGroup")
                    g_out.node_tree = gltf_group
                    g_out.location = (200, -720)
                    nt.links.new(t_ao.outputs["Color"], g_out.inputs["Occlusion"])

                bsdf.inputs["Alpha"].default_value = 1.0
                m.use_backface_culling = False

            # If EVERY material slot on this object was baked onto UV_BakedPBR, make it the sole active UV!
            all_baked = all(s.material in obj_proc_mats for s in obj.material_slots if s.material)
            if all_baked:
                for uv_l in list(mesh.uv_layers):
                    if uv_l.name != uv_name:
                        mesh.uv_layers.remove(uv_l)
                mesh.uv_layers[uv_name].active = True
                mesh.uv_layers[uv_name].active_render = True
                for lm_entry in external_lightmaps:
                    if lm_entry.get("object") == obj.name:
                        lm_entry["uv_channel"] = 0
            else:
                if orig_uv_names and orig_uv_names[0] in mesh.uv_layers:
                    mesh.uv_layers[orig_uv_names[0]].active = True
                    mesh.uv_layers[orig_uv_names[0]].active_render = True

            pbr_baked_obj_names.add(obj.name)
            pbr_baked_materials.append({
                "object": obj.name,
                "material": primary_mat.name,
                "zone": obj.get("web_zone", "near"),
                "resolution": res,
                "bc_mean_rgb": [round(float(bc_rgb[:, :, ch].mean()), 4) for ch in range(3)],
                "has_roughness": rgh_img is not None,
                "has_normal": nrm_img is not None,
                "has_metallic_map": met_img is not None,
                "has_ao": ao_img is not None,
            })

        bpy.ops.object.select_all(action="DESELECT")

    # --- 4B. Cycles AO / Lightmap Baking on Already glTF-Native Hero Meshes (--bake-lightmap) ---
    def is_bake_eligible(obj) -> bool:
        if obj.type != "MESH" or obj.data is None or len(obj.data.polygons) == 0:
            return False
        if obj.name in pbr_baked_obj_names:
            return False
        mats = [s.material for s in obj.material_slots if s.material]
        if mats and all(_is_glass_or_pure_emissive(m) for m in mats):
            return False
        return True

    if args.bake_lightmap:
        scene.cycles.samples = max(1, int(args.bake_samples))
        # Prioritize NEAR hero meshes by camera-weighted importance (never waste bake slots on distant skyline!)
        candidates = [o for o in scene.objects if is_bake_eligible(o)]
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
                    else:
                        mat_remap[m] = m
                if slot.material not in obj_mats:
                    obj_mats.append(slot.material)

            imp_ratio = obj_screen_importance(obj) / max(1e-6, max_imp)
            base_sz = max(64, int(args.bake_size))
            if base_sz <= 256 or imp_ratio >= 0.30:
                res = base_sz
            elif imp_ratio >= 0.08:
                res = max(256, base_sz // 2)
            else:
                res = max(128, base_sz // 4)
            margin = max(4, res // 64)

            orig_uv_name = mesh.uv_layers[0].name if len(mesh.uv_layers) > 0 else None
            lm_uv = _smart_project_uv(obj, "UV_Lightmap", margin_uv=0.02)

            if orig_uv_name and orig_uv_name in mesh.uv_layers:
                mesh.uv_layers[orig_uv_name].active_render = True
            else:
                lm_uv.active_render = True

            slug = safe_slug(f"{idx:02d}_{obj.name}")
            ao_img = bpy.data.images.new(
                name=f"LM_AO_{slug}", width=res, height=res, alpha=False, float_buffer=False
            )
            ao_img.colorspace_settings.name = "Non-Color"
            baked_image_names.add(ao_img.name)

            ao_nodes: list[tuple[Any, Any, Any]] = []
            for mat in obj_mats:
                if mat.node_tree is None:
                    mat.use_nodes = True
                _uv_n, tex_node = _setup_bake_target(mat, ao_img, "UV_Lightmap")
                ao_nodes.append((mat, mat.node_tree, tex_node))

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

            for mat, nt, tex_node in ao_nodes:
                gltf_node = next(
                    (n for n in nt.nodes if n.type == "GROUP" and n.node_tree == gltf_group),
                    None,
                )
                if gltf_node is None:
                    gltf_node = nt.nodes.new("ShaderNodeGroup")
                    gltf_node.node_tree = gltf_group
                    gltf_node.location = (200, -400)
                nt.links.new(tex_node.outputs["Color"], gltf_node.inputs["Occlusion"])

            _bake_optional_gi_lightmap(obj, obj_mats, "UV_Lightmap", slug, res, margin)

            if orig_uv_name and orig_uv_name in mesh.uv_layers:
                mesh.uv_layers[orig_uv_name].active = True
                mesh.uv_layers[orig_uv_name].active_render = True

        bpy.ops.object.select_all(action="DESELECT")

    # --- 4C. Sanitize Spurious Alpha Links & Backface Culling on Solid Opaque Materials ---
    for obj in scene.objects:
        if obj.type != "MESH" or not obj.data:
            continue
        for mat in obj.data.materials:
            if mat is None or mat.node_tree is None:
                continue
            mat.use_backface_culling = False
            if not _material_has_true_alpha(mat):
                bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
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
        "schema_version": 2,
        "scene_name": blend_path.stem,
        "glb_file": "scene.glb",
        "cameras": cameras_meta,
        "sun": sun_meta,
        "world": world_meta,
        "hero_bounds": hero_bounds_meta,
        "scene_bounds": scene_bounds_meta,
        "color_management": color_mgmt_meta,
        "lightmaps": external_lightmaps,
        "bake": {
            "enabled": bool(args.bake_lightmap),
            "pbr_enabled": bool(bake_pbr_enabled),
            "mode": args.bake_mode if args.bake_lightmap else None,
            "device": active_device,
            "samples": int(args.bake_samples) if args.bake_lightmap else 0,
            "max_size": int(args.bake_size) if (args.bake_lightmap or bake_pbr_enabled) else 0,
            "baked_meshes": len({s["object"] for s in bake_stats}),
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
