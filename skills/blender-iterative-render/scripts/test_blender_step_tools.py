"""Golden-zone unit tests for the 4 model-agnostic step-function CLI tools:
  1. ref2layout (VP camera math & blocking geometry export)
  2. blender_ref_diff (4-panel visual diff & ranked gap locator)
  3. blender_img2pbr (single-plate albedo/height/normal/roughness/metallic extractor)
  4. camera_optics (physical 3-band halation, radial CA/MTF/vignette, grain decorrelation, grade invertibility)

Run:
  python -B -m unittest -v test_blender_step_tools.py
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import numpy as np
from PIL import Image

SCRIPTS_DIR = Path(__file__).resolve().parent
for p in (SCRIPTS_DIR, SCRIPTS_DIR / "camera_optics", SCRIPTS_DIR / "ref2layout"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import blender_img2pbr
import blender_ref_diff
from camera_optics import Film, decode_png, encode_png, grain, halation, lens
from film_grade import fit, logit, luma
from geometry_export import compute_camera_normals, export_blocking_obj


class TestImg2PBR(unittest.TestCase):
    def test_extract_outputs_all_five_maps(self):
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            h, w = 96, 128
            yy, xx = np.mgrid[0:h, 0:w]
            arr = np.zeros((h, w, 3), dtype=np.uint8)
            arr[..., 0] = np.clip(120 + 40 * np.sin(xx / 6.0) + 30 * (yy > h // 2), 0, 255)
            arr[..., 1] = np.clip(110 + 35 * np.sin(xx / 6.0), 0, 255)
            arr[..., 2] = np.clip(100 + 30 * np.cos(yy / 5.0), 0, 255)
            src = td_p / "plate.png"
            Image.fromarray(arr).save(src)
            out = td_p / "pbr"
            res = blender_img2pbr.extract(src, out, metal=0.6, roughness=0.45, relief=1.8)
            self.assertEqual(res["size"], [w, h])
            for name in ("albedo.png", "height.png", "normal_gl.png", "roughness.png", "metallic.png"):
                self.assertTrue((out / name).is_file(), f"Missing {name}")
            height_img = np.asarray(Image.open(out / "height.png"))
            self.assertEqual(height_img.dtype, np.uint16)
            normal_img = np.asarray(Image.open(out / "normal_gl.png"))
            self.assertEqual(normal_img.shape, (h, w, 3))
            # OpenGL tangent-space Z should point predominantly +Z (> 128)
            self.assertGreater(float(normal_img[..., 2].mean()), 200.0)


class TestRefDiff(unittest.TestCase):
    def test_detects_known_dark_and_color_faults(self):
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            h, w = 180, 320
            rng = np.random.default_rng(7)
            base = rng.uniform(0.35, 0.65, (h, w, 3)).astype(np.float32)
            ren = base.copy()
            # Inject an obvious dark + cool fault patch in bottom-left
            ren[100:165, 20:110, :] = np.array([0.08, 0.12, 0.25], dtype=np.float32)
            ref_p = td_p / "ref.png"
            ren_p = td_p / "ren.png"
            Image.fromarray(np.rint(base * 255).astype(np.uint8)).save(ref_p)
            Image.fromarray(np.rint(ren * 255).astype(np.uint8)).save(ren_p)

            report = blender_ref_diff.analyze_diff(ren_p, ref_p, td_p / "out", tag="unit", top_k=3)
            self.assertIn("global_scores", report)
            self.assertIn("radiometry_audit", report)
            self.assertGreater(len(report["top_gap_regions"]), 0)
            self.assertTrue((td_p / "out" / "diff_sheet_unit.png").is_file())
            self.assertTrue((td_p / "out" / "hero_crops_unit.png").is_file())
            self.assertTrue((td_p / "out" / "diff_report_unit.json").is_file())
            top1 = report["top_gap_regions"][0]
            # Top-1 box should overlap our injected fault region [20..110, 100..165]
            x0, y0, x1, y1 = top1["bbox"]
            self.assertGreater(min(x1, 110) - max(x0, 20), 20)
            self.assertGreater(min(y1, 165) - max(y0, 100), 20)

    def test_radiometry_audit_catches_cold_shadows_and_clipped_sun_disc(self):
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            h, w = 180, 320
            # Warm hazy reference (warm shadows B/R ~0.55, smooth hazy sky)
            ref = np.zeros((h, w, 3), dtype=np.float32)
            ref[:90, :] = np.array([0.82, 0.72, 0.62], dtype=np.float32)
            ref[90:, :] = np.array([0.24, 0.18, 0.13], dtype=np.float32)
            # Cold-shadow render + pasted hard white clipped sun disc in upper sky
            ren = ref.copy()
            ren[90:, :] = np.array([0.16, 0.18, 0.22], dtype=np.float32)  # cold blue shadows (B/R > 1.3)
            yy, xx = np.mgrid[0:h, 0:w]
            disc = ((xx - 240) ** 2 + (yy - 50) ** 2) <= 10 ** 2
            ren[disc] = 1.0
            ref_p, ren_p = td_p / "ref.png", td_p / "ren.png"
            Image.fromarray(np.rint(ref * 255).astype(np.uint8)).save(ref_p)
            Image.fromarray(np.rint(ren * 255).astype(np.uint8)).save(ren_p)
            report = blender_ref_diff.analyze_diff(ren_p, ref_p, td_p / "out", tag="rad", top_k=3)
            findings = "\n".join(report["radiometry_audit"]["findings"])
            self.assertIn("COLD_SHADOWS", findings)
            self.assertIn("CLIPPED_SUN_DISC", findings)


class TestCameraOptics(unittest.TestCase):
    def test_halation_conservation_and_spectral_order(self):
        base = np.full((257, 640, 3), 0.18, dtype=np.float32)
        out0, _ = halation(base, Film())
        np.testing.assert_array_equal(out0, base)
        base[128, 320] = 20.0
        img, info = halation(base, Film())
        self.assertEqual(info["donor_pixels"], 1)
        r, g, b = img[128, 327]
        self.assertTrue(r > g > b > 0.18)
        np.testing.assert_allclose(img.sum(axis=(0, 1), dtype="d"), base.sum(axis=(0, 1), dtype="d"), atol=1e-3)

    def test_radial_ca_vignette_and_grain_decorrelation(self):
        ramp = np.broadcast_to(np.arange(401, dtype=np.float32)[None, :, None], (201, 401, 3)).copy()
        ca = lens(ramp, replace(Film(), mtf_sigma=0.0, falloff=0.0))
        np.testing.assert_array_equal(ca[100, 200], ramp[100, 200])
        self.assertTrue(0.35 < ca[1, -2, 2] - ca[1, -2, 0] < 0.65)
        field = lens(np.ones_like(ramp), Film())
        self.assertTrue(0.8 < field[0, 0, 1] < 0.95)
        patch = np.full((256, 256, 3), 0.35, dtype=np.float32)
        noisy, ginfo = grain(patch, Film(), seed=42)
        self.assertLess(ginfo["max_abs_corr"], 0.05)
        np.testing.assert_array_equal(noisy, grain(patch, Film(), seed=42)[0])

    def test_calibration_round_trip_and_monotonicity(self):
        rng = np.random.default_rng(1)
        src = rng.uniform(0.05, 0.95, (128, 128, 3)).astype(np.float32)
        ref = np.clip(src * np.array([1.08, 1.0, 0.88], dtype=np.float32) + 0.03, 0.01, 0.99)
        cal = fit(src, ref)
        rt = cal.apply(cal.apply(src), inverse=True)
        np.testing.assert_allclose(rt, src, atol=1.0 / 65535.0, rtol=0.0)
        np.testing.assert_allclose(encode_png(decode_png(src)), src, atol=5e-7)
        neutral = np.repeat(np.linspace(0.001, 0.999, 2048, dtype=np.float32)[:, None], 3, axis=1)
        self.assertTrue((np.diff(luma(logit(cal.apply(neutral)))) > 0).all())

    def test_no_warm_shift_preserves_neutral_balance(self):
        rng = np.random.default_rng(2)
        src = rng.uniform(0.08, 0.92, (128, 128, 3)).astype(np.float32)
        # Artificially warm reference should NOT force a warm split tint when no_warm_shift=True
        warm_ref = np.clip(src * np.array([1.22, 1.0, 0.72], dtype=np.float32), 0.01, 0.99)
        cal = fit(src, warm_ref, no_warm_shift=True)
        self.assertEqual(cal.split, (0.0,) * 6)
        self.assertLessEqual(cal.saturation, 1.00)
        # Neutral grey ramp stays strictly neutral (R == G == B) after neutral grade
        grey = np.repeat(np.linspace(0.05, 0.95, 256, dtype=np.float32)[:, None], 3, axis=1)
        graded = cal.apply(grey)
        np.testing.assert_allclose(graded[:, 0], graded[:, 2], atol=1e-6)
        rt = cal.apply(cal.apply(src), inverse=True)
        np.testing.assert_allclose(rt, src, atol=1.0 / 65535.0, rtol=0.0)


class TestRef2LayoutGeometry(unittest.TestCase):
    def test_normals_and_discontinuity_pruned_obj_export(self):
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            h, w = 90, 160
            # Synthetic depth plane with a sharp depth cliff on the right half
            depth = np.full((h, w), 8.0, dtype=np.float32)
            depth[:, w // 2 :] = 30.0
            normals, bgr_vis = compute_camera_normals(depth, fx=160.0, fy=160.0, cx=w / 2.0, cy=h / 2.0)
            self.assertEqual(normals.shape, (h, w, 3))
            self.assertEqual(bgr_vis.shape, (h, w, 3))
            # Flat perpendicular plane normals should point toward camera (unit length)
            norms = np.linalg.norm(normals, axis=-1)
            np.testing.assert_allclose(norms[10:80, 10:60], 1.0, atol=1e-4)

            img_rgb = np.full((h, w, 3), 128, dtype=np.uint8)
            tex_p = td_p / "ref.png"
            Image.fromarray(img_rgb).save(tex_p)
            obj_p = td_p / "blocking.obj"
            c2w = np.eye(4, dtype=np.float64)
            c2w[2, 3] = 1.6
            stats = export_blocking_obj(
                depth_metric=depth,
                image_rgb=img_rgb,
                image_path=tex_p,
                camera={"focal_length_px": 160.0, "principal_point_px": [w / 2.0, h / 2.0]},
                pose={"cam_to_world_4x4": c2w.tolist()},
                out_obj=obj_p,
                mesh_width=40,
                discont_ratio=1.1,
            )
            self.assertTrue(obj_p.is_file())
            self.assertGreater(stats["triangles"], 0)
            self.assertGreater(stats["pruned_discontinuity_triangles"], 0)

    def test_anchor_calibration_plan_and_choreography_metrics(self):
        import choreography_check
        import space_calibration

        h, w = 180, 320
        fx = 260.0
        cx, cy = w / 2.0, h / 2.0
        # Synthetic uncalibrated depth scaled 2.0x too large (raw eye height = 3.2m instead of 1.6m)
        depth_raw = np.full((h, w), 16.0, dtype=np.float32)
        depth_raw[100:, :] = np.linspace(16.0, 6.0, h - 100, dtype=np.float32)[:, None]
        normals_cam = np.zeros((h, w, 3), dtype=np.float32)
        normals_cam[100:, :, 1] = 1.0  # upward floor normal in OpenGL camera space
        normals_cam[:100, :, 2] = 1.0

        cam = {
            "image_width": w,
            "image_height": h,
            "focal_length_px": fx,
            "focal_length_mm": 29.25,
            "fov_x_deg": 63.0,
            "principal_point_px": [cx, cy],
            "v_horizon_norm": 0.5,
            "vanishing_points": [{"norm_uv": [0.55, 0.50]}],
        }
        M = np.eye(4, dtype=np.float64)
        # Camera space (X right, Y up, Z back) -> World (X right, Y forward, Z up)
        M[:3, :3] = np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]], dtype=np.float64)
        M[:3, 3] = np.array([0.0, 0.0, 3.2], dtype=np.float64)
        pose_raw = {"eye_height_m": 3.2, "ground_rmse_m": 0.04, "cam_location_world": [0, 0, 3.2], "cam_to_world_4x4": M.tolist()}

        # At z=16m, vertical span dv=0.18*180=32.4px has raw height 32.4*16/260 = 1.994m; target=1.0m -> scale ~0.50
        depth_cal, pose_cal, cal_rep = space_calibration.calibrate_metric_scale(
            depth_raw, cam, pose_raw, anchors=["0.50,0.40,0.58,1.00:post"]
        )
        self.assertTrue(cal_rep["calibrated"])
        self.assertAlmostEqual(cal_rep["scale_factor"], 0.5015, delta=0.03)
        self.assertAlmostEqual(pose_cal["eye_height_m"], 1.60, delta=0.10)

        sp = space_calibration.measure_reference_space(depth_cal, depth_raw, normals_cam, cam, pose_cal, raw_max_depth_m=80.0)
        spec = space_calibration.emit_ref_scale_spec(sp, cal_rep)
        self.assertIn("corridor_width_m", spec["thresholds"])
        with tempfile.TemporaryDirectory() as td:
            plan_p = space_calibration.render_metric_plan(sp, cal_rep, cam, Path(td) / "plan.png")
            self.assertTrue(plan_p.is_file())

        # Choreography depth comparison: identical layout = corr ~1.0, inverted depth = low corr
        m_same, _ = choreography_check.compare_depth_choreography(depth_cal, depth_cal)
        m_flip, _ = choreography_check.compare_depth_choreography(depth_cal, depth_cal[::-1, :])
        self.assertGreater(m_same["depth_rank_corr"], 0.99)
        self.assertLess(m_flip["depth_rank_corr"], 0.25)


class TestPBRHelpers(unittest.TestCase):
    def test_hdri_shoulder_preserves_midtones_and_compresses_peaks(self):
        import blender_pbr_helpers

        mid = np.array([[[0.5, 0.8, 1.2]]], dtype=np.float32)
        out_mid = blender_pbr_helpers.compress_hdri_shoulder(mid, knee=2.3, rolloff=2.4)
        np.testing.assert_allclose(out_mid, mid, atol=1e-6)

        peak = np.array([[[60.0, 30.0, 15.0]]], dtype=np.float32)
        out_peak = blender_pbr_helpers.compress_hdri_shoulder(peak, knee=2.3, rolloff=2.4)
        self.assertLess(float(out_peak.max()), 20.0)
        # Hue ratio R:G:B remains strictly preserved under scalar luma rolloff
        np.testing.assert_allclose(out_peak[0, 0] / out_peak[0, 0, 2], np.array([4.0, 2.0, 1.0]), atol=1e-4)


if __name__ == "__main__":
    unittest.main()
