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


class TimelineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=SKILL.parents[1])
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "timeline.json"
        self.prior = self.path.with_name("prior.json")
        self.cfr = dict(sha256="A" * 64, clock="zero-based-cfr", fps="25/1", frames=100)
        self.vfr = dict(sha256="b" * 64, clock="source-seconds", duration=3.5)
        self.sources = dict(cam=self.cfr, alt=self.vfr)
        self.first = dict(source_id="cam", video=[0, 25])
        self.second = dict(source_id="alt", video=[1.2, 2.5])

    def save(self, clips, path=None, **changes):
        data = dict(version=2, sources=self.sources, clips=clips) | changes
        (path or self.path).write_text(json.dumps(data), encoding="utf-8")

    def reject(self, clips, **changes):
        self.save(clips, **changes)
        with self.assertRaises(ValueError):
            check_cuts.load_plan(self.path)

    def test_documented_v2_example_and_cli(self):
        doc = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        self.path.write_text(doc.split("```json\n")[2].split("```")[0], encoding="utf-8")
        cli = subprocess.run([sys.executable, "-B", "scripts/check_cuts.py", self.path], cwd=SKILL,
                             text=True, capture_output=True, timeout=10)
        self.assertEqual(cli.returncode, 0, cli.stderr)
        result = json.loads(cli.stdout)
        self.assertEqual(result["version"], 2)
        self.assertGreaterEqual(result["clip_count"], 2)
        self.assertEqual(len(result["joins_seconds"]), result["clip_count"] - 1)

    def test_original_units_normalization_and_exact_joins(self):
        self.save([self.first, self.second | dict(audio=[1, 3], precision="verified", beat="Answer"),
                   dict(source_id="cam", video=[50, 80], audio=None, reason="Reaction")], title="Title", notes="")
        result = check_cuts.report(self.path, None)
        self.assertEqual(result["clip_count"], 3)
        self.assertEqual(result["total_seconds"], 3.5)
        self.assertEqual(result["joins_seconds"], [1, 2.3])
        a, b, c = result["clips"]
        self.assertEqual(a["video"], [0, 25])
        self.assertEqual(a["video_seconds"], [0, 1])
        self.assertEqual(a["audio_seconds"], [0, 1])
        self.assertEqual(a["output_audio_seconds"], [0, 1])
        self.assertEqual((a["fade_ms"], a["precision"], a["reuse"]), (15, "estimated", False))
        self.assertEqual(b["output_audio_seconds"], [.8, 2.8])
        self.assertEqual(b["output_video_seconds"], [1, 2.3])
        self.assertEqual(c["output_video_seconds"], [2.3, 3.5])
        self.assertIsNone(c["audio_seconds"])
        self.assertIsNone(c["output_audio_seconds"])

    def test_audio_source_clock_placement_and_tolerance(self):
        overlay = self.second | dict(audio_source_id="cam", audio=[25, 50], audio_offset=-.3, fade_ms=0)
        self.save([self.first, overlay])
        clip = check_cuts.load_plan(self.path)["clips"][1]
        self.assertEqual(clip["audio_seconds"], [1, 2])
        self.assertEqual(clip["output_audio_seconds"], [.7, 1.7])
        self.reject([overlay])
        self.reject([self.second | dict(audio=[1.199998, 2])])
        self.save([self.second | dict(audio=[1.199999, 2])])
        self.assertEqual(check_cuts.load_plan(self.path)["clips"][0]["output_audio_seconds"][0], 0)
        for changes in (dict(audio_source_id="cam"), dict(audio_source_id="missing", audio=[1, 2]),
                        dict(audio_source_id="cam", audio=[1.1, 2]), dict(audio_source_id="cam", audio=None),
                        dict(audio_source_id="cam", audio=[1, 101]), dict(audio_offset=True), dict(audio_offset=1),
                        dict(audio=[1, float("inf")]), dict(audio=[1, 3.6]), dict(audio=[1, 1])):
            self.reject([self.first, self.second | changes])

    def test_closed_schema_and_duplicate_nested_key(self):
        self.reject(None)
        for changes in (dict(version=2.0), dict(version=True), dict(version="2"), dict(sources={}),
                        dict(sources=[]), dict(title=2), dict(notes=False), dict(comment="unknown")):
            self.reject([], **changes)
        for changes in (dict(fps="25"), dict(fps="0/1"), dict(frames=True), dict(frames=0),
                        dict(duration=1), dict(sha256="g" * 64), dict(clock="cfr"), dict(extra=1)):
            self.reject([], sources={"cam": self.cfr | changes})
        for changes in (dict(duration=True), dict(duration=float("nan")), dict(duration=-1),
                        dict(duration=float("inf")), dict(frames=2), dict(fps="1/1")):
            self.reject([], sources={"alt": self.vfr | changes})
        for src in (None, {}, dict(sha256="a" * 64), dict(clock="source-seconds", duration=1)):
            self.reject([], sources={"cam": src})
        self.save([self.first])
        self.path.write_text(self.path.read_text().replace('"video":', '"video": [0, 20], "video":'))
        with self.assertRaisesRegex(ValueError, "duplicate JSON field"):
            check_cuts.load_plan(self.path)

    def test_bad_intervals_and_clip_metadata(self):
        for clip in (None, {}, dict(source_id="cam"), dict(video=[0, 1])):
            self.reject([clip])
        for pair in ([True, 2], [0, 1.0], [1, 1], [-1, 3], [1, 101], [1], [0, 1, 2], "bad"):
            self.reject([self.first | dict(video=pair)])
        for pair in ([0, float("nan")], [0, float("inf")], [0, 3.6], [False, 1], [1, 0]):
            self.reject([self.second | dict(video=pair)])
        for change in (dict(reuse=1), dict(source_id="other"), dict(precision="exact"), dict(beat="  "),
                       dict(reason=1), dict(note="unknown"), dict(fade_ms=True), dict(fade_ms=-.1),
                       dict(fade_ms=501), dict(fade_ms=float("nan")), dict(audio_offset=float("inf"))):
            self.reject([self.first | change])

    def test_reuse_and_per_source_coverage(self):
        tease = self.first | dict(video=[10, 15])
        self.reject([tease, self.second, self.first])
        self.reject([self.first, self.first])
        self.save([tease | dict(reuse=True), self.second, self.first, self.first | dict(reuse=True)])
        self.save([self.first | dict(video=[5, 30]), self.second | dict(video=[.5, 1.5])], self.prior)
        diff = check_cuts.report(self.path, self.prior)["comparison"]
        self.assertFalse(diff["same_ordered_clips"])
        self.assertEqual(diff["sources"]["cam"], dict(added=[[0, 5]], removed=[[25, 30]]))
        self.assertEqual(diff["sources"]["alt"], dict(added=[[1.5, 2.5]], removed=[[.5, 1.2]]))
        self.assertTrue(check_cuts.report(self.path, self.path)["comparison"]["same_ordered_clips"])

    def test_order_hash_and_missing_source(self):
        self.save([self.first, self.second])
        self.save([self.second, self.first], self.prior)
        diff = check_cuts.report(self.path, self.prior)["comparison"]
        self.assertFalse(diff["same_ordered_clips"])
        self.assertEqual(diff["sources"]["cam"], dict(added=[], removed=[]))
        self.save([], self.prior, sources=dict(cam=self.cfr))
        self.assertEqual(check_cuts.report(self.path, self.prior)["comparison"]["sources"]["alt"]["added"],
                         [[1.2, 2.5]])
        for change in (dict(sha256="f" * 64), dict(fps="24/1")):
            self.save([], self.prior, sources=dict(cam=self.cfr | change))
            with self.assertRaisesRegex(ValueError, "baseline"):
                check_cuts.report(self.path, self.prior)
