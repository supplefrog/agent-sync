"""learn-from-video offline reader. Needs markdown, beautifulsoup4, Pillow, PyYAML, websockets, FFmpeg and Chromium or Edge.

Set LEARN_FROM_VIDEO_CLIP to run the end-to-end test on a real, authorized clip (up to 600s) instead of a synthetic one.
"""
import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills' / 'learn-from-video' / 'scripts'
sys.path.insert(0, str(SCRIPTS))

from bs4 import BeautifulSoup  # noqa: E402
from PIL import Image  # noqa: E402
import yaml  # noqa: E402

from video_tools import probe  # noqa: E402
from render_lesson import render  # noqa: E402


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / 'lesson.md'
        self.output = self.root / 'reader.html'

    def write(self, text):
        self.source.write_text(text, encoding='utf-8')

    def test_plain_article_needs_no_project_or_figures(self):
        self.write('# A useful question\n\nFor a new reader.\n\n## Think it through\n\nExplain why.')
        result = render(self.source, self.output)
        self.assertEqual(result['image_count'], 0)
        self.assertFalse(result['semantic_review'])
        soup=BeautifulSoup(self.output.read_text(encoding='utf-8'),'html.parser')
        self.assertEqual(soup.h1.text, 'A useful question')
        self.assertFalse(soup.select('script[src],link[rel="stylesheet"]'))

    def test_native_mime_bytes_caption_answers_and_focus_markup(self):
        image=self.root/'native.png'
        Image.new('RGB',(90,60),'red').save(image,format='JPEG')
        self.write('# Fixture\n\n## Observe\n\n![A red field](native.png)\n\n*Fixture, not course evidence.*\n\n<details markdown="1"><summary>Reveal</summary>\n\nThe answer.\n\n</details>')
        before=self.source.read_bytes()
        render(self.source,self.output)
        soup=BeautifulSoup(self.output.read_text(encoding='utf-8'),'html.parser')
        self.assertTrue(soup.img['src'].startswith('data:image/jpeg;base64,'))
        self.assertEqual(base64.b64decode(soup.img['src'].split(',')[1]),image.read_bytes())
        self.assertEqual(soup.img.parent['aria-haspopup'],'dialog')
        self.assertIn('Fixture, not course evidence.',soup.figcaption.text)
        self.assertEqual(soup.select_one('details:not(.contents) summary').text,'Reveal')
        self.assertEqual(before,self.source.read_bytes())

    def test_command_clocks_and_ports_are_not_badges(self):
        commands = ['SET TIMEOUT 00:00:30', 'set timeout 00:00:30', 'sleep 0:30',
                    'kubectl port-forward pod/x 2222:22', '2222:22']
        self.write('# Commands\n\n' + ' '.join(f'`{cmd}`' for cmd in commands) + ' `Talk A 0:10-1:30`')
        render(self.source, self.output)
        soup = BeautifulSoup(self.output.read_text(encoding='utf-8'), 'html.parser')
        self.assertEqual([node.text for node in soup.select('main code')], commands)
        self.assertEqual([node.text for node in soup.select('.ts-badge')], ['Talk A 0:10–1:30'])

    def test_active_source_markup_cannot_execute(self):
        self.write('# Fixture\n\n<script>alert(1)</script><p onclick="alert(2)">Read</p><a href="java&#10;script:alert(3)">Unsafe link</a>')
        render(self.source,self.output)
        soup=BeautifulSoup(self.output.read_text(encoding='utf-8'),'html.parser')
        self.assertEqual(len(soup.find_all('script')),1) # only bundled reader script
        self.assertNotIn('alert(',soup.select_one('main').decode())

    def test_outside_assets_and_remote_images_rejected(self):
        for path in ('../outside.png','https://example.org/image.png'):
            with self.subTest(path=path):
                self.write(f'# Fixture\n\n![Image]({path})')
                with self.assertRaises(ValueError): render(self.source,self.output)
                self.assertFalse(self.output.exists())

    def test_existing_output_never_overwritten(self):
        self.write('# Fixture')
        self.output.write_text('preserve',encoding='utf-8')
        with self.assertRaises(ValueError): render(self.source,self.output)
        self.assertEqual(self.output.read_text(),'preserve')

    def test_missing_alt_and_duplicate_heading_ids_rejected(self):
        Image.new('RGB',(10,10),'blue').save(self.root/'x.png')
        for text in ('# Title\n\n![](x.png)', '# Title\n\n<h2 id="same">A</h2><h2 id="same">B</h2>'):
            self.write(text)
            with self.assertRaises(ValueError): render(self.source,self.output)

    def test_active_svg_rejected_and_simple_svg_preserved(self):
        svg=self.root/'diagram.svg'
        self.write('# Figure\n\n![Diagram](diagram.svg)')
        svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 40"><script>alert(1)</script></svg>')
        with self.assertRaises(ValueError): render(self.source,self.output)
        svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 40"><text x="2" y="20">Fixture</text></svg>')
        render(self.source,self.output)
        soup=BeautifulSoup(self.output.read_text(encoding='utf-8'),'html.parser')
        self.assertEqual(base64.b64decode(soup.img['src'].split(',')[1]),svg.read_bytes())

    def test_svg_animation_and_stylesheet_instructions_rejected(self):
        self.write('# Figure\n\n![Diagram](diagram.svg)')
        for markup in ('<animateTransform attributeName="transform"/>',
                       '<animateMotion path="M0 0 L10 10"/>',
                       '<?xml-stylesheet type="text/css" href="https://example.org/a.css"?>'):
            with self.subTest(markup=markup):
                (self.root/'diagram.svg').write_text(
                    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 40">'+markup+'</svg>')
                try:
                    with self.assertRaises(ValueError): render(self.source, self.output)
                finally:
                    self.output.unlink(missing_ok=True)

    def test_v23_multidomain_mathml_lang_aria_svg_url_and_sources_parity(self):
        svg = self.root / 'chart 01.svg'
        svg.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 40">'
            '<defs><linearGradient id="grad"><stop offset="0%" stop-color="#111"/></linearGradient></defs>'
            '<rect width="80" height="40" fill="url(\'#grad\')"/></svg>',
            encoding='utf-8',
        )
        self.write(
           '---\nlang: hi\n---\n'
            '# शीर्षक\n\n'
            '## Reading\n\n'
            '## सिद्धांत\n\n'
            'Ratio `1:100` stays code while timestamps `1:10` and `01:02:03` become badges [1][2].\n\n'
            '<math display="block"><mfrac><mi>x</mi><mn>2</mn></mfrac></math>\n\n'
            '```python\nx = 1\n```\n\n'
            '<table><thead><tr><th>Metric</th><th style="text-align:right">Value</th></tr></thead>'
            '<tbody><tr><th>Row A</th><td style="text-align:right">42</td></tr></tbody></table>\n\n'
            '![Percent encoded SVG](chart%2001.svg)\n\n'
            '*Caption with local gradient SVG.*\n\n'
            '> **Correction:** Fix the claim.\n\n'
            '## Sources of error\n\n'
           '- [1] This is prose about measurement error, not a bibliography.\n\n'
            '## References\n\n'
            '[1] [Attention paper](https://en.wikipedia.org/wiki/Attention_(machine_learning))\n'
            '[2] https://example.org/doc_(v2). — Second source\n'
        )
        res = render(self.source, self.output)
        self.assertEqual(res['lang'], 'hi')
        soup = BeautifulSoup(self.output.read_text(encoding='utf-8'), 'html.parser')
        self.assertEqual(soup.html['lang'], 'hi')
        # ## Reading auto-disambiguates rather than colliding with <main id="reading">.
        self.assertIsNotNone(soup.find('h2', id='section-reading'))
        # Devanagari heading preserves Unicode slug rather than collapsing to _1.
        self.assertIsNotNone(soup.find('h2', id='सिद्धांत'))
        # M:SS is a timestamp; an invalid clock stays literal.
        self.assertIn('1:100', [c.get_text() for c in soup.find_all('code')])
        self.assertEqual([b.get_text() for b in soup.select('.ts-badge')], ['1:10', '01:02:03'])
        # Presentation MathML preserved; language-python class preserved.
        self.assertIsNotNone(soup.find('mfrac'))
        self.assertIn('language-python', soup.find('pre').find('code').get('class', []))
        # Table region role, col vs row header scope, and safe alignment class.
        wrapper = soup.select_one('.table-scroll')
        self.assertEqual(wrapper.get('role'), 'region')
        self.assertEqual(soup.select_one('thead th')['scope'], 'col')
        self.assertEqual(soup.select_one('tbody th')['scope'], 'row')
        self.assertIn('align-right', soup.select_one('tbody td').get('class', []))
        # Epistemic note uses role="note" instead of unlabeled <aside>.
        note = soup.select_one('.epistemic-note')
        self.assertEqual(note.name, 'div')
        self.assertEqual(note.get('role'), 'note')
        # Multi-line References keeps Markdown <a href> and balanced parentheses; Sources of error untouched.
        s1 = soup.find(id='source-1')
        s2 = soup.find(id='source-2')
        self.assertIsNotNone(s1)
        self.assertEqual(s1.find('a')['href'], 'https://en.wikipedia.org/wiki/Attention_(machine_learning)')
        self.assertEqual(s2['data-source-url'], 'https://example.org/doc_(v2)')
        # Inline <svg> must fail loudly.
        bad = self.root / 'inline-svg.md'
        bad.write_text('# Bad\n\n<svg viewBox="0 0 10 10"><rect width="10" height="10"/></svg>\n', encoding='utf-8')
        with self.assertRaises(ValueError):
            render(bad, self.root / 'bad.html')
        # External SVG url() must still be rejected.
        ext_svg = self.root / 'ext.svg'
        ext_svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect fill="url(https://evil.test/a)"/></svg>', encoding='utf-8')
        bad2 = self.root / 'ext-svg.md'
        bad2.write_text('# Bad\n\n![Ext](ext.svg)\n', encoding='utf-8')
        with self.assertRaises(ValueError):
            render(bad2, self.root / 'bad2.html')

    def test_mathml_href_xss_protocol_relative_unc_and_unsupported_mathml(self):
        # Protocol-relative //, backslash UNC \\ and /\ links must be stripped; safe MathML (mmultiscripts + linethickness) kept; CSP hash present.
        self.write(
            '# Security\n\n'
            '<math><mfrac linethickness="0"><mi>n</mi><mi>k</mi></mfrac>'
            '<mmultiscripts><mi>F</mi><mn>1</mn><none/><mprescripts/><mn>2</mn><none/></mmultiscripts></math>\n\n'
            '<a href="//evil.example/payload">ProtoRel</a> '
            '<a href="\\\\evil.example/share/a">BackslashUNC</a> '
            '<a href="/\\evil.example/share/b">MixedUNC</a>\n'
        )
        render(self.source, self.output)
        soup = BeautifulSoup(self.output.read_text(encoding='utf-8'), 'html.parser')
        self.assertEqual(soup.find('mfrac').get('linethickness'), '0')
        self.assertIsNotNone(soup.find('mmultiscripts'))
        for label in ('ProtoRel', 'BackslashUNC', 'MixedUNC'):
            self.assertIsNone(soup.find('a', string=label).get('href'), label)
        csp_meta = soup.find('meta', attrs={'http-equiv': 'Content-Security-Policy'})
        self.assertIsNotNone(csp_meta)
        self.assertIn("'sha256-", csp_meta.get('content', ''))

        # MathML href (even inert #anchor or javascript:) must fail loudly for parity with lint.
        for name, snippet in (
            ('math-js-href', '<math><mi href="javascript:alert(1)">x</mi></math>'),
            ('math-hash-href', '<math><mi href="#reading">x</mi></math>'),
            ('bad-math-tag', '<math><maction actiontype="toggle"><mi>a</mi><mi>b</mi></maction></math>'),
            ('cdata-xss', 'Hello <![CDATA[><script>window.__pwn=1</script>]]> world.'),
            ('unc-img', '![Share](//nonexistent-host.invalid/share/img.png)'),
        ):
            with self.subTest(case=name):
                md = self.root / f'{name}.md'
                md.write_text(f'# Case {name}\n\n{snippet}\n', encoding='utf-8')
                with self.assertRaises(ValueError):
                    render(md, self.root / f'{name}.html')

    def test_details_heading_excluded_from_toc_and_hidden_figure_preserved(self):
        # Headings inside <details> must not appear in Contents TOC or subsequent table aria-labels.
        self.write(
            '# TOC Privacy\n\n'
            '## Visible Section\n\n'
            'Intro paragraph.\n\n'
            '<details markdown="1"><summary>Reveal proof</summary>\n\n'
            '### SecretProofHeading\n\n'
            'Hidden answer body.\n\n'
            '</details>\n\n'
            '| A | B |\n'
            '| --- | --- |\n'
            '| 1 | 2 |\n'
        )
        render(self.source, self.output)
        soup = BeautifulSoup(self.output.read_text(encoding='utf-8'), 'html.parser')
        toc_text = soup.select_one('.contents').get_text()
        self.assertIn('Visible Section', toc_text)
        self.assertNotIn('SecretProofHeading', toc_text)
        table_wrap = soup.select_one('.table-scroll')
        self.assertEqual(table_wrap.get('aria-label'), 'Scrollable table: Visible Section')

    def test_multiline_bracket_sources_with_unnumbered_continuation(self):
        self.write(
            '# Bibliography Continuation\n\n'
            'Claims [1] and [2].\n\n'
            '## Sources\n\n'
            '[1] [First](https://example.org/one)\n'
            'continuation note\n'
            '[2] [Second](https://example.org/two)\n'
        )
        render(self.source, self.output)
        soup = BeautifulSoup(self.output.read_text(encoding='utf-8'), 'html.parser')
        self.assertIsNotNone(soup.find(id='source-1'))
        self.assertIsNotNone(soup.find(id='source-2'))
        self.assertIn('continuation note', soup.find(id='source-1').get_text())
        self.assertEqual(len(soup.select('a.citation[data-cite]')), 2)

    def test_multiline_sources_each_get_an_anchor(self):
        self.write(
            '# Demo\n\n## Section\n\nClaims [1][2][3].\n\n## Sources\n\n'
            '[1] https://example.org/a — Alpha\n'
            '[2] https://example.org/b — Beta\n'
            '[3] https://example.org/c — Gamma\n'
        )
        render(self.source, self.output)
        soup = BeautifulSoup(self.output.read_text(encoding='utf-8'), 'html.parser')
        for idx in ('1', '2', '3'):
            self.assertIsNotNone(soup.find(id=f'source-{idx}'), f'Missing #source-{idx}')
        self.assertEqual(len(soup.select('a.citation')), 3)

    def test_skill_frontmatter_parses_as_yaml(self):
        text = (SCRIPTS.parent / 'SKILL.md').read_text(encoding='utf-8')
        self.assertEqual(yaml.safe_load(text.split('---', 2)[1])['name'], 'learn-from-video')


