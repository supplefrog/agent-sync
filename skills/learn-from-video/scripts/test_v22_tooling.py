"""Offline regressions for v2.2 extraction and editorial linting."""

import hashlib
import json
from pathlib import Path
import re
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
        # JSON3 auto-caption events overlap in duration by design and never duplicate rolling lines,
        # so overlapping genuine repetition is preserved verbatim.
        self.assertEqual(json.loads(result.stdout), [
            {'seconds': 3602, 'timestamp': '01:00:02', 'text': 'Carry α & β'},
            {'seconds': 3603, 'timestamp': '01:00:03', 'text': 'α & β continues'},
        ])
        self.assertNotEqual(cli('clean_vtt.py', source, '--start', 4, '--end', 4).returncode, 0)

    def test_preserves_genuine_non_overlapping_repetition_and_entities(self):
        # Styled WebVTT (<c.important>) without inline timestamps must NOT trigger rolling dedup.
        authored_vtt = self.write('authored.vtt', """WEBVTT

0:00:01.000 --> 0:00:02.000
<c.important>No.</c>

0:00:02.500 --> 0:00:03.500
<c.important>No.</c>
""")
        self.assertEqual([c['text'] for c in parse_vtt(authored_vtt)], ['No.', 'No.'])

        # Overlapping YouTube auto-caption JSON3 events preserve repeated speech verbatim.
        json3 = self.write('authored.json3', json.dumps({'events': [
            {'segs': [{'utf8': 'Missing timestamp should be skipped safely'}]},
            {'tStartMs': 1000, 'dDurationMs': 2500, 'segs': [{'utf8': 'repeat after me one two three'}]},
            {'tStartMs': 2200, 'dDurationMs': 2000, 'segs': [{'utf8': 'one two three &amp; good'}]},
            {'tStartMs': 3500, 'dDurationMs': 1500, 'segs': [{'utf8': 'I said that'}]},
            {'tStartMs': 4200, 'dDurationMs': 1500, 'segs': [{'utf8': 'that matters'}]},
        ]}))
        self.assertEqual([c['text'] for c in parse_vtt(json3)], [
            'repeat after me one two three',
            'one two three & good',
            'I said that',
            'that matters',
        ])

        # Rolling state from an earlier inline-timed cue must NOT propagate across unrelated cues.
        mixed_rolling = self.write('non_latching.vtt', """WEBVTT

00:00.000 --> 00:01.000
Intro <00:00.500>line

00:02.000 --> 00:03.000
First statement. Yes

00:04.000 --> 00:05.000
Yes indeed.
""")
        self.assertEqual([c['text'] for c in parse_vtt(mixed_rolling)], [
            'Intro line', 'First statement. Yes', 'Yes indeed.',
        ])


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

    def test_references_heading_tech_code_mathml_and_expanded_lint_checks(self):
        tech = self.write('tech.md', """---
lang: en
---
# Generics and Shell

Use `Vec<T>`, `Promise<void>`, `<div>`, `$a+$b`, and `${A}_${B}` at `01:02:03` [1].
See [2024](https://example.org/2024) and equation <math><mfrac><mi>a</mi><mi>b</mi></mfrac></math>.

![Frame state](frames/frame-001.png)

*Relative deliverable figure links stay valid.*

```powershell
Get-ChildItem C:\\Users\\Public\\Logs
```

<details><summary>Check your answer</summary>

Apply the rule cleanly.

</details>

## Sources of error

Not a bibliography.

## References

[1] https://example.org/spec — Language specification
""")
        clean_res = cli('lint_lesson.py', tech, '--json', '--strict')
        self.assertEqual(clean_res.returncode, 0, clean_res.stdout + clean_res.stderr)
        self.assertEqual(json.loads(clean_res.stdout)['errors'], 0)

        broken = self.write('broken.md', """# One
# Two

## Repeated
## Repeated

See packet-001.mp4 and /home/me/clip.wav and frame-002.png and at 01:20 in the clip and extracted 12 frames.
Reversed range `00:05:00–00:03:00`.
<svg viewBox="0 0 10 10"><rect width="10" height="10"/></svg>
This lesson is for educational purposes only.
""")
        bad_res = cli('lint_lesson.py', broken, '--json')
        self.assertEqual(bad_res.returncode, 1)
        codes = {issue['code'] for issue in json.loads(bad_res.stdout)['issues']}
        self.assertTrue({
            'h1_count', 'duplicate_heading', 'pipeline_leakage',
            'malformed_timestamp_range', 'inline_svg', 'boilerplate_disclaimer',
        }.issubset(codes), codes)

    def test_r2_lint_parity_code_headings_svg_math_multichapter_and_ordered_sources(self):
        # 1. Code headings, backticked `<svg>`, backticked OS paths, bold `## **Sources**`, and multi-chapter sets pass.
        ch1 = self.write('ch01.md', """# Systems Course

## `join`

Never paste raw inline `<svg>` or edit `C:\\Windows\\System32\\drivers\\etc\\hosts` blindly [1].

## `split`

Compare paths such as `/home/alice/.ssh/config` safely.
""")
        ch2 = self.write('ch02.md', """## Chapter Two

Apply the rule cleanly [1].

<details><summary>Check your answer</summary>

Verified reasoning.

</details>
""")
        refs = self.write('refs.md', """## **Sources**

[1] https://example.org/manual — Manual
""")
        multi = cli('lint_lesson.py', ch1, ch2, refs, '--json', '--strict')
        self.assertEqual(multi.returncode, 0, multi.stdout + multi.stderr)
        self.assertEqual(json.loads(multi.stdout), {'errors': 0, 'warnings': 0, 'issues': []})

        # 2. Single-letter $x$, $$a$$, unsupported MathML, MathML href, and non-contiguous plain ordered sources fail.
        bad = self.write('r2_bad.md', """# Bad Parity

Let $x$ and $$a$$ be variables [1][3].
<math><maction><mi href="javascript:alert(1)">z</mi></maction></math>

## References

1. https://example.org/a — First
3. https://example.org/c — Third
""")
        bad_res = cli('lint_lesson.py', bad, '--json')
        self.assertEqual(bad_res.returncode, 1)
        bad_codes = {i['code'] for i in json.loads(bad_res.stdout)['issues'] if i['severity'] == 'error'}
        self.assertTrue({
            'raw_math', 'unsupported_mathml', 'unsafe_mathml_attr', 'noncontiguous_ordered_sources',
        }.issubset(bad_codes), bad_codes)

        # 3. Underscore code/plain headings and nested-bracket link labels pass; 2.-started <ol> and CDATA fail.
        r3_ok = self.write('r3_ok.md', """# Parity

## `get_user`

Read [See [2] for details](https://example.org/doc) [1].

## `getuser`

## foo_bar

## foobar

<details><summary>Check</summary>Answer.</details>

## Sources

[1] https://example.org/one — One
""")
        ok3 = cli('lint_lesson.py', r3_ok, '--json', '--strict')
        self.assertEqual(ok3.returncode, 0, ok3.stdout + ok3.stderr)

        r3_bad = self.write('r3_bad.md', """# Bad R3

Hello <![CDATA[><script>alert(1)</script>]]> world [2][3].

## Sources

2. https://example.org/two — Two
3. https://example.org/three — Three
""")
        bad3 = cli('lint_lesson.py', r3_bad, '--json')
        self.assertEqual(bad3.returncode, 1)
        bad3_codes = {i['code'] for i in json.loads(bad3.stdout)['issues'] if i['severity'] == 'error'}
        self.assertTrue({'raw_cdata', 'noncontiguous_ordered_sources'}.issubset(bad3_codes), bad3_codes)

        # 4. R4 parity: split ordered bibliography + PI/DOCTYPE fail lint; intraword __ and nested-bracket headings pass.
        r4_ok = self.write('r4_ok.md', """# Headings Parity

## foo__bar__baz

## foobarbaz

## [See [2] (note)](https://example.org/doc_(1))

Body text [1].

<details><summary>Check</summary>Answer.</details>

## Sources

1. https://example.org/one — One
""")
        ok4 = cli('lint_lesson.py', r4_ok, '--json', '--strict')
        self.assertEqual(ok4.returncode, 0, ok4.stdout + ok4.stderr)

        r4_bad = self.write('r4_bad.md', """# Bad R4

<?xml version="1.0"?>
<!DOCTYPE html>
Claims [1][2].

## Sources

1. https://example.org/one — First

Additional commentary splits the ordered list in Markdown:

2. https://example.org/two — Second
""")
        bad4 = cli('lint_lesson.py', r4_bad, '--json')
        self.assertEqual(bad4.returncode, 1)
        bad4_codes = {i['code'] for i in json.loads(bad4.stdout)['issues'] if i['severity'] == 'error'}
        self.assertTrue({'raw_xml_markup', 'noncontiguous_ordered_sources'}.issubset(bad4_codes), bad4_codes)

        # 5. R5 parity: fenced split, Unicode PI / <?= / <!ENTITY fail lint;
        # code-inside-link bibliography heading, lazy continuation in <ol>, and <figure> figcaption pass.
        r5_ok = self.write('r5_ok.md', """# R5 Parity

Claim [1][2].

<figure markdown="1">
![Diagram](fig.png)
<p>Auxiliary note.</p>
<figcaption>Visible figure caption.</figcaption>
</figure>

<details><summary>Check</summary>Answer.</details>

## [`Sources`](https://example.org/sources)

1. https://example.org/one — First
   lazy-adjacent line
continued on next line
2. https://example.org/two — Second
""")
        ok5 = cli('lint_lesson.py', r5_ok, '--json', '--strict')
        self.assertEqual(ok5.returncode, 0, ok5.stdout + ok5.stderr)

        r5_bad = self.write('r5_bad.md', """# Bad R5

<?échantillon value?>
<?= x ?>
<!ENTITY x "y">
Claims [1][2].

## Sources

1. https://example.org/one — First

```text
fence splits ordered list
```

2. https://example.org/two — Second
""")
        bad5 = cli('lint_lesson.py', r5_bad, '--json')
        self.assertEqual(bad5.returncode, 1)
        bad5_issues = [i for i in json.loads(bad5.stdout)['issues'] if i['severity'] == 'error']
        bad5_codes = {i['code'] for i in bad5_issues}
        self.assertTrue({'raw_xml_markup', 'noncontiguous_ordered_sources'}.issubset(bad5_codes), bad5_issues)
        self.assertEqual(sum(1 for i in bad5_issues if i['code'] == 'raw_xml_markup'), 3, bad5_issues)

        # 6. R6 parity: emphasis-wrapped link heading, multiline <figcaption>, 1-space fence-like continuation,
        # and [1]/continuation/[2] paragraphs pass; whitespace PI, 2-space split prose, and <figure> without markdown="1" fail.
        r6_ok = self.write('r6_ok.md', """# R6 Parity

Claims [1][2].

<figure markdown="1">
![Multiline diagram](fig.png)
<figcaption>
Caption text on its own line.
</figcaption>
</figure>

<details><summary>Check</summary>Answer.</details>

## *[Sources](https://example.org/src)*

1. https://example.org/one — First
 ```
2. https://example.org/two — Second
""")
        ok6 = cli('lint_lesson.py', r6_ok, '--json', '--strict')
        self.assertEqual(ok6.returncode, 0, ok6.stdout + ok6.stderr)

        r6_bad = self.write('r6_bad.md', """# Bad R6

Text <? spaced pi ?> here [1][2].

<figure>
![Literal markdown](fig.png)
<figcaption>Caption.</figcaption>
</figure>

## Sources

1. https://example.org/one — First

  Two-space indented prose splits ordered list in Python-Markdown.

2. https://example.org/two — Second
""")
        bad6 = cli('lint_lesson.py', r6_bad, '--json')
        self.assertEqual(bad6.returncode, 1)
        bad6_codes = {i['code'] for i in json.loads(bad6.stdout)['issues'] if i['severity'] == 'error'}
        self.assertTrue({
            'raw_xml_markup', 'raw_md_in_html_figure', 'noncontiguous_ordered_sources',
        }.issubset(bad6_codes), bad6_codes)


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
        # Scene mode now seeds the opening visual state at --start, settles by 0.5s, records returns in
        # slide_timeline, flags truncation honestly, and refuses silent 0-frame success when seeding is off.
        out_dedup = self.root / 'deduplicated'
        res = cli('capture_frames.py', self.media, '--scene-threshold', .30, '--start', 1, '--end', 9,
                  '--min-gap', 0, '--source-origin', 100, '--output', out_dedup, '--reason', 'Inspect transitions')
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        receipt = json.loads((out_dedup / 'capture.json').read_text(encoding='utf-8'))
        self.assertTrue(receipt['source_size_mtime_unchanged'])
        self.assertFalse(receipt['truncated'])
        # Opener at --start=1 is captured immediately at 1.0 (not settled past), while transition cuts settle +0.5s.
        self.assertEqual([f['requested_local_seconds'] for f in receipt['frames']], [1.0, 2.5, 8.5])
        self.assertEqual([f['requested_source_seconds'] for f in receipt['frames']], [101.0, 102.5, 108.5])
        self.assertEqual(len(list(out_dedup.glob('*.png'))), 3)
        # Slide returns at 4s (back to luma=16) and 6s (back to luma=235) are recorded in slide_timeline!
        returns = [entry for entry in receipt['slide_timeline'] if entry['is_return']]
        self.assertEqual(len(returns), 2, receipt['slide_timeline'])

        # Static single-slide window captures the opening visible slide instead of 0 frames.
        out_static = self.root / 'static_slide'
        res_static = cli('capture_frames.py', self.media, '--scene-threshold', .30, '--start', 11, '--end', 14,
                         '--output', out_static, '--reason', 'Static slide check')
        self.assertEqual(res_static.returncode, 0, res_static.stdout + res_static.stderr)
        static_receipt = json.loads((out_static / 'capture.json').read_text(encoding='utf-8'))
        self.assertEqual(len(static_receipt['frames']), 1)

        # Explicitly disabling start seeding on a static window fails loudly instead of exiting 0 with [].
        out_noseed = self.root / 'no_seed_empty'
        res_noseed = cli('capture_frames.py', self.media, '--scene-threshold', .30, '--start', 11, '--end', 14,
                         '--no-seed-start', '--output', out_noseed, '--reason', 'Expect failure on zero frames')
        self.assertEqual(res_noseed.returncode, 1)

        # Frame limit sets truncated=True and scanned_until_seconds honestly.
        out_lim = self.root / 'limited'
        res_lim = cli('capture_frames.py', self.media, '--scene-threshold', .30, '--start', 1, '--end', 9,
                      '--min-gap', 0, '--max-frames', 1, '--output', out_lim, '--reason', 'Limit check')
        self.assertEqual(res_lim.returncode, 0, res_lim.stdout + res_lim.stderr)
        lim_receipt = json.loads((out_lim / 'capture.json').read_text(encoding='utf-8'))
        self.assertTrue(lim_receipt['truncated'])
        self.assertEqual(len(lim_receipt['frames']), 1)
        self.assertLess(lim_receipt['scanned_until_seconds'], 9.0)

    def test_mpegts_offset_scenes_silent_slides_video_only_typing_and_one_command_middle_tier(self):
        # 1. MPEG-TS with non-zero -output_ts_offset 50 detects transitions accurately without drift.
        ts_path = self.root / 'offset.ts'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin', '-i', str(self.media),
            '-t', '10', '-c:v', 'libx264', '-c:a', 'aac',
            '-f', 'mpegts', '-output_ts_offset', '50', '-y', str(ts_path),
        ], check=True, timeout=40)
        from capture_frames import scene_seconds
        ts_scenes = scene_seconds(ts_path, 0.30, start=3.0, end=10.0, sample_fps=1.0)
        self.assertEqual(len(ts_scenes), 3, ts_scenes)
        for got, want in zip(ts_scenes, (4.0, 6.0, 8.0)):
            self.assertAlmostEqual(got, want, delta=0.25)

        # 2. Silent 18s 3-slide video never returns empty packets and covers [0, 18].
        silent_slides = self.root / 'silent_slides.mp4'
        luma3 = 'if(lt(T,6),16,if(lt(T,12),128,235))'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', f"nullsrc=s=96x64:r=10:d=18,geq=lum='{luma3}':cb=128:cr=128",
            '-f', 'lavfi', '-i', 'anullsrc=r=16000:cl=mono', '-t', '18',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-y', str(silent_slides),
        ], check=True, timeout=40)
        srep = map_timeline(silent_slides, min_silence=15, packet_duration=30, overlap=0)
        self.assertTrue(srep['packets'], srep)
        self.assertEqual(srep['packets'][0]['mode'], 'native_video')
        self.assertEqual(srep['packets'][0]['start'], 0)
        self.assertAlmostEqual(srep['packets'][-1]['end'], 18, delta=0.2)

        # 3. Video-only recording (no audio track) never assigns audio_plus_keyframes and slices cleanly.
        vid_only = self.root / 'video_only.mp4'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'color=c=black:s=96x64:r=10:d=6',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-y', str(vid_only),
        ], check=True, timeout=30)
        vrep = map_timeline(vid_only, packet_duration=10, overlap=0)
        self.assertFalse(vrep['streams']['has_audio'])
        self.assertTrue(all(p['mode'] == 'native_video' for p in vrep['packets']), vrep)

        # 4. Low-scene-score continuous typing/cursor motion is promoted to native_video by freezedetect.
        typing = self.root / 'typing_demo.mp4'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=10:duration=8',
            '-f', 'lavfi', '-i', 'sine=duration=8',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-y', str(typing),
        ], check=True, timeout=30)
        trep = map_timeline(typing, packet_duration=20, overlap=0)
        self.assertTrue(trep['motion_windows'], trep)
        self.assertTrue(any(p['mode'] == 'native_video' for p in trep['packets']), trep)

        # 5. One-command middle tier (--with-keyframes --audio-ext .m4a) + empty/non-contiguous manifest rejection.
        mt_manifest = self.root / 'mt-manifest.json'
        mt_data = map_timeline(self.media, packet_duration=10, overlap=1)
        mt_manifest.write_text(json.dumps(mt_data), encoding='utf-8')
        mt_out = self.root / 'mt-batch'
        mt_receipt = self.root / 'mt-receipt.json'
        mt_res = cli('slice_clip.py', self.media, '--batch-manifest', mt_manifest, '--output-dir', mt_out,
                     '--with-keyframes', '--audio-ext', '.m4a', '--receipt', mt_receipt)
        self.assertEqual(mt_res.returncode, 0, mt_res.stdout + mt_res.stderr)
        mt_rep = json.loads(mt_receipt.read_text(encoding='utf-8'))
        self.assertEqual(mt_rep['status'], 'sliced_batch_ready')
        audio_packets = [p for p in mt_rep['packets'] if p.get('recommended_mode') == 'audio_plus_keyframes']
        self.assertTrue(audio_packets, mt_rep)
        self.assertTrue(all(p['output'].endswith('.m4a') and p['keyframes']['frame_count'] >= 1 for p in audio_packets))

        empty_manifest = self.root / 'empty.json'
        empty_manifest.write_text(json.dumps({'packets': []}), encoding='utf-8')
        self.assertEqual(cli('slice_clip.py', self.media, '--batch-manifest', empty_manifest,
                             '--output-dir', self.root / 'empty-out').returncode, 1)

        gapped_manifest = self.root / 'gapped.json'
        gapped_manifest.write_text(json.dumps({'duration_seconds': 28, 'packets': [{'start': 0, 'end': 5}]}), encoding='utf-8')
        self.assertEqual(cli('slice_clip.py', self.media, '--batch-manifest', gapped_manifest,
                             '--output-dir', self.root / 'gapped-out').returncode, 1)

    def test_r2_settled_bursts_long_gop_mpegts_stream_clock_and_precision_coverage(self):
        # 1. Burst collapse keeps the LAST settled slide and opener does NOT suppress a cut at 1s.
        # Fixture: black 0-1s (luma 16), mid-gray 1-8s (luma 120), white flash 8-9s (235),
        # black flash 9-10s (16), bright-gray settled slide 10-16s (190).
        burst_vid = self.root / 'bursts.mp4'
        luma_b = 'if(lt(T,1),16,if(lt(T,8),120,if(lt(T,9),235,if(lt(T,10),16,190))))'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', f"nullsrc=s=96x64:r=10:d=16,geq=lum='{luma_b}':cb=128:cr=128",
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-y', str(burst_vid),
        ], check=True, timeout=40)
        bout = self.root / 'burst_frames'
        bres = cli('capture_frames.py', burst_vid, '--scene-threshold', 0.25, '--min-gap', 3.0,
                   '--output', bout, '--reason', 'Verify settled slide capture')
        self.assertEqual(bres.returncode, 0, bres.stdout + bres.stderr)
        brec = json.loads((bout / 'capture.json').read_text(encoding='utf-8'))
        # Must capture opener (0-1s), settled mid-gray (1-8s), AND settled bright-gray (10-16s) — NOT miss 1s or 10s!
        starts = [f['state_start_local_seconds'] for f in brec['frames']]
        self.assertEqual(len(starts), 3, brec)
        self.assertAlmostEqual(starts[0], 0.0, delta=0.2)
        self.assertAlmostEqual(starts[1], 1.0, delta=0.2)
        self.assertAlmostEqual(starts[2], 10.0, delta=0.2)
        self.assertTrue(brec['omitted_candidates'], brec)

        # 2. Long-GOP MPEG-TS (keyframes >15s apart): slice retains video, capture gets right frame, scene_seconds finds t=25.
        lgop_ts = self.root / 'long_gop.ts'
        luma_ts = 'if(lt(T,5),16,if(lt(T,25),180,74))'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', f"nullsrc=s=96x64:r=10:d=30,geq=lum='{luma_ts}':cb=128:cr=128",
            '-f', 'lavfi', '-i', 'sine=duration=30',
            '-c:v', 'libx264', '-g', '250', '-pix_fmt', 'yuv420p', '-c:a', 'aac',
            '-f', 'mpegts', '-y', str(lgop_ts),
        ], check=True, timeout=40)
        from capture_frames import scene_seconds
        from slice_clip import slice_media
        ts_slice = self.root / 'ts_slice.mp4'
        sres = slice_media(lgop_ts, ts_slice, start=12.0, duration=2.0)
        self.assertIsNotNone(sres['video'], sres)
        found_ts = scene_seconds(lgop_ts, 0.25, start=12.0, end=30.0, sample_fps=1.0)
        self.assertTrue(any(abs(t - 25.0) <= 0.5 for t in found_ts), found_ts)
        ts_frames = self.root / 'ts_frames'
        cres = cli('capture_frames.py', lgop_ts, '--times', 12.0, '--output', ts_frames, '--reason', 'Long-GOP TS check')
        self.assertEqual(cres.returncode, 0, cres.stdout + cres.stderr)
        from PIL import Image
        with Image.open(ts_frames / 'frame-001.png') as im:
            luma_px = im.convert('L').getpixel((48, 32))
        self.assertAlmostEqual(luma_px, 180, delta=10)

        # 3. Late-starting video stream (start_time=5s on container clock, cut at container t=13s -> reports ~13s).
        late_mkv = self.root / 'late_clock.mkv'
        luma_late = 'if(lt(T,8),16,235)'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-itsoffset', '5.0', '-f', 'lavfi', '-i', f"nullsrc=s=96x64:r=10:d=12,geq=lum='{luma_late}':cb=128:cr=128",
            '-f', 'lavfi', '-i', 'sine=duration=17',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'pcm_s16le', '-y', str(late_mkv),
        ], check=True, timeout=40)
        late_cuts = scene_seconds(late_mkv, 0.30, start=0.0, end=17.0, sample_fps=1.0)
        self.assertTrue(any(abs(t - 13.0) <= 0.5 for t in late_cuts), late_cuts)

        # 4. Short audio stream (5s audio in 12s video): requesting 10s audio slice must fail, not report ready!
        short_audio = self.root / 'short_audio.mkv'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'testsrc2=size=96x64:r=10:duration=12',
            '-f', 'lavfi', '-i', 'sine=duration=5',
            '-c:v', 'libx264', '-c:a', 'pcm_s16le', '-y', str(short_audio),
        ], check=True, timeout=40)
        with self.assertRaises(ValueError):
            slice_media(short_audio, self.root / 'short_fail.wav', start=0.0, duration=10.0, audio_only=True)

        # 5. Sub-50ms gap accounting & --skip-scene honest skipped_spans reason.
        tail_wav = self.root / 'tail_30ms.wav'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', r'sine=duration=1.03,volume=0:enable=between(t\,1.0\,1.03)',
            '-y', str(tail_wav),
        ], check=True, timeout=20)
        wrep = map_timeline(tail_wav, min_silence=0.02, packet_duration=10, overlap=0)
        covered_end = max([*(p['end'] for p in wrep['packets']), *(s['end'] for s in wrep['skipped_spans'])])
        self.assertAlmostEqual(covered_end, wrep['duration_seconds'], delta=1e-4)

        unscanned = map_timeline(self.media, min_silence=15, skip_scene=True)
        self.assertTrue(unscanned['skipped_spans'], unscanned)
        self.assertEqual(unscanned['skipped_spans'][0]['reason'], 'silence_visuals_not_scanned')

    def test_r3_asymmetric_streams_color_dedup_short_opener_and_tight_coverage(self):
        from slice_clip import slice_batch

        # 1. Audio outlasts video (5s moving video + 9s audio): map_timeline -> slice_batch succeeds!
        av_tail = self.root / 'audio_outlasts_video.mp4'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'testsrc2=size=96x64:rate=10:duration=5',
            '-f', 'lavfi', '-i', 'sine=duration=9',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-y', str(av_tail),
        ], check=True, timeout=40)
        av_man = self.root / 'av_tail.json'
        av_data = map_timeline(av_tail, packet_duration=4, overlap=0.5)
        av_man.write_text(json.dumps(av_data), encoding='utf-8')
        av_batch = slice_batch(av_tail, av_man, self.root / 'av_tail_out', workers=2, with_keyframes=True)
        self.assertEqual(av_batch['status'], 'sliced_batch_ready', av_batch)

        # 2. Short audio in Matroska (12s video + 5s audio, duration only in tags.DURATION): map_timeline -> slice_batch succeeds!
        short_mkv = self.root / 'short_audio_r3.mkv'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'color=c=black:s=96x64:r=10:d=12',
            '-f', 'lavfi', '-i', 'sine=duration=5',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'pcm_s16le', '-y', str(short_mkv),
        ], check=True, timeout=40)
        mkv_data = map_timeline(short_mkv, packet_duration=15, overlap=0)
        self.assertLessEqual(mkv_data['streams']['audio_duration_seconds'], 5.2)
        mkv_man = self.root / 'short_mkv.json'
        mkv_man.write_text(json.dumps(mkv_data), encoding='utf-8')
        mkv_batch = slice_batch(short_mkv, mkv_man, self.root / 'short_mkv_out', workers=2)
        self.assertEqual(mkv_batch['status'], 'sliced_batch_ready', mkv_batch)

        # 3. Late-starting audio MP4 (5s offset in 10s video): map_timeline -> slice_batch succeeds!
        late_aud = self.root / 'late_audio.mp4'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'color=c=gray:s=96x64:r=10:d=10',
            '-itsoffset', '5.0', '-f', 'lavfi', '-i', 'sine=duration=5',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-y', str(late_aud),
        ], check=True, timeout=40)
        la_data = map_timeline(late_aud, packet_duration=12, overlap=0)
        la_man = self.root / 'late_aud.json'
        la_man.write_text(json.dumps(la_data), encoding='utf-8')
        la_batch = slice_batch(late_aud, la_man, self.root / 'late_aud_out', workers=2)
        self.assertEqual(la_batch['status'], 'sliced_batch_ready', la_batch)

        # 4. Standard 10.03s MP4 EOF mux skew does not block map_timeline -> slice_batch.
        skew_mp4 = self.root / 'eof_skew.mp4'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'color=c=black:s=96x64:r=10:d=10.1',
            '-f', 'lavfi', '-i', 'sine=duration=10.03',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-y', str(skew_mp4),
        ], check=True, timeout=40)
        sk_data = map_timeline(skew_mp4, packet_duration=10, overlap=0, skip_scene=True)
        sk_man = self.root / 'skew.json'
        sk_man.write_text(json.dumps(sk_data), encoding='utf-8')
        sk_batch = slice_batch(skew_mp4, sk_man, self.root / 'skew_out', workers=2)
        self.assertEqual(sk_batch['status'], 'sliced_batch_ready', sk_batch)

        # 5. Missing 0.5s tail in manifest is rejected by strict coverage check.
        tail_gap = self.root / 'tail_gap.json'
        tail_gap.write_text(json.dumps({'duration_seconds': 10.0, 'packets': [{'start': 0, 'end': 9.5}]}), encoding='utf-8')
        with self.assertRaises(ValueError):
            slice_batch(self.media, tail_gap, self.root / 'tail_gap_out')

        # 6. Equal-luminance color slides (red vs green, both ~76 luma) are kept distinct by RGB perceptual dedup.
        color_vid = self.root / 'isoluminant.mp4'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'color=c=0xff0000:s=96x64:r=10:d=2',
            '-f', 'lavfi', '-i', 'color=c=0x008000:s=96x64:r=10:d=2',
            '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0[v]', '-map', '[v]',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-y', str(color_vid),
        ], check=True, timeout=30)
        col_out = self.root / 'color_frames'
        cres = cli('capture_frames.py', color_vid, '--scene-times', 2.0, '--min-gap', 0,
                   '--output', col_out, '--reason', 'Color dedup test')
        self.assertEqual(cres.returncode, 0, cres.stdout + cres.stderr)
        crec = json.loads((col_out / 'capture.json').read_text(encoding='utf-8'))
        self.assertEqual(len(crec['frames']), 2, crec)

        # 7. Brief 0.12s opener and closing slide near EOF are both preserved accurately.
        edge_vid = self.root / 'edge_slides.mp4'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'color=c=red:s=96x64:r=25:d=0.12',
            '-f', 'lavfi', '-i', 'color=c=white:s=96x64:r=25:d=1.84',
            '-f', 'lavfi', '-i', 'color=c=blue:s=96x64:r=25:d=0.04',
            '-filter_complex', '[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]', '-map', '[v]',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-y', str(edge_vid),
        ], check=True, timeout=30)
        edge_out = self.root / 'edge_frames'
        eres = cli('capture_frames.py', edge_vid, '--scene-times', 0.12, 1.96, '--min-gap', 0,
                   '--settle-seconds', 0.0, '--output', edge_out, '--reason', 'Opener and closing slide test')
        self.assertEqual(eres.returncode, 0, eres.stdout + eres.stderr)
        erec = json.loads((edge_out / 'capture.json').read_text(encoding='utf-8'))
        self.assertEqual(len(erec['frames']), 3, erec)

    def test_r4_delayed_silence_mkv_tags_partial_video_keyframes_overlap_and_default_short_opener(self):
        from media_common import probe_media, stream_time_bounds
        from slice_clip import slice_batch

        # 1. Delayed-audio MP4 (5s offset, internal silence at container 8..11, active speech 11..15):
        # silence_intervals must NOT double-count audio_start (would wrongly mark 13..15 silent and drop speech!).
        a_wav = self.root / 'r4_delayed_audio_src.wav'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'sine=f=440:d=3',
            '-f', 'lavfi', '-i', 'anullsrc=r=16000:cl=mono:d=3',
            '-f', 'lavfi', '-i', 'sine=f=440:d=4',
            '-filter_complex', '[0:a][1:a][2:a]concat=n=3:v=0:a=1[a]', '-map', '[a]',
            '-y', str(a_wav),
        ], check=True, timeout=30)
        delayed_sil_mp4 = self.root / 'r4_delayed_sil.mp4'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'color=c=gray:s=96x64:r=2:d=15',
            '-itsoffset', '5.0', '-i', str(a_wav),
            '-map', '0:v:0', '-map', '1:a:0',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-y', str(delayed_sil_mp4),
        ], check=True, timeout=40)
        ds_rep = map_timeline(delayed_sil_mp4, min_silence=2.0, packet_duration=20, overlap=0)
        # Active speech 11..15 must be covered (NOT dropped into silent_breaks)!
        self.assertTrue(any(p['start'] <= 11.5 and p['end'] >= 14.8 for p in ds_rep['packets']), ds_rep)
        self.assertTrue(any(7.7 <= s['start'] <= 8.3 and 10.7 <= s['end'] <= 11.3 for s in ds_rep['silent_breaks']), ds_rep)

        # 2. Delayed short video in WebM/MKV ([5, 10] inside 17s container): tags.DURATION is an end timestamp, not span.
        delayed_webm = self.root / 'r4_delayed_vid.webm'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-itsoffset', '5.0', '-f', 'lavfi', '-i', 'color=c=red:s=64x64:r=2:d=5',
            '-f', 'lavfi', '-i', 'sine=f=440:d=17',
            '-map', '0:v:0', '-map', '1:a:0',
            '-c:v', 'libvpx', '-c:a', 'libopus', '-y', str(delayed_webm),
        ], check=True, timeout=40)
        wb_probe = probe_media(delayed_webm)
        wb_v = next(s for s in wb_probe['streams'] if s['codec_type'] == 'video')
        v_start, v_end = stream_time_bounds(wb_v, wb_probe['format'])
        self.assertAlmostEqual(v_start, 5.0, delta=0.1)
        self.assertAlmostEqual(v_end, 10.0, delta=0.1)
        wb_rep = map_timeline(delayed_webm, packet_duration=20, overlap=0)
        self.assertAlmostEqual(wb_rep['streams']['video_end_seconds'], 10.0, delta=0.15)
        self.assertAlmostEqual(wb_rep['streams']['video_duration_seconds'], 5.0, delta=0.15)
        wb_man = self.root / 'r4_delayed_webm.json'
        wb_man.write_text(json.dumps(wb_rep), encoding='utf-8')
        wb_batch = slice_batch(delayed_webm, wb_man, self.root / 'r4_delayed_webm_out', workers=2)
        self.assertEqual(wb_batch['status'], 'sliced_batch_ready', wb_batch)

        # 3. Video slightly shorter than audio (10s 2-slide video + 10.6s audio): --with-keyframes still extracts BOTH slides!
        short_vid = self.root / 'r4_short_vid_kf.mp4'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'color=c=red:s=96x64:r=10:d=5',
            '-f', 'lavfi', '-i', 'color=c=blue:s=96x64:r=10:d=5',
            '-f', 'lavfi', '-i', 'sine=f=440:d=10.6',
            '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0[v]',
            '-map', '[v]', '-map', '2:a:0',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-y', str(short_vid),
        ], check=True, timeout=40)
        sv_rep = map_timeline(short_vid, packet_duration=30, overlap=0)
        sv_man = self.root / 'r4_sv.json'
        sv_man.write_text(json.dumps(sv_rep), encoding='utf-8')
        sv_batch = slice_batch(short_vid, sv_man, self.root / 'r4_sv_out', workers=2, with_keyframes=True)
        self.assertEqual(sv_batch['status'], 'sliced_batch_ready', sv_batch)
        kf_counts = [p['keyframes']['frame_count'] for p in sv_batch['packets'] if 'keyframes' in p]
        self.assertTrue(kf_counts and sum(kf_counts) >= 2, sv_batch)

        # 4. <20ms audio EOF tail (10.000s video + 10.015s audio) + terminal silence EOF pad never fail slice_batch.
        tiny_tail = self.root / 'r4_tiny_tail.mp4'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'color=c=black:s=64x64:r=10:d=10.0',
            '-f', 'lavfi', '-i', 'sine=f=440:d=10.015',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-y', str(tiny_tail),
        ], check=True, timeout=40)
        tt_man = self.root / 'r4_tiny_tail.json'
        tt_man.write_text(json.dumps({
            'duration_seconds': 10.015,
            'packets': [
                {'start': 0.0, 'end': 10.0, 'mode': 'native_video'},
                {'start': 10.0, 'end': 10.015, 'mode': 'audio_plus_keyframes'},
            ],
            'skipped_spans': [],
        }), encoding='utf-8')
        tt_batch = slice_batch(tiny_tail, tt_man, self.root / 'r4_tiny_tail_out', workers=2)
        self.assertEqual(tt_batch['status'], 'sliced_batch_ready', tt_batch)
        self.assertTrue(tt_batch['packets'][1]['output'].endswith('.m4a'), tt_batch)

        # 5. slice_batch(..., overlap=1.0) on late-starting moving video [5, 11] keeps native_video as .mp4!
        late_mov = self.root / 'r4_late_mov.mp4'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-itsoffset', '5.0', '-f', 'lavfi', '-i', 'testsrc2=size=96x64:rate=10:duration=6',
            '-f', 'lavfi', '-i', 'sine=f=440:d=11',
            '-map', '0:v:0', '-map', '1:a:0',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-y', str(late_mov),
        ], check=True, timeout=40)
        lm_rep = map_timeline(late_mov, packet_duration=10, overlap=0)
        lm_man = self.root / 'r4_late_mov.json'
        lm_man.write_text(json.dumps(lm_rep), encoding='utf-8')
        lm_batch = slice_batch(late_mov, lm_man, self.root / 'r4_late_mov_out', workers=2, overlap=1.0)
        self.assertEqual(lm_batch['status'], 'sliced_batch_ready', lm_batch)
        self.assertTrue(any(p['output'].endswith('.mp4') for p in lm_batch['packets']), lm_batch)

        # 6. Default capture_frames --scene-threshold (0.5s settle, 1fps) preserves a brief 0.12s red opener before blue!
        brief_opener = self.root / 'r4_brief_opener.mp4'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'color=c=red:s=96x64:r=25:d=0.12',
            '-f', 'lavfi', '-i', 'color=c=blue:s=96x64:r=25:d=3.88',
            '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0[v]', '-map', '[v]',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-y', str(brief_opener),
        ], check=True, timeout=30)
        bo_out = self.root / 'r4_brief_opener_frames'
        bo_res = cli('capture_frames.py', brief_opener, '--scene-threshold', 0.30,
                     '--output', bo_out, '--reason', 'Verify default opener preservation')
        self.assertEqual(bo_res.returncode, 0, bo_res.stdout + bo_res.stderr)
        bo_rec = json.loads((bo_out / 'capture.json').read_text(encoding='utf-8'))
        self.assertEqual(len(bo_rec['frames']), 2, bo_rec)
        self.assertEqual(bo_rec['frames'][0]['requested_local_seconds'], 0.0)

    def test_r5_delayed_mpegts_clocks_mkv_terminal_silence_pos_start_skew_and_closing_slide(self):
        from PIL import Image
        from slice_clip import slice_batch, slice_media
        import re as _re

        # 1. Delayed-audio MPEG-TS (-output_ts_offset 50, video 0..15, audio delayed +5s:
        # 3s tone [5..8], 3s silence [8..11], 4s tone [11..15]):
        # map_timeline finds silence at 8..11 (NOT 3..6), and audio_only slices carry the exact audio!
        a10 = self.root / 'r5_a10.wav'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'sine=f=440:d=3',
            '-f', 'lavfi', '-i', 'anullsrc=r=16000:cl=mono:d=3',
            '-f', 'lavfi', '-i', 'sine=f=880:d=4',
            '-filter_complex', '[0:a][1:a][2:a]concat=n=3:v=0:a=1[a]', '-map', '[a]',
            '-y', str(a10),
        ], check=True, timeout=30)
        ts_da = self.root / 'r5_delayed_aud.ts'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'color=c=gray:s=64x64:r=2:d=15',
            '-itsoffset', '5.0', '-i', str(a10),
            '-map', '0:v:0', '-map', '1:a:0',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac',
            '-output_ts_offset', '50', '-f', 'mpegts', '-y', str(ts_da),
        ], check=True, timeout=40)
        da_rep = map_timeline(ts_da, min_silence=2.0, packet_duration=20, overlap=0)
        self.assertTrue(any(7.7 <= s['start'] <= 8.3 and 10.7 <= s['end'] <= 11.3 for s in da_rep['silent_breaks']), da_rep)
        self.assertTrue(any(p['start'] <= 5.2 and p['end'] >= 7.8 for p in da_rep['packets']), da_rep)
        da_man = self.root / 'r5_da.json'
        da_man.write_text(json.dumps(da_rep), encoding='utf-8')
        da_batch = slice_batch(ts_da, da_man, self.root / 'r5_da_out', workers=2)
        self.assertEqual(da_batch['status'], 'sliced_batch_ready', da_batch)

        # Direct audio_only slice of [5.5, 7.5] must have tone (~ -21 dB); [8.5, 10.5] must be silent (< -70 dB).
        for label, st, expect_silent in (('tone', 5.5, False), ('sil', 8.5, True)):
            sl = self.root / f'r5_ts_{label}.wav'
            slice_media(ts_da, sl, start=st, duration=2.0, audio_only=True)
            vd = subprocess.run(
                ['ffmpeg', '-v', 'info', '-nostats', '-i', str(sl), '-af', 'volumedetect', '-f', 'null', '-'],
                capture_output=True, text=True, check=True, timeout=20,
            ).stderr
            mv = float(_re.search(r'mean_volume:\s*([-+\d.]+)', vd).group(1))
            if expect_silent:
                self.assertLess(mv, -70.0, f'Expected silence at {st}s, got {mv} dB')
            else:
                self.assertGreater(mv, -35.0, f'Expected tone at {st}s, got {mv} dB')

        # 2. Delayed-video MPEG-TS (audio 0..12, video delayed +5s: red 5..8, blue 8..12):
        # capture_frames extracts RED at 5.5s and BLUE at 8.5s, and --with-keyframes succeeds!
        rb_mp4 = self.root / 'r5_rb.mp4'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'color=c=red:s=64x64:r=10:d=3',
            '-f', 'lavfi', '-i', 'color=c=blue:s=64x64:r=10:d=4',
            '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0[v]', '-map', '[v]',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-y', str(rb_mp4),
        ], check=True, timeout=30)
        ts_dv = self.root / 'r5_delayed_vid.ts'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-itsoffset', '5.0', '-i', str(rb_mp4),
            '-f', 'lavfi', '-i', 'sine=f=440:d=12',
            '-map', '0:v:0', '-map', '1:a:0',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac',
            '-output_ts_offset', '50', '-f', 'mpegts', '-y', str(ts_dv),
        ], check=True, timeout=40)
        dv_frames = self.root / 'r5_dv_frames'
        dv_res = cli('capture_frames.py', ts_dv, '--times', 5.5, 8.5, '--output', dv_frames, '--reason', 'TS delayed video')
        self.assertEqual(dv_res.returncode, 0, dv_res.stdout + dv_res.stderr)
        with Image.open(dv_frames / 'frame-001.png') as im1, Image.open(dv_frames / 'frame-002.png') as im2:
            r1, _, b1 = im1.convert('RGB').getpixel((32, 32))
            r2, _, b2 = im2.convert('RGB').getpixel((32, 32))
        self.assertGreater(r1, 200)
        self.assertLess(b1, 50)
        self.assertGreater(b2, 200)
        self.assertLess(r2, 50)

        # 3. Terminal AAC silence in delayed MKV (tone 3..4, silence 4..8): no unsliceable millisecond EOF stub!
        a5_end_sil = self.root / 'r5_a5_sil.wav'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'sine=f=440:d=1',
            '-f', 'lavfi', '-i', 'anullsrc=r=16000:cl=mono:d=4',
            '-filter_complex', '[0:a][1:a]concat=n=2:v=0:a=1[a]', '-map', '[a]',
            '-y', str(a5_end_sil),
        ], check=True, timeout=30)
        mkv_term_sil = self.root / 'r5_mkv_term_sil.mkv'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'color=c=black:s=64x64:r=2:d=8',
            '-itsoffset', '3.0', '-i', str(a5_end_sil),
            '-map', '0:v:0', '-map', '1:a:0',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-y', str(mkv_term_sil),
        ], check=True, timeout=40)
        mt_rep = map_timeline(mkv_term_sil, min_silence=2.0, packet_duration=20, overlap=0)
        mt_man = self.root / 'r5_mkv_term_sil.json'
        mt_man.write_text(json.dumps(mt_rep), encoding='utf-8')
        mt_batch = slice_batch(mkv_term_sil, mt_man, self.root / 'r5_mkv_term_sil_out', workers=2)
        self.assertEqual(mt_batch['status'], 'sliced_batch_ready', mt_batch)

        # 4. Positive-start video-only MKV (-output_ts_offset 5, 2s): duration rebases to ~2s (NOT 7s), slices cleanly!
        pos_mkv = self.root / 'r5_pos_start.mkv'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'color=c=red:s=64x64:r=2:d=2',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-output_ts_offset', '5', '-y', str(pos_mkv),
        ], check=True, timeout=30)
        pos_rep = map_timeline(pos_mkv, packet_duration=10, overlap=0)
        self.assertAlmostEqual(pos_rep['duration_seconds'], 2.0, delta=0.2)
        pos_man = self.root / 'r5_pos.json'
        pos_man.write_text(json.dumps(pos_rep), encoding='utf-8')
        pos_batch = slice_batch(pos_mkv, pos_man, self.root / 'r5_pos_out', workers=1)
        self.assertEqual(pos_batch['status'], 'sliced_batch_ready', pos_batch)

        # 5. 0.20s audio/video edge skew (within 0.25s tolerance) stays audio_plus_keyframes (not flipped to native_video).
        skew20 = self.root / 'r5_skew20.mp4'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'color=c=black:s=64x64:r=5:d=10.2',
            '-f', 'lavfi', '-i', 'sine=f=440:d=10.0',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-y', str(skew20),
        ], check=True, timeout=30)
        sk20_rep = map_timeline(skew20, packet_duration=4, overlap=0)
        self.assertTrue(all(p['mode'] == 'audio_plus_keyframes' for p in sk20_rep['packets']), sk20_rep)

        # 6. Closing slide regression check: 4.08s red + 0.52s blue at 25fps preserves BOTH opener AND closing blue slide!
        tail_blue = self.root / 'r5_tail_blue.mp4'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'color=c=red:s=64x64:r=25:d=4.08',
            '-f', 'lavfi', '-i', 'color=c=blue:s=64x64:r=25:d=0.52',
            '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0[v]', '-map', '[v]',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-y', str(tail_blue),
        ], check=True, timeout=30)
        tb_out = self.root / 'r5_tail_blue_frames'
        tb_res = cli('capture_frames.py', tail_blue, '--scene-threshold', 0.30,
                     '--output', tb_out, '--reason', 'Verify closing slide preservation')
        self.assertEqual(tb_res.returncode, 0, tb_res.stdout + tb_res.stderr)
        tb_rec = json.loads((tb_out / 'capture.json').read_text(encoding='utf-8'))
        self.assertEqual(len(tb_rec['frames']), 2, tb_rec)
        with Image.open(tb_out / tb_rec['frames'][1]['file']) as im_end:
            r_end, _, b_end = im_end.convert('RGB').getpixel((32, 32))
        self.assertGreater(b_end, 200)
        self.assertLess(r_end, 50)

    def test_r6_ts_av_sync_low_fps_override_early_aac_real_tail_tone_and_batch_closing_slide(self):
        from PIL import Image
        from media_common import probe_media
        from slice_clip import slice_batch, slice_media
        import re as _re

        # 1. Native MPEG-TS slicing preserves A/V sync when audio starts +4s late (does NOT shift audio to t=0).
        a6 = self.root / 'r6_a6.wav'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'sine=f=440:d=3',
            '-f', 'lavfi', '-i', 'anullsrc=r=16000:cl=mono:d=3',
            '-filter_complex', '[0:a][1:a]concat=n=2:v=0:a=1[a]', '-map', '[a]',
            '-y', str(a6),
        ], check=True, timeout=30)
        ts_sync = self.root / 'r6_ts_sync.ts'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'testsrc2=size=96x64:rate=10:duration=10',
            '-itsoffset', '4.0', '-i', str(a6),
            '-map', '0:v:0', '-map', '1:a:0',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac',
            '-output_ts_offset', '50', '-f', 'mpegts', '-y', str(ts_sync),
        ], check=True, timeout=40)
        sync_out = self.root / 'r6_ts_sync_out.mp4'
        slice_media(ts_sync, sync_out, start=0.0, duration=10.0)
        sync_probe = probe_media(sync_out)
        a_stream = next(s for s in sync_probe['streams'] if s['codec_type'] == 'audio')
        self.assertGreaterEqual(float(a_stream['start_time']), 3.7, sync_probe)

        # 2. Low-fps 1fps MPEG-TS tail slice [4.5, 4.9] succeeds EVEN WITH explicit --fps 2!
        ts_1fps = self.root / 'r6_1fps.ts'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'testsrc2=size=96x64:rate=1:duration=5',
            '-f', 'lavfi', '-i', 'sine=f=440:d=5',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac',
            '-f', 'mpegts', '-y', str(ts_1fps),
        ], check=True, timeout=30)
        fps2_out = self.root / 'r6_1fps_tail.mp4'
        fps2_res = slice_media(ts_1fps, fps2_out, start=4.5, duration=0.4, fps=2.0)
        self.assertIsNotNone(fps2_res['video'], fps2_res)

        # 3. Early-ending AAC MKV (10s video, 5s audio = 1s tone + 4s silence) AND delayed-silent TS both batch-slice cleanly!
        early_mkv = self.root / 'r6_early_aac.mkv'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'color=c=black:s=64x64:r=2:d=10',
            '-i', str(self.root / 'r5_a5_sil.wav'),
            '-map', '0:v:0', '-map', '1:a:0',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-y', str(early_mkv),
        ], check=True, timeout=30)
        em_rep = map_timeline(early_mkv, min_silence=2.0, packet_duration=20, overlap=0)
        em_man = self.root / 'r6_early_aac.json'
        em_man.write_text(json.dumps(em_rep), encoding='utf-8')
        em_batch = slice_batch(early_mkv, em_man, self.root / 'r6_early_aac_out', workers=2, audio_ext='.m4a')
        self.assertEqual(em_batch['status'], 'sliced_batch_ready', em_batch)

        # Delayed-audio MPEG-TS with leading silence (3s delay, 4s silence + 2s tone): zero 2us stub!
        a_lead = self.root / 'r6_lead_sil.wav'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'anullsrc=r=16000:cl=mono:d=4',
            '-f', 'lavfi', '-i', 'sine=f=440:d=2',
            '-filter_complex', '[0:a][1:a]concat=n=2:v=0:a=1[a]', '-map', '[a]',
            '-y', str(a_lead),
        ], check=True, timeout=30)
        ts_lead = self.root / 'r6_ts_lead_sil.ts'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'color=c=black:s=64x64:r=2:d=9',
            '-itsoffset', '3.0', '-i', str(a_lead),
            '-map', '0:v:0', '-map', '1:a:0',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac',
            '-f', 'mpegts', '-y', str(ts_lead),
        ], check=True, timeout=30)
        tl_rep = map_timeline(ts_lead, min_silence=2.0, packet_duration=20, overlap=0)
        tl_man = self.root / 'r6_ts_lead.json'
        tl_man.write_text(json.dumps(tl_rep), encoding='utf-8')
        tl_batch = slice_batch(ts_lead, tl_man, self.root / 'r6_ts_lead_out', workers=2, audio_ext='.m4a')
        self.assertEqual(tl_batch['status'], 'sliced_batch_ready', tl_batch)

        # 4. Real 100ms terminal tone after silence in PCM MKV (1s tone + 4s silence + 0.10s tone) is NOT erased!
        pcm_tail = self.root / 'r6_pcm_real_tail.mkv'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'sine=f=440:d=1',
            '-f', 'lavfi', '-i', 'anullsrc=r=16000:cl=mono:d=4',
            '-f', 'lavfi', '-i', 'sine=f=880:d=0.10',
            '-filter_complex', '[0:a][1:a][2:a]concat=n=3:v=0:a=1[a]', '-map', '[a]',
            '-c:a', 'pcm_s16le', '-y', str(pcm_tail),
        ], check=True, timeout=30)
        pt_rep = map_timeline(pcm_tail, min_silence=2.0, packet_duration=10, overlap=0)
        self.assertTrue(any(p['end'] >= 5.08 and p['start'] >= 4.95 for p in pt_rep['packets']), pt_rep)

        # 5. Documented map_timeline -> slice_batch(--with-keyframes) preserves 0.52s closing blue slide with exact ~4.08s onset,
        # AND silent closing blue slide is preserved (not marked silence_and_frozen_visuals)!
        close_av = self.root / 'r6_close_av.mp4'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'color=c=red:s=64x64:r=25:d=4.08',
            '-f', 'lavfi', '-i', 'color=c=blue:s=64x64:r=25:d=0.52',
            '-f', 'lavfi', '-i', 'sine=f=440:d=4.60',
            '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0[v]',
            '-map', '[v]', '-map', '2:a:0',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-y', str(close_av),
        ], check=True, timeout=30)
        ca_rep = map_timeline(close_av, packet_duration=20, overlap=0)
        self.assertTrue(any(abs(t - 4.08) <= 0.1 for t in ca_rep['scene_changes']), ca_rep)
        ca_man = self.root / 'r6_close_av.json'
        ca_man.write_text(json.dumps(ca_rep), encoding='utf-8')
        ca_batch = slice_batch(close_av, ca_man, self.root / 'r6_close_av_out', workers=1, with_keyframes=True)
        self.assertEqual(ca_batch['status'], 'sliced_batch_ready', ca_batch)
        kf = ca_batch['packets'][0]['keyframes']
        self.assertEqual(kf['frame_count'], 2, kf)
        self.assertAlmostEqual(kf['slide_timeline'][1]['start_local_seconds'], 4.08, delta=0.1)

        close_sil = self.root / 'r6_close_sil.mp4'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'color=c=red:s=64x64:r=25:d=4.08',
            '-f', 'lavfi', '-i', 'color=c=blue:s=64x64:r=25:d=0.52',
            '-f', 'lavfi', '-i', 'sine=f=440:d=1.0',
            '-f', 'lavfi', '-i', 'anullsrc=r=16000:cl=mono:d=3.60',
            '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0[v];[2:a][3:a]concat=n=2:v=0:a=1[a]',
            '-map', '[v]', '-map', '[a]',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-y', str(close_sil),
        ], check=True, timeout=30)
        cs_rep = map_timeline(close_sil, min_silence=2.0, packet_duration=20, overlap=0)
        self.assertTrue(any(p['mode'] == 'native_video' and p['end'] >= 4.5 for p in cs_rep['packets']), cs_rep)

    def test_batch_slices_mapper_packets_and_keeps_source_origin(self):
        manifest = self.root / 'batch manifest.json'
        data = map_timeline(self.media, packet_duration=6, overlap=.5, skip_scene=True)
        manifest.write_text(json.dumps(data), encoding='utf-8')
        # Mode-aware default emits .m4a (4-5x smaller than .wav) for audio_plus_keyframes packets.
        auto_out = self.root / 'auto batch'
        auto_receipt = self.root / 'auto receipt.json'
        auto_res = cli('slice_clip.py', self.media, '--batch-manifest', manifest, '--output-dir',
                       auto_out, '--workers', 2, '--overlap', 1, '--receipt', auto_receipt, '--source-origin', 100)
        self.assertEqual(auto_res.returncode, 0, auto_res.stdout + auto_res.stderr)
        auto_report = json.loads(auto_receipt.read_text(encoding='utf-8'))
        self.assertEqual(auto_report['status'], 'sliced_batch_ready')
        self.assertTrue((auto_out / 'packet-001.m4a').exists())
        self.assertEqual(auto_report['packets'][0]['recommended_mode'], 'audio_plus_keyframes')

        # Explicit --audio-ext .wav override continues to work cleanly.
        wav_out = self.root / 'wav batch'
        wav_res = cli('slice_clip.py', self.media, '--batch-manifest', manifest, '--output-dir',
                      wav_out, '--workers', 2, '--audio-ext', '.wav')
        self.assertEqual(wav_res.returncode, 0, wav_res.stdout + wav_res.stderr)
        self.assertTrue((wav_out / 'packet-001.wav').exists())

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
        path = output / 'packet-001.m4a'
        self.assertTrue(path.exists())
        result = cli('source_ready.py', path, '--audio-only', '--duration', 2,
                     '--receipt', output / 'ready.json')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertAlmostEqual(report['decoded_end_seconds']['audio'], 2.0, delta=0.1)
        self.assertEqual(report['sha256'], hashlib.sha256(path.read_bytes()).hexdigest())

    def test_mapper_quiet_qa_threshold_and_captions_guard(self):
        # Static slide: 0-2s normal tone (-20 dB default sine), 2-6s quiet -44 dB off-mic Q&A
        # (dropped under old -40 dB default, kept under new -48 dB default),
        # 6-10s dead silence with captions (kept when --captions is supplied, skipped without it).
        qa_media = self.root / 'quiet_qa.mp4'
        subprocess.run([
            'ffmpeg', '-v', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'color=c=navy:size=160x90:rate=5:duration=10',
            '-f', 'lavfi', '-i', 'sine=f=440:d=2',
            '-f', 'lavfi', '-i', 'sine=f=660:d=4,volume=-24dB',
            '-f', 'lavfi', '-i', 'anullsrc=r=44100:cl=mono:d=4',
            '-filter_complex', '[1:a][2:a][3:a]concat=n=3:v=0:a=1[a]',
            '-map', '0:v:0', '-map', '[a]',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-y', str(qa_media),
        ], check=True, timeout=30)
        old_default = map_timeline(qa_media, silence_db=-40, min_silence=2.0, packet_duration=20, overlap=0)
        self.assertTrue(any(s['start'] <= 2.5 and s['end'] >= 5.5 for s in old_default['skipped_spans']), old_default)

        no_cap = map_timeline(qa_media, min_silence=2.0, packet_duration=20, overlap=0)
        # Quiet -44 dB speech [2..6] is preserved in packets; only true silence [6..10] is skipped.
        self.assertFalse(no_cap['captions_applied'])
        self.assertTrue(any(p['start'] <= 2.5 and p['end'] >= 5.5 for p in no_cap['packets']), no_cap)
        self.assertTrue(any(s['start'] >= 5.5 and s['end'] >= 9.5 for s in no_cap['skipped_spans']), no_cap)

        vtt = self.root / 'qa_caps.vtt'
        # Multi-cue Q&A with natural 1s inter-cue pauses must merge into ONE continuous packet (no micro-packet shatter).
        vtt.write_text(
            'WEBVTT\n\n'
            '00:00:06.200 --> 00:00:07.000\nAudience question part one.\n\n'
            '00:00:07.800 --> 00:00:08.500\nAudience question part two.\n\n'
            '00:00:09.100 --> 00:00:09.900\nSpeaker clarifies edge case.\n',
            encoding='utf-8',
        )
        with_cap = map_timeline(qa_media, min_silence=2.0, packet_duration=20, overlap=0, captions=vtt)
        self.assertTrue(with_cap['captions_applied'])
        self.assertEqual(len(with_cap['packets']), 1, with_cap)
        self.assertEqual(with_cap['silent_breaks'], [], with_cap)
        self.assertEqual(with_cap['skipped_spans'], [], with_cap)

    def test_unified_default_packet_byte_cap_below_24mib(self):
        import media_common
        import slice_clip
        import source_ready
        import inspect
        self.assertEqual(media_common.DEFAULT_PACKET_MAX_BYTES, 23_000_000)
        self.assertLess(media_common.DEFAULT_PACKET_MAX_BYTES, 24 * 1024 * 1024)
        self.assertEqual(inspect.signature(slice_clip.slice_media).parameters['max_bytes'].default,
                         media_common.DEFAULT_PACKET_MAX_BYTES)
        self.assertEqual(inspect.signature(source_ready.check).parameters['max_bytes'].default,
                         media_common.DEFAULT_PACKET_MAX_BYTES)
        self.assertEqual(inspect.signature(slice_clip.slice_batch).parameters['audio_ext'].default, '.m4a')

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
    def test_skill_warns_before_choosing_a_media_reader(self):
        entry = (Path(__file__).resolve().parents[1] / 'SKILL.md').read_text(encoding='utf-8')
        before_routes = entry.split('| Available inputs |', 1)[0].lower()
        # An MP4 read as plain text consumed 25k tokens without providing evidence.
        self.assertIn('input types', before_routes)
        self.assertIn('text or still-image reader', before_routes)
        self.assertIn('binary', before_routes)

    def test_skill_keeps_independent_audio_and_video_fallbacks(self):
        entry = (Path(__file__).resolve().parents[1] / 'SKILL.md').read_text(encoding='utf-8')
        routes = dict(re.findall(r'^\| ([^|\n]+) \| ([^|\n]+) \|$', entry, re.MULTILINE))
        # Each input combination needs a usable route before any optional guide is loaded.
        for inputs, evidence in [
            ('Video + audio', 'together'),
            ('Video without audio', 'captions'),
            ('Audio + stills', 'frames'),
            ('Text + stills', 'captions'),
            ('Speech or text alone', 'missing visual'),
        ]:
            with self.subTest(inputs=inputs):
                self.assertIn(evidence, routes.get(inputs, '').lower())

    def test_skill_entry_budget_and_on_demand_guides(self):
        root = Path(__file__).resolve().parent.parent
        entry = (root / 'SKILL.md').read_text(encoding='utf-8')
        # Keep the direct path below half the old 10 KB entry, independent of tokenizer.
        self.assertLessEqual(len(entry.encode('utf-8')), 5000)
        # Keep generalized workflow-extraction mode directly routable from SKILL.md.
        self.assertIn('references/workflow-extraction.md', entry)
        # Verify every reference guide is reachable from SKILL.md (directly or via a linked guide).
        discovered = set()
        queue = list(re.findall(r'\]\((references/[^)]+\.md)\)', entry))
        while queue:
            rel = queue.pop()
            if rel in discovered:
                continue
            discovered.add(rel)
            text = (root / rel).read_text(encoding='utf-8')
            for target in re.findall(r'\]\(((?:references/)?[\w-]+\.md)\)', text):
                norm = target if target.startswith('references/') else f'references/{target}'
                if (root / norm).exists():
                    queue.append(norm)
        self.assertEqual(discovered, {p.relative_to(root).as_posix() for p in (root / 'references').glob('*.md')})
        # Verify portable-tools.md has no OpenAI web-sandbox leakage and documents VideoSeek endpoints.
        portable = (root / 'references' / 'portable-tools.md').read_text(encoding='utf-8')
        self.assertNotIn('sediment://', portable)
        self.assertNotIn('video_view', portable)
        self.assertIn('127.0.0.1:8765/api/v1', portable)
        for guide in discovered:
            text = (root / guide).read_text(encoding='utf-8')
            for script, args in re.findall(r'^python S/([\w.]+\.py) (.*)$', text, re.MULTILINE):
                source = (root / 'scripts' / script).read_text(encoding='utf-8')
                for flag in re.findall(r'--[\w-]+', args):
                    self.assertRegex(source, rf"""['"]{re.escape(flag)}['"]""", f'{guide}: {script}')

    def test_skill_frontmatter_yaml_and_multiline_sources(self):
        skill_text = (Path(__file__).resolve().parent.parent / 'SKILL.md').read_text(encoding='utf-8')
        frontmatter = skill_text.split('---', 2)[1]
        # Verify quoted compatibility line avoids unquoted YAML mapping-in-scalar syntax error
        compat_line = next(l for l in frontmatter.splitlines() if l.startswith('compatibility:'))
        self.assertTrue(compat_line.split(':', 1)[1].strip().startswith('"'))
        try:
            import yaml
            parsed = yaml.safe_load(frontmatter)
            self.assertEqual(parsed['name'], 'learn-from-video')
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


class LessonCoverageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_fop_five_gap_coursebook_fixture_and_disposition(self):
        # Synthetic 3-day (~8.2h) FOP-style coursebook with 5 planted missing windows:
        # 1) Day 1 interior 18m no-slide explanation: 00:42:00-01:00:00 (1080s)
        # 2) Day 2 interior 12m audience Q&A:         01:18:00-01:30:00 (720s)
        # 3) Day 3 closing tail 10m Q&A:              02:37:00-02:47:00 (600s)
        # 4) Day 2 head opening 7m framing:           00:00:00-00:07:00 (420s)
        # 5) Day 3 interior 5m break/digression:      01:05:00-01:10:00 (300s)
        def dense_ranges(label, spans):
            lines = []
            for start_m, end_m in spans:
                cur = start_m
                while cur < end_m:
                    nxt = min(end_m, cur + 8)
                    s = f'{cur // 60:02d}:{cur % 60:02d}:00'
                    e = f'{nxt // 60:02d}:{nxt % 60:02d}:00'
                    lines.append(f'Key concept covered in `{label} {s}–{e}` [1].')
                    cur = nxt
            return '\n\n'.join(lines)

        ch1 = self.root / 'ch01.md'
        ch2 = self.root / 'ch02.md'
        ch3 = self.root / 'ch03.md'
        ch1.write_text(
            '# FOP Coursebook\n\n## Day 1 Foundations\n\n'
            + dense_ranges('Day 1', [(0, 42), (60, 160)])
            + '\n\n<details markdown="1"><summary>Check</summary>\n\nAnswer.\n\n</details>\n\n'
            + '## Sources\n\n- [1] [Course](https://example.org/course)\n',
            encoding='utf-8',
        )
        ch2.write_text(
            '## Day 2 Models\n\n'
            + dense_ranges('Day 2', [(7, 78), (90, 165)]) + '\n',
            encoding='utf-8',
        )
        ch3.write_text(
            '## Day 3 Applications\n\n'
            + dense_ranges('Day 3', [(0, 65), (70, 157)]) + '\n',
            encoding='utf-8',
        )
        # Day 1 = 160m (9600s), Day 2 = 165m (9900s), Day 3 = 167m (10020s) => 8.2 hours total.
        res = cli(
            'lint_lesson.py', ch1, ch2, ch3,
            '--coverage', 'Day 1=9600',
            '--coverage', 'Day 2=9900',
            '--coverage', 'Day 3=10020',
            '--json', '--strict',
        )
        self.assertEqual(res.returncode, 1)
        payload = json.loads(res.stdout)
        self.assertEqual(payload['errors'], 0)
        gap_issues = [i for i in payload['issues'] if i['code'] == 'coverage_gap']
        self.assertEqual(len(gap_issues), 5)

        all_gaps = sorted(
            [(entry['source'], g['span'], g['duration_seconds'], g['position'], g['neighbor'])
             for entry in payload['coverage'] for g in entry['gaps']],
            key=lambda item: -item[2],
        )
        self.assertEqual(
            [(src, span, dur, pos) for src, span, dur, pos, _ in all_gaps],
            [
                ('Day 1', '00:42:00–01:00:00', 1080.0, 'interior'),
                ('Day 2', '01:18:00–01:30:00', 720.0, 'interior'),
                ('Day 3', '02:37:00–02:47:00', 600.0, 'tail'),
                ('Day 2', '00:00:00–00:07:00', 420.0, 'head'),
                ('Day 3', '01:05:00–01:10:00', 300.0, 'interior'),
            ],
        )
        # Neighboring manuscript lines are surfaced for every gap.
        self.assertIn('between ch01.md:', all_gaps[0][4])
        self.assertIn('after ch03.md:', all_gaps[2][4])
        self.assertIn('before ch02.md:', all_gaps[3][4])

        # Disposing all 5 gaps (4 recovered in text + 1 verified break in --allow-gaps) passes --strict cleanly.
        ch1.write_text(
            ch1.read_text(encoding='utf-8').replace(
                '## Sources',
                'No-slide explanation recovered in `Day 1 00:42:00–00:51:00` and `Day 1 00:51:00–01:00:00` [1].\n\n## Sources',
            ),
            encoding='utf-8',
        )
        ch2.write_text(
            ch2.read_text(encoding='utf-8')
            + '\nOpening framing `Day 2 00:00:00–00:07:00` and Q&A `Day 2 01:18:00–01:24:00`, `Day 2 01:24:00–01:30:00` [1].\n',
            encoding='utf-8',
        )
        ch3.write_text(
            ch3.read_text(encoding='utf-8')
            + '\nClosing Q&A `Day 3 02:37:00–02:47:00` [1].\n',
            encoding='utf-8',
        )
        allow = self.root / 'gaps.json'
        allow.write_text(json.dumps([
            {'source': 'Day 3', 'start': '01:05:00', 'end': '01:10:00', 'reason': 'Verified coffee break'},
        ]), encoding='utf-8')
        fixed = cli(
            'lint_lesson.py', ch1, ch2, ch3,
            '--coverage', 'Day 1=9600',
            '--coverage', 'Day 2=9900',
            '--coverage', 'Day 3=10020',
            '--allow-gaps', allow,
            '--json', '--strict',
        )
        self.assertEqual(fixed.returncode, 0, fixed.stdout + fixed.stderr)
        fixed_payload = json.loads(fixed.stdout)
        self.assertEqual(fixed_payload['warnings'], 0)
        self.assertEqual(sum(len(c['gaps']) for c in fixed_payload['coverage']), 0)

    def test_coverage_guards_overbroad_umbrella_unscanned_skips_and_frame_sheet_leak(self):
        # 1. Umbrella range 00:00:00-01:00:00 must NOT pass coverage; emits overbroad_range + large interior gap.
        # 2. frame_sheet.py in prose triggers pipeline_leakage.
        lesson = self.root / 'umbrella.md'
        lesson.write_text(
            '# Umbrella Test\n\n'
            'Whole lecture at `00:00:00–01:00:00` and isolated point `00:30:00` [1].\n'
            'We ran frame_sheet.py to verify this.\n\n'
            '<details markdown="1"><summary>Check</summary>\n\nYes.\n\n</details>\n\n'
            '## Sources\n\n- [1] [Ref](https://example.org/ref)\n',
            encoding='utf-8',
        )
        # Timeline with one verified silence_and_frozen_visuals skip [00:10:00-00:15:00]
        # and one unexamined silence_visuals_not_scanned skip [00:40:00-00:45:00] (must NOT be auto-credited!).
        timeline = self.root / 'timeline.json'
        timeline.write_text(json.dumps({
            'duration_seconds': 3600.0,
            'skipped_spans': [
                {'start': 600.0, 'end': 900.0, 'reason': 'silence_and_frozen_visuals'},
                {'start': 2400.0, 'end': 2700.0, 'reason': 'silence_visuals_not_scanned'},
            ],
        }), encoding='utf-8')
        res = cli('lint_lesson.py', lesson, '--coverage', f'{lesson.name}={timeline}', '--json')
        payload = json.loads(res.stdout)
        codes = {i['code'] for i in payload['issues']}
        self.assertIn('pipeline_leakage', codes)
        self.assertIn('overbroad_range', codes)
        self.assertIn('coverage_gap', codes)
        gaps = payload['coverage'][0]['gaps']
        # Unscanned skip [2400..2700] remains inside the uncovered [1830..3570] tail gap!
        self.assertTrue(any(g['start_seconds'] <= 2400 and g['end_seconds'] >= 2700 for g in gaps), gaps)
        # Verified skip [600..900] split the first half instead of remaining inside an uncovered gap.
        self.assertFalse(any(g['start_seconds'] <= 600 and g['end_seconds'] >= 900 for g in gaps), gaps)

        # Invalid --allow-gaps (empty string or JSON null reason) fails CLI validation loudly.
        for bad_name, bad_payload in (
            ('empty_reason.json', [{'start': 0, 'end': 60, 'reason': '   '}]),
            ('null_reason.json', [{'start': 0, 'end': 60, 'reason': None}]),
        ):
            bad_allow = self.root / bad_name
            bad_allow.write_text(json.dumps(bad_payload), encoding='utf-8')
            bad_res = cli('lint_lesson.py', lesson, '--coverage', '3600', '--allow-gaps', bad_allow)
            self.assertNotEqual(bad_res.returncode, 0, bad_name)

        # Repeated unlabelled --coverage specs must fail loudly instead of pooling ambiguously.
        dup_cov = cli('lint_lesson.py', lesson, '--coverage', '3600', '--coverage', '4800')
        self.assertNotEqual(dup_cov.returncode, 0)

    def test_coverage_rejects_html_comments_unknown_skips_oob_pad_and_warns_allow_gaps(self):
        # Timestamps hidden in HTML comments, unknown skip reasons, and OOB ranges must NOT pass coverage.
        md = self.root / 'tricky.md'
        md.write_text(
            '# Tricky Coverage\n\n'
            '<!-- Hidden comment `00:00:00–00:10:00` and `00:10:00–00:20:00` -->\n'
            'Real section at `00:00:00–00:05:00` and OOB `01:00:10–01:02:00` [1].\n\n'
            '<details markdown="1"><summary>Check</summary>\n\nDone.\n\n</details>\n\n'
            '## Sources\n\n- [1] [Src](https://example.org/src)\n',
            encoding='utf-8',
        )
        timeline = self.root / 'unknown_skip.json'
        timeline.write_text(json.dumps({
            'duration_seconds': 3600.0,
            'active_segments': [{'start': 300.0, 'end': 900.0}],
            'skipped_spans': [
                {'start': 900.0, 'end': 1500.0, 'reason': 'unverified_custom_skip'},
            ],
        }), encoding='utf-8')
        allow = self.root / 'mixed_allow.json'
        allow.write_text(json.dumps([
            {'start': 400, 'end': 500, 'reason': 'Claimed break during active speech'},
            {'source': 'Nonexistent Day', 'start': 1500, 'end': 1600, 'reason': 'Typo source'},
        ]), encoding='utf-8')
        res = cli('lint_lesson.py', md, '--coverage', str(timeline), '--allow-gaps', allow, '--json')
        payload = json.loads(res.stdout)
        codes = {i['code'] for i in payload['issues']}
        self.assertIn('timestamp_out_of_bounds', codes)
        self.assertIn('allow_gap_overlaps_active_audio', codes)
        self.assertIn('unmatched_allow_gap', codes)
        gaps = payload['coverage'][0]['gaps']
        # Unverified custom skip [900..1500], hidden comment [500..900], and OOB tail [3570..3600] stay uncovered!
        self.assertTrue(any(g['start_seconds'] <= 900 and g['end_seconds'] >= 3600 for g in gaps), gaps)
        self.assertEqual(payload['coverage'][0]['allowed_gap_seconds'], 100.0)
        self.assertEqual(payload['coverage'][0]['allowed_active_overlap_seconds'], 100.0)

        # Verified music break (audio_verified: true) passes --strict even when timeline marks audio active!
        music_md = self.root / 'music_break.md'
        music_md.write_text(
            '# Lecture With Hold Music Break\n\n'
            'Part 1 at Day 1 at `00:00:00–00:10:00` and Part 2 at `Day 1 00:20:00–00:30:00` [1].\n\n'
            '<details markdown="1"><summary>Check</summary>\n\nYes.\n\n</details>\n\n'
            '## Sources\n\n- [1] [Src](https://example.org/src)\n',
            encoding='utf-8',
        )
        music_tl = self.root / 'music_tl.json'
        music_tl.write_text(json.dumps({
            'duration_seconds': 1800.0,
            'active_segments': [{'start': 0.0, 'end': 1800.0}],
            'skipped_spans': [],
        }), encoding='utf-8')
        music_allow = self.root / 'music_allow.json'
        music_allow.write_text(json.dumps([
            {'source': 'Day 1', 'start': '10:00', 'end': '20:00', 'reason': '10-minute music break', 'audio_verified': True},
        ]), encoding='utf-8')
        music_res = cli(
            'lint_lesson.py', music_md,
            '--coverage', f'Day 1={music_tl}',
            '--allow-gaps', music_allow,
            '--json', '--strict',
        )
        self.assertEqual(music_res.returncode, 0, music_res.stdout + music_res.stderr)
        music_payload = json.loads(music_res.stdout)
        self.assertEqual(music_payload['warnings'], 0)
        self.assertEqual(music_payload['coverage'][0]['allowed_active_overlap_seconds'], 600.0)

        # Both single-digit (5:30) and >=100-minute (105:00) MM:SS duration strings parse cleanly.
        for spec, expected in (('5:30', 330.0), ('105:00', 6300.0)):
            mmss = cli('lint_lesson.py', md, '--coverage', spec, '--json')
            self.assertEqual(json.loads(mmss.stdout)['coverage'][0]['duration_seconds'], expected)


if __name__ == '__main__':
    unittest.main(verbosity=2)
