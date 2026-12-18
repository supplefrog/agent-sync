"""Physics-settled 3D debris scatter & capillary wet-seam proximity tool for Blender 5.3.

Standalone, model-agnostic, CPU-only CLI utility with three subcommands:
  1. `drop`:     Runs a temporary Bullet Rigid Body simulation to drop clustered 3D
                 debris/rubble/props onto a floor against passive obstacles, captures
                 final settled transforms, strips all temporary physics data cleanly,
                 runs an evaluated-mesh BVH contact & penetration audit, prunes
                 outliers, and (by default) attaches the `ContactSeamProximity`
                 Geometry Nodes modifier.
  2. `wet-seam`: Attaches/updates the lightweight `ContactSeamProximity` Geometry Nodes
                 modifier on floor mesh(es), computing world-space `Geometry Proximity`
                 to a `Contact_Occluders` collection and storing `contact_seam_mask`
                 (0..1 smooth falloff) readable via Shader Attribute nodes in Cycles
                 and EEVEE Next.
  3. `audit`:    Read-only evaluated-mesh BVH contact audit of an existing debris
                 collection against floor & passive colliders.

Dual-mode execution:
  - From standard Python: automatically locates Blender 5.3 and re-executes itself
    headless (`--factory-startup --disable-autoexec -b --threads <N> --python-exit-code 1`).
  - Inside Blender: executes directly in-process via `bpy`.

Safety invariants:
  - Never modifies `--blend <in.blend>` in place (strictly refuses identical paths).
  - Performs zero GPU / Cycles / EEVEE rendering calls.
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import math
import os
import random
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Constants (single source of truth)
# ---------------------------------------------------------------------------
DEFAULT_FRAMES = 75
DEFAULT_SEED = 42
DEFAULT_SUBSTEPS = 10
DEFAULT_SOLVER_ITERATIONS = 20
DEFAULT_GRAVITY = -9.81
DEFAULT_SEAM_RADIUS_M = 0.28
DEFAULT_MAX_GAP_MM = 5.0
DEFAULT_MAX_PENETRATION_MM = 2.0
DEFAULT_COLLISION_MARGIN_M = 0.0004
DEFAULT_SPAWN_CLEARANCE_M = 0.008
DEFAULT_DROP_HEIGHT_RANGE = (0.04, 0.20)
DEFAULT_DEBRIS_COLLECTION = "Contact_Debris"
DEFAULT_OCCLUDER_COLLECTION = "Contact_Occluders"
DEFAULT_SEAM_MODIFIER_NAME = "ContactSeamProximity"
DEFAULT_SEAM_ATTR_NAME = "contact_seam_mask"
DEFAULT_THREADS = 2


# ---------------------------------------------------------------------------
# Pure-Python utilities (importable without bpy for unit tests)
# ---------------------------------------------------------------------------
def sha256_file(path: Path) -> str:
    """Compute hex SHA-256 digest of a file."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def find_blender_binary(explicit: str | None = None) -> Path:
    """Locate a Blender executable without hardcoded workspace paths."""
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env_bin = os.environ.get("BLENDER_BIN")
    if env_bin:
        candidates.append(Path(env_bin))
    which = shutil.which("blender")
    if which:
        candidates.append(Path(which))
    if sys.platform == "win32":
        prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        hits = sorted(
            glob.glob(os.path.join(prog_files, "Blender Foundation", "Blender *", "blender.exe")),
            reverse=True,
        )
        candidates.extend(Path(h) for h in hits)
    elif sys.platform == "darwin":
        candidates.append(Path("/Applications/Blender.app/Contents/MacOS/Blender"))
    else:
        candidates.extend([Path("/usr/bin/blender"), Path("/usr/local/bin/blender")])

    for cand in candidates:
        if cand.is_file():
            return cand
    raise FileNotFoundError(
        "Could not locate Blender executable. Pass --blender <path> or set BLENDER_BIN."
    )


def validate_io_paths(blend_in: Path, blend_out: Path | None) -> None:
    """Validate that input .blend exists and output path never overwrites input in place."""
    if not blend_in.is_file():
        raise FileNotFoundError(f"Input .blend not found: {blend_in}")
    if blend_out is not None:
        if blend_in.resolve() == blend_out.resolve():
            raise ValueError(
                f"Refusing to overwrite source .blend in place: {blend_in.resolve()}"
            )


def _resolve_asset_path(raw_path: str, spec_dir: Path) -> Path:
    p = Path(raw_path)
    if p.is_absolute():
        return p
    rel_spec = (spec_dir / p).resolve()
    if rel_spec.exists():
        return rel_spec
    return p.resolve()


def load_asset_specs(spec_path: Path) -> list[dict[str, Any]]:
    """Load and validate asset specification JSON (.blend / .glb / .gltf)."""
    if not spec_path.is_file():
        raise FileNotFoundError(f"Assets spec JSON not found: {spec_path}")
    raw = json.loads(spec_path.read_text(encoding="utf-8"))
    items = raw["assets"] if isinstance(raw, dict) and "assets" in raw else raw
    if not isinstance(items, list) or not items:
        raise ValueError("Assets spec must be a non-empty JSON list or {'assets': [...]}.")

    spec_dir = spec_path.resolve().parent
    normalized: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for idx, entry in enumerate(items):
        if not isinstance(entry, dict) or "path" not in entry:
            raise ValueError(f"Asset entry #{idx} must be an object with a 'path' field.")
        asset_path = _resolve_asset_path(str(entry["path"]), spec_dir)
        ext = asset_path.suffix.lower()
        if ext not in (".blend", ".glb", ".gltf"):
            raise ValueError(f"Unsupported asset format '{ext}' for {asset_path}; use .blend/.glb/.gltf.")
        if not asset_path.is_file():
            raise FileNotFoundError(f"Asset file not found: {asset_path}")

        if "scale_range" in entry:
            sr = entry["scale_range"]
            if not isinstance(sr, (list, tuple)) or len(sr) != 2:
                raise ValueError(f"Asset entry #{idx} scale_range must be [min, max].")
            scale_min, scale_max = float(sr[0]), float(sr[1])
        else:
            scale_min = float(entry.get("scale_min", 1.0))
            scale_max = float(entry.get("scale_max", scale_min))
        if scale_min <= 0.0 or scale_max < scale_min:
            raise ValueError(f"Asset entry #{idx} has invalid scale range [{scale_min}, {scale_max}].")

        weight = float(entry.get("cluster_weight", entry.get("weight", 1.0)))
        if weight <= 0.0:
            raise ValueError(f"Asset entry #{idx} weight must be > 0, got {weight}.")

        base_name = str(entry.get("name") or entry.get("object") or asset_path.stem)
        name = base_name
        suffix = 1
        while name in seen_names:
            name = f"{base_name}_{suffix}"
            suffix += 1
        seen_names.add(name)

        shape = str(entry.get("collision_shape", "CONVEX_HULL")).upper()
        if shape not in ("CONVEX_HULL", "MESH", "BOX", "SPHERE"):
            raise ValueError(f"Asset entry #{idx} unsupported collision_shape: {shape}")

        normalized.append(
            {
                "name": name,
                "path": str(asset_path),
                "ext": ext,
                "object": entry.get("object") or entry.get("blend_object"),
                "scale_range": (scale_min, scale_max),
                "weight": weight,
                "density_kg_m3": float(entry.get("density_kg_m3", 2200.0)),
                "friction": float(entry.get("friction", 0.80)),
                "restitution": float(entry.get("restitution", 0.06)),
                "collision_shape": shape,
                "tags": list(entry.get("tags", [])),
            }
        )
    return normalized


def load_zone_specs(zones_path: Path) -> list[dict[str, Any]]:
    """Load and validate clustered drop zones JSON."""
    if not zones_path.is_file():
        raise FileNotFoundError(f"Zones spec JSON not found: {zones_path}")
    raw = json.loads(zones_path.read_text(encoding="utf-8"))
    items = raw["zones"] if isinstance(raw, dict) and "zones" in raw else raw
    if not isinstance(items, list) or not items:
        raise ValueError("Zones spec must be a non-empty JSON list or {'zones': [...]}.")

    normalized: list[dict[str, Any]] = []
    for idx, entry in enumerate(items):
        if not isinstance(entry, dict):
            raise ValueError(f"Zone entry #{idx} must be a JSON object.")
        ztype = str(entry.get("type", "")).lower()
        if not ztype:
            ztype = "seam" if ("start" in entry and "end" in entry) else "point"
        if ztype not in ("point", "seam"):
            raise ValueError(f"Zone #{idx} unsupported type '{ztype}'; use 'point' or 'seam'.")

        count = int(entry.get("count", 1))
        if count <= 0:
            raise ValueError(f"Zone #{idx} count must be > 0, got {count}.")

        drop_range = entry.get("drop_height_range", DEFAULT_DROP_HEIGHT_RANGE)
        if not isinstance(drop_range, (list, tuple)) or len(drop_range) != 2:
            raise ValueError(f"Zone #{idx} drop_height_range must be [min, max].")
        dh_min, dh_max = float(drop_range[0]), float(drop_range[1])
        if dh_min < 0.005 or dh_max < dh_min:
            raise ValueError(f"Zone #{idx} invalid drop_height_range [{dh_min}, {dh_max}].")

        z_out: dict[str, Any] = {
            "name": str(entry.get("name", f"zone_{idx}")),
            "type": ztype,
            "count": count,
            "clusters": int(entry.get("clusters", max(1, round(count / 4.0)))),
            "cluster_spread": float(entry.get("cluster_spread", 0.28)),
            "radial_power": float(entry.get("radial_power", 1.8)),
            "drop_height_range": (dh_min, dh_max),
            "rotation_mode": str(entry.get("rotation_mode", "random_3d")).lower(),
            "euler_deg": entry.get("euler_deg"),
            "assets": entry.get("assets"),
            "min_spacing_m": entry.get("min_spacing_m"),
            "allow_off_floor": bool(entry.get("allow_off_floor", False)),
            "size_grade": float(entry.get("size_grade", 0.35)),
        }
        if z_out["clusters"] < 1:
            raise ValueError(f"Zone #{idx} clusters must be >= 1.")
        if z_out["radial_power"] < 0.25:
            raise ValueError(f"Zone #{idx} radial_power must be >= 0.25.")

        if ztype == "point":
            center = entry.get("center")
            if not isinstance(center, (list, tuple)) or len(center) < 2:
                raise ValueError(f"Point zone #{idx} requires 'center': [x, y] or [x, y, z].")
            z_out["center"] = (float(center[0]), float(center[1]))
            if len(center) >= 3:
                z_out["center_z"] = float(center[2])
            radius = float(entry.get("radius", 0.6))
            if radius < 0.0:
                raise ValueError(f"Point zone #{idx} radius must be >= 0.")
            z_out["radius"] = radius
        else:
            start = entry.get("start")
            end = entry.get("end")
            if (
                not isinstance(start, (list, tuple))
                or len(start) < 2
                or not isinstance(end, (list, tuple))
                or len(end) < 2
            ):
                raise ValueError(f"Seam zone #{idx} requires 'start' and 'end' [x, y] coordinates.")
            z_out["start"] = (float(start[0]), float(start[1]))
            z_out["end"] = (float(end[0]), float(end[1]))
            width = float(entry.get("width", 0.45))
            if width < 0.0:
                raise ValueError(f"Seam zone #{idx} width must be >= 0.")
            z_out["width"] = width
            normal = entry.get("normal")
            if normal is not None:
                if not isinstance(normal, (list, tuple)) or len(normal) < 2:
                    raise ValueError(f"Seam zone #{idx} normal must be [nx, ny].")
                nx, ny = float(normal[0]), float(normal[1])
                nlen = math.hypot(nx, ny)
                if nlen < 1e-8:
                    raise ValueError(f"Seam zone #{idx} normal has zero length.")
                z_out["normal"] = (nx / nlen, ny / nlen)
            else:
                z_out["normal"] = None

        normalized.append(z_out)
    return normalized


