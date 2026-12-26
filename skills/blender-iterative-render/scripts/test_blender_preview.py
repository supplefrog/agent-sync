#!/usr/bin/env python3
"""Golden-Zone Adversarial Regression Suite for `blender-iterative-render` scripts.

Covers every critical correctness invariant across:
- `blender_preview.py` (manifest locking, PNG SHA-256, OOM settings_hash, batch authoritative gates)
- `blender_diagnostics.py` (lint 5.3 compositor_effects/instanced SSS/waiver types/group-bump, xray identity/hidden instances & OBJECT slots, ab-crop exception restore, planar active verts)
- `blender_render_ops.py` (playblast multi-material/shared-mesh/nested-GN/user-count restore, retry classification, clip callback worker kill & ffprobe truncation gate)
- `blender_audit.py` & `blender_contract_v2.py` (parity interior-vertex/GeoNodes/F-curve-modifier/empty/NaN, v1 NaN rejection, unhashed v2 staleness, exclusion_zone intersecting triangles & empty zone)
- `blender_golden_flip.py` & `blender_qa_brief.py` (NVIDIA FLIP applyMagma=False, Blender OIIO no-PIL, GOLDEN_UNVERIFIED, atomic bless, fail-closed QA spec/blend/tamper checks)
- `blender_lightgroup_relight.py` (Fritsch-Carlson identity curve, safe DOM, missing-pass & non-finite f16 rejection)

Run with: `python -B scripts/test_blender_preview.py`
"""
from __future__ import annotations

import json
import os
import py_compile
import shutil
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
from pathlib import Path
from types import SimpleNamespace

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import blender_golden_flip
import blender_lightgroup_relight
import blender_preview
import blender_qa_brief
import blender_render_ops


def _make_png(path: Path, rgb: tuple[int, int, int], size: tuple[int, int] = (32, 32)) -> None:
    from PIL import Image

    img = Image.new("RGB", size, rgb)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path)


def test_1_py_compile() -> None:
    scripts = sorted(SCRIPT_DIR.glob("*.py"))
    assert len(scripts) >= 10, f"Expected >= 10 scripts, got {len(scripts)}"
    # Compile in memory so running with `python -B` never creates scripts/__pycache__/!
    for sp in scripts:
        compile(sp.read_text(encoding="utf-8"), str(sp), "exec")
    print(f"[PASS] 1. syntax compile OK ({len(scripts)} scripts, zero bytecode written)")


