"""Unit & negative-control mutation tests for blender_craft_audit.py (pure CPU).

Run without __pycache__:
  python -B -m unittest -v test_craft_audit.py
"""
from __future__ import annotations

import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

SCRIPTS_DIR = Path(__file__).resolve().parent
AUDIT_SCRIPT = SCRIPTS_DIR / "blender_craft_audit.py"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import blender_craft_audit as bca  # noqa: E402


def _write_png(path: Path, w: int, h: int, bit_depth: int, color_type: int, raw_rows: bytes) -> None:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", w, h, bit_depth, color_type, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw_rows, 4)) + chunk(b"IEND", b""))


def _make_test_images(root: Path) -> dict[str, Path]:
    # 16-bit grayscale height PNG (passes Blender 5.3 is_float=True)
    h16 = root / "height_16bit.png"
    rows16 = b"".join(b"\x00" + b"".join(struct.pack(">H", int((x * 16 + y * 16) % 65535)) for x in range(32)) for y in range(32))
    _write_png(h16, 32, 32, 16, 0, rows16)

    # 8-bit grayscale height PNG (negative control: uint8 truncation)
    h8 = root / "height_8bit.png"
    rows8 = b"".join(b"\x00" + bytes((x * 8 + y * 8) % 256 for x in range(32)) for y in range(32))
    _write_png(h8, 32, 32, 8, 0, rows8)

    # 256x256 skyline facade texture (passes skyline >=256px)
    fac = root / "facade_256.png"
    row_f = b"\x00" + bytes([90, 95, 105] * 256)
    _write_png(fac, 256, 256, 8, 2, row_f * 256)

    # Porous tarry glint render (broken wet aggregate patches: passes glint_frag>=0.16, largest_blob<=5.5%, sparkles<=65/10k)
    good_r = root / "render_porous.png"
    w, h = 320, 180
    rows_g = bytearray()
    for y in range(h):
        rows_g.append(0)
        for x in range(w):
            # Soft-rimmed broken wet aggregate glints (not 1px terrazzo glitter or solid mirror slab)
            gx, gy = x % 14, y % 12
            in_core = y >= int(0.55 * h) and (2 <= gx <= 5) and (2 <= gy <= 4) and (((x // 14) + (y // 12)) % 2 == 0)
            in_halo = y >= int(0.55 * h) and (1 <= gx <= 6) and (1 <= gy <= 5) and (((x // 14) + (y // 12)) % 2 == 0)
            v = 185 if in_core else (168 if in_halo else 45)
            rows_g.extend((v, v, v))
    _write_png(good_r, w, h, 8, 2, bytes(rows_g))

    # Smooth plastic mirror puddle render (fails largest_blob>5.5% and glint_frag<0.16)
    bad_r = root / "render_mirror.png"
    rows_b = bytearray()
    for y in range(h):
        rows_b.append(0)
        for x in range(w):
            in_pool = (100 <= x <= 230) and (110 <= y <= 165)
            v = 220 if in_pool else 35
            rows_b.extend((v, v, v))
    _write_png(bad_r, w, h, 8, 2, bytes(rows_b))

    # EEVEE gold-glitter aliased render (3.5x+ isolated sparkles over Cycles porous render)
    glit_r = root / "render_eevee_glitter.png"
    rows_gl = bytearray()
    for y in range(h):
        rows_gl.append(0)
        for x in range(w):
            is_sp = y >= int(0.55 * h) and ((x % 3 == 1) and (y % 3 == 1))
            v = 235 if is_sp else 42
            rows_gl.extend((v, v, v))
    _write_png(glit_r, w, h, 8, 2, bytes(rows_gl))

    # Soft/blurry low-micro-contrast render (fails crispness regression lock vs sharp good_r)
    blur_r = root / "render_blurry.png"
    rows_bl = bytearray()
    for y in range(h):
        rows_bl.append(0)
        for x in range(w):
            v = 95
            rows_bl.extend((v, v, v))
    _write_png(blur_r, w, h, 8, 2, bytes(rows_bl))

    return {"h16": h16, "h8": h8, "fac": fac, "good_r": good_r, "bad_r": bad_r, "glit_r": glit_r, "blur_r": blur_r}


_BUILDER_SCRIPT = r"""
import bpy, bmesh, json, math, sys
from pathlib import Path
from mathutils import Vector

cfg = json.loads(Path(sys.argv[sys.argv.index("--") + 1]).read_text(encoding="utf-8"))
out_dir = Path(cfg["out_dir"])

def clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.filepaths.save_version = 0

def add_box(name, lo, hi, mat=None, subdiv=0, add_uv=True):
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    verts = [bm.verts.new(p) for p in [
        (x0,y0,z0),(x1,y0,z0),(x1,y1,z0),(x0,y1,z0),
        (x0,y0,z1),(x1,y0,z1),(x1,y1,z1),(x0,y1,z1),
    ]]
    for f in [(0,3,2,1),(4,5,6,7),(0,1,5,4),(2,3,7,6),(0,4,7,3),(1,2,6,5)]:
        bm.faces.new([verts[i] for i in f])
    if subdiv > 0:
        bmesh.ops.subdivide_edges(bm, edges=list(bm.edges), cuts=subdiv, use_grid_fill=True)
    bm.to_mesh(me)
    bm.free()
    if add_uv:
        uvl = me.uv_layers.new(name="UVMap")
        for poly in me.polygons:
            n = poly.normal
            ax = max(range(3), key=lambda i: abs(n[i]))
            for li in poly.loop_indices:
                co = me.vertices[me.loops[li].vertex_index].co
                uvl.data[li].uv = (co.y, co.z) if ax == 0 else (co.x, co.z) if ax == 1 else (co.x, co.y)
    me.update()
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    if mat:
        me.materials.append(mat)
    return ob

def build_base(h_path, fac_path):
    clear_scene()
    im_h = bpy.data.images.load(h_path)
    im_h.colorspace_settings.name = "Non-Color"
    im_fac = bpy.data.images.load(fac_path)

    # 1. Ground deck (adaptive 16-bit displacement + two-layer wet Coat + metric UV pitch 2.5m)
    m_deck = bpy.data.materials.new("Deck_PorousWet")
    m_deck.use_nodes = True
    m_deck.displacement_method = "DISPLACEMENT"
    nt = m_deck.node_tree
    bs = nt.nodes["Principled BSDF"]
    out = nt.nodes["Material Output"]
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (0.4, 0.4, 1.0)
    nt.links.new(tc.outputs["UV"], mp.inputs["Vector"])
    tex_h = nt.nodes.new("ShaderNodeTexImage")
    tex_h.image = im_h
    nt.links.new(mp.outputs["Vector"], tex_h.inputs["Vector"])
    disp = nt.nodes.new("ShaderNodeDisplacement")
    disp.inputs["Scale"].default_value = 0.015
    nt.links.new(tex_h.outputs["Color"], disp.inputs["Height"])
    nt.links.new(disp.outputs["Displacement"], out.inputs["Displacement"])
    tex_a = nt.nodes.new("ShaderNodeTexImage")
    tex_a.image = im_fac
    nt.links.new(mp.outputs["Vector"], tex_a.inputs["Vector"])
    nt.links.new(tex_a.outputs["Color"], bs.inputs["Base Color"])
    bs.inputs["Roughness"].default_value = 0.62
    bs.inputs["Coat Weight"].default_value = 0.45
    bs.inputs["Coat Roughness"].default_value = 0.06
    bs.inputs["Coat IOR"].default_value = 1.333

    deck = add_box("Roof_FinishedDeck", (-2, -2, -0.4), (16, 26, 0.0), m_deck, subdiv=2)
    sd = deck.modifiers.new("AdaptiveSubdiv", "SUBSURF")
    sd.use_adaptive_subdivision = True

    # 2. Brick wall (adaptive 16-bit displacement, pitch 1.43m)
    m_wall = bpy.data.materials.new("Brick_Hero")
    m_wall.use_nodes = True
    m_wall.displacement_method = "DISPLACEMENT"
    ntw = m_wall.node_tree
    bsw, outw = ntw.nodes["Principled BSDF"], ntw.nodes["Material Output"]
    tcw, mpw = ntw.nodes.new("ShaderNodeTexCoord"), ntw.nodes.new("ShaderNodeMapping")
    mpw.inputs["Scale"].default_value = (0.7, 0.7, 1.0)
    ntw.links.new(tcw.outputs["UV"], mpw.inputs["Vector"])
    thw = ntw.nodes.new("ShaderNodeTexImage")
    thw.image = im_h
    ntw.links.new(mpw.outputs["Vector"], thw.inputs["Vector"])
    dw = ntw.nodes.new("ShaderNodeDisplacement")
    ntw.links.new(thw.outputs["Color"], dw.inputs["Height"])
    ntw.links.new(dw.outputs["Displacement"], outw.inputs["Displacement"])
    taw = ntw.nodes.new("ShaderNodeTexImage")
    taw.image = im_fac
    ntw.links.new(mpw.outputs["Vector"], taw.inputs["Vector"])
    ntw.links.new(taw.outputs["Color"], bsw.inputs["Base Color"])
    wall = add_box("Foundry_LoadBearingWalls", (-1.0, -2.0, 0.0), (0.0, 26.0, 10.0), m_wall, subdiv=2)
    sw = wall.modifiers.new("AdaptiveSubdiv", "SUBSURF")
    sw.use_adaptive_subdivision = True

    # 3. Single-ply UV-mapped translucent backlit cloth (0.8 kg total mass)
    m_cloth = bpy.data.materials.new("Cloth_Scrim")
    m_cloth.use_nodes = True
    ntc = m_cloth.node_tree
    bsc, outc = ntc.nodes["Principled BSDF"], ntc.nodes["Material Output"]
    bsc.inputs["Base Color"].default_value = (0.45, 0.42, 0.38, 1.0)
    bsc.inputs["Alpha"].default_value = 0.88
    trl = ntc.nodes.new("ShaderNodeBsdfTranslucent")
    trl.inputs["Color"].default_value = (0.65, 0.60, 0.55, 1.0)
    mixs = ntc.nodes.new("ShaderNodeMixShader")
    mixs.inputs["Fac"].default_value = 0.45
    ntc.links.new(bsc.outputs["BSDF"], mixs.inputs[1])
    ntc.links.new(trl.outputs["BSDF"], mixs.inputs[2])
    ntc.links.new(mixs.outputs["Shader"], outc.inputs["Surface"])

    me_c = bpy.data.meshes.new("Wind_Scrim")
    nx, ny = 10, 8
    verts, faces = [], []
    for j in range(ny + 1):
        for i in range(nx + 1):
            u, v = i / nx, j / ny
            verts.append((12.0 + 0.06 * math.sin(u * 9.0 + v * 5.0), 10.0 + u * 1.6, 2.2 - v * 1.1))
            if i and j:
                k = len(verts) - 1
                faces.append((k - nx - 2, k - nx - 1, k, k - 1))
    me_c.from_pydata(verts, [], faces)
    uvc = me_c.uv_layers.new(name="UVMap")
    for p in me_c.polygons:
        for li in p.loop_indices:
            vi = me_c.loops[li].vertex_index
            uvc.data[li].uv = ((vi % (nx + 1)) / nx, (vi // (nx + 1)) / ny)
    me_c.update()
    cloth = bpy.data.objects.new("Wind_Scrim", me_c)
    bpy.context.scene.collection.objects.link(cloth)
    me_c.materials.append(m_cloth)
    cmod = cloth.modifiers.new("Cloth", "CLOTH")
    cmod.settings.mass = 0.8 / len(me_c.vertices)

    # 4. Semi-gantry crane with elevated runway rail + columns to Z=0 + ground rail
    m_steel = bpy.data.materials.new("Steel")
    m_steel.use_nodes = True
    add_box("Crane_PrimaryBox", (0.5, 11.3, 7.0), (10.5, 12.7, 8.2), m_steel)
    add_box("Crane_EndTruck_A", (0.4, 11.2, 6.6), (1.0, 12.8, 7.0), m_steel)
    add_box("Crane_RunwayRail_West", (0.3, 6.0, 6.0), (0.9, 18.0, 6.6), m_steel)
    add_box("Crane_RunwayCol_1", (0.3, 7.5, 0.0), (0.9, 8.1, 6.0), m_steel)
    add_box("Crane_RunwayCol_2", (0.3, 15.9, 0.0), (0.9, 16.5, 6.0), m_steel)
    add_box("Crane_Leg_East", (10.0, 11.3, 0.15), (10.6, 12.7, 7.0), m_steel)
    add_box("Crane_GroundRail_East", (10.1, 6.0, 0.0), (10.5, 18.0, 0.15), m_steel)

    # 5. Unstretched grounded donors
    m_prop = bpy.data.materials.new("PropConcrete")
    m_prop.use_nodes = True
    j_obj = add_box("Jersey_Clean", (3.0, 7.0, 0.0), (5.4, 7.61, 0.813), m_prop)
    j_obj["source_cc0"] = "concrete_road_barrier"
    d_obj = add_box("Drum_Clean", (1.2, 6.0, 0.0), (1.77, 6.57, 0.851), m_prop)
    d_obj["source_cc0"] = "Barrel_01"

    # 6. Articulated textured skyline (256px facade tex)
    m_sky = bpy.data.materials.new("Skyline_Textured")
    m_sky.use_nodes = True
    nts = m_sky.node_tree
    ts = nts.nodes.new("ShaderNodeTexImage")
    ts.image = im_fac
    nts.links.new(ts.outputs["Color"], nts.nodes["Principled BSDF"].inputs["Base Color"])
    for idx, x in enumerate((0.0, 18.0, -16.0)):
        add_box(f"City_Tower_{idx:02d}", (x - 5.0, 58.0, -10.0), (x + 5.0, 68.0, 35.0), m_sky)

    # Camera looking +Y
    cam_d = bpy.data.cameras.new("CAM_Hero")
    cam_d.lens = 24.0
    cam_o = bpy.data.objects.new("CAM_Hero", cam_d)
    cam_o.location = (5.0, 0.0, 1.65)
    cam_o.rotation_euler = (math.radians(88.0), 0.0, 0.0)
    bpy.context.scene.collection.objects.link(cam_o)
    bpy.context.scene.camera = cam_o
    bpy.ops.file.pack_all()

# Base passing scene
build_base(cfg["h16"], cfg["fac"])
bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / "pass_scene.blend"))

# Mutation 1a: tessellation uint8 + no adaptive subsurf
build_base(cfg["h8"], cfg["fac"])
bpy.data.objects["Roof_FinishedDeck"].modifiers.clear()
bpy.data.materials["Deck_PorousWet"].displacement_method = "BUMP"
bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / "mut_tess_u8.blend"))

# Mutation 1b: tessellation AO->Base Color + double-relief (BOTH + height->Normal)
build_base(cfg["h16"], cfg["fac"])
m_d = bpy.data.materials["Deck_PorousWet"]
m_d.displacement_method = "BOTH"
nt = m_d.node_tree
bs = nt.nodes["Principled BSDF"]
ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
mx = nt.nodes.new("ShaderNodeMix")
mx.data_type, mx.blend_type = "RGBA", "MULTIPLY"
orig_bc = bs.inputs["Base Color"].links[0].from_socket
nt.links.new(orig_bc, mx.inputs[6])
nt.links.new(ao.outputs["Color"], mx.inputs[7])
nt.links.new(mx.outputs[2], bs.inputs["Base Color"])
h_tex = next(n for n in nt.nodes if n.type == "TEX_IMAGE" and n.image and "height_16bit" in n.image.name)
bmp = nt.nodes.new("ShaderNodeBump")
nt.links.new(h_tex.outputs["Color"], bmp.inputs["Height"])
nt.links.new(bmp.outputs["Normal"], bs.inputs["Normal"])
bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / "mut_tess_ao_dbl.blend"))

# Mutation 2: wetness zero coat + crushed roughness
build_base(cfg["h16"], cfg["fac"])
bs = bpy.data.materials["Deck_PorousWet"].node_tree.nodes["Principled BSDF"]
bs.inputs["Coat Weight"].default_value = 0.0
bs.inputs["Roughness"].default_value = 0.08
bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / "mut_wet.blend"))

# Mutation 3a: cloth solidify 1.2mm + no UV + 350kg mass + opaque cardboard
build_base(cfg["h16"], cfg["fac"])
cl = bpy.data.objects["Wind_Scrim"]
for _uv in list(cl.data.uv_layers):
    cl.data.uv_layers.remove(_uv)
cl.modifiers["Cloth"].settings.mass = 0.5
sol = cl.modifiers.new("Cardboard", "SOLIDIFY")
sol.thickness = 0.0012
m_op = bpy.data.materials.new("OpaqueCardboard")
m_op.use_nodes = True
m_op.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.15, 0.13, 0.11, 1.0)
cl.data.materials[0] = m_op
bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / "mut_cloth_cardboard.blend"))

# Mutation 3b: cloth applied double-walled shell (no SOLIDIFY modifier left!)
build_base(cfg["h16"], cfg["fac"])
cl = bpy.data.objects["Wind_Scrim"]
sol = cl.modifiers.new("Cardboard", "SOLIDIFY")
sol.thickness = 0.0015
bpy.context.view_layer.objects.active = cl
cl.select_set(True)
bpy.ops.object.modifier_apply(modifier="Cardboard")
bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / "mut_cloth_shell.blend"))

# Mutation 4: mechanism missing runway/columns/ground rail + brick corbel + DOF obstacle
build_base(cfg["h16"], cfg["fac"])
for nm in ("Crane_EndTruck_A", "Crane_RunwayRail_West", "Crane_RunwayCol_1", "Crane_RunwayCol_2", "Crane_GroundRail_East"):
    bpy.data.objects.remove(bpy.data.objects[nm], do_unlink=True)
add_box("Crane_WallCorbel", (0.0, 11.4, 5.5), (0.8, 12.6, 7.0), bpy.data.materials["Steel"])
add_box("Obstacle_Stair", (5.0, 14.0, 0.0), (7.0, 15.0, 9.0), bpy.data.materials["Steel"])
bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / "mut_mech.blend"))

# Mutation 5: donors 1.83x stretch + floating drum + bad asphalt UV pitch
build_base(cfg["h16"], cfg["fac"])
bpy.data.objects["Jersey_Clean"].scale = (1.533, 1.402, 0.836)
bpy.data.objects["Drum_Clean"].location.z += 0.035
mp = next(n for n in bpy.data.materials["Deck_PorousWet"].node_tree.nodes if n.type == "MAPPING")
mp.inputs["Scale"].default_value = (0.15, 0.15, 1.0)
bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / "mut_donors.blend"))

# Mutation 6: skyline bare untextured boxes (<120 tris, 0px tex)
build_base(cfg["h16"], cfg["fac"])
m_bare = bpy.data.materials.new("BareGrey")
m_bare.use_nodes = True
for idx in range(3):
    bpy.data.objects[f"City_Tower_{idx:02d}"].data.materials[0] = m_bare
bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / "mut_skyline.blend"))

# Mutation 7: extra 9mm Coat Normal bump + short-stub runway + wall-offset columns
build_base(cfg["h16"], cfg["fac"])
nt_d = bpy.data.materials["Deck_PorousWet"].node_tree
bs_d = nt_d.nodes["Principled BSDF"]
bn_bad = nt_d.nodes.new("ShaderNodeBump")
bn_bad.inputs["Distance"].default_value = 0.0095
nt_d.links.new(bn_bad.outputs["Normal"], bs_d.inputs["Coat Normal"])
# Shrink runway & ground rail to 7m stub (<42% of 28m deck) and offset columns 0.55m away from runway
for nm in ("Crane_RunwayRail_West", "Crane_GroundRail_East"):
    ob = bpy.data.objects[nm]
    for v in ob.data.vertices:
        v.co.y = 12.0 + (v.co.y - 12.0) * (7.0 / 12.0)
    ob.data.update()
for nm in ("Crane_RunwayCol_1", "Crane_RunwayCol_2"):
    ob = bpy.data.objects[nm]
    for v in ob.data.vertices:
        v.co.x -= 1.00
        v.co.y = 12.0 + (v.co.y - 12.0) * (6.0 / 12.0)
    ob.data.update()
# Add steel bracket connecting offset columns to runway so load path stays connected while testing alignment check
add_box("Crane_RunwayBracket_1", (-0.5, 9.4, 5.6), (0.9, 10.2, 6.0), bpy.data.materials["Steel"])
bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / "mut_v9_lessons.blend"))

# Mutation 8: Swiss-cheese procedural noise cutout + 65-node procedural shader soup
build_base(cfg["h16"], cfg["fac"])
m_ch = bpy.data.materials.new("Crane_CheeseSoup")
m_ch.use_nodes = True
nt_c = m_ch.node_tree
bs_c = nt_c.nodes["Principled BSDF"]
n_tex = nt_c.nodes.new("ShaderNodeTexNoise")
mr_tight = nt_c.nodes.new("ShaderNodeMapRange")
mr_tight.inputs[1].default_value = 0.45
mr_tight.inputs[2].default_value = 0.52
mx_c = nt_c.nodes.new("ShaderNodeMix")
mx_c.data_type = "RGBA"
mx_c.inputs[6].default_value = (0.75, 0.55, 0.08, 1.0)
mx_c.inputs[7].default_value = (0.04, 0.03, 0.03, 1.0)
nt_c.links.new(n_tex.outputs["Fac"], mr_tight.inputs[0])
nt_c.links.new(mr_tight.outputs[0], mx_c.inputs[0])
nt_c.links.new(mx_c.outputs[2], bs_c.inputs["Base Color"])
for _i in range(60):
    nt_c.nodes.new("ShaderNodeMath")
bpy.data.objects["Crane_PrimaryBox"].data.materials[0] = m_ch
bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / "mut_shading_cheese.blend"))

# Mutation 9: pasted constant RGB world sun disc + razor-hard 0.8deg sun + cold blue fill card
build_base(cfg["h16"], cfg["fac"])
w_bad = bpy.data.worlds.new("PastedDiscWorld")
w_bad.use_nodes = True
wn = w_bad.node_tree
w_mix = wn.nodes.new("ShaderNodeMixRGB")
w_mix.inputs["Color2"].default_value = (48.0, 28.0, 12.0, 1.0)
wn.links.new(w_mix.outputs["Color"], wn.nodes["Background"].inputs["Color"])
bpy.context.scene.world = w_bad
sun_d = bpy.data.lights.new("HardDesertSun", "SUN")
sun_d.energy = 6.0
sun_d.angle = math.radians(0.8)
bpy.context.scene.collection.objects.link(bpy.data.objects.new("HardDesertSun", sun_d))
fill_d = bpy.data.lights.new("ColdBlueFill", "AREA")
fill_d.energy = 15.0
fill_d.color = (0.75, 0.85, 1.0)
bpy.context.scene.collection.objects.link(bpy.data.objects.new("ColdBlueFill", fill_d))
bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / "mut_lighting_bad.blend"))

# Mutation 10: unrequested 3D FONT text + invented stencil decal image on prop
build_base(cfg["h16"], cfg["fac"])
fc = bpy.data.curves.new("InventedSign", "FONT")
fc.body = "SECTOR 07"
fo = bpy.data.objects.new("InventedSign", fc)
bpy.context.scene.collection.objects.link(fo)
im_st = bpy.data.images.load(cfg["fac"])
im_st.name = "cargo_lot19_stencil.png"
m_st = bpy.data.materials.new("Crate_WithStencil")
m_st.use_nodes = True
nt_s = m_st.node_tree
tx_s = nt_s.nodes.new("ShaderNodeTexImage")
tx_s.image = im_st
nt_s.links.new(tx_s.outputs["Color"], nt_s.nodes["Principled BSDF"].inputs["Base Color"])
bpy.data.objects["Jersey_Clean"].data.materials.append(m_st)
bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / "mut_signage.blend"))
"""


class CraftAuditTests(unittest.TestCase):
    tmp_ctx: tempfile.TemporaryDirectory[str]
    root: Path
    imgs: dict[str, Path]

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp_ctx = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp_ctx.name)
        cls.imgs = _make_test_images(cls.root)
        (cls.root / "hydrology_meta.json").write_text(json.dumps({"pool_fraction": 0.09}), encoding="utf-8")
        (cls.root / "skyline.spz").write_bytes(b"SPZ_DUMMY_HEADER")
        cfg_p = cls.root / "build_cfg.json"
        cfg_p.write_text(json.dumps({"out_dir": str(cls.root), "h16": str(cls.imgs["h16"]), "h8": str(cls.imgs["h8"]), "fac": str(cls.imgs["fac"])}), encoding="utf-8")
        builder = cls.root / "build_fixtures.py"
        builder.write_text(_BUILDER_SCRIPT, encoding="utf-8")
        proc = subprocess.run(
            [bca.find_blender_executable(), "--background", "--factory-startup", "--threads", "2", "--python-exit-code", "1", "--python", str(builder), "--", str(cfg_p)],
            capture_output=True, text=True, timeout=90,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Fixture builder failed:\n{proc.stderr}\n{proc.stdout}")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp_ctx.cleanup()

    def _run_audit(self, blend_name: str, *, checks: str = "all", render: Path | None = None, eevee_render: Path | None = None, ref: Path | None = None, champion_render: Path | None = None, blueprint: dict | None = None, allow_text: bool = False) -> tuple[int, dict]:
        out_dir = self.root / f"out_{blend_name}_{checks.replace(',', '_')}"
        cmd = [sys.executable, "-B", str(AUDIT_SCRIPT), "--blend", str(self.root / blend_name), "--out", str(out_dir), "--checks", checks, "--strict", "--threads", "2"]
        if allow_text:
            cmd.append("--allow-text")
        if render is not None:
            cmd.extend(["--render", str(render)])
        if eevee_render is not None:
            cmd.extend(["--eevee-render", str(eevee_render)])
        if ref is not None:
            cmd.extend(["--ref", str(ref)])
        if champion_render is not None:
            cmd.extend(["--champion-render", str(champion_render)])
        if blueprint is not None:
            bp_p = out_dir / "blueprint.json"
            out_dir.mkdir(parents=True, exist_ok=True)
            bp_p.write_text(json.dumps(blueprint), encoding="utf-8")
            cmd.extend(["--blueprint", str(bp_p)])
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        self.assertIn(proc.returncode, (0, 1), f"Audit crashed:\n{proc.stderr}\n{proc.stdout}")
        rep = json.loads((out_dir / "craft_audit.json").read_text(encoding="utf-8"))
        self.assertTrue(rep["sha256_unchanged"], "Input .blend SHA-256 must stay immutable")
        return proc.returncode, rep

    def test_01_passing_scene_clears_all_six_checks(self) -> None:
        rc, rep = self._run_audit("pass_scene.blend", checks="all", render=self.imgs["good_r"])
        self.assertEqual(rc, 0, f"Unexpected blockers: {rep['blocking_failures']}")
        self.assertTrue(rep["passed"])
        self.assertEqual(rep["blocking_count"], 0)
        self.assertGreaterEqual(rep["metrics"]["cloth"][0]["backlight_transmittance"], 0.04)

    def test_02_mutation_tessellation_uint8_and_missing_adaptive(self) -> None:
        rc, rep = self._run_audit("mut_tess_u8.blend", checks="tessellation")
        self.assertEqual(rc, 1)
        lines = "\n".join(f["line"] for f in rep["blocking_failures"])
        self.assertIn("adaptive_subsurf=False", lines)
        self.assertIn("uint8 height/disp map", lines)

    def test_03_mutation_tessellation_ao_albedo_and_double_relief(self) -> None:
        rc, rep = self._run_audit("mut_tess_ao_dbl.blend", checks="tessellation")
        self.assertEqual(rc, 1)
        lines = "\n".join(f["line"] for f in rep["blocking_failures"])
        self.assertIn("ShaderNodeAmbientOcclusion", lines)
        self.assertIn("double-wires", lines)

    def test_04_mutation_wetness_shader_mirror_render_and_hydrology(self) -> None:
        bad_hydro = self.root / "bad_hydrology.json"
        bad_hydro.write_text(json.dumps({"pool_fraction": 0.45}), encoding="utf-8")
        rc, rep = self._run_audit("mut_wet.blend", checks="wetness", render=self.imgs["bad_r"], blueprint={"hydrology_meta": str(bad_hydro)})
        self.assertEqual(rc, 1)
        lines = "\n".join(f["line"] for f in rep["blocking_failures"])
        self.assertIn("Coat Weight=0.00", lines)
        self.assertIn("Roughness crushed", lines)
        self.assertIn("pool_fraction=0.450", lines)
        self.assertIn("largest_blob=", lines)

    def test_05_mutation_cloth_cardboard_mass_solidify_uv_and_backlight(self) -> None:
        rc, rep = self._run_audit("mut_cloth_cardboard.blend", checks="cloth")
        self.assertEqual(rc, 1)
        lines = "\n".join(f["line"] for f in rep["blocking_failures"])
        self.assertIn("SOLIDIFY=1.20mm", lines)
        self.assertIn("uv_layers=0", lines)
        self.assertIn("total_mass=", lines)
        self.assertIn("translucent=False", lines)
        self.assertIn("backlight_transmittance=", lines)

    def test_06_mutation_cloth_applied_double_walled_shell(self) -> None:
        rc, rep = self._run_audit("mut_cloth_shell.blend", checks="cloth")
        self.assertEqual(rc, 1)
        lines = "\n".join(f["line"] for f in rep["blocking_failures"])
        self.assertIn("applied double-wall shell=", lines)

    def test_07_mutation_mechanism_corbel_missing_rails_and_dof(self) -> None:
        bp = {"dof": [{"object_pattern": r"^Crane_PrimaryBox$", "axis": "Y", "min_delta_m": -1.0, "max_delta_m": 3.0}]}
        rc, rep = self._run_audit("mut_mech.blend", checks="mechanism", blueprint=bp)
        self.assertEqual(rc, 1)
        lines = "\n".join(f["line"] for f in rep["blocking_failures"])
        self.assertIn("broken load path", lines)
        self.assertIn("direct crane mount on masonry/cladding", lines)
        self.assertIn("elevated_runway_rail=0", lines)
        self.assertIn("runway_columns=0", lines)
        self.assertIn("ground_rail=0", lines)
        self.assertIn("DOF collision", lines)

    def test_08_mutation_donors_aniso_scale_float_and_uv_pitch(self) -> None:
        rc, rep = self._run_audit("mut_donors.blend", checks="donors")
        self.assertEqual(rc, 1)
        lines = "\n".join(f["line"] for f in rep["blocking_failures"])
        self.assertIn("Jersey_Clean: aniso_scale=1.83x", lines)
        self.assertIn("Drum_Clean: ground_gap=+35.0mm", lines)
        self.assertIn("uv_tile_pitch=", lines)

    def test_09_mutation_skyline_bare_boxes_and_spz_override(self) -> None:
        rc_fail, rep_fail = self._run_audit("mut_skyline.blend", checks="skyline")
        self.assertEqual(rc_fail, 1)
        self.assertIn("bare boxes", rep_fail["blocking_failures"][0]["line"])

        rc_pass, rep_pass = self._run_audit("mut_skyline.blend", checks="skyline", blueprint={"skyline_spz": str(self.root / "skyline.spz")})
        self.assertEqual(rc_pass, 0, f"SPZ override should pass: {rep_pass['blocking_failures']}")
        self.assertEqual(rep_pass["metrics"]["skyline"]["mode"], "3dgs_spz")

    def test_10_v9_lessons_eevee_glitter_coat_bump_stub_runway_and_offset_cols(self) -> None:
        # Clean pass with matching Cycles + EEVEE porous renders
        rc_ok, rep_ok = self._run_audit("pass_scene.blend", checks="wetness,mechanism", render=self.imgs["good_r"], eevee_render=self.imgs["good_r"])
        self.assertEqual(rc_ok, 0, f"Matching Cycles/EEVEE should pass: {rep_ok['blocking_failures']}")
        # Failing mutation catches all 4 compiled v9 lessons
        rc_bad, rep_bad = self._run_audit("mut_v9_lessons.blend", checks="wetness,mechanism", render=self.imgs["good_r"], eevee_render=self.imgs["glit_r"])
        self.assertEqual(rc_bad, 1)
        lines = "\n".join(f["line"] for f in rep_bad["blocking_failures"])
        self.assertIn("extra Coat Normal bump", lines)
        self.assertIn("EEVEE deck sparkle aliasing", lines)
        self.assertIn("short stub", lines)
        self.assertIn("no proud wide-flange column aligned under runway", lines)

    def test_11_crispness_micro_contrast_regression_lock(self) -> None:
        rc_ok, rep_ok = self._run_audit("pass_scene.blend", checks="crispness", render=self.imgs["good_r"], ref=self.imgs["good_r"], champion_render=self.imgs["good_r"])
        self.assertEqual(rc_ok, 0, f"Crisp render should pass: {rep_ok['blocking_failures']}")
        rc_bad, rep_bad = self._run_audit("pass_scene.blend", checks="crispness", render=self.imgs["blur_r"], ref=self.imgs["good_r"], champion_render=self.imgs["good_r"])
        self.assertEqual(rc_bad, 1)
        lines = "\n".join(f["line"] for f in rep_bad["blocking_failures"])
        self.assertIn("BLOCK crispness", lines)
        self.assertIn("all-time champion", lines)

    def test_12_localized_muddy_region_caught_by_scene_agnostic_3x3_grid(self) -> None:
        # Build a sharp textured image (nonzero high-freq contrast across all 3x3 cells) and muddy ONLY top-right + mid-right
        w, h = 320, 180
        sharp_p = self.root / "sharp_grid.png"
        local_mud_p = self.root / "local_muddy_right.png"
        rows_s, rows_m = bytearray(), bytearray()
        for y in range(h):
            rows_s.append(0)
            rows_m.append(0)
            for x in range(w):
                v = 110 + (48 if ((x // 3 + y // 3) % 2 == 0) else -48)
                rows_s.extend((v, v, v))
                in_muddy = (x >= (2 * w) // 3) and (y < (2 * h) // 3)
                vm = 110 if in_muddy else v
                rows_m.extend((vm, vm, vm))
        _write_png(sharp_p, w, h, 8, 2, bytes(rows_s))
        _write_png(local_mud_p, w, h, 8, 2, bytes(rows_m))

        rc_ok, rep_ok = self._run_audit("pass_scene.blend", checks="crispness", render=sharp_p, ref=sharp_p, champion_render=sharp_p)
        self.assertEqual(rc_ok, 0, f"Identical sharp grid should pass: {rep_ok['blocking_failures']}")
        # Localized muddying in arbitrary right-hand cells (not Bay-04 wall/deck!) must still block
        rc_bad, rep_bad = self._run_audit("pass_scene.blend", checks="crispness", render=local_mud_p, ref=sharp_p, champion_render=sharp_p)
        self.assertEqual(rc_bad, 1, f"Localized muddying must fail 3x3 P25 crispness lock: {rep_bad['metrics']}")
        lines = "\n".join(f["line"] for f in rep_bad["blocking_failures"])
        self.assertIn("grid_p25_grad", lines)
        self.assertIn("right", lines)

    def test_13_shading_cheese_cutout_and_node_soup_caught(self) -> None:
        rc_ok, rep_ok = self._run_audit("pass_scene.blend", checks="shading")
        self.assertEqual(rc_ok, 0, f"Clean PBR scene should pass shading: {rep_ok['blocking_failures']}")
        rc_bad, rep_bad = self._run_audit("mut_shading_cheese.blend", checks="shading")
        self.assertEqual(rc_bad, 1)
        lines = "\n".join(f["line"] for f in rep_bad["blocking_failures"])
        self.assertIn("node soup", lines)
        self.assertIn("procedural noise cutout", lines)

    def test_14_lighting_pasted_disc_hard_sun_and_cold_fill_caught(self) -> None:
        # Build a warm hazy-sunset synthetic reference (warm shadows B/R ~0.55, hazy upper sky)
        w, h = 160, 90
        warm_ref = self.root / "ref_warm_hazy.png"
        rows = bytearray()
        for y in range(h):
            rows.append(0)
            for _x in range(w):
                if y < h // 2:
                    rows.extend((215, 185, 160))  # hazy pale sunset sky
                else:
                    rows.extend((55, 42, 30))     # warm shaded floor (B/R = 0.55)
        _write_png(warm_ref, w, h, 8, 2, bytes(rows))

        rc_ok, rep_ok = self._run_audit("pass_scene.blend", checks="lighting", ref=warm_ref)
        self.assertEqual(rc_ok, 0, f"Clean lighting scene should pass: {rep_ok['blocking_failures']}")
        rc_bad, rep_bad = self._run_audit("mut_lighting_bad.blend", checks="lighting", ref=warm_ref)
        self.assertEqual(rc_bad, 1)
        lines = "\n".join(f["line"] for f in rep_bad["blocking_failures"])
        self.assertIn("pasted clipped sun disc", lines)
        self.assertIn("too hard for hazy/clouded reference sky", lines)
        self.assertIn("cold-blue fill light", lines)

    def test_15_signage_unrequested_text_caught_and_allow_text_passes(self) -> None:
        rc_ok, rep_ok = self._run_audit("pass_scene.blend", checks="signage")
        self.assertEqual(rc_ok, 0, f"Clean scene without text should pass: {rep_ok['blocking_failures']}")
        rc_bad, rep_bad = self._run_audit("mut_signage.blend", checks="signage")
        self.assertEqual(rc_bad, 1)
        lines = "\n".join(f["line"] for f in rep_bad["blocking_failures"])
        self.assertIn("InventedSign", lines)
        self.assertIn("cargo_lot19_stencil.png", lines)
        rc_allow, _ = self._run_audit("mut_signage.blend", checks="signage", allow_text=True)
        self.assertEqual(rc_allow, 0)


if __name__ == "__main__":
    unittest.main()