def sample_zone_candidates(
    zone: dict[str, Any], rng: random.Random, num_samples: int
) -> list[dict[str, float]]:
    """Generate non-uniform, sub-clustered XY candidates for a point or seam zone.

    Avoids uniform confetti rings by combining:
      - K sub-cluster pockets with non-uniform Dirichlet-like weights
      - Power-law radial concentration (`u ** radial_power`) near seams/corners
      - Tight Gaussian pocket jitter (`cluster_spread`)
    """
    k = max(1, min(int(zone["clusters"]), max(1, zone["count"])))
    spread = max(0.01, float(zone["cluster_spread"]))
    rpow = float(zone["radial_power"])

    # Non-uniform pocket weights (exponential draw => uneven natural cluster sizes)
    raw_w = [max(0.15, -math.log(max(1e-6, 1.0 - rng.random()))) for _ in range(k)]
    w_sum = sum(raw_w)
    cum_w: list[float] = []
    acc = 0.0
    for w in raw_w:
        acc += w / w_sum
        cum_w.append(acc)

    def pick_cluster() -> int:
        u = rng.random()
        for idx, cw in enumerate(cum_w):
            if u <= cw:
                return idx
        return k - 1

    samples: list[dict[str, float]] = []
    if zone["type"] == "point":
        cx, cy = zone["center"]
        radius = float(zone["radius"])
        if radius <= 1e-6:
            return [{"x": cx, "y": cy, "radial_norm": 0.0, "cluster_id": 0} for _ in range(num_samples)]

        # Place sub-cluster centers closer to zone anchor with power-law radial decay
        centers: list[tuple[float, float]] = []
        for idx in range(k):
            if idx == 0 and k == 1:
                centers.append((cx, cy))
            else:
                ang = rng.uniform(0.0, 2.0 * math.pi)
                cr = radius * 0.55 * (rng.random() ** max(1.0, rpow * 0.8))
                centers.append((cx + cr * math.cos(ang), cy + cr * math.sin(ang)))

        for _ in range(num_samples):
            cid = pick_cluster()
            px, py = centers[cid]
            ang = rng.uniform(0.0, 2.0 * math.pi)
            local_r = radius * spread * (rng.random() ** rpow) * (0.5 + abs(rng.gauss(0.0, 0.85)))
            x = px + local_r * math.cos(ang)
            y = py + local_r * math.sin(ang)
            # Soft clamp to zone radius so clusters stay anchored near target pocket
            dist = math.hypot(x - cx, y - cy)
            if dist > radius:
                scale_back = radius / dist
                x = cx + (x - cx) * scale_back
                y = cy + (y - cy) * scale_back
                dist = radius
            samples.append(
                {
                    "x": x,
                    "y": y,
                    "radial_norm": min(1.0, dist / max(1e-6, radius)),
                    "cluster_id": float(cid),
                }
            )
    else:
        sx, sy = zone["start"]
        ex, ey = zone["end"]
        dx, dy = ex - sx, ey - sy
        seg_len = math.hypot(dx, dy)
        width = float(zone["width"])
        if seg_len < 1e-8:
            tx, ty = 1.0, 0.0
        else:
            tx, ty = dx / seg_len, dy / seg_len
        if zone["normal"] is not None:
            nx, ny = zone["normal"]
            one_sided = True
        else:
            nx, ny = -ty, tx
            one_sided = False

        # Non-uniform sub-cluster centers along seam parameter t in [0.06, 0.94]
        t_centers = [rng.uniform(0.06, 0.94) for _ in range(k)]
        t_sigma = max(0.03, spread * 0.45 / max(1.0, math.sqrt(k)))

        for _ in range(num_samples):
            cid = pick_cluster()
            t = min(1.0, max(0.0, rng.gauss(t_centers[cid], t_sigma)))
            lateral_mag = width * (rng.random() ** rpow)
            sign = 1.0 if one_sided else (1.0 if rng.random() < 0.5 else -1.0)
            lat = sign * lateral_mag
            x = sx + dx * t + nx * lat
            y = sy + dy * t + ny * lat
            samples.append(
                {
                    "x": x,
                    "y": y,
                    "radial_norm": min(1.0, lateral_mag / max(1e-6, width)) if width > 1e-6 else 0.0,
                    "cluster_id": float(cid),
                }
            )
    return samples


def sample_rotation_euler(
    rotation_mode: str, zone: dict[str, Any], rng: random.Random
) -> tuple[float, float, float]:
    """Sample a 3D XYZ Euler rotation in radians."""
    euler_deg = zone.get("euler_deg")
    if euler_deg is not None:
        if len(euler_deg) != 3:
            raise ValueError("zone.euler_deg must have 3 elements [rx, ry, rz].")
        return tuple(math.radians(float(a)) for a in euler_deg)  # type: ignore[return-value]

    if rotation_mode == "tilted":
        # Guarantees significant tilt away from flat so gravity visibly rotates the body
        rx = math.radians(rng.uniform(25.0, 62.0) * (1.0 if rng.random() < 0.5 else -1.0))
        ry = math.radians(rng.uniform(20.0, 55.0) * (1.0 if rng.random() < 0.5 else -1.0))
        rz = math.radians(rng.uniform(0.0, 360.0))
        return (rx, ry, rz)

    # Uniform random rotation on SO(3) via Shoemake quaternion method -> XYZ Euler
    u1, u2, u3 = rng.random(), rng.random(), rng.random()
    s1 = math.sqrt(1.0 - u1)
    s2 = math.sqrt(u1)
    qx = s1 * math.sin(2.0 * math.pi * u2)
    qy = s1 * math.cos(2.0 * math.pi * u2)
    qz = s2 * math.sin(2.0 * math.pi * u3)
    qw = s2 * math.cos(2.0 * math.pi * u3)
    # Quaternion (w, x, y, z) -> XYZ Euler
    sinr_cosp = 2.0 * (qw * qx + qy * qz)
    cosr_cosp = 1.0 - 2.0 * (qx * qx + qy * qy)
    rx = math.atan2(sinr_cosp, cosr_cosp)
    sinp = max(-1.0, min(1.0, 2.0 * (qw * qy - qz * qx)))
    ry = math.asin(sinp)
    siny_cosp = 2.0 * (qw * qz + qx * qy)
    cosy_cosp = 1.0 - 2.0 * (qy * qy + qz * qz)
    rz = math.atan2(siny_cosp, cosy_cosp)
    return (rx, ry, rz)


def choose_weighted_asset(
    assets: list[dict[str, Any]], rng: random.Random, allowed: list[str] | None = None
) -> dict[str, Any]:
    """Select an asset spec using cluster weights (optionally filtered by name/tag)."""
    pool = assets
    if allowed:
        allowed_set = set(allowed)
        filtered = [
            a for a in assets if a["name"] in allowed_set or any(t in allowed_set for t in a["tags"])
        ]
        if filtered:
            pool = filtered
    total = sum(a["weight"] for a in pool)
    pick = rng.uniform(0.0, total)
    acc = 0.0
    for a in pool:
        acc += a["weight"]
        if pick <= acc:
            return a
    return pool[-1]


def classify_contact_result(
    floor_gap_mm: float | None,
    fell_off_deck: bool,
    fell_through_floor: bool,
    collider_overlap_tris: int,
    inside_collider: bool,
    *,
    max_gap_mm: float = DEFAULT_MAX_GAP_MM,
    max_penetration_mm: float = DEFAULT_MAX_PENETRATION_MM,
    support_gap_mm: float | None = None,
    allow_stacking: bool = False,
) -> tuple[bool, list[str]]:
    """Evaluate strict contact audit criteria for a single settled debris piece."""
    flags: list[str] = []
    if fell_off_deck:
        flags.append("fell_off_deck")
    if fell_through_floor:
        flags.append("fell_through_floor")
    if collider_overlap_tris > 0:
        flags.append("collider_penetration")
    if inside_collider:
        flags.append("inside_collider")

    if floor_gap_mm is None:
        if "fell_off_deck" not in flags and "fell_through_floor" not in flags:
            flags.append("no_floor_below")
    else:
        if floor_gap_mm < -max_penetration_mm:
            flags.append("floor_penetration")
        elif floor_gap_mm > max_gap_mm:
            supported_by_stack = (
                allow_stacking
                and support_gap_mm is not None
                and -max_penetration_mm <= support_gap_mm <= max_gap_mm
            )
            if not supported_by_stack:
                flags.append("floating_gt_max_gap")

    return (len(flags) == 0, flags)


# ---------------------------------------------------------------------------
# Blender-side implementation (imported lazily when running inside Blender)
# ---------------------------------------------------------------------------
def _in_blender() -> bool:
    try:
        import bpy  # noqa: F401
        return True
    except ImportError:
        return False


def _resolve_scene_objects(names_spec: str, *, allow_empty: bool = False) -> list[Any]:
    import bpy

    if not names_spec or not names_spec.strip():
        if allow_empty:
            return []
        raise ValueError("Expected at least one object name, got empty string.")

    resolved: list[Any] = []
    seen: set[str] = set()
    for token in [t.strip() for t in names_spec.split(",") if t.strip()]:
        if token.lower().startswith("collection:"):
            col_name = token.split(":", 1)[1].strip()
            col = bpy.data.collections.get(col_name)
            if col is None:
                raise ValueError(f"Collection not found in scene: '{col_name}'")
            for obj in col.all_objects:
                if obj.type == "MESH" and obj.name not in seen:
                    seen.add(obj.name)
                    resolved.append(obj)
        else:
            obj = bpy.data.objects.get(token)
            if obj is None:
                raise ValueError(f"Object not found in scene: '{token}'")
            if obj.type != "MESH":
                raise ValueError(f"Object '{token}' has type '{obj.type}', expected 'MESH'.")
            if obj.name not in seen:
                seen.add(obj.name)
                resolved.append(obj)

    if not resolved and not allow_empty:
        raise ValueError(f"No MESH objects resolved from '{names_spec}'.")
    return resolved


def _eval_world_bmesh(obj: Any, depsgraph: Any) -> Any:
    import bmesh

    ev = obj.evaluated_get(depsgraph)
    mesh = ev.to_mesh()
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.transform(ev.matrix_world)
        bmesh.ops.triangulate(bm, faces=bm.faces)
        bm.verts.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        return bm
    finally:
        ev.to_mesh_clear()


def _bmesh_aabb(bm: Any) -> tuple[Any, Any]:
    from mathutils import Vector

    if not bm.verts:
        z = Vector((0.0, 0.0, 0.0))
        return z, z
    xs = [v.co.x for v in bm.verts]
    ys = [v.co.y for v in bm.verts]
    zs = [v.co.z for v in bm.verts]
    return Vector((min(xs), min(ys), min(zs))), Vector((max(xs), max(ys), max(zs)))


