"""Check Markdown lessons and coursebooks for editorial contract violations."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import sys

from lesson_grammar import (
    BOILERPLATE_RE,
    INLINE_CITE_RE,
    MATHML_TAGS,
    PROSE_LEAK_RE,
    SOURCE_DEF_LINE_RE,
    SOURCES_HEADING_RE,
    TS_INLINE_RE,
    TS_RANGE_RE,
    parse_timestamp_seconds,
    plain_heading_text,
    slugify_heading,
    strip_frontmatter,
)

# Match Python-Markdown's fenced_code extension (column-0 fences only) so 1-3 space indented
# lines inside list continuations are never falsely treated as opening a code fence.
FENCE = re.compile(r'^(`{3,}|~{3,})(.*)$')
INLINE_CODE = re.compile(r'(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)', re.DOTALL)
HEADING = re.compile(r'^ {0,3}(#{1,6})[ \t]+(.+?)\s*#*\s*$')
LIST = re.compile(r'^ {0,3}(?:[-+*]|\d+[.)])[ \t]+\S')
IMAGE = re.compile(r'(?<!\\)!\[[^\]]*\](?:\(([^()\n]*(?:\([^()\n]*\)[^()\n]*)*)\)|\[[^\]]*\])')
# Allow one level of nested brackets inside link labels (e.g. `[See [1] for details](https://...)`).
LINK_SPAN = re.compile(r'(?<!!)\[(?:[^\[\]\n]|\[[^\[\]\n]*\])*\]\((?:[^()\n]|\([^()\n]*\))*\)')
CAPTION = re.compile(r'^\s*(?:\*[^*\n]+\*|_[^_\n]+_|(?:Figure\s+\d+[.:]|Caption:)\s+\S.+)\s*$', re.I)
MATH = re.compile(r'(?<![\\$])(\${1,2})(?![$\s])(.+?)(?<![\\$\s])\1(?![\d$])')
DISPLAY_MATH = re.compile(r'(?m)^[ \t]*\$\$[ \t]*\n([\s\S]*?)^[ \t]*\$\$[ \t]*$')
MATH_TOKEN = re.compile(
    r'\\|[\^_=+*/<>±≤≥√∑]|[α-ωΑ-Ω]|'
    r'\b(?:alpha|beta|gamma|delta|epsilon|zeta|eta|theta|iota|kappa|lambda|mu|nu|'
    r'xi|omicron|pi|rho|sigma|tau|upsilon|phi|chi|psi|omega)\b|'
    r'^\s*[A-Za-z]\s*$',
    re.I,
)
# Flag accidental formatting/control tag leakage in backticks (`<details>`, `N<sub>e</sub>`, `<em>x</em>`)
# without false-positiving on generics (`Vec<T>`, `Promise<void>`) or HTML tutorial code (`<div>`).
BACKTICKED_CONTROL_HTML = re.compile(
    r'^\s*</?(?:details|summary|figcaption|em|strong|sub|sup|br|hr)\b[^>]*>\s*$|'
    r'</?(?:em|strong|sub|sup)\b[^>]*>',
    re.I,
)
INLINE_SVG_RE = re.compile(r'<svg\b', re.I)
MATHML_BLOCK_RE = re.compile(r'<math\b[^>]*>[\s\S]*?</math>', re.I)
HTML_TAG_RE = re.compile(r'<(?P<close>/?)(?P<name>[A-Za-z][\w:-]*)(?P<attrs>[^>]*)>')
UNSAFE_MATHML_ATTR_RE = re.compile(r'\b(?:href|xlink:href|on[a-z]+)\s*=', re.I)
ABSOLUTE_IMG_PATH_RE = re.compile(r'^(?:[A-Za-z]:[\\/]|/(?:Users|home|tmp|var/folders)/|file:///)', re.I)

SPELLING_PAIRS = (
    (r'behaviours?', r'behaviors?'), (r'colours?(?:ed|ing)?', r'colors?(?:ed|ing)?'),
    (r'centres?', r'centers?'), (r'favourites?', r'favorites?'),
    (r'organis(?:e[ds]?|ing|ations?)', r'organiz(?:e[ds]?|ing|ations?)'),
    (r'recognis(?:e[ds]?|ing)', r'recogniz(?:e[ds]?|ing)'),
    (r'analys(?:e[ds]?|ing)', r'analyz(?:e[ds]?|ing)'),
)


def unfenced(lines):
    """Mask fenced code blocks while retaining original line numbering."""
    fence = None
    for line in lines:
        marker = FENCE.match(line)
        if not fence and marker:
            fence = marker[1]
            yield ''
        elif fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = None
            yield ''
        else:
            yield line


def _mask_relative_image_targets(line):
    """Mask clean relative Markdown image destinations so deliverable figures like frames/frame-001.png pass."""
    def repl(match):
        dest = (match.group(1) or '').strip()
        if dest and not ABSOLUTE_IMG_PATH_RE.match(dest):
            return match.group(0).replace(dest, ' ' * len(dest), 1)
        return match.group(0)
    return IMAGE.sub(repl, line)


def _is_raw_math_match(delimiter, body):
    # Display $$...$$ is never currency; inline $...$ matches symbolic math tokens or single-letter variables.
    if delimiter == '$$':
        return bool(body.strip())
    return bool(MATH_TOKEN.search(body))


def scan(path, report):
    raw_text = path.read_text(encoding='utf-8-sig')
    _meta, body_text, line_offset = strip_frontmatter(raw_text)
    raw_lines = body_text.splitlines()
    lines = list(unfenced(raw_lines))

    joined = '\n'.join(lines)
    for match in DISPLAY_MATH.finditer(joined):
        if match[1].strip():
            report(path, joined.count('\n', 0, match.start()) + 1 + line_offset, 'error',
                   'raw_math', 'Raw LaTeX display math; use Unicode or Presentation MathML (<math>)')

    code_times = []
    for match in INLINE_CODE.finditer(joined):
        number = joined.count('\n', 0, match.start()) + 1 + line_offset
        code_text = match[2]
        if BACKTICKED_CONTROL_HTML.search(code_text):
            report(path, number, 'error', 'backticked_html', 'Formatting or lesson-control HTML tag inside inline backticks')
        if TS_INLINE_RE.search(code_text):
            code_times.append(number)
            for rmatch in TS_RANGE_RE.finditer(code_text):
                if parse_timestamp_seconds(rmatch[1]) > parse_timestamp_seconds(rmatch[2]):
                    report(path, number, 'error', 'malformed_timestamp_range',
                           f'Timestamp range start exceeds end: {rmatch[0]}')

    prose_joined = INLINE_CODE.sub(lambda match: re.sub(r'[^\n]', ' ', match[0]), joined)
    prose = prose_joined.split('\n')

    # Check MathML blocks in prose for unsupported tags or unsafe link/event attributes (parity with render_lesson.py).
    for mblock in MATHML_BLOCK_RE.finditer(prose_joined):
        block_line = prose_joined.count('\n', 0, mblock.start()) + 1 + line_offset
        for tmatch in HTML_TAG_RE.finditer(mblock.group(0)):
            tname = tmatch.group('name').lower()
            if tname not in MATHML_TAGS:
                report(path, block_line, 'error', 'unsupported_mathml',
                       f'Unsupported MathML element <{tname}>; rewrite using supported Presentation MathML')
            if not tmatch.group('close') and UNSAFE_MATHML_ATTR_RE.search(tmatch.group('attrs')):
                report(path, block_line, 'error', 'unsafe_mathml_attr',
                       f'Active or link attribute is not allowed on MathML element <{tname}>')

    definitions = {}
    ordered_runs = []
    current_ordered_run = []
    saw_blank_in_ordered_run = False
    citations = []
    sources_level = None
    saw_sources = False
    in_list = False
    in_figure = False
    figure_has_markdown_attr = False
    plain_times = []
    punctuation = {'before': [], 'after': []}
    h1_lines = []
    seen_heading_slugs = {}

    def flush_ordered_run():
        nonlocal current_ordered_run, saw_blank_in_ordered_run
        if current_ordered_run:
            ordered_runs.append(current_ordered_run)
            current_ordered_run = []
        saw_blank_in_ordered_run = False

    for index, line in enumerate(prose):
        number = index + 1 + line_offset

        # Prose-only leakage and inline <svg> checks run after inline-code masking so `<div>`, `<svg>`,
        # and backticked OS path examples in technical tutorials pass cleanly.
        check_line = _mask_relative_image_targets(line)
        if PROSE_LEAK_RE.search(check_line):
            report(path, number, 'error', 'pipeline_leakage', 'Private path, clip offset, or pipeline filename in prose')
        if INLINE_SVG_RE.search(line):
            report(path, number, 'error', 'inline_svg',
                   'Inline <svg> is not supported by render_lesson.py; link a local .svg file instead')
        if re.search(r'<!\[CDATA\[', line, re.I):
            report(path, number, 'error', 'raw_cdata',
                   'Raw CDATA markup is not allowed in lesson Markdown')
        if re.search(r'<\?(?:[^\s>]|$)|<\?[^>]*>|<!(?:DOCTYPE|ENTITY|ELEMENT|ATTLIST|NOTATION)\b', line, re.I):
            report(path, number, 'error', 'raw_xml_markup',
                   'XML processing instructions and DOCTYPE/DTD declarations are not allowed in lesson Markdown')

        # Parse headings from unmasked lines so `## \`join\`` and `## \`split\`` keep distinct slugs
        # and `## **Sources**` is recognized identically to render_lesson.py.
        heading = HEADING.match(lines[index])
        if heading:
            level = len(heading[1])
            heading_text = plain_heading_text(heading[2])
            if level == 1:
                h1_lines.append(number)
            else:
                slug = slugify_heading(heading_text)
                if slug in seen_heading_slugs:
                    report(path, number, 'error', 'duplicate_heading',
                           f'Duplicate heading slug "{slug}" (first seen at line {seen_heading_slugs[slug]})')
                else:
                    seen_heading_slugs[slug] = number
            if sources_level is not None and level <= sources_level:
                flush_ordered_run()
                sources_level = None
            elif sources_level is not None:
                # A subheading inside ## Sources splits any active <ol> list in Python-Markdown.
                flush_ordered_run()
            if level in {2, 3} and SOURCES_HEADING_RE.match(heading_text):
                sources_level = level
                saw_sources = True

        in_sources = sources_level is not None
        # Python-Markdown's fenced_code extension only recognizes column-0 fences (not 1-3 space indented);
        # match that exact rule so 1-3 space fence-like continuations inside ordered lists stay contiguous.
        is_top_fence = (
            lines[index] == ''
            and bool(raw_lines[index].strip())
            and not raw_lines[index].startswith((' ', '\t'))
            and bool(FENCE.match(raw_lines[index]))
        )
        definition = SOURCE_DEF_LINE_RE.match(line) if in_sources else None
        if definition:
            bracket_num, ordered_num = definition[1], definition[2]
            source_id = int(bracket_num or ordered_num)
            if ordered_num is not None:
                current_ordered_run.append((source_id, number))
                saw_blank_in_ordered_run = False
            else:
                flush_ordered_run()
            if source_id in definitions:
                report(path, number, 'error', 'duplicate_source', f'Duplicate source [{source_id}]')
            definitions[source_id] = number
        elif in_sources:
            if is_top_fence:
                flush_ordered_run()
            elif not line.strip():
                if current_ordered_run:
                    saw_blank_in_ordered_run = True
            elif not heading and not line.startswith(('    ', '\t')):
                # Python-Markdown requires 4 spaces (or a tab) to continue an <ol> item past a blank line;
                # 0-3 space indented prose after a blank line, or any block starter, splits the <ol>.
                is_block_starter = bool(re.match(r'^ {0,3}(?:[-+*][ \t]+\S|>|\||(?:---|\*\*\*|___)\s*$)', line))
                if saw_blank_in_ordered_run or is_block_starter:
                    flush_ordered_run()
        elif not heading:
            # Skip link text `[label](url)` when scanning inline citations (matches render_lesson.py).
            cite_line = LINK_SPAN.sub(lambda m: ' ' * len(m.group(0)), line)
            for match in INLINE_CITE_RE.finditer(cite_line):
                citations.append((int(match[1]), number))
                if cite_line[match.start() - 1:match.start()] == '.':
                    punctuation['before'].append(number)
                if cite_line[match.end():match.end() + 1] == '.':
                    punctuation['after'].append(number)

        if any(_is_raw_math_match(match[1], match[2]) for match in MATH.finditer(line)):
            report(path, number, 'error', 'raw_math',
                   'Raw LaTeX math in lesson prose; use Unicode or Presentation MathML (<math>)')
        if re.search(r'\[NEW:[^\]]*\]', line, re.I):
            report(path, number, 'error', 'new_tag', 'Leftover [NEW:...] marker')
        if re.search(r'(?<!\\)~~\S.*?~~', line):
            report(path, number, 'error', 'strikethrough', 'Literal Markdown strikethrough')
        if BOILERPLATE_RE.search(line):
            report(path, number, 'warning', 'boilerplate_disclaimer',
                   'Generic boilerplate disclaimer; replace with specific scope/methodological boundary or cut')
        if TS_INLINE_RE.search(line):
            plain_times.append(number)
            for rmatch in TS_RANGE_RE.finditer(line):
                if parse_timestamp_seconds(rmatch[1]) > parse_timestamp_seconds(rmatch[2]):
                    report(path, number, 'error', 'malformed_timestamp_range',
                           f'Timestamp range start exceeds end: {rmatch[0]}')

        if LIST.match(line):
            previous = prose[index - 1] if index else ''
            if previous.strip() and not in_list and not HEADING.match(lines[index - 1] if index else '') and not re.match(
                    r'\s*(?:[>|<]|\*\*\*|---|___)', previous):
                report(path, number, 'error', 'collapsed_list', 'Add a blank line before the list')
            in_list = True
        elif not line.strip() or heading or is_top_fence or re.match(r'^ {0,3}(?:>|\||(?:---|\*\*\*|___)\s*$)', line):
            in_list = False

        fig_open = re.search(r'<figure\b([^>]*)>', line, re.I)
        if fig_open:
            in_figure = True
            figure_has_markdown_attr = bool(re.search(r'\bmarkdown\s*=\s*["\']?(?:1|block|span)\b', fig_open.group(1), re.I))
        images = list(IMAGE.finditer(line))
        if images:
            if in_figure and not figure_has_markdown_attr:
                report(path, number, 'error', 'raw_md_in_html_figure',
                       'Add markdown="1" to <figure> (or use <img>) so Markdown image syntax renders instead of literal text')
            following = next((item for item in prose[index + 1:] if item.strip()), '')
            has_caption = bool(CAPTION.match(following))
            if not has_caption:
                fig_chunk = []
                for ahead in prose[index + 1:]:
                    fig_chunk.append(ahead)
                    if re.search(r'</figcaption\s*>|</figure\s*>', ahead, re.I):
                        break
                    if not in_figure and not ahead.strip() and fig_chunk:
                        continue
                fig_text = '\n'.join(fig_chunk)
                if re.search(r'<figcaption\b[^>]*>[\s\S]*?\S[\s\S]*?</figcaption\s*>', fig_text, re.I):
                    has_caption = True
            if len(images) > 1 or not has_caption:
                report(path, number, 'error', 'uncaptioned_image', 'Add a visible caption below each image')
        if re.search(r'</figure\s*>', line, re.I):
            in_figure = False
            figure_has_markdown_attr = False

    # Plain ordered bibliography lists (`2. ...` / `3. ...`, `1. ...` / `3. ...`, or lists split by prose/subheadings)
    # are renumbered from 1 sequentially per <ol> by Python-Markdown, leaving mismatched citations inert.
    flush_ordered_run()
    for run in ordered_runs:
        for offset, (num, line_no) in enumerate(run):
            if num != 1 + offset:
                report(path, line_no, 'error', 'noncontiguous_ordered_sources',
                       f'Ordered source {num}. does not match Markdown sequential 1-based <ol> numbering; start at 1. contiguously or use [N] entries')
                break

    if saw_sources and not definitions:
        report(path, 1, 'warning', 'missing_source_ids', 'Sources/References section has no numbered definitions')
    if definitions and sorted(definitions) != list(range(1, len(definitions) + 1)):
        report(path, min(definitions.values()), 'warning', 'noncontiguous_source_ids',
               'Source IDs should form a sequence starting at 1')
    styles = [
        ('mixed_timestamps', 'timestamps', backticked, numbers[0],
         'Use consistent backticks around source timestamps')
        for backticked, numbers in ((True, code_times), (False, plain_times)) if numbers
    ]
    styles.extend(
        ('mixed_citation_punctuation', 'punctuation', side, numbers[0],
         'Place citations consistently relative to the period')
        for side, numbers in punctuation.items() if numbers
    )
    words = '\n'.join(prose)
    for uk, us in SPELLING_PAIRS:
        for variant in (uk, us):
            match = re.search(rf'\b{variant}\b', words, re.I)
            if match:
                number = words.count('\n', 0, match.start()) + 1 + line_offset
                styles.append(('mixed_spelling', uk, variant, number,
                               f'Use a consistent spelling for {match[0]}'))
    has_checks = bool(re.search(r'<details\b[^>]*>[\s\S]*?<summary\b[^>]*>[\s\S]*?</details>', words, re.I))
    return definitions, citations, saw_sources, styles, h1_lines, has_checks


def lint(paths):
    issues = []

    def report(path, line, severity, code, message):
        issues.append({'file': str(path), 'line': line, 'severity': severity,
                       'code': code, 'message': message})

    documents = {}
    available = defaultdict(list)
    variants = defaultdict(set)
    for path in paths:
        try:
            documents[path] = scan(path, report)
        except (OSError, UnicodeError) as exc:
            report(path, 1, 'error', 'unreadable_file', str(exc))
            continue
        for source_id in documents[path][0]:
            available[source_id].append(path)

    # Multi-file coursebook sets allow 0-1 H1 per file (at least 1 across the set) and evaluate
    # retrieval checks across the set, so chapter/reference files (`ch02.md`, `refs.md`) pass cleanly.
    multi_file = len(documents) > 1
    total_h1 = sum(len(doc[4]) for doc in documents.values())
    any_checks = any(doc[5] for doc in documents.values())
    for path, (_, _, _, _, h1_lines, has_checks) in documents.items():
        if len(h1_lines) > 1:
            report(path, h1_lines[1], 'error', 'h1_count',
                   f'Expected at most one top-level # heading per file (found {len(h1_lines)})')
        elif not multi_file and len(h1_lines) != 1:
            report(path, 1, 'error', 'h1_count', 'Expected exactly one top-level # heading (found 0)')
        if not multi_file and not has_checks:
            report(path, 1, 'warning', 'missing_retrieval_checks', 'Add a collapsible retrieval check')
    if multi_file and documents:
        if total_h1 == 0:
            report(next(iter(documents)), 1, 'error', 'h1_count',
                   'Expected at least one top-level # heading across the multi-file lesson set')
        if not any_checks:
            report(next(iter(documents)), 1, 'warning', 'missing_retrieval_checks',
                   'Add a collapsible retrieval check')

    if documents and not available and not any(doc[2] for doc in documents.values()):
        report(next(iter(documents)), 1, 'warning', 'missing_source_ids',
               'No numbered definitions under a Sources or References heading')
    used = set()
    for path, (definitions, citations, saw_sources, styles, _, _) in documents.items():
        for code, group, variant, number, message in sorted(styles, key=lambda item: item[3]):
            seen = variants[group]
            if len(seen) == 1 and variant not in seen:
                report(path, number, 'warning', code, message)
            seen.add(variant)
        for source_id, number in citations:
            candidates = [path] if source_id in definitions else []
            if not saw_sources:
                candidates = available[source_id]
            if len(candidates) == 1:
                used.add((candidates[0], source_id))
            else:
                reason = 'Ambiguous' if candidates else 'Undefined'
                report(path, number, 'error', 'broken_citation', f'{reason} source citation [{source_id}]')
    for path, (definitions, _, _, _, _, _) in documents.items():
        for source_id, number in definitions.items():
            if (path, source_id) not in used:
                report(path, number, 'error', 'orphan_source', f'Source [{source_id}] is never cited')
    return sorted(issues, key=lambda item: (item['file'], item['line'], item['code']))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manuscripts', type=Path, nargs='+')
    parser.add_argument('--json', action='store_true', help='Emit a machine-readable report')
    parser.add_argument('--strict', action='store_true', help='Fail on warnings as well as errors')
    args = parser.parse_args()
    issues = lint(args.manuscripts)
    errors = sum(item['severity'] == 'error' for item in issues)
    warnings = len(issues) - errors
    if args.json:
        print(json.dumps({'errors': errors, 'warnings': warnings, 'issues': issues}, indent=2))
    else:
        for item in issues:
            print('{file}:{line}: {severity} [{code}] {message}'.format(**item))
        print(f'{errors} errors, {warnings} warnings')
    return int(bool(errors or (args.strict and warnings)))


if __name__ == '__main__':
    sys.exit(main())
