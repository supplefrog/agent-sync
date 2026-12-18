"""Unit tests for distill_look_to_engine.py (Offline Look-to-Engine & 33^3 .cube LUT Distiller).

Run:
    python -B test_distill_look_to_engine.py -v
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import distill_look_to_engine as dle


def _make_synthetic_image(h: int, w: int, *, gamma: float = 1.0, warm_bias: float = 0.0) -> np.ndarray:
    """Create a deterministic smooth multi-zone synthetic sRGB [0, 1] test image."""
    yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    xx = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
    base = np.clip(0.04 + 0.88 * (0.65 * xx + 0.35 * (1.0 - yy)), 0.0, 1.0)
    base = np.power(base, gamma)
    r = np.clip(base * (1.0 + 0.25 * warm_bias) + 0.06 * np.sin(xx * 9.0) * (1.0 - base), 0.0, 1.0)
    g = np.clip(base + 0.03 * np.cos(yy * 7.0) * base * (1.0 - base), 0.0, 1.0)
    b = np.clip(base * (1.0 - 0.30 * warm_bias) + 0.05 * np.sin((xx + yy) * 6.0) * (1.0 - base), 0.0, 1.0)
    return np.stack([r, g, b], axis=-1).astype(np.float32)


class TestCubeFormatAndOrdering(unittest.TestCase):
    def test_cube_roundtrip_and_r_fastest_ordering_asymmetric_probe(self):
        """Verify Adobe .cube R-fastest, G-middle, B-slowest ordering on asymmetric probe [0.8, 0.2, 0.5]."""
        n = 17
        ax = np.linspace(0.0, 1.0, n, dtype=np.float32)
        bb, gg, rr = np.meshgrid(ax, ax, ax, indexing="ij")
        # Deliberately asymmetric, channel-distinct smooth mapping so ANY swapped axis fails hard!
        out_r = np.clip(0.05 + 0.85 * rr + 0.06 * gg - 0.03 * bb, 0.0, 1.0)
        out_g = np.clip(0.02 + 0.10 * rr + 0.78 * gg + 0.05 * bb, 0.0, 1.0)
        out_b = np.clip(0.08 - 0.04 * rr + 0.07 * gg + 0.82 * bb, 0.0, 1.0)
        lut_bgr = np.stack([out_r, out_g, out_b], axis=-1).astype(np.float32)

        with tempfile.TemporaryDirectory() as td:
            cube_path = Path(td) / "asymmetric_order_test.cube"
            dle.write_cube_lut(cube_path, lut_bgr, title="Order_Check")
            parsed = dle.parse_cube_lut(cube_path)

            self.assertEqual(parsed["title"], "Order_Check")
            self.assertEqual(parsed["size"], n)
            self.assertEqual(parsed["entry_count"], n ** 3)

            # Verify raw file entry order directly: line index = b*N*N + g*N + r
            data_lines = [
                ln.strip()
                for ln in cube_path.read_text(encoding="utf-8").splitlines()
                if ln.strip()
                and not ln.strip().startswith(("#", "TITLE", "LUT_3D_SIZE", "DOMAIN_MIN", "DOMAIN_MAX"))
            ]
            self.assertEqual(len(data_lines), n ** 3)
            # Check R=1, G=0, B=0 is index 1 (R fastest!)
            r1_g0_b0 = np.asarray([float(x) for x in data_lines[1].split()], dtype=np.float32)
            np.testing.assert_allclose(r1_g0_b0, lut_bgr[0, 0, 1], atol=1e-5)
            # Check R=0, G=1, B=0 is index N (G middle!)
            r0_g1_b0 = np.asarray([float(x) for x in data_lines[n].split()], dtype=np.float32)
            np.testing.assert_allclose(r0_g1_b0, lut_bgr[0, 1, 0], atol=1e-5)
            # Check R=0, G=0, B=1 is index N*N (B slowest!)
            r0_g0_b1 = np.asarray([float(x) for x in data_lines[n * n].split()], dtype=np.float32)
            np.testing.assert_allclose(r0_g0_b1, lut_bgr[1, 0, 0], atol=1e-5)

            # Evaluate asymmetric probe [0.8, 0.2, 0.5] through parsed table
            probe = np.asarray([[0.8, 0.2, 0.5]], dtype=np.float32)
            expected = np.asarray(
                [
                    [
                        0.05 + 0.85 * 0.8 + 0.06 * 0.2 - 0.03 * 0.5,
                        0.02 + 0.10 * 0.8 + 0.78 * 0.2 + 0.05 * 0.5,
                        0.08 - 0.04 * 0.8 + 0.07 * 0.2 + 0.82 * 0.5,
                    ]
                ],
                dtype=np.float32,
            )
            got = dle.apply_cube_lut(probe, parsed["table_bgr"])
            np.testing.assert_allclose(got, expected, atol=1e-4)

            # Independent PyOpenColorIO FileTransform check when installed
            ocio_chk = dle._ocio_cross_check_cube(cube_path, probe)
            if ocio_chk["available"]:
                np.testing.assert_allclose(ocio_chk["output"], expected, atol=1e-4)


class TestDistilledGradeInvariants(unittest.TestCase):
    def test_strict_monotonicity_and_zero_warm_shadow_cast_default(self):
        """Even against a strongly warm reference, --no-warm-shift keeps neutral |R-B| <= 1e-4 & monotonic."""
        render = _make_synthetic_image(128, 192, gamma=1.25, warm_bias=-0.10)
        warm_ref = _make_synthetic_image(128, 192, gamma=0.82, warm_bias=0.75)

        params = dle.fit_distilled_grade(render, warm_ref, warm_shift=False, strength=1.0)
        self.assertFalse(params.warm_shift)
        self.assertEqual(params.split, (0.0,) * len(params.split))

        lut_bgr = dle.generate_cube_lut_table(params, size=33)
        self.assertEqual(lut_bgr.shape, (33, 33, 33, 3))
        self.assertTrue(np.isfinite(lut_bgr).all())

        with tempfile.TemporaryDirectory() as td:
            cube_path = Path(td) / "distilled_look.cube"
            dle.write_cube_lut(cube_path, lut_bgr, title="Neutral_Check")
            ver, _, _ = dle.verify_cube_lut(cube_path, render, params, expected_size=33, warm_shift=False)

            self.assertTrue(ver["all_gates_passed"])
            self.assertEqual(ver["entry_count"], 35937)
            self.assertTrue(ver["neutral_diagonal_strictly_monotonic"])
            self.assertGreater(ver["neutral_min_luma_step"], 0.0)
            self.assertLessEqual(ver["neutral_max_abs_r_minus_b"], 1e-4)
            self.assertLess(ver["agreement_vs_direct_mae_255"], 0.5)

    def test_warm_shift_opt_in_and_strength_zero_identity(self):
        """Strength=0.0 produces exact identity; warm_shift=True stays monotonic with bounded split."""
        render = _make_synthetic_image(96, 128, gamma=1.15, warm_bias=-0.05)
        warm_ref = _make_synthetic_image(96, 128, gamma=0.90, warm_bias=0.65)

        # Strength 0 -> exact identity
        p_id = dle.fit_distilled_grade(render, warm_ref, warm_shift=False, strength=0.0)
        lut_id = dle.generate_cube_lut_table(p_id, size=17)
        probe = np.asarray([[0.8, 0.2, 0.5], [0.1, 0.1, 0.1], [0.95, 0.4, 0.2]], dtype=np.float32)
        np.testing.assert_allclose(dle.apply_cube_lut(probe, lut_id), probe, atol=1e-5)

        # Warm shift opt-in still passes monotonicity & MAE
        p_warm = dle.fit_distilled_grade(render, warm_ref, warm_shift=True, strength=1.0)
        lut_warm = dle.generate_cube_lut_table(p_warm, size=33)
        with tempfile.TemporaryDirectory() as td:
            cp = Path(td) / "warm.cube"
            dle.write_cube_lut(cp, lut_warm, title="Warm_Check")
            ver, _, _ = dle.verify_cube_lut(cp, render, p_warm, expected_size=33, warm_shift=True)
            self.assertTrue(ver["neutral_diagonal_strictly_monotonic"])
            self.assertLess(ver["agreement_vs_direct_mae_255"], 0.5)


class TestStage1LightgroupAndStage2Audit(unittest.TestCase):
    def test_lightgroup_distillation_on_synthetic_multipass_npz(self):
        """Verify Stage 1 solver recovers synthetic lightgroup scaling & guards cool sky shadows."""
        h, w = 64, 96
        yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
        xx = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]

        # Three spatially distinct linear lightgroups
        sun_mask = np.clip(1.0 - np.hypot((xx - 0.80) * 1.4, (yy - 0.25) * 1.4), 0.0, 1.0)[..., None]
        sky_mask = np.clip(0.35 + 0.65 * (1.0 - yy) + 0.0 * xx, 0.0, 1.0)[..., None]
        sconce_mask = np.clip(1.0 - np.hypot((xx - 0.18) * 2.4, (yy - 0.55) * 2.0), 0.0, 1.0)[..., None]

        lg_sun = (sun_mask * np.asarray([1.15, 0.92, 0.68], dtype=np.float32) * 0.9).astype(np.float32)
        lg_sky = (sky_mask * np.asarray([0.36, 0.42, 0.52], dtype=np.float32) * 0.6).astype(np.float32)
        lg_sconce = (sconce_mask * np.asarray([1.25, 0.72, 0.30], dtype=np.float32) * 0.8).astype(np.float32)

        # Ground-truth target uses dimmed sun (0.55x), lifted sky (1.45x), boosted sconce (1.35x)
        true_lin = 0.55 * lg_sun + 1.45 * lg_sky + 1.35 * lg_sconce
        ref_srgb = dle.linear_to_srgb_filmic(true_lin, exposure=0.0)

        with tempfile.TemporaryDirectory() as td:
            npz_path = Path(td) / "synthetic_lg.npz"
            meta_path = Path(td) / "synthetic_lg.meta.json"
            np.savez_compressed(
                npz_path,
                Combined=(lg_sun + lg_sky + lg_sconce),
                LG_Sun=lg_sun,
                LG_Sky=lg_sky,
                LG_Sconce=lg_sconce,
            )
            meta_path.write_text(
                json.dumps(
                    {
                        "groups": ["LG_Sun", "LG_Sky", "LG_Sconce"],
                        "exposure": 0.0,
                        "base_lamp_energies": {
                            "LG_Sun": {"Sun": 6.0},
                            "LG_Sky": {"Skylight": 20.0},
                            "LG_Sconce": {"Jamb_Sconce": 80.0},
                        },
                    }
                ),
                encoding="utf-8",
            )

            lg_data = dle.load_lightgroup_data(npz_path)
            res = dle.distill_lightgroups(lg_data, ref_srgb, warm_shift=False, variants=48, seed=7)

            self.assertTrue(res["enabled"])
            self.assertGreater(res["loss_progression"]["relative_reduction_pct"], 25.0)
            # Check solver moved each group in the right physical direction!
            self.assertLess(res["per_group"]["LG_Sun"]["intensity_multiplier"], 0.85)
            self.assertGreater(res["per_group"]["LG_Sky"]["intensity_multiplier"], 1.15)
            # Cool-shadow guard: LG_Sky must NEVER get a negative (warm) Kelvin shift!
            self.assertGreaterEqual(res["per_group"]["LG_Sky"]["kelvin_delta"], 0.0)
            self.assertTrue(res["per_group"]["LG_Sky"]["cool_shadow_guarded"])
            # Check Blender & Three.js recommendations populated
            self.assertIn("Sun", res["blender_recommendations"]["scaled_lamp_watts"]["LG_Sun"])
            self.assertIn("LG_Sun", res["threejs_recommendations"]["lights"])
            self.assertEqual(res["threejs_recommendations"]["lights"]["LG_Sun"]["threejs_type"], "DirectionalLight")

    def test_stage2_material_exposure_audit(self):
        dark_render = _make_synthetic_image(96, 128, gamma=1.6, warm_bias=0.0)
        bright_ref = _make_synthetic_image(96, 128, gamma=0.9, warm_bias=0.2)
        audit = dle.audit_material_exposure(dark_render, bright_ref, warm_shift=False)
        adj = audit["engine_native_adjustments"]
        self.assertGreater(adj["exposure_ev_delta"], 0.2)
        self.assertIn("shadow_neutral_status", adj)
        self.assertIn("albedo_overshoot_warning", adj)
        self.assertIn("specular_headroom_status", adj)
        self.assertGreater(adj["micro_contrast_ratio"], 0.0)


class TestCLIEndToEnd(unittest.TestCase):
    def test_cli_exit_zero_and_artifacts_created(self):
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            ren_p = td_p / "render.png"
            ref_p = td_p / "ref.png"
            out_dir = td_p / "distill_out"

            ren = _make_synthetic_image(96, 144, gamma=1.2, warm_bias=-0.08)
            ref = _make_synthetic_image(96, 144, gamma=0.92, warm_bias=0.45)
            Image.fromarray(np.rint(ren * 255).astype(np.uint8)).save(ren_p)
            Image.fromarray(np.rint(ref * 255).astype(np.uint8)).save(ref_p)

            cmd = [
                sys.executable,
                "-B",
                str(SCRIPTS_DIR / "distill_look_to_engine.py"),
                "--render",
                str(ren_p),
                "--ref",
                str(ref_p),
                "--out",
                str(out_dir),
                "--lut-size",
                "33",
                "--no-warm-shift",
                "--strength",
                "1.0",
                "--title",
                "CLI_Test_Look",
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")

            # Verify all Stage 4 deliverables exist
            for fname in (
                "distilled_look.cube",
                "distilled_engine_params.json",
                "engine_snippets.json",
                "apply_lut_webgpu_snippet.js",
                "lut_preview_ab.png",
            ):
                self.assertTrue((out_dir / fname).is_file(), f"Missing artifact: {fname}")

            params_doc = json.loads((out_dir / "distilled_engine_params.json").read_text(encoding="utf-8"))
            ver = params_doc["stage3_cube_lut"]["verification"]
            self.assertTrue(ver["all_gates_passed"])
            self.assertEqual(ver["entry_count"], 35937)
            self.assertLessEqual(ver["neutral_max_abs_r_minus_b"], 1e-4)
            self.assertLess(ver["agreement_vs_direct_mae_255"], 0.5)

            # Validate generated ES module JavaScript syntax if node is installed
            if shutil.which("node"):
                chk = subprocess.run(
                    ["node", "--check", str(out_dir / "apply_lut_webgpu_snippet.js")],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(chk.returncode, 0, f"JS syntax check failed:\n{chk.stderr}")


if __name__ == "__main__":
    unittest.main()