def _build_world_bvh_for_objects(objs: list[Any], depsgraph: Any) -> tuple[Any, Any, Any, int]:
    import bmesh
    from mathutils.bvhtree import BVHTree

    merged = bmesh.new()
    try:
        for obj in objs:
            ev = obj.evaluated_get(depsgraph)
            mesh = ev.to_mesh()
            try:
                sub = bmesh.new()
                sub.from_mesh(mesh)
                sub.transform(ev.matrix_world)
                bmesh.ops.triangulate(sub, faces=sub.faces)
                tmp_mesh = None
                # Append triangles cleanly into merged bmesh
                vert_map = [merged.verts.new(v.co) for v in sub.verts]
                for f in sub.faces:
                    try:
                        merged.faces.new([vert_map[v.index] for v in f.verts])
                    except ValueError:
                        pass
                sub.free()
                del tmp_mesh
            finally:
                ev.to_mesh_clear()
        merged.verts.ensure_lookup_table()
        merged.faces.ensure_lookup_table()
        merged.normal_update()
        bmin, bmax = _bmesh_aabb(merged)
        tri_count = len(merged.faces)
        bvh = BVHTree.FromBMesh(merged)
        return bvh, bmin, bmax, tri_count
    finally:
        merged.free()


def _build_piece_world_bvh(
    local_verts: list[Any], local_tris: list[tuple[int, int, int]], matrix_world: Any
) -> Any:
    from mathutils.bvhtree import BVHTree

    wverts = [matrix_world @ v for v in local_verts]
    return BVHTree.FromPolygons(wverts, local_tris, all_triangles=True)


def _is_point_inside_bvh(bvh: Any, point: Any, bmin: Any, bmax: Any) -> bool:
    """Robust 3-ray parity test for point containment inside a closed collider BVH."""
    from mathutils import Vector

    if (
        point.x < bmin.x
        or point.x > bmax.x
        or point.y < bmin.y
        or point.y > bmax.y
        or point.z < bmin.z
        or point.z > bmax.z
    ):
        return False

    # Three non-axis-aligned unit directions to eliminate edge-grazing artifacts
    dirs = (
        Vector((0.89442719, 0.35777088, 0.26832816)),
        Vector((-0.42426407, 0.84852814, 0.31622777)),
        Vector((0.28734789, -0.43102183, 0.85595655)),
    )
    inside_votes = 0
    eps = 1e-4
    for d in dirs:
        d_norm = d.normalized()
        hits = 0
        origin = point.copy()
        for _ in range(32):
            loc, _nrm, _idx, _dist = bvh.ray_cast(origin, d_norm, 1e4)
            if loc is None:
                break
            hits += 1
            origin = loc + d_norm * eps
        if hits % 2 == 1:
            inside_votes += 1
    return inside_votes >= 2


def _compute_mesh_com_and_volume(mesh: Any) -> tuple[Any, float]:
    """Compute signed tetrahedral volume and center of mass; fallback to area centroid."""
    import bmesh
    from mathutils import Vector

    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bmesh.ops.triangulate(bm, faces=bm.faces)
        vol_sum = 0.0
        com_vol = Vector((0.0, 0.0, 0.0))
        area_sum = 0.0
        com_area = Vector((0.0, 0.0, 0.0))
        for f in bm.faces:
            if len(f.verts) != 3:
                continue
            v0, v1, v2 = f.verts[0].co, f.verts[1].co, f.verts[2].co
            v_tet = v0.dot(v1.cross(v2)) / 6.0
            vol_sum += v_tet
            com_vol += (v0 + v1 + v2) * (v_tet / 4.0)
            a = f.calc_area()
            area_sum += a
            com_area += f.calc_center_median() * a

        if abs(vol_sum) > 1e-9:
            return com_vol / vol_sum, abs(vol_sum)
        if area_sum > 1e-9:
            bmin, bmax = _bmesh_aabb(bm)
            size = bmax - bmin
            return com_area / area_sum, max(1e-6, size.x * size.y * size.z)
        bmin, bmax = _bmesh_aabb(bm)
        size = bmax - bmin
        return (bmin + bmax) * 0.5, max(1e-6, size.x * size.y * size.z)
    finally:
        bm.free()


def _extract_prototype_mesh(
    asset_name: str, source_objs: list[Any], depsgraph: Any
) -> tuple[Any, dict[str, Any]]:
    """Bake transforms, merge multi-part mesh hierarchy into one COM-centered Mesh datablock."""
    import bmesh
    import bpy
    from mathutils import Vector

    mesh_objs = [o for o in source_objs if o.type == "MESH" and o.data and len(o.data.vertices) > 0]
    if not mesh_objs:
        raise ValueError(f"Asset '{asset_name}' contained no non-empty MESH objects.")

    # Duplicate mesh objects cleanly so we can bake transforms and join while preserving materials
    tmp_col = bpy.data.collections.new(f"_ContactDress_ProtoTmp_{asset_name}")
    bpy.context.scene.collection.children.link(tmp_col)
    clones: list[Any] = []
    try:
        for obj in mesh_objs:
            ev = obj.evaluated_get(depsgraph)
            baked = bpy.data.meshes.new_from_object(ev)
            baked.transform(obj.matrix_world)
            clone = bpy.data.objects.new(f"_tmp_{asset_name}_{len(clones)}", baked)
            tmp_col.objects.link(clone)
            clones.append(clone)

        if len(clones) == 1:
            proto_mesh = clones[0].data.copy()
        else:
            with bpy.context.temp_override(
                active_object=clones[0],
                object=clones[0],
                selected_objects=clones,
                selected_editable_objects=clones,
            ):
                bpy.ops.object.join()
            proto_mesh = clones[0].data.copy()

        proto_mesh.name = f"ContactProto_{asset_name}"
        com, base_vol = _compute_mesh_com_and_volume(proto_mesh)
        if com.length > 1e-8:
            for v in proto_mesh.vertices:
                v.co -= com
            proto_mesh.update()

        bm = bmesh.new()
        try:
            bm.from_mesh(proto_mesh)
            bmesh.ops.triangulate(bm, faces=bm.faces)
            bm.verts.ensure_lookup_table()
            local_verts = [v.co.copy() for v in bm.verts]
            local_tris = [
                (f.verts[0].index, f.verts[1].index, f.verts[2].index)
                for f in bm.faces
                if len(f.verts) == 3
            ]
            bmin, bmax = _bmesh_aabb(bm)
            base_radius = max((v.length for v in local_verts), default=0.05)
        finally:
            bm.free()

        meta = {
            "mesh": proto_mesh,
            "base_volume_m3": base_vol,
            "base_radius_m": base_radius,
            "local_verts": local_verts,
            "local_tris": local_tris,
            "local_bmin": bmin,
            "local_bmax": bmax,
            "size": bmax - bmin,
        }
        return proto_mesh, meta
    finally:
        for c in list(tmp_col.objects):
            m = c.data
            bpy.data.objects.remove(c, do_unlink=True)
            if m and m.users == 0:
                bpy.data.meshes.remove(m)
        bpy.data.collections.remove(tmp_col)


