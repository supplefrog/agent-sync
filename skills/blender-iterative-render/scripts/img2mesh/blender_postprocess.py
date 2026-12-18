"""Headless Blender 5.3 post-processor & Cycles OptiX 4-angle turntable prover for img2mesh.py.

Responsibilities (single-responsibility Blender worker):
1. Import a generated .glb into an empty --factory-startup scene.
2. Unwrap glTF hierarchy cleanly, apply rotations/scales, normalize Z-height to --height-m,
   center X/Y to 0.0, and ground min_z = 0.0 with origin at (0, 0, 0).
3. Inspect signed volume / normals; preserve baked tangent-space normals unless inverted or requested.
4. Pack all textures, audit geometry/UVs/materials/PBR channels, and save clean <stem>.blend + <stem>.glb.
5. Optionally render 4 studio turntable views (Front, 3/4 Right, Back, Top-3/4) in Cycles OptiX
   without polluting the already-saved .blend file.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix, Vector


def parse_args() -> argparse.Namespace:
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    else:
        argv = []
    p = argparse.ArgumentParser(description="Post-process Image-to-3D GLB in Blender 5.3")
    p.add_argument("--glb-in", required=True)
    p.add_argument("--blend-out", required=True)
    p.add_argument("--glb-out", required=True)
    p.add_argument("--audit-out", required=True)
    p.add_argument("--asset-name", required=True)
    p.add_argument("--height-m", type=float, default=0.65)
    p.add_argument("--yaw-deg", type=float, default=0.0, help="Z-axis yaw alignment in degrees before grounding")
    p.add_argument("--recalc-normals", action="store_true")
    p.add_argument("--turntable-dir", default="")
    p.add_argument("--samples", type=int, default=48)
    p.add_argument("--tile-res", type=int, default=512)
    return p.parse_args(argv)


def clear_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)


def world_bbox(objs: list[bpy.types.Object]) -> dict | None:
    mins = [float("inf")] * 3
    maxs = [float("-inf")] * 3
    found = False
    for obj in objs:
        if obj.type != "MESH" or not obj.data or len(obj.data.vertices) == 0:
            continue
        found = True
        for corner in obj.bound_box:
            w = obj.matrix_world @ Vector(corner)
            for i in range(3):
                mins[i] = min(mins[i], w[i])
                maxs[i] = max(maxs[i], w[i])
    if not found:
        return None
    size = [maxs[i] - mins[i] for i in range(3)]
    return {
        "min": [round(v, 5) for v in mins],
        "max": [round(v, 5) for v in maxs],
        "size": [round(v, 5) for v in size],
        "center": [round(0.5 * (mins[i] + maxs[i]), 5) for i in range(3)],
        "ground_offset_z": round(-mins[2], 5),
    }


def collect_upstream_images(socket, visited: set | None = None) -> list[dict]:
    if visited is None:
        visited = set()
    imgs: list[dict] = []
    if not socket or not socket.is_linked:
        return imgs
    for link in socket.links:
        node = link.from_node
        if node in visited:
            continue
        visited.add(node)
        if node.type == "TEX_IMAGE" and node.image:
            imgs.append({
                "image": node.image.name,
                "size": list(node.image.size),
                "colorspace": node.image.colorspace_settings.name,
                "packed": node.image.packed_file is not None,
                "from_socket": link.from_socket.name,
            })
        else:
            for inp in node.inputs:
                imgs.extend(collect_upstream_images(inp, visited))
    return imgs


def audit_materials(meshes: list[bpy.types.Object]) -> list[dict]:
    seen = set()
    out = []
    for obj in meshes:
        for mat in obj.data.materials:
            if not mat or mat.name in seen:
                continue
            seen.add(mat.name)
            rec = {
                "name": mat.name,
                "use_nodes": bool(mat.use_nodes),
                "pbr_channels": {},
                "pbr_scalars": {},
                "uses_vertex_color": False,
            }
            if mat.use_nodes and mat.node_tree:
                for node in mat.node_tree.nodes:
                    if node.type in ("VERTEX_COLOR", "ATTRIBUTE"):
                        rec["uses_vertex_color"] = True
                bsdf = next(
                    (n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"),
                    None,
                )
                if bsdf:
                    for sc_key, sock_name in [
                        ("metallic", "Metallic"),
                        ("roughness", "Roughness"),
                        ("ior", "IOR"),
                        ("specular_ior_level", "Specular IOR Level"),
                    ]:
                        sock = bsdf.inputs.get(sock_name)
                        if sock is not None and not sock.is_linked:
                            try:
                                rec["pbr_scalars"][sc_key] = round(float(sock.default_value), 4)
                            except Exception:
                                pass
                    for ch_name, sock_name in [
                        ("base_color", "Base Color"),
                        ("metallic", "Metallic"),
                        ("roughness", "Roughness"),
                        ("normal", "Normal"),
                        ("alpha", "Alpha"),
                        ("emission", "Emission Color"),
                    ]:
                        sock = bsdf.inputs.get(sock_name)
                        imgs = collect_upstream_images(sock)
                        if imgs:
                            rec["pbr_channels"][ch_name] = imgs
            out.append(rec)
    return out


def check_and_fix_normals(meshes: list[bpy.types.Object], force_recalc: bool) -> dict:
    info = {"forced": force_recalc, "flipped_objects": [], "checked_objects": len(meshes)}
    for obj in meshes:
        mesh = obj.data
        bm = bmesh.new()
        bm.from_mesh(mesh)
        bm.faces.ensure_lookup_table()
        # Signed volume heuristic only meaningful on mostly manifold closed meshes
        vol = bm.calc_volume(signed=True)
        non_manifold = sum(1 for e in bm.edges if not e.is_manifold)
        mostly_closed = len(bm.edges) > 0 and (non_manifold / len(bm.edges)) < 0.05
        if force_recalc or (mostly_closed and vol < -1e-7):
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
            bm.to_mesh(mesh)
            mesh.update()
            info["flipped_objects"].append({
                "name": obj.name,
                "reason": "forced" if force_recalc else f"negative_signed_volume({vol:.6f})",
            })
        bm.free()
    return info


def configure_cycles_device(scene: bpy.types.Scene) -> str:
    scene.render.engine = "CYCLES"
    scene.cycles.debug_bvh_type = "STATIC_BVH"
    scene.cycles.debug_use_spatial_splits = False
    scene.cycles.use_auto_tile = False
    scene.render.use_persistent_data = False

    prefs = bpy.context.preferences.addons.get("cycles")
    chosen = "CPU"
    if prefs:
        cp = prefs.preferences
        for dev_type in ("OPTIX", "CUDA"):
            try:
                cp.compute_device_type = dev_type
                cp.get_devices()
                gpu_devs = [d for d in cp.devices if d.type == dev_type]
                if gpu_devs:
                    for d in cp.devices:
                        d.use = d.type == dev_type
                    scene.cycles.device = "GPU"
                    chosen = dev_type
                    break
            except Exception:
                continue
    if chosen == "CPU":
        scene.cycles.device = "CPU"
    return chosen


def render_turntable(
    meshes: list[bpy.types.Object],
    bbox: dict,
    out_dir: Path,
    samples: int,
    tile_res: int,
) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    scene = bpy.context.scene
    device = configure_cycles_device(scene)

    scene.cycles.samples = samples
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = 0.02
    scene.cycles.use_denoising = True
    try:
        scene.cycles.denoiser = "OPENIMAGEDENOISE"
    except Exception:
        pass
    scene.cycles.max_bounces = 8
    scene.cycles.diffuse_bounces = 4
    scene.cycles.glossy_bounces = 4
    scene.cycles.transmission_bounces = 4
    scene.cycles.transparent_max_bounces = 4

    scene.render.resolution_x = tile_res
    scene.render.resolution_y = tile_res
    scene.render.resolution_percentage = 100
    scene.render.image_settings.media_type = "IMAGE"
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"

    scene.view_settings.view_transform = "AgX"
    try:
        scene.view_settings.look = "AgX - Base Contrast"
    except Exception:
        scene.view_settings.look = "None"
    scene.view_settings.exposure = 0.0

    # Neutral studio world (low-contrast grey ambient bounce so albedo & spec read accurately)
    world = bpy.data.worlds.new("StudioWorld")
    scene.world = world
    world.use_nodes = True
    wn = world.node_tree.nodes
    wl = world.node_tree.links
    wn.clear()
    bg = wn.new("ShaderNodeBackground")
    bg.inputs["Color"].default_value = (0.16, 0.165, 0.175, 1.0)
    bg.inputs["Strength"].default_value = 0.75
    wout = wn.new("ShaderNodeOutputWorld")
    wl.new(bg.outputs["Background"], wout.inputs["Surface"])

    # Compute framing geometry
    bmin = Vector(bbox["min"])
    bmax = Vector(bbox["max"])
    center = 0.5 * (bmin + bmax)
    diag = (bmax - bmin).length
    radius = max(0.05, 0.5 * diag)

    # Studio floor plinth (matte neutral charcoal-grey with gentle grid scale cue)
    studio_col = bpy.data.collections.new("_TurntableStudio")
    scene.collection.children.link(studio_col)

    bpy.ops.mesh.primitive_cylinder_add(
        vertices=64,
        radius=radius * 5.0,
        depth=radius * 0.08,
        location=(0.0, 0.0, -radius * 0.04),
    )
    floor = bpy.context.active_object
    floor.name = "_StudioFloor"
    for c in list(floor.users_collection):
        c.objects.unlink(floor)
    studio_col.objects.link(floor)

    fmat = bpy.data.materials.new("_StudioFloorMat")
    fmat.use_nodes = True
    bsdf = next(n for n in fmat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = (0.14, 0.145, 0.155, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.72
    bsdf.inputs["Specular IOR Level"].default_value = 0.35
    floor.data.materials.append(fmat)

    # Balanced 3-point neutral studio rig scaled to object radius
    def add_area_light(name: str, az_deg: float, el_deg: float, dist_mul: float, energy_mul: float, color: tuple, size_mul: float):
        az = math.radians(az_deg)
        el = math.radians(el_deg)
        d = radius * dist_mul
        pos = center + Vector((
            d * math.cos(el) * math.sin(az),
            -d * math.cos(el) * math.cos(az),
            d * math.sin(el),
        ))
        ldata = bpy.data.lights.new(name, type="AREA")
        ldata.shape = "RECTANGLE"
        ldata.size = radius * size_mul
        ldata.size_y = radius * size_mul * 0.8
        # Scale light power with distance^2 so exposure is invariant to prop height (0.19m vs 2.0m)
        ldata.energy = energy_mul * (d * d) * 3.2
        ldata.color = color
        lobj = bpy.data.objects.new(name, ldata)
        lobj.location = pos
        direction = (center - pos).normalized()
        lobj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        studio_col.objects.link(lobj)

    add_area_light("_Key", az_deg=38.0, el_deg=42.0, dist_mul=3.6, energy_mul=1.55, color=(1.0, 0.96, 0.90), size_mul=1.8)
    add_area_light("_Fill", az_deg=-58.0, el_deg=26.0, dist_mul=4.0, energy_mul=0.58, color=(0.88, 0.94, 1.0), size_mul=2.6)
    add_area_light("_Rim", az_deg=165.0, el_deg=34.0, dist_mul=3.8, energy_mul=1.10, color=(0.96, 0.98, 1.0), size_mul=1.5)
    # Soft back-side fill so Back view isn't dark
    add_area_light("_BackFill", az_deg=215.0, el_deg=38.0, dist_mul=4.2, energy_mul=0.75, color=(1.0, 0.98, 0.95), size_mul=2.2)

    cam_data = bpy.data.cameras.new("_TurntableCam")
    cam_data.lens = 65.0
    cam_data.sensor_width = 36.0
    cam_data.clip_start = max(0.005, radius * 0.02)
    cam_data.clip_end = max(100.0, radius * 50.0)
    cam_obj = bpy.data.objects.new("_TurntableCam", cam_data)
    studio_col.objects.link(cam_obj)
    scene.camera = cam_obj

    fov = 2.0 * math.atan(cam_data.sensor_width / (2.0 * cam_data.lens))
    cam_dist = (radius / math.sin(fov * 0.5)) * 1.18

    views = [
        ("view_0_front.png", "Front (0 deg)", 0.0, 14.0),
        ("view_1_right34.png", "3/4 Right (50 deg)", 50.0, 18.0),
        ("view_2_back.png", "Back (180 deg)", 180.0, 16.0),
        ("view_3_top34.png", "Top-3/4 (135 deg, 38 deg el)", 135.0, 38.0),
    ]
    rendered = []
    for fname, label, az_deg, el_deg in views:
        az = math.radians(az_deg)
        el = math.radians(el_deg)
        pos = center + Vector((
            cam_dist * math.cos(el) * math.sin(az),
            -cam_dist * math.cos(el) * math.cos(az),
            cam_dist * math.sin(el),
        ))
        cam_obj.location = pos
        cam_obj.rotation_euler = (center - pos).normalized().to_track_quat("-Z", "Y").to_euler()
        out_path = out_dir / fname
        scene.render.filepath = str(out_path)
        bpy.ops.render.render(write_still=True)
        rendered.append({"file": str(out_path), "label": label, "az_deg": az_deg, "el_deg": el_deg})

    return {"device": device, "samples": samples, "tile_res": tile_res, "views": rendered}


def main() -> int:
    args = parse_args()
    glb_in = Path(args.glb_in).resolve()
    blend_out = Path(args.blend_out).resolve()
    glb_out = Path(args.glb_out).resolve()
    audit_out = Path(args.audit_out).resolve()

    clear_scene()
    bpy.context.preferences.filepaths.save_version = 0

    bpy.ops.import_scene.gltf(filepath=str(glb_in))
    bpy.context.view_layer.update()

    all_objs = list(bpy.data.objects)
    meshes = [o for o in all_objs if o.type == "MESH" and o.data and len(o.data.vertices) > 0]
    if not meshes:
        raise RuntimeError(f"Imported GLB contains no non-empty meshes: {glb_in}")

    raw_bbox = world_bbox(meshes)

    # Clear glTF parent empties while keeping evaluated world transforms, then remove empties
    bpy.ops.object.select_all(action="DESELECT")
    for o in meshes:
        o.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.object.parent_clear(type="CLEAR_KEEP_TRANSFORM")
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)

    for o in list(bpy.data.objects):
        if o.type != "MESH" or (o.data and len(o.data.vertices) == 0):
            bpy.data.objects.remove(o, do_unlink=True)

    meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    bpy.context.view_layer.update()

    # Create clean named root collection
    asset_col = bpy.data.collections.new(args.asset_name)
    bpy.context.scene.collection.children.link(asset_col)
    for idx, o in enumerate(sorted(meshes, key=lambda x: x.name)):
        o.name = args.asset_name if len(meshes) == 1 else f"{args.asset_name}_{idx:02d}"
        for c in list(o.users_collection):
            c.objects.unlink(o)
        asset_col.objects.link(o)

    # Optional yaw alignment so primary input face points toward Blender -Y front view
    if abs(args.yaw_deg) > 1e-4:
        rot_mat = Matrix.Rotation(math.radians(args.yaw_deg), 4, "Z")
        for o in meshes:
            o.matrix_world = rot_mat @ o.matrix_world
        bpy.ops.object.select_all(action="DESELECT")
        for o in meshes:
            o.select_set(True)
        bpy.context.view_layer.objects.active = meshes[0]
        bpy.ops.object.transform_apply(location=False, rotation=True, scale=False)
        bpy.context.view_layer.update()

    # Real-world Z-height scaling + center X/Y + ground min_z = 0.0
    pre_bbox = world_bbox(meshes)
    cur_h = pre_bbox["size"][2]
    scale_factor = 1.0
    if args.height_m > 0.0 and cur_h > 1e-6:
        scale_factor = args.height_m / cur_h

    cx = pre_bbox["center"][0]
    cy = pre_bbox["center"][1]
    min_z = pre_bbox["min"][2]

    for o in meshes:
        o.location = (
            (o.location.x - cx) * scale_factor,
            (o.location.y - cy) * scale_factor,
            (o.location.z - min_z) * scale_factor,
        )
        o.scale = (
            o.scale.x * scale_factor,
            o.scale.y * scale_factor,
            o.scale.z * scale_factor,
        )

    bpy.ops.object.select_all(action="DESELECT")
    for o in meshes:
        o.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    bpy.context.view_layer.update()

    # Re-verify grounding with exact vertex coordinates after transform apply
    norm_bbox = world_bbox(meshes)
    if norm_bbox and abs(norm_bbox["min"][2]) > 1e-5:
        dz = -norm_bbox["min"][2]
        dx = -norm_bbox["center"][0]
        dy = -norm_bbox["center"][1]
        for o in meshes:
            o.location = (o.location.x + dx, o.location.y + dy, o.location.z + dz)
        bpy.ops.object.transform_apply(location=True, rotation=False, scale=False)
        bpy.context.view_layer.update()
        norm_bbox = world_bbox(meshes)

    normals_info = check_and_fix_normals(meshes, args.recalc_normals)

    # Pack all textures so the .blend is 100% self-contained
    bpy.ops.file.pack_all()

    # Audit geometry, UVs, materials, textures
    total_verts = 0
    total_polys = 0
    total_tris = 0
    uv_layers = set()
    color_attrs = set()
    obj_records = []
    for o in sorted(meshes, key=lambda x: x.name):
        verts = len(o.data.vertices)
        polys = len(o.data.polygons)
        tris = sum(max(1, len(p.vertices) - 2) for p in o.data.polygons)
        uvs = [u.name for u in o.data.uv_layers]
        cattrs = [a.name for a in getattr(o.data, "color_attributes", [])]
        total_verts += verts
        total_polys += polys
        total_tris += tris
        uv_layers.update(uvs)
        color_attrs.update(cattrs)
        obj_records.append({
            "name": o.name,
            "verts": verts,
            "polys": polys,
            "tris": tris,
            "uv_layers": uvs,
            "color_attributes": cattrs,
            "materials": [m.name for m in o.data.materials if m],
            "bbox": world_bbox([o]),
        })

    materials = audit_materials(meshes)
    images = [
        {
            "name": img.name,
            "size": list(img.size),
            "colorspace": img.colorspace_settings.name,
            "packed": img.packed_file is not None,
        }
        for img in sorted(bpy.data.images, key=lambda x: x.name)
        if img.name != "Render Result"
    ]

    # Save clean asset .blend and normalized .glb BEFORE adding studio lights/cameras
    blend_out.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_out))

    glb_out.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.export_scene.gltf(
        filepath=str(glb_out),
        export_format="GLB",
        export_texcoords=True,
        export_normals=True,
        export_materials="EXPORT",
    )

    turntable_info = None
    if args.turntable_dir:
        turntable_info = render_turntable(
            meshes=meshes,
            bbox=norm_bbox,
            out_dir=Path(args.turntable_dir),
            samples=args.samples,
            tile_res=args.tile_res,
        )

    all_pbr_channels = sorted({
        ch for m in materials for ch in m.get("pbr_channels", {}).keys()
    })
    audit = {
        "asset_name": args.asset_name,
        "collection": args.asset_name,
        "glb_in": str(glb_in),
        "blend_out": str(blend_out),
        "glb_out": str(glb_out),
        "blend_size_bytes": blend_out.stat().st_size,
        "glb_size_bytes": glb_out.stat().st_size,
        "target_height_m": args.height_m,
        "scale_factor": round(scale_factor, 6),
        "raw_bbox": raw_bbox,
        "normalized_bbox": norm_bbox,
        "mesh_count": len(meshes),
        "total_verts": total_verts,
        "total_polys": total_polys,
        "total_tris": total_tris,
        "has_uvs": len(uv_layers) > 0,
        "uv_layers": sorted(uv_layers),
        "color_attributes": sorted(color_attrs),
        "yaw_deg": args.yaw_deg,
        "material_count": len(materials),
        "pbr_channels": all_pbr_channels,
        "materials": materials,
        "texture_count": len(images),
        "textures": images,
        "normals": normals_info,
        "objects": obj_records,
        "turntable": turntable_info,
    }
    audit_out.parent.mkdir(parents=True, exist_ok=True)
    audit_out.write_text(json.dumps(audit, indent=2), encoding="utf-8")
    print(
        f"[blender_postprocess] OK {args.asset_name} | verts={total_verts} tris={total_tris} "
        f"| uvs={sorted(uv_layers)} | pbr={all_pbr_channels} | size={norm_bbox['size']}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
