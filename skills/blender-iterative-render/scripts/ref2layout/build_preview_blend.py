"""Blender 5.3 headless builder for ref2layout blocking_preview.blend and alignment renders.

Usage:
    blender -b --factory-startup -P build_preview_blend.py -- \
        --image <ref.png> --obj <blocking.obj> --camera-json <camera.json> \
        --out-blend <blocking_preview.blend> --render-dir <tmp_dir>
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Vector


def parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    p = argparse.ArgumentParser()
    p.add_argument("--image", required=True)
    p.add_argument("--obj", required=True)
    p.add_argument("--camera-json", required=True)
    p.add_argument("--out-blend", required=True)
    p.add_argument("--render-dir", required=True)
    p.add_argument("--panel-width", type=int, default=860)
    return p.parse_args(argv)


def _ensure_node_tree(id_block):
    if id_block.node_tree is None:
        id_block.use_nodes = True
    return id_block.node_tree


def make_emission_mat(name: str, color: tuple[float, float, float, float], strength: float = 1.0):
    mat = bpy.data.materials.new(name)
    nt = _ensure_node_tree(mat)
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = color
    em.inputs["Strength"].default_value = strength
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return mat


def make_ref_material(name: str, image: bpy.types.Image, unlit: bool = False):
    mat = bpy.data.materials.new(name)
    nt = _ensure_node_tree(mat)
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = image
    tex.extension = "EXTEND"

    if unlit:
        em = nt.nodes.new("ShaderNodeEmission")
        em.inputs["Strength"].default_value = 1.0
        nt.links.new(tex.outputs["Color"], em.inputs["Color"])
        nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    else:
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        bsdf.inputs["Roughness"].default_value = 0.88
        if "Specular IOR Level" in bsdf.inputs:
            bsdf.inputs["Specular IOR Level"].default_value = 0.08
        bsdf.inputs["Emission Strength"].default_value = 0.72
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Emission Color"])
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def make_wireframe_material(name: str, image: bpy.types.Image):
    """Reference plate with clean translucent cyan wireframe overlay so geometry & photo both read."""
    mat = bpy.data.materials.new(name)
    nt = _ensure_node_tree(mat)
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")

    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = image
    tex.extension = "EXTEND"

    # Slightly dimmed reference texture underneath so wireframe & Z=0 grid pop cleanly
    hsv = nt.nodes.new("ShaderNodeHueSaturation")
    hsv.inputs["Saturation"].default_value = 0.80
    hsv.inputs["Value"].default_value = 0.72
    nt.links.new(tex.outputs["Color"], hsv.inputs["Color"])

    base_em = nt.nodes.new("ShaderNodeEmission")
    base_em.inputs["Strength"].default_value = 1.0
    nt.links.new(hsv.outputs["Color"], base_em.inputs["Color"])

    wire_em = nt.nodes.new("ShaderNodeEmission")
    wire_em.inputs["Color"].default_value = (0.10, 0.90, 1.0, 1.0)
    wire_em.inputs["Strength"].default_value = 1.15

    wf = nt.nodes.new("ShaderNodeWireframe")
    wf.use_pixel_size = True
    wf.inputs["Size"].default_value = 0.55

    # Scale wireframe blend factor to ~0.42 so the reference image stays crystal-clear
    mul = nt.nodes.new("ShaderNodeMath")
    mul.operation = "MULTIPLY"
    mul.inputs[1].default_value = 0.42
    nt.links.new(wf.outputs["Fac"], mul.inputs[0])

    mix = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(mul.outputs["Value"], mix.inputs["Fac"])
    nt.links.new(base_em.outputs["Emission"], mix.inputs[1])
    nt.links.new(wire_em.outputs["Emission"], mix.inputs[2])
    nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])
    return mat


def build_ground_grid(
    name: str,
    x_half: float = 12.0,
    y_max: float = 36.0,
    step: float = 2.0,
    bar_width: float = 0.028,
    mat=None,
) -> bpy.types.Object:
    """Create thin visible quads on Z = 0.005 so the metric floor plane renders cleanly."""
    verts = []
    faces = []
    z = 0.006
    hw = bar_width * 0.5

    def add_strip(x0, y0, x1, y1, w_half):
        dx, dy = x1 - x0, y1 - y0
        L = math.hypot(dx, dy)
        if L < 1e-6:
            return
        nx, ny = -dy / L * w_half, dx / L * w_half
        k = len(verts)
        verts.extend(
            [
                (x0 - nx, y0 - ny, z),
                (x0 + nx, y0 + ny, z),
                (x1 + nx, y1 + ny, z),
                (x1 - nx, y1 - ny, z),
            ]
        )
        faces.append((k, k + 1, k + 2, k + 3))

    # Lines parallel to Y
    x = -x_half
    while x <= x_half + 1e-4:
        w_h = hw * (1.8 if abs(x) < 1e-3 else 1.0)
        add_strip(x, 0.0, x, y_max, w_h)
        x += step

    # Lines parallel to X
    y = 0.0
    while y <= y_max + 1e-4:
        w_h = hw * (1.8 if abs(y % 10.0) < 1e-3 else 1.0)
        add_strip(-x_half, y, x_half, y, w_h)
        y += step

    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    me.update()
    ob = bpy.data.objects.new(name, me)
    if mat is not None:
        ob.data.materials.append(mat)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def build_camera_frustum(
    name: str, cam_obj: bpy.types.Object, depth_m: float = 2.6, radius: float = 0.032, mat=None
) -> bpy.types.Object:
    """Create a 3D wireframe pyramid showing CAM_Ref position and FOV frustum."""
    cd = cam_obj.data
    aspect = bpy.context.scene.render.resolution_x / max(1, bpy.context.scene.render.resolution_y)
    half_w = depth_m * (cd.sensor_width * 0.5) / cd.lens
    half_h = half_w / aspect
    M = cam_obj.matrix_world

    origin = M @ Vector((0, 0, 0))
    corners = [
        M @ Vector((-half_w, -half_h, -depth_m)),
        M @ Vector((half_w, -half_h, -depth_m)),
        M @ Vector((half_w, half_h, -depth_m)),
        M @ Vector((-half_w, half_h, -depth_m)),
    ]
    edges = [
        (origin, corners[0]),
        (origin, corners[1]),
        (origin, corners[2]),
        (origin, corners[3]),
        (corners[0], corners[1]),
        (corners[1], corners[2]),
        (corners[2], corners[3]),
        (corners[3], corners[0]),
        # Plumb line from camera eye down to Z = 0
        (origin, Vector((origin.x, origin.y, 0.0))),
    ]

    verts = []
    faces = []
    n_sides = 6
    for a, b in edges:
        axis = b - a
        if axis.length < 1e-5:
            continue
        axis.normalize()
        u = axis.orthogonal().normalized()
        v = axis.cross(u)
        k = len(verts)
        for pt in (a, b):
            for i in range(n_sides):
                ang = 2.0 * math.pi * i / n_sides
                verts.append(pt + (u * math.cos(ang) + v * math.sin(ang)) * radius)
        for i in range(n_sides):
            j = (i + 1) % n_sides
            faces.append((k + i, k + j, k + n_sides + j, k + n_sides + i))

    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    me.update()
    ob = bpy.data.objects.new(name, me)
    if mat is not None:
        ob.data.materials.append(mat)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def aim_camera(cam_obj: bpy.types.Object, target: Vector):
    direction = target - cam_obj.location
    cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def main():
    args = parse_args()
    img_path = Path(args.image).resolve()
    obj_path = Path(args.obj).resolve()
    cam_json = json.loads(Path(args.camera_json).read_text(encoding="utf-8"))
    out_blend = Path(args.out_blend).resolve()
    render_dir = Path(args.render_dir).resolve()
    render_dir.mkdir(parents=True, exist_ok=True)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.filepaths.save_version = 0
    scene = bpy.context.scene

    W = int(cam_json["image_width"])
    H = int(cam_json["image_height"])
    scene.render.engine = "BLENDER_EEVEE"
    scene.render.resolution_x = W
    scene.render.resolution_y = H
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.eevee.taa_render_samples = 8
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    scene.view_settings.exposure = 0.0

    # Clean neutral world so shaded/orbit renders read clearly
    world = bpy.data.worlds.new("RefLayout_World")
    scene.world = world
    bg = _ensure_node_tree(world).nodes.get("Background")
    if bg:
        bg.inputs["Color"].default_value = (0.045, 0.052, 0.068, 1.0)
        bg.inputs["Strength"].default_value = 0.85

    # Soft directional sun for gentle 3D relief in orbit view
    sun_data = bpy.data.lights.new("Key_Sun", "SUN")
    sun_data.energy = 1.1
    sun_obj = bpy.data.objects.new("Key_Sun", sun_data)
    sun_obj.rotation_euler = (math.radians(48), math.radians(15), math.radians(-35))
    scene.collection.objects.link(sun_obj)

    # Import blocking OBJ directly in Y-forward, Z-up
    bpy.ops.wm.obj_import(filepath=str(obj_path), forward_axis="Y", up_axis="Z")
    mesh_objs = [o for o in scene.objects if o.type == "MESH"]
    assert mesh_objs, "Failed to import blocking mesh OBJ"
    mesh_obj = mesh_objs[0]
    mesh_obj.name = "Ref_Blocking_Mesh"
    mesh_obj.data.name = "Ref_Blocking_Mesh"

    # Load reference image
    ref_img = bpy.data.images.load(str(img_path), check_existing=True)
    ref_img.colorspace_settings.name = "sRGB"

    mat_shaded = make_ref_material("MAT_RefProjection", ref_img, unlit=False)
    mat_unlit = make_ref_material("MAT_RefUnlit", ref_img, unlit=True)
    mat_wire = make_wireframe_material("MAT_RefWireframe", ref_img)

    mesh_obj.data.materials.clear()
    mesh_obj.data.materials.append(mat_shaded)

    # Create recovered reference camera CAM_Ref
    cam_data = bpy.data.cameras.new("CAM_Ref")
    cam_data.lens = float(cam_json["focal_length_mm"])
    cam_data.sensor_width = float(cam_json["sensor_width_mm"])
    cam_data.sensor_fit = "HORIZONTAL"
    cam_data.clip_start = 0.1
    cam_data.clip_end = 500.0
    cam_data.show_background_images = True
    bg_img = cam_data.background_images.new()
    bg_img.image = ref_img
    bg_img.alpha = 0.45
    bg_img.frame_method = "FIT"
    bg_img.display_depth = "FRONT"

    cam_ref = bpy.data.objects.new("CAM_Ref", cam_data)
    cam_ref.matrix_world = Matrix(cam_json["pose"]["cam_to_world_4x4"])
    scene.collection.objects.link(cam_ref)
    scene.camera = cam_ref

    # Ground plane grid at Z = 0 and camera frustum guide
    mat_grid = make_emission_mat("MAT_GroundGrid", (0.12, 0.95, 0.42, 1.0), strength=1.15)
    mat_frustum = make_emission_mat("MAT_CamFrustum", (1.0, 0.42, 0.08, 1.0), strength=1.6)

    # Determine adaptive scene extent from foreground/midground vertices
    ys_verts = [v.co.y for v in mesh_obj.data.vertices if 1.0 < v.co.y < 60.0]
    y_med = sorted(ys_verts)[len(ys_verts) // 2] if ys_verts else 14.0
    y_span = max(20.0, min(42.0, y_med * 1.8))
    x_half = max(8.0, min(18.0, y_med * 0.65))

    grid_obj = build_ground_grid("Ground_Plane_Ref", x_half=x_half, y_max=y_span, step=2.0, bar_width=0.032, mat=mat_grid)
    frustum_obj = build_camera_frustum("CAM_Ref_Frustum", cam_ref, depth_m=2.8, radius=0.036, mat=mat_frustum)

    # Create 3/4 Orbit Camera for 3D structure verification
    orbit_data = bpy.data.cameras.new("CAM_Orbit")
    orbit_data.lens = 24.0
    orbit_data.sensor_width = 36.0
    orbit_data.sensor_fit = "HORIZONTAL"
    orbit_data.clip_start = 0.1
    orbit_data.clip_end = 500.0
    cam_orbit = bpy.data.objects.new("CAM_Orbit", orbit_data)
    eye_h = float(cam_json["pose"]["eye_height_m"])
    y_focus = max(10.0, min(22.0, y_med * 0.85))
    cam_orbit.location = Vector((y_focus * 0.82, -y_focus * 0.42, max(8.5, y_focus * 0.62)))
    aim_camera(cam_orbit, Vector((-0.5, y_focus * 0.85, eye_h * 0.85)))
    scene.collection.objects.link(cam_orbit)

    # Save portable blocking_preview.blend (with reference image packed, CAM_Ref active, shaded material)
    frustum_obj.hide_render = True
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(out_blend))

    # Render fast alignment check panels
    pw = int(args.panel_width)
    ph = max(2, int(round(pw * H / W)))
    scene.render.resolution_x = pw
    scene.render.resolution_y = ph

    # 1. CAM_Ref Unlit Textured Reprojection (RGBA transparent background for exact coverage mask, 1 spp = zero TAA jitter)
    scene.eevee.taa_render_samples = 1
    scene.render.film_transparent = True
    scene.render.image_settings.color_mode = "RGBA"
    scene.camera = cam_ref
    grid_obj.hide_render = True
    frustum_obj.hide_render = True
    mesh_obj.data.materials[0] = mat_unlit
    scene.render.filepath = str(render_dir / "panel_cam_reproj.png")
    bpy.ops.render.render(write_still=True)

    # 2. CAM_Ref Wireframe + Z=0 Ground Grid Overlay (opaque dark slate background, cleanly anti-aliased)
    scene.render.film_transparent = False
    scene.render.image_settings.color_mode = "RGB"
    scene.eevee.taa_render_samples = 8
    grid_obj.hide_render = False
    frustum_obj.hide_render = True
    mesh_obj.data.materials[0] = mat_wire
    scene.render.filepath = str(render_dir / "panel_cam_wire.png")
    bpy.ops.render.render(write_still=True)

    # 3. CAM_Orbit 3/4 Elevated Metric 3D View with Z=0 Grid + Camera Frustum
    scene.camera = cam_orbit
    grid_obj.hide_render = False
    frustum_obj.hide_render = False
    mesh_obj.data.materials[0] = mat_shaded
    scene.render.filepath = str(render_dir / "panel_orbit.png")
    bpy.ops.render.render(write_still=True)

    print("BLEND_OK", out_blend, flush=True)


if __name__ == "__main__":
    main()
