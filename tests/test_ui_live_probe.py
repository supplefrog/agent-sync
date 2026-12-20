"""Live & negative-control tests for skills/frontend-ui-engineering/scripts/ui_live_probe.cjs."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
PROBE_SCRIPT = REPO_ROOT / "skills" / "frontend-ui-engineering" / "scripts" / "ui_live_probe.cjs"


class UILiveProbeTests(unittest.TestCase):
    def test_script_syntax_valid(self) -> None:
        self.assertTrue(PROBE_SCRIPT.is_file())
        if not shutil.which("node"):
            self.skipTest("node not installed")
        chk = subprocess.run(["node", "--check", str(PROBE_SCRIPT)], capture_output=True, text=True)
        self.assertEqual(chk.returncode, 0, chk.stderr)

    def test_passes_clean_interactive_page_and_blocks_broken_negative_control(self) -> None:
        if not shutil.which("node"):
            self.skipTest("node not installed")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ok_html = root / "ok.html"
            ok_html.write_text(
                "<!doctype html><html><head><meta name='viewport' content='width=device-width,initial-scale=1'>"
                "<style>body{margin:0;background:#111;color:#eee;font:16px sans-serif}canvas{display:block;width:100%;height:420px}</style></head>"
                "<body><main><canvas id='c' width='800' height='420'></canvas>"
                "<button data-try id='b'>Mode</button></main><script>"
                "const c=document.getElementById('c'),g=c.getContext('2d');let mx=200,my=150,mode=0,t=0;"
                "c.addEventListener('pointermove',e=>{mx=e.offsetX;my=e.offsetY});"
                "document.getElementById('b').addEventListener('click',()=>{mode=1-mode});"
                "function loop(){t+=0.05;g.fillStyle=mode?'#2a1838':'#14202b';g.fillRect(0,0,800,420);"
                "g.fillStyle='#f59e0b';g.beginPath();g.arc(mx,my,45+10*Math.sin(t),0,Math.PI*2);g.fill();requestAnimationFrame(loop);}"
                "loop();</script></body></html>",
                encoding="utf-8",
            )
            bad_html = root / "bad.html"
            bad_html.write_text(
                "<!doctype html><html><body style='margin:0'>"
                "<div style='width:2000px'>Lorem ipsum TODO</div>"
                "<img src='missing_img.png'><button>Dead</button>"
                "<script>console.error('synthetic_err');</script></body></html>",
                encoding="utf-8",
            )

            out_ok = root / "out_ok"
            p_ok = subprocess.run(
                ["node", str(PROBE_SCRIPT), str(ok_html), str(out_ok), "--strict", "--require-interactive"],
                capture_output=True,
                text=True,
                timeout=60,
            )
            if p_ok.returncode == 2 and "Playwright not found" in p_ok.stderr:
                self.skipTest("Playwright not installed in test environment")
            self.assertEqual(p_ok.returncode, 0, f"Clean page failed:\n{p_ok.stdout}\n{p_ok.stderr}")
            tel_ok = json.loads((out_ok / "telemetry.json").read_text(encoding="utf-8"))
            self.assertTrue(tel_ok["passed"])
            self.assertTrue((out_ok / "sheet.png").is_file())
            self.assertTrue((out_ok / "crop.png").is_file())
            self.assertGreater(tel_ok["actionDelta"], 1000)

            out_bad = root / "out_bad"
            p_bad = subprocess.run(
                ["node", str(PROBE_SCRIPT), str(bad_html), str(out_bad), "--strict", "--require-interactive"],
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(p_bad.returncode, 1, f"Broken page should fail with exit 1:\n{p_bad.stdout}")
            tel_bad = json.loads((out_bad / "telemetry.json").read_text(encoding="utf-8"))
            joined = "\n".join(tel_bad["blockers"])
            self.assertIn("console.error", joined)
            self.assertIn("overflow", joined)
            self.assertIn("broken images", joined)
            self.assertIn("placeholder/stub", joined)


if __name__ == "__main__":
    unittest.main()
