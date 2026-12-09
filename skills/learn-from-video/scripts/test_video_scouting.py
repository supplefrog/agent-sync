"""Offline regression tests for scout_video.py and slice_clip.py."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from PIL import Image
from scout_video import scout
from slice_clip import slice_media


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'local media tools required')
class VideoScoutingAndSlicingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.media = cls.root / 'sample.mp4'
        subprocess.run(
            ['ffmpeg', '-v', 'error', '-nostdin',
             '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=10:duration=6',
             '-f', 'lavfi', '-i', 'sine=frequency=440:duration=6',
             '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac',
             '-y', str(cls.media)],
            check=True, timeout=30,
        )
        cls.digest = hashlib.sha256(cls.media.read_bytes()).hexdigest()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_scout_generates_timestamped_sheet_without_touching_source(self):
        out = self.root / 'sheet.jpg'
        result = scout(self.media, out, count=6, cols=3, tile_width=160, source_origin=60)
        self.assertEqual(result['status'], 'scout_sheet_ready')
        self.assertEqual(result['tile_count'], 6)
        self.assertTrue(result['source_size_mtime_unchanged'])
        self.assertTrue(result['sampled_source_stamps'][0].startswith('01:'))
        with Image.open(out) as im:
            self.assertEqual(im.width, 3 * 160)
            self.assertEqual(im.height, 2 * 90)
        self.assertEqual(self.digest, hashlib.sha256(self.media.read_bytes()).hexdigest())

    def test_scout_protects_existing_output_and_rejects_playlists(self):
        existing = self.root / 'existing.jpg'
        existing.write_text('keep')
        with self.assertRaises(FileExistsError):
            scout(self.media, existing, count=2)
        self.assertEqual(existing.read_text(), 'keep')

        playlist = self.root / 'ref.m3u8'
        subprocess.run(['ffmpeg', '-v', 'error', '-i', str(self.media), '-c', 'copy',
                        '-f', 'hls', str(playlist)], check=True, timeout=30)
        with self.assertRaises(subprocess.SubprocessError):
            scout(playlist, self.root / 'ref-sheet.jpg', count=2)

    def test_slice_native_video_and_audio_only(self):
        clip = self.root / 'clip.mp4'
        res = slice_media(self.media, clip, start=1.0, duration=3.0, height=180, source_origin=120.0, fps=2.0, mono=True)
        self.assertEqual(res['status'], 'sliced_packet_ready')
        self.assertEqual(res['mode'], 'native_video')
        self.assertEqual(res['source_origin_seconds'], 121.0)
        self.assertTrue(res['audio_present'])
        self.assertEqual(res['video']['height'], 180)
        self.assertTrue(2.5 <= res['actual_duration_seconds'] <= 3.5)

        audio = self.root / 'clip.wav'
        ares = slice_media(self.media, audio, start=0.5, duration=2.0, audio_only=True)
        self.assertEqual(ares['mode'], 'audio_only')
        self.assertIsNone(ares['video'])
        self.assertTrue(ares['audio_present'])
        self.assertEqual(self.digest, hashlib.sha256(self.media.read_bytes()).hexdigest())

    def test_slice_enforces_duration_and_budget_bounds(self):
        with self.assertRaises(ValueError):
            slice_media(self.media, self.root / 'too-long.mp4', start=0, duration=601)
        with self.assertRaises(ValueError):
            slice_media(self.media, self.root / 'too-small-budget.mp4', start=0, duration=2, max_bytes=100)
        self.assertFalse((self.root / 'too-small-budget.mp4').exists())

    def test_scout_manifest_collision_leaves_no_orphan_and_handles_audio_tail(self):
        # Existing manifest must fail before creating the contact-sheet image.
        orphan_img = self.root / 'should-not-exist.jpg'
        existing_manifest = self.root / 'existing-manifest.json'
        existing_manifest.write_text('{"keep":true}', encoding='utf-8')
        proc = subprocess.run(
            [sys.executable, '-B', str(Path(__file__).with_name('scout_video.py')),
             str(self.media), '--output', str(orphan_img), '--manifest', str(existing_manifest)],
            capture_output=True, text=True, encoding='utf-8', timeout=40,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse(orphan_img.exists())
        self.assertEqual(existing_manifest.read_text(encoding='utf-8'), '{"keep":true}')

        # Audio extending past the final video frame must not fail scouting.
        tail = self.root / 'audio-tail.mkv'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=10:duration=1.2',
            '-f', 'lavfi', '-i', 'sine=duration=4.0',
            '-metadata', 'title=हिंदी — Scout',
            '-c:v', 'libx264', '-c:a', 'pcm_s16le', '-y', str(tail),
        ], check=True, timeout=30)
        out_tail = self.root / 'tail-sheet.jpg'
        res = scout(tail, out_tail, count=4, cols=2, tile_width=160)
        self.assertEqual(res['status'], 'scout_sheet_ready')
        self.assertEqual(res['tile_count'], 4)
        self.assertLessEqual(res['source_duration_seconds'], 1.3)

        # Late-starting video [5, 7] inside 7s container accepts --start 5.2 and defaults cleanly to [5, 7].
        late_vid = self.root / 'late-video.mp4'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-itsoffset', '5.0', '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=10:duration=2.0',
            '-f', 'lavfi', '-i', 'sine=duration=7.0',
            '-map', '0:v:0', '-map', '1:a:0',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-y', str(late_vid),
        ], check=True, timeout=30)
        res_default = scout(late_vid, self.root / 'late-default.jpg', count=4, cols=2, tile_width=160)
        self.assertEqual(res_default['status'], 'scout_sheet_ready')
        self.assertGreaterEqual(res_default['window_seconds'][0], 4.9)
        self.assertGreaterEqual(res_default['window_seconds'][1], 6.8)
        res_sub = scout(late_vid, self.root / 'late-sub.jpg', start=5.2, count=3, cols=3, tile_width=160)
        self.assertEqual(res_sub['status'], 'scout_sheet_ready')
        self.assertEqual(res_sub['tile_count'], 3)
        self.assertGreaterEqual(res_sub['sampled_local_seconds'][0], 5.2)

        # Delayed-video MPEG-TS extracts every tile on the container clock with 0 missing tiles.
        late_ts = self.root / 'late-video.ts'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-itsoffset', '3.0', '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=10:duration=4.0',
            '-f', 'lavfi', '-i', 'sine=duration=7.0',
            '-map', '0:v:0', '-map', '1:a:0',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac',
            '-output_ts_offset', '50', '-f', 'mpegts', '-y', str(late_ts),
        ], check=True, timeout=30)
        res_ts = scout(late_ts, self.root / 'late-ts.jpg', count=4, cols=2, tile_width=160)
        self.assertEqual(res_ts['status'], 'scout_sheet_ready')
        self.assertEqual(res_ts['tile_count'], 4)
        self.assertEqual(res_ts['missing_local_seconds'], [])

        # 1fps MPEG-TS retains held final frames near EOF (no missing tiles on --count 12).
        ts_1fps = self.root / 'one-fps.ts'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=1:duration=5.0',
            '-f', 'lavfi', '-i', 'sine=duration=5.0',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac',
            '-f', 'mpegts', '-y', str(ts_1fps),
        ], check=True, timeout=30)
        res_1fps = scout(ts_1fps, self.root / 'one-fps.jpg', count=12, cols=4, tile_width=160)
        self.assertEqual(res_1fps['status'], 'scout_sheet_ready')
        self.assertEqual(res_1fps['tile_count'], 12)
        self.assertEqual(res_1fps['missing_local_seconds'], [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