def _load_asset_prototypes(asset_specs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Load all .blend/.glb/.gltf assets into COM-normalized reusable prototype meshes."""
    import bpy

    prototypes: dict[str, dict[str, Any]] = {}
    scene = bpy.context.scene

    for spec in asset_specs:
        name = spec["name"]
        path = Path(spec["path"])
        ext = spec["ext"]
        target_obj = spec.get("object")

        before_objs = set(bpy.data.objects)
        before_cols = set(bpy.data.collections)
        imported_objs: list[Any] = []
        proto_mesh = None
        tmp_col = bpy.data.collections.new(f"_ContactDress_Imp_{name}")
        scene.collection.children.link(tmp_col)

        try:
            if ext == ".blend":
                with bpy.data.libraries.load(str(path), link=False) as (data_from, data_to):
                    if target_obj:
                        if target_obj not in data_from.objects:
                            raise ValueError(
                                f"Object '{target_obj}' not found in asset .blend '{path}'. "
                                f"Available: {list(data_from.objects)}"
                            )
                        data_to.objects = [target_obj]
                    else:
                        data_to.objects = list(data_from.objects)
                for obj in data_to.objects:
                    if obj is not None:
                        tmp_col.objects.link(obj)
                        imported_objs.append(obj)
            else:
                # Import GLB/GLTF into our temporary collection
                layer_col = _find_layer_collection(bpy.context.view_layer.layer_collection, tmp_col)
                prev_active_lc = bpy.context.view_layer.active_layer_collection
                if layer_col is not None:
                    bpy.context.view_layer.active_layer_collection = layer_col
                try:
                    bpy.ops.import_scene.gltf(filepath=str(path))
                finally:
                    bpy.context.view_layer.active_layer_collection = prev_active_lc
                imported_objs = [o for o in bpy.data.objects if o not in before_objs]
                if target_obj:
                    matched = [o for o in imported_objs if o.name == target_obj or o.name.startswith(target_obj + ".")]
                    if not matched:
                        raise ValueError(
                            f"Object '{target_obj}' not found in GLTF '{path}'."
                        )
                    imported_objs = matched

            bpy.context.view_layer.update()
            deps = bpy.context.evaluated_depsgraph_get()
            proto_mesh, proto_meta = _extract_prototype_mesh(name, imported_objs, deps)
            proto_meta["spec"] = spec
            prototypes[name] = proto_meta
        finally:
            # Remove all temporary imported objects & helper collections (keep proto_mesh + its materials)
            for obj in list(bpy.data.objects):
                if obj not in before_objs:
                    mesh_ref = obj.data if obj.type == "MESH" else None
                    bpy.data.objects.remove(obj, do_unlink=True)
                    if mesh_ref is not None and mesh_ref.users == 0 and mesh_ref != proto_mesh:
                        bpy.data.meshes.remove(mesh_ref)
            for col in list(bpy.data.collections):
                if col not in before_cols and col != tmp_col:
                    bpy.data.collections.remove(col)
            if tmp_col.name in bpy.data.collections:
                bpy.data.collections.remove(tmp_col)

    return prototypes


def _find_layer_collection(root_lc: Any, target_col: Any) -> Any:
    if root_lc.collection == target_col:
        return root_lc
    for child in root_lc.children:
        found = _find_layer_collection(child, target_col)
        if found is not None:
            return found
    return None


def _get_or_create_collection(scene: Any, name: str) -> Any:
    import bpy

    col = bpy.data.collections.get(name)
    if col is None:
        col = bpy.data.collections.new(name)
    if name not in scene.collection.children:
        # Link at scene root unless already nested somewhere under scene.collection
        if not _collection_is_in_tree(scene.collection, col):
            scene.collection.children.link(col)
    return col


def _collection_is_in_tree(parent: Any, target: Any) -> bool:
    for ch in parent.children:
        if ch == target or _collection_is_in_tree(ch, target):
            return True
    return False


def _spawn_clustered_debris(
    scene: Any,
    floor_objs: list[Any],
    collider_objs: list[Any],
    prototypes: dict[str, dict[str, Any]],
    asset_specs: list[dict[str, Any]],
    zones: list[dict[str, Any]],
    *,
    seed: int,
    collection_name: str,
    spawn_clearance_m: float = DEFAULT_SPAWN_CLEARANCE_M,
    allow_stacking: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Spawn clustered 3D debris above floor/seams with strict obstacle clearance checks."""
    import bpy
    from mathutils import Euler, Matrix, Vector

    rng = random.Random(seed)
    bpy.context.view_layer.update()
    deps = bpy.context.evaluated_depsgraph_get()

    floor_bvh, floor_bmin, floor_bmax, _ = _build_world_bvh_for_objects(floor_objs, deps)
    collider_bvhs: list[tuple[str, Any, Any, Any]] = []
    for cobj in collider_objs:
        cbvh, cbmin, cbmax, ctris = _build_world_bvh_for_objects([cobj], deps)
        if ctris > 0:
            collider_bvhs.append((cobj.name, cbvh, cbmin, cbmax))

    debris_col = _get_or_create_collection(scene, collection_name)
    spawn_records: list[dict[str, Any]] = []
    skipped_records: list[dict[str, Any]] = []
    placed_spheres: list[tuple[Vector, float]] = []  # (world_center, radius)

    ray_start_z = floor_bmax.z + 5.0
    ray_max_dist = (floor_bmax.z - floor_bmin.z) + 15.0
    global_idx = 0

    for zone in zones:
        target_count = int(zone["count"])
        candidates = sample_zone_candidates(zone, rng, max(target_count * 12, 32))
        cand_cursor = 0
        dh_min, dh_max = zone["drop_height_range"]
        placed_in_zone = 0

        for piece_idx in range(target_count):
            asset_spec = choose_weighted_asset(asset_specs, rng, zone.get("assets"))
            proto = prototypes[asset_spec["name"]]
            smin, smax = asset_spec["scale_range"]
            rot_euler = sample_rotation_euler(zone["rotation_mode"], zone, rng)
            rot_mat = Euler(rot_euler, "XYZ").to_matrix().to_4x4()

            placed = False
            last_reason = "no_candidate"
            max_tries = 48
            for attempt in range(max_tries):
                if cand_cursor >= len(candidates):
                    candidates.extend(sample_zone_candidates(zone, rng, max(target_count * 6, 16)))
                cand = candidates[cand_cursor]
                cand_cursor += 1
                cx, cy = cand["x"], cand["y"]
                # On late retries in a one-sided seam zone, gently ease outward along seam normal
                if attempt >= 16 and zone["type"] == "seam" and zone["normal"] is not None:
                    nudge = (attempt - 15) * 0.015
                    cx += zone["normal"][0] * nudge
                    cy += zone["normal"][1] * nudge

                # Subtle natural size grading: slightly larger chunks closer to core/seam
                r_norm = cand["radial_norm"]
                grade = float(zone["size_grade"])
                u_scale = rng.random()
                if grade > 0.0 and smax > smin:
                    u_biased = max(0.0, min(1.0, u_scale * (1.0 - grade * 0.5) + (1.0 - r_norm) * grade * 0.5))
                    scale = smin + (smax - smin) * u_biased
                else:
                    scale = smin + (smax - smin) * u_scale

                scale_mat = Matrix.Diagonal((scale, scale, scale, 1.0))
                rs_mat = rot_mat @ scale_mat
                rot_verts = [rs_mat @ v for v in proto["local_verts"]]
                min_local_z = min(v.z for v in rot_verts)
                piece_radius = proto["base_radius_m"] * scale

                # Raycast floor at (x, y) and across rotated footprint so sloped floors get exact clearance
                origin = Vector((cx, cy, ray_start_z))
                hit_loc, _hit_nrm, _hit_idx, _hit_dist = floor_bvh.ray_cast(
                    origin, Vector((0.0, 0.0, -1.0)), ray_max_dist
                )
                if hit_loc is None:
                    if zone["allow_off_floor"]:
                        required_center_z = float(zone.get("center_z", floor_bmax.z)) - min_local_z
                    else:
                        last_reason = "outside_floor"
                        continue
                else:
                    required_center_z = hit_loc.z - min_local_z
                    # Sample up to 16 evenly spaced rotated vertices to guarantee clearance on steep slopes
                    step = max(1, len(rot_verts) // 16)
                    for rv in rot_verts[::step]:
                        v_orig = Vector((cx + rv.x, cy + rv.y, ray_start_z))
                        v_hit, _vn, _vi, _vd = floor_bvh.ray_cast(
                            v_orig, Vector((0.0, 0.0, -1.0)), ray_max_dist
                        )
                        if v_hit is not None:
                            req = v_hit.z - rv.z
                            if req > required_center_z:
                                required_center_z = req

                drop_h = rng.uniform(dh_min, dh_max)
                center = Vector((cx, cy, required_center_z + drop_h))

                # Check horizontal overlap against already-placed debris
                min_sep_override = zone.get("min_spacing_m")
                debris_conflict = False
                for p_center, p_rad in placed_spheres:
                    req_dist = (
                        float(min_sep_override)
                        if min_sep_override is not None
                        else (piece_radius + p_rad + spawn_clearance_m)
                    )
                    horiz_dist = math.hypot(center.x - p_center.x, center.y - p_center.y)
                    if horiz_dist < req_dist:
                        if allow_stacking:
                            # Lift vertically above already-placed neighbor so pieces stack cleanly
                            needed_z = p_center.z + p_rad + piece_radius + spawn_clearance_m
                            if center.z < needed_z:
                                center.z = needed_z
                        else:
                            debris_conflict = True
                            break
                if debris_conflict:
                    last_reason = "debris_overlap"
                    continue

                mw = Matrix.Translation(center) @ rs_mat

                # Strict clearance check against passive obstacles (BVH overlap + proximity + containment)
                piece_bvh = _build_piece_world_bvh(proto["local_verts"], proto["local_tris"], mw)
                collider_conflict = False
                for _cname, cbvh, cbmin, cbmax in collider_bvhs:
                    if piece_bvh.overlap(cbvh):
                        collider_conflict = True
                        break
                    if _is_point_inside_bvh(cbvh, center, cbmin, cbmax):
                        collider_conflict = True
                        break
                    # Check clearance from piece vertices to collider surface
                    for v in proto["local_verts"]:
                        wp = mw @ v
                        near_loc, _near_nrm, _near_idx, near_dist = cbvh.find_nearest(
                            wp, spawn_clearance_m
                        )
                        if near_loc is not None and near_dist < spawn_clearance_m:
                            collider_conflict = True
                            break
                    if collider_conflict:
                        break

                if collider_conflict:
                    last_reason = "collider_clearance"
                    continue

                # Also verify candidate does not start clipped into sloped floor
                if piece_bvh.overlap(floor_bvh):
                    last_reason = "floor_clearance"
                    continue

                # Spawn object cleanly
                obj_name = f"Debris_{zone['name']}_{global_idx:03d}"
                global_idx += 1
                obj = bpy.data.objects.new(obj_name, proto["mesh"])
                debris_col.objects.link(obj)
                obj.location = center
                obj.rotation_mode = "XYZ"
                obj.rotation_euler = Euler(rot_euler, "XYZ")
                obj.scale = (scale, scale, scale)

                placed_spheres.append((center.copy(), piece_radius))
                spawn_records.append(
                    {
                        "object": obj,
                        "name": obj.name,
                        "zone": zone["name"],
                        "asset": asset_spec["name"],
                        "scale": scale,
                        "drop_height_m": drop_h,
                        "init_location": [round(c, 6) for c in center],
                        "init_euler_deg": [round(math.degrees(a), 3) for a in rot_euler],
                        "proto": proto,
                        "spec": asset_spec,
                    }
                )
                placed = True
                placed_in_zone += 1
                break

            if not placed:
                skipped_records.append(
                    {
                        "zone": zone["name"],
                        "piece_index": piece_idx,
                        "asset": asset_spec["name"],
                        "reason": last_reason,
                    }
                )

    bpy.context.view_layer.update()
    return spawn_records, skipped_records


def _add_temp_rigidbody(
    obj: Any,
    rb_col: Any,
    *,
    rb_type: str,
    shape: str,
    margin: float,
    friction: float,
    restitution: float,
    mass: float = 1.0,
) -> None:
    import bpy

    if obj.name not in rb_col.objects:
        rb_col.objects.link(obj)
    with bpy.context.temp_override(object=obj, active_object=obj, selected_objects=[obj]):
        if obj.rigid_body is None:
            bpy.ops.rigidbody.object_add(type=rb_type)
    rb = obj.rigid_body
    rb.type = rb_type
    rb.collision_shape = shape
    if shape == "MESH":
        rb.mesh_source = "FINAL"
    rb.use_margin = True
    rb.collision_margin = margin
    rb.friction = friction
    rb.restitution = restitution
    if rb_type == "ACTIVE":
        rb.mass = max(0.15, min(80.0, mass))
        rb.linear_damping = 0.15
        rb.angular_damping = 0.25
        rb.use_deactivation = True
        rb.use_start_deactivated = False
        rb.deactivate_linear_velocity = 0.05
        rb.deactivate_angular_velocity = 0.08


def _remove_rigidbody_from_object(obj: Any) -> None:
    import bpy

    if obj.rigid_body is None:
        return
    with bpy.context.temp_override(object=obj, active_object=obj, selected_objects=[obj]):
        bpy.ops.rigidbody.object_remove()


def _run_bullet_simulation(
    scene: Any,
    floor_objs: list[Any],
    collider_objs: list[Any],
    spawn_records: list[dict[str, Any]],
    *,
    frames: int,
    substeps: int,
    solver_iterations: int,
    gravity: float,
    collider_shape: str = "MESH",
    collision_margin_m: float = DEFAULT_COLLISION_MARGIN_M,
) -> dict[str, dict[str, Any]]:
    """Run temporary Bullet Rigid Body simulation, bake final world matrices, clean up completely."""
    import bpy

    if not spawn_records:
        return {}

    # Preserve scene state
    orig_frame_start = scene.frame_start
    orig_frame_end = scene.frame_end
    orig_frame_current = scene.frame_current
    orig_gravity = tuple(scene.gravity)
    had_rbw = scene.rigidbody_world is not None
    orig_rbw_state: dict[str, Any] = {}
    if had_rbw:
        rbw_old = scene.rigidbody_world
        orig_rbw_state = {
            "collection": rbw_old.collection,
            "substeps_per_frame": rbw_old.substeps_per_frame,
            "solver_iterations": rbw_old.solver_iterations,
            "use_split_impulse": rbw_old.use_split_impulse,
            "frame_start": rbw_old.point_cache.frame_start,
            "frame_end": rbw_old.point_cache.frame_end,
            "enabled": rbw_old.enabled,
        }

    # Track objects that didn't originally have rigid bodies so we leave zero residue
    passive_objs = list(dict.fromkeys(floor_objs + collider_objs))
    passive_had_rb = {o.name: (o.rigid_body is not None) for o in passive_objs}

    temp_rb_col = bpy.data.collections.new("_ContactDress_TempRBW")
    init_matrices: dict[str, Any] = {}
    prev_matrices: dict[str, Any] = {}
    final_matrices: dict[str, Any] = {}

    try:
        if not had_rbw:
            bpy.ops.rigidbody.world_add()
        rbw = scene.rigidbody_world
        rbw.enabled = True
        rbw.collection = temp_rb_col
        rbw.substeps_per_frame = int(substeps)
        rbw.solver_iterations = int(solver_iterations)
        rbw.use_split_impulse = True
        rbw.point_cache.frame_start = 1
        rbw.point_cache.frame_end = int(frames)
        scene.gravity = (0.0, 0.0, float(gravity))
        scene.frame_start = 1
        scene.frame_end = int(frames)

        # Register passive floor(s) & obstacle colliders
        for fobj in floor_objs:
            _add_temp_rigidbody(
                fobj,
                temp_rb_col,
                rb_type="PASSIVE",
                shape="MESH",
                margin=collision_margin_m,
                friction=0.85,
                restitution=0.05,
            )
        for cobj in collider_objs:
            if cobj in floor_objs:
                continue
            _add_temp_rigidbody(
                cobj,
                temp_rb_col,
                rb_type="PASSIVE",
                shape=collider_shape,
                margin=collision_margin_m,
                friction=0.80,
                restitution=0.06,
            )

        # Register active debris pieces
        for rec in spawn_records:
            obj = rec["object"]
            spec = rec["spec"]
            proto = rec["proto"]
            scale = rec["scale"]
            mass = proto["base_volume_m3"] * (scale ** 3) * spec["density_kg_m3"]
            _add_temp_rigidbody(
                obj,
                temp_rb_col,
                rb_type="ACTIVE",
                shape=spec["collision_shape"],
                margin=collision_margin_m,
                friction=spec["friction"],
                restitution=spec["restitution"],
                mass=mass,
            )

        scene.frame_set(1)
        try:
            bpy.ops.ptcache.free_bake_all()
        except Exception:
            pass
        bpy.context.view_layer.update()
        deps_init = bpy.context.evaluated_depsgraph_get()
        for rec in spawn_records:
            obj = rec["object"]
            init_matrices[obj.name] = obj.evaluated_get(deps_init).matrix_world.copy()

        # Step Bullet simulation deterministically frame-by-frame
        for f in range(1, int(frames) + 1):
            scene.frame_set(f)
            if f == max(1, int(frames) - 1):
                deps_prev = bpy.context.evaluated_depsgraph_get()
                for rec in spawn_records:
                    obj = rec["object"]
                    prev_matrices[obj.name] = obj.evaluated_get(deps_prev).matrix_world.copy()

        deps_final = bpy.context.evaluated_depsgraph_get()
        for rec in spawn_records:
            obj = rec["object"]
            final_matrices[obj.name] = obj.evaluated_get(deps_final).matrix_world.copy()
    finally:
        # Strip temporary rigid bodies completely so saved .blend is lightweight & deterministic
        for rec in spawn_records:
            _remove_rigidbody_from_object(rec["object"])
        for obj in passive_objs:
            if not passive_had_rb.get(obj.name, False):
                _remove_rigidbody_from_object(obj)

        if had_rbw and scene.rigidbody_world is not None:
            rbw = scene.rigidbody_world
            rbw.collection = orig_rbw_state["collection"]
            rbw.substeps_per_frame = orig_rbw_state["substeps_per_frame"]
            rbw.solver_iterations = orig_rbw_state["solver_iterations"]
            rbw.use_split_impulse = orig_rbw_state["use_split_impulse"]
            rbw.point_cache.frame_start = orig_rbw_state["frame_start"]
            rbw.point_cache.frame_end = orig_rbw_state["frame_end"]
            rbw.enabled = orig_rbw_state["enabled"]
        elif scene.rigidbody_world is not None:
            bpy.ops.rigidbody.world_remove()

        if temp_rb_col.name in bpy.data.collections:
            bpy.data.collections.remove(temp_rb_col)

        scene.frame_start = orig_frame_start
        scene.frame_end = orig_frame_end
        scene.frame_current = orig_frame_current
        scene.gravity = orig_gravity

    # Apply captured world matrices and compute physics telemetry
    telemetry: dict[str, dict[str, Any]] = {}
    for rec in spawn_records:
        obj = rec["object"]
        fmw = final_matrices[obj.name]
        imw = init_matrices[obj.name]
        pmw = prev_matrices.get(obj.name, fmw)
        obj.matrix_world = fmw

        delta_pos = (fmw.translation - imw.translation).length
        q_init = imw.to_quaternion().normalized()
        q_final = fmw.to_quaternion().normalized()
        q_prev = pmw.to_quaternion().normalized()
        q_final_init = -q_final if q_init.dot(q_final) < 0.0 else q_final
        q_final_prev = -q_final if q_prev.dot(q_final) < 0.0 else q_final
        rot_delta_deg = math.degrees(q_init.rotation_difference(q_final_init).angle)
        last_step_shift_mm = (fmw.translation - pmw.translation).length * 1000.0
        last_step_rot_deg = math.degrees(q_prev.rotation_difference(q_final_prev).angle)

        telemetry[obj.name] = {
            "zone": rec["zone"],
            "asset": rec["asset"],
            "scale": round(rec["scale"], 5),
            "drop_height_m": round(rec["drop_height_m"], 5),
            "init_location": rec["init_location"],
            "init_euler_deg": rec["init_euler_deg"],
            "final_location": [round(c, 6) for c in fmw.translation],
            "final_euler_deg": [round(math.degrees(a), 3) for a in fmw.to_euler("XYZ")],
            "translation_delta_m": round(delta_pos, 5),
            "rotation_delta_deg": round(rot_delta_deg, 3),
            "last_frame_shift_mm": round(last_step_shift_mm, 4),
            "last_frame_rot_deg": round(last_step_rot_deg, 4),
            "settled_at_rest": bool(last_step_shift_mm < 1.5 and last_step_rot_deg < 1.0),
        }

    bpy.context.view_layer.update()
    return telemetry


def _audit_and_prune_debris(
    floor_objs: list[Any],
    collider_objs: list[Any],
    debris_objs: list[Any],
    physics_meta: dict[str, dict[str, Any]],
    *,
    max_gap_mm: float = DEFAULT_MAX_GAP_MM,
    max_penetration_mm: float = DEFAULT_MAX_PENETRATION_MM,
    prune: bool = True,
    allow_stacking: bool = False,
) -> tuple[list[Any], dict[str, Any]]:
    """Run strict evaluated-mesh BVH contact & penetration audit and prune outliers."""
    import bpy
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    bpy.context.view_layer.update()
    deps = bpy.context.evaluated_depsgraph_get()

    floor_bvh, floor_bmin, floor_bmax, floor_tris = _build_world_bvh_for_objects(floor_objs, deps)
    collider_bvhs: list[tuple[str, Any, Any, Any]] = []
    for cobj in collider_objs:
        if cobj in floor_objs:
            continue
        cbvh, cbmin, cbmax, ctris = _build_world_bvh_for_objects([cobj], deps)
        if ctris > 0:
            collider_bvhs.append((cobj.name, cbvh, cbmin, cbmax))

    # Pre-build evaluated world-space bmeshes + BVHs for every debris piece
    piece_data: list[dict[str, Any]] = []
    for obj in debris_objs:
        bm = _eval_world_bmesh(obj, deps)
        verts = [v.co.copy() for v in bm.verts]
        bmin, bmax = _bmesh_aabb(bm)
        bvh = BVHTree.FromBMesh(bm)
        bm.free()
        piece_data.append(
            {
                "obj": obj,
                "name": obj.name,
                "verts": verts,
                "bmin": bmin,
                "bmax": bmax,
                "bvh": bvh,
            }
        )

    ray_up_offset = 0.05  # catches floor penetrations up to 50 mm below top surface
    ray_down_len = max(10.0, (floor_bmax.z - floor_bmin.z) + 10.0)
    down = Vector((0.0, 0.0, -1.0))
    up = Vector((0.0, 0.0, 1.0))

    raw_results: list[dict[str, Any]] = []
    for pd in piece_data:
        obj = pd["obj"]
        verts = pd["verts"]
        pbvh = pd["bvh"]
        center = (pd["bmin"] + pd["bmax"]) * 0.5

        gaps_mm: list[float] = []
        hit_normals: list[Any] = []
        up_hits = 0
        for wp in verts:
            loc, nrm, _idx, _dist = floor_bvh.ray_cast(
                wp + Vector((0.0, 0.0, ray_up_offset)), down, ray_down_len
            )
            if loc is not None:
                gaps_mm.append((wp.z - loc.z) * 1000.0)
                if nrm is not None:
                    hit_normals.append(nrm)
            else:
                # Check if vertex fell completely underneath the floor
                uloc, _unrm, _uidx, _udist = floor_bvh.ray_cast(wp, up, ray_down_len)
                if uloc is not None:
                    up_hits += 1

        fell_through_floor = (len(gaps_mm) == 0 and up_hits > 0) or (
            pd["bmax"].z < floor_bmin.z - 0.05
        )
        fell_off_deck = len(gaps_mm) == 0 and not fell_through_floor
        floor_gap_mm = min(gaps_mm) if gaps_mm else None

        floor_overlap_tris = len(pbvh.overlap(floor_bvh))

        # Check passive collider penetration & proximity
        collider_overlap_tris = 0
        inside_collider = False
        nearest_collider_mm: float | None = None
        nearest_collider_name: str | None = None
        for cname, cbvh, cbmin, cbmax in collider_bvhs:
            ov = pbvh.overlap(cbvh)
            if ov:
                collider_overlap_tris += len(ov)
            if _is_point_inside_bvh(cbvh, center, cbmin, cbmax):
                inside_collider = True
            for wp in verts:
                nloc, _nnrm, _nidx, ndist = cbvh.find_nearest(wp)
                if nloc is not None:
                    d_mm = ndist * 1000.0
                    if nearest_collider_mm is None or d_mm < nearest_collider_mm:
                        nearest_collider_mm = d_mm
                        nearest_collider_name = cname

        # Check optional stacking support from other debris pieces
        support_gap_mm: float | None = None
        if allow_stacking and floor_gap_mm is not None and floor_gap_mm > max_gap_mm:
            sgaps: list[float] = []
            for other in piece_data:
                if other["name"] == pd["name"]:
                    continue
                if (
                    other["bmax"].x < pd["bmin"].x - 0.02
                    or other["bmin"].x > pd["bmax"].x + 0.02
                    or other["bmax"].y < pd["bmin"].y - 0.02
                    or other["bmin"].y > pd["bmax"].y + 0.02
                ):
                    continue
                for wp in verts:
                    sloc, _snrm, _sidx, _sdist = other["bvh"].ray_cast(
                        wp + Vector((0.0, 0.0, 0.02)), down, 2.0
                    )
                    if sloc is not None:
                        sgaps.append((wp.z - sloc.z) * 1000.0)
            if sgaps:
                support_gap_mm = min(sgaps)

        # Alignment of piece local axes with local floor normal (for slope-alignment verification)
        axis_align_deg: float | None = None
        if hit_normals:
            avg_n = sum(hit_normals, Vector((0.0, 0.0, 0.0))).normalized()
            rot3 = obj.matrix_world.to_3x3().normalized()
            best_dot = max(abs((rot3 @ ax).dot(avg_n)) for ax in (Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 1))))
            axis_align_deg = round(math.degrees(math.acos(max(-1.0, min(1.0, best_dot)))), 3)

        passed, flags = classify_contact_result(
            floor_gap_mm=floor_gap_mm,
            fell_off_deck=fell_off_deck,
            fell_through_floor=fell_through_floor,
            collider_overlap_tris=collider_overlap_tris,
            inside_collider=inside_collider,
            max_gap_mm=max_gap_mm,
            max_penetration_mm=max_penetration_mm,
            support_gap_mm=support_gap_mm,
            allow_stacking=allow_stacking,
        )

        entry = {
            "name": obj.name,
            "passed": passed,
            "flags": flags,
            "floor_gap_mm": round(floor_gap_mm, 4) if floor_gap_mm is not None else None,
            "support_gap_mm": round(support_gap_mm, 4) if support_gap_mm is not None else None,
            "floor_overlap_tris": floor_overlap_tris,
            "collider_overlap_tris": collider_overlap_tris,
            "inside_collider": inside_collider,
            "nearest_collider_mm": round(nearest_collider_mm, 4) if nearest_collider_mm is not None else None,
            "nearest_collider": nearest_collider_name,
            "min_axis_angle_to_floor_normal_deg": axis_align_deg,
            "world_bbox_min": [round(c, 5) for c in pd["bmin"]],
            "world_bbox_max": [round(c, 5) for c in pd["bmax"]],
        }
        if obj.name in physics_meta:
            entry["physics"] = physics_meta[obj.name]
        raw_results.append((obj, entry))

    kept_objs: list[Any] = []
    kept_entries: list[dict[str, Any]] = []
    pruned_entries: list[dict[str, Any]] = []

    for obj, entry in raw_results:
        if entry["passed"] or not prune:
            kept_objs.append(obj)
            kept_entries.append(entry)
        else:
            pruned_entries.append(entry)
            bpy.data.objects.remove(obj, do_unlink=True)

    bpy.context.view_layer.update()

    kept_gaps = [e["floor_gap_mm"] for e in kept_entries if e["floor_gap_mm"] is not None]
    any_collider_pen = any(
        e["collider_overlap_tris"] > 0 or e["inside_collider"] for e in kept_entries
    )
    summary = {
        "total_evaluated": len(raw_results),
        "kept_count": len(kept_entries),
        "pruned_count": len(pruned_entries),
        "all_kept_passed": all(e["passed"] for e in kept_entries),
        "zero_collider_penetration": not any_collider_pen,
        "floor_triangles": floor_tris,
        "max_gap_threshold_mm": max_gap_mm,
        "max_penetration_threshold_mm": max_penetration_mm,
        "min_floor_gap_mm": round(min(kept_gaps), 4) if kept_gaps else None,
        "median_floor_gap_mm": round(statistics.median(kept_gaps), 4) if kept_gaps else None,
        "max_floor_gap_mm": round(max(kept_gaps), 4) if kept_gaps else None,
        "max_abs_floor_gap_mm": round(max(abs(g) for g in kept_gaps), 4) if kept_gaps else None,
    }
    report = {
        "summary": summary,
        "kept": kept_entries,
        "pruned": pruned_entries,
    }
    return kept_objs, report


