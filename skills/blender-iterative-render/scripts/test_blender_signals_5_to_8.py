"""Golden-zone unit tests for Signals 5-8 CLI tools installed in agent-sync:
  5. img2mesh (multi-backend Image-to-3D CLI & Blender postprocess script)
  6. blender_contact_dress (Bullet rigid-body drop + wet-seam proximity CLI)
  7. web_export (Cycles-baked procedural PBR + Draco glTF + Three.js viewer template)
  8. motion_shot (optical-flow handheld motion extractor + living-world shot pipeline)

Run:
  python -B test_blender_signals_5_to_8.py -v
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

SCRIPTS_DIR = Path(__file__).resolve().parent
for p in (
    SCRIPTS_DIR,
    SCRIPTS_DIR / "img2mesh",
    SCRIPTS_DIR / "web_export",
    SCRIPTS_DIR / "motion_shot",
    SCRIPTS_DIR / "camera_optics",
):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import blender_contact_dress
import blender_scale_audit
import blender_story_dress
import distill_look_to_engine
import img2mesh
import motion_shot
import video_motion_extract
import web_export


class TestSignal5Img2Mesh(unittest.TestCase):
    def test_img2mesh_help_and_diagnostics_without_site_packages(self):
        cli = SCRIPTS_DIR / "img2mesh" / "img2mesh.py"
        result = subprocess.run([sys.executable, "-I", "-S", str(cli), "--help"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--backend", result.stdout)
        with tempfile.TemporaryDirectory() as td:
            result = subprocess.run([sys.executable, "-I", "-S", str(cli), "--image", str(cli),
                                     "--blender", sys.executable, "--out", td], capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn("python -m pip install gradio_client trimesh Pillow", result.stderr)

    def test_module_and_postprocess_script_present(self):
        post = SCRIPTS_DIR / "img2mesh" / "blender_postprocess.py"
        self.assertTrue(post.is_file())
        self.assertTrue(hasattr(img2mesh, "main"))


class TestSignal6ContactDress(unittest.TestCase):
    def test_cli_refuses_inplace_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "scene.blend"
            p.write_bytes(b"BLENDER-dummy")
            res = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS_DIR / "blender_contact_dress.py"), "wet-seam", "--blend", str(p), "--out", str(p), "--floor", "Floor", "--colliders", "Wall"],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(res.returncode, 0)
        self.assertTrue(hasattr(blender_contact_dress, "main"))

    def test_story_dress_refuses_inplace_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "scene.blend"
            p.write_bytes(b"BLENDER-dummy")
            res = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS_DIR / "blender_story_dress.py"), "--blend", str(p), "--out", str(p)],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(res.returncode, 0)
        self.assertTrue(hasattr(blender_story_dress, "main"))

    def test_scale_audit_and_lut_distiller_entrypoints(self):
        self.assertTrue(hasattr(blender_scale_audit, "main"))
        self.assertIn("rooftop-courtyard", blender_scale_audit.PRESETS)
        self.assertTrue(hasattr(distill_look_to_engine, "main"))
        self.assertTrue(hasattr(distill_look_to_engine, "write_cube_lut"))


class TestSignal7WebExport(unittest.TestCase):
    def test_viewer_template_and_bundle_js_syntax(self):
        tmpl = SCRIPTS_DIR / "web_export" / "viewer_template.html"
        self.assertTrue(tmpl.is_file())
        with tempfile.TemporaryDirectory() as td:
            info = web_export.bundle_viewer(Path(td), title="UnitTest", vendor_dir=None, force_cdn=True)
            html = Path(info["index_html"]).read_text(encoding="utf-8")
            # v3 viewer invariants: planar reflection system, UV2 lightmaps, non-deprecated PCFShadowMap
            self.assertIn("setupPlanarReflections", html)
            self.assertIn("planarSystem", html)
            self.assertIn("lightMap", html)
            self.assertIn("THREE.PCFShadowMap", html)
            self.assertNotIn("PCFSoftShadowMap", html)
            m = re.search(r'<script type="module">(.*?)</script>', html, re.S)
            self.assertIsNotNone(m, "Missing ES module script in viewer_template.html")
            js_path = Path(td) / "check.mjs"
            js_path.write_text(m.group(1), encoding="utf-8")
            chk = subprocess.run(["node", "--check", str(js_path)], capture_output=True, text=True)
            self.assertEqual(chk.returncode, 0, chk.stderr)

    def test_v3_tiling_pbr_and_material_overrides_cli_flags(self):
        parser = web_export.build_parser()
        args = parser.parse_args(["--blend", "in.blend", "--out", "out_dir", "--bake-lightmap"])
        self.assertTrue(args.tiling_pbr)
        self.assertTrue(args.merge_by_material)
        self.assertIsNone(args.material_overrides)
        args2 = parser.parse_args([
            "--blend", "in.blend", "--out", "out_dir",
            "--no-tiling-pbr", "--material-overrides", "ov.json",
        ])
        self.assertFalse(args2.tiling_pbr)
        self.assertEqual(args2.material_overrides, "ov.json")


class TestSignal8MotionShot(unittest.TestCase):
    def test_v2_presets_and_anchored_cable_support(self):
        self.assertIn("check", motion_shot.PRESETS)
        self.assertIn("final", motion_shot.PRESETS)
        self.assertEqual(motion_shot.PRESETS["check"]["engine"], "EEVEE")
        self.assertEqual(motion_shot.PRESETS["check"]["res"], "960x540")
        self.assertLessEqual(motion_shot.PRESETS["check"]["samples"], 16)
        inj = (SCRIPTS_DIR / "motion_shot" / "motion_inject_blender.py").read_text(encoding="utf-8")
        self.assertIn("_MOT_AnchoredCable", inj)

    def test_synthesize_and_optical_flow_recovery(self):
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            # 1. Synthesize handheld curve
            curve = video_motion_extract.synthesize_motion(preset="handheld_breathing", frames=24, fps=24.0, seed=42)
            self.assertEqual(len(curve["frames"]), 24)
            self.assertIn("summary", curve)

            # 2. Extract motion from synthetic textured drifting clip
            h, w = 135, 240
            rng = np.random.default_rng(7)
            big = rng.integers(30, 225, (h + 40, w + 40, 3), dtype=np.uint8)
            big = cv2.GaussianBlur(big, (3, 3), 0.7)
            vid_p = td_p / "drift.avi"
            vw = cv2.VideoWriter(str(vid_p), cv2.VideoWriter_fourcc(*"MJPG"), 24.0, (w, h))
            for i in range(12):
                ox = 10 + i
                oy = 10 + (i // 2)
                vw.write(big[oy : oy + h, ox : ox + w])
            vw.release()

            ext = video_motion_extract.extract_video_motion(vid_p, fov_x_deg=55.0, max_frames=24)
            self.assertEqual(len(ext["frames"]), 12)
            # Smooth horizontal pan should produce monotonic yaw drift > 1.5 deg
            yaws = [f["yaw_deg"] for f in ext["frames"]]
            self.assertGreater(abs(yaws[-1] - yaws[0]), 1.5)

        # 3. Verify motion_shot locates sibling camera_optics cleanly inside agent-sync
        co, film_cls, cal_cls = motion_shot._import_camera_optics()
        self.assertTrue(hasattr(co, "finish"))
        self.assertIsNotNone(film_cls)
        self.assertIsNotNone(cal_cls)


if __name__ == "__main__":
    unittest.main()
