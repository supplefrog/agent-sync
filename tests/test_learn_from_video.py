"""Exercise the portable CLIs against actual subtitles, encoded media and manuscripts."""
import ast
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

from PIL import Image

SKILL = Path(__file__).resolve().parents[1] / 'skills' / 'learn-from-video'
SCRIPTS = SKILL / 'scripts'


class Workspace(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def write(self, filename, text):
        path = self.root / filename
        path.write_text(text, encoding='utf-8')
        return path

    def cli(self, *args, ok=True, script='video_tools.py', isolated=False):
        python = [sys.executable, '-B'] + (['-S'] if isolated else [])
        run = subprocess.run([*python, SCRIPTS / script, *map(str, args)], cwd=self.root,
                             capture_output=True, text=True, encoding='utf-8', timeout=40)
        self.assertNotIn('Traceback', run.stderr)
        self.assertEqual(run.returncode == 0, ok, f'{args}: {run.stderr}\n{run.stdout}')
        return run.stdout if ok else run.stdout + run.stderr


class Captions(Workspace):
    def setUp(self):
        super().setUp()
        self.file = self.write('track.vtt', """WEBVTT

1
00:00:30.000 --> 00:00:32.000 align:start
<c>heat</c> &amp; stir

00:00:31.900 --> 00:00:33.000
heat &amp; stir
gently

00:00:33.000 --> 00:00:35.000
gently

00:01:05.000 --> 00:01:06.000
stop
""")

    def test_rolling_html_and_exact_head_middle_tail_gaps(self):
        result = self.cli('captions', self.file, '--duration', 96)
        self.assertIn('[00:00:30] heat & stir gently\n', result)
        self.assertEqual(result.count('gently'), 1)
        self.assertEqual(result.count('caption gap'), 3)
        self.assertIn('[00:01:05] stop', result)

    def test_window_and_merged_search(self):
        s = self.cli('captions', self.file, '--find', 'HEAT', 'gently', '--context', 4)
        self.assertEqual(s.count('heat'), 1)
        self.assertNotIn('stop', s)
        self.assertIn('[caption gap 00:00:35 - 00:01:05]', self.cli('captions', self.file, '--find', 'gently'))
        s = self.cli('captions', self.file, '--start', 61, '--end', 75)
        self.assertNotIn('heat', s)
        self.assertIn('stop', s)
        self.cli('captions', self.file, '--start', 90, '--end', 1, ok=False)

    def test_rolling_space_lines_and_srt_milliseconds(self):
        track = self.write('rolling.vtt', 'WEBVTT\n\n'
                           '00:00:00.000 --> 00:00:02.000 align:start position:0%\n \n'
                           'get<00:00:00.570><c> a system</c>\n\n'
                           '00:00:02.000 --> 00:00:02.010\nget a system\n \n\n'
                           '00:01:55.010 --> 00:01:55.020\n \n \n\n'
                           '00:01:55.020 --> 00:01:57.079 align:start position:0%\n \nyou\n')
        text = self.cli('captions', track, '--duration', 116.84)
        self.assertIn('[00:00:00] get a system\n', text)
        self.assertIn('[00:01:55] you\n', text)
        srt = self.write('captions.srt', '1\n00:00:00,020 --> 00:00:01,300\n<i>First</i>\n\n'
                         '2\n00:00:01,500 --> 00:00:02,000\nSecond\n')
        self.assertEqual(self.cli('captions', srt, '--start', 1.3), '[00:00:01] Second\n')

    def test_json3_and_invalid_input(self):
        doc = {'events': [{'id': 1}, {'tStartMs': 500, 'dDurationMs': 1000,
                                      'segs': [{'utf8': 'code '}, {'utf8': '<i>here</i>'}]},
                          {'tStartMs': 31000, 'dDurationMs': 1000, 'segs': [{'utf8': 'end'}]}]}
        path = self.write('track.json3', json.dumps(doc))
        s = self.cli('captions', path)
        self.assertEqual(s, '[00:00:00] code here\n[00:00:31] end\n')
        self.cli('captions', self.write('empty.vtt', 'WEBVTT'), ok=False)
        self.cli('captions', self.write('bad.json3', '{'), ok=False)


class Media(Workspace):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.video = Path(temp.name) / 'example.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=10:d=6',
                        '-f', 'lavfi', '-i', 'sine=d=6', '-c:v', 'libx264', '-g', '10', '-c:a', 'aac',
                        cls.video], check=True, timeout=30)

    def probe(self, path):
        return json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-of', 'json',
                                                    '-show_streams', '-show_format', path]))

    def encode(self, name, *args):
        path = self.root / name
        subprocess.run(['ffmpeg', '-v', 'error', *args, path], check=True, timeout=30)
        return path

    def audio_pcm(self, path):
        pcm = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', path, '-map', '0:a:0',
                                       '-ac', '1', '-f', 's16le', '-'], timeout=30)
        self.assertTrue(pcm)
        return pcm

    def audio_samples(self, path):
        return len(self.audio_pcm(path)) // 2

    def frame_hashes(self, path):
        data = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', path, '-map', '0:v',
                                        '-fps_mode', 'passthrough', '-f', 'framemd5', '-'], timeout=30).decode()
        return [row.rsplit(',', 1)[-1] for row in data.splitlines() if not row.startswith('#')]

    def pixels_at(self, path, index):
        return subprocess.check_output(['ffmpeg', '-v', 'error', '-i', path, '-vf', rf'select=eq(n\,{index})',
                                        '-frames:v', '1', '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-'], timeout=30)

    def assert_opening_frame(self, clip, original, index):
        first = self.pixels_at(clip, 0)
        expected = self.pixels_at(original, index)
        self.assertEqual(len(first), len(expected))
        self.assertLess(sum(abs(a - b) for a, b in zip(first, expected)) / len(first), 8)

    def test_course_windows_resume_on_original_grid_and_keep_eight_hour_tail(self):
        # Ten frames on a sparse clock exercise the real container without an eight-hour encode.
        source = self.encode('course.mp4', '-f', 'lavfi', '-i', 'color=s=64x64:r=10:d=1',
                             '-vf', "setpts='if(eq(N,9),28801.2/TB,N)'", '-fps_mode', 'vfr',
                             '-c:v', 'libx264', '-bf', '0')
        before = source.read_bytes()
        args = ('windows', source)
        first = json.loads(self.cli(*args, isolated=True))
        self.assertEqual(first['duration_seconds'], 28801.3)
        self.assertEqual((first['total_windows'], first['remaining_windows']), (481, 481))
        self.assertEqual(first['windows'], [dict(path=str(source.resolve()), start=0, end=60,
                                                 source_start=0, source_end=60)])
        self.assertEqual(first['next_resume'], 60)
        tail = json.loads(self.cli(*args, '--resume', 28799.125, '--limit', 3))
        self.assertEqual((tail['total_windows'], tail['remaining_windows']), (481, 2))
        self.assertEqual([(w['start'], w['end']) for w in tail['windows']],
                         [(28799.125, 28800), (28800, 28801.3)])
        done = json.loads(self.cli(*args, '--resume', tail['next_resume']))
        self.assertEqual((done['windows'], done['remaining_windows'], done['next_resume']), ([], 0, None))
        for flag, value in [('--resume', -1), ('--resume', 'nan'), ('--resume', 28802),
                            ('--window', 0), ('--window', 1e-7), ('--limit', 0)]:
            self.cli(*args, flag, value, ok=False)
        self.assertEqual(list(self.root.iterdir()), [source])
        self.assertEqual(source.read_bytes(), before)

    def test_course_windows_reject_unreachable_reordered_vfr_tail(self):
        source = self.encode('tail.mp4', '-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=15:d=12',
                             '-f', 'lavfi', '-i', 'sine=d=12:r=16000',
                             '-vf', "setpts='if(eq(N,179),28801/TB,N)'", '-fps_mode', 'vfr',
                             '-c:v', 'libx264', '-preset', 'veryfast', '-g', '30', '-c:a', 'aac')
        self.assertEqual(float(self.probe(source)['format']['duration']), 12)
        raw = self.cli('clip', source, '--output', 'parts', '--split-mb', source.stat().st_size / 2e6)
        parts = json.loads(raw)['parts']
        self.assertGreater(len(parts), 1)
        decoded = [h for p in parts for h in self.frame_hashes(self.root / p['output'])]
        self.assertEqual(len(decoded), 180)
        self.assertEqual(decoded, self.frame_hashes(source))
        for args in [(), ('--receipt', self.write('parts.json', raw))]:
            with self.subTest(split=bool(args)):
                error = self.cli('windows', source, *args, ok=False)
                self.assertIn('Unreachable picture at 28801', error)

    def test_course_windows_fragmented_mp4_matches_actual_last_gop(self):
        for rate in (25, 30):
            with self.subTest(fps=rate):
                source = self.encode(f'frag-{rate}.mp4', '-f', 'lavfi', '-i', f'testsrc2=s=160x90:r={rate}:d=12',
                                     '-f', 'lavfi', '-i', 'sine=d=12:r=48000',
                                     '-c:v', 'libx264', '-g', '60', '-c:a', 'aac',
                                     '-movflags', '+frag_keyframe+empty_moov+default_base_moof')
                raw = self.cli('clip', source, '--output', str(rate), '--split-mb', source.stat().st_size / 2e6)
                plan = json.loads(self.cli('windows', source, '--receipt', self.write('parts.json', raw),
                                           '--limit', 10))
                windows = plan['windows']
                self.assertGreater(len(windows), 1)
                self.assertEqual(windows[0]['source_end'], round(122 / rate, 6))
                self.assertEqual(windows[-1]['source_end'], plan['duration_seconds'])
                self.assertEqual(plan['gaps'], [])
                decoded = [h for w in windows for h in self.frame_hashes(w['path'])]
                self.assertEqual(len(decoded), 12 * rate)
                self.assertEqual(decoded, self.frame_hashes(source))

    def test_course_windows_reject_oversize_before_probe(self):
        source = self.root / 'large.mp4'
        with source.open('wb') as f:
            f.truncate(512 * 1024**2 + 1)
        message = self.cli('windows', source, ok=False)
        self.assertIn('512 MiB', message)
        self.assertIn('clip MEDIA --output PARTS --split-mb 500', message)

    def test_course_windows_skip_preroll_and_resume_across_parts(self):
        source, parts = self.split_mp3_video('-i', 'sine=d=10')
        receipt = self.write('parts.json', json.dumps(dict(parts=parts)))
        args = ('windows', source, '--receipt', receipt, '--window', .75)
        seam = parts[1]['start_seconds']
        self.assertEqual(parts[1]['source_origin_seconds'], seam - .1)
        plan = json.loads(self.cli(*args, '--resume', seam - .125, '--limit', 2))
        left, right = plan['windows']
        self.assertEqual((left['source_start'], left['source_end']), (seam - .125, seam))
        self.assertEqual((right['source_start'], right['source_end']), (seam, seam + .75))
        self.assertEqual((right['start'], right['end']), (.1, .85))
        self.assertEqual(right['path'], str((self.root / parts[1]['output']).resolve()))
        after = json.loads(self.cli(*args, '--resume', plan['next_resume']))
        self.assertEqual(after['windows'][0]['start'], .85)
        self.assertEqual(after['remaining_windows'], plan['remaining_windows'] - 2)

    def test_course_windows_low_rate_aac_crosses_cut_by_more_than_50ms(self):
        source = self.encode('low.mp4', '-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=15:d=12',
                             '-f', 'lavfi', '-i', 'sine=d=12:r=8000', '-c:v', 'libx264',
                             '-g', '30', '-c:a', 'aac')
        raw = self.cli('clip', source, '--output', 'parts', '--split-mb', .07)
        receipt = self.write('parts.json', raw)
        plan = json.loads(self.cli('windows', source, '--receipt', receipt, '--limit', 10))
        self.assertTrue(any(w['tail_overlap']['end'] - w['end'] > .05 for w in plan['windows'][:-1]))
        self.assertEqual(sum(w['end'] - w['start'] for w in plan['windows']), 12)

    def test_vfr_b_frames_separate_ownership_from_held_pictures_and_audio(self):
        for ext, rate in [('mp4', 48000), ('mkv', 16000)]:
            with self.subTest(container=ext):
                # Holds of 2, 5 and 3 seconds vary the PTS-DTS delay at each cut.
                source = self.encode('held.' + ext, '-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=10:d=4',
                                     '-f', 'lavfi', '-i', f'sine=d=19:r={rate}',
                                     '-vf', "setpts='N+20*gte(N,10)+50*gte(N,20)+30*gte(N,30)'",
                                     '-fps_mode', 'vfr', '-c:v', 'libx264', '-preset', 'veryfast',
                                     '-g', '10', '-sc_threshold', '0', '-c:a', 'aac', '-b:a', '64k')
                raw = self.cli('clip', source, '--output', ext, '--split-mb', source.stat().st_size / 1.9e6)
                parts = json.loads(raw)['parts']
                receipt = self.write('parts.json', raw)
                args = ('windows', source, '--receipt', receipt, '--limit', 10)
                plan = json.loads(self.cli(*args))
                windows = plan['windows']
                self.assertEqual([w['source_start'] for w in windows], [0, 9, 13])
                self.assertEqual([p['end_seconds'] for p in parts[:-1]], [9, 13])
                self.assertEqual([w['source_end'] for w in windows[:-1]], [9, 13])
                tail = windows[1]['tail_overlap']
                self.assertEqual(tail['source_start'], 13)
                self.assertGreater(tail['source_end'], 15)
                delay = float(self.probe(windows[2]['path'])['streams'][1]['start_time'])
                self.assertAlmostEqual(tail['source_end'] - 13, delay, delta=.001)
                last, duration = windows[-1]['source_end'], plan['duration_seconds']
                self.assertEqual(plan['gaps'], [[last, duration]] if last < duration else [])
                if ext == 'mkv':
                    self.assertGreater(duration - last, .05)
                decoded = [h for w in windows for h in self.frame_hashes(w['path'])]
                self.assertEqual(len(decoded), 40)
                self.assertEqual(decoded, self.frame_hashes(source))
                # Even an overhang that reaches past the last keyframe isn't the last part.
                parts.pop()
                parts[-1]['end_seconds'] = tail['source_end']
                self.write('parts.json', json.dumps(dict(parts=parts)))
                self.assertIn('Source gap', self.cli(*args, ok=False))

    def test_course_windows_bind_first_picture_to_source_and_local_clock(self):
        source = self.encode('offset.mp4', '-i', self.video, '-c', 'copy', '-output_ts_offset', '7.23')
        raw = self.cli('clip', source, '--output', 'parts', '--split-mb', .05)
        receipt = self.write('parts.json', raw)
        args = ('windows', source, '--receipt', receipt)
        self.assertEqual(json.loads(self.cli(*args))['windows'][0]['start'], 0)
        first = json.loads(raw)['parts'][0]
        # Same keyframe bytes, but a forged local zero. Update even the size and duration claims.
        path = self.root / first['output']
        shifted = self.encode('shifted.mp4', '-i', path, '-c', 'copy', '-output_ts_offset', '1')
        shifted.replace(path)
        data = json.loads(raw)
        data['parts'][0].update(bytes=path.stat().st_size,
                                actual_duration_seconds=float(self.probe(path)['format']['duration']))
        self.write('parts.json', json.dumps(data))
        self.assertIn('local time origin', self.cli(*args, ok=False))

    def test_course_windows_separate_packet_tail_and_reject_bad_receipts(self):
        raw = self.cli('clip', self.video, '--output', 'parts', '--split-mb', .05)
        receipt = self.write('parts.json', raw)
        args = ('windows', self.video, '--receipt', receipt)
        plan = json.loads(self.cli(*args, '--limit', 10))
        parts = json.loads(raw)['parts']
        self.assertEqual(len(plan['windows']), len(parts))
        first, second = plan['windows'][:2]
        self.assertEqual(first['source_end'], second['source_start'])
        self.assertEqual(first['tail_overlap']['start'], first['end'])
        self.assertEqual(first['tail_overlap']['end'], parts[0]['actual_duration_seconds'])
        self.assertEqual(second['start'], 0)
        self.assertEqual(plan['windows'][-1]['source_end'], 6)
        self.assertEqual(plan['gaps'], [])
        for changes, error in [({'start_seconds': second['source_start'] + .2}, 'Source gap'),
                               ({'start_seconds': second['source_start'] - .2}, 'invalid source'),
                               ({'source_origin_seconds': second['source_start'] - .1}, 'preroll'),
                               ({'bytes': 1234}, 'byte size'), ({'output': parts[0]['output']}, 'order'),
                               ({'end_seconds': True}, 'finite'), ({'actual_duration_seconds': 999}, 'differs')]:
            with self.subTest(changes=changes):
                data = json.loads(raw)
                data['parts'][1].update(changes)
                self.write('parts.json', json.dumps(data))
                self.assertIn(error, self.cli(*args, ok=False))
        # A contiguous forged seam must match the original keyframe, even inside a packet tail.
        for shift, error in [(.2, 'Source gap'), (-.2, 'Unexplained overlap'), (-.001, 'Unexplained overlap')]:
            data = json.loads(raw)
            data['parts'][0]['end_seconds'] += shift
            data['parts'][1]['start_seconds'] += shift
            data['parts'][1]['source_origin_seconds'] += shift
            self.write('parts.json', json.dumps(data))
            self.assertIn(error, self.cli(*args, ok=False))
        self.write('parts.json', json.dumps(dict(parts=parts[:-1])))
        self.assertIn('Source gap', self.cli(*args, ok=False))
        self.write('parts.json', '{"parts": [], "parts": []}')
        self.assertIn('Duplicate field', self.cli(*args, ok=False))

    def test_subprocess_deadline(self):
        import runpy
        run = runpy.run_path(str(SCRIPTS / 'video_tools.py'))['run']
        with self.assertRaisesRegex(ValueError, 'timed out'):
            run(sys.executable, '-c', 'import time; time.sleep(30)', timeout=.1)

    def slides(self, green=30, blue=60, ext='mp4'):
        video, audio = ('libvpx', 'libvorbis') if ext == 'webm' else ('libx264', 'aac')
        return self.encode(f'slides-{green}.{ext}', '-f', 'lavfi', '-i',
                           'color=red:s=512x128:r=1:d=1[r];color=lime:s=512x128:r=1:d=1[g];'
                           'color=blue:s=512x128:r=1:d=1[b];[r][g][b]concat=n=3:v=1:a=0',
                           '-f', 'lavfi', '-i', 'sine=d=90', '-vf', f"setpts='if(eq(N,2),{blue},N*{green})/TB'",
                           '-fps_mode', 'vfr', '-c:v', video, '-g', '1', '-c:a', audio)

    def test_dense_off_frame_start_keeps_last_bucket(self):
        source = self.encode('fractional.mp4', '-f', 'lavfi', '-i', 'color=red:s=160x90:r=30000/1001:d=70',
                             '-vf', "drawbox=color=lime:t=fill:enable='gte(t,60.5)'", '-c:v', 'libx264')
        text = self.cli('frames', source, '--start', 10, '--end', 70, '--tiles', 12, '--output', 'long.png')
        self.assertIn('12 frames: 00:00:09.977 00:00:15.015', text)
        self.assertIn('00:01:05.032', text)
        with Image.open(self.root / 'long.png') as img:
            self.assertGreater(img.getpixel((img.width - 10, img.height - 30))[1], 240)
        text = self.cli('frames', source, '--start', 10, '--end', 20, '--tiles', 2, '--output', 'short.png')
        self.assertIn('2 frames: 00:00:09.977 00:00:15.015', text)
        text = self.cli('frames', self.video, '--start', 1.05, '--end', 3.05, '--tiles', 4,
                        '--source-origin', 60, '--output', 'offset.png')
        self.assertIn('4 frames: 00:01:01.000 00:01:01.600 00:01:02.100 00:01:02.600', text)

    def test_dense_sheet_keeps_slide_change_in_first_bucket(self):
        for green, blue, start, end, flags in [(30, 60, 29.9, 59.9, []), (6, 30, 5, 25, ['--tiles', 6])]:
            with self.subTest(start=start):
                out = self.root / f'dense-{green}.png'
                text = self.cli('frames', self.slides(green, blue), '--start', start, '--end', end,
                                '--output', out, *flags)
                self.assertIn(f'2 frames: 00:00:00.000 00:00:{green:02}.000', text)
                with Image.open(out) as img:
                    self.assertGreater(img.getpixel((10, img.height - 30))[1], 240)
        text = self.cli('frames', self.video, '--start', 1, '--end', 3, '--tiles', 4, '--output', 'full.png')
        self.assertIn('4 frames: 00:00:01.000 00:00:01.500 00:00:02.000 00:00:02.500', text)

    def test_last_split_receipt_includes_narration_after_last_slide(self):
        source = self.slides()
        raw = self.cli('clip', source, '--output', 'parts', '--split-mb', .35)
        parts = json.loads(raw)['parts']
        last = parts[-1]
        self.assertEqual(last['start_seconds'], 60)
        self.assertAlmostEqual(last['end_seconds'], 90, delta=.01)
        elapsed = last['source_origin_seconds'] + last['actual_duration_seconds']
        self.assertEqual(last['end_seconds'], min(90, round(elapsed, 6)))
        plan = json.loads(self.cli('windows', source, '--receipt', self.write('parts.json', raw), '--resume', 75))
        self.assertEqual(plan['windows'][0]['source_end'], last['end_seconds'])
        self.assertEqual(plan['gaps'], [[last['end_seconds'], 90]] if last['end_seconds'] < 90 else [])

    def test_webm_split_keeps_narration_between_sparse_slides(self):
        source = self.slides(ext='webm')
        parts = json.loads(self.cli('clip', source, '--output', 'parts',
                                    '--split-mb', source.stat().st_size / 2e6))['parts']
        self.assertEqual(len(parts), 3)
        original = self.audio_pcm(source)
        self.assertEqual(len(original), 90 * 44100 * 2)
        for part, end in zip(parts, (30, 60, 90)):
            self.assertAlmostEqual(part['end_seconds'], end, delta=.02)
            pcm = self.audio_pcm(self.root / part['output'])
            # Allow decoder preroll, but every sample of the intended interval must be present.
            interval = original[(end - 30) * 44100 * 2:end * 44100 * 2]
            self.assertTrue(interval in pcm, part)

    def test_slides_and_audio_tail_show_held_frame_and_native_crop(self):
        slides = self.slides()
        stills = json.loads(self.cli('still', slides, '--times', 10, 45, 75, '--output', 'stills',
                                     '--source-origin', 5))['frames']
        self.assertEqual([s['requested_source_seconds'] for s in stills], [15, 50, 80])
        self.assertEqual([s['actual_source_seconds'] for s in stills], [5, 35, 65])
        for channel, item in enumerate(stills):
            with Image.open(self.root / item['file']) as img:
                self.assertGreater(img.getpixel((20, 20))[channel], 240)
        for i, flags in enumerate([[], ['--every-frame'], ['--tiles', 1]]):
            out = self.root / f'sheet{i}.png'
            text = self.cli('frames', slides, '--start', 5, '--end', 25, '--crop', 10, 10, 400, 64,
                            '--output', out, *flags)
            self.assertIn('1 frames: 00:00:00.000', text)
            with Image.open(out) as img:
                self.assertEqual(img.size, (400, 84))
                self.assertGreater(img.getpixel((10, 10))[0], 240)
        self.cli('clip', slides, '--start', 75, '--duration', 1.3, '--output', 'tail.mp4')
        video, audio = self.probe(self.root / 'tail.mp4')['streams']
        self.assertEqual((video['codec_type'], audio['codec_type']), ('video', 'audio'))
        self.assertAlmostEqual(float(video['duration']), 1.3, delta=.01)
        sparse = self.cli('frames', slides, '--start', 5, '--tiles', 6, '--output', 'sparse.png')
        self.assertIn('3 frames: 00:00:00.000 00:00:30.000 00:01:00.000', sparse)
        with Image.open(self.root / 'sparse.png') as img:
            self.assertEqual(img.width, 320)

    def test_delayed_picture_never_publishes_future_frame_or_temp_path(self):
        delayed = self.encode('delayed.mp4', '-itsoffset', '1', '-i', self.video, '-i', self.video,
                              '-map', '0:v', '-map', '1:a', '-c', 'copy')
        error = self.cli('still', delayed, '--times', .5, '--output', 'bad', ok=False)
        self.assertIn('No video frame at 0.5s', error)
        self.assertNotIn('Errno 2', error)

    def test_vfr_millisecond_clock_is_not_the_clip_frame_rate(self):
        source = self.encode('screen.webm', '-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=1000:d=0.005',
                             '-vf', 'setpts=N*2/TB', '-fps_mode', 'vfr', '-c:v', 'libvpx')
        self.assertEqual(Fraction(self.probe(source)['streams'][0]['r_frame_rate']), 1000)
        self.cli('clip', source, '--output', 'screen.mp4')
        stream = self.probe(self.root / 'screen.mp4')['streams'][0]
        self.assertAlmostEqual(float(stream['duration']), 8.001, delta=.1)
        self.assertLessEqual(Fraction(stream['avg_frame_rate']), 60)
        self.assertLessEqual(int(stream['nb_frames']), 481)

    def test_vfr_clip_inside_missing_frames(self):
        dropped = self.encode('gap.mp4', '-i', self.video, '-vf', "select='not(between(n,10,39))'",
                              '-fps_mode', 'vfr', '-c:v', 'libx264', '-c:a', 'copy')
        self.cli('clip', dropped, '--start', 1.2, '--duration', 1.3, '--output', 'inside.mp4')
        clip = self.root / 'inside.mp4'
        streams = self.probe(clip)['streams']
        self.assertEqual([s['codec_type'] for s in streams], ['video', 'audio'])
        for stream in streams:
            self.assertAlmostEqual(float(stream['start_time']), 0, delta=.01)
            self.assertAlmostEqual(float(stream['duration']), 1.3, delta=.01)
        self.assertGreater(int(streams[0]['nb_frames']), 1)
        self.assert_opening_frame(clip, dropped, 9)

    def test_transport_stream_between_keyframes(self):
        ts = self.encode('source.ts', '-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=10:d=15',
                         '-f', 'lavfi', '-i', 'sine=d=15', '-c:v', 'libx264', '-g', '50',
                         '-keyint_min', '50', '-sc_threshold', '0', '-c:a', 'aac')
        item = json.loads(self.cli('still', ts, '--times', 7, '--output', 'still'))['frames'][0]
        self.assertAlmostEqual(item['actual_source_seconds'], 7, delta=.1)
        raw = self.pixels_at(ts, 70)
        with Image.open(self.root / item['file']) as img:
            self.assertEqual(img.tobytes(), raw)
        text = self.cli('frames', ts, '--start', 7, '--end', 9, '--output', 'ts.png')
        self.assertIn('12 frames: 00:00:07.000', text)
        self.cli('clip', ts, '--start', 7, '--duration', 6, '--output', 'ts.mp4')
        stream = self.probe(self.root / 'ts.mp4')['streams'][0]
        self.assertEqual(stream['codec_type'], 'video')
        self.assertAlmostEqual(float(stream['start_time']), 0, delta=.01)
        self.assertAlmostEqual(float(stream['duration']), 6, delta=.01)
        self.assert_opening_frame(self.root / 'ts.mp4', ts, 70)

    def test_streaming_webm_missing_duration(self):
        live = self.encode('live.webm', '-i', self.video, '-c:v', 'libvpx', '-an', '-live', '1')
        self.assertNotIn('duration', self.probe(live)['format'])
        self.assertIn('Fast remux', self.cli('clip', live, '--output', 'cut.mp4', ok=False))

    def test_sheet_format_resolution_and_overwrite_guards(self):
        for name, flags, actual, magic in [
            ('grid.jpg', [], 'grid.jpg', b'\xff\xd8\xff'),
            ('x.jpeg', [], 'x.jpeg', b'\xff\xd8\xff'),
            ('full.png', [], 'full.png', b'\x89PNG\r\n\x1a\n'),
            ('one.png', ['--format', 'jpeg'], 'one.jpg', b'\xff\xd8\xff'),
            ('two.jpg', ['--format', 'png'], 'two.png', b'\x89PNG\r\n\x1a\n'),
        ]:
            with self.subTest(name=name):
                args = ('frames', self.video, '--output', name, '--end', 1, '--tiles', 2, *flags)
                s = self.cli(*args)
                path = self.root / actual
                self.assertIn(f'wrote {path.resolve()}', s)
                before = path.read_bytes()
                self.assertTrue(before.startswith(magic))
                if name != actual:
                    self.assertFalse((self.root / name).exists())
                self.cli(*args, ok=False)
                self.assertEqual(path.read_bytes(), before)
        alias = self.root / 'source.png'
        shutil.copyfile(self.video, alias)
        self.cli('frames', alias, '--output', 'source.jpg', '--format', 'png', ok=False)
        self.assertEqual(alias.read_bytes(), self.video.read_bytes())

    def test_sparse_and_exact_pts_every_frame_budget(self):
        for flags in ([], ['--end', 190]):
            sparse = self.cli('frames', self.video, '--tiles', 3, '--output', f's{len(flags)}.jpg', *flags)
            self.assertIn('3 frames: 00:00:00.000 00:00:02.000 00:00:04.000', sparse)
        args = ('frames', self.video, '--output', 'motion.png', '--start', 1.15, '--every-frame')
        self.cli(*args, '--end', 190, ok=False)
        self.cli(*args, '--end', 1.5, '--tiles', 2, ok=False)
        s = self.cli(*args, '--end', 1.5, '--source-origin', 60, '--tiles', 3)
        self.assertIn('3 frames: 00:01:01.200 00:01:01.300 00:01:01.400', s)

    def test_rotation_crop_pair_and_bounds(self):
        rotated = self.root / 'rotated.mp4'
        opts = subprocess.check_output(['ffmpeg', '-hide_banner', '-h', 'full'])
        rotate = ['-display_rotation:v:0', '90'] if b'-display_rotation' in opts else []
        tags = [] if rotate else ['-metadata:s:v:0', 'rotate=90']
        subprocess.run(['ffmpeg', '-v', 'error', *rotate, '-i', self.video, '-c', 'copy', *tags, rotated], check=True)
        args = ('frames', rotated, '--end', .1, '--size', 160)
        pair = ('--pair', 0, 130, 80, 30)
        for invalid in (pair, ('--crop', 0, 0, 91, 160), ('--crop', -1, 0, 40, 60),
                        ('--crop', 0, 0, 40, 20, '--pair', 1, 151, 20, 10)):
            self.cli(*args, '--output', 'bad.png', *invalid, ok=False)
        s = self.cli(*args, '--output', 'pair.png', '--crop', 0, 0, 80, 40, *pair)
        self.assertIn('source 90x160', s)
        with Image.open(self.root / 'pair.png') as img:
            self.assertEqual(img.size, (160, 60))
        self.cli(*args, '--output', 'one.png', '--crop', 0, 0, 80, 40)
        with Image.open(self.root / 'one.png') as img:
            self.assertEqual(img.size, (160, 100))

    def test_stills_match_unmarked_pixels_and_receipts(self):
        args = ('still', self.video, '--output', 'figures', '--times', 0, 2.1, '--source-origin', 20)
        images = json.loads(self.cli(*args))['frames']
        self.assertEqual([i['requested_source_seconds'] for i in images], [20, 22.1])
        for j, item in enumerate(images, 1):
            path = self.root / item['file']
            self.assertEqual(path.name, f'frame-{j:03}.png')
            self.assertEqual((item['width'], item['height']), (160, 90))
            self.assertEqual(item['bytes'], path.stat().st_size)
            self.assertEqual(item['sha256'], hashlib.sha256(path.read_bytes()).hexdigest())
            with Image.open(path) as img:
                img.verify()
        raw = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', self.video, '-frames:v', '1',
                                       '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-'])
        with Image.open(self.root / images[0]['file']) as img:
            self.assertEqual(img.tobytes(), raw)
        self.cli(*args, ok=False)
        self.cli('still', self.video, '--output', 'bad', '--times', 0, 6, ok=False)
        self.assertFalse((self.root / 'bad/frame-001.png').exists())
        self.cli('still', self.video, '--output', 'no-pillow', '--times', .5, isolated=True)

    def test_bounded_video_and_audio_size_limits(self):
        for name, flags, codecs in [('cut.mp4', ['--height', 60, '--crf', 28], ['h264', 'aac']),
                                    ('talk.m4a', ['--audio-only'], ['aac'])]:
            args = ('clip', self.video, '--start', 1.1, '--duration', 2, '--output', name, *flags)
            self.cli(*args, '--max-bytes', 10, ok=False)
            path = self.root / name
            self.assertFalse(path.exists())
            result = json.loads(self.cli(*args, '--max-bytes', 100000))
            self.assertEqual(result['output'], name)
            self.assertEqual(result['source_origin_seconds'], 1.1)
            self.assertAlmostEqual(result['actual_duration_seconds'], 2, delta=.1)
            self.assertEqual(result['bytes'], path.stat().st_size)
            streams = self.probe(path)['streams']
            self.assertEqual([s['codec_name'] for s in streams], codecs)
            if name.endswith('.mp4'):
                self.assertEqual(streams[0]['height'], 60)
            self.cli(*args, ok=False)
        self.cli('clip', self.video, '--output', self.video, '--duration', 1, ok=False)
        self.cli('clip', self.video, '--output', 'a.mp4', '--audio-only', ok=False)

    def test_audio_only_parts_play_independently(self):
        for ext, limit in [('m4a', 22000), ('mp3', 22000), ('wav', 200000), ('ogg', 12000)]:
            with self.subTest(ext=ext):
                codec = ['-c:a', 'copy'] if ext == 'm4a' else []
                audio = self.encode('input.' + ext, '-i', self.video, '-vn', *codec)
                parts = json.loads(self.cli('clip', audio, '--output', ext,
                                            '--split-mb', limit / 1e6))['parts']
                self.assertGreater(len(parts), 1)
                samples = 0
                for part in parts:
                    path = self.root / part['output']
                    self.assertEqual(path.suffix, '.' + ext)
                    self.assertLessEqual(path.stat().st_size, limit)
                    samples += self.audio_samples(path)
                expected = self.audio_samples(audio)
                self.assertGreaterEqual(samples, expected)
                self.assertLessEqual(samples - expected, (len(parts) - 1) * 44100 * .12)

    def test_indexed_live_webm_splits_by_codec_not_extension(self):
        live = self.encode('live.webm', '-i', self.video, '-c:v', 'libvpx', '-g', '10',
                           '-c:a', 'libvorbis', '-live', '1')
        indexed = self.encode('indexed.mkv', '-i', live, '-c', 'copy')
        parts = json.loads(self.cli('clip', indexed, '--output', 'parts', '--split-mb', .065))['parts']
        self.assertGreater(len(parts), 1)
        for part in parts:
            path = self.root / part['output']
            self.assertEqual(path.suffix, '.webm')
            self.assertLessEqual(path.stat().st_size, 65000)
            self.assertEqual([s['codec_name'] for s in self.probe(path)['streams']], ['vp8', 'vorbis'])

    def test_split_mixed_codecs_use_mp4(self):
        for ext, encoder, audio_encoder, codecs in [
            ('mp4', 'libvpx-vp9', 'aac', ['vp9', 'aac']),
            ('mkv', 'libx264', 'libvorbis', ['h264', 'vorbis']),
        ]:
            with self.subTest(codecs=codecs):
                source = self.encode('mixed.' + ext, '-i', self.video, '-c:v', encoder, '-g', '10',
                                     '-c:a', audio_encoder)
                parts = json.loads(self.cli('clip', source, '--output', ext, '--split-mb', .065))['parts']
                self.assertGreater(len(parts), 1)
                original = self.audio_pcm(source)
                decoded = []
                for i, part in enumerate(parts):
                    path = self.root / part['output']
                    self.assertEqual(path.suffix, '.mp4')
                    self.assertLessEqual(path.stat().st_size, 65000)
                    self.assertEqual([s['codec_name'] for s in self.probe(path)['streams']], codecs)
                    decoded.extend(self.frame_hashes(path))
                    pcm = self.audio_pcm(path)
                    if audio_encoder == 'libvorbis':
                        # Allow preroll, but require continuous PCM through the final sample.
                        start = round(part['start_seconds'] * 44100) * 2
                        stop = round(parts[i + 1]['start_seconds'] * 44100) * 2 if i + 1 < len(parts) else None
                        self.assertTrue(original[start:stop] in pcm, part)
                self.assertEqual(len(decoded), 60)
                self.assertEqual(decoded, self.frame_hashes(source))

    def split_mp3_video(self, *audio):
        source = self.encode('bframes.mp4', '-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=15:d=10',
                             '-f', 'lavfi', *audio, '-c:v', 'libx264', '-g', '30',
                             '-keyint_min', '30', '-sc_threshold', '0', '-c:a', 'libmp3lame')
        parts = json.loads(self.cli('clip', source, '--output', 'parts', '--split-mb', .08))['parts']
        self.assertGreater(len(parts), 1)
        return source, parts

    def test_split_mp3_preroll_keeps_opening_b_frame_gop(self):
        source, parts = self.split_mp3_video('-i', 'sine=d=10')
        decoded, samples = [], 0
        for part in parts:
            path = self.root / part['output']
            frames = self.frame_hashes(path)
            self.assertTrue(frames, part)
            decoded.extend(frames)
            samples += self.audio_samples(path)
        self.assertEqual(len(decoded), 150)
        self.assertEqual(decoded, self.frame_hashes(source))
        self.assertGreaterEqual(samples, self.audio_samples(source))

    def test_split_mp3_silent_outro_skips_preroll(self):
        source, parts = self.split_mp3_video('-i', 'sine=d=4')
        tail = parts[-1]
        self.assertGreater(tail['start_seconds'], 4)
        self.assertEqual(tail['source_origin_seconds'], tail['start_seconds'])
        self.assertFalse(any(s['codec_type'] == 'audio' for s in self.probe(self.root / tail['output'])['streams']))
        self.assertEqual([h for p in parts for h in self.frame_hashes(self.root / p['output'])],
                         self.frame_hashes(source))

    def test_split_mp3_preserves_delayed_audio_start(self):
        source, parts = self.split_mp3_video('-itsoffset', '5', '-i', 'sine=d=5')
        part = parts[1]
        self.assertEqual(part['start_seconds'], 4)
        self.assertEqual(part['source_origin_seconds'], 4)
        local = float(self.probe(self.root / part['output'])['streams'][1]['start_time'])
        self.assertAlmostEqual(local, 1, delta=.03)
        self.assertAlmostEqual(local + 4, float(self.probe(source)['streams'][1]['start_time']), delta=.001)
        self.assertEqual([h for p in parts for h in self.frame_hashes(self.root / p['output'])],
                         self.frame_hashes(source))

    def test_webm_split_keeps_video_and_audio_codecs(self):
        for encoder, video, audio in [('libvpx', 'vp8', 'vorbis'), ('libvpx-vp9', 'vp9', 'opus')]:
            with self.subTest(video=video, audio=audio):
                source = self.encode(video + '.webm', '-i', self.video, '-c:v', encoder, '-g', '10',
                                     '-c:a', 'lib' + audio)
                parts = json.loads(self.cli('clip', source, '--output', video, '--split-mb', .065))['parts']
                self.assertGreater(len(parts), 1)
                samples = 0
                for part in parts:
                    path = self.root / part['output']
                    self.assertEqual(path.suffix, '.webm')
                    self.assertLessEqual(path.stat().st_size, 65000)
                    self.assertEqual([s['codec_name'] for s in self.probe(path)['streams']], [video, audio])
                    samples += self.audio_samples(path)
                self.assertGreaterEqual(samples, self.audio_samples(source))

    def test_hevc_split_rejects_open_gop_but_preserves_closed_gop(self):
        for opened in (True, False):
            with self.subTest(open_gop=opened):
                source = self.encode(f'gop-{opened}.mp4', '-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=30:d=6',
                                     '-c:v', 'libx265', '-preset', 'ultrafast', '-x265-params',
                                     f'log-level=error:pools=2:open-gop={int(opened)}:keyint=60:'
                                     'min-keyint=60:scenecut=0:bframes=4:b-adapt=0')
                args = ('clip', source, '--output', 'parts', '--split-mb', source.stat().st_size / 1.8e6)
                if opened:
                    # The segment muxer copies every packet, but independent decoders
                    # skip the B pictures leading into the CRA.
                    self.encode('unchecked-%d.mp4', '-i', source, '-c', 'copy', '-f', 'segment',
                                '-segment_time', '2', '-reset_timestamps', '1', '-avoid_negative_ts', 'disabled')
                    unchecked = sorted(self.root.glob('unchecked-*.mp4'))
                    self.assertEqual(sum(int(self.probe(p)['streams'][0]['nb_frames']) for p in unchecked), 180)
                    self.assertLess(sum(len(self.frame_hashes(p)) for p in unchecked), 180)
                    self.assertIn('open GOP', self.cli(*args, ok=False))
                    self.assertFalse((self.root / 'parts').exists())
                else:
                    raw = self.cli(*args)
                    parts = json.loads(raw)['parts']
                    self.assertGreater(len(parts), 1)
                    decoded = [h for p in parts for h in self.frame_hashes(self.root / p['output'])]
                    self.assertEqual(len(decoded), 180)
                    self.assertEqual(decoded, self.frame_hashes(source))
                    plan = json.loads(self.cli('windows', source, '--receipt', self.write('parts.json', raw)))
                    self.assertEqual(plan['gaps'], [])

    def test_lossless_segments_preserve_decoded_video_and_source_times(self):
        def audio_packets(path):
            data = subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'a',
                                            '-show_packets', '-show_data_hash', 'sha256', '-of', 'json', path])
            return [packet['data_hash'] for packet in json.loads(data)['packets']]

        args = ('clip', self.video, '--output', 'parts', '--split-mb')
        self.cli(*args, .001, ok=False)
        self.assertFalse((self.root / 'parts').exists())
        parts = json.loads(self.cli(*args, .05))['parts']
        self.assertGreater(len(parts), 1)
        decoded, audio, samples, t = [], [], 0, 0
        for i, part in enumerate(parts, 1):
            path = self.root / part['output']
            self.assertEqual(path.name, f'part-{i:03}.mp4')
            self.assertEqual(part['bytes'], path.stat().st_size)
            self.assertLessEqual(part['bytes'], 50_000)
            self.assertAlmostEqual(part['start_seconds'], t)
            self.assertAlmostEqual(part['source_origin_seconds'], t)
            # A packet spanning the cut plays through in the preceding part.
            self.assertAlmostEqual(part['end_seconds'] - t, part['actual_duration_seconds'], delta=.05)
            t = part['end_seconds']
            samples += self.audio_samples(path)
            decoded.extend(self.frame_hashes(path))
            audio.extend(audio_packets(path))
        self.assertAlmostEqual(t, 6, delta=.05)
        self.assertEqual(decoded, self.frame_hashes(self.video))
        self.assertEqual(audio, audio_packets(self.video))
        # Identical packets prove nothing was lost. FFmpeg 9 plays one AAC frame less at a cut.
        self.assertAlmostEqual(samples, self.audio_samples(self.video), delta=1024)
        self.cli(*args, .05, ok=False)


