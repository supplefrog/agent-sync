"""Pure text fixtures. No media or editor installation required."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SKILL = Path(__file__).resolve().parents[1] / "skills" / "sequence-director-cuts"
sys.path.insert(0, str(SKILL / "scripts"))
import check_cuts


class CutTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.plan = Path(temp.name) / "candidate.json"
        self.prior = Path(temp.name) / "prior.json"
        doc = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        self.example = json.loads(doc.split("```json\n")[1].split("```")[0])
        self.save(self.plan)

    def save(self, path, **changes):
        path.write_text(json.dumps(self.example | changes), encoding="utf-8")

    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-B", "scripts/check_cuts.py", self.plan, *args],
                              cwd=SKILL, text=True, capture_output=True, timeout=10)

    def test_documented_cli_keeps_playback_order_and_exact_ntsc_math(self):
        result = self.run_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            "keep": [[90, 120], [0, 30]], "kept_frames": 60, "kept_seconds": "2.002",
            "source_seconds": [["3.003", "4.004"], ["0.000", "1.001"]],
        })

    def test_compare_order_separately_from_coverage(self):
        self.save(self.prior, keep=[[0, 30], [90, 120]])
        result = self.run_cli("--baseline", self.prior)
        self.assertEqual(result.returncode, 0, result.stderr)
        diff = json.loads(result.stdout)["comparison"]
        self.assertFalse(diff["same_ordered_cuts"])
        self.assertEqual(diff["added"], [])
        self.assertEqual(diff["removed"], [])
        self.assertTrue(check_cuts.report(self.plan, self.plan)["comparison"]["same_ordered_cuts"])

    def test_split_crossing_and_adjacent_ranges(self):
        self.save(self.plan, keep=[[10, 16], [0, 3], [3, 7]])
        self.save(self.prior, keep=[[15, 17], [1, 12]])
        diff = check_cuts.report(self.plan, self.prior)["comparison"]
        self.assertEqual(diff["added"], [[0, 1], [12, 15]])
        self.assertEqual(diff["removed"], [[7, 10], [16, 17]])

    def test_empty_and_one_frame(self):
        self.save(self.plan, keep=[])
        self.save(self.prior, keep=[[119, 120]])
        result = check_cuts.report(self.plan, self.prior)
        self.assertEqual(result["kept_frames"], 0)
        self.assertEqual(result["comparison"]["removed"], [[119, 120]])

    def test_bad_bounds_types_and_non_neighbor_overlap(self):
        for keep in ([[90, 120], [0, 3], [88, 91]], [[5, 7], [5, 7]], [[-1, 1]],
                     [[2, 2]], [[5, 2]], [[119, 121]], [[False, 1]], [[1, 2.0]],
                     [[0]], [0, 1], "0:1"):
            with self.subTest(keep=keep), self.assertRaises(ValueError):
                self.save(self.plan, keep=keep)
                check_cuts.load_plan(self.plan)

    def test_unsupported_clocks_and_ambiguous_schema(self):
        for change in (dict(clock="vfr"), dict(clock="offset"), dict(fps="29.97"),
                       dict(fps="30/0"), dict(frames=True), dict(source_sha256="unknown"),
                       dict(offset=2)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.save(self.plan, **change)
                check_cuts.load_plan(self.plan)
        self.plan.write_text('{"keep":[],' + json.dumps(self.example)[1:], encoding="utf-8")
        result = self.run_cli()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("duplicate JSON field", result.stderr)

    def test_baseline_must_be_valid_and_match(self):
        for change in (dict(source_sha256="a" * 64), dict(frames=121),
                       dict(fps="30/1"), dict(keep=[[0, 2], [1, 3]])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.save(self.prior, **change)
                check_cuts.report(self.plan, self.prior)
