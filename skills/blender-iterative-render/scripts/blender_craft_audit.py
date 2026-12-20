#!/usr/bin/env python3
"""Pass-1 Craft & Physical-Response Gate for Blender 5.x scenes.

Read-only (verifies --blend SHA-256 unchanged) dual-mode host + Blender 5.3 CPU
worker checking: tessellation | wetness | cloth | mechanism | donors | skyline.
"""
from __future__ import annotations

import argparse
from collections import deque
from datetime import datetime, timezone
import hashlib, json, math, os, re, shutil, subprocess, sys, tempfile, time
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "craft-audit/v1"
ALL_CHECKS = ("tessellation", "wetness", "cloth", "mechanism", "donors", "skyline", "crispness", "shading", "lighting", "signage")
DEFAULT_PRIORS_PATH = (Path(__file__).resolve().parent.parent / "references" / "priors.json").resolve()


def _in_blender() -> bool:
    try:
        import bpy  # type: ignore  # noqa: F401
        return True
    except ImportError:
        return False

def _cli_args(argv: list[str]) -> list[str]:
    return argv[argv.index("--") + 1 :] if "--" in argv else argv[1:]

def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(4 * 1024 * 1024):
            h.update(chunk)
    return h.hexdigest()

def find_blender_executable(explicit: str | None = None) -> str:
    if explicit:
        p = Path(explicit)
        if p.is_file():
            return str(p.resolve())
        if found := shutil.which(explicit):
            return found
        raise FileNotFoundError(f"Blender executable not found: {explicit}")
    for key in ("BLENDER_BIN", "BLENDER_PATH", "BLENDER_EXE"):
        if (v := os.environ.get(key)) and Path(v).is_file():
            return str(Path(v).resolve())
    if found := shutil.which("blender"):
        return found
    roots = [Path(r"C:\Program Files\Blender Foundation"), Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Blender Foundation"] if sys.platform == "win32" else [Path("/Applications")] if sys.platform == "darwin" else [Path("/usr/local/bin"), Path("/opt")]
    globs = ("*/blender.exe", "blender.exe") if sys.platform == "win32" else ("Blender*.app/Contents/MacOS/Blender",) if sys.platform == "darwin" else ("**/blender",)
    cands = [c for r in roots if r.is_dir() for g in globs for c in r.glob(g) if c.is_file()]
    if not cands:
        raise FileNotFoundError("Could not locate Blender executable; pass --blender.")
    cands.sort(key=lambda p: tuple(int(x) for x in re.findall(r"\d+", str(p))) or (0,), reverse=True)
    return str(cands[0].resolve())

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Pass-1 response-based craft audit for Blender scenes.")
    for flags, kw in [
        (("--blend",), dict(required=True, help="Target .blend (read-only)")),
        (("--out",), dict(required=True, help="Output directory")),
        (("--blueprint",), dict(help="Optional blueprint.json")),
        (("--camera",), dict(default="CAM_Hero", help="Camera name")),
        (("--priors",), dict(default=str(DEFAULT_PRIORS_PATH), help="Path to priors.json")),
        (("--render",), dict(help="Optional Cycles render PNG/EXR for wet glint ROI & crispness")),
        (("--eevee-render",), dict(help="Optional EEVEE render PNG/EXR for sparkle-aliasing & parity check")),
        (("--ref",), dict(help="Optional reference image PNG for micro-contrast / crispness lock")),
        (("--champion-render",), dict(help="Optional all-time surface champion PNG for non-regression lock")),
        (("--checks",), dict(default="all", help="all or comma-separated checks")),
        (("--strict",), dict(action="store_true", help="Exit 1 on blocker")),
        (("--allow-text",), dict(action="store_true", help="Allow FONT objects and stencil/signage text decals (skip unrequested signage check)")),
        (("--blender",), dict(help="Explicit Blender executable")),
        (("--threads",), dict(type=int, default=2, help="CPU threads (default 2)")),
        (("--worker-out",), dict(help=argparse.SUPPRESS)),
    ]:
        p.add_argument(*flags, **kw)
    return p


def _parse_checks(raw: str) -> list[str]:
    if raw.strip().lower() == "all":
        return list(ALL_CHECKS)
    chosen = [c.strip().lower() for c in raw.split(",") if c.strip()]
    if bad := [c for c in chosen if c not in ALL_CHECKS]:
        raise ValueError(f"Unknown check(s): {bad}; valid: {list(ALL_CHECKS)}")
    return chosen


def _block(out: list[dict[str, Any]], check: str, obj: str, measured: str, prior: str, fix: str) -> None:
    out.append({"check": check, "object": obj, "measured": measured, "prior": prior, "fix": fix, "line": f"BLOCK {check} {obj}: {measured} (prior {prior}) -> {fix}"})

def _match(name: str, pats: list[str] | str) -> bool:
    return bool(re.search(pats, name, re.I)) if isinstance(pats, str) else any(re.search(p, name, re.I) for p in pats)

def _cycles_output(mat: Any) -> Any:
    outs = [n for n in mat.node_tree.nodes if n.type == "OUTPUT_MATERIAL"] if (mat and mat.node_tree) else []
    for act in (True, False):
        for pref in ("CYCLES", "ALL"):
            for n in outs:
                if getattr(n, "target", "ALL") == pref and (not act or getattr(n, "is_active_output", True)):
                    return n
    return outs[0] if outs else None


def _upstream(sock: Any, *, max_depth: int = 24, skip_fac: bool = False) -> list[Any]:
    out, seen, q = [], set(), deque([(sock, 0)])
    while q:
        cur, depth = q.popleft()
        if depth > max_depth or not cur or not cur.is_linked:
            continue
        for lk in cur.links:
            n = lk.from_node
            if (nid := n.as_pointer()) in seen:
                continue
            seen.add(nid)
            out.append(n)
            if n.type == "GROUP" and n.node_tree:
                for gn in n.node_tree.nodes:
                    if gn.type == "GROUP_OUTPUT":
                        for gi in gn.inputs:
                            if gi.name == lk.from_socket.name and gi.is_linked:
                                q.append((gi, depth + 1))
            for idx, inp in enumerate(n.inputs):
                if not inp.is_linked:
                    continue
                if skip_fac and ((n.type in ("MIX", "MIX_RGB") and (idx == 0 or inp.name.lower() in ("fac", "factor"))) or n.type == "MAP_RANGE"):
                    continue
                q.append((inp, depth + 1))
    return out


def _primary_bsdf(mat: Any) -> Any:
    out = _cycles_output(mat)
    if out and out.inputs.get("Surface") and out.inputs["Surface"].is_linked:
        for n in _upstream(out.inputs["Surface"]):
            if n.type == "BSDF_PRINCIPLED":
                return n
    return next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None) if (mat and mat.node_tree) else None


