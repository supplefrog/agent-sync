"""Lean reusable Blender PBR shader graph DSL and physical HDRI highlight-shoulder helpers.

Harvested from verified production runs so every 3D scene starts with clean ~10-25 node
real-scan PBR materials and smooth physical sky rolloff instead of sprawling node soup
or pasted constant sun discs.

Importable both outside Blender (HDRI/NumPy helpers) and inside Blender (`ShaderGraph`).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np


def compress_hdri_shoulder(
    rgb_linear: np.ndarray,
    knee: float = 2.3,
    rolloff: float = 2.4,
) -> np.ndarray:
    """Hue-preserving logarithmic highlight shoulder for HDRI skies behind haze/clouds.

    Leaves scene-linear values <= knee strictly unchanged while smoothly compressing
    extreme clear-sky solar peaks without clipping or hue shift.
    """
    if knee <= 0.0 or rolloff <= 0.0:
        raise ValueError(f"knee and rolloff must be > 0, got knee={knee}, rolloff={rolloff}")
    rgb = np.maximum(np.asarray(rgb_linear, dtype=np.float32), 0.0)
    luma = rgb[..., 0] * 0.2126 + rgb[..., 1] * 0.7152 + rgb[..., 2] * 0.0722
    safe_l = np.maximum(luma, 1e-6)
    excess = np.maximum(0.0, luma - knee)
    target = np.minimum(luma, knee) + rolloff * np.log1p(excess / rolloff)
    gain = np.where(luma > knee, target / safe_l, 1.0).astype(np.float32)
    return (rgb * gain[..., None]).astype(np.float32)


def write_hdri_shoulder(
    src_path: Path | str,
    dst_path: Path | str,
    *,
    knee: float = 2.3,
    rolloff: float = 2.4,
) -> Path:
    """Read an .exr or .hdr environment map, apply cloud-shoulder rolloff, and write .hdr."""
    import cv2

    src = Path(src_path).resolve()
    dst = Path(dst_path).resolve()
    if not src.is_file():
        raise FileNotFoundError(f"HDRI source not found: {src}")

    rgb: np.ndarray | None = None
    if src.suffix.lower() == ".exr":
        try:
            import OpenEXR  # type: ignore

            ch = OpenEXR.File(str(src)).channels()
            key = "RGBA" if "RGBA" in ch else ("RGB" if "RGB" in ch else next(iter(ch)))
            rgb = ch[key].pixels[..., :3].astype(np.float32)
        except Exception:
            rgb = None

    if rgb is None:
        raw = cv2.imread(str(src), cv2.IMREAD_ANYDEPTH | cv2.IMREAD_COLOR)
        if raw is None:
            raise RuntimeError(f"Unable to decode HDRI image (EXR/HDR): {src}")
        rgb = raw[..., ::-1].astype(np.float32)

    out_rgb = compress_hdri_shoulder(rgb, knee=knee, rolloff=rolloff)
    dst.parent.mkdir(parents=True, exist_ok=True)
    ok = cv2.imwrite(str(dst), out_rgb[..., ::-1])
    if not ok:
        raise RuntimeError(f"Failed writing HDRI output: {dst}")
    return dst


def _put(node: Any, key: int | str, val: Any) -> None:
    import bpy  # type: ignore

    if isinstance(val, bpy.types.NodeSocket):
        node.id_data.links.new(val, node.inputs[key])
    else:
        sock = node.inputs[key]
        if isinstance(val, tuple) and len(val) == 3 and sock.type == "RGBA":
            val = (*val, 1.0)
        sock.default_value = val


def drop_unused_nodes(node_tree: Any) -> int:
    """Remove all nodes unreachable from active Material/World outputs; returns removed count."""
    seen: set[Any] = set()

    def _visit(node: Any) -> None:
        if node in seen:
            return
        seen.add(node)
        for inp in node.inputs:
            for lk in inp.links:
                _visit(lk.from_node)

    for n in node_tree.nodes:
        if n.type in ("OUTPUT_MATERIAL", "OUTPUT_WORLD"):
            _visit(n)
    removed = 0
    for n in list(node_tree.nodes):
        if n not in seen:
            node_tree.nodes.remove(n)
            removed += 1
    return removed


class ShaderGraph:
    """Minimal readable DSL for building clean 10-25 node Cycles/EEVEE Principled PBR shaders."""

    def __init__(self, material: Any, *, reset: bool = True) -> None:
        material.use_nodes = True
        self.material = material
        self.tree = material.node_tree
        self.nodes = self.tree.nodes
        if reset:
            self.nodes.clear()
            self.bsdf = self.node("BsdfPrincipled", 5.0, 0.0)
            self.out = self.node("OutputMaterial", 6.5, 0.0)
            _put(self.out, "Surface", self.bsdf.outputs[0])
        else:
            self.bsdf = next(n for n in self.nodes if n.type == "BSDF_PRINCIPLED")
            self.out = next(n for n in self.nodes if n.type == "OUTPUT_MATERIAL")

    def node(self, kind: str, x: float, y: float, label: str = "") -> Any:
        n = self.nodes.new("ShaderNode" + kind)
        n.location = (x * 300.0, y * 250.0)
        if label:
            n.label = label
        return n

    def set(self, node: Any, key: int | str, val: Any) -> None:
        _put(node, key, val)

    def tex(self, image_or_path: Path | str | Any, uv: Any = None, x: float = -1.0, y: float = 0.0, *, raw: bool = True) -> Any:
        import bpy  # type: ignore

        t = self.node("TexImage", x, y)
        if isinstance(image_or_path, (Path, str)):
            p = Path(image_or_path)
            if p.is_file():
                im = bpy.data.images.load(str(p.resolve()), check_existing=True)
            else:
                im = bpy.data.images[str(image_or_path)]
            im.colorspace_settings.name = "Non-Color" if raw else "sRGB"
            t.image = im
        else:
            t.image = image_or_path
        if uv is not None:
            _put(t, "Vector", uv)
        return t.outputs["Color"]

    def mapping(self, uv: Any, scale: tuple[float, float, float], x: float = -2.0, y: float = 0.0, offset: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> Any:
        m = self.node("Mapping", x, y)
        _put(m, "Vector", uv)
        _put(m, "Scale", scale)
        _put(m, "Location", offset)
        return m.outputs["Vector"]

    def mix(self, a: Any, b: Any, x: float, y: float, *, factor: Any = 1.0, mode: str = "MULTIPLY", label: str = "") -> Any:
        m = self.node("Mix", x, y, label)
        m.data_type = "RGBA"
        m.blend_type = mode
        _put(m, "Factor", factor)
        _put(m, "A", a)
        _put(m, "B", b)
        return m.outputs["Result"]

    def remap(self, val: Any, lo: float, hi: float, out_lo: float, out_hi: float, x: float, y: float) -> Any:
        n = self.node("MapRange", x, y)
        for idx, arg in enumerate((val, lo, hi, out_lo, out_hi)):
            _put(n, idx, arg)
        return n.outputs[0]

    def normal(self, color_sock: Any, strength: Any = 1.0, x: float = 3.5, y: float = -2.5, uv_map: str = "") -> Any:
        n = self.node("NormalMap", x, y, "Tangent Normal")
        n.space = "TANGENT"
        n.uv_map = uv_map
        _put(n, "Strength", strength)
        _put(n, "Color", color_sock)
        _put(self.bsdf, "Normal", n.outputs["Normal"])
        return n.outputs["Normal"]

    def displace(self, height_sock: Any, *, midlevel: float = 0.5, scale: float = 0.025, x: float = 5.0, y: float = -4.5) -> Any:
        d = self.node("Displacement", x, y, "True Relief")
        d.space = "WORLD"
        _put(d, "Height", height_sock)
        _put(d, "Midlevel", midlevel)
        _put(d, "Scale", scale)
        self.material.displacement_method = "DISPLACEMENT"
        _put(self.out, "Displacement", d.outputs["Displacement"])
        return d.outputs["Displacement"]

    def set_pbr(self, base_color: Any, roughness: Any, metallic: Any = 0.0) -> None:
        _put(self.bsdf, "Base Color", base_color)
        _put(self.bsdf, "Roughness", roughness)
        _put(self.bsdf, "Metallic", metallic)