def test_2_golden_flip_manifest_oom_and_qa_brief() -> None:
    import numpy as np

    # 2a. NVIDIA FLIP raw scalar check (applyMagma=False -> exact 0.0 on identical black!)
    blk = np.zeros((32, 32, 3), dtype=np.float32)
    backend, ver, err = blender_golden_flip.compute_error_map(blk, blk, backend="auto")
    assert float(err.mean()) == 0.0, f"Expected exact 0.0 on identical black ({backend} {ver}), got {float(err.mean())}"

    # 2b. OOM recovery settings_hash stability & strict retry classification
    base_s = {
        "blender_version": "5.3.0", "engine": "CYCLES", "device": "OPTIX", "denoiser": "OPTIX",
        "fixed_seed": True, "safe_bvh": False, "persistent_data": False, "fast": True,
        "scale": 60, "samples": 16, "crop": None, "compositor": True,
    }
    h_norm = blender_preview._settings_hash(base_s)
    h_safe = blender_preview._settings_hash({**base_s, "safe_bvh": True})
    h_cpu_ov = blender_preview._settings_hash({**base_s, "device": "CPU", "denoiser": "OPENIMAGEDENOISE", "override_settings_hash": h_norm})
    assert h_norm == h_safe == h_cpu_ov, f"OOM retry/fallback diverged settings_hash: {h_norm} vs {h_safe} vs {h_cpu_ov}"
    assert not blender_render_ops._is_retryable_gpu_failure(1, "Traceback (most recent call last):\n  RuntimeError: CUDA helper bug\n", False)
    assert blender_render_ops._is_retryable_gpu_failure(7, "Traceback (most recent call last):\n  File \"x.py\", line 1\nRuntimeError: Error: System is out of GPU memory\n", False)
    assert blender_render_ops._is_retryable_gpu_failure(1, "Illegal address in CUDA queue copy_from_device", False)
    assert not blender_render_ops._is_retryable_gpu_failure(2, "CUDA out of memory", False)

    with tempfile.TemporaryDirectory(prefix="adv_gf_r3_") as td:
        root = Path(td)
        pdir = root / "preview" / "style"
        gdir = root / "work" / "goldens" / "frames"
        ddir = root / "preview" / "diffs"
        fake_blend = root / "staging.blend"
        fake_blend.write_bytes(b"BLENDER-test-payload-v1")
        spec_p = root / "DESIGN_SPEC.md"
        spec_p.write_text("# Spec\nKeep background neutral.\n", encoding="utf-8")

        _make_png(pdir / "15.png", (10, 20, 30))
        _make_png(pdir / "30.png", (40, 50, 60))
        _make_png(pdir / "45.png", (70, 80, 90))
        _make_png(pdir / "60.png", (100, 110, 120))

        # 2c. Concurrent manifest writes across 4 threads must preserve ALL 4 entries!
        errs_thr: list[Exception] = []
        def _wr(fr_num: int) -> None:
            try:
                blender_preview._update_render_manifest(pdir, [fr_num], fake_blend, base_s)
            except Exception as exc:
                errs_thr.append(exc)
        threads = [threading.Thread(target=_wr, args=(fn,)) for fn in (15, 30, 45, 60)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errs_thr, f"Concurrent manifest update failed: {errs_thr}"
        m_data = json.loads((pdir / ".render-manifest.json").read_text(encoding="utf-8"))
        assert set(m_data["frames"].keys()) == {"15", "30", "45", "60"}, f"Lost concurrent manifest frame(s): {m_data['frames'].keys()}"
        assert all(v.get("png_sha256") for v in m_data["frames"].values()), "Missing png_sha256 in render manifest"

        # 2d. Atomic bless: 1 valid + 1 missing frame MUST fail AND leave goldens untouched!
        r_atom = blender_golden_flip.run_bless(SimpleNamespace(
            preview_dir=str(pdir), golden_dir=str(gdir), diff_dir=str(ddir),
            frames="15,999", zones="all", blend=str(fake_blend), allow_stale=False,
        ))
        assert not r_atom["passed"] and r_atom["blessed_count"] == 0 and not (gdir / "15.png").exists(), f"Non-atomic bless wrote golden on failure: {r_atom}"

        # Valid bless of 15,30
        r_bl = blender_golden_flip.run_bless(SimpleNamespace(
            preview_dir=str(pdir), golden_dir=str(gdir), diff_dir=str(ddir),
            frames="15,30", zones="all", blend=str(fake_blend), allow_stale=False,
        ))
        assert r_bl["passed"] and r_bl["blessed_count"] == 2, f"Valid bless failed: {r_bl}"

        # 2e. Deleting golden manifest.json MUST fail closed (GOLDEN_UNVERIFIED)!
        g_man = gdir.parent / "manifest.json"
        g_man_bak = g_man.read_text(encoding="utf-8")
        g_man.unlink()
        r_unv = blender_golden_flip.run_check(SimpleNamespace(
            preview_dir=str(pdir), golden_dir=str(gdir), diff_dir=str(ddir),
            frames="15", zones="all", exclude_zones="", blend=str(fake_blend),
            backend="auto", max_mean=0.045, max_p95=0.14, allow_stale=False, allow_missing_golden=False,
        ))
        assert not r_unv["passed"] and r_unv["results"][0]["status"] == "GOLDEN_UNVERIFIED", f"Deleted golden manifest passed: {r_unv}"
        g_man.write_text(g_man_bak, encoding="utf-8")

        # 2f. Same-name candidate PNG replacement after manifest MUST fail both golden-flip and qa-brief!
        _make_png(pdir / "15.png", (11, 22, 33))
        r_rep = blender_golden_flip.run_check(SimpleNamespace(
            preview_dir=str(pdir), golden_dir=str(gdir), diff_dir=str(ddir),
            frames="15", zones="all", exclude_zones="", blend=str(fake_blend),
            backend="auto", max_mean=0.045, max_p95=0.14, allow_stale=False, allow_missing_golden=False,
        ))
        assert not r_rep["passed"] and r_rep["results"][0]["status"] == "STALE_OR_MISMATCH", f"Replaced candidate PNG passed golden-flip: {r_rep}"

        qa_rep = blender_qa_brief.run_qa_brief(SimpleNamespace(
            spec=str(spec_p), preview_dir=str(pdir), blend=str(fake_blend), frames="15",
            label="Test", audit_json="", depth_json="", notes="", allow_stale=False, out="",
        ))
        assert not qa_rep["passed"], f"Replaced candidate PNG passed qa-brief: {qa_rep}"

        # Restore f15 & re-update manifest
        _make_png(pdir / "15.png", (10, 20, 30))
        blender_preview._update_render_manifest(pdir, [15], fake_blend, base_s)

        # 2f2. Frame-0 CPU OOM fallback hash harmonization + deleted blessed candidate + stripped png_sha256 + untracked strip.png!
        oom_s = {**base_s, "device": "AUTO", "denoiser": "OPENIMAGEDENOISE", "recovered_from_oom": True, "actual_device": "CPU"}
        blender_preview._update_render_manifest(pdir, [15], fake_blend, oom_s)
        blender_preview._harmonize_oom_manifest_hashes(pdir, [15, 30])
        m_harm = json.loads((pdir / ".render-manifest.json").read_text(encoding="utf-8"))
        assert m_harm["frames"]["15"]["settings_hash"] == m_harm["frames"]["30"]["settings_hash"] == h_norm, f"Frame-0 OOM hash not harmonized: {m_harm['frames']}"

        # Deleting candidate f30 MUST fail default golden-flip check (driven by blessed_frames, not remaining PNGs!)
        (pdir / "30.png").unlink()
        r_del = blender_golden_flip.run_check(SimpleNamespace(
            preview_dir=str(pdir), golden_dir=str(gdir), diff_dir=str(ddir),
            frames="", zones="all", exclude_zones="", blend=str(fake_blend),
            backend="auto", max_mean=0.045, max_p95=0.14, allow_stale=False, allow_missing_golden=False,
        ))
        assert not r_del["passed"] and any(r["frame"] == 30 and r["status"] == "MISSING_CANDIDATE" for r in r_del["results"]), f"Deleted blessed candidate passed check: {r_del}"
        _make_png(pdir / "30.png", (40, 50, 60))
        blender_preview._update_render_manifest(pdir, [30], fake_blend, base_s)

        # Stripping png_sha256 from manifest entry MUST fail both golden-flip and qa-brief!
        m_strip_sha = json.loads((pdir / ".render-manifest.json").read_text(encoding="utf-8"))
        m_strip_sha["frames"]["15"].pop("png_sha256", None)
        (pdir / ".render-manifest.json").write_text(json.dumps(m_strip_sha), encoding="utf-8")
        r_nosha = blender_golden_flip.run_check(SimpleNamespace(
            preview_dir=str(pdir), golden_dir=str(gdir), diff_dir=str(ddir),
            frames="15", zones="all", exclude_zones="", blend=str(fake_blend),
            backend="auto", max_mean=0.045, max_p95=0.14, allow_stale=False, allow_missing_golden=False,
        ))
        assert not r_nosha["passed"] and r_nosha["results"][0]["status"] == "STALE_OR_MISMATCH", f"Missing png_sha256 passed golden-flip: {r_nosha}"
        blender_preview._update_render_manifest(pdir, [15], fake_blend, base_s)

        # Untracked newer strip.png MUST NOT be reported as strip_fresh!
        _make_png(pdir / "strip.png", (1, 2, 3))
        qa_untracked = blender_qa_brief.run_qa_brief(SimpleNamespace(
            spec=str(spec_p), preview_dir=str(pdir), blend=str(fake_blend), frames="15,30",
            label="Test", audit_json="", depth_json="", notes="", allow_stale=False, out="",
        ))
        assert qa_untracked["passed"] and (not qa_untracked["strip_fresh"]), f"Untracked strip.png reported fresh: {qa_untracked}"
        blender_preview._record_strip_in_manifest(pdir, pdir / "strip.png", [15, 30])
        qa_tracked = blender_qa_brief.run_qa_brief(SimpleNamespace(
            spec=str(spec_p), preview_dir=str(pdir), blend=str(fake_blend), frames="15,30",
            label="Test", audit_json="", depth_json="", notes="", allow_stale=False, out="",
        ))
        assert qa_tracked["passed"] and qa_tracked["strip_fresh"], f"Tracked strip.png not reported fresh: {qa_tracked}"

        # JPEG review frames carry their own digest and cannot stand in for exact golden PNGs.
        from PIL import Image
        from blender_review_image import contact_strip

        stills = root / "stills"
        stills.mkdir()
        jpg = contact_strip([pdir / "15.png", pdir / "30.png"], stills / "15.jpg")
        with Image.open(jpg) as im:
            assert im.format == "JPEG" and im.size == (64, 32)
            assert im.quantization[0][:4] == [4, 3, 2, 4]  # q88 luminance table
        alpha = root / "alpha.png"
        Image.new("RGBA", (32, 32), (5, 15, 30, 80)).save(alpha)
        strip = contact_strip([alpha, pdir / "30.png"], root / "mixed.jpg")
        with Image.open(strip) as im:
            assert strip.suffix == ".png" and im.getpixel((0, 0)) == (5, 15, 30, 80)
        for opts in (["--lossless"], ["--format", "png"], ["--crop", "0,0,32,32"], ["--fixed-seed"]):
            args = blender_preview.build_parser().parse_args(["style-preview", "--strip", str(root / "proof.jpg"), *opts])
            assert blender_preview._review_strip([pdir / "15.png"], args).suffix == ".png"
        explicit = contact_strip([pdir / "15.png"], root / "explicit.png")
        with Image.open(explicit) as im:
            assert im.format == "PNG" and im.getpixel((0, 0)) == (10, 20, 30)
        blender_preview._update_render_manifest(stills, [15], fake_blend, {**base_s, "image_format": "JPEG"})
        qa_args = SimpleNamespace(spec=str(spec_p), preview_dir=str(stills), blend=str(fake_blend))
        qa = blender_qa_brief.run_qa_brief(qa_args)
        assert qa["passed"] and str(jpg) in qa["brief"]
        jpg.write_bytes(jpg.read_bytes() + b"tampered")
        assert not blender_qa_brief.run_qa_brief(qa_args)["passed"]

        # 2g. qa-brief MUST fail on missing DESIGN_SPEC.md and missing live blend!
        qa_nospec = blender_qa_brief.run_qa_brief(SimpleNamespace(
            spec=str(root / "NO_SUCH_SPEC.md"), preview_dir=str(pdir), blend=str(fake_blend), frames="15",
            label="Test", audit_json="", depth_json="", notes="", allow_stale=False, out="",
        ))
        assert not qa_nospec["passed"], "qa-brief passed with missing DESIGN_SPEC.md"

        qa_ok = blender_qa_brief.run_qa_brief(SimpleNamespace(
            spec=str(spec_p), preview_dir=str(pdir), blend=str(fake_blend), frames="15,30",
            label="Test", audit_json="", depth_json="", notes="", allow_stale=False, out="",
        ))
        assert qa_ok["passed"], f"Valid qa-brief failed: {qa_ok}"

        # 2h. Blender bundled Python (PIL explicitly blocked -> OpenImageIO fallback) runs golden-flip check cleanly!
        bl_bin = blender_preview.find_blender_executable()
        probe_py = textwrap.dedent(f"""
            import sys
            sys.dont_write_bytecode = True
            sys.modules['PIL'] = None
            sys.path.insert(0, r'{SCRIPT_DIR}')
            import blender_golden_flip
            from types import SimpleNamespace
            rep = blender_golden_flip.run_check(SimpleNamespace(
                preview_dir=r'{pdir}', golden_dir=r'{gdir}', diff_dir=r'{ddir}',
                frames='15,30', zones='all', exclude_zones='', blend=r'{fake_blend}',
                backend='auto', max_mean=0.045, max_p95=0.14, allow_stale=False, allow_missing_golden=False,
            ))
            assert rep['passed'] and rep['compared'] == 2, f'OIIO check failed: {{rep}}'
            print('BLENDER_OIIO_FLIP_OK')
        """)
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        r_bl_py = subprocess.run([bl_bin, "--factory-startup", "-b", "--python-exit-code", "1", "--python-expr", probe_py], capture_output=True, text=True, env=env)
        assert r_bl_py.returncode == 0 and "BLENDER_OIIO_FLIP_OK" in r_bl_py.stdout, f"Blender no-PIL FLIP failed:\n{r_bl_py.stdout}\n{r_bl_py.stderr}"

    print("[PASS] 2. golden-flip (applyMagma=False, OIIO, atomic bless, GOLDEN_UNVERIFIED), concurrent manifest lock, OOM settings_hash & qa-brief OK")


def test_3_relight_curve_and_dom() -> None:
    import numpy as np

    with tempfile.TemporaryDirectory(prefix="adv_rl_r3_") as td:
        out_dir = Path(td)
        npz_p = out_dir / "lg_f1.npz"
        np.savez_compressed(npz_p, **{"LG.Light A": np.full((8, 8, 3), 0.25, dtype=np.float16)})
        lut_size = 5
        g = np.linspace(0.0, 1.0, lut_size, dtype=np.float32)
        rr, gg, bb = np.meshgrid(g, g, g, indexing="ij")
        lut_u8 = (np.stack([rr, gg, bb], axis=-1) * 255.0 + 0.5).astype(np.uint8)
        man = {
            "schema": "blender-relight/v3",
            "groups": ["LG.Light A"],  # intentionally omits LG_World & LG_Emissive to test export guard!
            "ocio_lut": {
                "size": lut_size, "ev_min": -8.0, "ev_max": 8.0, "view_transform": "AgX", "look": "None",
                "rgb_u8_b64": __import__("base64").b64encode(lut_u8.tobytes()).decode("ascii"),
            },
            "frames": {
                "1": {
                    "npz": "lg_f1.npz", "beauty_png": None, "width": 8, "height": 8, "exposure": 0.0,
                    "rel_additive_error_raw": 0.0, "group_share": {"LG.Light A": 1.0}, "base_energies": {"LG.Light A": {"Lamp": 10.0}},
                }
            },
        }
        (out_dir / "manifest.json").write_text(json.dumps(man), encoding="utf-8")
        res = blender_lightgroup_relight.run_build_ui(SimpleNamespace(in_dir=str(out_dir), out=str(out_dir), html=str(out_dir / "wb.html"), title="Test <Title>"))
        html_txt = Path(res["html"]).read_text(encoding="utf-8")
        assert "Test &lt;Title&gt;" in html_txt, "Title was not HTML-escaped"
        assert "GROUPS.includes('LG_World')" in html_txt, "Missing LG_World guard in updateExport()"
        assert "pre_ocio_linear_tint" in html_txt, "Expected pre_ocio_linear_tint in export schema"
        assert "data-g=" not in html_txt, "Legacy CSS selector query still present"

        start_i = html_txt.index("function buildCurveLUT")
        end_i = html_txt.index("const view = document.getElementById")
        curve_js = html_txt[start_i:end_i]
        node_bin = shutil.which("node")
        if node_bin:
            js_test = curve_js + textwrap.dedent("""
                const lut = buildCurveLUT([[0,0],[0.25,0.25],[0.5,0.5],[0.75,0.75],[1,1]]);
                let maxErr = 0;
                for (let i = 0; i < 256; i++) { maxErr = Math.max(maxErr, Math.abs(lut[i] - i/255)); }
                const v43 = lut[43] * 255;
                if (maxErr > 1e-5 || Math.abs(v43 - 43.0) > 1e-4) { throw new Error('Identity failed: v43=' + v43 + ' maxErr=' + maxErr); }
                console.log('CURVE_OK', v43.toFixed(4), maxErr.toExponential(2));
            """)
            r_node = subprocess.run([node_bin, "-e", js_test], capture_output=True, text=True)
            assert r_node.returncode == 0 and "CURVE_OK" in r_node.stdout, f"Node curve test failed: {r_node.stdout}\n{r_node.stderr}"

    print("[PASS] 3. relight Fritsch-Carlson identity curve, HTML escaping, LG_World guard & safe DOM OK")


def test_4_blender_in_memory_adversarial() -> None:
    bl_bin = blender_preview.find_blender_executable()
    script = textwrap.dedent(f"""
        import json, math, os, sys, tempfile
        sys.dont_write_bytecode = True
        from pathlib import Path
        from types import SimpleNamespace
        import bpy, bmesh, numpy as np
        from mathutils import Vector

        sys.path.insert(0, r'{SCRIPT_DIR}')
        import blender_preview, blender_diagnostics, blender_render_ops, blender_audit, blender_contract_v2, blender_lightgroup_relight

        scene = bpy.context.scene
        scene.render.engine = 'CYCLES'
        scene.cycles.device = 'CPU'
        scene.cycles.samples = 2
        scene.cycles.use_denoising = False
        scene.render.resolution_x = 64
        scene.render.resolution_y = 64
        scene.render.resolution_percentage = 100
        scene.frame_start = 1
        scene.frame_end = 10
        scene.frame_set(1)

        cam_d = bpy.data.cameras.new('Cam')
        cam = bpy.data.objects.new('Cam', cam_d)
        scene.collection.objects.link(cam)
        cam.location = (0.0, -4.0, 0.0)
        cam.rotation_euler = (math.pi / 2.0, 0.0, 0.0)
        scene.camera = cam

        # 4a. Playblast multi-material + shared-mesh + nested GeoNodes + zero user-count leak
        m0 = bpy.data.materials.new('MatA'); m0.use_nodes = True
        m1 = bpy.data.materials.new('MatB'); m1.use_nodes = True
        m_ov = bpy.data.materials.new('Override'); m_ov.use_nodes = True
        bm = bmesh.new(); bmesh.ops.create_cube(bm, size=1.0)
        me_multi = bpy.data.meshes.new('MultiCube'); bm.to_mesh(me_multi); bm.free()
        me_multi.materials.append(m0); me_multi.materials.append(m1)
        for i, p in enumerate(me_multi.polygons):
            p.material_index = i % 2
        orig_idx = [p.material_index for p in me_multi.polygons]
        ob1 = bpy.data.objects.new('Obj1', me_multi); ob1.location = (-0.8, 0.0, 0.0); scene.collection.objects.link(ob1)
        ob2 = bpy.data.objects.new('Obj2', me_multi); ob2.location = (0.8, 0.0, 0.0); scene.collection.objects.link(ob2)

        # Nested GeoNodes Set Material on Obj2 (WITH LINKED Material input to verify link-disconnection override!)
        inner_gn = bpy.data.node_groups.new('InnerGN', 'GeometryNodeTree')
        inner_gn.interface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
        inner_gn.interface.new_socket('Mat', in_out='INPUT', socket_type='NodeSocketMaterial')
        inner_gn.interface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
        i_in = inner_gn.nodes.new('NodeGroupInput'); i_out = inner_gn.nodes.new('NodeGroupOutput')
        i_sm = inner_gn.nodes.new('GeometryNodeSetMaterial')
        inner_gn.links.new(i_in.outputs[0], i_sm.inputs['Geometry'])
        inner_gn.links.new(i_in.outputs['Mat'], i_sm.inputs['Material'])
        inner_gn.links.new(i_sm.outputs[0], i_out.inputs[0])

        outer_gn = bpy.data.node_groups.new('OuterGN', 'GeometryNodeTree')
        outer_gn.interface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
        outer_gn.interface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
        o_in = outer_gn.nodes.new('NodeGroupInput'); o_out = outer_gn.nodes.new('NodeGroupOutput')
        o_grp = outer_gn.nodes.new('GeometryNodeGroup'); o_grp.node_tree = inner_gn
        o_grp.inputs['Mat'].default_value = m0
        outer_gn.links.new(o_in.outputs[0], o_grp.inputs[0]); outer_gn.links.new(o_grp.outputs[0], o_out.inputs[0])
        gn_mod = ob2.modifiers.new('GN_Nest', 'NODES'); gn_mod.node_group = outer_gn

        users_m0_before, users_m1_before = m0.users, m1.users
        with tempfile.TemporaryDirectory(prefix='adv_pb_r3_') as td:
            pb_dir = Path(td) / 'pb'
            cmap = Path(td) / 'cmap.json'
            cmap.write_text(json.dumps([
                {{'group': 'Obj1', 'rgb': [255, 0, 0], 'match_objects': ['Obj1']}},
                {{'group': 'Obj2', 'rgb': [0, 255, 0], 'match_objects': ['Obj2']}},
            ]), encoding='utf-8')
            pb_args = SimpleNamespace(
                mode='both', frames='1', range=None, step=1, color_map=str(cmap),
                scale=50, out=str(pb_dir), strip=None, clip_out=None,
                audit_out=str(pb_dir / 'audit.json'), delete_id_pngs=True, json_out=False,
            )
            rep_pb = blender_render_ops._run_playblast_audit_in_blender(blender_preview, bpy, pb_args)
            assert [p.material_index for p in me_multi.polygons] == orig_idx, 'playblast corrupted poly.material_index!'
            assert m0.users == users_m0_before and m1.users == users_m1_before, f'playblast inflated mat users: {{m0.users}}/{{m1.users}} vs {{users_m0_before}}/{{users_m1_before}}'
            assert (pb_dir / 'both_0001.png').is_file() and not (pb_dir / 'id_0001.png').is_file()
            cov = rep_pb['frames'][0]['groups']
            assert cov['Obj1']['pixels'] > 0 and cov['Obj2']['pixels'] > 0, f'Nested GN/shared mesh Color-ID collision: {{cov}}'

            # 4b. ab-crop full state restoration EVEN on exception!
            scene.cycles.adaptive_threshold = 0.025
            scene.cycles.tile_size = 512
            scene.frame_set(3, subframe=0.25)
            bpy.context.preferences.filepaths.save_version = 2
            orig_render_op = bpy.ops.render.render
            class _FailRender:
                def __call__(self, *a, **kw):
                    raise RuntimeError('forced crop failure')
            # Trigger exception after _configure_render via monkeypatching _read_png_rgb01
            orig_read = blender_diagnostics._read_png_rgb01
            def _boom_read(*a, **kw):
                raise RuntimeError('forced post-config error')
            blender_diagnostics._read_png_rgb01 = _boom_read
            try:
                ab_args = SimpleNamespace(
                    frame=1, box=None, at='32,32', pad=16, coord_space='native', scale=100, samples=2,
                    engine='cycles', device='cpu', no_denoise=True, compositor='off', no_clay=True,
                    clay_include_transmissive=False, hide=[], noshadow=[], nolight=[], strip=None,
                    out=str(Path(td) / 'ab'), out_json=None, fast=True, safe_bvh=True, tile_size=64,
                    fixed_seed=True, persistent_data=False,
                )
                raised = False
                try:
                    blender_diagnostics.run_ab_crop(bpy, ab_args, blender_preview._configure_render)
                except RuntimeError:
                    raised = True
                assert raised, 'Expected forced error in ab-crop'
            finally:
                blender_diagnostics._read_png_rgb01 = orig_read
            assert not scene.render.use_border, 'ab-crop leaked use_border on exception!'
            assert abs(scene.cycles.adaptive_threshold - 0.025) < 1e-6, f'ab-crop leaked adaptive_threshold: {{scene.cycles.adaptive_threshold}}'
            assert scene.cycles.tile_size == 512, f'ab-crop leaked tile_size: {{scene.cycles.tile_size}}'
            assert scene.frame_current == 3 and abs(scene.frame_subframe - 0.25) < 1e-5, f'ab-crop leaked frame/subframe: {{scene.frame_current}}/{{scene.frame_subframe}}'
            assert bpy.context.preferences.filepaths.save_version == 2, f'ab-crop leaked save_version: {{bpy.context.preferences.filepaths.save_version}}'
            scene.frame_set(1, subframe=0.0)
            bpy.context.preferences.filepaths.save_version = 0

            # 4b2. ab-crop --nolight with TWO lights sharing ONE light datablock must restore shared energy F-curve unmuted!
            sh_ld = bpy.data.lights.new('SharedLtData', 'POINT')
            sh_ld.energy = 10.0; sh_ld.keyframe_insert('energy', frame=1)
            sh_l1 = bpy.data.objects.new('ShL_1', sh_ld); scene.collection.objects.link(sh_l1)
            sh_l2 = bpy.data.objects.new('ShL_2', sh_ld); scene.collection.objects.link(sh_l2)
            blender_diagnostics.run_ab_crop(bpy, SimpleNamespace(
                frame=1, box=None, at='32,32', pad=16, coord_space='native', scale=100, samples=1,
                engine='cycles', device='cpu', no_denoise=True, compositor='off', no_clay=True,
                clay_include_transmissive=False, hide=[], noshadow=[], nolight=['ShL_*'], strip=None,
                out=str(Path(td) / 'ab_sh'), out_json=None, fast=True, safe_bvh=True, tile_size=0,
                fixed_seed=True, persistent_data=False,
            ), blender_preview._configure_render)
            sh_fcs = blender_audit._iter_action_fcurves(sh_ld.animation_data.action, sh_ld.animation_data.action_slot)
            assert sh_fcs and (not sh_fcs[0].mute) and abs(sh_ld.energy - 10.0) < 1e-4, f'ab-crop left shared light F-curve muted: {{sh_fcs[0].mute}} e={{sh_ld.energy}}'
            bpy.data.objects.remove(sh_l1, do_unlink=True); bpy.data.objects.remove(sh_l2, do_unlink=True)

        # 4c. xray: negative-scale backface, IDENTITY-transform collection instance, HIDDEN offset instancer, OBJECT material override, ortho camera
        bm2 = bmesh.new(); bmesh.ops.create_cube(bm2, size=0.8)
        me_neg = bpy.data.meshes.new('NegCube'); bm2.to_mesh(me_neg); bm2.free()
        me_neg.materials.append(m0)
        ob_neg = bpy.data.objects.new('NegObj', me_neg)
        ob_neg.scale = (-1.0, 1.0, 1.0); ob_neg.location = (0.0, 0.0, 0.0)
        scene.collection.objects.link(ob_neg)
        ob_neg.material_slots[0].link = 'OBJECT'
        ob_neg.material_slots[0].material = m_ov

        # Source collection EXCLUDED from view layer; TWO instancers:
        # 1) Identity-transform visible instancer at (0,0,0) -> MUST HIT!
        # 2) Hidden offset instancer (hide_render=True) at (0,-1.8,0) -> MUST BE DROPPED!
        src_col = bpy.data.collections.new('ExclSrcCol')
        scene.collection.children.link(src_col)
        bpy.context.view_layer.layer_collection.children['ExclSrcCol'].exclude = True
        bm_i = bmesh.new(); bmesh.ops.create_cube(bm_i, size=0.6)
        me_i = bpy.data.meshes.new('InstMesh'); bm_i.to_mesh(me_i); bm_i.free()
        ob_src = bpy.data.objects.new('InstSrc', me_i); ob_src.location = (0.0, -1.0, 0.0); src_col.objects.link(ob_src)

        ob_inst_id = bpy.data.objects.new('IdentInstancer', None)
        ob_inst_id.instance_type = 'COLLECTION'; ob_inst_id.instance_collection = src_col
        ob_inst_id.location = (0.0, 0.0, 0.0)  # IDENTITY transform!
        scene.collection.objects.link(ob_inst_id)

        ob_inst_hid = bpy.data.objects.new('HiddenOffsetInstancer', None)
        ob_inst_hid.instance_type = 'COLLECTION'; ob_inst_hid.instance_collection = src_col
        ob_inst_hid.location = (0.0, -1.2, 0.0)
        ob_inst_hid.hide_render = True
        scene.collection.objects.link(ob_inst_hid)

        xr = blender_diagnostics.run_xray(bpy, SimpleNamespace(
            frame=1, frames=None, at='32,32', box=None, crop=None, images_dir=None,
            coord_space='native', scale=None, grid=None, max_hits=6, ray_type='camera',
            include_hidden=False, mirror=None, depth_summary=False,
        ))
        hits = xr['samples'][0]['hits']
        hit_objs = [h['object'] for h in hits]
        assert 'InstSrc' in hit_objs, f'Identity-transform Collection Instance dropped! hits={{hits}}'
        inst_hits = [h for h in hits if h['object'] == 'InstSrc']
        assert len(inst_hits) == 2 and all(abs(h['loc'][1] - (-1.0)) <= 0.35 for h in inst_hits), f'Hidden offset instancer leaked or wrong hit: {{inst_hits}}'
        neg_hits = [h for h in hits if h['object'] == 'NegObj']
        assert neg_hits and neg_hits[0]['backface'] is False, f'Negative-scale backface inverted: {{neg_hits}}'
        assert neg_hits[0]['material'] == 'Override', f'OBJECT material slot override reported wrong material: {{neg_hits}}'

        # Co-located visible direct mesh + hidden collection instance of it MUST still hit!
        col_dir = bpy.data.collections.new('DirectCol'); scene.collection.children.link(col_dir)
        col_dir.objects.link(ob_neg)
        ob_hid_same = bpy.data.objects.new('HiddenCoLocatedInst', None)
        ob_hid_same.instance_type = 'COLLECTION'; ob_hid_same.instance_collection = col_dir
        ob_hid_same.location = (0.0, 0.0, 0.0); ob_hid_same.hide_render = True
        scene.collection.objects.link(ob_hid_same)
        xr_co = blender_diagnostics.run_xray(bpy, SimpleNamespace(
            frame=1, frames=None, at='32,32', box=None, crop=None, images_dir=None,
            coord_space='native', scale=None, grid=None, max_hits=6, ray_type='camera',
            include_hidden=False, mirror=None, depth_summary=False,
        ))
        assert any(h['object'] == 'NegObj' for h in xr_co['samples'][0]['hits']), f'Hidden co-located instance hid direct visible mesh! {{xr_co}}'
        bpy.data.objects.remove(ob_hid_same, do_unlink=True)

        cam_d.type = 'ORTHO'; cam_d.ortho_scale = 2.0
        xr_o = blender_diagnostics.run_xray(bpy, SimpleNamespace(
            frame=1, frames=None, at='32,32', box=None, crop=None, images_dir=None,
            coord_space='native', scale=None, grid=None, max_hits=4, ray_type='camera',
            include_hidden=False, mirror=None, depth_summary=False,
        ))
        assert xr_o['samples'][0]['hits'], 'Ortho xray missed'
        cam_d.type = 'PERSP'

        # 4d. Planar XY mesh with scale.z=0 MUST keep all 4 active verts!
        bm_p = bmesh.new(); bmesh.ops.create_grid(bm_p, x_segments=1, y_segments=1, size=1.0)
        me_pl = bpy.data.meshes.new('FlatXY'); bm_p.to_mesh(me_pl); bm_p.free()
        ob_pl = bpy.data.objects.new('FlatXY', me_pl); ob_pl.scale = (1.0, 1.0, 0.0)
        scene.collection.objects.link(ob_pl)
        bpy.context.view_layer.update()
        av = blender_diagnostics.eval_active_world_verts(ob_pl, bpy.context.evaluated_depsgraph_get())
        assert av['active_count'] == 4, f'Planar XY mesh with Z=0 discarded verts: {{av}}'

        # 4e. exclusion_zone: crossing intersecting triangles -> FAIL (0.0), perpendicular strips 0.01m apart -> FAIL (0.01),
        #     true empty world_band on disjoint pair -> FAIL ('matched 0 vertices'), unknown zone_b key -> FAIL!
        me_ta = bpy.data.meshes.new('TriA'); me_ta.from_pydata([(-5,0,0), (5,0,0), (0,5,0)], [], [(0,1,2)]); me_ta.update()
        me_tb = bpy.data.meshes.new('TriB'); me_tb.from_pydata([(0,2,-5), (0,2,5), (0,-3,0)], [], [(0,1,2)]); me_tb.update()
        ob_ta = bpy.data.objects.new('TriA', me_ta); scene.collection.objects.link(ob_ta)
        ob_tb = bpy.data.objects.new('TriB', me_tb); scene.collection.objects.link(ob_tb)
        ev_ez = blender_contract_v2.evaluate_v2_contract_in_blender(bpy, {{'hard_user_rules': [{{
            'id': 'ez_cross', 'type': 'pairwise_clearance', 'mode': 'exclusion_zone',
            'object_a': 'TriA', 'object_b': 'TriB', 'frames': [1], 'min_distance': 0.5,
        }}]}})['hard_user_rules']['ez_cross']
        assert (not ev_ez['passed']) and ev_ez['min_distance'] == 0.0, f'Intersecting triangles passed exclusion_zone: {{ev_ez}}'

        # Perpendicular non-intersecting strips separated by 0.01m in Z (all vertices far apart -> requires edge-to-edge!)
        me_sa = bpy.data.meshes.new('StripA'); me_sa.from_pydata([(-10,-0.01,0), (10,-0.01,0), (10,0.01,0), (-10,0.01,0)], [], [(0,1,2,3)]); me_sa.update()
        me_sb = bpy.data.meshes.new('StripB'); me_sb.from_pydata([(-0.01,-10,0.01), (0.01,-10,0.01), (0.01,10,0.01), (-0.01,10,0.01)], [], [(0,1,2,3)]); me_sb.update()
        ob_sa = bpy.data.objects.new('StripA', me_sa); scene.collection.objects.link(ob_sa)
        ob_sb = bpy.data.objects.new('StripB', me_sb); scene.collection.objects.link(ob_sb)
        ev_strips = blender_contract_v2.evaluate_v2_contract_in_blender(bpy, {{'hard_user_rules': [{{
            'id': 'ez_strips', 'type': 'pairwise_clearance', 'mode': 'exclusion_zone',
            'object_a': 'StripA', 'object_b': 'StripB', 'frames': [1], 'min_distance': 0.05,
        }}]}})['hard_user_rules']['ez_strips']
        assert (not ev_strips['passed']) and abs(ev_strips['min_distance'] - 0.01) < 1e-4, f'Perpendicular strips 0.01m apart missed edge clearance: {{ev_strips}}'

        # Disjoint pair + true world_band empty selection -> MUST fail with 'matched 0 vertices'!
        ob_sb.location.z = 5.0
        ev_empty = blender_contract_v2.evaluate_v2_contract_in_blender(bpy, {{'hard_user_rules': [{{
            'id': 'ez_empty', 'type': 'pairwise_clearance', 'mode': 'exclusion_zone',
            'object_a': 'StripA', 'object_b': 'StripB', 'frames': [1], 'min_distance': 0.5,
            'zone_b': {{'axis': 'X', 'world_band': [999.0, 1000.0]}},
        }}]}})['hard_user_rules']['ez_empty']
        assert (not ev_empty['passed']) and any('matched 0 vertices' in r for r in ev_empty.get('reasons', [])), f'Empty world_band did not fail as empty: {{ev_empty}}'

        # Unknown zone_b key (e.g. typo min/max) on disjoint pair MUST fail closed (NOT pass as all-True)!
        ev_unk = blender_contract_v2.evaluate_v2_contract_in_blender(bpy, {{'hard_user_rules': [{{
            'id': 'ez_unk', 'type': 'pairwise_clearance', 'mode': 'exclusion_zone',
            'object_a': 'StripA', 'object_b': 'StripB', 'frames': [1], 'min_distance': 0.5,
            'zone_b': {{'axis': 'X', 'min': 999.0, 'max': 1000.0}},
        }}]}})['hard_user_rules']['ez_unk']
        assert not ev_unk['passed'], f'Unknown zone_b key silently passed: {{ev_unk}}'

        # 4f. Lint: Blender 5.3 2nd compositor_effects node_group + excluded-collection instanced SSS/driver + parent attr->Group->Bump + "false" waiver string
        if hasattr(scene, 'compositor_effects'):
            e1 = scene.compositor_effects.new('Eff1')
            g1 = bpy.data.node_groups.new('CompG1', 'CompositorNodeTree')
            g1.interface.new_socket('Image', in_out='INPUT', socket_type='NodeSocketColor')
            g1.interface.new_socket('Image', in_out='OUTPUT', socket_type='NodeSocketColor')
            gn_in = g1.nodes.new('NodeGroupInput'); gn_out = g1.nodes.new('NodeGroupOutput')
            g1.links.new(gn_in.outputs[0], gn_out.inputs[0])
            e1.node_group = g1
            e2 = scene.compositor_effects.new('Eff2')
            g2 = bpy.data.node_groups.new('CompG2', 'CompositorNodeTree')
            g2.interface.new_socket('Image', in_out='INPUT', socket_type='NodeSocketColor')
            g2.interface.new_socket('Image', in_out='OUTPUT', socket_type='NodeSocketColor')
            g2_in = g2.nodes.new('NodeGroupInput'); g2_out = g2.nodes.new('NodeGroupOutput')
            g2_exp = g2.nodes.new('CompositorNodeExposure')
            g2.links.new(g2_in.outputs[0], g2_exp.inputs['Image'])
            g2.links.new(g2_exp.outputs['Image'], g2_out.inputs[0])
            e2.node_group = g2
            d_ce = g2_exp.inputs['Exposure'].driver_add('default_value').driver
            d_ce.type = 'SCRIPTED'; d_ce.expression = 'frame % 7'

        # Instanced source mesh (in excluded collection) with shadowless SSS & non-simple material driver
        m_inst = bpy.data.materials.new('InstMat'); m_inst.use_nodes = True
        nt_im = m_inst.node_tree
        pb_im = next(n for n in nt_im.nodes if n.type == 'BSDF_PRINCIPLED')
        pb_im.inputs['Subsurface Weight'].default_value = 0.5
        d_im = pb_im.inputs['Roughness'].driver_add('default_value').driver
        d_im.type = 'SCRIPTED'; d_im.expression = 'frame % 5'
        ob_src.visible_shadow = False
        me_i.materials.append(m_inst)

        # Parent Attribute -> ShaderNodeGroup input -> inner Bump.Height!
        sgrp = bpy.data.node_groups.new('BumpWrapGrp', 'ShaderNodeTree')
        sgrp.interface.new_socket('H', in_out='INPUT', socket_type='NodeSocketFloat')
        sgrp.interface.new_socket('Normal', in_out='OUTPUT', socket_type='NodeSocketVector')
        sg_in = sgrp.nodes.new('NodeGroupInput'); sg_out = sgrp.nodes.new('NodeGroupOutput')
        sg_bmp = sgrp.nodes.new('ShaderNodeBump')
        sgrp.links.new(sg_in.outputs['H'], sg_bmp.inputs['Height'])
        sgrp.links.new(sg_bmp.outputs['Normal'], sg_out.inputs['Normal'])
        nt_m0 = m0.node_tree
        pb_m0 = next(n for n in nt_m0.nodes if n.type == 'BSDF_PRINCIPLED')
        n_attr = nt_m0.nodes.new('ShaderNodeAttribute'); n_attr.attribute_name = 'my_vattr'
        n_grp = nt_m0.nodes.new('ShaderNodeGroup'); n_grp.node_tree = sgrp
        nt_m0.links.new(n_attr.outputs['Fac'], n_grp.inputs['H'])
        nt_m0.links.new(n_grp.outputs['Normal'], pb_m0.inputs['Normal'])

        # Missing TILED UDIM image used by a shader node MUST produce MISSING_EXTERNAL_ASSET!
        img_udim = bpy.data.images.new('MissingUdim', 16, 16)
        img_udim.source = 'TILED'
        img_udim.filepath = str(Path(tempfile.gettempdir()) / 'no_such_udim.<UDIM>.png')
        n_tex_u = nt_m0.nodes.new('ShaderNodeTexImage'); n_tex_u.image = img_udim

        scene.render.use_persistent_data = True
        with tempfile.TemporaryDirectory(prefix='adv_lint_r3_') as td_l:
            str_false_w = Path(td_l) / 'str_false_waivers.json'
            str_false_w.write_text(json.dumps([{{
                'code': 'PERSISTENT_DATA_ON', 'target': '*', 'reason': 'bad string bool', 'owner': 'qa',
                'allow_blocking': 'false', 'allow_crash_risk': 'false',
            }}]), encoding='utf-8')
            lrep = blender_diagnostics.run_lint(bpy, SimpleNamespace(waive_sss='', baseline=None, waivers=str(str_false_w)))
            b_codes = [b['code'] for b in lrep['blocking']]
            assert 'PERSISTENT_DATA_ON' in b_codes, f'String "false" waived crash blocker! {{lrep["blocking"]}}'
            assert 'SSS_ON_SHADOWLESS_MESH' in b_codes, f'Instanced excluded-collection SSS escaped lint! {{lrep["blocking"]}}'
            assert 'VERTEX_ATTR_IN_BUMP_HEIGHT' in b_codes, f'Parent attr->Group->Bump escaped lint! {{lrep["blocking"]}}'
            assert any(b['code'] == 'MISSING_EXTERNAL_ASSET' and b['object'] == 'MissingUdim' for b in lrep['blocking']), f'Missing TILED UDIM escaped lint! {{lrep["blocking"]}}'
            nt_m0.nodes.remove(n_tex_u); bpy.data.images.remove(img_udim, do_unlink=True)
            ns_objs = [b['object'] for b in lrep['blocking'] if b['code'] == 'NON_SIMPLE_SCRIPTED_DRIVER']
            assert any('InstMat' in o for o in ns_objs), f'Instanced excluded-collection driver escaped lint! {{ns_objs}}'
            if hasattr(scene, 'compositor_effects'):
                assert any('CompG2' in o for o in ns_objs), f'2nd compositor_effects node_group driver escaped lint! {{ns_objs}}'

            # 4g. Batch: waived PERSISTENT_DATA_ON skipping Phase 2 + Phase 3 MUST return rc!=0, passed=False, SKIPPED entries!
            true_w = Path(td_l) / 'true_waivers.json'
            true_w.write_text(json.dumps([
                {{'code': 'PERSISTENT_DATA_ON', 'target': '*', 'reason': 'test', 'owner': 'qa', 'allow_blocking': True, 'allow_crash_risk': True}},
                {{'code': 'SSS_ON_SHADOWLESS_MESH', 'target': '*', 'reason': 'test', 'owner': 'qa', 'allow_blocking': True, 'allow_crash_risk': True}},
                {{'code': 'VERTEX_ATTR_IN_BUMP_HEIGHT', 'target': '*', 'reason': 'test', 'owner': 'qa', 'allow_blocking': True}},
                {{'code': 'NON_SIMPLE_SCRIPTED_DRIVER', 'target': '*', 'reason': 'test', 'owner': 'qa', 'allow_blocking': True}},
            ]), encoding='utf-8')
            ops_p = Path(td_l) / 'ops_waived.json'
            ops_p.write_text(json.dumps([
                {{'id': 'lint_w', 'op': 'lint', 'args': ['--waivers', str(true_w)]}},
                {{'id': 'pb_skip', 'op': 'playblast-audit', 'args': ['--mode', 'clay-cavity', '--frames', '1', '--out', str(Path(td_l) / 'pb2')]}},
                {{'id': 'gf_skip', 'op': 'golden-flip', 'args': ['check', '--frames', '1', '--preview-dir', str(Path(td_l) / 'none'), '--golden-dir', str(Path(td_l) / 'none2')]}},
            ]), encoding='utf-8')
            b_out = Path(td_l) / 'batch_waived.json'
            rc_bw = blender_preview.cmd_batch(SimpleNamespace(ops_file=str(ops_p), out=str(b_out), json_out=False, blend=None))
            bv_w = json.loads(b_out.read_text(encoding='utf-8'))
            assert rc_bw != 0 and (not bv_w['passed']) and bv_w['aborted_early'], f'Waived CUDA abort returned PASS! {{bv_w}}'
            sk_ids = [o['id'] for o in bv_w['ops'] if o.get('skipped')]
            assert 'pb_skip' in sk_ids and 'gf_skip' in sk_ids, f'Skipped ops missing from batch verdict: {{bv_w["ops"]}}'

        scene.render.use_persistent_data = False

        # 4h. Parity: REAL interior vertex move, GeoNodes Set Material edit, F-curve Noise modifier, v1 NaN metric, unhashed v2 staleness!
        bm_g = bmesh.new(); bmesh.ops.create_grid(bm_g, x_segments=2, y_segments=2, size=1.0)
        me_grid = bpy.data.meshes.new('InteriorGrid'); bm_g.to_mesh(me_grid); bm_g.free()
        ob_grid = bpy.data.objects.new('InteriorGrid', me_grid); scene.collection.objects.link(ob_grid)
        ob_grid.location = (0.0, 0.0, 0.0)
        ob_grid.keyframe_insert('location', frame=1)
        ob_grid.location = (0.0, 1.0, 0.0)
        ob_grid.keyframe_insert('location', frame=10)

        s_full = blender_audit.collect_snapshot(bpy, frames=[1, 5])
        # (1) Move strictly interior vertex (center vert at (0,0,0)) in XY -> bbox UNCHANGED!
        ctr_v = min(me_grid.vertices, key=lambda v: v.co.length)
        ctr_v.co.x += 0.4
        me_grid.update()
        s_int = blender_audit.collect_snapshot(bpy, frames=[1, 5])
        dp_int = blender_audit.diff_parity(s_full, s_int)
        assert not dp_int['passed'], f'Interior vertex move PASSED parity! {{dp_int}}'
        ctr_v.co.x -= 0.4; me_grid.update()

        # (2) Change nested GeoNodes Set Material input MatA -> MatB
        o_grp.inputs['Mat'].default_value = m1
        s_gn = blender_audit.collect_snapshot(bpy, frames=[1, 5])
        dp_gn = blender_audit.diff_parity(s_full, s_gn)
        assert not dp_gn['passed'], f'GeoNodes Set Material edit PASSED parity! {{dp_gn}}'
        o_grp.inputs['Mat'].default_value = m0

        # (2b) Flip diagonal of non-planar triangulated quad (identical verts & mat_idx, different connectivity!)
        me_diag = bpy.data.meshes.new('DiagQuad')
        me_diag.from_pydata([(0,0,0), (1,0,0), (1,1,0.3), (0,1,0)], [], [(0,1,2), (0,2,3)]); me_diag.update()
        ob_diag = bpy.data.objects.new('DiagQuad', me_diag); scene.collection.objects.link(ob_diag)
        s_d1 = blender_audit.collect_snapshot(bpy, frames=[1])
        me_diag.clear_geometry()
        me_diag.from_pydata([(0,0,0), (1,0,0), (1,1,0.3), (0,1,0)], [], [(0,1,3), (1,2,3)]); me_diag.update()
        s_d2 = blender_audit.collect_snapshot(bpy, frames=[1])
        dp_diag = blender_audit.diff_parity(s_d1, s_d2)
        assert not dp_diag['passed'], f'Flipped mesh connectivity PASSED parity! {{dp_diag}}'
        bpy.data.objects.remove(ob_diag, do_unlink=True)

        # (3) Add F-curve Noise modifier to InteriorGrid location F-curve
        fcs_g = blender_audit._iter_action_fcurves(ob_grid.animation_data.action, ob_grid.animation_data.action_slot)
        fmod = fcs_g[0].modifiers.new('NOISE')
        fmod.strength = 0.5
        s_fm = blender_audit.collect_snapshot(bpy, frames=[1, 5])
        dp_fm = blender_audit.diff_parity(s_full, s_fm)
        assert not dp_fm['passed'], f'F-curve Noise modifier PASSED parity! {{dp_fm}}'
        fcs_g[0].modifiers.remove(fmod)

        # (4) Incomplete object-only snapshot MUST fail parity
        assert not blender_audit.diff_parity({{'objects_static': {{'A': {{}}}}}}, {{'objects_static': {{'A': {{}}}}}})['passed']

        # (5) v1 expr NaN metric MUST emit error non-finite (NEVER 0.0!)
        c_nan = blender_audit._evaluate_custom_contract_in_blender(bpy, {{'metrics': [{{'name': 'nan_m', 'type': 'expr', 'expr': 'float("nan")'}}]}})
        assert 'error' in c_nan['nan_m'] and 'value' not in c_nan['nan_m'], f'v1 NaN coerced to number: {{c_nan}}'

        # (6) Unhashed cached v2 hard rule MUST fail as stale!
        fake_w = dict(s_full)
        fake_w['contract_v2'] = {{'hard_user_rules': {{'r1': {{'passed': True}}}}}}  # no _rule_hash!
        da_stale = blender_audit.diff_snapshots(
            working=fake_w,
            contract={{'hard_user_rules': [{{'id': 'r1', 'type': 'pairwise_clearance', 'mode': 'no_intersection', 'object_a': 'Obj1', 'object_b': 'Obj2', 'frames': [1], 'user_ref': 'no clip'}}]}},
        )
        assert not da_stale['summary']['passed'], f'Unhashed cached v2 hard rule passed! {{da_stale["summary"]}}'

        # (7) Batch diff-audit with hard-rule failure & NO --fail-on-regression flag + --working *.blend rejection
        with tempfile.TemporaryDirectory(prefix='adv_b3_') as td3:
            w_js = Path(td3) / 'w.json'; w_js.write_text(json.dumps(fake_w), encoding='utf-8')
            c_js = Path(td3) / 'c.json'; c_js.write_text(json.dumps({{'hard_user_rules': [{{'id': 'r1', 'type': 'pairwise_clearance', 'mode': 'no_intersection', 'object_a': 'Obj1', 'object_b': 'Obj2', 'frames': [1], 'user_ref': 'no clip'}}]}}), encoding='utf-8')
            ops3 = Path(td3) / 'ops3.json'
            ops3.write_text(json.dumps([
                {{'id': 'da_noflag', 'op': 'diff-audit', 'args': ['--working', str(w_js), '--contract', str(c_js)], 'stop_on_fail': True}},
                {{'id': 'da_blend', 'op': 'diff-audit', 'args': ['--working', 'dummy.blend']}},
            ]), encoding='utf-8')
            b3_out = Path(td3) / 'b3.json'
            rc_b3 = blender_preview.cmd_batch(SimpleNamespace(ops_file=str(ops3), out=str(b3_out), json_out=False, blend=None))
            b3_rep = json.loads(b3_out.read_text(encoding='utf-8'))
            assert rc_b3 != 0 and not b3_rep['passed'], f'Batch allowed failing diff-audit without flag: {{b3_rep}}'
            assert b3_rep['ops'][1].get('skipped'), f'Phase 3 stop_on_fail did not skip next Phase 3 op: {{b3_rep["ops"]}}'

            # Empty batch ops list MUST fail!
            ops_empty = Path(td3) / 'ops_empty.json'; ops_empty.write_text('[]', encoding='utf-8')
            rc_be = blender_preview.cmd_batch(SimpleNamespace(ops_file=str(ops_empty), out=str(Path(td3) / 'be.json'), json_out=False, blend=None))
            assert rc_be != 0, f'Empty batch returned PASS (rc={{rc_be}})'

        # 4i. Relight rejection of missing named lightgroup passes & non-finite float16 HDR overflow
        import base64 as _b64_rl
        orig_read_exr = blender_lightgroup_relight._read_multilayer_exr_passes
        orig_bake = blender_lightgroup_relight._bake_ocio_lut
        try:
            _fake_lut_b64 = _b64_rl.b64encode(bytes(5 * 5 * 5 * 3)).decode('ascii')
            blender_lightgroup_relight._bake_ocio_lut = lambda *a, **kw: {{'size': 5, 'ev_min': -8.0, 'ev_max': 8.0, 'view_transform': 'AgX', 'look': 'None', 'rgb_u8_b64': _fake_lut_b64}}
            with tempfile.TemporaryDirectory(prefix='adv_rl_fail_') as td_rl:
                lt_d = bpy.data.lights.new('TestLt', 'POINT'); lt_o = bpy.data.objects.new('TestLt', lt_d); scene.collection.objects.link(lt_o)
                # (1) All named group passes missing -> MUST raise RuntimeError!
                blender_lightgroup_relight._read_multilayer_exr_passes = lambda *a: {{'Noisy': np.ones((4, 4, 3), dtype=np.float32), 'Combined': np.ones((4, 4, 3), dtype=np.float32)}}
                failed_missing = False
                try:
                    blender_lightgroup_relight.run_capture(bpy, SimpleNamespace(
                        frames='1', groups=None, out=td_rl, scale=50, samples=1, device='cpu', engine='cycles',
                        no_denoise=True, compositor='off', fast=True, safe_bvh=True, tile_size=0, fixed_seed=True, persistent_data=False, crop=None,
                    ), blender_preview._configure_render)
                except RuntimeError as exc:
                    failed_missing = '0/' in str(exc) or 'missing' in str(exc).lower()
                assert failed_missing, 'Relight accepted capture with 0 named lightgroup passes!'

                # (1b) Single assigned LG_TestLt missing while LG_World IS present -> MUST raise RuntimeError!
                blender_lightgroup_relight._read_multilayer_exr_passes = lambda *a: {{'Combined': np.ones((4, 4, 3), dtype=np.float32), 'LG_World': np.ones((4, 4, 3), dtype=np.float32)}}
                failed_single_missing = False
                try:
                    blender_lightgroup_relight.run_capture(bpy, SimpleNamespace(
                        frames='1', groups=None, out=td_rl, scale=50, samples=1, device='cpu', engine='cycles',
                        no_denoise=True, compositor='off', fast=True, safe_bvh=True, tile_size=0, fixed_seed=True, persistent_data=False, crop=None,
                    ), blender_preview._configure_render)
                except RuntimeError as exc:
                    failed_single_missing = 'LG_TestLt' in str(exc)
                assert failed_single_missing, 'Relight accepted capture with missing assigned LG_TestLt pass!'

                # (2) HDR > 65504 float16 overflow -> Inf -> MUST raise RuntimeError!
                def _hdr_exr(*a):
                    return {{
                        'Combined': np.full((4, 4, 3), 1e6, dtype=np.float32),
                        'LG_Light': np.zeros((4, 4, 3), dtype=np.float32),
                        'LG_TestLt': np.full((4, 4, 3), 1e6, dtype=np.float32),
                        'LG_World': np.zeros((4, 4, 3), dtype=np.float32),
                    }}
                blender_lightgroup_relight._read_multilayer_exr_passes = _hdr_exr
                failed_inf = False
                try:
                    blender_lightgroup_relight.run_capture(bpy, SimpleNamespace(
                        frames='1', groups=None, out=td_rl, scale=50, samples=1, device='cpu', engine='cycles',
                        no_denoise=True, compositor='off', fast=True, safe_bvh=True, tile_size=0, fixed_seed=True, persistent_data=False, crop=None,
                    ), blender_preview._configure_render)
                except RuntimeError as exc:
                    failed_inf = 'non-finite' in str(exc).lower()
                assert failed_inf, 'Relight accepted non-finite float16 HDR overflow!'
        finally:
            blender_lightgroup_relight._read_multilayer_exr_passes = orig_read_exr
            blender_lightgroup_relight._bake_ocio_lut = orig_bake

        print('ALL_BLENDER_ADVERSARIAL_TESTS_PASSED')
    """)
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as tf:
        tf.write(script)
        tf_path = Path(tf.name)
    try:
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        res = subprocess.run([bl_bin, "--factory-startup", "-b", "--python-exit-code", "1", "--python", str(tf_path)], capture_output=True, text=True, env=env)
        assert res.returncode == 0 and "ALL_BLENDER_ADVERSARIAL_TESTS_PASSED" in res.stdout, (
            f"Blender adversarial suite FAILED (rc={res.returncode}):\n{res.stdout[-2500:]}\n{res.stderr[-2500:]}"
        )
    finally:
        tf_path.unlink(missing_ok=True)
    print("[PASS] 4. Blender 5.3 adversarial suite (playblast, ab-crop exc restore, xray instances/OBJECT-slot, planar verts, exclusion_zone, lint 5.3, parity interior/GN/fmod/NaN/v2, batch gates, relight) OK")


def test_5_clip_behavioral() -> None:
    # 5a. Real callback exception inside _run_recycled_worker_batch MUST propagate AND kill+reap child worker!
    with tempfile.TemporaryDirectory(prefix="adv_clip_r3_") as td:
        td_p = Path(td)
        fake_worker = td_p / "fake_worker.py"
        fake_png = td_p / "0001.png"
        fake_png.write_bytes(b"PNG")
        fake_worker.write_text(textwrap.dedent(f"""
            import json, time
            print({blender_preview.EVENT_SENTINEL!r} + json.dumps({{"event": "still_ready", "frame": 1, "path": r"{fake_png}"}}), flush=True)
            time.sleep(60)
        """), encoding="utf-8")

        spawned_procs: list[subprocess.Popen] = []
        orig_popen = subprocess.Popen

        def _intercept_popen(cmd, **kw):
            # Replace blender command with our tiny Python worker that sleeps 60s after emitting still_ready
            p = orig_popen([sys.executable, "-u", str(fake_worker)], **kw)
            spawned_procs.append(p)
            return p

        def _boom(fr: int, p: Path) -> None:
            raise RuntimeError("injected_publish_failure")

        subprocess.Popen = _intercept_popen  # type: ignore[assignment]
        t0 = time.monotonic()
        caught = False
        try:
            blender_render_ops._run_recycled_worker_batch(
                blender_preview, "blender", td_p / "a.blend", [1, 2], td_p,
                SimpleNamespace(engine="cycles", scale=50, samples=2, device="cpu", compositor="off",
                                crop=None, no_denoise=True, fast=True, persistent_data=False, safe_bvh=True, tile_size=0),
                on_frame_ready=_boom,
            )
        except RuntimeError as exc:
            caught = ("injected_publish_failure" in str(exc))
        finally:
            subprocess.Popen = orig_popen  # type: ignore[assignment]
        dt = time.monotonic() - t0
        assert caught, "Callback exception was swallowed instead of propagating!"
        assert spawned_procs and spawned_procs[0].poll() is not None, "Orphaned worker process was NOT killed/reaped on callback failure!"
        assert dt < 5.0, f"Worker teardown hung ({dt:.1f}s)"

        # 5b. Audio truncation via ffprobe MUST fail clip gate (rc=2, passed=False, audio_truncated=True)!
        orig_batch = blender_render_ops._run_recycled_worker_batch
        orig_enc = blender_render_ops._encode_video_chunk
        orig_pub = blender_render_ops._publish_chunks
        orig_run = subprocess.run
        out_mp4 = td_p / "out.mp4"
        rec_p = td_p / "clip_rec.json"
        try:
            def _fake_batch(bp, bbin, bpath, bframes, png_dir, args, **kw):
                for fr in bframes:
                    p = png_dir / f"{fr:04d}.png"
                    p.write_bytes(b"PNG")
                    if kw.get("on_frame_ready"):
                        kw["on_frame_ready"](fr, p)
                return [], False, ""
            def _fake_enc(pngs, out_c, fps, fast):
                out_c.write_bytes(b"MP4")
            def _fake_pub(chunks, clip_out, *a, **kw):
                clip_out.write_bytes(b"MP4")
                return clip_out
            def _fake_run(cmd, **kw):
                if cmd and cmd[0] == "ffprobe":
                    return SimpleNamespace(returncode=0, stdout="1\n", stderr="")
                return orig_run(cmd, **kw)

            blender_render_ops._run_recycled_worker_batch = _fake_batch
            blender_render_ops._encode_video_chunk = _fake_enc
            blender_render_ops._publish_chunks = _fake_pub
            subprocess.run = _fake_run  # type: ignore[assignment]

            rc_c = blender_render_ops._run_batched_clip_coordinator(
                blender_preview,
                SimpleNamespace(
                    step=1, out=str(td_p / "frames"), clip_out=str(out_mp4), delete_frames=True,
                    save_before=False, clean_out=False, flush_every=2, batch_frames=2, fast=True,
                    audio=str(td_p / "a.wav"), frame_timeout=30, recover_oom=False, cpu_fallback=False,
                    device="cpu", receipt=str(rec_p), json_out=False,
                ),
                "blender", td_p / "a.blend", 1, 2, 24.0, "CYCLES",
            )
            rec = json.loads(rec_p.read_text(encoding="utf-8"))
            assert rc_c == 2 and (not rec["passed"]) and rec["audio_truncated"], f"Truncated audio clip returned PASS: rc={rc_c}, {rec}"
            rec_dir = Path(rec["recovery_frames_dir"]) if rec.get("recovery_frames_dir") else None
            assert rec_dir and rec_dir.is_dir() and len(list(rec_dir.glob("*.png"))) == 2, f"--delete-frames wiped recovery PNGs on failed clip gate: {rec}"
        finally:
            blender_render_ops._run_recycled_worker_batch = orig_batch
            blender_render_ops._encode_video_chunk = orig_enc
            blender_render_ops._publish_chunks = orig_pub
            subprocess.run = orig_run  # type: ignore[assignment]

    print("[PASS] 5. clip behavioral tests (callback propagates + kills/reaps worker + ffprobe audio_truncated fails gate) OK")


def test_ab_clip_preview_sources() -> None:
    """Scale is not quality; cached sides are not rendered or retimed."""
    from unittest.mock import patch

    with tempfile.TemporaryDirectory() as td:
        prev, new = Path(td) / "prev.mp4", Path(td) / "new.blend"
        prev.touch()
        new.touch()
        args = blender_preview.build_parser().parse_args([
            "ab-clip", "--prev", str(prev), "--new", str(new), "--range", "4-8",
            "--engine", "cycles", "--scale", "100", "--out", str(Path(td) / "out.mp4"),
        ])
        with (
            patch.object(blender_preview, "find_blender_executable", return_value="blender"),
            patch.object(blender_render_ops, "cmd_clip", return_value=0) as render,
            patch.object(blender_render_ops, "_hstack_labelled_videos") as stack,
            patch.object(blender_preview, "_emit_result") as emit,
        ):
            assert blender_preview.cmd_ab_clip(args) == 0
        render.assert_called_once()
        settings = render.call_args.args[1]
        assert settings.blend == str(new.resolve()) and settings.scale == 100
        assert stack.call_args.args[0][0][1] == prev.resolve()
        cached, rendered = emit.call_args.args[0]["sources"]
        assert cached == {"input": "video", "timing": "as_supplied"}
        assert rendered["fast"] is settings.fast is True
        assert rendered["cpu_fallback_allowed"] is settings.cpu_fallback is True


def test_6_scene_index_track_and_clean() -> None:
    """Verify new 1-shot complaint tools: CLI registration, cmd_clean orphan/venv sweep, and synthetic camera +X->+u sign proof."""
    p = blender_preview.build_parser()
    a_si = p.parse_args(["scene-index", "--blend", "x.blend", "--frame", "10", "--out", "idx.json"])
    a_tr = p.parse_args(["track", "--blend", "x.blend", "--object", "*Knot*", "--dist-to", "*Wall*", "--range", "10-20"])
    a_ab = p.parse_args(["ab-clip", "--prev", "old.mp4", "--new", "new.blend", "--range", "10-20", "--engine", "eevee", "--out", "cmp.mp4"])
    assert a_si.func is blender_preview.cmd_scene_index and a_tr.func is blender_preview.cmd_track and a_ab.func is blender_preview.cmd_ab_clip

    with tempfile.TemporaryDirectory(prefix="bp_clean_test_") as td:
        root = Path(td)
        orphan = root / "preview" / ".clip_frames_999_123"
        orphan.mkdir(parents=True)
        (orphan / "1.png").write_bytes(b"PNG")
        venv = root / "work" / "bad-venv"
        venv.mkdir(parents=True)
        (venv / "pyvenv.cfg").write_text("home = C:\\Python\n", encoding="utf-8")

        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            blender_preview.cmd_clean(SimpleNamespace(root=str(root), apply=False, prune_preview=False))
        rep_chk = json.loads(buf.getvalue())
        assert rep_chk["clip_orphan_dirs"] and rep_chk["venv_dirs"], f"clean check missed orphan/venv: {rep_chk}"

        buf2 = io.StringIO()
        with contextlib.redirect_stdout(buf2):
            blender_preview.cmd_clean(SimpleNamespace(root=str(root), apply=True, prune_preview=False))
        assert not orphan.exists(), "clean --apply failed to sweep .clip_frames_* orphan dir!"

    # Synthetic camera sign-convention proof in real Blender: moving +X must increase screen u (+RIGHT), -Z must decrease v (-DOWN)!
    blender_bin = blender_preview.find_blender_executable()
    script = (
        "import bpy, json, math, sys; "
        f"sys.path.insert(0, {str(SCRIPT_DIR)!r}); "
        "import blender_diagnostics as bd; "
        "sc = bpy.context.scene; sc.frame_start=1; sc.frame_end=3; "
        "cam_d = bpy.data.cameras.new('C'); cam = bpy.data.objects.new('C', cam_d); sc.collection.objects.link(cam); "
        "cam.location = (0.0, -5.0, 0.0); cam.rotation_euler = (math.radians(90.0), 0.0, 0.0); sc.camera = cam; "
        "bpy.ops.mesh.primitive_cube_add(size=0.4, location=(0.0, 0.0, 0.0)); cube = bpy.context.active_object; cube.name = 'Probe • Box'; "
        "cube.keyframe_insert('location', frame=1); "
        "cube.location = (1.0, 0.0, -0.8); cube.keyframe_insert('location', frame=3); "
        "from types import SimpleNamespace; "
        "idx = bd.run_scene_index(bpy, SimpleNamespace(frame=1, visible_only=False, out=None)); "
        # Box bottom at z=-0.2 touches the middle of a large face at frame 1.
        # Every vertex of that face is still far from every vertex of the box.
        "bpy.ops.mesh.primitive_plane_add(size=8, location=(0, 0, -0.2)); bpy.context.object.name = 'ContactPlane'; "
        "tr = bd.run_track(bpy, SimpleNamespace(object='*Probe*', dist_to='ContactPlane', frames=None, range='1-3', step=1)); "
        "print('__TEST6__:' + json.dumps({'sign': idx['camera_sign_card'], 'dir': tr['net_screen_dir'], 'dpx': tr['net_screen_dpx'], "
        "'method': tr['dist_to_method'], 'distance': tr['rows'][0]['dist_to']}))"
    )
    res = subprocess.run([blender_bin, "--factory-startup", "-b", "--python-expr", script], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"Synthetic camera test failed:\n{res.stderr}\n{res.stdout}"
    payload = None
    for ln in res.stdout.splitlines():
        if ln.startswith("__TEST6__:"):
            payload = json.loads(ln.split(":", 1)[1])
    assert payload is not None, f"Missing __TEST6__ payload:\n{res.stdout}"
    assert payload["method"] == "sampled_vertex_pairs" and payload["distance"] > 5, payload
    assert payload["sign"]["screen_right"] == "+X" and payload["sign"]["screen_up"] == "+Z", f"Wrong sign card: {payload}"
    assert payload["dir"] == "DOWN-RIGHT" and payload["dpx"][0] > 50 and payload["dpx"][1] < -50, f"Wrong track direction: {payload}"
    print("[PASS] 6. scene-index + track (+X->RIGHT, -Z->DOWN synthetic camera proof) + clean orphan/venv sweep OK")


def test_7_assets_and_crop_check() -> None:
    import zipfile
    import blender_assets
    import blender_review_html

    # 7a. Poly Haven plural type normalization & auto-format HDRI/model fetch + cache + zip-slip protection
    seen_urls: list[str] = []
    orig_fetch = blender_assets._fetch_json
    orig_dl = blender_assets._download_file

    def _fake_fetch(url: str, timeout: int = 15):
        seen_urls.append(url)
        if "/assets?t=models" in url:
            return {"fir_tree_01": {"name": "Fir Tree 01", "type": 2, "tags": ["tree", "foliage"], "categories": ["nature"], "download_count": 999}}
        if "/files/abandoned_greenhouse" in url:
            return {"hdri": {"1k": {"exr": {"url": "https://dl.polyhaven.org/file/ph-assets/HDRIs/exr/1k/abandoned_greenhouse_1k.exr"}}}}
        if "/files/rusty_metal_04" in url:
            return {
                "Diffuse": {"1k": {"jpg": {"url": "https://dl.polyhaven.org/rusty_metal_04_diff_1k.jpg"}}},
                "Rough": {"1k": {"jpg": {"url": "https://dl.polyhaven.org/rusty_metal_04_rough_1k.jpg"}}},
                "nor_gl": {"1k": {"png": {"url": "https://dl.polyhaven.org/rusty_metal_04_nor_gl_1k.png"}}},
                "AO": {"1k": {"jpg": {"url": "https://dl.polyhaven.org/rusty_metal_04_ao_1k.jpg"}}},
            }
        if "/files/evil_asset" in url:
            return {"blend": {"1k": {"blend": {"url": "https://dl.polyhaven.org/a.blend", "include": {"../escape.png": {"url": "https://dl.polyhaven.org/x.png"}}}}}}
        if "ambientcg.com" in url:
            return {"foundAssets": [{"assetId": "Concrete049", "downloadFolders": {"default": {"downloadFiletypeCategories": {"zip": {"downloads": [{"attribute": "1K-PNG", "downloadLink": "https://ambientcg.com/get?file=Concrete049_1K-PNG.zip"}]}}}}}]}
        raise AssertionError(f"Unexpected URL: {url}")

    def _fake_dl(url: str, dest: Path, timeout: int = 60):
        if dest.is_file() and dest.stat().st_size > 0:
            return dest, True
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.suffix == ".zip":
            with zipfile.ZipFile(dest, "w") as zf:
                zf.writestr("Concrete049_1K-PNG_Color.png", b"COLOR")
                zf.writestr("Concrete049_1K-PNG_Roughness.png", b"ROUGH")
                zf.writestr("Concrete049_1K-PNG_NormalGL.png", b"NORM")
        else:
            dest.write_bytes(b"ASSET-BYTES")
        return dest, False

    try:
        blender_assets._fetch_json = _fake_fetch
        blender_assets._download_file = _fake_dl
        hits = blender_assets.search_polyhaven("tree", asset_type="model", limit=5)
        assert hits and hits[0]["id"] == "fir_tree_01" and any("?t=models" in u for u in seen_urls), f"Bad Poly Haven search: {hits} {seen_urls}"

        with tempfile.TemporaryDirectory(prefix="bp_assets_test_") as td:
            out_dir = Path(td)
            r1 = blender_assets.fetch_polyhaven("abandoned_greenhouse", out_dir, fmt="auto", resolution="1k")
            assert r1["format"] == "exr" and r1["cached"] is False and Path(r1["main_file"]).is_file(), r1
            r2 = blender_assets.fetch_polyhaven("abandoned_greenhouse", out_dir, fmt="auto", resolution="1k")
            assert r2["cached"] is True, r2

            try:
                blender_assets.fetch_polyhaven("evil_asset", out_dir, fmt="auto", resolution="1k")
                raise AssertionError("Expected path traversal rejection")
            except ValueError:
                pass

            acg = blender_assets.fetch_ambientcg("Concrete049", out_dir, resolution="1K", extract=True)
            assert set(acg["maps"].keys()) >= {"color", "roughness", "normal_gl"}, acg

            pbr = blender_assets.fetch_polyhaven("rusty_metal_04", out_dir, fmt="pbr", resolution="1k")
            assert set(pbr["maps"].keys()) >= {"color", "roughness", "normal_gl", "ao"}, pbr

            # 7b. crop-check contact sheet with factual radiometric stats, regions & 4 native 1:1 crops
            proof_p = out_dir / "proof.png"
            ref_p = out_dir / "ref.png"
            _make_png(proof_p, (180, 120, 60), size=(640, 360))
            _make_png(ref_p, (130, 130, 125), size=(640, 360))
            out_sheet = out_dir / "check.png"
            rep = blender_review_html.build_crop_check(proof_p, out_sheet, ref_paths=[ref_p], regions={"center": (100, 100, 200, 200)})
            assert out_sheet.is_file() and len(rep["crops"]) == 4 and rep["proof_stats"]["sat_mean"] > rep["refs"][0]["stats"]["sat_mean"], rep
            assert "center" in rep["regions"] and rep["proof_stats"]["clipped_px"] == 0 and rep["proof_stats"]["black_px"] == 0, rep
    finally:
        blender_assets._fetch_json = orig_fetch
        blender_assets._download_file = orig_dl

    p = blender_preview.build_parser()
    a_cc = p.parse_args(["crop-check", "--proof", "p.png", "--ref", "r.jpg", "--out", "c.png"])
    assert a_cc.func is blender_preview.cmd_crop_check
    print("[PASS] 7. assets (Poly Haven plural/auto-HDRI/cache/path-safety + ambientCG extract) & crop-check OK")


if __name__ == "__main__":
    test_1_py_compile()
    test_2_golden_flip_manifest_oom_and_qa_brief()
    test_3_relight_curve_and_dom()
    test_4_blender_in_memory_adversarial()
    test_5_clip_behavioral()
    test_ab_clip_preview_sources()
    test_6_scene_index_track_and_clean()
    test_7_assets_and_crop_check()
    print("\n=== ALL 7 GOLDEN-ZONE ADVERSARIAL REGRESSION SUITES PASSED 100% ===")
