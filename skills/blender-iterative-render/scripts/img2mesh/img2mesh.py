"""Model-agnostic Image-to-3D CLI -> real-world-scaled PBR .glb + .blend (+ optional 2x2 Cycles turntable).

Usage:
    python img2mesh.py --image <prop.png> --out <outdir> \
        [--backend auto|trellis2|hunyuan21|hunyuan2mini|sf3d|trellis|instantmesh|hunyuan2|triposg] \
        [--height-m 0.65] [--turntable] [--blender <path>]
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import blender_review_image as review_image

INSTALL_HINT = "Install img2mesh dependencies: python -m pip install gradio_client trimesh Pillow"

DEFAULT_BLENDER = Path(r"C:\Program Files\Blender Foundation\Blender 5.3\blender.exe")
POSTPROCESS_SCRIPT = Path(__file__).with_name("blender_postprocess.py")


@dataclass(frozen=True)
class BackendSpec:
    key: str
    space_id: str
    description: str
    default_yaw_deg: float
    runner: Callable[[Path, dict[str, Any]], tuple[Path, dict[str, Any]]]


def _dependency(name: str):
    try:
        return importlib.import_module(name)
    except ImportError as exc:
        raise ImportError(f"{exc}. {INSTALL_HINT}") from exc


def handle_file(path: str):
    return _dependency("gradio_client").handle_file(path)


def _make_client(space_id: str):
    token = os.environ.get("HF_TOKEN") or None
    return _dependency("gradio_client").Client(space_id, token=token, verbose=False)


def _extract_filepath(val: Any) -> Path | None:
    if val is None:
        return None
    if isinstance(val, (str, Path)):
        p = Path(str(val))
        return p if p.is_file() else None
    if isinstance(val, dict):
        for k in ("path", "value", "url"):
            v = val.get(k)
            if isinstance(v, str) and Path(v).is_file():
                return Path(v)
    return None


def _file_handle(val: Any):
    p = _extract_filepath(val)
    if p is not None:
        return handle_file(str(p))
    if isinstance(val, dict) and val.get("url"):
        return handle_file(val["url"])
    return val


def _run_trellis2(image_path: Path, cfg: dict[str, Any]) -> tuple[Path, dict[str, Any]]:
    client = _make_client("microsoft/TRELLIS.2")
    client.predict(api_name="/start_session")
    prep = client.predict(input=handle_file(str(image_path)), api_name="/preprocess_image")
    prep_handle = _file_handle(prep)
    decimation = int(max(100000, min(500000, cfg.get("decimation_target", 150000))))
    tex_size = int(max(1024, min(4096, cfg.get("texture_size", 2048))))
    res = client.predict(
        image=prep_handle,
        seed=int(cfg.get("seed", 42)),
        resolution=str(cfg.get("resolution", "1024")),
        ss_guidance_strength=7.5,
        ss_guidance_rescale=0.7,
        ss_sampling_steps=12,
        ss_rescale_t=5.0,
        shape_slat_guidance_strength=7.5,
        shape_slat_guidance_rescale=0.5,
        shape_slat_sampling_steps=12,
        shape_slat_rescale_t=3.0,
        tex_slat_guidance_strength=1.0,
        tex_slat_guidance_rescale=0.0,
        tex_slat_sampling_steps=12,
        tex_slat_rescale_t=3.0,
        decimation_target=decimation,
        texture_size=tex_size,
        api_name="/generate_glb",
    )
    glb = _extract_filepath(res)
    if not glb:
        raise RuntimeError(f"TRELLIS.2 returned no GLB file: {res!r}")
    return glb, {
        "space_used": "microsoft/TRELLIS.2",
        "endpoints": ["/start_session", "/preprocess_image", "/generate_glb"],
        "decimation_target": decimation,
        "texture_size": tex_size,
    }


def _run_trellis(image_path: Path, cfg: dict[str, Any]) -> tuple[Path, dict[str, Any]]:
    client = _make_client("trellis-community/TRELLIS")
    client.predict(api_name="/start_session")
    prep = client.predict(image=handle_file(str(image_path)), api_name="/preprocess_image")
    prep_handle = _file_handle(prep)
    tex_size = int(max(512, min(2048, cfg.get("texture_size", 1024))))
    res = client.predict(
        image=prep_handle,
        multiimages=[],
        seed=int(cfg.get("seed", 42)),
        ss_guidance_strength=7.5,
        ss_sampling_steps=12,
        slat_guidance_strength=3.0,
        slat_sampling_steps=12,
        multiimage_algo="stochastic",
        mesh_simplify=0.95,
        texture_size=tex_size,
        api_name="/generate_and_extract_glb",
    )
    glb = _extract_filepath(res[2] if isinstance(res, (tuple, list)) and len(res) >= 3 else res)
    if not glb:
        raise RuntimeError(f"trellis-community/TRELLIS returned no GLB file: {res!r}")
    return glb, {
        "space_used": "trellis-community/TRELLIS",
        "endpoints": ["/start_session", "/preprocess_image", "/generate_and_extract_glb"],
        "texture_size": tex_size,
    }


def _run_hunyuan21(image_path: Path, cfg: dict[str, Any]) -> tuple[Path, dict[str, Any]]:
    client = _make_client("tencent/Hunyuan3D-2.1")
    res = client.predict(
        image=handle_file(str(image_path)),
        mv_image_front=None,
        mv_image_back=None,
        mv_image_left=None,
        mv_image_right=None,
        steps=int(cfg.get("steps", 30)),
        guidance_scale=5.0,
        seed=int(cfg.get("seed", 42)),
        octree_resolution=256,
        check_box_rembg=True,
        num_chunks=8000,
        randomize_seed=False,
        api_name="/generation_all",
    )
    if not isinstance(res, (tuple, list)) or len(res) < 2:
        raise RuntimeError(f"Unexpected Hunyuan3D-2.1 response: {res!r}")
    textured = _extract_filepath(res[1])
    untextured = _extract_filepath(res[0])
    glb = textured or untextured
    if not glb:
        raise RuntimeError(f"Hunyuan3D-2.1 returned no GLB file: {res!r}")
    return glb, {
        "space_used": "tencent/Hunyuan3D-2.1",
        "endpoints": ["/generation_all"],
        "textured_returned": textured is not None,
        "mesh_stats": res[3] if len(res) > 3 else None,
    }


def _run_hunyuan2(image_path: Path, cfg: dict[str, Any]) -> tuple[Path, dict[str, Any]]:
    client = _make_client("tencent/Hunyuan3D-2")
    res = client.predict(
        caption=None,
        image=handle_file(str(image_path)),
        mv_image_front=None,
        mv_image_back=None,
        mv_image_left=None,
        mv_image_right=None,
        steps=int(cfg.get("steps", 30)),
        guidance_scale=5.0,
        seed=int(cfg.get("seed", 42)),
        octree_resolution=256,
        check_box_rembg=True,
        num_chunks=8000,
        randomize_seed=False,
        api_name="/generation_all",
    )
    if not isinstance(res, (tuple, list)) or len(res) < 2:
        raise RuntimeError(f"Unexpected Hunyuan3D-2 response: {res!r}")
    textured = _extract_filepath(res[1])
    untextured = _extract_filepath(res[0])
    glb = textured or untextured
    if not glb:
        raise RuntimeError(f"Hunyuan3D-2 returned no GLB file: {res!r}")
    return glb, {
        "space_used": "tencent/Hunyuan3D-2",
        "endpoints": ["/generation_all"],
        "textured_returned": textured is not None,
        "mesh_stats": res[3] if len(res) > 3 else None,
    }


def _run_hunyuan2mini(image_path: Path, cfg: dict[str, Any]) -> tuple[Path, dict[str, Any]]:
    client = _make_client("tencent/Hunyuan3D-2mini-Turbo")
    res = client.predict(image=handle_file(str(image_path)), api_name="/generation_all")
    glb = _extract_filepath(res[1] if isinstance(res, (tuple, list)) and len(res) > 1 else res)
    if not glb:
        raise RuntimeError(f"Hunyuan3D-2mini-Turbo returned no GLB file: {res!r}")
    return glb, {"space_used": "tencent/Hunyuan3D-2mini-Turbo", "endpoints": ["/generation_all"]}


def _run_sf3d(image_path: Path, cfg: dict[str, Any]) -> tuple[Path, dict[str, Any]]:
    """Run Stable Fast 3D across verified public SF3D Spaces (healthy community mirrors + official)."""
    tex_size = int(max(512, min(2048, cfg.get("texture_size", 2048))))
    remesh = str(cfg.get("remesh_option", "None"))
    mirrors = [
        ("Cq79/stable-fast-3d", "/image_to_glb", "single"),
        ("Upsampler/stable-fast-3d", "/image_to_glb", "single"),
        ("stabilityai/stable-fast-3d", "/run_button", "pair"),
    ]
    errs: list[str] = []
    for space_id, endpoint, ret_kind in mirrors:
        try:
            client = _make_client(space_id)
            res = client.predict(
                input_image=handle_file(str(image_path)),
                foreground_ratio=0.85,
                remesh_option=remesh,
                vertex_count=-1,
                texture_size=tex_size,
                api_name=endpoint,
            )
            raw_val = res[1] if (ret_kind == "pair" and isinstance(res, (tuple, list)) and len(res) >= 2) else res
            glb = _extract_filepath(raw_val)
            if not glb:
                raise RuntimeError(f"{space_id} returned no GLB file: {res!r}")
            return glb, {
                "space_used": space_id,
                "endpoints": [endpoint],
                "texture_size": tex_size,
                "remesh_option": remesh,
                "mirror_errors": errs,
            }
        except Exception as exc:
            errs.append(f"{space_id}: {type(exc).__name__}: {exc}")
    raise RuntimeError("All SF3D Spaces failed: " + " | ".join(errs))


def _run_instantmesh(image_path: Path, cfg: dict[str, Any]) -> tuple[Path, dict[str, Any]]:
    from PIL import Image

    client = _make_client("TencentARC/InstantMesh")
    # Skip rembg only if input already has a real non-opaque alpha channel
    has_alpha = False
    try:
        with Image.open(image_path) as im:
            if "A" in im.getbands():
                lo, _ = im.getchannel("A").getextrema()
                has_alpha = lo < 250
    except Exception:
        pass
    prep = client.predict(
        input_image=handle_file(str(image_path)),
        do_remove_background=not has_alpha,
        api_name="/preprocess",
    )
    prep_handle = _file_handle(prep)
    client.predict(
        input_image=prep_handle,
        sample_steps=int(cfg.get("mvs_steps", 50)),
        sample_seed=int(cfg.get("seed", 42)),
        api_name="/generate_mvs",
    )
    res = client.predict(api_name="/make3d")
    glb = _extract_filepath(res[1] if isinstance(res, (tuple, list)) and len(res) >= 2 else res)
    if not glb:
        raise RuntimeError(f"InstantMesh returned no GLB file: {res!r}")
    return glb, {
        "space_used": "TencentARC/InstantMesh",
        "endpoints": ["/preprocess", "/generate_mvs", "/make3d"],
        "removed_background": not has_alpha,
        "mvs_steps": int(cfg.get("mvs_steps", 50)),
    }


def _run_triposg(image_path: Path, cfg: dict[str, Any]) -> tuple[Path, dict[str, Any]]:
    client = _make_client("VAST-AI/TripoSG")
    client.predict(api_name="/start_session")
    seg = client.predict(image=handle_file(str(image_path)), api_name="/run_segmentation")
    seg_handle = _file_handle(seg)
    mesh_res = client.predict(
        image=seg_handle,
        seed=int(cfg.get("seed", 42)),
        num_inference_steps=50,
        guidance_scale=7.0,
        simplify=True,
        target_face_num=int(min(100000, cfg.get("decimation_target", 100000))),
        api_name="/image_to_3d",
    )
    mesh_path = _extract_filepath(mesh_res)
    if not mesh_path:
        raise RuntimeError(f"TripoSG /image_to_3d returned no GLB file: {mesh_res!r}")
    tex_res = client.predict(
        image=seg_handle,
        mesh_path=handle_file(str(mesh_path)),
        seed=int(cfg.get("seed", 42)),
        api_name="/run_texture",
    )
    glb = _extract_filepath(tex_res) or mesh_path
    return glb, {
        "space_used": "VAST-AI/TripoSG",
        "endpoints": ["/start_session", "/run_segmentation", "/image_to_3d", "/run_texture"],
        "textured_returned": _extract_filepath(tex_res) is not None,
    }


BACKENDS: dict[str, BackendSpec] = {
    "trellis2": BackendSpec(
        "trellis2", "microsoft/TRELLIS.2", "Microsoft TRELLIS.2 full-PBR GLB", 0.0, _run_trellis2
    ),
    "hunyuan21": BackendSpec(
        "hunyuan21", "tencent/Hunyuan3D-2.1", "Tencent Hunyuan3D 2.1 full-PBR GLB", 0.0, _run_hunyuan21
    ),
    "trellis": BackendSpec(
        "trellis", "trellis-community/TRELLIS", "TRELLIS v1 community full-PBR GLB", 0.0, _run_trellis
    ),
    "sf3d": BackendSpec(
        "sf3d",
        "Cq79/stable-fast-3d",
        "Stable Fast 3D UV-mapped PBR GLB (base_color + normal + metallic/roughness)",
        180.0,
        _run_sf3d,
    ),
    "instantmesh": BackendSpec(
        "instantmesh",
        "TencentARC/InstantMesh",
        "TencentARC InstantMesh (Zero123++ 6-view diffusion + FlexiCubes GLB)",
        180.0,
        _run_instantmesh,
    ),
    "hunyuan2": BackendSpec(
        "hunyuan2", "tencent/Hunyuan3D-2", "Tencent Hunyuan3D 2 textured GLB", 0.0, _run_hunyuan2
    ),
    "hunyuan2mini": BackendSpec(
        "hunyuan2mini",
        "tencent/Hunyuan3D-2mini-Turbo",
        "Tencent Hunyuan3D 2mini Turbo",
        0.0,
        _run_hunyuan2mini,
    ),
    "triposg": BackendSpec(
        "triposg", "VAST-AI/TripoSG", "VAST-AI TripoSG shape + texture GLB", 0.0, _run_triposg
    ),
}

# Best PBR quality first; falls back cleanly past ZeroGPU caps / upstream outages to verified live Spaces
DEFAULT_AUTO_ORDER = [
    "trellis2",
    "hunyuan21",
    "sf3d",
    "instantmesh",
    "trellis",
    "hunyuan2",
    "triposg",
    "hunyuan2mini",
]


def inspect_glb_trimesh(glb_path: Path) -> dict[str, Any]:
    trimesh = _dependency("trimesh")
    scene_or_mesh = trimesh.load(str(glb_path), force="scene")
    geoms = list(scene_or_mesh.geometry.values()) if isinstance(scene_or_mesh, trimesh.Scene) else [scene_or_mesh]
    total_verts = 0
    total_faces = 0
    has_uv = False
    materials = []
    for g in geoms:
        if hasattr(g, "vertices"):
            total_verts += int(len(g.vertices))
        if hasattr(g, "faces"):
            total_faces += int(len(g.faces))
        vis = getattr(g, "visual", None)
        if vis is not None:
            if getattr(vis, "uv", None) is not None and len(vis.uv) > 0:
                has_uv = True
            mat = getattr(vis, "material", None)
            if mat is not None:
                mat_info: dict[str, Any] = {"type": type(mat).__name__}
                for attr in (
                    "baseColorTexture",
                    "metallicRoughnessTexture",
                    "normalTexture",
                    "occlusionTexture",
                    "emissiveTexture",
                    "image",
                ):
                    img = getattr(mat, attr, None)
                    if img is not None and hasattr(img, "size"):
                        mat_info[attr] = list(img.size)
                for sc in ("metallicFactor", "roughnessFactor"):
                    v = getattr(mat, sc, None)
                    if v is not None:
                        mat_info[sc] = round(float(v), 4)
                materials.append(mat_info)
    bounds = scene_or_mesh.bounds.tolist() if getattr(scene_or_mesh, "bounds", None) is not None else None
    extents = scene_or_mesh.extents.tolist() if getattr(scene_or_mesh, "extents", None) is not None else None
    return {
        "file": str(glb_path),
        "size_bytes": glb_path.stat().st_size,
        "geometry_count": len(geoms),
        "vertices": total_verts,
        "faces": total_faces,
        "has_uv": has_uv,
        "bounds": bounds,
        "extents": extents,
        "materials": materials,
    }


def stitch_turntable_grid(
    turntable_info: dict[str, Any],
    out_png: Path,
    title_footer: str,
) -> Path:
    from PIL import Image, ImageDraw, ImageFont

    views = turntable_info["views"]
    imgs = []
    for view in views:
        with Image.open(view["file"]) as source:
            imgs.append(source.convert("RGBA" if source.has_transparency_data else "RGB"))
    tw, th = imgs[0].size
    mode = "RGBA" if any(im.mode == "RGBA" for im in imgs) else "RGB"
    grid = Image.new(mode, (tw * 2, th * 2), (20, 22, 24))
    positions = [(0, 0), (tw, 0), (0, th), (tw, th)]

    try:
        font = ImageFont.truetype("C:/Windows/Fonts/consola.ttf", 16)
        font_sm = ImageFont.truetype("C:/Windows/Fonts/consola.ttf", 13)
    except Exception:
        font = ImageFont.load_default()
        font_sm = font

    draw = ImageDraw.Draw(grid, "RGBA")
    for (x, y), im, meta in zip(positions, imgs, views):
        grid.paste(im, (x, y))
        draw.rectangle([x, y, x + tw, y + 28], fill=(12, 14, 18, 185))
        draw.text((x + 10, y + 6), meta["label"], fill=(240, 242, 246, 255), font=font)

    draw.line([(tw, 0), (tw, th * 2)], fill=(70, 76, 86, 255), width=2)
    draw.line([(0, th), (tw * 2, th)], fill=(70, 76, 86, 255), width=2)

    draw.rectangle([0, th * 2 - 26, tw * 2, th * 2], fill=(10, 12, 16, 210))
    draw.text((10, th * 2 - 20), title_footer, fill=(215, 224, 236, 255), font=font_sm)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    return review_image.save_review(grid, out_png)


def run_blender_postprocess(
    blender_exe: Path,
    glb_in: Path,
    blend_out: Path,
    glb_out: Path,
    audit_out: Path,
    asset_name: str,
    height_m: float,
    yaw_deg: float,
    recalc_normals: bool,
    turntable_dir: Path | None,
    samples: int,
) -> dict[str, Any]:
    cmd = [
        str(blender_exe),
        "--background",
        "--factory-startup",
        "--disable-autoexec",
        "--threads",
        "4",
        "--python-exit-code",
        "1",
        "--python",
        str(POSTPROCESS_SCRIPT),
        "--",
        "--glb-in",
        str(glb_in),
        "--blend-out",
        str(blend_out),
        "--glb-out",
        str(glb_out),
        "--audit-out",
        str(audit_out),
        "--asset-name",
        asset_name,
        "--height-m",
        str(height_m),
        "--yaw-deg",
        str(yaw_deg),
        "--samples",
        str(samples),
        "--tile-res",
        "512",
    ]
    if recalc_normals:
        cmd.append("--recalc-normals")
    if turntable_dir is not None:
        cmd.extend(["--turntable-dir", str(turntable_dir)])

    t0 = time.perf_counter()
    proc = subprocess.run(cmd, capture_output=True, text=True)
    elapsed = round(time.perf_counter() - t0, 2)
    if proc.returncode != 0:
        raise RuntimeError(
            f"Blender postprocess failed (rc={proc.returncode}, {elapsed}s):\n"
            f"STDOUT:\n{proc.stdout[-2000:]}\nSTDERR:\n{proc.stderr[-2000:]}"
        )
    audit = json.loads(audit_out.read_text(encoding="utf-8"))
    audit["blender_wall_s"] = elapsed
    return audit


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Convert a 2D reference image into a real-world-scaled PBR .glb + .blend asset."
    )
    p.add_argument("--image", required=True, help="Input 2D reference image path (.png/.jpg/.webp)")
    p.add_argument("--out", required=True, help="Output directory")
    p.add_argument(
        "--backend",
        default="auto",
        choices=["auto", *BACKENDS.keys()],
        help="Image-to-3D backend (default: auto fallback order)",
    )
    p.add_argument("--name", default="", help="Asset stem name (default: input image stem)")
    p.add_argument(
        "--height-m",
        type=float,
        default=0.65,
        help="Target real-world Z height in meters (<=0 keeps raw scale; default: 0.65)",
    )
    p.add_argument(
        "--yaw-deg",
        type=float,
        default=None,
        help="Override Z-axis yaw alignment in degrees (default: backend convention -> faces -Y)",
    )
    p.add_argument("--seed", type=int, default=42, help="Deterministic seed (default: 42)")
    p.add_argument("--texture-size", type=int, default=2048, help="Requested texture size (default: 2048)")
    p.add_argument(
        "--decimation-target",
        type=int,
        default=150000,
        help="Requested face target for supported backends (default: 150000)",
    )
    p.add_argument("--recalc-normals", action="store_true", help="Force Blender normal recalculation")
    p.add_argument(
        "--turntable",
        action="store_true",
        help="Render a 1024x1024 2x2 Cycles OptiX studio proof (Front, 3/4 Right, Back, Top-3/4)",
    )
    p.add_argument("--samples", type=int, default=48, help="Cycles samples per turntable view (default: 48)")
    p.add_argument(
        "--blender",
        default=str(DEFAULT_BLENDER),
        help=f"Path to Blender 5.3 executable (default: {DEFAULT_BLENDER})",
    )
    review_image.add_flags(p)
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    image_path = Path(args.image).resolve()
    if not image_path.is_file():
        print(f"ERROR: Input image not found: {image_path}", file=sys.stderr)
        return 2

    blender_exe = Path(args.blender).resolve()
    if not blender_exe.is_file():
        print(f"ERROR: Blender executable not found: {blender_exe}", file=sys.stderr)
        return 2

    # Fail before uploading an image or spending remote inference time.
    try:
        for name in ("gradio_client", "trimesh", "PIL"):
            _dependency(name)
    except ImportError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = args.name.strip() or image_path.stem

    order = DEFAULT_AUTO_ORDER if args.backend == "auto" else [args.backend]
    cfg = {
        "seed": args.seed,
        "texture_size": args.texture_size,
        "decimation_target": args.decimation_target,
    }

    attempts: list[dict[str, Any]] = []
    chosen_backend: BackendSpec | None = None
    raw_glb_src: Path | None = None
    backend_extra: dict[str, Any] = {}
    t_total = time.perf_counter()

    for key in order:
        spec = BACKENDS[key]
        t0 = time.perf_counter()
        print(f"[img2mesh] Trying backend '{key}' ({spec.space_id})...", flush=True)
        try:
            glb_tmp, extra = spec.runner(image_path, cfg)
            dt = round(time.perf_counter() - t0, 2)
            space_used = extra.get("space_used", spec.space_id)
            attempts.append({
                "backend": key,
                "space_id": space_used,
                "status": "ok",
                "wall_s": dt,
                "extra": extra,
            })
            chosen_backend = spec
            raw_glb_src = glb_tmp
            backend_extra = extra
            print(f"[img2mesh] Backend '{key}' ({space_used}) succeeded in {dt:.1f}s -> {glb_tmp}", flush=True)
            break
        except Exception as exc:
            dt = round(time.perf_counter() - t0, 2)
            err_msg = f"{type(exc).__name__}: {exc}"
            attempts.append({
                "backend": key,
                "space_id": spec.space_id,
                "status": "error",
                "wall_s": dt,
                "error": err_msg,
            })
            print(f"[img2mesh] Backend '{key}' failed after {dt:.1f}s: {err_msg}", flush=True)

    if chosen_backend is None or raw_glb_src is None:
        fail_meta = {"status": "failed", "image": str(image_path), "attempts": attempts}
        (out_dir / f"{stem}.meta.json").write_text(json.dumps(fail_meta, indent=2), encoding="utf-8")
        print("ERROR: All requested Image-to-3D backends failed.", file=sys.stderr)
        return 1

    raw_glb_path = out_dir / f"{stem}_raw.glb"
    shutil.copy2(raw_glb_src, raw_glb_path)

    trimesh_raw = inspect_glb_trimesh(raw_glb_path)
    print(
        f"[img2mesh] Raw GLB audit (trimesh): verts={trimesh_raw['vertices']} "
        f"faces={trimesh_raw['faces']} uv={trimesh_raw['has_uv']} "
        f"size={trimesh_raw['size_bytes']/1e6:.2f} MB",
        flush=True,
    )

    blend_out = out_dir / f"{stem}.blend"
    glb_out = out_dir / f"{stem}.glb"
    audit_out = out_dir / f"{stem}.audit.json"
    turntable_tmp = (out_dir / f"_{stem}_turntable_views") if args.turntable else None
    yaw_deg = chosen_backend.default_yaw_deg if args.yaw_deg is None else args.yaw_deg

    audit = run_blender_postprocess(
        blender_exe=blender_exe,
        glb_in=raw_glb_path,
        blend_out=blend_out,
        glb_out=glb_out,
        audit_out=audit_out,
        asset_name=stem,
        height_m=args.height_m,
        yaw_deg=yaw_deg,
        recalc_normals=args.recalc_normals,
        turntable_dir=turntable_tmp,
        samples=args.samples,
    )

    space_used = backend_extra.get("space_used", chosen_backend.space_id)
    turntable_png: Path | None = None
    if args.turntable and audit.get("turntable"):
        sz = audit["normalized_bbox"]["size"]
        pbr_items = list(audit.get("pbr_channels") or [])
        if not pbr_items and audit.get("color_attributes"):
            pbr_items = [f"vcol({','.join(audit['color_attributes'])})"]
        pbr_str = ",".join(pbr_items or ["none"])
        footer = (
            f"{stem} | {space_used} | {audit['total_tris']:,} tris | "
            f"{sz[0]:.2f}x{sz[1]:.2f}x{sz[2]:.2f}m | PBR: {pbr_str}"
        )
        turntable_png = stitch_turntable_grid(
            audit["turntable"],
            review_image.review_path(out_dir / f"{stem}_turntable.jpg", exact=review_image.lossless(args)),
            footer,
        )
        if turntable_tmp and turntable_tmp.exists():
            shutil.rmtree(turntable_tmp, ignore_errors=True)
        print(f"[img2mesh] Turntable proof -> {turntable_png}", flush=True)

    trimesh_norm = inspect_glb_trimesh(glb_out)
    total_wall = round(time.perf_counter() - t_total, 2)
    meta = {
        "status": "ok",
        "asset_name": stem,
        "input_image": str(image_path),
        "backend": chosen_backend.key,
        "space_id": space_used,
        "backend_extra": backend_extra,
        "attempts": attempts,
        "total_wall_s": total_wall,
        "outputs": {
            "raw_glb": str(raw_glb_path),
            "glb": str(glb_out),
            "blend": str(blend_out),
            "audit_json": str(audit_out),
            "turntable": str(turntable_png) if turntable_png else None,
            "turntable_png": str(turntable_png) if turntable_png and turntable_png.suffix == ".png" else None,
        },
        "trimesh_raw": trimesh_raw,
        "trimesh_normalized": trimesh_norm,
        "blender_audit": audit,
    }
    meta_path = out_dir / f"{stem}.meta.json"
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(f"[img2mesh] DONE in {total_wall:.1f}s -> {meta_path}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