class Lessons(Workspace):
    def lint(self, text, *args, ok=True):
        return self.cli(self.write('lesson.md', text), *args, '--strict', ok=ok, script='lint_lesson.py')

    def test_no_house_style_or_media_vocabulary_false_positives(self):
        s = self.lint("""---
lang: en
---
# Analyze film
The encoder sampled 16 frames per clip. Analyze these analyses. Cost: $5 to $10. JavaScript: notes.
<math><mi>x</mi></math> [2024](https://example.org)
<details><summary>Try</summary>Answer</details>
`<script>` `$x$` `[4]` `C:\\tmp`
```python
# Not a title
video_tools.py /home/me ![fake](absent.png) <details>
```
""")
        self.assertIn('0 errors, 0 warnings', s)

    def test_mechanical_breaks(self):
        for code, sample in [
            ('unclosed_details', '<details>'), ('h1_count', '# Second'),
            ('unsafe_html', '<SCRIPT>alert(1)</SCRIPT>'), ('unsafe_html', '<p onClick="x()">'),
            ('unsafe_html', '[click](javascript:alert(1))'), ('unsafe_html', '<a href="java&#10;script:go()">'),
            ('inline_svg', '<svg/>'), ('raw_latex', '$x$'), ('raw_latex', '$$\nx^2\n$$'),
            ('raw_md_in_html_figure', '<figure>![x](x.png)</figure>'),
            ('undefined_citation', 'Read [3].'), ('orphan_source', '## References\n- [3] Title'),
        ]:
            with self.subTest(sample=sample):
                self.assertIn(code, self.lint('# Title\n\n' + sample, ok=False))
        self.assertIn('h1_count', self.lint('No title', ok=False))

    def test_real_leaks(self):
        for leak in [r'C:\Users\writer\clip.mp4', '/Users/you/file', '/home/author/video', '/tmp/x',
                     'file:///D:/project', 'video_tools.py', 'render_lesson.py', 'lint_lesson.py',
                     'at 01:20 in the clip']:
            with self.subTest(leak=leak):
                self.assertIn('pipeline_leak', self.lint('# Lesson\n' + leak, ok=False))

    def test_relative_images_alt_and_local_caption(self):
        Image.new('RGB', (5, 5)).save(self.root / 'a b.png')
        image = '![Shape](a%20b.png)'
        caption = '\n\n*Notice the corners at `0:01`.*'
        self.lint('# Shapes\n' + image + caption)
        self.lint('# Shapes\n' + image + '\n\n*First line\nsecond line.*')
        for text in ['*First line\n\nanother paragraph.*', '<figcaption>Later</figcaption>']:
            self.assertIn('uncaptioned_image', self.lint('# Shapes\n' + image + '\n\n' + text, ok=False))
        self.lint('# Shapes\n![Shape][1]' + caption + '\n\n[1]: a%20b.png')
        self.lint('# Shapes\n<figure markdown="1">\n' + image + '\n<figcaption>See</figcaption>\n</figure>')
        self.assertIn('missing_alt', self.lint('# Shapes\n![](a%20b.png)' + caption, ok=False))
        self.assertIn('uncaptioned_image', self.lint('# Shapes\n' + image + '\n\nProse.\n' + caption, ok=False))
        for path in ['../other.png', '/root.png', r'C:\image.png', '..%2fimage.png', 'https://example.org/x']:
            self.assertIn('image_path', self.lint(f'# A\n![test]({path})' + caption, ok=False))
        self.assertIn('missing_image', self.lint('# A\n![test](missing.png)' + caption, ok=False))

    def test_set_wide_headings_and_references(self):
        other = self.write('second.md', '## Sources\n- [1] Source\n- [2] Source')
        self.lint('# First\nCite [1][2]', other)
        self.assertIn('h1_count', self.lint('Cite [1][2]', other, ok=False))
        self.lint('# Title\nCite [1][2]\n## References\n[1] A\n[2] B')

    def test_specs_ranges_points_and_overlaps(self):
        for spec in ['1:57', '00:08:30', '510']:
            end = '1:57' if spec == '1:57' else '8:30'
            s = self.lint(f'# A\n`0:00 - {end}` `0:02`', '--coverage', spec)
            self.assertIn('Coverage (source): 100.0% credited', s)
            self.assertIn('s from manuscript)', s)
        result = self.lint('# A\n`00:30`', '--coverage', '60', '--json')
        self.assertEqual(json.loads(result)['coverage'][0]['manuscript_seconds'], 60)
        self.assertIn('coverage_gap', self.lint('# A\n`00:00-1:00:00`', '--coverage', 3600, ok=False))

    def test_strict_bounds_even_with_otherwise_complete_coverage(self):
        for timestamp in ('0:00-9:59', '7:00-50:00', '59:00'):
            with self.subTest(timestamp=timestamp):
                text = f'# A\n`0:00-8:30`\n`{timestamp}`'
                result = self.lint(text, '--coverage', '8:30', ok=False)
                self.assertIn(':3: warning [timestamp_out_of_bounds]', result)
                self.assertIn('0 errors, 1 warnings', result)
        self.lint('# A\n`0:00-1:58`', '--coverage', '1:57')

    def test_labels_carry_across_lists_but_not_prose_or_other_sources(self):
        for separator in (', ', ' and ', ', and '):
            text = f'# A\nTalk A: `0:00-4:00`{separator}`4:00-8:00`, Talk B: `0:00-1:00`'
            result = self.lint(text, '--coverage', 'Talk A=8:00', 'Talk B=1:00')
            self.assertEqual(result.count('100.0% credited'), 2)
        self.assertIn('coverage_gap', self.lint('# A\nTalk A: `0:00-4:00`. Elsewhere `4:00-8:00`',
                                                '--coverage', 'Talk A=8:00', ok=False))
        bad = self.lint('# A\n## Talk A\n`Talk Z 0:00-1:00`', '--coverage', 'Talk A=60', 'Talk B=60', ok=False)
        self.assertIn('warning [unknown_source_label] Undeclared recording: Talk Z', bad)
        self.assertEqual(bad.count(', 0s from manuscript)'), 2)
        for spec in ('60', 'Talk A=60'):
            result = self.lint('# A\n`Talk B 0:00-1:00`', '--coverage', spec, ok=False)
            self.assertIn('warning [unknown_source_label]', result)
            self.assertIn('0s from manuscript', result)

    def test_declared_external_labels_override_heading_and_previous_span(self):
        args = ('--coverage', 'Talk A=1:00', 'Talk B=1:00')
        for label in ('In Talk B:', 'See Talk B:', '- Talk B:', '**Talk B:**', '__Talk B:__'):
            with self.subTest(label=label):
                text = f'# A\n## Talk A\n`0:00-1:00`\n{label} `0:00-1:00`'
                self.assertEqual(self.lint(text, *args).count('100.0% credited'), 2)
        text = ('# A\n## Talk B\nTalk B: `0:00-0:30`, see Talk A: `0:30-1:00`\n'
                'Talk A: `0:00-0:30`, Talk B: `0:30-1:00`')
        self.assertEqual(self.lint(text, *args).count('100.0% credited'), 2)

    def test_unknown_external_label_does_not_inherit_heading(self):
        for label, unknown in [('Talk Z:', 'Talk Z'), ('- Talk Z:', 'Talk Z'), ('**Talk Z:**', 'Talk Z'),
                               ('See Talk Z:', 'Talk Z'), ('In Talk Z:', 'Talk Z'),
                               ('> Talk Z:', 'Talk Z'), ('Day 3:', 'Day 3'), ('- Day 3:', 'Day 3'),
                               ('1. __Day 2a__:', 'Day 2a'), ('+ *Day v2:*', 'Day v2')]:
            with self.subTest(label=label):
                heading = 'Talk A' if unknown.startswith('Talk') else 'Day 1'
                text = f'# A\n## {heading}\n{label} `0:00-1:00`\nTalk B: `0:00-1:00`'
                bad = self.lint(text, '--coverage', f'{heading}=1:00', 'Talk B=1:00', ok=False)
                self.assertIn(f'warning [unknown_source_label] Undeclared recording: {unknown}', bad)
                self.assertIn(f'error [no_timestamps] {heading}:', bad)
                self.assertIn('Coverage (Talk B): 100.0% credited', bad)

    def test_prose_after_source_stem_inherits_heading(self):
        for heading, label in [('Talk A', 'Talk overview:'), ('Session 1', 'Session summary:'), ('Talk A', 'Summary:')]:
            with self.subTest(label=label):
                text = f'# A\n## {heading}\n{label} `0:00-1:00`\nTalk B: `0:00-1:00`'
                result = self.lint(text, '--coverage', f'{heading}=1:00', 'Talk B=1:00')
                self.assertEqual(result.count('100.0% credited'), 2)

    def test_prose_colons_preserve_heading_and_commands_stay_code(self):
        for line in ['Summary: `0:00-0:30`, `0:30-1:00`', 'See the benchmark below: `0:00-1:00`']:
            with self.subTest(line=line):
                result = self.lint(f'# A\n\n## Talk A\n\n{line}\n', '--coverage', 'Talk A=1:00')
                self.assertIn('Coverage (Talk A): 100.0% credited', result)
                self.assertIn('0 errors, 0 warnings', result)
        result = self.lint('# A\n`0:00-1:00`\nRun `set timeout 00:00:30` or `sleep 0:30`.\n', '--coverage', '1:00')
        self.assertIn('0 errors, 0 warnings', result)
        result = self.lint('# A\n`Talk B 0:00-6:00` and `Day 1 00:00:00-00:10:00`',
                           '--coverage', 'Talk B=6:00', 'Day 1=10:00')
        self.assertEqual(result.count('100.0% credited'), 2)

    def test_named_sources_inline_outside_heading_and_separate_files(self):
        second = self.write('other.md', '# Part two\n## Session Day 1\n### Detail\n`00:00:00–00:10:00`')
        s = self.lint('# A\nTalk A: `0:00-4:00`\n`Talk B 0:00–6:00`', second,
                      '--coverage', 'Talk A=4:00', 'Talk B=360', '--coverage', 'Day 1=10:00')
        self.assertEqual(s.count('100.0% credited'), 3)
        self.assertIn('Coverage (Day 1)', s)
        self.assertIn('no_timestamps', self.lint('# A\n`Talk B 0:00–6:00`', '--coverage',
                                                 'Talk A=6:00', 'Talk B=6:00', ok=False))

    def test_no_credit_for_prose_dates_code_or_allowed_gaps_alone(self):
        gaps = self.write('gaps.json', '[{"start":0,"end":"1:00","reason":"break"}]')
        for line in ['14:30', '2024-01-02T00:00:30Z', '`2024-01-02 00:00:30`', '`Set --timeout 00:00:30`',
                     '`SET TIMEOUT 00:00:30`', '`set timeout 00:00:30`', '`sleep 0:30`',
                     '`kubectl port-forward pod/x 2222:22`',
                     '`0:30 extra`', '<!-- `0:30` -->', '```sh\n`0:30`\n```']:
            with self.subTest(line=line):
                result = self.lint('# A\n' + line, '--coverage', 60, '--allow-gaps', gaps, ok=False)
                self.assertIn('no_timestamps', result)
                self.assertIn('0s from manuscript', result)
        self.lint('# A\n`0:00-0:30`', '--coverage', 60, '--allow-gaps', gaps)

    def test_auto_gap_threshold_explicit_override_and_allowance(self):
        args = ('--coverage', '1:57')
        text = '# A\n`0:00-1:27`'
        self.assertIn('coverage_gap', self.lint(text, *args, ok=False))
        self.lint(text, *args, '--min-gap', 31)
        self.lint('# A\n`0:00-1:28`', *args)
        self.lint('# A\n`0:00-6:01`', '--coverage', 480)
        self.assertIn('coverage_gap', self.lint('# A\n`0:00-6:00`', '--coverage', 480, ok=False))
        gaps = self.write('gaps.json', '[{"start":87,"end":117,"reason":"pause","source":"Talk A"}]')
        s = self.lint('# A\n`Talk A 0:00-1:27`', '--coverage', 'Talk A=117', '--allow-gaps', gaps)
        self.assertIn('100.0% credited (117s / 117s, 87s from manuscript)', s)
        self.lint(text, *args, '--allow-gaps', gaps, ok=False)
        self.lint(text, '--coverage', 'nan', ok=False)


