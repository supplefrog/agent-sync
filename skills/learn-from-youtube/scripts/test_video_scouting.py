"""Offline regression tests for scout_video.py and slice_clip.py."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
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


if __name__ == '__main__':
    unittest.main(verbosity=2)