# ---------------------------------------------------------------------------
# Capillary Wet-Seam Proximity Geometry Nodes modifier
# ---------------------------------------------------------------------------
def _set_nodes_modifier_input(mod: Any, socket_identifier: str, value: Any) -> None:
    """Assign a Geometry Nodes modifier input cleanly on Blender 5.x (with 4.x fallback)."""
    props = getattr(mod, "properties", None)
    if props is not None and hasattr(props, "inputs"):
        sock_prop = getattr(props.inputs, socket_identifier, None)
        if sock_prop is not None and hasattr(sock_prop, "value"):
            sock_prop.value = value
            return
    # Blender 4.x fallback
    mod[socket_identifier] = value


def _build_or_update_seam_node_group(
    group_name: str,
    occluder_col: Any,
    seam_radius_m: float,
    attr_name: str,
) -> tuple[Any, str, str]:
    """Build world-space Geometry Proximity wet-seam node group (scale/slope invariant)."""
    import bpy

    ng = bpy.data.node_groups.get(group_name)
    if ng is None:
        ng = bpy.data.node_groups.new(group_name, "GeometryNodeTree")
    else:
        ng.nodes.clear()
        ng.links.clear()
        for item in list(ng.interface.items_tree):
            ng.interface.remove(item)

    ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    s_col = ng.interface.new_socket(
        name="Occluders", in_out="INPUT", socket_type="NodeSocketCollection"
    )
    s_col.default_value = occluder_col
    s_rad = ng.interface.new_socket(
        name="Seam Radius", in_out="INPUT", socket_type="NodeSocketFloat"
    )
    s_rad.default_value = float(seam_radius_m)
    s_rad.min_value = 0.001
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    nodes = ng.nodes
    links = ng.links

    n_in = nodes.new("NodeGroupInput")
    n_in.location = (-720, 0)
    n_out = nodes.new("NodeGroupOutput")
    n_out.location = (520, 0)

    # Realize occluder collection in world space (ORIGINAL + Separate Children)
    n_cinfo = nodes.new("GeometryNodeCollectionInfo")
    n_cinfo.location = (-480, -180)
    n_cinfo.transform_space = "ORIGINAL"
    n_cinfo.inputs["Separate Children"].default_value = True
    n_cinfo.inputs["Reset Children"].default_value = False

    n_real = nodes.new("GeometryNodeRealizeInstances")
    n_real.location = (-260, -180)
    n_real.inputs["Realize All"].default_value = True

    # Transform floor vertex positions into true world space (invariant to floor scale/slope)
    n_self = nodes.new("GeometryNodeSelfObject")
    n_self.location = (-720, -380)
    n_oinfo = nodes.new("GeometryNodeObjectInfo")
    n_oinfo.location = (-480, -380)
    n_oinfo.transform_space = "ORIGINAL"

    n_pos = nodes.new("GeometryNodeInputPosition")
    n_pos.location = (-480, -540)
    n_xform = nodes.new("FunctionNodeTransformPoint")
    n_xform.location = (-260, -420)

    n_prox = nodes.new("GeometryNodeProximity")
    n_prox.location = (-40, -240)
    n_prox.target_element = "FACES"

    # Smooth capillary falloff: 1.0 at contact (0 m) -> 0.0 at seam_radius_m
    n_map = nodes.new("ShaderNodeMapRange")
    n_map.location = (140, -220)
    n_map.data_type = "FLOAT"
    n_map.interpolation_type = "SMOOTHERSTEP"
    n_map.clamp = True
    n_map.inputs["From Min"].default_value = 0.0
    n_map.inputs["To Min"].default_value = 1.0
    n_map.inputs["To Max"].default_value = 0.0

    # Gate by GeometryProximity.Is Valid so an empty collection always outputs 0.0
    n_mul = nodes.new("ShaderNodeMath")
    n_mul.location = (310, -220)
    n_mul.operation = "MULTIPLY"

    n_store = nodes.new("GeometryNodeStoreNamedAttribute")
    n_store.location = (320, 40)
    n_store.data_type = "FLOAT"
    n_store.domain = "POINT"
    n_store.inputs["Name"].default_value = attr_name

    links.new(n_in.outputs["Occluders"], n_cinfo.inputs["Collection"])
    links.new(n_cinfo.outputs["Instances"], n_real.inputs["Geometry"])
    links.new(n_self.outputs["Self Object"], n_oinfo.inputs["Object"])
    links.new(n_pos.outputs["Position"], n_xform.inputs["Vector"])
    links.new(n_oinfo.outputs["Transform"], n_xform.inputs["Transform"])
    links.new(n_real.outputs["Geometry"], n_prox.inputs["Target"])
    links.new(n_xform.outputs["Vector"], n_prox.inputs["Source Position"])
    links.new(n_prox.outputs["Distance"], n_map.inputs["Value"])
    links.new(n_in.outputs["Seam Radius"], n_map.inputs["From Max"])
    links.new(n_map.outputs["Result"], n_mul.inputs[0])
    links.new(n_prox.outputs["Is Valid"], n_mul.inputs[1])
    links.new(n_in.outputs["Geometry"], n_store.inputs["Geometry"])
    links.new(n_mul.outputs["Value"], n_store.inputs["Value"])
    links.new(n_store.outputs["Geometry"], n_out.inputs["Geometry"])

    return ng, s_col.identifier, s_rad.identifier


