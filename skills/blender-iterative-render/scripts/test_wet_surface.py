"""Pure-CPU unit tests for blender_wet_surface.py hydrology & calibration invariants."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
import warnings
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import blender_wet_surface as bws


class TestWetSurfaceHydrology(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.base_dir = Path(cls._tmp.name) / "default_bake"
        cls.meta = bws.bake_hydrology(
            cls.base_dir,
            size=384,
            world_size_m=14.0,
            evap_mm=1.4,
            wick_mm=35.0,
            seed=42,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_16bit_png_depth_all_maps(self) -> None:
        for name in bws.HYDROLOGY_FILES:
            p = self.base_dir / name
            self.assertTrue(p.is_file(), f"Missing hydrology map: {name}")
            arr = cv2.imread(str(p), cv2.IMREAD_UNCHANGED)
            self.assertIsNotNone(arr, f"Could not read {name}")
            self.assertEqual(arr.dtype, np.uint16, f"{name} must be strict uint16, got {arr.dtype}")
            self.assertEqual(arr.shape, (384, 384), f"Unexpected shape for {name}: {arr.shape}")

    def test_pool_fraction_refined_range(self) -> None:
        pf = self.meta["pool_fraction"]
        self.assertGreaterEqual(pf, 0.04, f"pool_fraction too dry: {pf}")
        self.assertLessEqual(pf, 0.16, f"pool_fraction flooded skating-rink: {pf}")
        self.assertGreater(self.meta["damp_fraction"], 0.10, "Expected organic damp capillary halos")

    def test_monotonic_evaporation_sensitivity(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            m_wet = bws.bake_hydrology(Path(td) / "e05", size=256, world_size_m=14.0, evap_mm=0.5, seed=42)
            m_mid = bws.bake_hydrology(Path(td) / "e14", size=256, world_size_m=14.0, evap_mm=1.4, seed=42)
            m_dry = bws.bake_hydrology(Path(td) / "e30", size=256, world_size_m=14.0, evap_mm=3.0, seed=42)
        self.assertGreater(m_wet["pool_fraction"], m_mid["pool_fraction"])
        self.assertGreater(m_mid["pool_fraction"], m_dry["pool_fraction"])
        self.assertGreater(m_wet["pool_fraction"], m_dry["pool_fraction"])

    def test_sha256_sidecar_integrity(self) -> None:
        meta_path = self.base_dir / "hydrology_meta.json"
        self.assertTrue(meta_path.is_file())
        sidecar = json.loads(meta_path.read_text(encoding="utf-8"))
        for key in ("height_min_m", "height_max_m", "texel_m", "pool_fraction", "damp_fraction", "evap_mm", "wick_mm", "sha256"):
            self.assertIn(key, sidecar)
        self.assertEqual(set(sidecar["sha256"].keys()), set(bws.HYDROLOGY_FILES))
        for name, expected in sidecar["sha256"].items():
            actual = bws.sha256_file(self.base_dir / name)
            self.assertEqual(actual, expected, f"SHA-256 mismatch for {name}")

    def test_coat_height_flat_in_pool_vs_rough_on_dry_crests(self) -> None:
        hc_u16 = cv2.imread(str(self.base_dir / "coat_height_16bit.png"), cv2.IMREAD_UNCHANGED)
        d_u16 = cv2.imread(str(self.base_dir / "water_depth_16bit.png"), cv2.IMREAD_UNCHANGED)
        hc = (hc_u16.astype(np.float32) / 65535.0) * (self.meta["coat_height_max_m"] - self.meta["coat_height_min_m"])
        depth = (d_u16.astype(np.float32) / 65535.0) * self.meta["water_depth_max_m"]
        gy, gx = np.gradient(hc, self.meta["texel_m"])
        grad_mag = np.hypot(gx, gy)

        # Interior genuine pools (D > 2.8 mm, eroded 1 px off bank edges) vs dry crests (D < 0.1 mm)
        pool_interior = cv2.erode((depth > 0.0028).astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
        dry_crests = depth < 0.0001
        self.assertTrue(np.any(pool_interior), "Expected genuine deep pool pixels (D > 2.8 mm)")
        self.assertTrue(np.any(dry_crests), "Expected dry crest pixels")

        med_pool_grad = float(np.median(grad_mag[pool_interior]))
        med_dry_grad = float(np.median(grad_mag[dry_crests]))
        self.assertLess(med_pool_grad, 0.002, f"Pool coat height not flat: median grad={med_pool_grad}")
        self.assertGreater(med_dry_grad, med_pool_grad * 5.0 + 0.005, f"Dry crests too smooth: {med_dry_grad} vs {med_pool_grad}")

    def test_8bit_micro_height_warns_and_anti_aliases(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p8 = Path(td) / "micro8.png"
            step = np.zeros((64, 64), dtype=np.uint8)
            step[:, 32:] = 200
            cv2.imwrite(str(p8), step)
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                arr = bws.load_micro_height(p8)
            self.assertTrue(any(issubclass(w.category, UserWarning) for w in caught), "8-bit input must emit UserWarning")
            self.assertEqual(arr.dtype, np.float32)
            # Anti-aliasing should create intermediate values along the step edge
            mid_col = arr[:, 31:33]
            self.assertTrue(np.any((mid_col > 0.05) & (mid_col < 0.70)))

    def test_cli_bake_hydrology_with_16bit_micro(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p16 = Path(td) / "micro16.png"
            rng = np.random.default_rng(1)
            cv2.imwrite(str(p16), (rng.uniform(0.0, 1.0, (128, 128)) * 65535.0).astype(np.uint16))
            out = Path(td) / "cli_out"
            rc = bws.main([
                "bake-hydrology", "--out", str(out), "--micro-height", str(p16),
                "--size", "256", "--world-size-m", "14.0", "--evap-mm", "1.4", "--seed", "7",
            ])
            self.assertEqual(rc, 0)
            meta = json.loads((out / "hydrology_meta.json").read_text(encoding="utf-8"))
            self.assertGreaterEqual(meta["pool_fraction"], 0.04)
            self.assertLessEqual(meta["pool_fraction"], 0.16)

    def test_furnace_calibrated_lekner_dorf_tarry_range(self) -> None:
        # Verify calibrated darkening maps dry asphalt (0.12-0.17) into tarry wet (~0.03-0.05) without crushing
        for dry_a in (0.12, 0.15, 0.17):
            k_ld = bws.LEKNER_DORF_NUM / (1.0 - bws.LEKNER_DORF_RI * dry_a)
            wet_valley = dry_a * k_ld * 0.44 * bws.FURNACE_COAT_TRANSMITTANCE
            wet_stone = dry_a * k_ld * 0.64 * bws.FURNACE_COAT_TRANSMITTANCE
            self.assertGreaterEqual(wet_valley, 0.025)
            self.assertLessEqual(wet_valley, 0.052)
            self.assertGreater(wet_stone, wet_valley)


if __name__ == "__main__":
    unittest.main()