class PortableCopyTests(unittest.TestCase):
    """Run the real CLIs from a copied skill in a fresh folder. Proves mechanics, not teaching quality."""

    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix='portable-video-skill-')
        cls.addClassCleanup(temp.cleanup)
        cls.toolkit = Path(temp.name) / 'toolkit'
        shutil.copytree(SCRIPTS.parent, cls.toolkit, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        cls.work = Path(temp.name) / 'fresh-workspace'
        cls.work.mkdir()
        clip = cls.work / 'segment.mp4'
        if os.environ.get('LEARN_FROM_VIDEO_CLIP'):
            shutil.copy2(os.environ['LEARN_FROM_VIDEO_CLIP'], clip)
        else:
            subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=10',
                            '-t', '4', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(clip)], check=True, timeout=40)
        cls.duration = float(probe(clip)['format']['duration'])

    def run_cli(self, script, *args, expect=0):
        result = subprocess.run([sys.executable, '-B', str(self.toolkit / 'scripts' / script), *map(str, args)],
                                cwd=self.work, env={**os.environ, 'PYTHONPATH': ''}, capture_output=True,
                                text=True, encoding='utf-8', timeout=220)
        self.assertEqual(result.returncode, expect, f'{script}: {result.stderr[-1800:]}{result.stdout[-1800:]}')
        return result.stdout

    def load(self, name):
        return json.loads((self.work / name).read_text(encoding='utf-8'))

    def test_clip_to_illustrated_reader(self):
        stills = json.loads(self.run_cli('video_tools.py', 'still', 'segment.mp4', '--output', 'frames',
                                         '--times', 0, self.duration / 2))
        self.assertEqual(len(stills['frames']), 2)
        self.run_cli('video_tools.py', 'frames', 'segment.mp4', '--end', min(self.duration, 4),
                     '--tiles', 6, '--output', 'preview.jpg')
        end = int(self.duration + 0.5)
        (self.work / 'lesson.md').write_text(
            '# From a frame to an explanation\n\n## Observe before interpreting\n\n'
            f'Fixture interval: `0:00-{end // 60}:{end % 60:02}`.\n\n'
            '![An unreviewed frame from the supplied clip](frames/frame-001.png)\n\n'
            '*Source capture; semantic review pending.*\n\n## What has been established?\n\n'
            '<details markdown="1"><summary>Check your answer</summary>\n\n'
            'Only that the source decoded and this reader works.\n\n</details>\n', encoding='utf-8')
        self.run_cli('lint_lesson.py', 'lesson.md', '--coverage', self.duration, '--strict')
        self.run_cli('render_lesson.py', 'lesson.md', 'reader.html')
        self.run_cli('check_reader.py', 'reader.html', '--output', 'browser')
        self.assertEqual(self.load('browser/checks.json')['structure']['image_count'], 1)
        self.assertEqual(self.load('browser/checks.json')['answer_count'], 1)
        with Image.open(self.work / 'browser/reader-1440.jpg') as shot:
            self.assertEqual((shot.format, shot.size), ('JPEG', (1440, 1000)))

    def test_plain_article_passes_the_browser_check(self):
        self.render_plain('plain')
        self.run_cli('check_reader.py', 'plain.html', '--output', 'plain-browser', '--lossless')
        with Image.open(self.work / 'plain-browser/reader-320.png') as shot:
            self.assertEqual((shot.format, shot.size), ('PNG', (320, 1000)))
        self.assertEqual(self.load('plain-browser/checks.json')['structure']['image_count'], 0)

    def test_browser_check_rejects_an_overflowing_layout(self):
        self.render_plain('broken')
        page = self.work / 'broken.html'
        page.write_text(page.read_text(encoding='utf-8').replace('</style>', 'body{min-width:1200px}</style>'),
                        encoding='utf-8')
        self.run_cli('check_reader.py', 'broken.html', '--output', 'broken-browser', expect=1)
        checks = self.load('broken-browser/checks.json')
        self.assertEqual(checks['status'], 'blocked')
        self.assertIn('Layout overflow', checks['error'])

    def render_plain(self, name):
        (self.work / f'{name}.md').write_text(
            '# A plain article\n\nThis fixture tests the no-image path.\n\n## A useful distinction\n\n'
            'Rendering a paragraph is not a test of whether it teaches.\n', encoding='utf-8')
        self.run_cli('render_lesson.py', f'{name}.md', f'{name}.html')


if __name__ == '__main__':
    unittest.main()