def _wire_floor_shader_wet_seam(
    floor_obj: Any,
    attr_name: str,
    albedo_darken: float,
    roughness_mult: float,
) -> list[str]:
    """Optionally splice Attribute(contact_seam_mask) darkening/roughness into floor Principled BSDFs."""
    wired: list[str] = []
    for slot in floor_obj.material_slots:
        mat = slot.material
        if mat is None or not mat.use_nodes or mat.node_tree is None:
            continue
        nt = mat.node_tree
        bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is None:
            continue
        # Idempotent check
        if any(n.name == "ContactSeam_Attr" for n in nt.nodes):
            wired.append(mat.name)
            continue

        n_attr = nt.nodes.new("ShaderNodeAttribute")
        n_attr.name = "ContactSeam_Attr"
        n_attr.attribute_name = attr_name
        n_attr.location = (bsdf.location.x - 520, bsdf.location.y - 80)

        # Base Color darkening: lerp(orig_color, orig_color * albedo_darken, mask)
        bc_in = bsdf.inputs["Base Color"]
        n_mul_col = nt.nodes.new("ShaderNodeMix")
        n_mul_col.name = "ContactSeam_AlbedoDarken"
        n_mul_col.data_type = "RGBA"
        n_mul_col.blend_type = "MULTIPLY"
        n_mul_col.clamp_factor = True
        n_mul_col.location = (bsdf.location.x - 240, bsdf.location.y + 80)
        n_mul_col.inputs["B"].default_value = (albedo_darken, albedo_darken, albedo_darken, 1.0)
        if bc_in.is_linked:
            src_sock = bc_in.links[0].from_socket
            nt.links.remove(bc_in.links[0])
            nt.links.new(src_sock, n_mul_col.inputs["A"])
        else:
            n_mul_col.inputs["A"].default_value = tuple(bc_in.default_value)
        nt.links.new(n_attr.outputs["Fac"], n_mul_col.inputs["Factor"])
        nt.links.new(n_mul_col.outputs["Result"], bc_in)

        # Roughness reduction: orig_rough * lerp(1.0, roughness_mult, mask)
        rg_in = bsdf.inputs["Roughness"]
        n_lerp_r = nt.nodes.new("ShaderNodeMapRange")
        n_lerp_r.name = "ContactSeam_RoughFactor"
        n_lerp_r.clamp = True
        n_lerp_r.location = (bsdf.location.x - 320, bsdf.location.y - 180)
        n_lerp_r.inputs["From Min"].default_value = 0.0
        n_lerp_r.inputs["From Max"].default_value = 1.0
        n_lerp_r.inputs["To Min"].default_value = 1.0
        n_lerp_r.inputs["To Max"].default_value = float(roughness_mult)

        n_mul_r = nt.nodes.new("ShaderNodeMath")
        n_mul_r.name = "ContactSeam_RoughMult"
        n_mul_r.operation = "MULTIPLY"
        n_mul_r.use_clamp = True
        n_mul_r.location = (bsdf.location.x - 140, bsdf.location.y - 180)
        if rg_in.is_linked:
            src_r = rg_in.links[0].from_socket
            nt.links.remove(rg_in.links[0])
            nt.links.new(src_r, n_mul_r.inputs[0])
        else:
            n_mul_r.inputs[0].default_value = float(rg_in.default_value)
        nt.links.new(n_attr.outputs["Fac"], n_lerp_r.inputs["Value"])
        nt.links.new(n_lerp_r.outputs["Result"], n_mul_r.inputs[1])
        nt.links.new(n_mul_r.outputs["Value"], rg_in)

        wired.append(mat.name)
    return wired