class Documentation(unittest.TestCase):
    def test_lean_and_reachable(self):
        entry = SKILL / 'SKILL.md'
        self.assertLessEqual(entry.stat().st_size, 3200)
        pending, seen = [entry], set()
        while pending:
            path = pending.pop()
            if path in seen:
                continue
            seen.add(path)
            doc = path.read_text(encoding='utf-8')
            self.assertNotIn('\u2014', doc)
            for link in re.findall(r'\]\(([^:)#]+\.md)(?:#[^)]*)?\)', doc):
                target = (path.parent / link).resolve()
                self.assertTrue(target.is_file(), link)
                if target.is_relative_to(SKILL):
                    pending.append(target)
        self.assertEqual(set((SKILL / 'references').rglob('*.md')) - seen, set())

    def test_documented_commands_use_live_flags(self):
        commands = 0
        for path in [SKILL / 'SKILL.md', *(SKILL / 'references').rglob('*.md')]:
            doc = path.read_text(encoding='utf-8').replace('\\\n', ' ')
            for script, args in re.findall(r'python S/([\w-]+\.py)\b([^`\n]*)', doc):
                commands += 1
                source = SCRIPTS / script
                self.assertTrue(source.is_file(), script)
                options = set(re.findall(r'--[\w-]+', args))
                if script == 'video_tools.py' and args.strip():
                    help_text = subprocess.check_output([sys.executable, '-B', source, args.split()[0], '--help'],
                                                        encoding='utf-8')
                    known = set(re.findall(r'--[\w-]+', help_text))
                else:
                    tree = ast.parse(source.read_text(encoding='utf-8'))
                    known = {arg.value for call in ast.walk(tree) if isinstance(call, ast.Call)
                             and getattr(call.func, 'attr', '') == 'add_argument'
                             for arg in call.args if isinstance(arg, ast.Constant)}
                self.assertFalse(options - known - {'--help'}, f'{path}: {script} {options - known}')
        self.assertGreater(commands, 0)


if __name__ == '__main__':
    unittest.main()
