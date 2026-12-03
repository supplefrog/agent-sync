"""Offline regressions for v2.2 extraction and editorial linting."""

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from clean_vtt import parse_vtt
from map_timeline import map_timeline


def cli(script, *args):
    return subprocess.run([sys.executable, '-B', str(Path(__file__).with_name(script)), *map(str, args)],
                          capture_output=True, text=True, encoding='utf-8', timeout=60)


class FileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def write(self, name, contents):
        path = self.root / name
        path.write_text(contents, encoding='utf-8')
        return path


class CaptionTests(FileTests):
    def test_vtt_preserves_plain_text_speakers_and_distant_repetition(self):
        source = self.write('captions.vtt', """WEBVTT

NOTE ignore caption-like text here
00:00.000 --> 00:02.000
Ignored

cue-1
00:01.000 --> 00:03.000 align:start
<v Ada Lovelace>Plain words
<00:01.500><c.green>tagged words &amp; more</c></v>

00:00:02.500 --> 00:00:04.000
<v Ada Lovelace>tagged words &amp; more continue</v>

00:03.000 --> 00:04.500
<v Grace Hopper>continue</v>

00:05.900 --> 00:06.000
<v Ada Lovelace>continue briefly</v>

00:12.000 --> 00:13.000
<v Ada Lovelace>Plain words tagged words &amp; more</v>
""")
        result = parse_vtt(source)
        self.assertEqual([cue['seconds'] for cue in result], [1, 2.5, 3, 5.9, 12])
        self.assertEqual([cue['text'] for cue in result], [
            'Ada Lovelace: Plain words tagged words & more', 'Ada Lovelace: continue',
            'Grace Hopper: continue', 'Ada Lovelace: briefly',
            'Ada Lovelace: Plain words tagged words & more',
        ])
        self.assertEqual(result[0]['speaker'], 'Ada Lovelace')

    def test_mixed_untagged_lines_and_two_speakers_in_one_cue(self):
        source = self.write('mixed.vtt', """WEBVTT

00:00.000 --> 00:03.000
Plain visible text
<c>also tagged</c>

00:04.000 --> 00:06.000
<v First>Same words</v>
<v Second>Same words</v>
""")
        self.assertEqual([cue['text'] for cue in parse_vtt(source)], [
            'Plain visible text also tagged', 'First: Same words', 'Second: Same words'])

    def test_same_speaker_phrase_is_retained_after_eleven_seconds(self):
        source = self.write('repeat.vtt', """WEBVTT

00:01.000 --> 00:02.000
<v Ada>Still here</v>

00:12.000 --> 00:13.000
<v Ada>Still here</v>
""")
        self.assertEqual([cue['seconds'] for cue in parse_vtt(source)], [1, 12])

    def test_json3_autodetection_slice_bounds_and_source_origin(self):
        source = self.write('unlabelled.txt', '\ufeff' + json.dumps({'events': [
            {'tStartMs': 0, 'dDurationMs': 1500, 'segs': [{'utf8': 'Before'}]},
            {'tStartMs': 1500, 'dDurationMs': 2000, 'segs': [{'utf8': 'Carry'}, {'utf8': '\nα & β'}]},
            {'tStartMs': 3000, 'dDurationMs': 2000, 'segs': [{'utf8': 'α & β continues'}]},
            {'tStartMs': 3500, 'dDurationMs': 100},
            {'tStartMs': 4000, 'dDurationMs': 2000, 'segs': [{'utf8': 'Past chapter'}]},
        ]}))
        result = cli('clean_vtt.py', source, '--start', 2, '--end', 4, '--source-origin', 3600,
                     '--format', 'json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), [
            {'seconds': 3602, 'timestamp': '01:00:02', 'text': 'Carry α & β'},
            {'seconds': 3603, 'timestamp': '01:00:03', 'text': 'continues'},
        ])
        self.assertNotEqual(cli('clean_vtt.py', source, '--start', 4, '--end', 4).returncode, 0)