def _setup_wet_seam_proximity(
    scene: Any,
    floor_objs: list[Any],
    occluder_objs: list[Any],
    *,
    seam_radius_m: float = DEFAULT_SEAM_RADIUS_M,
    occluder_collection_name: str = DEFAULT_OCCLUDER_COLLECTION,
    modifier_name: str = DEFAULT_SEAM_MODIFIER_NAME,
    attr_name: str = DEFAULT_SEAM_ATTR_NAME,
    wire_shader: bool = False,
    seam_albedo_darken: float = 0.55,
    seam_roughness_mult: float = 0.45,
) -> dict[str, Any]:
    """Attach/update ContactSeamProximity GN modifier on floor(s) and verify attribute stats."""
    import bpy

    if seam_radius_m <= 0.0:
        raise ValueError(f"seam_radius_m must be > 0, got {seam_radius_m}")

    occ_col = _get_or_create_collection(scene, occluder_collection_name)
    floor_set = {f.name for f in floor_objs}

    # Prevent accidental self-occlusion if any floor was previously in Contact_Occluders
    for obj in list(occ_col.objects):
        if obj.name in floor_set:
            occ_col.objects.unlink(obj)

    linked_occluders: list[str] = []
    for obj in occluder_objs:
        if obj.name in floor_set or obj.type != "MESH":
            continue
        if obj.name not in occ_col.objects:
            occ_col.objects.link(obj)
        if obj.name not in linked_occluders:
            linked_occluders.append(obj.name)

    ng, col_sock_id, rad_sock_id = _build_or_update_seam_node_group(
        modifier_name, occ_col, seam_radius_m, attr_name
    )

    floor_stats: list[dict[str, Any]] = []
    wired_materials: list[str] = []
    for fobj in floor_objs:
        mod = fobj.modifiers.get(modifier_name)
        if mod is None or mod.type != "NODES":
            mod = fobj.modifiers.new(name=modifier_name, type="NODES")
        mod.node_group = ng
        _set_nodes_modifier_input(mod, col_sock_id, occ_col)
        _set_nodes_modifier_input(mod, rad_sock_id, float(seam_radius_m))
        if wire_shader:
            wired_materials.extend(
                _wire_floor_shader_wet_seam(
                    fobj, attr_name, seam_albedo_darken, seam_roughness_mult
                )
            )

    bpy.context.view_layer.update()
    deps = bpy.context.evaluated_depsgraph_get()
    for fobj in floor_objs:
        ev = fobj.evaluated_get(deps)
        mesh = ev.to_mesh()
        try:
            attr = mesh.attributes.get(attr_name)
            if attr is None:
                raise RuntimeError(
                    f"Expected evaluated attribute '{attr_name}' missing on floor '{fobj.name}'."
                )
            vals = [float(d.value) for d in attr.data]
            wet_gt_01 = sum(1 for v in vals if v > 0.1)
            wet_gt_08 = sum(1 for v in vals if v > 0.8)
            floor_stats.append(
                {
                    "floor": fobj.name,
                    "modifier": modifier_name,
                    "attribute": attr_name,
                    "domain": attr.domain,
                    "data_type": attr.data_type,
                    "vertex_count": len(vals),
                    "min": round(min(vals), 5) if vals else 0.0,
                    "max": round(max(vals), 5) if vals else 0.0,
                    "mean": round(sum(vals) / len(vals), 5) if vals else 0.0,
                    "verts_gt_0_1": wet_gt_01,
                    "verts_gt_0_8": wet_gt_08,
                }
            )
        finally:
            ev.to_mesh_clear()

    return {
        "enabled": True,
        "occluder_collection": occluder_collection_name,
        "occluder_count": len(occ_col.objects),
        "occluders": sorted(o.name for o in occ_col.objects),
        "seam_radius_m": float(seam_radius_m),
        "modifier_name": modifier_name,
        "attribute_name": attr_name,
        "shader_wired": bool(wire_shader),
        "wired_materials": sorted(set(wired_materials)),
        "floors": floor_stats,
    }


# ---------------------------------------------------------------------------
# Subcommand handlers (in-Blender execution)
# ---------------------------------------------------------------------------
def _cmd_drop_blender(args: argparse.Namespace) -> dict[str, Any]:
    import bpy

    t0 = time.perf_counter()
    blend_in = Path(args.blend).resolve()
    blend_out = Path(args.out).resolve()
    validate_io_paths(blend_in, blend_out)
    source_sha = sha256_file(blend_in)

    asset_specs = load_asset_specs(Path(args.assets))
    zones = load_zone_specs(Path(args.zones))

    bpy.ops.wm.open_mainfile(filepath=str(blend_in), load_ui=False)
    scene = bpy.context.scene

    floor_objs = _resolve_scene_objects(args.floor, allow_empty=False)
    collider_objs = _resolve_scene_objects(args.colliders, allow_empty=True)

    prototypes = _load_asset_prototypes(asset_specs)
    spawn_records, skipped_records = _spawn_clustered_debris(
        scene,
        floor_objs,
        collider_objs,
        prototypes,
        asset_specs,
        zones,
        seed=args.seed,
        collection_name=args.collection,
        spawn_clearance_m=args.spawn_clearance_m,
        allow_stacking=args.allow_stacking,
    )

    physics_meta = _run_bullet_simulation(
        scene,
        floor_objs,
        collider_objs,
        spawn_records,
        frames=args.frames,
        substeps=args.substeps,
        solver_iterations=args.solver_iterations,
        gravity=args.gravity,
        collider_shape=args.collider_shape,
        collision_margin_m=args.collision_margin_m,
    )

    debris_objs = [r["object"] for r in spawn_records]
    kept_objs, audit_report = _audit_and_prune_debris(
        floor_objs,
        collider_objs,
        debris_objs,
        physics_meta,
        max_gap_mm=args.max_gap_mm,
        max_penetration_mm=args.max_penetration_mm,
        prune=not args.no_prune,
        allow_stacking=args.allow_stacking,
    )

    wet_seam_info: dict[str, Any] = {"enabled": False}
    if not args.no_wet_seam:
        occluders = list(collider_objs)
        if not args.exclude_debris_occluders:
            occluders.extend(kept_objs)
        wet_seam_info = _setup_wet_seam_proximity(
            scene,
            floor_objs,
            occluders,
            seam_radius_m=args.seam_radius_m,
            occluder_collection_name=args.occluder_collection,
            modifier_name=DEFAULT_SEAM_MODIFIER_NAME,
            attr_name=DEFAULT_SEAM_ATTR_NAME,
            wire_shader=args.wire_shader,
            seam_albedo_darken=args.seam_albedo_darken,
            seam_roughness_mult=args.seam_roughness_mult,
        )

    blend_out.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_out), relative_remap=True)
    out_sha = sha256_file(blend_out)
    source_sha_after = sha256_file(blend_in)
    if source_sha_after != source_sha:
        raise RuntimeError("Safety violation: source .blend SHA-256 changed!")

    elapsed = round(time.perf_counter() - t0, 3)
    full_report = {
        "command": "drop",
        "blender_version": bpy.app.version_string,
        "elapsed_sec": elapsed,
        "source_blend": str(blend_in),
        "source_sha256": source_sha,
        "source_untouched": source_sha_after == source_sha,
        "out_blend": str(blend_out),
        "out_sha256": out_sha,
        "params": {
            "floor": [o.name for o in floor_objs],
            "colliders": [o.name for o in collider_objs],
            "collection": args.collection,
            "frames": args.frames,
            "substeps": args.substeps,
            "solver_iterations": args.solver_iterations,
            "gravity": args.gravity,
            "seed": args.seed,
            "collider_shape": args.collider_shape,
            "collision_margin_m": args.collision_margin_m,
            "prune": not args.no_prune,
            "allow_stacking": args.allow_stacking,
        },
        "rigidbody_world_present_after_cleanup": scene.rigidbody_world is not None,
        "spawn_skipped_count": len(skipped_records),
        "spawn_skipped": skipped_records,
        "contact_audit": audit_report,
        "wet_seam": wet_seam_info,
    }

    report_path = Path(args.report).resolve() if args.report else blend_out.with_name("contact_audit.json")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(full_report, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "status": "ok",
                "command": "drop",
                "out_blend": str(blend_out),
                "report": str(report_path),
                "kept": audit_report["summary"]["kept_count"],
                "pruned": audit_report["summary"]["pruned_count"],
                "max_abs_floor_gap_mm": audit_report["summary"]["max_abs_floor_gap_mm"],
                "zero_collider_penetration": audit_report["summary"]["zero_collider_penetration"],
                "wet_seam_enabled": wet_seam_info["enabled"],
                "elapsed_sec": elapsed,
            }
        )
    )
    return full_report


def _cmd_wet_seam_blender(args: argparse.Namespace) -> dict[str, Any]:
    import bpy

    t0 = time.perf_counter()
    blend_in = Path(args.blend).resolve()
    blend_out = Path(args.out).resolve()
    validate_io_paths(blend_in, blend_out)
    source_sha = sha256_file(blend_in)

    bpy.ops.wm.open_mainfile(filepath=str(blend_in), load_ui=False)
    scene = bpy.context.scene

    floor_objs = _resolve_scene_objects(args.floor, allow_empty=False)
    occluder_objs = _resolve_scene_objects(args.colliders, allow_empty=True)
    if args.debris_collection:
        dcol = bpy.data.collections.get(args.debris_collection)
        if dcol is not None:
            occluder_objs.extend(o for o in dcol.all_objects if o.type == "MESH")

    wet_seam_info = _setup_wet_seam_proximity(
        scene,
        floor_objs,
        occluder_objs,
        seam_radius_m=args.seam_radius_m,
        occluder_collection_name=args.occluder_collection,
        modifier_name=DEFAULT_SEAM_MODIFIER_NAME,
        attr_name=DEFAULT_SEAM_ATTR_NAME,
        wire_shader=args.wire_shader,
        seam_albedo_darken=args.seam_albedo_darken,
        seam_roughness_mult=args.seam_roughness_mult,
    )

    blend_out.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_out), relative_remap=True)
    out_sha = sha256_file(blend_out)
    source_sha_after = sha256_file(blend_in)
    if source_sha_after != source_sha:
        raise RuntimeError("Safety violation: source .blend SHA-256 changed!")

    elapsed = round(time.perf_counter() - t0, 3)
    full_report = {
        "command": "wet-seam",
        "blender_version": bpy.app.version_string,
        "elapsed_sec": elapsed,
        "source_blend": str(blend_in),
        "source_sha256": source_sha,
        "source_untouched": source_sha_after == source_sha,
        "out_blend": str(blend_out),
        "out_sha256": out_sha,
        "wet_seam": wet_seam_info,
    }
    if args.report:
        rp = Path(args.report).resolve()
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(full_report, indent=2), encoding="utf-8")

    print(
        json.dumps(
            {
                "status": "ok",
                "command": "wet-seam",
                "out_blend": str(blend_out),
                "occluder_count": wet_seam_info["occluder_count"],
                "seam_radius_m": wet_seam_info["seam_radius_m"],
                "floors": wet_seam_info["floors"],
                "elapsed_sec": elapsed,
            }
        )
    )
    return full_report


