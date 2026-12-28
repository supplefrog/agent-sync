"""Synthetic local media only. Exercise the real CLI, including Windows drawtext."""
from array import array
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "skills" / "sequence-director-cuts" / "scripts" / "edit_tools.py"


def ff(*args):
    return subprocess.check_output(["ffmpeg", "-v", "error", "-nostdin", *args], timeout=30)


def metadata(path):
    return json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams",
                                               "-show_format", "-of", "json", path], timeout=15))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class EditToolsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(dir=ROOT)
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        originals = cls.root / "source library"
        originals.mkdir()
        cls.a, cls.b = originals / "a.mp4", originals / "b.mp4"
        ff("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=20:duration=2",
           "-itsoffset", "0.125", "-f", "lavfi", "-i", "sine=frequency=500:sample_rate=48000:duration=1.875",
           "-c:v", "libx264", "-c:a", "aac", cls.a)
        ff("-f", "lavfi", "-i", "testsrc2=size=160x120:rate=20:duration=2",
           "-vf", "select='lt(n,20)+not(mod(n,2))'", "-fps_mode", "vfr", "-c:v", "libx264", cls.b)
        cls.sources = {"a": dict(sha256=sha(cls.a), clock="zero-based-cfr", fps="20/1", frames=40),
                       "b": dict(sha256=sha(cls.b), clock="source-seconds", duration=1.9)}

    def setUp(self):
        self.folder = self.root / self._testMethodName
        self.folder.mkdir()
        self.path = self.folder / "timeline.json"
        self.out = self.folder / "run" / "preview.mp4"

    def cli(self, *args, error=None, roots=""):
        env = dict(os.environ, VIDEO_PIPELINE_PROTECTED_ROOTS=roots)
        result = subprocess.run([sys.executable, "-B", TOOL, *args], capture_output=True,
                                text=True, timeout=30, env=env)
        if error is not None:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertEqual(result.stdout, "")
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def plan(self, clips):
        self.path.write_text(json.dumps(dict(version=2, sources=self.sources, clips=clips)))
        return ("preview", self.path, "--source", f"a={self.a}", "--source", f"b={self.b}", "--output", self.out)

    def v1(self, digest=None):
        self.path.write_text(json.dumps(dict(source_sha256=digest or sha(self.a), clock="zero-based-cfr",
                                             fps="20/1", frames=40, keep=[[20, 30], [0, 10]])))
        return ("preview", self.path, "--source", self.a)

    def render(self, src, intervals, spec, name="cut", error=None, mute=False):
        out = self.folder / (name + ".mp4")
        clips = [dict(source_id="x", video=interval, reuse=True) for interval in intervals]
        if mute:
            for clip in clips:
                clip["audio"] = None
        sources = dict(x=dict(sha256=sha(src), **spec))
        self.path.write_text(json.dumps(dict(version=2, sources=sources, clips=clips)))
        self.cli("preview", self.path, "--source", src, "--output", out, error=error)
        return out

    def luminance(self, path):
        return ff("-i", path, "-vf", "scale=2:2", "-pix_fmt", "gray", "-fps_mode", "passthrough",
                  "-f", "rawvideo", "-")[::4]

    def check_sync(self, path, when, tolerance=.035):
        frames = self.luminance(path)
        fps = metadata(path)["streams"][0]["avg_frame_rate"]
        num, den = map(int, fps.split("/"))
        flash = next(i for i, level in enumerate(frames) if level > 200) * den / num
        samples = array("h", ff("-i", path, "-ac", "1", "-ar", "48000", "-f", "s16le", "-"))
        beep = next(i for i, value in enumerate(samples) if abs(value) > 5000) / 48000
        self.assertAlmostEqual(flash, when, delta=.034)
        self.assertAlmostEqual(beep, when, delta=.01)
        self.assertLess(abs(flash - beep), tolerance)

    def test_vfr_hold_preserves_flash_and_sound(self):
        src = self.a.with_name("hold.mkv")
        ff("-f", "lavfi", "-i", "color=black:s=96x64:r=25:d=8,drawbox=c=white:t=fill:enable='between(t,5,5.2)'",
           "-f", "lavfi", "-i", "aevalsrc='if(between(t,5,5.2),sin(2*PI*880*t),0)':s=48000:d=8",
           "-vf", "select='eq(n,0)+gte(n,125)'", "-fps_mode", "vfr", "-c:v", "libx264", "-bf", "0",
           "-c:a", "pcm_s16le", src)
        spec = dict(clock="source-seconds", duration=8)
        self.assertEqual(self.cli("probe", src)["video"]["clock"], "vfr")
        self.check_sync(self.render(src, [[2, 7]], spec), 3)
        inside = self.render(src, [[2, 4]], spec, "inside")
        hold = self.luminance(inside)
        self.assertEqual(len(hold), 120)
        self.assertAlmostEqual(float(metadata(inside)["format"]["duration"]), 2, delta=.001)
        self.assertLess(max(hold), 10)
        self.check_sync(self.render(src, [[2, 4], [2, 7]], spec, "mixed"), 5)
        edge = self.render(src, [[4.99, 6]], spec, "edge")
        self.assertLess(self.luminance(edge)[0], 10)
        self.check_sync(edge, .01)

    def test_strip_times_round_trip_every_ntsc_picture(self):
        src = self.a.with_name("ntsc.mp4")
        ff("-f", "lavfi", "-i", "nullsrc=s=64x48:r=30000/1001:d=1,geq=lum='16+7*N':cb=128:cr=128",
           "-c:v", "libx264", "-crf", "0", src)
        result = self.cli("strip", src, "--at", ".4", "--window", ".8", "--max-frames", "30",
                          "--output", self.folder / "labels.png")
        times = result["frame_times"]
        self.assertTrue(result["all_frames"])
        self.assertEqual(len(times), 24)
        expected = self.luminance(src)[:24]
        self.assertEqual(len(set(expected)), 24)
        for name, starts in [("exact", times), ("labels", [round(t, 9) for t in times])]:
            intervals = [[t, t + 2 * 1001 / 30000] for t in starts]
            out = self.render(src, intervals, dict(clock="source-seconds", duration=1.001), name)
            frames = self.luminance(out)
            self.assertEqual(len(frames), 48)
            for index, (got, want) in enumerate(zip(frames[::2], expected)):
                self.assertAlmostEqual(got, want, delta=2, msg=f"{name} picture {index}")

    def test_mkv_tick_rounding_preserves_every_picture(self):
        src = self.a.with_name("quantized.mkv")
        ff("-f", "lavfi", "-i",
           "nullsrc=s=64x48:r=30:d=1.2,geq=lum='if(eq(N,14),235,16+5*N)':cb=128:cr=128",
           "-vf", "select='not(eq(n,32))'", "-fps_mode", "vfr", "-c:v", "libx264", "-crf", "0", src)
        probe = self.cli("probe", src)
        self.assertEqual(probe["video"]["clock"], "vfr")
        self.assertEqual(probe["video"]["time_base"], "1/1000")
        expected = self.luminance(src)[:30]
        out = self.render(src, [[0, 1]], dict(clock="source-seconds", duration=1.2))
        actual = self.luminance(out)
        self.assertEqual(len(actual), 60)
        self.assertAlmostEqual(float(metadata(out)["format"]["duration"]), 1, delta=.001)
        self.assertEqual(len(set(actual)), 30)
        self.assertEqual([i for i, y in enumerate(actual) if y > 220], [28, 29])
        self.check_picture_order(actual, expected)

    def coded_mkv(self, name, rate="30000/1001", duration=3, drop=None):
        path = self.a.with_name(name + ".mkv")
        select = ["-vf", f"select='not(eq(n,{drop}))'"] if drop is not None else []
        flash = float(32 / Fraction(rate))
        ff("-f", "lavfi", "-i", f"nullsrc=s=64x48:r={rate}:d={duration},"
           "geq=lum='if(eq(N,32),235,16+mod(53*N,160))':cb=128:cr=128",
           "-f", "lavfi", "-i", f"aevalsrc='if(between(t,{flash},{flash+.05}),sin(2*PI*880*t),0)':"
           f"s=48000:d={duration}", *select, "-fps_mode", "vfr", "-c:v", "libx264", "-crf", "0",
           "-c:a", "pcm_s16le", path)
        return path

    def check_picture_order(self, actual, expected):
        # Adjacent source codes are far apart. A higher output rate may repeat a code.
        observed = [y for i, y in enumerate(actual) if not i or abs(y - actual[i-1]) > 4]
        self.assertEqual(len(observed), len(expected))
        for i, (y, want) in enumerate(zip(observed, expected)):
            self.assertAlmostEqual(y, want, delta=2, msg=f"picture {i}")

    def test_ntsc_seconds_recovers_mkv_grid_at_nonzero_in(self):
        for rate, start, count in (("30000/1001", 30, 45), ("24000/1001", 24, 36)):
            with self.subTest(rate=rate):
                name = "coded" + str(start)
                src = self.coded_mkv(name, rate)
                self.assertEqual(self.cli("probe", src)["video"]["verified_fps"], rate)
                out = self.render(src, [[1, 2.5]], dict(clock="source-seconds", duration=3), name)
                frames = self.luminance(out)
                self.assertEqual(len(frames), count)
                self.check_picture_order(frames, self.luminance(src)[start:start+count])
                self.assertEqual([i for i, y in enumerate(frames) if y > 200], [32-start])
                self.check_sync(out, float(32 / Fraction(rate)) - 1, tolerance=.002)

    def test_ntsc_vfr_keeps_every_mkv_picture(self):
        src = self.coded_mkv("variable", drop=46)
        self.assertEqual(self.cli("probe", src)["video"]["clock"], "vfr")
        out = self.render(src, [[0, 2.5]], dict(clock="source-seconds", duration=3))
        expected = self.luminance(src)[:74]
        self.assertEqual(len(set(expected)), 74)
        frames = self.luminance(out)
        self.assertEqual(len(frames), 150)
        self.assertAlmostEqual(float(metadata(out)["format"]["duration"]), 2.5, delta=.001)
        self.check_picture_order(frames, expected)
        self.check_sync(out, 32 * 1001 / 30000, tolerance=1/60)

    def test_ntsc60_seconds_canonicalizes_quantized_rate(self):
        src = self.coded_mkv("sixty", "60000/1001")
        video = self.cli("probe", src)["video"]
        with self.subTest("verified grid"):
            self.assertEqual(video["verified_fps"], "60000/1001")
            self.assertEqual(video["clock"], "zero-based-cfr")
        for start in (0, 1):
            with self.subTest(start=start):
                out = self.render(src, [[start, 2.5]], dict(clock="source-seconds", duration=3), f"cut{start}")
                frames = self.luminance(out)
                self.assertEqual(len(frames), 150 - 60 * start)
                self.check_picture_order(frames, self.luminance(src)[60 * start:150])

    def test_ntsc60_gapped_grid_stays_vfr(self):
        src = self.coded_mkv("sixty-gap", "60000/1001", drop=46)
        video = self.cli("probe", src)["video"]
        self.assertEqual(video["clock"], "vfr")
        self.assertIsNone(video["verified_fps"])
        out = self.render(src, [[0, 2.5]], dict(clock="source-seconds", duration=3))
        frames = self.luminance(out)
        self.assertEqual(len(frames), 150)
        # Slot 149 starts after the last 60 fps output sample. Only this tail may be absent.
        expected = self.luminance(src)[:149]
        if abs(frames[-1] - expected[-1]) > 2:
            expected = expected[:-1]
        self.check_picture_order(frames, expected)
        self.check_sync(out, 32 * 1001 / 60000, tolerance=1/60)

    def check_mixed_cfr(self, rate):
        ntsc = f"{rate * 1000}/1001"
        self.a = self.coded_mkv(f"mixed{rate}", ntsc, duration=600 // rate)
        self.b = self.b.with_name(f"fixed{rate}.mp4")
        ff("-f", "lavfi", "-i", f"color=black:s=64x48:r={rate}:d=1", "-c:v", "libx264", self.b)
        self.sources = dict(a=dict(clock="zero-based-cfr", fps=ntsc, frames=600, sha256=sha(self.a)),
                            b=dict(clock="zero-based-cfr", fps=f"{rate}/1", frames=rate, sha256=sha(self.b)))
        self.cli(*self.plan([dict(source_id="a", video=[0, 580]), dict(source_id="b", video=[0, rate])]))
        frames = self.luminance(self.out)
        self.assertEqual(len(frames), 581 + rate)
        self.check_picture_order(frames[:-rate], self.luminance(self.a)[:580])

    def test_ntsc_mixed_cfr_recovers_mkv_grid(self):
        self.check_mixed_cfr(30)

    def test_ntsc60_mixed_cfr_recovers_mkv_grid(self):
        self.check_mixed_cfr(60)

    def test_ts_strip_and_muted_preview_share_file_clock(self):
        src = self.a.with_name("preroll.ts")
        ff("-itsoffset", "0.52", "-f", "lavfi", "-i",
           "nullsrc=s=96x64:r=25:d=2,geq=lum='16+4*N':cb=128:cr=128", "-f", "lavfi", "-i",
           "aevalsrc='if(between(t,1.32,1.52),sin(2*PI*880*t),0)':s=48000:d=2.52",
           "-c:v", "libx264", "-bf", "0", "-g", "25", "-crf", "0", "-c:a", "aac", "-f", "mpegts", src)
        info = metadata(src)
        first = info["streams"][0]["start_pts"] / 90000 - float(info["format"]["start_time"])
        self.assertGreater(first, .5)
        frames = self.luminance(src)
        with self.subTest("strip labels and pixels"):
            png = self.folder / "tiles.png"
            strip = self.cli("strip", src, "--at", "1.4", "--window", ".4", "--output", png)
            indices = [i for i in range(len(frames)) if 1.2 <= first + i / 25 <= 1.6]
            self.assertTrue(strip["all_frames"])
            self.assertEqual(len(strip["frame_times"]), len(indices))
            pixels = ff("-i", png, "-pix_fmt", "gray", "-f", "rawvideo", "-")
            for j, i in enumerate(indices):
                self.assertAlmostEqual(strip["frame_times"][j], first + i / 25, places=8)
                self.assertAlmostEqual(pixels[224*j + 112], frames[i], delta=2)
            width = 224 * len(indices)
            wave = pixels[-90 * width:]
            onset = min(i % width for i, value in enumerate(wave) if value > 50)
            self.assertAlmostEqual(1.2 + .4 * onset / width, first + .8, delta=.015)
        with self.subTest("muting cannot move pictures"):
            spec = dict(clock="source-seconds", duration=2.5)
            intervals = [[first + .4, first + 1.2]]
            sound = self.render(src, intervals, spec)
            muted = self.render(src, intervals, spec, "mute", mute=True)
            self.assertEqual(len(metadata(muted)["streams"]), 1)
            samples = array("h", ff("-i", sound, "-ac", "1", "-ar", "48000", "-f", "s16le", "-"))
            beep = next(i for i, value in enumerate(samples) if abs(value) > 5000) / 48000
            self.assertAlmostEqual(beep, .4, delta=.01)
            for path in (sound, muted):
                rendered = self.luminance(path)
                self.assertEqual(len(rendered), 20)
                for got, want in zip(rendered, frames[10:30]):
                    self.assertAlmostEqual(got, want, delta=2, msg=path.stem)

    def test_offset_mkv_duration_counts_content_not_origin(self):
        src = self.a.with_name("long.mkv")
        offset = self.a.with_name("offset.mkv")
        ff("-f", "lavfi", "-i", "color=s=64x48:r=25:d=12", "-f", "lavfi", "-i", "sine=d=12.4:r=48000",
           "-c:v", "libx264", "-bf", "0", "-g", "25", "-c:a", "pcm_s16le", src)
        ff("-ss", "8", "-copyts", "-i", src, "-c", "copy", offset)
        self.assertAlmostEqual(float(metadata(offset)["format"]["start_time"]), 8, delta=.01)
        with self.subTest("probe includes audio tail"):
            self.assertAlmostEqual(self.cli("probe", offset)["duration"], 4.4, delta=.01)
        with self.subTest("reject frozen extension"):
            bad = dict(clock="source-seconds", duration=12)
            self.render(offset, [[3, 12]], bad, "past-end", error="duration")
        strip = self.cli("strip", offset, "--at", "2.4", "--window", ".32", "--output", self.folder / "offset.png")
        self.assertEqual(strip["frame_times"], [i / 25 for i in range(56, 65)])
        good = self.render(offset, [[3, 4]], dict(clock="source-seconds", duration=4.4))
        self.assertEqual(len(self.luminance(good)), 25)

    def test_seconds_duration_bound(self):
        spec = dict(clock="source-seconds", duration=100)
        out = self.render(self.a, [[1, 60]], spec, error="duration")
        self.assertFalse(out.exists())
        self.render(self.a, [[1, 2]], spec | dict(duration=2.01), "rounded")

    def test_square_pixel_and_rotated_display_geometry(self):
        wide = self.a.with_name("wide.mp4")
        rotated = self.a.with_name("rotated.mp4")
        ff("-f", "lavfi", "-i", "color=white:s=1440x1080:r=10:d=0.3,setsar=4/3", "-c:v", "libx264", wide)
        ff("-display_rotation", "90", "-i", wide, "-c", "copy", rotated)
        for src, aspect in [(wide, "16:9"), (rotated, "9:16")]:
            preview = self.render(src, [[0, .3]], dict(clock="source-seconds", duration=.3), src.stem)
            proxy = self.folder / (src.stem + "-proxy.mp4")
            self.cli("proxy", src, "--output", proxy)
            for out in (preview, proxy):
                stream = metadata(out)["streams"][0]
                self.assertEqual(stream["sample_aspect_ratio"], "1:1")
                self.assertEqual(stream["display_aspect_ratio"], aspect)
                self.assertFalse(any(side.get("rotation", 0) for side in stream.get("side_data_list", [])))
                self.assertGreater(min(self.luminance(out)), 250)

    def test_audio_preroll_on_both_clocks(self):
        src = self.a.with_name("negative.mkv")
        ff("-f", "lavfi", "-i", "color=black:s=96x64:r=25:d=3,drawbox=c=white:t=fill:enable='between(t,1,1.2)'",
           "-itsoffset", "-0.32", "-f", "lavfi", "-i",
           "aevalsrc='if(between(t,1.32,1.52),sin(2*PI*880*t),0)':s=48000:d=3.32",
           "-c:v", "libx264", "-bf", "0", "-c:a", "pcm_s16le", "-avoid_negative_ts", "disabled", src)
        self.assertAlmostEqual(self.cli("probe", src)["audio"]["av_start_offset"], -.32)
        cfr = dict(clock="zero-based-cfr", fps="25/1", frames=75)
        self.check_sync(self.render(src, [[10, 60]], cfr), .60)
        seconds = dict(clock="source-seconds", duration=3.32)
        self.check_sync(self.render(src, [[.4, 2.4]], seconds, "seconds"), .92)

    def test_probe_full_packet_grid_offset_and_size(self):
        result = self.cli("probe", self.a)
        self.assertEqual(result["sha256"], sha(self.a))
        self.assertEqual(result["size_mib"], self.a.stat().st_size / 2**20)
        self.assertFalse(result["exceeds_512_mib"])
        self.assertEqual(result["video"]["clock"], "zero-based-cfr")
        self.assertEqual(result["video"]["verified_fps"], "20/1")
        self.assertEqual(result["video"]["frame_count"], 40)
        self.assertAlmostEqual(result["audio"]["av_start_offset"], .125, delta=.025)
        variable = self.cli("probe", self.b)
        self.assertEqual(variable["video"]["clock"], "vfr")
        self.assertIsNone(variable["video"]["verified_fps"])
        self.assertFalse(variable["audio"]["present"])
        shifted = self.folder / "offset.mp4"
        ff("-i", self.a, "-c", "copy", "-output_ts_offset", "0.4", shifted)
        self.assertEqual(self.cli("probe", shifted)["video"]["clock"], "offset-cfr")

    def test_proxy_preserves_source_timing_and_metadata(self):
        original = sha(self.a)
        result = self.cli("proxy", self.a, "--short-side", "121", "--output", self.out)
        self.assertEqual(result["source_sha256"], original)
        self.assertEqual(sha(self.a), original)
        self.assertEqual(result["proxy_sha256"], sha(self.out))
        self.assertTrue(result["decode_ok"])
        self.assertAlmostEqual(result["duration"], 2, delta=.05)
        self.assertAlmostEqual(result["duration_delta_sec"], 0, delta=.05)
        proxy = metadata(self.out)
        self.assertEqual(proxy["format"]["tags"]["comment"], "viewing-proxy-not-source")
        self.assertEqual(proxy["streams"][0]["height"], 120)
        self.assertEqual(proxy["streams"][0]["width"] % 2, 0)
        self.assertEqual(proxy["streams"][0]["codec_name"], "h264")
        self.assertEqual(proxy["streams"][1]["codec_name"], "aac")
        self.assertLessEqual(proxy["streams"][0]["height"], 720)
        self.cli("proxy", self.a, "--max-mib", ".001", "--output", self.folder / "too small.mp4",
                 error="insufficient")

    def test_vfr_proxy_preserves_actual_pts_and_strip_includes_last_picture(self):
        result = self.cli("proxy", self.b, "--output", self.out)
        self.assertAlmostEqual(result["duration_delta_sec"], 0, delta=.05)
        def pts(src):
            return subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0",
                                            "-show_entries", "frame=pts_time", "-of", "csv=p=0", src])
        self.assertEqual(pts(self.b), pts(self.out))
        self.assertEqual(metadata(self.out)["streams"][0]["width"], 160)
        strip = self.cli("strip", self.b, "--at", "1.9", "--window", ".2", "--output", self.folder / "tail.png")
        self.assertEqual(strip["frame_times"], [1.8, 1.9])

    def test_waveform_respects_delayed_audio_start(self):
        png = self.folder / "wave.png"
        self.cli("strip", self.a, "--at", ".2", "--window", ".4", "--output", png)
        wave = ff("-i", png, "-vf", "crop=2016:90:0:126", "-f", "rawvideo", "-pix_fmt", "gray", "-")
        visible = [i % 2016 for i, level in enumerate(wave) if level > 50]
        self.assertAlmostEqual(min(visible) / 2016 * .4, .125, delta=.01)
        self.assertGreater(max(visible), 1900)

    def test_strip_png_and_exact_pts_with_and_without_audio(self):
        for src, at, limit, expected in [(self.a, 1.01, 5, [.85, .95, 1.05, 1.1, 1.2]),
                                          (self.b, 1.2, 12, [1, 1.1, 1.2, 1.3, 1.4])]:
            png = self.folder / f"{src.stem}.png"
            result = self.cli("strip", src, "--at", str(at), "--window", ".4", "--max-frames", str(limit),
                              "--output", png)
            self.assertEqual(result["source_sha256"], sha(src))
            self.assertEqual(result["frame_times"], expected)
            self.assertEqual(result["all_frames"], src == self.b)
            self.assertEqual(result["has_audio"], src == self.a)
            data = png.read_bytes()
            self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertGreater(len(data), 1000)
            self.assertEqual(struct.unpack(">II", data[16:24]), (224 * 5, 216 if src == self.a else 168))
            ff("-xerror", "-i", png, "-f", "null", "-")

    def test_multicam_reuse_j_l_mute_and_map(self):
        command = self.plan([
            dict(source_id="a", video=[20, 30], reuse=True, audio=[20, 32]),
            dict(source_id="b", video=[.1, .6], audio=None),
            dict(source_id="a", video=[10, 34], audio=[8, 34], fade_ms=30),
            dict(source_id="b", video=[1, 1.5], audio_source_id="a", audio=[10, 16], audio_offset=.1),
        ])
        mapping = self.folder / "map.json"
        result = self.cli(*command, "--map-output", mapping)
        self.assertEqual(json.loads(mapping.read_text()), result)
        self.assertTrue(result["decode_ok"])
        self.assertTrue(result["has_audio"])
        self.assertEqual(result["output_sha256"], sha(self.out))
        self.assertEqual(result["joins"], [.5, 1, 2.2])
        self.assertAlmostEqual(result["duration"], 2.7, delta=.1)
        self.assertEqual(result["expected_duration"], 2.7)
        self.assertEqual([c["output_audio"] for c in result["clips"]], [[0, .6], None, [.9, 2.2], [2.3, 2.6]])
        self.assertTrue(result["clips"][0]["reuse"])
        streams = metadata(self.out)["streams"]
        self.assertEqual(streams[0]["sample_aspect_ratio"], "1:1")
        self.assertEqual(streams[1]["sample_rate"], "48000")
        self.assertEqual(streams[1]["channels"], 2)
        samples = array("h", ff("-i", self.out, "-ac", "1", "-ar", "8000", "-f", "s16le", "-"))
        for t in (.54, .95, 2.4):
            self.assertGreater(max(samples[int(t * 8000):int(t * 8000) + 150]), 500)
        for t in (.7, 2.23, 2.65):
            self.assertLess(max(samples[int(t * 8000):int(t * 8000) + 150]), 100)
        self.assertEqual(sha(self.a), self.sources["a"]["sha256"])
        self.assertEqual(sha(self.b), self.sources["b"]["sha256"])

    def test_one_frame_cuts_keep_the_output_grid(self):
        command = self.plan([dict(source_id="a", video=[i, i+1], audio=None) for i in range(20)])
        result = self.cli(*command)
        self.assertAlmostEqual(result["duration"], 1, delta=.01)
        self.assertEqual(result["joins"], [i / 20 for i in range(1, 20)])

    def test_declared_grid_must_match_media(self):
        self.sources = self.sources | {"a": self.sources["a"] | dict(fps="24/1")}
        self.cli(*self.plan([dict(source_id="a", video=[0, 20])]), error="CFR declaration")
        self.assertFalse(self.out.exists())

    def test_video_only_preview(self):
        command = self.plan([dict(source_id="a", video=[0, 5], audio=None), dict(source_id="b", video=[1, 1.5])])
        result = self.cli(*command, "--preserve-resolution")
        self.assertFalse(result["has_audio"])
        self.assertEqual(len(metadata(self.out)["streams"]), 1)
        self.assertAlmostEqual(result["duration"], .75, delta=.1)

    def test_v1_preview_and_mismatch(self):
        self.cli(*self.v1("f" * 64), "--output", self.out, error="sha256 mismatch")
        self.assertFalse(self.out.parent.exists())
        result = self.cli(*self.v1(), "--output", self.out)
        self.assertTrue(result["decode_ok"])
        self.assertEqual(result["joins"], [.5])
        self.assertEqual(result["clips"][0]["source_video"], [1, 1.5])
        self.assertAlmostEqual(result["duration"], 1, delta=.1)
        self.assertEqual(result["expected_duration"], 1)

    def test_paths_fail_closed_before_mkdir(self):
        cmd = self.v1()
        existing = self.folder / "exists.mp4"
        existing.write_bytes(b"keep")
        forbidden = self.folder / "Footage #1"
        roots = self.folder / "roots.txt"
        roots.write_text(f"   # {self.folder}\n\n   {forbidden}  \n")
        for target, error in ((existing, "new absolute"), (self.a, "new absolute"),
                              (self.a.parent / "new" / "test.mp4", "source or protected"),
                              ("relative.mp4", "new absolute"), (r"\\localhost\share\new.mp4", "new absolute")):
            self.cli(*cmd, "--output", target, error=error)
        self.cli(*cmd, "--output", self.out, "--map-output", forbidden / "map.json",
                 "--protected-roots", roots, error="source or protected")
        self.cli(*cmd, "--output", self.out, roots=os.pathsep.join(map(str, [forbidden, self.out.parent])),
                 error="source or protected")
        self.assertEqual(existing.read_bytes(), b"keep")
        self.assertEqual(sha(self.a), self.sources["a"]["sha256"])
        for path in (forbidden, self.out.parent, self.a.parent / "new"):
            self.assertFalse(path.exists())
        self.cli(*cmd, "--output", self.folder / "Footage" / "ok.mp4", "--protected-roots", roots)

    def test_linked_output_parent(self):
        link = self.folder / "link"
        destination = self.folder / "destination"
        destination.mkdir()
        if os.name == "nt":
            subprocess.check_output(["cmd", "/c", "mklink", "/J", link, destination])
        else:
            link.symlink_to(destination, target_is_directory=True)
        self.cli(*self.v1(), "--output", link / "new.mp4", error="linked output")
        self.assertFalse((destination / "new.mp4").exists())
