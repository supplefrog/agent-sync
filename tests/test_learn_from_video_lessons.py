"""learn-from-video captions, lesson lint, coverage gate and documentation contracts. Standard library only."""
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills' / 'learn-from-video' / 'scripts'
sys.path.insert(0, str(SCRIPTS))

from clean_vtt import (  # noqa: E402
    caption_intervals,
    compact_lines,
    expand_context_windows,
    find_cues,
    parse_vtt,
)

SKILL = SCRIPTS.parent


def cli(script, *args):
    return subprocess.run([sys.executable, '-B', str(SCRIPTS / script), *map(str, args)],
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


class CaptionCleanupTests(FileTests):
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


class CaptionSearchTests(unittest.TestCase):
    def test_compact_keeps_words_speaker_changes_gaps_and_time_anchors(self):
        cues = [
            dict(seconds=t, timestamp=f'00:00:{t:02}.000', text=f'{i}', speaker=s)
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
                sys.executable, str(SCRIPTS / 'clean_vtt.py'), str(path),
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
                sys.executable, str(SCRIPTS / 'clean_vtt.py'), str(cont),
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
                sys.executable, str(SCRIPTS / 'clean_vtt.py'), str(chap),
               '--start', '1800', '--end', '2160', '--format', 'compact', '--duration', '3600',
            ], check=True, capture_output=True, text=True, encoding='utf-8')
            self.assertNotIn('[gap ', cproc.stdout)

            # 3. Empty chapter slice [600..900] reports gap strictly inside [00:10:00–00:15:00].
            eproc = subprocess.run([
                sys.executable, str(SCRIPTS / 'clean_vtt.py'), str(chap),
               '--start', '600', '--end', '900', '--format', 'compact', '--duration', '3600',
            ], check=True, capture_output=True, text=True, encoding='utf-8')
            self.assertEqual(eproc.stdout.strip(), '[gap 00:10:00–00:15:00 (300s no captions)]')

            # 4. --source-origin shifts window bounds cleanly without fabricating a leading gap.
            oproc = subprocess.run([
                sys.executable, str(SCRIPTS / 'clean_vtt.py'), str(cont),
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
                sys.executable, str(SCRIPTS / 'clean_vtt.py'), str(overlap),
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
                sys.executable, str(SCRIPTS / 'clean_vtt.py'), str(past),
               '--end', '120', '--duration', '60', '--format', 'compact',
            ], check=True, capture_output=True, text=True, encoding='utf-8')
            self.assertNotIn('Out of bounds', pproc.stdout)
            self.assertNotIn('[gap ', pproc.stdout)

            nan_proc = subprocess.run([
                sys.executable, str(SCRIPTS / 'clean_vtt.py'), str(past),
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
                sys.executable, str(SCRIPTS / 'clean_vtt.py'), str(vtt),
               '--find', 'pressure drop', '--context', '16', '--format', 'compact',
            ], check=True, capture_output=True, text=True, encoding='utf-8')
            self.assertIn('Intro line', proc.stdout)
            self.assertIn('Key pressure drop here', proc.stdout)
            self.assertIn('Followup detail', proc.stdout)
            self.assertNotIn('Far away topic', proc.stdout)

            bad = subprocess.run([
                sys.executable, str(SCRIPTS / 'clean_vtt.py'), str(vtt),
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

    def test_multichapter_code_headings_and_bold_sources_pass(self):
        # Code headings, backticked `<svg>`, backticked OS paths, bold `## **Sources**`, and multi-chapter sets pass.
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

    def test_single_letter_math_unsafe_mathml_and_ordered_gaps_fail(self):
        # Single-letter $x$, $$a$$, unsupported MathML, MathML href, and non-contiguous plain ordered sources fail.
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

    def test_underscore_headings_and_nested_links_pass_but_cdata_fails(self):
        # Underscore code/plain headings and nested-bracket link labels pass; 2.-started <ol> and CDATA fail.
        clean = self.write('ok.md', """# Parity

## `get_user`

Read [See [2] for details](https://example.org/doc) [1].

## `getuser`

## foo_bar

## foobar

<details><summary>Check</summary>Answer.</details>

## Sources

[1] https://example.org/one — One
""")
        clean_res = cli('lint_lesson.py', clean, '--json', '--strict')
        self.assertEqual(clean_res.returncode, 0, clean_res.stdout + clean_res.stderr)

        broken = self.write('bad.md', """# Broken

Hello <![CDATA[><script>alert(1)</script>]]> world [2][3].

## Sources

2. https://example.org/two — Two
3. https://example.org/three — Three
""")
        broken_res = cli('lint_lesson.py', broken, '--json')
        self.assertEqual(broken_res.returncode, 1)
        broken_codes = {i['code'] for i in json.loads(broken_res.stdout)['issues'] if i['severity'] == 'error'}
        self.assertTrue({'raw_cdata', 'noncontiguous_ordered_sources'}.issubset(broken_codes), broken_codes)

    def test_split_bibliography_and_doctype_fail(self):
        # split ordered bibliography + PI/DOCTYPE fail lint; intraword __ and nested-bracket headings pass.
        clean = self.write('ok.md', """# Headings Parity

## foo__bar__baz

## foobarbaz

## [See [2] (note)](https://example.org/doc_(1))

Body text [1].

<details><summary>Check</summary>Answer.</details>

## Sources

1. https://example.org/one — One
""")
        clean_res = cli('lint_lesson.py', clean, '--json', '--strict')
        self.assertEqual(clean_res.returncode, 0, clean_res.stdout + clean_res.stderr)

        broken = self.write('bad.md', """# Broken

<?xml version="1.0"?>
<!DOCTYPE html>
Claims [1][2].

## Sources

1. https://example.org/one — First

Additional commentary splits the ordered list in Markdown:

2. https://example.org/two — Second
""")
        broken_res = cli('lint_lesson.py', broken, '--json')
        self.assertEqual(broken_res.returncode, 1)
        broken_codes = {i['code'] for i in json.loads(broken_res.stdout)['issues'] if i['severity'] == 'error'}
        self.assertTrue({'raw_xml_markup', 'noncontiguous_ordered_sources'}.issubset(broken_codes), broken_codes)

    def test_fenced_list_split_and_unicode_instructions_fail(self):
        # fenced split, Unicode PI / <?= / <!ENTITY fail lint;
        # code-inside-link bibliography heading, lazy continuation in <ol>, and <figure> figcaption pass.
        clean = self.write('ok.md', """# Parity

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
        clean_res = cli('lint_lesson.py', clean, '--json', '--strict')
        self.assertEqual(clean_res.returncode, 0, clean_res.stdout + clean_res.stderr)

        broken = self.write('bad.md', """# Broken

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
        broken_res = cli('lint_lesson.py', broken, '--json')
        self.assertEqual(broken_res.returncode, 1)
        broken_issues = [i for i in json.loads(broken_res.stdout)['issues'] if i['severity'] == 'error']
        broken_codes = {i['code'] for i in broken_issues}
        self.assertTrue({'raw_xml_markup', 'noncontiguous_ordered_sources'}.issubset(broken_codes), broken_issues)
        self.assertEqual(sum(1 for i in broken_issues if i['code'] == 'raw_xml_markup'), 3, broken_issues)

    def test_figure_markdown_and_indented_prose_rules(self):
        # emphasis-wrapped link heading, multiline <figcaption>, 1-space fence-like continuation,
        # and [1]/continuation/[2] paragraphs pass; whitespace PI, 2-space split prose, and <figure> without markdown="1" fail.
        clean = self.write('ok.md', """# Parity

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
        clean_res = cli('lint_lesson.py', clean, '--json', '--strict')
        self.assertEqual(clean_res.returncode, 0, clean_res.stdout + clean_res.stderr)

        broken = self.write('bad.md', """# Broken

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
        broken_res = cli('lint_lesson.py', broken, '--json')
        self.assertEqual(broken_res.returncode, 1)
        broken_codes = {i['code'] for i in json.loads(broken_res.stdout)['issues'] if i['severity'] == 'error'}
        self.assertTrue({
            'raw_xml_markup', 'raw_md_in_html_figure', 'noncontiguous_ordered_sources',
        }.issubset(broken_codes), broken_codes)


class LessonCoverageTests(FileTests):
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

    def test_duration_only_coverage_needs_timestamps_but_no_timeline(self):
        body = ('# Clip\n\nThe method works {stamp}[1].\n\n<details><summary>Check</summary>Answer.</details>\n\n'
                '## Sources\n\n[1] https://example.org/clip\n')
        stamped = self.write('stamped.md', body.format(stamp='at `00:00–08:30` '))
        self.assertEqual(cli('lint_lesson.py', stamped, '--coverage', '00:08:30', '--strict').returncode, 0)
        # Shorter than the 120s gap threshold, a lesson with no timestamps used to pass --strict.
        bare = self.write('bare.md', body.format(stamp=''))
        for duration in ('00:08:30', '00:01:30'):
            with self.subTest(duration=duration):
                result = cli('lint_lesson.py', bare, '--coverage', duration, '--strict')
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn('no timestamps found', result.stdout)
        short = self.write('short.md', body.format(stamp='at `00:00–01:10` '))
        self.assertEqual(cli('lint_lesson.py', short, '--coverage', '00:01:30', '--strict').returncode, 0)


class SkillContractTests(unittest.TestCase):
    def test_skill_warns_before_choosing_a_media_reader(self):
        entry = (SKILL / 'SKILL.md').read_text(encoding='utf-8')
        before_routes = entry.split('| Available inputs |', 1)[0].lower()
        # An MP4 read as plain text consumed 25k tokens without providing evidence.
        self.assertIn('input types', before_routes)
        self.assertIn('text or still-image reader', before_routes)
        self.assertIn('binary', before_routes)

    def test_skill_keeps_independent_audio_and_video_fallbacks(self):
        entry = (SKILL / 'SKILL.md').read_text(encoding='utf-8')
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
        root = SKILL
        entry = (root / 'SKILL.md').read_text(encoding='utf-8')
        # Every invocation pays for this file, so routing stays small and each guide loads on demand.
        self.assertLess(len(entry.encode('utf-8')), 3500)
        # Intent comes first, and every route appears once instead of being restated per section.
        self.assertLess(entry.index('## 1. Route by intent'), entry.index('| Available inputs |'))
        for guide in (root / 'references').glob('*.md'):
            self.assertEqual(entry.count(f'(references/{guide.name})'), 1, guide.name)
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

    def test_description_triggers_workflows_without_promising_coverage(self):
        entry = (SKILL / 'SKILL.md').read_text(encoding='utf-8')
        description = next(line for line in entry.splitlines() if line.startswith('description: '))[13:]
        self.assertLess(len(description), 420)
        self.assertIn('workflows', description)
        for doc in (SKILL / 'SKILL.md', *(SKILL / 'references').glob('*.md')):
            self.assertNotIn('guarantee', doc.read_text(encoding='utf-8').lower(), doc.name)

    def test_one_harness_attachment_cap_is_not_a_routing_rule(self):
        # A reader that can open a large short clip must not be sent to the long-recording pipeline.
        entry = (SKILL / 'SKILL.md').read_text(encoding='utf-8')
        self.assertNotRegex(entry, r'\b\d+ (?:MiB|MB)\b')
        self.assertIn('watch it directly', entry)

    def test_every_documented_flag_exists(self):
        sources = '\n'.join(p.read_text(encoding='utf-8') for p in SCRIPTS.glob('*.py'))
        accepted = set(re.findall(r'''['"](--[a-z][\w-]*)['"]''', sources))
        for doc in (SKILL / 'SKILL.md', *(SKILL / 'references').glob('*.md')):
            documented = set(re.findall(r'(?<![\w-])--[a-z][\w-]*', doc.read_text(encoding='utf-8')))
            self.assertLessEqual(documented, accepted, doc.name)

    def test_frontmatter_compatibility_is_quoted_yaml(self):
        frontmatter = (SKILL / 'SKILL.md').read_text(encoding='utf-8').split('---', 2)[1]
        # An unquoted colon inside this value once broke strict YAML loaders.
        compat_line = next(line for line in frontmatter.splitlines() if line.startswith('compatibility:'))
        self.assertTrue(compat_line.split(':', 1)[1].strip().startswith('"'))
        self.assertIn('\nname: learn-from-video\n', frontmatter)


if __name__ == '__main__':
    unittest.main()
