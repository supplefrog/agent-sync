"""Offline checks for bounded caption retrieval and timestamped media inspection."""

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from clean_vtt import caption_intervals, compact_lines, expand_context_windows, find_cues
from frame_sheet import make_sheet, stamp


class CaptionSearchTests(unittest.TestCase):
    def test_compact_keeps_words_speaker_changes_gaps_and_time_anchors(self):
        cues = [
            dict(seconds=t, timestamp=stamp(t), text=f'{i}', speaker=s)
            for i, (t, s) in enumerate([(0, 'A'), (7, 'A'), (15, 'A'), (23, 'A'), (30, 'A'),
                                         (31, 'B'), (45, 'B')])
        ]
        self.assertEqual(list(compact_lines(cues)), [
            '[00:00:00.000] 0 1 2 3', '[00:00:30.000] 4', '[00:00:31.000] 5', '[00:00:45.000] 6'])
        self.assertEqual(list(compact_lines([])), [])

    def test_literal_casefold_across_cues_and_distributed_limit(self):
        cues = [{'text': s} for s in ('Straße at', 'a.b', 'AXb', 'a.b', 'A.B', 'A.B')]
        self.assertEqual(find_cues(cues, ['STRASSE  AT a.b'], 2), ([cues[0]], 1))
        self.assertEqual(find_cues(cues, ['a.b'], 2), ([cues[1], cues[-1]], 4))
        self.assertEqual(find_cues(cues, ['a.b', 'straße'], 1), ([cues[0]], 5))
        self.assertEqual(find_cues(cues, ['missing'], 5), ([], 0))
        for terms, limit in [([' '], 2), (['a'], 0)]:
            with self.assertRaises(ValueError):
                find_cues(cues, terms, limit)

    def test_query_caps_after_window_and_preserves_json_clock(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'example.vtt'
            path.write_text('WEBVTT\n\n00:01.000 --> 00:03.000\nAgain\n\n'
                            '00:05.750 --> 00:06.000\nAgain\n', encoding='utf-8')
            proc = subprocess.run([
                sys.executable, str(Path(__file__).with_name('clean_vtt.py')), str(path),
                '--find', 'again', '--start', '4', '--source-origin', '3600', '--format', 'json',
            ], check=True, capture_output=True, text=True)
            self.assertEqual([r['seconds'] for r in json.loads(proc.stdout)], [3605.75])
            self.assertIn('1 of 1', proc.stderr)

    def test_compact_marks_long_silent_gaps_and_duration_tails(self):
        cues = [
            dict(seconds=45.0, timestamp='00:00:45', text='Start'),
            dict(seconds=50.0, timestamp='00:00:50', text='continues'),
            dict(seconds=110.0, timestamp='00:01:50', text='After silent demo'),
        ]
        lines = list(compact_lines(cues, duration=180.0))
        self.assertEqual(lines, [
            '[gap 00:00:00–00:00:45 (45s no captions)]',
            '[00:00:45] Start continues',
            '[gap 00:00:50–00:01:50 (60s no captions)]',
            '[00:01:50] After silent demo',
            '[gap 00:01:50–00:03:00 (70s no captions)]',
        ])

    def test_compact_uses_cue_ends_and_clips_gaps_to_selected_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1. Two continuous 30s cues [0..30] and [30..60] must emit ZERO false gaps.
            cont = Path(tmp) / 'continuous.vtt'
            cont.write_text(
                'WEBVTT\n\n'
                '00:00:00.000 --> 00:00:30.000\nFirst long cue.\n\n'
                '00:00:30.000 --> 00:01:00.000\nSecond long cue.\n',
                encoding='utf-8',
            )
            proc = subprocess.run([
                sys.executable, str(Path(__file__).with_name('clean_vtt.py')), str(cont),
                '--format', 'compact', '--duration', '60',
            ], check=True, capture_output=True, text=True, encoding='utf-8')
            self.assertNotIn('[gap ', proc.stdout)

            # 2. Chapter slice --start 1800 --end 2160 --duration 3600 on continuous chapter emits ZERO outside gaps.
            chap = Path(tmp) / 'chapter.vtt'
            blocks = ['WEBVTT\n']
            for t in range(1800, 2160, 15):
                s = f'{t // 3600:02d}:{(t % 3600) // 60:02d}:{t % 60:02d}.000'
                e_t = t + 14
                e = f'{e_t // 3600:02d}:{(e_t % 3600) // 60:02d}:{e_t % 60:02d}.000'
                blocks.append(f'{s} --> {e}\nLine at {t}\n')
            chap.write_text('\n'.join(blocks), encoding='utf-8')
            cproc = subprocess.run([
                sys.executable, str(Path(__file__).with_name('clean_vtt.py')), str(chap),
                '--start', '1800', '--end', '2160', '--format', 'compact', '--duration', '3600',
            ], check=True, capture_output=True, text=True, encoding='utf-8')
            self.assertNotIn('[gap ', cproc.stdout)

            # 3. Empty chapter slice [600..900] reports gap strictly inside [00:10:00–00:15:00].
            eproc = subprocess.run([
                sys.executable, str(Path(__file__).with_name('clean_vtt.py')), str(chap),
                '--start', '600', '--end', '900', '--format', 'compact', '--duration', '3600',
            ], check=True, capture_output=True, text=True, encoding='utf-8')
            self.assertEqual(eproc.stdout.strip(), '[gap 00:10:00–00:15:00 (300s no captions)]')

            # 4. --source-origin shifts window bounds cleanly without fabricating a leading gap.
            oproc = subprocess.run([
                sys.executable, str(Path(__file__).with_name('clean_vtt.py')), str(cont),
                '--format', 'compact', '--source-origin', '3600', '--duration', '60',
            ], check=True, capture_output=True, text=True, encoding='utf-8')
            self.assertNotIn('[gap ', oproc.stdout)
            self.assertIn('[01:00:00]', oproc.stdout)

            # 5. Long overlapping cue across speaker/group flush must NOT fabricate trailing silence.
            overlap = Path(tmp) / 'overlap.vtt'
            overlap.write_text(
                'WEBVTT\n\n'
                '00:00:00.000 --> 00:01:30.000\n<v A>Long continuous speech.</v>\n\n'
                '00:00:10.000 --> 00:00:12.000\n<v B>Short interjection.</v>\n\n'
                '00:00:50.000 --> 00:00:55.000\n<v B>Second interjection.</v>\n',
                encoding='utf-8',
            )
            ovproc = subprocess.run([
                sys.executable, str(Path(__file__).with_name('clean_vtt.py')), str(overlap),
                '--format', 'compact', '--duration', '90',
            ], check=True, capture_output=True, text=True, encoding='utf-8')
            self.assertNotIn('[gap ', ovproc.stdout)

            # 6. --end 120 --duration 60 clamps parsed cues at 60s, and --duration nan exits via parser.error.
            past = Path(tmp) / 'past.vtt'
            past.write_text(
                'WEBVTT\n\n00:00:00.000 --> 00:01:00.000\nIn bounds.\n\n00:01:30.000 --> 00:01:35.000\nOut of bounds.\n',
                encoding='utf-8',
            )
            pproc = subprocess.run([
                sys.executable, str(Path(__file__).with_name('clean_vtt.py')), str(past),
                '--end', '120', '--duration', '60', '--format', 'compact',
            ], check=True, capture_output=True, text=True, encoding='utf-8')
            self.assertNotIn('Out of bounds', pproc.stdout)
            self.assertNotIn('[gap ', pproc.stdout)

            nan_proc = subprocess.run([
                sys.executable, str(Path(__file__).with_name('clean_vtt.py')), str(past),
                '--format', 'compact', '--duration', 'nan',
            ], capture_output=True, text=True, encoding='utf-8')
            self.assertEqual(nan_proc.returncode, 2)
            self.assertNotIn('Traceback', nan_proc.stderr)

    def test_find_with_context_and_caption_intervals(self):
        with tempfile.TemporaryDirectory() as tmp:
            vtt = Path(tmp) / 'lecture.vtt'
            vtt.write_text(
                'WEBVTT\n\n'
                '00:00:05.000 --> 00:00:08.000\nIntro line\n\n'
                '00:00:20.000 --> 00:00:25.000\nKey pressure drop here\n\n'
                '00:00:35.000 --> 00:00:38.000\nFollowup detail\n\n'
                '00:02:00.000 --> 00:02:04.000\nFar away topic\n',
                encoding='utf-8',
            )
            proc = subprocess.run([
                sys.executable, str(Path(__file__).with_name('clean_vtt.py')), str(vtt),
                '--find', 'pressure drop', '--context', '16', '--format', 'compact',
            ], check=True, capture_output=True, text=True, encoding='utf-8')
            self.assertIn('Intro line', proc.stdout)
            self.assertIn('Key pressure drop here', proc.stdout)
            self.assertIn('Followup detail', proc.stdout)
            self.assertNotIn('Far away topic', proc.stdout)

            bad = subprocess.run([
                sys.executable, str(Path(__file__).with_name('clean_vtt.py')), str(vtt),
                '--context', '10',
            ], capture_output=True, text=True, encoding='utf-8')
            self.assertNotEqual(bad.returncode, 0)

            spans = caption_intervals(vtt, source_origin=10.0)
            self.assertEqual(spans, [(15.0, 18.0), (30.0, 35.0), (45.0, 48.0), (130.0, 134.0)])

            j3 = Path(tmp) / 'caps.json3'
            j3.write_text(json.dumps({
                'events': [
                    {'tStartMs': 1000, 'dDurationMs': 2000, 'segs': [{'utf8': 'Hello'}]},
                    {'tStartMs': 2500, 'dDurationMs': 2000, 'segs': [{'utf8': 'world'}]},
                    {'tStartMs': 20000, 'dDurationMs': 0, 'segs': [{'utf8': 'instant'}]},
                ],
            }), encoding='utf-8')
            self.assertEqual(caption_intervals(j3), [(1.0, 4.5), (20.0, 20.5)])
            self.assertEqual(len(expand_context_windows(
                [{'seconds': 10}, {'seconds': 20}, {'seconds': 90}],
                [{'seconds': 20}],
                15.0,
            )), 1)


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'local media tools required')
class SheetTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.output = self.root / 'sheet.png'

    def video(self, *args):
        source = self.root / 'fixture.mp4'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin', '-f', 'lavfi', '-i',
            'color=black:size=320x180:rate=20:duration=3', '-c:v', 'libx264',
            '-fps_mode', 'passthrough', *args, str(source),
        ], check=True, timeout=25)
        return source

    def test_flash_and_return_are_visible_in_cropped_preview(self):
        source = self.video('-vf', "drawbox=x=160:y=50:w=70:h=45:c=white:t=fill:enable='eq(n,31)'")
        digest = hashlib.sha256(source.read_bytes()).digest()
        times, count, size = make_sheet(source, self.output, crop=(160, 50, 70, 45),
                                        size=140, tiles=3)
        self.assertEqual(times, [0, 1.55, 2.95])
        self.assertEqual(count, 60)
        with Image.open(self.output) as sheet:
            self.assertEqual(size, sheet.size)
            self.assertGreater(sheet.getpixel((210, 45))[0], 225)
        self.assertEqual(hashlib.sha256(source.read_bytes()).digest(), digest)

    def test_native_frames_preserve_irregular_pts_and_clip_origin(self):
        source = self.video('-vf', "select='not(eq(n,22))'")
        times, count, _ = make_sheet(source, self.output, start=1, end=1.2, source_origin=3600,
                                     every_frame=True)
        self.assertEqual(count, 3)
        self.assertEqual(times, [3601, 3601.05, 3601.15])
        self.assertEqual(stamp(times[1]), '01:00:01.050')

    def test_paired_regions_keep_same_frame_even_with_odd_sizes(self):
        source = self.video('-vf', "drawbox=x=0:y=0:w=80:h=40:c=white:t=fill:enable='eq(n,2)',"
                            "drawbox=x=240:y=140:w=80:h=40:c=white:t=fill:enable='eq(n,3)'")
        times, _, _ = make_sheet(source, self.output, start=0.1, end=0.2, every_frame=True,
                                 crop=(0, 0, 69, 31), pair=(240, 140, 65, 27), size=140)
        self.assertEqual(times, [0.1, 0.15])
        with Image.open(self.output) as sheet:
            self.assertEqual(sheet.size, (140, 102))
            for y, expected in [(12, [True, False]), (63, [False, True])]:
                self.assertEqual([sheet.getpixel((x, y))[0] > 128 for x in (25, 100)], expected)

    def test_nonzero_transport_clock(self):
        source = self.video('-f', 'mpegts', '-output_ts_offset', '52')
        times, _, _ = make_sheet(source, self.output, start=2.1, end=2.3, every_frame=True)
        self.assertEqual(times, [2.1, 2.15, 2.2, 2.25])

    def test_rotated_crop_uses_display_coordinates(self):
        source = self.video()
        # FFmpeg silently clamps an out-of-bounds origin unless checked against rotated dimensions.
        probe = {'streams': [dict(codec_type='video', duration=3, width=320, height=180,
                                  side_data_list=[dict(rotation=-90)])]}
        with patch('scout_video.probe_media', return_value=probe):
            with self.assertRaisesRegex(ValueError, 'Crop must fit'):
                make_sheet(source, self.output, crop=(200, 20, 50, 50))

    def test_delayed_video_does_not_shift_to_audio_start(self):
        source = self.root / 'late.mp4'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin', '-f', 'lavfi', '-i', 'testsrc2=s=128x80:r=10:d=1',
            '-f', 'lavfi', '-i', 'sine=duration=3', '-vf', 'setpts=PTS+1/TB',
            '-fps_mode', 'passthrough', '-c:v', 'libx264', str(source),
        ], check=True, timeout=25)
        times, _, _ = make_sheet(source, self.output, start=0.5, end=1.2, every_frame=True)
        self.assertEqual(times, [1, 1.1])

    def test_exact_mode_fails_closed_and_cleans_work(self):
        source = self.video()
        for kwargs in [dict(tiles=4, every_frame=True), dict(crop=(250, 0, 140, 20)),
                       dict(pair=(0, 0, 10, 10)), dict(crop=(0, 0, 10, 10), pair=(310, 0, 30, 10)),
                       dict(end=float('nan')), dict(start=4), dict(tiles=49),
                       dict(every_frame=True, tiles=12, size=960, end=0.6)]:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                make_sheet(source, self.output, **kwargs)
            self.assertEqual(list(self.root.iterdir()), [source])

    def test_existing_paths_and_source_are_protected(self):
        source = self.video()
        self.output.write_text('keep', encoding='utf-8')
        for target in (self.output, source):
            with self.assertRaises(FileExistsError):
                make_sheet(source, target)
        self.assertEqual(self.output.read_text(encoding='utf-8'), 'keep')

    def test_cli_prints_source_resolution_and_mode_specific_budget_error(self):
        source = self.video()
        proc = subprocess.run([
            sys.executable, str(Path(__file__).with_name('frame_sheet.py')),
            str(source), '--start', '0', '--end', '1', '--tiles', '3', '--output', str(self.output),
        ], check=True, capture_output=True, text=True, encoding='utf-8')
        self.assertIn('source 320x180 | sheet ', proc.stdout)

        over = subprocess.run([
            sys.executable, str(Path(__file__).with_name('frame_sheet.py')),
            str(source), '--start', '0', '--end', '1', '--tiles', '4', '--every-frame',
            '--output', str(self.root / 'over.png'),
        ], capture_output=True, text=True, encoding='utf-8')
        self.assertNotEqual(over.returncode, 0)
        self.assertIn('raise --tiles', over.stderr)


if __name__ == '__main__':
    unittest.main()
