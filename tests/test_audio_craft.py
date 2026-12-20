"""Tests for skills/audio-craft/scripts/audio_engine.py and audio_audit.py."""

from __future__ import annotations

import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "audio-craft" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import audio_engine as ae  # noqa: E402


class AudioCraftTests(unittest.TestCase):
    def test_wola_unity_and_sinc_antialias(self) -> None:
        rng = np.random.default_rng(7)
        noise = rng.normal(size=24000)
        reconstructed = ae.wola_filter(noise, lambda t, f: np.ones_like(f), n_fft=2048)
        self.assertLess(ae.peak(reconstructed - noise), 1e-10)

        t = np.arange(int(0.45 * ae.SR_DEFAULT), dtype=np.float64) / ae.SR_DEFAULT
        hi_tone = ae.raised_cosine_fade(np.sin(ae.TAU * 19000.0 * t), 0.02, 0.02)
        lo_tone = ae.raised_cosine_fade(np.sin(ae.TAU * 1000.0 * t), 0.02, 0.02)
        hi_rs, _ = ae.varispeed_sinc(hi_tone, 1.5)
        lo_rs, _ = ae.varispeed_sinc(lo_tone, 1.5)
        hi_db = ae.dbfs(ae.rms(hi_rs[2400:-2400]) * math.sqrt(2.0))
        lo_db = ae.dbfs(ae.rms(lo_rs[2400:-2400]) * math.sqrt(2.0))
        self.assertLess(hi_db, -80.0)
        self.assertLess(abs(lo_db), 0.1)

    def test_continuous_occlusion_profiles_attenuate_smoothly(self) -> None:
        sr = ae.SR_DEFAULT
        t = np.arange(int(2.0 * sr), dtype=np.float64) / sr
        # Test low_band on a 180 Hz pulse-like tone (simulating heartbeat band)
        low_sig = ae.raised_cosine_fade(np.sin(ae.TAU * 180.0 * t) * 0.4, 0.03, 0.03)
        occ_low = ae.apply_continuous_occlusion(low_sig, (0.0, 2.0), (0.0, 1.0), profile="low_band", seed=11)
        early_rms = ae.rms(occ_low[int(0.15 * sr) : int(0.45 * sr)])
        late_rms = ae.rms(occ_low[int(1.55 * sr) : int(1.85 * sr)])
        self.assertLess(late_rms, early_rms * 0.30, "low_band occlusion must clearly attenuate 180 Hz deep sweep")

        # Test abdominal_gi suppresses >1 kHz splash energy
        splash = ae.raised_cosine_fade(np.sin(ae.TAU * 1500.0 * t) * 0.4 + np.sin(ae.TAU * 180.0 * t) * 0.2, 0.03, 0.03)
        occ_gi = ae.apply_continuous_occlusion(splash, (0.0, 2.0), (0.5, 0.8), profile="abdominal_gi", seed=12)
        mono = ae.to_mono(occ_gi)
        spec = np.abs(np.fft.rfft(mono)) ** 2
        freqs = np.fft.rfftfreq(len(mono), 1.0 / sr)
        hi_share = float(np.sum(spec[freqs > 1000.0]) / (np.sum(spec) + 1e-12))
        self.assertLess(hi_share, 0.05)

    def test_phrase_pool_rubberband_and_modal_impacts(self) -> None:
        sr = ae.SR_DEFAULT
        # Build synthetic 3-phrase track separated by silence
        buf = np.zeros(int(3.2 * sr), dtype=np.float64)
        for idx, start_s in enumerate((0.2, 1.3, 2.4)):
            dur = int(0.75 * sr)
            t = np.arange(dur, dtype=np.float64) / sr
            env = np.minimum(1.0, t / 0.04) * np.exp(-np.maximum(0.0, t - 0.30) / 0.09)
            seg = ae.raised_cosine_fade(np.sin(ae.TAU * (240.0 + idx * 55.0) * t) * env * 0.35, 0.02, 0.06)
            i0 = int(start_s * sr)
            buf[i0 : i0 + dur] += seg
        pool = ae.extract_phrase_pool(buf, min_dur_s=0.35, silence_db=-42.0, min_gap_s=0.12)
        self.assertEqual(len(pool), 3)
        shifted = ae.rubberband_shift(pool[0]["audio"], pitch=1.06, tempo=0.95)
        self.assertEqual(len(ae.detect_abrupt_cutoffs(shifted)), 0)

        for mat in ("steel", "wood", "rubber", "flesh"):
            hit = ae.synthesize_modal_impact(mat, velocity=0.8, seed=3)
            self.assertEqual(hit.shape[1], 2)
            self.assertEqual(len(ae.detect_abrupt_cutoffs(hit)), 0)

    def test_audio_audit_cli_passes_clean_and_blocks_chopped_clipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clean_wav = root / "clean.wav"
            bad_wav = root / "bad.wav"

            hb = ae.synthesize_heartbeat(duration_s=2.0, bpm_start=70.0, bpm_end=95.0, seed=5)
            hb_st = ae.active_rms_normalize(ae.diffuse_stereo(hb, seed=9, mix=0.14), target_db=-20.0, peak_cap_db=-3.0)
            ae.write_wav(clean_wav, hb_st, bits=16)

            # Hard-chopped + clipped negative control
            sr = ae.SR_DEFAULT
            bad = np.zeros((sr, 2), dtype=np.float64)
            bad[: int(0.4 * sr), :] = 1.0
            ae.write_wav(bad_wav, bad, bits=16)

            audit_script = SCRIPTS / "audio_audit.py"
            ok = subprocess.run(
                [sys.executable, "-B", str(audit_script), str(clean_wav), "--out", str(root / "ok_out"), "--strict"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(ok.returncode, 0, f"stdout={ok.stdout}\nstderr={ok.stderr}")
            rep_ok = json.loads((root / "ok_out" / "audio_audit.json").read_text(encoding="utf-8"))
            self.assertTrue(rep_ok["passed"])
            self.assertTrue((root / "ok_out" / "audio_audit_sheet.png").is_file())

            fail = subprocess.run(
                [sys.executable, "-B", str(audit_script), str(bad_wav), "--out", str(root / "bad_out"), "--strict"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(fail.returncode, 1, f"expected fail, got rc={fail.returncode}")
            rep_bad = json.loads((root / "bad_out" / "audio_audit.json").read_text(encoding="utf-8"))
            self.assertFalse(rep_bad["passed"])
            joined = " | ".join(rep_bad["files"][0]["blockers"]).lower()
            self.assertIn("clipping", joined)
            self.assertIn("abrupt cutoffs", joined)
            self.assertIn("dc offset", joined)


if __name__ == "__main__":
    unittest.main()
