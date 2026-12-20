"""Tests for skills/frontend-ui-engineering/scripts/ui_audio_probe.cjs."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROBE = ROOT / "skills" / "frontend-ui-engineering" / "scripts" / "ui_audio_probe.cjs"


CLEAN_AUDIO_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Clean Synth</title></head>
<body>
<button id="hit" data-note="C4">C4</button>
<button id="hit2" data-note="E4">E4</button>
<button id="hit3" data-note="G4">G4</button>
<script>
let ac;
function play(freq) {
  ac ||= new (window.AudioContext || window.webkitAudioContext)();
  if (ac.state === 'suspended') ac.resume();
  const t = ac.currentTime;
  const jitter = 1 + (Math.random() - 0.5) * 0.04;
  const osc = ac.createOscillator();
  const filt = ac.createBiquadFilter();
  const pan = ac.createStereoPanner();
  const gain = ac.createGain();
  osc.type = 'sawtooth';
  osc.frequency.setValueAtTime(freq * jitter, t);
  filt.type = 'lowpass';
  filt.frequency.setValueAtTime(1800 * jitter, t);
  pan.pan.setValueAtTime((Math.random() - 0.5) * 0.6, t);
  gain.gain.setValueAtTime(0.0001, t);
  gain.gain.linearRampToValueAtTime(0.28, t + 0.008);
  gain.gain.exponentialRampToValueAtTime(0.0001, t + 0.25);
  osc.connect(filt).connect(pan).connect(gain).connect(ac.destination);
  osc.start(t);
  osc.stop(t + 0.28);
}
document.getElementById('hit').addEventListener('pointerdown', () => play(261.63));
document.getElementById('hit2').addEventListener('pointerdown', () => play(329.63));
document.getElementById('hit3').addEventListener('pointerdown', () => play(392.00));
</script>
</body></html>
"""

BROKEN_AUDIO_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Clipped Audio</title></head>
<body>
<button id="boom" data-note="C3">Boom</button>
<script>
let ac;
document.getElementById('boom').addEventListener('pointerdown', () => {
  console.error('synthetic audio fault');
  ac ||= new (window.AudioContext || window.webkitAudioContext)();
  const buf = ac.createBuffer(1, ac.sampleRate * 0.3, ac.sampleRate);
  const ch = buf.getChannelData(0);
  // Intentional severe DC offset + hard digital clipping
  for (let i = 0; i < ch.length; i++) ch[i] = 1.5;
  const src = ac.createBufferSource();
  src.buffer = buf;
  src.connect(ac.destination);
  src.start();
});
</script>
</body></html>
"""


class UIAudioProbeTests(unittest.TestCase):
    def test_script_syntax_valid(self) -> None:
        res = subprocess.run(["node", "--check", str(PROBE)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_passes_clean_stereo_audio_and_blocks_clipping_dc_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clean_html = root / "clean.html"
            broken_html = root / "broken.html"
            clean_out = root / "out_clean"
            broken_out = root / "out_broken"
            clean_html.write_text(CLEAN_AUDIO_HTML, encoding="utf-8")
            broken_html.write_text(BROKEN_AUDIO_HTML, encoding="utf-8")

            ok = subprocess.run(
                ["node", str(PROBE), str(clean_html), str(clean_out), "--strict", "--tail-ms", "300"],
                capture_output=True,
                text=True,
                timeout=45,
            )
            self.assertEqual(ok.returncode, 0, f"stdout={ok.stdout}\nstderr={ok.stderr}")
            tel = json.loads((clean_out / "audio_telemetry.json").read_text(encoding="utf-8"))
            self.assertTrue(tel["passed"])
            self.assertGreater(tel["metrics"]["peakDbfs"], -35)
            self.assertGreater(tel["metrics"]["stereoWidth"], 0.02)
            self.assertTrue((clean_out / "audition.wav").is_file())
            self.assertGreater((clean_out / "audition.wav").stat().st_size, 10000)
            self.assertTrue((clean_out / "audio_sheet.png").is_file())

            bad = subprocess.run(
                ["node", str(PROBE), str(broken_html), str(broken_out), "--strict", "--tail-ms", "250"],
                capture_output=True,
                text=True,
                timeout=45,
            )
            self.assertEqual(bad.returncode, 1, f"expected failure, got rc={bad.returncode}")
            bad_tel = json.loads((broken_out / "audio_telemetry.json").read_text(encoding="utf-8"))
            self.assertFalse(bad_tel["passed"])
            joined = " | ".join(bad_tel["blockers"]).lower()
            self.assertIn("console.error", joined)
            self.assertIn("clipping", joined)
            self.assertIn("dc offset", joined)


if __name__ == "__main__":
    unittest.main()