def _uv_jacobian(obj: Any, np: Any) -> float | None:
    me, uvl = obj.data, obj.data.uv_layers.active
    if not uvl or not me.polygons:
        return None
    mw, ratios = obj.matrix_world, []
    for p in list(me.polygons)[:: max(1, len(me.polygons) // 400)]:
        if p.loop_total < 3:
            continue
        i0, i1, i2 = p.loop_start, p.loop_start + 1, p.loop_start + 2
        v0, v1, v2 = (mw @ me.vertices[me.loops[i].vertex_index].co for i in (i0, i1, i2))
        aw = 0.5 * (v1 - v0).cross(v2 - v0).length
        u0, u1, u2 = uvl.data[i0].uv, uvl.data[i1].uv, uvl.data[i2].uv
        au = 0.5 * abs((u1.x - u0.x) * (u2.y - u0.y) - (u1.y - u0.y) * (u2.x - u0.x))
        if aw > 1e-8 and au > 1e-8:
            ratios.append(math.sqrt(aw / au))
    return float(np.median(ratios)) if ratios else None


def _albedo_uv_scale(mat: Any) -> float:
    bsdf = _primary_bsdf(mat)
    if not bsdf or not bsdf.inputs.get("Base Color") or not bsdf.inputs["Base Color"].is_linked:
        return 1.0
    texs = [n for n in _upstream(bsdf.inputs["Base Color"], skip_fac=True) if n.type == "TEX_IMAGE" and n.image and not _match(n.image.name, r"pond|crack|streak|(^|[_\W])ao([_\W]|$)|stamp")]
    tex = next((t for t in texs if _match(t.image.name, r"albedo|g25")), texs[0] if texs else None)
    if not tex or not tex.inputs.get("Vector") or not tex.inputs["Vector"].is_linked:
        return 1.0
    scale = 1.0
    for n in _upstream(tex.inputs["Vector"]):
        if n.type == "MAPPING":
            sv = n.inputs["Scale"].default_value
            scale *= math.sqrt(max(1e-8, abs(float(sv[0]) * float(sv[1]))))
        elif n.type == "VECT_MATH" and n.operation == "MULTIPLY":
            for inp in n.inputs[:2]:
                if not inp.is_linked and inp.type == "VECTOR":
                    sv = inp.default_value
                    scale *= math.sqrt(max(1e-8, abs(float(sv[0]) * float(sv[1]))))
        elif n.type == "VECT_MATH" and n.operation == "SCALE":
            for inp in n.inputs:
                if not inp.is_linked and inp.type == "VALUE":
                    scale *= max(1e-8, abs(float(inp.default_value)))
    return scale


def _cloth_backlight_probe(bpy: Any, bmesh: Any, Vector: Any, Matrix: Any, BVHTree: Any, np: Any, obj: Any) -> float:
    """128px Cycles CPU counterfactual backlight transmittance probe (~0.2s)."""
    ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    ev_m = ev.to_mesh()
    pts = np.array([(obj.matrix_world @ v.co)[:] for v in ev_m.vertices], dtype=np.float64)
    bm = bmesh.new()
    bm.from_mesh(ev_m)
    bm.transform(obj.matrix_world)
    bvh = BVHTree.FromBMesh(bm)
    bm.free()
    ev.to_mesh_clear()
    if len(pts) < 3:
        return 0.0
    ctr = pts.mean(axis=0)
    _, _, vh = np.linalg.svd(pts - ctr, full_matrices=False)
    nrm, u_ax = Vector(vh[2]).normalized(), Vector(vh[0]).normalized()
    v_ax = nrm.cross(u_ax).normalized()
    rad = float(max(np.abs((pts - ctr) @ np.array(u_ax)).max(), np.abs((pts - ctr) @ np.array(v_ax)).max(), 0.2))
    tmp_s, tmp_w = bpy.data.scenes.new("_CA_Cloth"), bpy.data.worlds.new("_CA_World")
    card_m, card_mat = bpy.data.meshes.new("_CA_CardM"), bpy.data.materials.new("_CA_CardMat")
    cam_d, cloth_cp = bpy.data.cameras.new("_CA_CamD"), obj.copy()
    card_o, cam_o = bpy.data.objects.new("_CA_CardO", card_m), bpy.data.objects.new("_CA_CamO", cam_d)
    try:
        r, cy = tmp_s.render, tmp_s.cycles
        r.engine, cy.device, cy.samples, cy.use_denoising = "CYCLES", "CPU", 8, False
        cy.max_bounces, cy.diffuse_bounces, cy.transmission_bounces, cy.transparent_max_bounces = 4, 2, 4, 8
        r.resolution_x, r.resolution_y, r.resolution_percentage = 128, 128, 100
        r.image_settings.file_format, r.image_settings.color_depth = "OPEN_EXR", "32"
        if tmp_w.node_tree is None:
            tmp_w.use_nodes = True
        if bg := next((n for n in tmp_w.node_tree.nodes if n.type == "BACKGROUND"), None):
            bg.inputs[0].default_value, bg.inputs[1].default_value = (0, 0, 0, 1), 0.0
        tmp_s.world = tmp_w
        s, cp = rad * 3.0, Vector(ctr) - nrm * (rad * 1.2)
        card_m.from_pydata([cp + u_ax * du + v_ax * dv for du, dv in ((-s, -s), (s, -s), (s, s), (-s, s))], [], [(0, 1, 2, 3)])
        if card_mat.node_tree is None:
            card_mat.use_nodes = True
        card_mat.node_tree.nodes.clear()
        em = card_mat.node_tree.nodes.new("ShaderNodeEmission")
        em.inputs["Color"].default_value, em.inputs["Strength"].default_value = (1, 1, 1, 1), 10.0
        card_mat.node_tree.links.new(em.outputs[0], card_mat.node_tree.nodes.new("ShaderNodeOutputMaterial").inputs[0])
        card_m.materials.append(card_mat)
        cam_d.type, cam_d.ortho_scale = "ORTHO", rad * 2.4
        cam_o.location = Vector(ctr) + nrm * (rad * 2.5)
        cam_o.matrix_world = Matrix.Translation(cam_o.location) @ Matrix((u_ax, v_ax, nrm)).transposed().to_4x4()
        for o in (cloth_cp, card_o, cam_o):
            tmp_s.collection.objects.link(o)
        tmp_s.camera = cam_o
        n_px, ortho, rdir = 128, cam_d.ortho_scale, -nrm
        mask = np.array([[bvh.ray_cast(cam_o.location + u_ax * (((px + 0.5) / n_px - 0.5) * ortho) + v_ax * (((py + 0.5) / n_px - 0.5) * ortho), rdir)[0] is not None for px in range(n_px)] for py in range(n_px)], dtype=bool)
        inner = np.zeros_like(mask)
        inner[1:-1, 1:-1] = mask[1:-1, 1:-1] & mask[:-2, 1:-1] & mask[2:, 1:-1] & mask[1:-1, :-2] & mask[1:-1, 2:]
        use_mask = inner if inner.sum() >= 16 else mask
        with tempfile.TemporaryDirectory() as td:
            exr = str(Path(td) / "probe.exr")
            r.filepath = exr
            bpy.ops.render.render(write_still=True, scene=tmp_s.name)
            im = bpy.data.images.load(exr, check_existing=False)
            arr = np.empty(n_px * n_px * 4, dtype=np.float32)
            im.pixels.foreach_get(arr)
            bpy.data.images.remove(im)
        arr = arr.reshape((n_px, n_px, 4))
        body = ((0.2126 * arr[:, :, 0] + 0.7152 * arr[:, :, 1] + 0.0722 * arr[:, :, 2]) / 10.0)[use_mask]
        body = body[body < 0.90]
        return float(body.mean()) if body.size else 0.0
    finally:
        for o in (cloth_cp, card_o, cam_o):
            if o.name in bpy.data.objects:
                bpy.data.objects.remove(o, do_unlink=True)
        for coll, db in ((bpy.data.scenes, tmp_s), (bpy.data.worlds, tmp_w), (bpy.data.meshes, card_m), (bpy.data.materials, card_mat), (bpy.data.cameras, cam_d)):
            if db.name in coll:
                coll.remove(db)


def _run_blender_worker(args: argparse.Namespace) -> int:
    import bmesh, bpy  # type: ignore
    from bpy_extras.object_utils import world_to_camera_view  # type: ignore
    from mathutils import Matrix, Vector  # type: ignore
    from mathutils.bvhtree import BVHTree  # type: ignore
    import numpy as np

    t0 = time.perf_counter()
    priors = json.loads(Path(args.priors).read_text(encoding="utf-8"))
    bp = json.loads(Path(args.blueprint).read_text(encoding="utf-8")) if args.blueprint else {}
    checks = _parse_checks(args.checks)
    scene = bpy.context.scene
    cam = bpy.data.objects.get(args.camera) or scene.camera or next((o for o in scene.objects if o.type == "CAMERA"), None)

    failures: list[dict[str, Any]] = []
    metrics: dict[str, Any] = {}
    vis_meshes = [o for o in scene.objects if o.type == "MESH" and not o.hide_render and len(o.data.polygons) > 0]
    aabb_c: dict[str, tuple[Vector, Vector]] = {}
    bvh_c: dict[str, tuple[Any, list[Vector]]] = {}

    def aabb(o: Any) -> tuple[Vector, Vector]:
        if o.name not in aabb_c:
            pts = [o.matrix_world @ Vector(c) for c in o.bound_box]
            aabb_c[o.name] = (Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts))), Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts))))
        return aabb_c[o.name]

    def aabb_gap(a: tuple[Vector, Vector], b: tuple[Vector, Vector]) -> float:
        return math.sqrt(sum(max(0.0, a[0][i] - b[1][i], b[0][i] - a[1][i]) ** 2 for i in range(3)))

    def get_bvh(o: Any) -> tuple[Any, list[Vector]]:
        if o.name not in bvh_c:
            bm = bmesh.new()
            bm.from_mesh(o.data)
            bm.transform(o.matrix_world)
            bm.verts.ensure_lookup_table()
            bvh_c[o.name] = (BVHTree.FromBMesh(bm), [v.co.copy() for v in list(bm.verts)[:: max(1, len(bm.verts) // 300)]])
            bm.free()
        return bvh_c[o.name]

    def mesh_gap(a: Any, b: Any, max_d: float) -> float | None:
        aa, bb_box = aabb(a), aabb(b)
        if aabb_gap(aa, bb_box) > max_d:
            return None
        ba, pa = get_bvh(a)
        bb, pb = get_bvh(b)
        if ba.overlap(bb):
            return 0.0
        best = max_d + 1.0
        mid = Vector([0.5 * (max(aa[0][i], bb_box[0][i]) + min(aa[1][i], bb_box[1][i])) for i in range(3)])
        ha, hb = ba.find_nearest(mid, max_d), bb.find_nearest(mid, max_d)
        if ha[0] is not None and hb[0] is not None:
            best = min(best, ha[3] + hb[3])
        for pts, tree in ((pa, bb), (pb, ba)):
            for p in pts:
                if (h := tree.find_nearest(p, max_d))[0] is not None and h[3] < best:
                    best = h[3]
        return best if best <= max_d else None

    def select_objs(bp_key: str, inc: str, excl: str, min_dim: float = 3.0) -> list[Any]:
        if bp.get(bp_key):
            return [o for o in vis_meshes if o.name in bp[bp_key] or _match(o.name, bp[bp_key])]
        return [o for o in vis_meshes if max(o.dimensions) >= min_dim and not _match(o.name, excl) and _match(o.name, inc)]

    heroes = select_objs("hero_surfaces", r"roof.*deck|asphalt|ground|road|floor|pavement|deck|yard|brick|masonry|facade|loadbearingwall", r"^(city_|skyline|far_|crane_)|glaz|glass|sash|storeysbelow|below|filament|support|parapet")
    wets = select_objs("wet_surfaces", r"roof.*deck|asphalt|road|ground|pavement|deck|yard|street", r"^(city_|skyline|far_|crane_)|storeysbelow|below|parapet")

    # 1. TESSELLATION
    if "tessellation" in checks:
        hnames = {o.name for o in heroes}
        t_info: dict[str, Any] = {"hero_surfaces": [o.name for o in heroes], "uint8_height_maps": [], "ao_albedo": [], "double_relief": []}
        for o in heroes:
            mat = o.active_material or (o.data.materials[0] if o.data.materials else None)
            has_adapt = any(m.type == "SUBSURF" and m.show_render and getattr(m, "use_adaptive_subdivision", False) for m in o.modifiers)
            dm = getattr(mat, "displacement_method", "BUMP") if mat else "NONE"
            out_n = _cycles_output(mat)
            wired = bool(out_n and out_n.inputs.get("Displacement") and out_n.inputs["Displacement"].is_linked and any(n.type == "DISPLACEMENT" and n.inputs.get("Height") and n.inputs["Height"].is_linked for n in _upstream(out_n.inputs["Displacement"])))
            if not (has_adapt and dm in ("DISPLACEMENT", "BOTH") and wired):
                _block(failures, "tessellation", o.name, f"adaptive_subsurf={has_adapt} disp_method={dm} disp_wired={wired}", "adaptive_subsurf=True, DISPLACEMENT|BOTH, wired ShaderNodeDisplacement", "add SUBSURF(use_adaptive_subdivision=True) + wire 16-bit height via ShaderNodeDisplacement")

        mat_owners: dict[str, tuple[Any, str, bool]] = {}
        for o in vis_meshes:
            if max(o.dimensions) < 0.25 or _match(o.name, r"^(city_|skyline|far_)|spall|gravel|debris|pebble|chip"):
                continue
            for m in o.data.materials:
                if m and m.node_tree and (m.name not in mat_owners or (o.name in hnames and not mat_owners[m.name][2])):
                    mat_owners[m.name] = (m, o.name, o.name in hnames)

        u8_owner: dict[str, list[str]] = {}
        for mname, (mat, owner, is_hero) in mat_owners.items():
            out_n, bsdf = _cycles_output(mat), _primary_bsdf(mat)
            disp_imgs = {n.image.name: n.image for n in (_upstream(out_n.inputs["Displacement"]) if (out_n and out_n.inputs.get("Displacement") and out_n.inputs["Displacement"].is_linked) else []) if n.type == "TEX_IMAGE" and n.image}
            bump_imgs = {bn.image.name: bn.image for n in (_upstream(bsdf.inputs["Normal"]) if (is_hero and bsdf and bsdf.inputs.get("Normal") and bsdf.inputs["Normal"].is_linked) else []) if n.type == "BUMP" and n.inputs.get("Height") and n.inputs["Height"].is_linked for bn in _upstream(n.inputs["Height"]) if bn.type == "TEX_IMAGE" and bn.image and not _match(bn.image.name, r"pond|mask|paint")}
            for iname, im in {**disp_imgs, **bump_imgs}.items():
                if (not im.is_float) or im.depth < 16:
                    t_info["uint8_height_maps"].append({"object": owner, "image": iname, "depth": im.depth, "is_float": im.is_float})
                    if iname not in u8_owner.setdefault(owner, []):
                        u8_owner[owner].append(iname)
            if bsdf and bsdf.inputs.get("Base Color") and bsdf.inputs["Base Color"].is_linked:
                up_bc = _upstream(bsdf.inputs["Base Color"])
                if any(n.type == "AMBIENT_OCCLUSION" for n in up_bc):
                    t_info["ao_albedo"].append({"object": owner, "source": "ShaderNodeAmbientOcclusion"})
                    _block(failures, "tessellation", owner, f"ShaderNodeAmbientOcclusion -> Base Color ({mname})", "0 AO->albedo nodes", "remove AO->albedo multiply; let Cycles path-trace contact occlusion")
                elif is_hero and (ao_im := next((n.image.name for n in up_bc if n.type == "TEX_IMAGE" and n.image and _match(n.image.name, r"(^|[_\s\-/.])ao([_\s\-/.]|$)")), None)):
                    t_info["ao_albedo"].append({"object": owner, "source": ao_im})
                    _block(failures, "tessellation", owner, f"baked AO '{ao_im}' multiplied into Base Color", "no AO->albedo double-occlusion", "disconnect baked AO map from Base Color")
            if getattr(mat, "displacement_method", "BUMP") == "BOTH" and disp_imgs and bsdf and bsdf.inputs.get("Normal") and bsdf.inputs["Normal"].is_linked:
                if overlap := sorted(set(disp_imgs) & {n.image.name for n in _upstream(bsdf.inputs["Normal"]) if n.type == "TEX_IMAGE" and n.image}):
                    t_info["double_relief"].append({"object": owner, "images": overlap})
                    _block(failures, "tessellation", owner, f"method=BOTH double-wires '{overlap[0]}' into Normal", "single relief path", "set displacement_method='DISPLACEMENT' or unlink height->Normal")
        for owner, imgs in u8_owner.items():
            _block(failures, "tessellation", owner, f"uint8 height/disp map(s): {', '.join(imgs[:3])}", ">=16-bit PNG or 32-bit EXR", "replace 8-bit height maps with 16-bit PNG / 32-bit float EXR")
        metrics["tessellation"] = t_info

    # 2. WETNESS
    if "wetness" in checks:
        wp = priors["wetness"]
        w_info: dict[str, Any] = {"wet_surfaces": [o.name for o in wets], "shaders": []}
        for o in wets:
            bsdf = _primary_bsdf(o.active_material or (o.data.materials[0] if o.data.materials else None))
            if not bsdf:
                continue
            coat, rough = bsdf.inputs.get("Coat Weight"), bsdf.inputs.get("Roughness")
            c_lnk, c_val = bool(coat and coat.is_linked), float(coat.default_value) if coat else 0.0
            min_r = float(rough.default_value) if rough else 0.5
            if rough and rough.is_linked:
                vals: list[float] = []
                for n in _upstream(rough, skip_fac=True):
                    if n.type == "MAP_RANGE":
                        vals.extend([float(n.inputs[3].default_value), float(n.inputs[4].default_value)])
                    elif n.type == "VALUE":
                        vals.append(float(n.outputs[0].default_value))
                    elif n.type == "MATH" and n.operation == "MULTIPLY":
                        vals.extend(float(i.default_value) for i in n.inputs if not i.is_linked and 0.0 <= float(i.default_value) < float(wp["min_substrate_roughness"]))
                min_r = min(vals) if vals else 0.5
            w_info["shaders"].append({"object": o.name, "coat_linked": c_lnk, "coat_val": round(c_val, 3), "min_substrate_rough": round(min_r, 3)})
            if not (c_lnk or c_val > float(wp["min_coat_weight"])):
                _block(failures, "wetness", o.name, f"Coat Weight={c_val:.2f} (linked={c_lnk})", f">{wp['min_coat_weight']} driven water coat", "drive Principled Coat Weight + Coat Roughness (IOR 1.333) via blender_wet_surface.py")
            if min_r < float(wp["min_substrate_roughness"]):
                _block(failures, "wetness", o.name, f"substrate Roughness crushed to {min_r:.3f}", f">={wp['min_substrate_roughness']} porous substrate", f"keep substrate Roughness >={wp['min_substrate_roughness']} and shift wet sheen to Coat")
            cn_in = bsdf.inputs.get("Coat Normal")
            max_cb = float(wp.get("max_coat_bump_distance_m", 0.0045))
            if cn_in and cn_in.is_linked:
                for bn in _upstream(cn_in):
                    if bn.type == "BUMP" and "conformal" not in (bn.label or "").lower():
                        h_in = bn.inputs.get("Height")
                        h_imgs = [n.image.name for n in (_upstream(h_in) if (h_in and h_in.is_linked) else []) if n.type == "TEX_IMAGE" and n.image]
                        if any("coat_height" in im.lower() for im in h_imgs):
                            continue
                        bdist = float(bn.inputs["Distance"].default_value) if "Distance" in bn.inputs else 0.0
                        if bdist > max_cb:
                            _block(failures, "wetness", o.name, f"extra Coat Normal bump '{bn.name}' Distance={bdist*1000:.1f}mm", f"<={max_cb*1000:.1f}mm (avoid crinkled foil & EEVEE glitter)", "keep Coat Normal driven only by conformal coat_height + <=0.7mm pool ripple, or isolate EEVEE via target='EEVEE' output")

        hydro_p = Path(bp["hydrology_meta"]) if bp.get("hydrology_meta") else Path(args.blend).resolve().parent / "hydrology_meta.json"
        if hydro_p.is_file():
            pf = json.loads(hydro_p.read_text(encoding="utf-8")).get("pool_fraction")
            w_info["hydrology_meta"] = {"path": str(hydro_p), "pool_fraction": pf}
            lo, hi = wp["pool_fraction"]
            if pf is not None and not (lo <= float(pf) <= hi):
                _block(failures, "wetness", "hydrology_meta.json", f"pool_fraction={float(pf):.3f}", f"[{lo:.2f}, {hi:.2f}]", "retune hydrology pooling threshold to 3-18% band")

        if args.render and Path(args.render).is_file():
            im = bpy.data.images.load(str(Path(args.render).resolve()), check_existing=False)
            w_i, h_i = im.size[0], im.size[1]
            arr = np.empty(w_i * h_i * 4, dtype=np.float32)
            im.pixels.foreach_get(arr)
            bpy.data.images.remove(im)
            arr = arr.reshape((h_i, w_i, 4))[::-1, :, :3]
            x0f, y0f, x1f, y1f = bp.get("wet_roi", [0.10, 0.55, 0.90, 0.98])
            roi = arr[int(y0f * h_i) : int(y1f * h_i), int(x0f * w_i) : int(x1f * w_i)]
            rh, rw = roi.shape[:2]
            tw, th = min(480, rw), max(16, int(round(rh * min(480, rw) / max(1, rw))))
            rs = roi[np.ix_(np.linspace(0, rh - 1, th).astype(np.int32), np.linspace(0, rw - 1, tw).astype(np.int32))]
            luma = 0.2126 * rs[:, :, 0] + 0.7152 * rs[:, :, 1] + 0.0722 * rs[:, :, 2]
            thr = max(float(np.percentile(luma, 85)), 0.35)
            mask = luma >= thr
            mh, mw = mask.shape
            vis, sizes = np.zeros((mh, mw), dtype=bool), []
            for y in range(mh):
                for x in range(mw):
                    if mask[y, x] and not vis[y, x]:
                        q, vis[y, x], area = deque([(y, x)]), True, 0
                        while q:
                            cy, cx = q.popleft()
                            area += 1
                            for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                                if 0 <= ny < mh and 0 <= nx < mw and mask[ny, nx] and not vis[ny, nx]:
                                    vis[ny, nx] = True
                                    q.append((ny, nx))
                        sizes.append(area)
            lp = 100.0 * max(sizes) / mask.size if sizes else 0.0
            gf = float((mask[:, 1:] != mask[:, :-1]).sum() + (mask[1:, :] != mask[:-1, :]).sum()) / max(1.0, 4.0 * sum(sizes))
            w_info["render_roi"] = {"threshold": round(thr, 3), "glint_fragmentation": round(gf, 4), "largest_bright_blob_pct": round(lp, 2), "blobs": len(sizes)}
            if gf < float(wp["min_glint_fragmentation"]) or lp > float(wp["max_largest_bright_blob_pct"]):
                _block(failures, "wetness", Path(args.render).name, f"glint_frag={gf:.3f}, largest_blob={lp:.2f}%", f"glint_frag>={wp['min_glint_fragmentation']}, largest_blob<={wp['max_largest_bright_blob_pct']}%", "break smooth mirror pools with porous tarry aggregate normal + Coat hydrology")

            if args.eevee_render and Path(args.eevee_render).is_file():
                im_e = bpy.data.images.load(str(Path(args.eevee_render).resolve()), check_existing=False)
                we, he = im_e.size[0], im_e.size[1]
                arr_e = np.empty(we * he * 4, dtype=np.float32)
                im_e.pixels.foreach_get(arr_e)
                bpy.data.images.remove(im_e)
                arr_e = arr_e.reshape((he, we, 4))[::-1, :, :3]
                if arr_e.shape != arr.shape:
                    arr_e = arr_e[np.ix_(np.linspace(0, he - 1, h_i).astype(np.int32), np.linspace(0, we - 1, w_i).astype(np.int32))]

                def _sparkle_per_10k(rgb_roi: Any) -> float:
                    lum = np.clip(0.2126 * rgb_roi[:, :, 0] + 0.7152 * rgb_roi[:, :, 1] + 0.0722 * rgb_roi[:, :, 2], 0.0, 1.0)
                    p = np.pad(lum, 1, mode="edge")
                    nb = (p[:-2, :-2] + p[:-2, 1:-1] + p[:-2, 2:] + p[1:-1, :-2] + p[1:-1, 2:] + p[2:, :-2] + p[2:, 1:-1] + p[2:, 2:]) / 8.0
                    nb_max = np.maximum.reduce([p[:-2, :-2], p[:-2, 1:-1], p[:-2, 2:], p[1:-1, :-2], p[1:-1, 2:], p[2:, :-2], p[2:, 1:-1], p[2:, 2:]])
                    sp = (lum > 0.30) & ((lum - nb) > 0.10) & (lum >= nb_max)
                    return 10000.0 * float(sp.sum()) / max(1, lum.size)

                roi_e = arr_e[int(y0f * h_i) : int(y1f * h_i), int(x0f * w_i) : int(x1f * w_i)]
                whole_mae = float(np.abs(np.clip(arr, 0, 1) - np.clip(arr_e, 0, 1)).mean() * 255.0)
                deck_mae = float(np.abs(np.clip(roi, 0, 1) - np.clip(roi_e, 0, 1)).mean() * 255.0)
                sp_c, sp_e = _sparkle_per_10k(roi), _sparkle_per_10k(roi_e)
                sp_ratio = sp_e / max(sp_c, 1.0)
                w_info["eevee_parity"] = {
                    "whole_mae_255": round(whole_mae, 2), "deck_mae_255": round(deck_mae, 2),
                    "cycles_sparkles_10k": round(sp_c, 1), "eevee_sparkles_10k": round(sp_e, 1), "sparkle_ratio": round(sp_ratio, 2),
                }
                max_sr = float(wp.get("max_eevee_sparkle_ratio", 1.85))
                max_sp = float(wp.get("max_eevee_sparkles_per_10k", 65.0))
                max_dm = float(wp.get("max_eevee_deck_mae", 15.0))
                max_wm = float(wp.get("max_eevee_whole_mae", 14.0))
                if sp_ratio > max_sr or sp_e > max_sp:
                    _block(failures, "wetness", Path(args.eevee_render).name, f"EEVEE deck sparkle aliasing={sp_e:.1f}/10k ({sp_ratio:.2f}x Cycles {sp_c:.1f})", f"<={max_sp:.0f}/10k and <={max_sr:.2f}x Cycles", "wire dual target='CYCLES'/'EEVEE' outputs via blender_wet_surface.py with grazing/distance bump AA + Toksvig roughness broadening")
                if deck_mae > max_dm or whole_mae > max_wm:
                    _block(failures, "wetness", Path(args.eevee_render).name, f"Cycles-vs-EEVEE MAE whole={whole_mae:.2f}, deck={deck_mae:.2f} (/255)", f"whole<={max_wm:.1f}, deck<={max_dm:.1f}", "align EEVEE roughness/bump AA and lighting response to match Cycles deck")
        metrics["wetness"] = w_info

    # 3. CLOTH
    if "cloth" in checks:
        cp = priors["cloth"]["tattered_scrim"]
        c_objs = select_objs("cloth_meshes", r"(^wind_|cloth|rag|tarp|banner|scrim|canvas|sail|ripstop|curtain|drape)", r"^(city_|skyline|far_)|lacing|tie|knot|fray|ring|hook|rail|post|frame", min_dim=0.05)
        c_info: list[dict[str, Any]] = []
        for o in c_objs:
            rec: dict[str, Any] = {"object": o.name, "verts": len(o.data.vertices)}
            if bad_sol := [m for m in o.modifiers if m.type == "SOLIDIFY" and m.show_render and abs(m.thickness) > float(cp["max_solidify_mm"]) / 1000.0]:
                rec["solidify_mm"] = round(abs(bad_sol[0].thickness) * 1000.0, 2)
                _block(failures, "cloth", o.name, f"SOLIDIFY={rec['solidify_mm']:.2f}mm", f"<={cp['max_solidify_mm']}mm single-ply", "remove SOLIDIFY (or set <=0.3mm)")
            else:
                bm = bmesh.new()
                bm.from_mesh(o.data)
                bm.transform(o.matrix_world)
                bm.normal_update()
                bm.verts.ensure_lookup_table()
                bv = BVHTree.FromBMesh(bm)
                samp = list(bm.verts)[:: max(1, len(bm.verts) // 300)]
                dists = [h[3] * 1000.0 for v in samp if v.normal.length > 1e-6 and (h := bv.ray_cast(v.co - v.normal * 0.00015, -v.normal, 0.0055))[0] is not None and 0.0004 <= h[3] <= 0.0050 and h[1].dot(v.normal) < -0.5]
                bm.free()
                if (pf := len(dists) / max(1, len(samp))) >= 0.30:
                    rec["applied_shell_mm"] = round(float(np.median(dists)), 2)
                    _block(failures, "cloth", o.name, f"applied double-wall shell={rec['applied_shell_mm']:.2f}mm ({100*pf:.0f}% verts)", f"<={cp['max_solidify_mm']}mm single-ply", "strip inner solidify shell to single-sided sheet")

            has_uv = len(o.data.uv_layers) > 0 and bool(uvd := o.data.uv_layers.active.data) and ((max(d.uv[0] for d in uvd) - min(d.uv[0] for d in uvd)) * (max(d.uv[1] for d in uvd) - min(d.uv[1] for d in uvd)) > 1e-6)
            rec["has_uv"] = has_uv
            if cp.get("require_uv", True) and not has_uv:
                _block(failures, "cloth", o.name, "uv_layers=0", "valid UV map", "unwrap cloth UVs before sim/shading")

            tmass: float | None = None
            if cmod := next((m for m in o.modifiers if m.type == "CLOTH"), None):
                tmass = float(cmod.settings.mass) * len(o.data.vertices)
            elif "cloth_meta" in o:
                meta = json.loads(o["cloth_meta"]) if isinstance(o["cloth_meta"], str) else dict(o["cloth_meta"])
                tmass = float(meta["total_mass_kg"]) if "total_mass_kg" in meta else (float(meta["mass_per_vert"]) * len(o.data.vertices) if "mass_per_vert" in meta else None)
            elif "mass_per_vert" in o:
                tmass = float(o["mass_per_vert"]) * len(o.data.vertices)
            rec["total_mass_kg"] = round(tmass, 3) if tmass is not None else None
            if tmass is not None and tmass > float(cp["hard_mass_limit_kg"]):
                _block(failures, "cloth", o.name, f"total_mass={tmass:.1f}kg ({len(o.data.vertices)} verts)", f"<={cp['hard_mass_limit_kg']}kg", f"set cloth.settings.mass={float(cp['max_total_mass_kg'])/max(1,len(o.data.vertices)):.5f} kg/vert")

            mat = o.active_material or (o.data.materials[0] if o.data.materials else None)
            out_n, bsdf = _cycles_output(mat), _primary_bsdf(mat)
            sn = _upstream(out_n.inputs["Surface"]) if (out_n and out_n.inputs.get("Surface") and out_n.inputs["Surface"].is_linked) else []
            has_tr = any(n.type == "BSDF_TRANSLUCENT" for n in sn) or bool(bsdf and (tw := bsdf.inputs.get("Transmission Weight")) and (tw.is_linked or float(tw.default_value) > 0.08))
            has_al = any(n.type == "BSDF_TRANSPARENT" for n in sn) or bool(bsdf and (al := bsdf.inputs.get("Alpha")) and (al.is_linked or float(al.default_value) < 0.98))
            rec["has_translucent"], rec["has_weave_alpha"] = has_tr, has_al
            if not (has_tr and has_al):
                _block(failures, "cloth", o.name, f"translucent={has_tr} weave_alpha={has_al}", "BSDF_TRANSLUCENT + weave Alpha/BSDF_TRANSPARENT", "add BSDF_TRANSLUCENT mix + weave Alpha on single-ply cloth shader")

            mt = _cloth_backlight_probe(bpy, bmesh, Vector, Matrix, BVHTree, np, o)
            rec["backlight_transmittance"] = round(mt, 4)
            if mt < float(cp["hard_backlight_transmittance"]):
                _block(failures, "cloth", o.name, f"backlight_transmittance={mt:.4f} (opaque)", f">={cp['hard_backlight_transmittance']}", "increase BSDF_TRANSLUCENT mix (~0.25-0.45) and strip solidify shell")
            c_info.append(rec)
        metrics["cloth"] = c_info

    # 4. MECHANISM
    if "mechanism" in checks:
        mp = priors["mechanisms"]["semi_gantry_crane"]
        max_gm = float(mp["max_contact_gap_mm"]) / 1000.0
        chains = bp.get("structural_chains")
        crane_pats = [p for ch in (chains if isinstance(chains, list) else []) for p in ch.get("objects", [])]
        crane_objs = [o for o in vis_meshes if (o.name in crane_pats or _match(o.name, crane_pats))] if crane_pats else [o for o in vis_meshes if _match(o.name, r"^crane_|gantry|hoist")]
        m_info: dict[str, Any] = {"crane_objects": len(crane_objs)}
        if crane_objs:
            b_cands = [o for o in crane_objs if not _match(o.name, r"runway|rail|track|col|column|pilaster|stanchion|leg|tower|outrigger|foundation")] or crane_objs
            bridge = max(b_cands, key=lambda o: max(aabb(o)[1].x - aabb(o)[0].x, aabb(o)[1].y - aabb(o)[0].y))
            b_min, b_max = aabb(bridge)
            s_ax = 0 if (b_max.x - b_min.x) >= (b_max.y - b_min.y) else 1
            t_ax = 1 - s_ax
            s_lo, s_hi = b_min[s_ax], b_max[s_ax]
            s_len, carriage = max(0.1, s_hi - s_lo), max(0.5, b_max[t_ax] - b_min[t_ax])
            m_info.update({"bridge": bridge.name, "span_m": round(s_len, 2)})

            struct_objs = list(crane_objs) + [o for o in vis_meshes if o not in crane_objs and not _match(o.name, r"^(city_|skyline|far_)") and _match(o.name, r"deck|floor|slab|foundation|outrigger|runway|rail|track|col|column|pilaster|stanchion|pier|wall|facade|masonry|brick")]
            adj: dict[str, list[str]] = {o.name: [] for o in struct_objs}
            for i in range(len(struct_objs)):
                for j in range(i + 1, len(struct_objs)):
                    if mesh_gap(struct_objs[i], struct_objs[j], max_gm) is not None:
                        adj[struct_objs[i].name].append(struct_objs[j].name)
                        adj[struct_objs[j].name].append(struct_objs[i].name)

            by_n = {o.name: o for o in struct_objs}
            prohib = "|".join(mp["prohibited_direct_mounts"])
            is_wall = lambda o: _match(o.name, prohib + "|loadbearingwall") or any(m and _match(m.name, prohib) for m in o.data.materials)
            is_slab = lambda o: _match(o.name, r"deck|floor|slab|foundation|outrigger") and aabb(o)[0].z <= 0.15
            is_trim = lambda n: _match(n, r"spandrel|facade|trim")
            span_set = {o.name for o in crane_objs if (aabb(o)[1][s_ax] - aabb(o)[0][s_ax]) > 0.65 * s_len}
            a_seeds = [o.name for o in struct_objs if o.name not in span_set and not is_wall(o) and not is_trim(o.name) and aabb(o)[0][s_ax] < s_lo + 0.22 * s_len and any(nb in span_set for nb in adj[o.name])]
            b_seeds = [o.name for o in struct_objs if o.name not in span_set and not is_wall(o) and not is_trim(o.name) and aabb(o)[1][s_ax] > s_hi - 0.22 * s_len and any(nb in span_set for nb in adj[o.name])]

            def trace_slab(seeds: list[str]) -> tuple[bool, set[str], list[str]]:
                vis_s, bhits, q, grd = set(), [], deque(seeds), False
                while q:
                    cur = q.popleft()
                    if cur in vis_s:
                        continue
                    vis_s.add(cur)
                    co = by_n[cur]
                    if aabb(co)[0].z <= 0.15:
                        grd = True
                        if is_slab(co):
                            continue
                    for nb in adj[cur]:
                        if nb in span_set or nb in vis_s or is_trim(nb):
                            continue
                        if is_wall(by_n[nb]):
                            bhits.append(f"{cur}->{nb}")
                            continue
                        q.append(nb)
                return grd, vis_s, bhits

            a_ok, a_nodes, a_br = trace_slab(a_seeds)
            b_ok, b_nodes, b_br = trace_slab(b_seeds)
            m_info["end_a"] = {"grounded_to_slab": a_ok, "chain": sorted(a_nodes)[:8], "brick_mounts": a_br[:4]}
            m_info["end_b"] = {"grounded_to_slab": b_ok, "chain": sorted(b_nodes)[:8], "brick_mounts": b_br[:4]}
            if not a_ok or not b_ok:
                miss = "End-A (wall side)" if not a_ok else "End-B (yard side)"
                _block(failures, "mechanism", bridge.name, f"broken load path on {miss} (end_a_slab={a_ok}, end_b_slab={b_ok})", "continuous structural path to Z=0 slab on BOTH ends", "add structural columns under elevated runway down to Z=0 slab")
            if a_br or b_br:
                hit = (a_br + b_br)[0]
                _block(failures, "mechanism", hit.split("->")[0], f"direct crane mount on masonry/cladding ({hit})", f"no direct mount on {mp['prohibited_direct_mounts']}", "support crane on independent steel runway beam + columns to slab")

            if bp.get("crane_type", "semi_gantry") not in ("fixed_portal", "cantilever"):
                conn = a_nodes | b_nodes
                rex = r"handrail|cabrail|guardrail|piperail|stair|gallery|bay04|shutter|sill|fence"
                erails = [by_n[n] for n in conn if _match(n, r"runway|rail|track") and not _match(n, rex) and aabb(by_n[n])[0].z >= 2.0 and (aabb(by_n[n])[1][t_ax] - aabb(by_n[n])[0][t_ax]) >= max(float(mp["min_rail_overhang_ratio"]) * carriage, aabb(by_n[n])[1][s_ax] - aabb(by_n[n])[0][s_ax])]
                rcols = [by_n[n] for n in conn if _match(n, r"col|column|pilaster|stanchion") and not _match(n, r"gallery|stair") and aabb(by_n[n])[0].z <= 0.15]
                grails = [by_n[n] for n in conn if _match(n, r"rail|track") and not _match(n, rex) and aabb(by_n[n])[0].z <= 0.35]
                m_info.update({"elevated_runway_rails": [o.name for o in erails], "runway_columns": [o.name for o in rcols], "ground_rails": [o.name for o in grails]})
                if not erails:
                    _block(failures, "mechanism", bridge.name, f"elevated_runway_rail=0 (carriage={carriage:.2f}m)", f">=1 connected elevated *Runway*/*Rail* (>={mp['min_rail_overhang_ratio']}x carriage)", "add elevated steel runway beam + rail along travel axis")
                if not rcols:
                    _block(failures, "mechanism", bridge.name, "runway_columns=0 to Z=0 slab", "connected *Col*/*Column*/*Pilaster* to slab", "add steel I-beam columns under elevated runway to Z=0 slab")
                if not grails and len(erails) < 2:
                    _block(failures, "mechanism", bridge.name, "ground_rail=0 under yard leg", "connected ground *Rail*/*Track* (Z<=0.35m)", "add ground runway rail + flanged bogie wheels on yard deck")

                if erails:
                    er_min_t = min(aabb(o)[0][t_ax] for o in erails)
                    er_max_t = max(aabb(o)[1][t_ax] for o in erails)
                    er_len = er_max_t - er_min_t
                    er_s_ctr = 0.5 * (min(aabb(o)[0][s_ax] for o in erails) + max(aabb(o)[1][s_ax] for o in erails))
                    deck_depth_t = max((aabb(o)[1][t_ax] - aabb(o)[0][t_ax] for o in wets), default=0.0)
                    min_frac = float(mp.get("min_runway_span_ratio_of_deck", 0.42))
                    m_info["elevated_runway_len_m"] = round(er_len, 2)
                    m_info["deck_depth_travel_m"] = round(deck_depth_t, 2)
                    if deck_depth_t > 12.0 and er_len < min_frac * deck_depth_t:
                        _block(failures, "mechanism", erails[0].name, f"elevated runway length={er_len:.2f}m ({100*er_len/deck_depth_t:.1f}% of {deck_depth_t:.1f}m deck — short stub)", f">={100*min_frac:.0f}% of deck ({min_frac*deck_depth_t:.1f}m)", "extend steel runway beam + rail (and paired ground rail) along full yard travel span with additional columns")
                    if grails:
                        gr_len = max(aabb(o)[1][t_ax] for o in grails) - min(aabb(o)[0][t_ax] for o in grails)
                        m_info["ground_rail_len_m"] = round(gr_len, 2)
                        parity = min(er_len, gr_len) / max(er_len, gr_len, 1e-6)
                        if parity < float(mp.get("min_rail_length_parity", 0.85)):
                            _block(failures, "mechanism", erails[0].name, f"runway/ground rail length mismatch ({er_len:.2f}m vs {gr_len:.2f}m, ratio={parity:.2f})", f">={mp.get('min_rail_length_parity', 0.85):.2f}", "match elevated runway rail and ground rail lengths")
                    if rcols:
                        min_cw = float(mp.get("min_proud_column_width_m", 0.20))
                        max_off = float(mp.get("max_column_runway_offset_m", 0.35))
                        proud_cols = []
                        col_diags = []
                        for co in rcols:
                            cmn, cmx = aabb(co)
                            z_mid = 0.5 * (cmn.z + cmx.z)
                            me_c = co.data
                            mw_c = co.matrix_world
                            pts_mid = []
                            for ed in me_c.edges:
                                p0 = mw_c @ me_c.vertices[ed.vertices[0]].co
                                p1 = mw_c @ me_c.vertices[ed.vertices[1]].co
                                if (p0.z - z_mid) * (p1.z - z_mid) <= 0.0 and abs(p1.z - p0.z) > 1e-6:
                                    t = (z_mid - p0.z) / (p1.z - p0.z)
                                    pts_mid.append(p0.lerp(p1, t))
                            if pts_mid:
                                xs_m = [p[s_ax] for p in pts_mid]
                                yt_m = [p[t_ax] for p in pts_mid]
                                w_s, w_t = max(xs_m) - min(xs_m), max(yt_m) - min(yt_m)
                                c_s = 0.5 * (min(xs_m) + max(xs_m))
                            else:
                                w_s, w_t = cmx[s_ax] - cmn[s_ax], cmx[t_ax] - cmn[t_ax]
                                c_s = 0.5 * (cmn[s_ax] + cmx[s_ax])
                            off = abs(c_s - er_s_ctr)
                            col_diags.append({"name": co.name, "mid_section_m": [round(w_s, 3), round(w_t, 3)], "runway_offset_m": round(off, 3)})
                            if w_s >= min_cw and w_t >= min_cw and off <= max_off:
                                proud_cols.append(co.name)
                        m_info["column_load_alignment"] = col_diags
                        if not proud_cols:
                            best_d = min(col_diags, key=lambda d: d["runway_offset_m"])
                            _block(failures, "mechanism", best_d["name"], f"no proud wide-flange column aligned under runway (best {best_d['name']}: section={best_d['mid_section_m']}m, offset={best_d['runway_offset_m']}m from runway)", f"section>={min_cw:.2f}m and centerline offset<={max_off:.2f}m", "place heavy wide-flange steel H-columns directly on-axis beneath the steel runway girder down to Z=0 slab")

            for dof in bp.get("dof", []):
                ax = {"x": 0, "y": 1, "z": 2}[str(dof.get("axis", "Y")).lower()]
                lo_d, hi_d = float(dof.get("min_delta_m", -2.0)), float(dof.get("max_delta_m", 2.0))
                moving = [o for o in vis_meshes if _match(o.name, dof.get("object_pattern", r"^Crane_"))]
                ign = dof.get("ignore", [])
                statics = [o for o in vis_meshes if o not in moving and not _match(o.name, r"^(city_|skyline|far_)|deck|floor|runway|rail|track") and (not ign or not _match(o.name, ign))]
                hit_dof = None
                for sd in [float(x) for x in np.linspace(lo_d, hi_d, 7) if abs(x) >= 1e-4]:
                    sh = Vector((sd if ax == 0 else 0.0, sd if ax == 1 else 0.0, sd if ax == 2 else 0.0))
                    for mo in moving:
                        sa = (aabb(mo)[0] + sh, aabb(mo)[1] + sh)
                        for so in statics:
                            if aabb_gap(sa, aabb(so)) <= 0.0:
                                bm = bmesh.new()
                                bm.from_mesh(mo.data)
                                bm.transform(Matrix.Translation(sh) @ mo.matrix_world)
                                ov = BVHTree.FromBMesh(bm).overlap(get_bvh(so)[0])
                                bm.free()
                                if ov:
                                    hit_dof = (mo.name, so.name, sd)
                                    break
                        if hit_dof:
                            break
                    if hit_dof:
                        _block(failures, "mechanism", hit_dof[0], f"DOF collision at {hit_dof[2]:+.2f}m with {hit_dof[1]}", f"clear envelope [{lo_d:+.1f}, {hi_d:+.1f}]m", f"reposition {hit_dof[1]} or shorten crane travel stops")
                        break
        metrics["mechanism"] = m_info

    # 5. DONORS
    if "donors" in checks:
        op, def_a, def_g = priors["objects"], float(priors["objects"]["default_donor"]["max_aniso_scale"]), float(priors["objects"]["default_donor"]["max_ground_gap_mm"])
        raw_d = (
            [o for o in vis_meshes if o.name in bp["hero_donors"] or _match(o.name, bp["hero_donors"])]
            if bp.get("hero_donors")
            else [o for o in vis_meshes if max(o.dimensions) >= 0.15 and not _match(o.name, r"spall|gravel|debris|chip|pebble|rock|^(city_|skyline|far_|crane_)") and (o.get("source_cc0") is not None or _match(o.name, r"jersey|barrier|barrel|drum|crate|case_|generator|genset|aircon|hvac|compressor|pallet|sack|manhole|floodlight|sconce|tool_cart|rack"))]
        )
        grp: dict[tuple[str, int, int, int], Any] = {}
        for o in raw_d:
            k = (re.sub(r"\.\d+$", "", o.name), round(o.location.x * 10), round(o.location.y * 10), round(o.location.z * 10))
            if k not in grp or len(o.data.vertices) > len(grp[k].data.vertices):
                grp[k] = o
        donors = sorted(grp.values(), key=lambda x: x.name)
        d_info: dict[str, Any] = {"checked_donors": len(donors), "distorted": [], "ungrounded": [], "uv_pitch": []}
        agrp: dict[tuple[str, str, float], list[tuple[str, float, float, float, float, float]]] = {}

        for o in donors:
            sx, sy, sz = abs(o.scale.x), abs(o.scale.y), abs(o.scale.z)
            aniso = max(sx, sy, sz) / max(1e-6, min(sx, sy, sz))
            cname, lim = next(((k, float(v.get("max_aniso_scale", def_a))) for k, v in op.items() if isinstance(v, dict) and v.get("patterns") and _match(o.name, v["patterns"])), ("default_donor", def_a))
            if aniso > lim:
                d_info["distorted"].append({"object": o.name, "class": cname, "aniso": round(aniso, 2), "scale": [round(sx, 3), round(sy, 3), round(sz, 3)]})
                agrp.setdefault((re.sub(r"\.\d+$", "", o.name), cname, round(aniso, 2)), []).append((o.name, sx, sy, sz, aniso, lim))

            if not _match(o.name, r"aircon|hvac|sconce|camera|power_box|fluorescent|lamp|light|pipe|wheel|tread|grating|manhole|ammo|rack|cart"):
                mn, mx = aabb(o)
                if -0.08 <= mn.z <= 0.25:
                    sups = [s for s in vis_meshes if s is not o and not _match(s.name, r"^(city_|skyline|far_)") and aabb(s)[0].x <= mx.x + 0.05 and aabb(s)[1].x >= mn.x - 0.05 and aabb(s)[0].y <= mx.y + 0.05 and aabb(s)[1].y >= mn.y - 0.05 and aabb(s)[0].z <= mn.z + 0.05]
                    bpts = [o.matrix_world @ v.co for v in o.data.vertices]
                    low = [p for p in bpts if p.z <= mn.z + 0.025]
                    probe_pts = low[:: max(1, len(low) // 16)] if low else [Vector((0.5 * (mn.x + mx.x), 0.5 * (mn.y + mx.y), mn.z))]
                    gaps = [p.z - h[0].z for p in probe_pts for sup in sups if (h := get_bvh(sup)[0].ray_cast(Vector((p.x, p.y, p.z + 0.05)), Vector((0, 0, -1)), 1.0))[0] is not None]
                    gap_mm = (min(gaps) if gaps else mn.z) * 1000.0
                    if gap_mm > def_g:
                        d_info["ungrounded"].append({"object": o.name, "gap_mm": round(gap_mm, 1)})
                        _block(failures, "donors", o.name, f"ground_gap=+{gap_mm:.1f}mm above support", f"<={def_g:.1f}mm", f"translate Z by -{gap_mm/1000.0:.4f}m flush to deck/support")

        for (_, cname, _), items in sorted(agrp.items()):
            n0, sx, sy, sz, aniso, lim = items[0]
            lbl = f"{n0} (x{len(items)})" if len(items) > 1 else n0
            _block(failures, "donors", lbl, f"aniso_scale={aniso:.2f}x ({sx:.2f},{sy:.2f},{sz:.2f})", f"<={lim:.2f}x ({cname})", f"set uniform scale ~{(sx*sy*sz)**(1/3):.2f}x (corrective {1.0/aniso:.2f}x on stretched axis)")

        uvp = priors["uv_pitch_m"]
        for o in heroes:
            if not o.data.uv_layers or (jac := _uv_jacobian(o, np)) is None:
                continue
            uv_sc = _albedo_uv_scale(o.active_material or (o.data.materials[0] if o.data.materials else None))
            pitch = jac / max(1e-5, uv_sc)
            band, scls = (uvp["asphalt_tile_m"], "asphalt_tile_m") if _match(o.name, r"deck|asphalt|road|pavement|ground|yard") else (uvp["brick_tile_m"], "brick_tile_m") if _match(o.name, r"brick|masonry|wall|facade") else (uvp["concrete_tile_m"], "concrete_tile_m") if _match(o.name, r"concrete|pier|kerb") else (None, None)
            d_info["uv_pitch"].append({"object": o.name, "class": scls, "pitch_m": round(pitch, 2), "jacobian": round(jac, 3), "shader_uv_scale": round(uv_sc, 3)})
            if band and not (band[0] <= pitch <= band[1]):
                _block(failures, "donors", o.name, f"uv_tile_pitch={pitch:.2f}m ({scls})", f"[{band[0]:.2f}, {band[1]:.2f}]m", f"multiply shader UV scale by {pitch/(0.5*(band[0]+band[1])):.2f}x")
        metrics["donors"] = d_info

    # 6. SKYLINE
    if "skyline" in checks:
        sp = priors["skyline"]
        if sky_spz := bp.get("skyline_spz"):
            ok = Path(sky_spz).is_file() or (Path(args.blend).resolve().parent / sky_spz).is_file()
            metrics["skyline"] = {"mode": "3dgs_spz", "path": sky_spz, "exists": ok}
            if not ok:
                _block(failures, "skyline", str(sky_spz), "registered .spz missing", "existing .spz", "provide valid .spz path")
        else:
            cam_p = cam.matrix_world.translation if cam else Vector((0, 0, 0))
            h_boxes = [aabb(h) for h in vis_meshes if _match(h.name, r"windowlight|curtainwall|mullion")]
            sky_vis, bare = [], []
            for o in vis_meshes:
                if _match(o.name, r"windowlight|curtainwall|roofplant|mullion"):
                    continue
                mn, mx = aabb(o)
                ctr = 0.5 * (mn + mx)
                dist = (ctr - cam_p).length
                if not (_match(o.name, r"^city_|skyline|far_|horizon|distant") or (dist > float(sp["min_far_distance_m"]) and (mx.z - mn.z) >= 8.0)):
                    continue
                if cam is not None and not any(-0.05 <= (p := world_to_camera_view(scene, cam, c)).x <= 1.05 and -0.05 <= p.y <= 1.05 and p.z > 0 for c in ([o.matrix_world @ Vector(c) for c in o.bound_box] + [ctr])):
                    continue
                tris = sum(max(0, len(poly.vertices) - 2) for poly in o.data.polygons)
                tex_px = max((min(n.image.size[0], n.image.size[1]) for m in o.data.materials if m and m.node_tree for n in m.node_tree.nodes if n.type == "TEX_IMAGE" and n.image and n.image.size[0] > 0), default=0)
                is_bare = tris < int(sp["min_bare_box_tris"]) and tex_px < int(sp["min_facade_tex_px"]) and not any(aabb_gap((mn, mx), hb) <= 0.5 for hb in h_boxes)
                rec = {"object": o.name, "tris": tris, "tex_px": tex_px, "dist_m": round(dist, 1), "bare": is_bare}
                sky_vis.append(rec)
                if is_bare:
                    bare.append(rec)
            bf = len(bare) / max(1, len(sky_vis))
            metrics["skyline"] = {"mode": "mesh", "visible_count": len(sky_vis), "bare_count": len(bare), "bare_fraction": round(bf, 3), "bare_sample": [b["object"] for b in bare[:6]]}
            if bare and (len(bare) > int(sp["max_bare_cluster_count"]) or bf > float(sp["max_bare_cluster_fraction"])):
                lbl = ", ".join(b["object"] for b in bare[:3]) + (f" (+{len(bare)-3} more)" if len(bare) > 3 else "")
                _block(failures, "skyline", lbl, f"{len(bare)}/{len(sky_vis)} visible buildings are bare boxes (<{sp['min_bare_box_tris']} tris, {bare[0]['tex_px']}px tex)", f">={sp['min_bare_box_tris']} tris + mullions OR >={sp['min_facade_tex_px']}px tex OR .spz", "replace bare boxes with textured/articulated mid-rise donors or .spz 3DGS skyline")

    # 7. CRISPNESS / MICRO-CONTRAST & EEVEE SHARPNESS/RIDGE LOCK (full native matched resolution!)
    if "crispness" in checks and args.render and Path(args.render).is_file() and ((args.ref and Path(args.ref).is_file()) or (args.champion_render and Path(args.champion_render).is_file())):
        crp = priors.get("crispness", {})

        def _bilinear_resize(arr2d: Any, th: int, tw: int) -> Any:
            h0, w0 = arr2d.shape
            if (h0, w0) == (th, tw):
                return arr2d
            y = np.linspace(0.0, h0 - 1.0, th, dtype=np.float32)
            x = np.linspace(0.0, w0 - 1.0, tw, dtype=np.float32)
            y0, x0 = np.floor(y).astype(np.int32), np.floor(x).astype(np.int32)
            y1, x1 = np.minimum(y0 + 1, h0 - 1), np.minimum(x0 + 1, w0 - 1)
            wy, wx = (y - y0)[:, None], (x - x0)[None, :]
            return ((1.0 - wy) * ((1.0 - wx) * arr2d[y0[:, None], x0[None, :]] + wx * arr2d[y0[:, None], x1[None, :]]) +
                    wy * ((1.0 - wx) * arr2d[y1[:, None], x0[None, :]] + wx * arr2d[y1[:, None], x1[None, :]])).astype(np.float32)

        def _load_srgb_luma(img_path: str, target_hw: tuple[int, int] | None = None) -> Any:
            im_c = bpy.data.images.load(str(Path(img_path).resolve()), check_existing=False)
            wi, hi = im_c.size[0], im_c.size[1]
            raw = np.empty(wi * hi * 4, dtype=np.float32)
            im_c.pixels.foreach_get(raw)
            bpy.data.images.remove(im_c)
            rgb = np.clip(raw.reshape((hi, wi, 4))[::-1, :, :3], 0.0, 1.0)
            srgb = np.where(rgb <= 0.0031308, rgb * 12.92, 1.055 * np.power(np.maximum(rgb, 1e-8), 1.0 / 2.4) - 0.055)
            luma = (255.0 * (0.2126 * srgb[:, :, 0] + 0.7152 * srgb[:, :, 1] + 0.0722 * srgb[:, :, 2])).astype(np.float32)
            return _bilinear_resize(luma, target_hw[0], target_hw[1]) if target_hw else luma

        def _crisp_stats(g: Any) -> dict[str, Any]:
            p = np.pad(g, 1, mode="edge")
            gx = (-p[:-2, :-2] + p[:-2, 2:] - 2.0 * p[1:-1, :-2] + 2.0 * p[1:-1, 2:] - p[2:, :-2] + p[2:, 2:]) / 4.0
            gy = (-p[:-2, :-2] - 2.0 * p[:-2, 1:-1] - p[:-2, 2:] + p[2:, :-2] + 2.0 * p[2:, 1:-1] + p[2:, 2:]) / 4.0
            mag = np.hypot(gx, gy)
            # 7x7 local RMS micro-contrast at matched full native resolution (matches 1:1 visual audit!)
            r = 3
            pg = np.pad(g, r, mode="edge")
            cs = np.cumsum(np.pad(pg, ((1, 0), (0, 0)), mode="constant"), axis=0)
            v_mean = (cs[2 * r + 1 :, :] - cs[: -2 * r - 1, :]) / (2 * r + 1)
            cs2 = np.cumsum(np.pad(v_mean, ((0, 0), (1, 0)), mode="constant"), axis=1)
            mu = (cs2[:, 2 * r + 1 :] - cs2[:, : -2 * r - 1]) / (2 * r + 1)
            pg2 = pg * pg
            csq = np.cumsum(np.pad(pg2, ((1, 0), (0, 0)), mode="constant"), axis=0)
            v_sq = (csq[2 * r + 1 :, :] - csq[: -2 * r - 1, :]) / (2 * r + 1)
            csq2 = np.cumsum(np.pad(v_sq, ((0, 0), (1, 0)), mode="constant"), axis=1)
            mu2 = (csq2[:, 2 * r + 1 :] - csq2[:, : -2 * r - 1]) / (2 * r + 1)
            lrms_map = np.sqrt(np.maximum(0.0, mu2 - mu * mu))
            h_g, w_g = g.shape
            # Sky-excluded non-sky surface Sobel & 7x7 local RMS (scene-agnostic: works on any framing!)
            # High luma floor (>182 in encoded luma) ensures flat blurred midtone surfaces cannot disguise themselves as sky
            sky_mask = np.zeros((h_g, w_g), dtype=bool)
            sky_mask[: int(0.58 * h_g), :] = (g[: int(0.58 * h_g), :] > 182.0) & (lrms_map[: int(0.58 * h_g), :] < 6.0)
            nonsky = ~sky_mask
            ns_grad = float(mag[nonsky].mean()) if nonsky.any() else float(mag.mean())
            ns_lrms = float(lrms_map[nonsky].mean()) if nonsky.any() else float(lrms_map.mean())
            # Scene-agnostic 3x3 spatial grid non-sky sharpness (catches localized muddying anywhere in frame)
            r_names, c_names = ("top", "mid", "bottom"), ("left", "center", "right")
            grid_cells: list[dict[str, Any]] = []
            for gr in range(3):
                y0, y1 = int(round(gr * h_g / 3)), int(round((gr + 1) * h_g / 3))
                for gc in range(3):
                    x0, x1 = int(round(gc * w_g / 3)), int(round((gc + 1) * w_g / 3))
                    c_ns = nonsky[y0:y1, x0:x1]
                    ns_frac = float(c_ns.mean()) if c_ns.size else 0.0
                    c_mag = float(mag[y0:y1, x0:x1][c_ns].mean()) if c_ns.any() else 0.0
                    c_lrms = float(lrms_map[y0:y1, x0:x1][c_ns].mean()) if c_ns.any() else 0.0
                    grid_cells.append({
                        "region": f"{r_names[gr]}-{c_names[gc]}",
                        "nonsky_frac": round(ns_frac, 3),
                        "grad": round(c_mag, 2),
                        "lrms": round(c_lrms, 2),
                    })
            return {
                "grad": round(ns_grad, 2),
                "lrms": round(ns_lrms, 2),
                "whole_grad": round(float(mag.mean()), 2),
                "sky_pct": round(100.0 * float(sky_mask.mean()), 1),
                "grid_3x3": grid_cells,
                "_nonsky_mask": nonsky,
                "_mag": mag,
                "_lrms_map": lrms_map,
            }

        def _grid_p25_ratios(cur_s_full: dict[str, Any], base_s_full: dict[str, Any]) -> dict[str, Any]:
            # Compare on mutually non-sky pixels so legitimate open sky never registers as muddy,
            # while bright-floor sky_mask (>182) stops flat blurred midtone surfaces from masquerading as sky.
            h_g, w_g = cur_s_full["_mag"].shape
            both_ns_full = cur_s_full["_nonsky_mask"] & base_s_full["_nonsky_mask"]
            cur_mag, cur_lrms = cur_s_full["_mag"], cur_s_full["_lrms_map"]
            base_mag, base_lrms = base_s_full["_mag"], base_s_full["_lrms_map"]
            r_names, c_names = ("top", "mid", "bottom"), ("left", "center", "right")
            g_rats, l_rats, per_reg = [], [], []
            for gr in range(3):
                y0, y1 = int(round(gr * h_g / 3)), int(round((gr + 1) * h_g / 3))
                for gc in range(3):
                    x0, x1 = int(round(gc * w_g / 3)), int(round((gc + 1) * w_g / 3))
                    b_ns = both_ns_full[y0:y1, x0:x1]
                    if b_ns.size == 0 or float(b_ns.mean()) < 0.30:
                        continue
                    bg = float(base_mag[y0:y1, x0:x1][b_ns].mean())
                    if bg < 2.0:
                        continue
                    bl = float(base_lrms[y0:y1, x0:x1][b_ns].mean())
                    cg = float(cur_mag[y0:y1, x0:x1][b_ns].mean())
                    cl = float(cur_lrms[y0:y1, x0:x1][b_ns].mean())
                    ratio_g = cg / max(bg, 1e-6)
                    ratio_l = cl / max(bl, 1e-6)
                    g_rats.append(ratio_g)
                    l_rats.append(ratio_l)
                    per_reg.append((ratio_g, ratio_l, f"{r_names[gr]}-{c_names[gc]}", cg, bg))
            if not g_rats:
                return {"active_cells": 0, "p25_grad_ratio": 1.0, "p25_lrms_ratio": 1.0, "worst_region": None}
            per_reg.sort(key=lambda t: t[0])
            w_gr, _w_lr, w_reg, w_cg, w_bg = per_reg[0]
            # 2nd-worst active cell (tolerates 1 framing-shifted cell while catching >=2 muddy cells anywhere in frame)
            idx_k = 1 if len(g_rats) >= 4 else 0
            g_sorted = sorted(g_rats)
            l_sorted = sorted(l_rats)
            return {
                "active_cells": len(g_rats),
                "p25_grad_ratio": round(float(g_sorted[idx_k]), 3),
                "p25_lrms_ratio": round(float(l_sorted[idx_k]), 3),
                "worst_region": w_reg,
                "worst_grad_ratio": round(float(w_gr), 3),
                "worst_detail": f"{w_reg} ({w_cg:.1f} vs {w_bg:.1f})",
            }

        def _strip_priv(d: dict[str, Any]) -> dict[str, Any]:
            return {k: v for k, v in d.items() if not k.startswith("_")}

        ref_g = _load_srgb_luma(args.ref) if (args.ref and Path(args.ref).is_file()) else None
        match_hw = (ref_g.shape[0], ref_g.shape[1]) if ref_g is not None else None
        cur_g = _load_srgb_luma(args.render, target_hw=match_hw)
        if match_hw is None:
            match_hw = (cur_g.shape[0], cur_g.shape[1])
        cur_s = _crisp_stats(cur_g)
        cur_nonsky = cur_s["_nonsky_mask"]
        c_rep: dict[str, Any] = {"matched_hw": list(match_hw), "render": _strip_priv(cur_s)}
        if ref_g is not None:
            ref_s = _crisp_stats(ref_g)
            c_rep["ref"] = _strip_priv(ref_s)
            grid_ref = _grid_p25_ratios(cur_s, ref_s)
            c_rep["ratios_vs_ref"] = {
                "grad": round(cur_s["grad"] / max(ref_s["grad"], 1e-6), 3),
                "lrms": round(cur_s["lrms"] / max(ref_s["lrms"], 1e-6), 3),
                "grid_p25_grad": grid_ref["p25_grad_ratio"],
                "grid_p25_lrms": grid_ref["p25_lrms_ratio"],
                "worst_region": grid_ref["worst_region"],
                "worst_grad_ratio": grid_ref.get("worst_grad_ratio"),
            }
            for k, pkey in (("grad", "min_grad_ratio_vs_ref"), ("lrms", "min_lrms_ratio_vs_ref")):
                lim = float(crp.get(pkey, 0.82))
                rat = cur_s[k] / max(ref_s[k], 1e-6)
                if rat < lim:
                    _block(failures, "crispness", Path(args.render).name, f"{k}={cur_s[k]} ({rat:.2f}x ref {ref_s[k]})", f">={lim:.2f}x ref ({lim*ref_s[k]:.1f})", "restore high-frequency tiling micro NormalMap detail onto BSDF.Normal, keep pixel_filter_width<=1.15, and preserve raking micro-contrast")
            if grid_ref["active_cells"] > 0:
                lim_pg = float(crp.get("min_grid_p25_grad_ratio_vs_ref", 0.68))
                lim_pl = float(crp.get("min_grid_p25_lrms_ratio_vs_ref", 0.68))
                if grid_ref["p25_grad_ratio"] < lim_pg:
                    _block(failures, "crispness", Path(args.render).name, f"grid_p25_grad={grid_ref['p25_grad_ratio']:.2f}x ref (worst: {grid_ref['worst_detail']})", f">={lim_pg:.2f}x ref across active 3x3 regions", f"sharpen muddy surface textures/micro-normal detail in {grid_ref['worst_region']} region")
                if grid_ref["p25_lrms_ratio"] < lim_pl:
                    _block(failures, "crispness", Path(args.render).name, f"grid_p25_lrms={grid_ref['p25_lrms_ratio']:.2f}x ref (worst: {grid_ref['worst_detail']})", f">={lim_pl:.2f}x ref across active 3x3 regions", f"restore local micro-contrast in {grid_ref['worst_region']} region")
        if args.champion_render and Path(args.champion_render).is_file():
            ch_s = _crisp_stats(_load_srgb_luma(args.champion_render, target_hw=match_hw))
            c_rep["champion"] = _strip_priv(ch_s)
            rat_c = cur_s["grad"] / max(ch_s["grad"], 1e-6)
            grid_ch = _grid_p25_ratios(cur_s, ch_s)
            c_rep["grad_ratio_vs_champion"] = round(rat_c, 3)
            c_rep["grid_p25_grad_ratio_vs_champion"] = grid_ch["p25_grad_ratio"]
            c_rep["worst_region_vs_champion"] = grid_ch["worst_region"]
            lim_c = float(crp.get("min_grad_ratio_vs_champion", 0.88))
            lim_pc = float(crp.get("min_grid_p25_grad_ratio_vs_champion", 0.82))
            if rat_c < lim_c:
                _block(failures, "crispness", Path(args.render).name, f"grad={cur_s['grad']} ({rat_c:.2f}x champion {ch_s['grad']})", f">={lim_c:.2f}x all-time champion ({lim_c*ch_s['grad']:.1f})", "carry forward verified champion PBR micro-normal stack & filter width<=1.15; never regress 1:1 sharpness")
            if grid_ch["active_cells"] > 0 and grid_ch["p25_grad_ratio"] < lim_pc:
                _block(failures, "crispness", Path(args.render).name, f"grid_p25_grad={grid_ch['p25_grad_ratio']:.2f}x champion (worst: {grid_ch['worst_detail']})", f">={lim_pc:.2f}x all-time champion across active 3x3 regions", f"preserve champion micro-normal crispness in {grid_ch['worst_region']} region")
        if args.eevee_render and Path(args.eevee_render).is_file():
            ee_g = _load_srgb_luma(args.eevee_render, target_hw=match_hw)
            ee_s = _crisp_stats(ee_g)
            ee_rat = ee_s["grad"] / max(cur_s["grad"], 1e-6)
            # Detect glowing white EEVEE-only bump-ridge artifacts on non-sky dark/midtone surfaces (scene-agnostic)
            pe = np.pad(ee_g, 3, mode="edge")
            cse = np.cumsum(np.pad(pe, ((1, 0), (0, 0)), mode="constant"), axis=0)
            ve = (cse[7:, :] - cse[:-7, :]) / 7.0
            cse2 = np.cumsum(np.pad(ve, ((0, 0), (1, 0)), mode="constant"), axis=1)
            me = (cse2[:, 7:] - cse2[:, :-7]) / 7.0
            ns_denom = max(1, int(cur_nonsky.sum()))
            ridge_pct = float(100.0 * np.sum(cur_nonsky & (cur_g < 95.0) & ((ee_g - me) > 12.0) & ((ee_g - cur_g) > 20.0)) / ns_denom)
            c_rep["eevee"] = {**_strip_priv(ee_s), "grad_ratio_vs_cycles": round(ee_rat, 3), "eevee_bright_ridge_pct": round(ridge_pct, 3)}
            lim_eg = float(crp.get("min_eevee_grad_ratio_vs_cycles", 0.90))
            lim_rp = float(crp.get("max_eevee_bright_ridge_pct", 0.80))
            if ee_rat < lim_eg:
                _block(failures, "crispness", Path(args.eevee_render).name, f"EEVEE sharpness={ee_s['grad']} ({ee_rat:.2f}x Cycles {cur_s['grad']})", f">={lim_eg:.2f}x Cycles", "use hardware-mipmapped tangent NormalMap on EEVEE BSDF instead of blurred large-FilterWidth Bump")
            if ridge_pct > lim_rp:
                _block(failures, "crispness", Path(args.eevee_render).name, f"EEVEE-only bright ridge artifacts={ridge_pct:.2f}% of non-sky surfaces", f"<={lim_rp:.1f}%", "disable high-frequency height Bump aliasing on EEVEE Coat/Substrate Normal and use mipmapped NormalMap")
        metrics["crispness"] = c_rep

    # 8. SHADING (Anti-"Swiss Cheese" Procedural Noise Cutouts & Node-Soup Spaghetti Guard)
    if "shading" in checks:
        shp = priors.get("shading", {})
        max_proc = int(shp.get("max_procedural_nodes_per_material", 55))
        max_bc_noise = int(shp.get("max_basecolor_noise_nodes", 3))
        min_ramp_span = float(shp.get("min_noise_ramp_span", 0.22))
        s_info: dict[str, Any] = {"checked_materials": 0, "node_soup": [], "cheese_cutouts": []}
        seen_mats: set[str] = set()
        for o in vis_meshes:
            if max(o.dimensions) < 0.85 or _match(o.name, r"^(city_|skyline|far_)|spall|gravel|debris|pebble|chip|glass|glaz|lamp|light|bulb"):
                continue
            for mat in o.data.materials:
                if not mat or not mat.node_tree or mat.name in seen_mats:
                    continue
                seen_mats.add(mat.name)
                s_info["checked_materials"] += 1
                nodes = list(mat.node_tree.nodes)
                proc_types = {"TEX_NOISE", "TEX_VORONOI", "TEX_MUSGRAVE", "MATH", "MAP_RANGE", "MIX", "MIX_RGB"}
                proc_cnt = sum(1 for n in nodes if n.type in proc_types)
                if proc_cnt > max_proc:
                    s_info["node_soup"].append({"object": o.name, "material": mat.name, "proc_nodes": proc_cnt})
                    _block(
                        failures,
                        "shading",
                        f"{o.name} ({mat.name})",
                        f"{proc_cnt} procedural math/noise/ramp nodes (node soup)",
                        f"<={max_proc} procedural nodes",
                        "replace sprawling procedural shader with clean 10-25 node real-scanned PBR (albedo/normal/roughness/16-bit disp) + 1-2 subtle damp/crevice layers",
                    )

                bsdf = _primary_bsdf(mat)
                if not bsdf or not bsdf.inputs.get("Base Color") or not bsdf.inputs["Base Color"].is_linked:
                    continue
                up_bc = _upstream(bsdf.inputs["Base Color"])
                noise_nodes = [n for n in up_bc if n.type in ("TEX_NOISE", "TEX_VORONOI", "TEX_MUSGRAVE")]
                tight_cutouts = 0
                for n in up_bc:
                    if n.type == "MAP_RANGE" and n.inputs[0].is_linked:
                        if any(u.type in ("TEX_NOISE", "TEX_VORONOI", "TEX_MUSGRAVE") for u in _upstream(n.inputs[0], max_depth=4)):
                            span = abs(float(n.inputs[2].default_value) - float(n.inputs[1].default_value))
                            if 0.0 < span < min_ramp_span:
                                tight_cutouts += 1
                    elif n.type == "VALTORGB" and n.inputs["Fac"].is_linked:
                        if any(u.type in ("TEX_NOISE", "TEX_VORONOI", "TEX_MUSGRAVE") for u in _upstream(n.inputs["Fac"], max_depth=4)):
                            els = sorted(n.color_ramp.elements, key=lambda e: e.position)
                            for e0, e1 in zip(els, els[1:]):
                                l0 = 0.2126 * e0.color[0] + 0.7152 * e0.color[1] + 0.0722 * e0.color[2]
                                l1 = 0.2126 * e1.color[0] + 0.7152 * e1.color[1] + 0.0722 * e1.color[2]
                                if (e1.position - e0.position) < 0.16 and abs(l1 - l0) > 0.35:
                                    tight_cutouts += 1
                                    break
                if len(noise_nodes) > max_bc_noise or tight_cutouts >= 2 or (tight_cutouts >= 1 and proc_cnt >= 15):
                    s_info["cheese_cutouts"].append({
                        "object": o.name,
                        "material": mat.name,
                        "basecolor_noise_nodes": len(noise_nodes),
                        "tight_cutout_ramps": tight_cutouts,
                    })
                    _block(
                        failures,
                        "shading",
                        f"{o.name} ({mat.name})",
                        f"procedural noise cutout on Base Color (noise_nodes={len(noise_nodes)}, tight_ramps={tight_cutouts})",
                        f"<={max_bc_noise} noise nodes and no hard binary noise cutouts (span>={min_ramp_span})",
                        "replace isotropic procedural cheese/leopard cutouts with real weathered photo-scan PBR + gentle crevice/gravity transitions",
                    )
        metrics["shading"] = s_info

    # 9. LIGHTING (Weather-Matched Solar Angle, Pasted Sun Disc & Shadow Color-Temp Consistency)
    if "lighting" in checks:
        lp_cfg = priors.get("lighting", {})
        min_hazy_ang = float(lp_cfg.get("min_hazy_sun_angle_deg", 2.5))
        max_world_rgb = float(lp_cfg.get("max_world_const_emitter_rgb", 15.0))
        max_cold_br = float(lp_cfg.get("max_cold_fill_br_ratio", 1.08))
        min_cold_e = float(lp_cfg.get("min_cold_fill_energy", 5.0))
        l_info: dict[str, Any] = {"world_pasted_emitters": [], "hard_suns": [], "cold_fills": [], "ref_radiometry": None}

        # A. Detect raw unattenuated high-value constant RGB discs stamped in procedural World node tree
        if scene.world and scene.world.node_tree:
            w_nodes = list(scene.world.node_tree.nodes)
            has_phys_sky = any(n.type == "TEX_SKY" for n in w_nodes)
            for n in w_nodes:
                if n.type in ("MIX", "MIX_RGB", "EMISSION"):
                    for inp in n.inputs:
                        if not inp.is_linked and inp.type == "RGBA":
                            col = inp.default_value
                            peak = max(float(col[0]), float(col[1]), float(col[2]))
                            if peak > max_world_rgb:
                                l_info["world_pasted_emitters"].append({"node": n.name, "rgb": [round(float(col[0]), 2), round(float(col[1]), 2), round(float(col[2]), 2)]})
            if l_info["world_pasted_emitters"] and not has_phys_sky:
                e0 = l_info["world_pasted_emitters"][0]
                _block(
                    failures,
                    "lighting",
                    f"World/{e0['node']}",
                    f"constant RGB={e0['rgb']} stamped in World shader (pasted clipped sun disc)",
                    f"max constant RGB<={max_world_rgb:g} (use real HDRI or physical Nishita Sky)",
                    "replace pasted constant-color world sun disc with a real high-DR HDRI or physical Nishita Sky + natural Mie scatter",
                )

        # B. Reference-coupled solar angle & shadow-temperature consistency (fires only when --ref is supplied)
        if args.ref and Path(args.ref).is_file():
            im_r = bpy.data.images.load(str(Path(args.ref).resolve()), check_existing=False)
            rw, rh = im_r.size[0], im_r.size[1]
            raw_r = np.empty(rw * rh * 4, dtype=np.float32)
            im_r.pixels.foreach_get(raw_r)
            bpy.data.images.remove(im_r)
            rgb_r = np.clip(raw_r.reshape((rh, rw, 4))[::-1, :, :3], 0.0, 1.0)
            luma_r = 0.2126 * rgb_r[:, :, 0] + 0.7152 * rgb_r[:, :, 1] + 0.0722 * rgb_r[:, :, 2]
            sh_m = luma_r <= max(float(np.percentile(luma_r, 25.0)), 1e-4)
            ref_sh_br = float(rgb_r[:, :, 2][sh_m].mean() / max(float(rgb_r[:, :, 0][sh_m].mean()), 1e-4))
            # Check if upper sky in reference is hazy/clouded (low-to-mid saturation bright sky band, not deep clear blue)
            top_rgb = rgb_r[: int(0.55 * rh), :, :]
            top_l = luma_r[: int(0.55 * rh), :]
            sky_px = top_l >= float(np.percentile(top_l, 80.0))
            if np.any(sky_px):
                cmax = np.max(top_rgb[sky_px], axis=-1)
                cmin = np.min(top_rgb[sky_px], axis=-1)
                sky_sat = float(np.mean((cmax - cmin) / np.maximum(cmax, 1e-4)))
                sky_br = float(top_rgb[sky_px][:, 2].mean() / max(float(top_rgb[sky_px][:, 0].mean()), 1e-4))
                ref_hazy = (sky_sat < 0.42) or (sky_br < 1.05)
            else:
                sky_sat, sky_br, ref_hazy = 0.0, 1.0, False
            l_info["ref_radiometry"] = {"shadow_br": round(ref_sh_br, 3), "sky_sat": round(sky_sat, 3), "sky_br": round(sky_br, 3), "hazy_or_warm_sky": ref_hazy}

            for o in scene.objects:
                if o.type != "LIGHT" or o.hide_render:
                    continue
                ld = o.data
                if ld.type == "SUN" and ref_hazy and float(ld.energy) >= 3.0:
                    ang_deg = math.degrees(float(ld.angle))
                    if ang_deg < min_hazy_ang:
                        l_info["hard_suns"].append({"object": o.name, "angle_deg": round(ang_deg, 2), "energy": round(float(ld.energy), 2)})
                        _block(
                            failures,
                            "lighting",
                            o.name,
                            f"SUN angle={ang_deg:.2f}deg (E={ld.energy:.1f}) too hard for hazy/clouded reference sky",
                            f">={min_hazy_ang:.1f}deg (4-12deg typical for hazy/cloudy sunset)",
                            "widen SUN.angle to 4-12 deg and lower direct-sun-to-sky-dome ratio to match soft atmospheric penumbra",
                        )
                elif ld.type in ("AREA", "POINT", "SPOT") and ref_sh_br < 0.80 and float(ld.energy) >= min_cold_e:
                    l_br = float(ld.color[2]) / max(float(ld.color[0]), 1e-4)
                    if l_br > max_cold_br:
                        l_info["cold_fills"].append({"object": o.name, "br_ratio": round(l_br, 3), "energy": round(float(ld.energy), 1)})
            if l_info["cold_fills"]:
                lbl = ", ".join(c["object"] for c in l_info["cold_fills"][:3])
                _block(
                    failures,
                    "lighting",
                    lbl,
                    f"{len(l_info['cold_fills'])} cold-blue fill light(s) (B/R>{max_cold_br:.2f}) fighting warm reference shadows (ref B/R={ref_sh_br:.3f})",
                    f"fill B/R<={max_cold_br:.2f} when ref shadows are warm (<0.80)",
                    "remove cold blue fill cards or warm their color to unify shadow temperature with the reference sky",
                )
        metrics["lighting"] = l_info

    # 10. SIGNAGE (Zero Unrequested / Invented Text, Stencils & Labels by Default)
    if "signage" in checks:
        sg_cfg = priors.get("signage", {})
        img_pat = sg_cfg.get(
            "text_image_pattern",
            r"(^|[_\s\-/.•])(sign|signage|stencil|caution|warning|danger|bay|lot\d*|cargo|capacity|swl|label|plaque|lettering|typography|watermark|logo)([_\s\-/.•\d]|$)",
        )
        allow_all = bool(getattr(args, "allow_text", False) or bp.get("allow_text", False))
        allow_objs = set(bp.get("allowed_text_objects", []))
        allow_imgs = set(bp.get("allowed_text_images", []))
        sg_info: dict[str, Any] = {"allow_text": allow_all, "font_objects": [], "text_images": []}
        if not allow_all:
            for o in scene.objects:
                if o.type == "FONT" and not o.hide_render and o.name not in allow_objs:
                    sg_info["font_objects"].append(o.name)
                    _block(
                        failures,
                        "signage",
                        o.name,
                        "visible 3D FONT text object present without --allow-text",
                        "0 unrequested text objects (reference/brief-faithful signage only)",
                        "remove invented text object, or pass --allow-text / blueprint.allowed_text_objects if required by ref/brief",
                    )
            seen_img: set[str] = set()
            for o in vis_meshes:
                for m in o.data.materials:
                    if not m or not m.node_tree:
                        continue
                    for n in m.node_tree.nodes:
                        if n.type == "TEX_IMAGE" and n.image:
                            iname = n.image.name
                            if iname in seen_img or iname in allow_imgs:
                                continue
                            seen_img.add(iname)
                            if _match(iname, img_pat):
                                sg_info["text_images"].append({"object": o.name, "material": m.name, "image": iname})
                                _block(
                                    failures,
                                    "signage",
                                    f"{o.name} ({iname})",
                                    f"stencil/signage image '{iname}' active without --allow-text",
                                    "0 unrequested text/stencil decals unless present in reference or user brief",
                                    "strip invented text/stencil decal from material (or pass --allow-text if present in reference/brief)",
                                )
        metrics["signage"] = sg_info

    report = {
        "schema": SCHEMA_VERSION, "timestamp_utc": datetime.now(timezone.utc).isoformat(), "blend": str(Path(args.blend).resolve()),
        "camera": cam.name if cam else None, "checks_run": checks, "passed": len(failures) == 0,
        "blocking_count": len(failures), "blocking_failures": failures, "metrics": metrics, "worker_elapsed_s": round(time.perf_counter() - t0, 2),
    }
    out_file = Path(args.worker_out) if args.worker_out else Path(args.out) / "craft_audit.json"
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0

def _run_host(args: argparse.Namespace) -> int:
    blend_p, priors_p = Path(args.blend).resolve(), Path(args.priors).resolve()
    if not blend_p.is_file() or not priors_p.is_file():
        print(f"ERROR: missing blend ({blend_p}) or priors ({priors_p})", file=sys.stderr)
        return 2
    _parse_checks(args.checks)
    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    report_p, t0, sha_before = out_dir / "craft_audit.json", time.perf_counter(), _sha256(blend_p)
    cmd = [find_blender_executable(args.blender), "--background", "--factory-startup", "--threads", str(max(1, args.threads)), str(blend_p), "--python-exit-code", "1", "--python", str(Path(__file__).resolve()), "--", "--blend", str(blend_p), "--out", str(out_dir), "--camera", args.camera, "--priors", str(priors_p), "--checks", args.checks, "--worker-out", str(report_p)]
    if args.blueprint:
        cmd.extend(["--blueprint", str(Path(args.blueprint).resolve())])
    if args.render:
        cmd.extend(["--render", str(Path(args.render).resolve())])
    if args.eevee_render:
        cmd.extend(["--eevee-render", str(Path(args.eevee_render).resolve())])
    if args.ref:
        cmd.extend(["--ref", str(Path(args.ref).resolve())])
    if args.champion_render:
        cmd.extend(["--champion-render", str(Path(args.champion_render).resolve())])
    if getattr(args, "allow_text", False):
        cmd.append("--allow-text")
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    sha_after = _sha256(blend_p)
    if proc.returncode != 0 or not report_p.is_file():
        print(f"ERROR: Blender worker failed (rc={proc.returncode})\n{proc.stderr[-1500:]}\n{proc.stdout[-1500:]}", file=sys.stderr)
        return 2
    report = json.loads(report_p.read_text(encoding="utf-8"))
    report.update({"blend_sha256_before": sha_before, "blend_sha256_after": sha_after, "sha256_unchanged": sha_before == sha_after, "elapsed_s": round(time.perf_counter() - t0, 2)})
    if not report["sha256_unchanged"]:
        _block(report["blocking_failures"], "readonly", blend_p.name, f"SHA-256 mutated ({sha_before[:12]}->{sha_after[:12]})", "strictly read-only", "never save input .blend during audit")
        report["passed"], report["blocking_count"] = False, len(report["blocking_failures"])
    report_p.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for bf in report["blocking_failures"]:
        print(bf["line"])
    print(f"CRAFT AUDIT {'PASS' if report['passed'] else 'FAIL'} (checks={len(report['checks_run'])}, blockers={report['blocking_count']}, sha256_ok={report['sha256_unchanged']}, elapsed={report['elapsed_s']}s) -> {report_p}")
    return 1 if (args.strict and not report["passed"]) else 0

def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(_cli_args(sys.argv if argv is None else argv))
    return _run_blender_worker(args) if _in_blender() else _run_host(args)

if __name__ == "__main__":
    raise SystemExit(main())