class LessonLintTests(FileTests):
    def test_all_blocking_checks(self):
        source = self.write('lesson.md', r"""# Lesson

Use $\frac{x^2}{y_1}$ and $alpha = beta$. [NEW: verify]
Retained ~~deleted~~ text and `<details>` show the issue.
- Unordered item

A second paragraph.
1. Ordered item

Claim.[9]

![Alternative text](figure.png)

C:\Users\Example and F:\data and file:///private/folder
d1_p01.mp4 then clean_vtt.py

## Sources

[1] An unused definition.
""")
        result = cli('lint_lesson.py', source, '--json')
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual({issue['code'] for issue in report['issues'] if issue['severity'] == 'error'}, {
            'raw_math', 'new_tag', 'strikethrough', 'backticked_html', 'collapsed_list',
            'broken_citation', 'orphan_source', 'uncaptioned_image', 'pipeline_leakage',
        })
        codes = [issue['code'] for issue in report['issues']]
        self.assertEqual(codes.count('collapsed_list'), 2)
        self.assertEqual(codes.count('pipeline_leakage'), 2)

    def test_warnings_are_optional_until_strict(self):
        source = self.write('review.md', """# Review

The behaviour and behavior match at `00:01:30` and 00:01:40.
The first result [1]. The second result.[3]

## Sources

- [1] First reference.
- [3] Second reference.
""")
        result = cli('lint_lesson.py', source, '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report['errors'], 0)
        self.assertEqual({issue['code'] for issue in report['issues']}, {
            'noncontiguous_source_ids', 'mixed_timestamps', 'mixed_citation_punctuation',
            'mixed_spelling', 'missing_retrieval_checks',
        })
        self.assertEqual(cli('lint_lesson.py', source, '--strict').returncode, 1)
        empty = self.write('original.md', '# Original example\n\nNo external claims.\n')
        self.assertIn('missing_source_ids', cli('lint_lesson.py', empty, '--json').stdout)

    def test_clean_coursebook_with_captioned_figure_currency_and_shared_sources(self):
        check = '<details><summary>Check your answer</summary>\n\nApply the idea.\n\n</details>'
        chapter = self.write('chapter 1.md', f"""# Cost

The sample cost $50 or $1,000 and used the published approach [1].

![The two charges](charges.png)

*The chart compares the two charges.*

{check}

~~~md
[NEW: This is a literal example in a fenced block.]
~~~
""")
        reference = self.write('chapter 2.md', f"""# Application

The corrected reading follows the cited method [1].

{check}

## Sources

[1] A supporting reference.
""")
        result = cli('lint_lesson.py', chapter, reference, '--json', '--strict')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout), {'errors': 0, 'warnings': 0, 'issues': []})

    def test_detects_style_drift_across_chapters_and_display_math(self):
        check = '<details><summary>Apply the finding</summary>Answer.</details>'
        chapter = self.write('first.md', f"""# First

The behaviour at `00:01:30` follows the evidence [1].

{check}
""")
        references = self.write('second.md', f"""# Second

The behavior at 00:01:40 supports this finding.[1]

$$
alpha = beta
$$

{check}

## Sources

[1] Evidence.
""")
        result = cli('lint_lesson.py', chapter, references, '--json')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual({issue['code'] for issue in json.loads(result.stdout)['issues']},
                         {'mixed_timestamps', 'mixed_spelling', 'mixed_citation_punctuation', 'raw_math'})


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
class MediaToolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix='lesson media ')
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.media = cls.root / 'lesson with scenes.mp4'
        luma = 'if(lt(T,2),16,if(lt(T,4),235,if(lt(T,6),16,if(lt(T,8),235,30))))'
        subprocess.run(
            ['ffmpeg', '-v', 'error', '-nostdin',
             '-f', 'lavfi', '-i', f"nullsrc=s=96x64:r=10:d=28,geq=lum='{luma}':cb=128:cr=128",
             '-f', 'lavfi', '-i', r'sine=duration=28,volume=0:enable=between(t\,10\,26)',
             '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(cls.media)],
            capture_output=True, check=True, timeout=40,
        )
        cls.source_hash = hashlib.sha256(cls.media.read_bytes()).hexdigest()
        cls.source_mtime = cls.media.stat().st_mtime_ns

    def tearDown(self):
        self.assertEqual(hashlib.sha256(self.media.read_bytes()).hexdigest(), self.source_hash)
        self.assertEqual(self.media.stat().st_mtime_ns, self.source_mtime)

    def test_mapper_finds_silence_clusters_and_overlapping_packets(self):
        path = self.root / 'mapped timeline.json'
        args = [self.media, '--output', path, '--packet-duration', 3, '--overlap', .5]
        result = cli('map_timeline.py', *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        original = path.read_bytes()
        report = json.loads(original)
        self.assertEqual(report['duration_seconds'], 28)
        self.assertEqual(len(report['silent_breaks']), 1)
        pause = report['silent_breaks'][0]
        self.assertAlmostEqual(pause['start'], 10, delta=.15)
        self.assertAlmostEqual(pause['end'], 26, delta=.15)
        self.assertAlmostEqual(pause['duration'], 16, delta=.15)
        self.assertEqual(len(report['active_segments']), 2)
        self.assertEqual(report['scene_changes'], [2, 4, 6, 8])
        self.assertEqual(report['high_activity_windows'], [
            {'start': 1, 'end': 9, 'duration': 8, 'scene_change_count': 4}])
        packets = report['packets']
        self.assertEqual({packet['mode'] for packet in packets}, {'native_video', 'audio_plus_keyframes'})
        self.assertTrue(all(0 < packet['duration'] <= 3 for packet in packets))
        self.assertEqual(packets[1]['start'], packets[0]['end'] - .5)
        self.assertEqual(packets[-1]['start'], pause['end'])
        # Existing manifest path must be protected against silent overwrite.
        self.assertEqual(cli('map_timeline.py', *args).returncode, 1)
        self.assertEqual(path.read_bytes(), original)

    def test_mapper_preserves_silent_visual_demonstration(self):
        silent_demo = self.root / 'silent demo.mp4'
        luma = 'if(lt(T,16),16,if(lt(T,18),235,if(lt(T,20),16,if(lt(T,22),235,30))))'
        subprocess.run(
            ['ffmpeg', '-v', 'error', '-nostdin',
             '-f', 'lavfi', '-i', f"nullsrc=s=96x64:r=10:d=34,geq=lum='{luma}':cb=128:cr=128",
             '-f', 'lavfi', '-i', r'sine=duration=34,volume=0:enable=between(t\,10\,30)',
             '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(silent_demo)],
            capture_output=True, check=True, timeout=40,
        )
        report = map_timeline(silent_demo, min_silence=15, packet_duration=20, overlap=0)
        self.assertTrue(report['high_activity_windows'])
        native_packets = [p for p in report['packets'] if p['mode'] == 'native_video']
        self.assertTrue(any(p['start'] <= 16 and p['end'] >= 22 for p in native_packets), report)

    def test_mapper_skip_scene_and_custom_silence_duration(self):
        report = map_timeline(self.media, min_silence=16.5, skip_scene=True)
        self.assertEqual(report['silent_breaks'], [])
        self.assertEqual(report['scene_changes'], [])
        self.assertEqual(report['high_activity_windows'], [])
        self.assertEqual(report['packets'], [
            {'start': 0, 'end': 28, 'duration': 28, 'mode': 'audio_plus_keyframes'}])

    def test_mapper_rejects_reference_inputs_and_output_aliases(self):
        disguised = self.root / 'disguised.mp4'
        disguised.write_text(f"ffconcat version 1.0\nfile '{self.media.name}'\n", encoding='utf-8')
        output = self.root / 'rejected.json'
        self.assertEqual(cli('map_timeline.py', disguised, '--output', output).returncode, 1)
        self.assertFalse(output.exists())
        alias = self.root / 'media alias.json'
        alias.hardlink_to(self.media)
        self.assertEqual(cli('map_timeline.py', self.media, '--output', alias).returncode, 1)
        self.assertEqual(hashlib.sha256(alias.read_bytes()).hexdigest(), self.source_hash)

    def test_capture_scene_bounds_deduplication_gap_and_frame_limit(self):
        for name, options, expected in (
            ('deduplicated', ['--min-gap', 0, '--end', 9], [2, 4, 8]),
            ('gap', ['--min-gap', 2.5, '--end', 8], [2]),
            ('limited', ['--min-gap', 0, '--max-frames', 1], [2]),
            ('bounded', ['--start', 8, '--end', 9], [8]),
            ('empty', ['--start', 11, '--end', 14], []),
        ):
            with self.subTest(name=name):
                output = self.root / name
                result = cli('capture_frames.py', self.media, '--scene-threshold', .30, '--start', 1,
                             '--source-origin', 100, '--output', output, '--reason', 'Inspect transitions',
                             *options)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                receipt = json.loads((output / 'capture.json').read_text(encoding='utf-8'))
                self.assertTrue(receipt['source_size_mtime_unchanged'])
                self.assertEqual([frame['requested_local_seconds'] for frame in receipt['frames']], expected)
                self.assertEqual([frame['requested_source_seconds'] for frame in receipt['frames']],
                                 [100 + second for second in expected])
                self.assertEqual(len(list(output.glob('*.png'))), len(expected))

    def test_batch_slices_mapper_packets_and_keeps_source_origin(self):
        manifest = self.root / 'batch manifest.json'
        data = map_timeline(self.media, packet_duration=6, overlap=.5, skip_scene=True)
        manifest.write_text(json.dumps(data), encoding='utf-8')
        # Mode-aware default emits .wav for audio_plus_keyframes packets.
        auto_out = self.root / 'auto batch'
        auto_receipt = self.root / 'auto receipt.json'
        auto_res = cli('slice_clip.py', self.media, '--batch-manifest', manifest, '--output-dir',
                       auto_out, '--workers', 2, '--overlap', 1, '--receipt', auto_receipt, '--source-origin', 100)
        self.assertEqual(auto_res.returncode, 0, auto_res.stdout + auto_res.stderr)
        auto_report = json.loads(auto_receipt.read_text(encoding='utf-8'))
        self.assertEqual(auto_report['status'], 'sliced_batch_ready')
        self.assertTrue((auto_out / 'packet-001.wav').exists())
        self.assertEqual(auto_report['packets'][0]['recommended_mode'], 'audio_plus_keyframes')

        # --force-video encodes all packets as .mp4.
        output = self.root / 'video batch'
        receipt = self.root / 'batch receipt.json'
        result = cli('slice_clip.py', self.media, '--batch-manifest', manifest, '--output-dir',
                     output, '--workers', 2, '--overlap', 1, '--receipt', receipt, '--source-origin', 100,
                     '--force-video')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(receipt.read_text(encoding='utf-8'))
        self.assertEqual(report['status'], 'sliced_batch_ready')
        packets = report['packets']
        self.assertEqual(len(packets), 3)
        self.assertEqual(packets[1]['requested_start_seconds'], 5)
        self.assertEqual(packets[2]['requested_start_seconds'], data['packets'][2]['start'])
        for index, packet in enumerate(packets, 1):
            path = output / f'packet-{index:03d}.mp4'
            self.assertEqual(packet['sha256'], hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertEqual(packet['recommended_mode'], 'audio_plus_keyframes')
            self.assertEqual(packet['source_origin_seconds'], 100 + packet['requested_start_seconds'])
            self.assertIn('decoded trimming', packet['timing_note'])
            self.assertNotIn('approximate', packet['timestamp_mapping'])
        retry = cli('slice_clip.py', self.media, '--manifest', manifest, '--output-dir', output, '--force-video')
        self.assertEqual(retry.returncode, 1)
        self.assertIn('Existing packet is protected', retry.stderr)

    def test_audio_batch_passes_the_source_ready_cli(self):
        manifest = self.root / 'audio manifest.json'
        manifest.write_text(json.dumps({'packets': [{'start': 1, 'end': 3}]}), encoding='utf-8')
        output = self.root / 'audio batch'
        result = cli('slice_clip.py', self.media, '--manifest', manifest, '--output-dir',
                     output, '--audio-only')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        path = output / 'packet-001.wav'
        result = cli('source_ready.py', path, '--audio-only', '--duration', 2,
                     '--receipt', output / 'ready.json')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report['decoded_end_seconds'], {'audio': 2})
        self.assertEqual(report['sha256'], hashlib.sha256(path.read_bytes()).hexdigest())

    def test_two_stage_video_seek_reencodes_from_requested_frame(self):
        path = self.root / 'late seek.mp4'
        result = cli('slice_clip.py', self.media, '--start', 8, '--duration', 1, '--output', path)
        self.assertEqual(result.returncode, 0, result.stderr)
        first_frame = subprocess.run(
            ['ffmpeg', '-v', 'error', '-nostdin', '-i', str(path), '-frames:v', '1',
             '-pix_fmt', 'yuv420p', '-f', 'rawvideo', '-'],
            capture_output=True, check=True, timeout=20,
        )
        self.assertAlmostEqual(first_frame.stdout[0], 30, delta=5)


class SkillAndReaderParityTests(unittest.TestCase):
    def test_skill_frontmatter_yaml_and_multiline_sources(self):
        skill_text = (Path(__file__).resolve().parent.parent / 'SKILL.md').read_text(encoding='utf-8')
        frontmatter = skill_text.split('---', 2)[1]
        # Verify quoted compatibility line avoids unquoted YAML mapping-in-scalar syntax error
        compat_line = next(l for l in frontmatter.splitlines() if l.startswith('compatibility:'))
        self.assertTrue(compat_line.split(':', 1)[1].strip().startswith('"'))
        try:
            import yaml
            parsed = yaml.safe_load(frontmatter)
            self.assertEqual(parsed['name'], 'learn-from-youtube')
        except ImportError:
            pass
        try:
            import render_lesson
            from bs4 import BeautifulSoup
        except ImportError:
            self.skipTest('Reader dependencies unavailable in this interpreter')
        with tempfile.TemporaryDirectory() as tmp:
            md = Path(tmp) / 'lesson.md'
            out = Path(tmp) / 'lesson.html'
            md.write_text(
                '# Demo\n\n## Section\n\nClaims [1][2][3].\n\n## Sources\n\n'
                '[1] https://example.org/a — Alpha\n'
                '[2] https://example.org/b — Beta\n'
                '[3] https://example.org/c — Gamma\n',
                encoding='utf-8',
            )
            render_lesson.render(md, out)
            soup = BeautifulSoup(out.read_text(encoding='utf-8'), 'html.parser')
            for idx in ('1', '2', '3'):
                self.assertIsNotNone(soup.find(id=f'source-{idx}'), f'Missing #source-{idx}')
            self.assertEqual(len(soup.select('a.citation')), 3)


if __name__ == '__main__':
    unittest.main(verbosity=2)