def _cmd_audit_blender(args: argparse.Namespace) -> dict[str, Any]:
    import bpy

    t0 = time.perf_counter()
    blend_in = Path(args.blend).resolve()
    validate_io_paths(blend_in, None)
    source_sha = sha256_file(blend_in)

    bpy.ops.wm.open_mainfile(filepath=str(blend_in), load_ui=False)
    floor_objs = _resolve_scene_objects(args.floor, allow_empty=False)
    collider_objs = _resolve_scene_objects(args.colliders, allow_empty=True)

    dcol = bpy.data.collections.get(args.collection)
    if dcol is None:
        raise ValueError(f"Debris collection '{args.collection}' not found in '{blend_in}'.")
    debris_objs = [o for o in dcol.all_objects if o.type == "MESH"]

    _, audit_report = _audit_and_prune_debris(
        floor_objs,
        collider_objs,
        debris_objs,
        {},
        max_gap_mm=args.max_gap_mm,
        max_penetration_mm=args.max_penetration_mm,
        prune=False,
        allow_stacking=args.allow_stacking,
    )

    elapsed = round(time.perf_counter() - t0, 3)
    full_report = {
        "command": "audit",
        "blender_version": bpy.app.version_string,
        "elapsed_sec": elapsed,
        "source_blend": str(blend_in),
        "source_sha256": source_sha,
        "collection": args.collection,
        "contact_audit": audit_report,
    }
    if args.report:
        rp = Path(args.report).resolve()
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(full_report, indent=2), encoding="utf-8")

    print(json.dumps({"status": "ok", "command": "audit", "summary": audit_report["summary"]}))
    return full_report


# ---------------------------------------------------------------------------
# CLI Argument Parsing & Dual-Mode Launcher
# ---------------------------------------------------------------------------
def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="contact_dress.py",
        description="Blender 5.3 Bullet rigid-body contact dressing & capillary wet-seam CLI.",
    )
    p.add_argument("--blender", default=None, help="Explicit path to Blender 5.3 executable (host mode).")
    p.add_argument("--threads", type=int, default=DEFAULT_THREADS, help="CPU threads for Blender worker.")

    common_runtime = argparse.ArgumentParser(add_help=False)
    common_runtime.add_argument("--blender", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    common_runtime.add_argument("--threads", type=int, default=argparse.SUPPRESS, help=argparse.SUPPRESS)

    sub = p.add_subparsers(dest="command", required=True)

    # --- drop ---
    p_drop = sub.add_parser(
        "drop",
        parents=[common_runtime],
        help="Run Bullet rigid-body drop for clustered 3D debris + BVH contact audit + wet-seam.",
    )
    p_drop.add_argument("--blend", required=True, help="Source .blend path (never modified in place).")
    p_drop.add_argument("--out", required=True, help="Output .blend path.")
    p_drop.add_argument("--floor", required=True, help="Floor mesh object name (or comma-separated names).")
    p_drop.add_argument(
        "--colliders",
        default="",
        help="Comma-separated passive collider mesh names (or collection:<Name>).",
    )
    p_drop.add_argument("--assets", required=True, help="Path to assets spec JSON (.blend/.glb).")
    p_drop.add_argument("--zones", required=True, help="Path to clustered drop zones JSON.")
    p_drop.add_argument("--frames", type=int, default=DEFAULT_FRAMES, help="Bullet sim frames (default 75).")
    p_drop.add_argument("--seed", type=int, default=DEFAULT_SEED, help="Deterministic RNG seed (default 42).")
    p_drop.add_argument("--substeps", type=int, default=DEFAULT_SUBSTEPS, help="Bullet substeps/frame.")
    p_drop.add_argument(
        "--solver-iterations",
        type=int,
        default=DEFAULT_SOLVER_ITERATIONS,
        help="Bullet solver iterations.",
    )
    p_drop.add_argument("--gravity", type=float, default=DEFAULT_GRAVITY, help="Gravity Z m/s^2.")
    p_drop.add_argument(
        "--collider-shape",
        choices=("MESH", "CONVEX_HULL"),
        default="MESH",
        help="Passive obstacle Bullet collision shape (default MESH).",
    )
    p_drop.add_argument(
        "--collision-margin-m",
        type=float,
        default=DEFAULT_COLLISION_MARGIN_M,
        help="Bullet collision margin in meters (default 0.0004 = 0.4 mm).",
    )
    p_drop.add_argument(
        "--spawn-clearance-m",
        type=float,
        default=DEFAULT_SPAWN_CLEARANCE_M,
        help="Minimum initial spawn clearance from obstacles in meters (default 0.008).",
    )
    p_drop.add_argument(
        "--collection",
        default=DEFAULT_DEBRIS_COLLECTION,
        help="Collection name for settled debris (default Contact_Debris).",
    )
    p_drop.add_argument(
        "--occluder-collection",
        default=DEFAULT_OCCLUDER_COLLECTION,
        help="Collection name for wet-seam proximity occluders (default Contact_Occluders).",
    )
    p_drop.add_argument(
        "--report",
        default=None,
        help="Output JSON contact audit report path (default: contact_audit.json beside --out).",
    )
    p_drop.add_argument(
        "--max-gap-mm",
        type=float,
        default=DEFAULT_MAX_GAP_MM,
        help="Max allowed floor gap in mm before pruning (default 5.0).",
    )
    p_drop.add_argument(
        "--max-penetration-mm",
        type=float,
        default=DEFAULT_MAX_PENETRATION_MM,
        help="Max allowed floor sink in mm before pruning (default 2.0).",
    )
    p_drop.add_argument("--no-prune", action="store_true", help="Flag outliers without removing them.")
    p_drop.add_argument(
        "--allow-stacking",
        action="store_true",
        help="Allow debris to stack vertically on other grounded debris pieces.",
    )
    p_drop.add_argument(
        "--wet-seam",
        action="store_true",
        help="Enable ContactSeamProximity Geometry Nodes modifier (enabled by default unless --no-wet-seam).",
    )
    p_drop.add_argument(
        "--no-wet-seam",
        action="store_true",
        help="Skip adding the ContactSeamProximity Geometry Nodes modifier.",
    )
    p_drop.add_argument(
        "--seam-radius-m",
        type=float,
        default=DEFAULT_SEAM_RADIUS_M,
        help="Capillary wet-seam falloff radius in meters (default 0.28).",
    )
    p_drop.add_argument(
        "--exclude-debris-occluders",
        action="store_true",
        help="Exclude settled debris from Contact_Occluders (keep only passive colliders).",
    )
    p_drop.add_argument(
        "--wire-shader",
        action="store_true",
        help="Optionally splice Attribute(contact_seam_mask) into floor Principled BSDFs.",
    )
    p_drop.add_argument("--seam-albedo-darken", type=float, default=0.55)
    p_drop.add_argument("--seam-roughness-mult", type=float, default=0.45)

    # --- wet-seam ---
    p_ws = sub.add_parser(
        "wet-seam",
        parents=[common_runtime],
        help="Attach/update ContactSeamProximity Geometry Nodes wet-seam modifier on floor mesh(es).",
    )
    p_ws.add_argument("--blend", required=True, help="Source .blend path (never modified in place).")
    p_ws.add_argument("--out", required=True, help="Output .blend path.")
    p_ws.add_argument("--floor", required=True, help="Floor mesh object name (or comma-separated names).")
    p_ws.add_argument(
        "--colliders",
        default="",
        help="Comma-separated occluder mesh names (or collection:<Name>).",
    )
    p_ws.add_argument(
        "--debris-collection",
        default="",
        help="Optional existing debris collection to also link into Contact_Occluders.",
    )
    p_ws.add_argument(
        "--occluder-collection",
        default=DEFAULT_OCCLUDER_COLLECTION,
        help="Collection name for wet-seam proximity occluders (default Contact_Occluders).",
    )
    p_ws.add_argument(
        "--seam-radius-m",
        type=float,
        default=DEFAULT_SEAM_RADIUS_M,
        help="Capillary wet-seam falloff radius in meters (default 0.28).",
    )
    p_ws.add_argument("--wire-shader", action="store_true")
    p_ws.add_argument("--seam-albedo-darken", type=float, default=0.55)
    p_ws.add_argument("--seam-roughness-mult", type=float, default=0.45)
    p_ws.add_argument("--report", default=None, help="Optional JSON report path.")

    # --- audit ---
    p_aud = sub.add_parser(
        "audit",
        parents=[common_runtime],
        help="Run read-only evaluated-mesh BVH contact audit on an existing .blend.",
    )
    p_aud.add_argument("--blend", required=True, help="Target .blend path (read-only).")
    p_aud.add_argument("--floor", required=True, help="Floor mesh object name (or comma-separated names).")
    p_aud.add_argument("--colliders", default="", help="Comma-separated passive collider mesh names.")
    p_aud.add_argument(
        "--collection",
        default=DEFAULT_DEBRIS_COLLECTION,
        help="Debris collection name to audit (default Contact_Debris).",
    )
    p_aud.add_argument("--max-gap-mm", type=float, default=DEFAULT_MAX_GAP_MM)
    p_aud.add_argument("--max-penetration-mm", type=float, default=DEFAULT_MAX_PENETRATION_MM)
    p_aud.add_argument("--allow-stacking", action="store_true")
    p_aud.add_argument("--report", default=None, help="Optional JSON report path.")

    return p


def _extract_cli_argv(argv: list[str] | None = None) -> list[str]:
    raw = list(sys.argv[1:] if argv is None else argv)
    if _in_blender():
        if "--" in sys.argv:
            return list(sys.argv[sys.argv.index("--") + 1 :])
        return []
    return raw


def _run_via_blender_subprocess(args: argparse.Namespace, forward_argv: list[str]) -> int:
    # Fast fail-early validation before paying Blender startup cost
    validate_io_paths(Path(args.blend), Path(args.out) if hasattr(args, "out") else None)
    if args.command == "drop":
        load_asset_specs(Path(args.assets))
        load_zone_specs(Path(args.zones))

    blender_bin = find_blender_binary(args.blender)
    cmd = [
        str(blender_bin),
        "--factory-startup",
        "--disable-autoexec",
        "-b",
        "--threads",
        str(max(1, int(args.threads))),
        "--python-exit-code",
        "1",
        "--python",
        str(Path(__file__).resolve()),
        "--",
        *forward_argv,
    ]
    proc = subprocess.run(cmd, check=False)
    return int(proc.returncode)


def main(argv: list[str] | None = None) -> int:
    cli_argv = _extract_cli_argv(argv)
    parser = build_arg_parser()
    args = parser.parse_args(cli_argv)

    if not _in_blender():
        return _run_via_blender_subprocess(args, cli_argv)

    if args.command == "drop":
        _cmd_drop_blender(args)
    elif args.command == "wet-seam":
        _cmd_wet_seam_blender(args)
    elif args.command == "audit":
        _cmd_audit_blender(args)
    else:
        raise ValueError(f"Unknown command: {args.command}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
