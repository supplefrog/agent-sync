"""Check Markdown lessons and coursebooks for editorial contract violations."""

import argparse
from collections import defaultdict
import json
import math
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
from media_common import format_stamp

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


VERIFIED_SKIP_REASONS = {'silence_and_frozen_visuals', 'silence_no_video'}
HTML_COMMENT_RE = re.compile(r'<!--[\s\S]*?-->')


def _normalize_label(label):
    return ' '.join(str(label).strip().casefold().split())


def _parse_time_seconds(raw, *, allow_zero=True):
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = float(raw)
    elif isinstance(raw, str):
        text = raw.strip()
        if not text:
            raise ValueError('Time value cannot be empty (use seconds, MM:SS, or HH:MM:SS)')
        if ':' in text and re.fullmatch(r'(?:\d{1,2}:[0-5]\d:[0-5]\d|\d{1,}:[0-5]\d)', text):
            val = float(parse_timestamp_seconds(text))
        else:
            try:
                val = float(text)
            except ValueError:
                raise ValueError(f'Invalid time value {raw!r}; use seconds, MM:SS, or HH:MM:SS') from None
    else:
        raise ValueError(f'Invalid time value: {raw!r}')
    if not math.isfinite(val) or val < 0 or (not allow_zero and val <= 0):
        raise ValueError(f'Invalid duration/time value: {raw!r}')
    return val


def _format_duration_human(seconds):
    total = max(0, int(round(seconds)))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f'{h}h {m:02d}m {s:02d}s'
    if m:
        return f'{m}m {s:02d}s'
    return f'{s}s'


def _merge_spans(spans):
    ordered = sorted((float(s), float(e)) for s, e in spans if e > s)
    merged = []
    for start, end in ordered:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _parse_coverage_specs(raw_specs, manuscripts):
    specs = []
    resolved_files = [(p, p.resolve()) for p in manuscripts]
    for raw in raw_specs:
        if '=' in raw:
            target, value = raw.split('=', 1)
            target, value = target.strip(), value.strip()
            if not target or not value:
                raise ValueError(f'Invalid --coverage spec (expected TARGET=DURATION_OR_TIMELINE): {raw!r}')
        else:
            target, value = None, raw.strip()
            if not value:
                raise ValueError('Empty --coverage spec')

        val_path = Path(value)
        skipped_spans = []
        active_segments = []
        if val_path.is_file() or value.lower().endswith('.json'):
            if not val_path.is_file():
                raise ValueError(f'Coverage timeline file not found: {value}')
            data = json.loads(val_path.read_text(encoding='utf-8-sig'))
            duration = _parse_time_seconds(data.get('duration_seconds'), allow_zero=False)
            for span in data.get('skipped_spans', []):
                if span.get('reason') not in VERIFIED_SKIP_REASONS:
                    continue
                s = _parse_time_seconds(span['start'], allow_zero=True)
                e = _parse_time_seconds(span['end'], allow_zero=True)
                if e > s:
                    skipped_spans.append((max(0.0, s), min(duration, e)))
            for seg in data.get('active_segments', []):
                s = _parse_time_seconds(seg['start'], allow_zero=True)
                e = _parse_time_seconds(seg['end'], allow_zero=True)
                if e > s:
                    active_segments.append((max(0.0, s), min(duration, e)))
        else:
            duration = _parse_time_seconds(value, allow_zero=False)

        if target is None:
            specs.append({
                'scope': 'all',
                'target_path': None,
                'label': None,
                'norm_label': None,
                'duration': duration,
                'skipped_spans': skipped_spans,
                'active_segments': active_segments,
            })
            continue

        # Match target to a passed manuscript path (exact, resolved, or unique basename), else treat as recording label.
        target_path = None
        target_norm = target.casefold()
        for orig, res in resolved_files:
            if str(orig).casefold() == target_norm or str(res).casefold() == target_norm:
                target_path = orig
                break
        if target_path is None:
            by_name = [orig for orig, _ in resolved_files if orig.name.casefold() == target_norm]
            if len(by_name) == 1:
                target_path = by_name[0]
            elif len(by_name) > 1:
                raise ValueError(f'Ambiguous manuscript basename in --coverage target {target!r}; use a fuller path')

        if target_path is not None:
            specs.append({
                'scope': 'file',
                'target_path': target_path,
                'label': target_path.name,
                'norm_label': _normalize_label(target_path.name),
                'duration': duration,
                'skipped_spans': skipped_spans,
                'active_segments': active_segments,
            })
        else:
            specs.append({
                'scope': 'label',
                'target_path': None,
                'label': target,
                'norm_label': _normalize_label(target),
                'duration': duration,
                'skipped_spans': skipped_spans,
                'active_segments': active_segments,
            })

    all_count = sum(1 for s in specs if s['scope'] == 'all')
    if all_count > 1 or (all_count == 1 and len(specs) > 1):
        raise ValueError(
            'Multiple --coverage specifications require explicit TARGET=SPEC labels or filenames '
            '(cannot combine unlabelled --coverage specs)'
        )
    return specs


def _load_allow_gaps(path):
    raw = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    entries = raw.get('gaps', []) if isinstance(raw, dict) else raw
    if not isinstance(entries, list):
        raise ValueError('--allow-gaps JSON must be a list or an object with a "gaps" list')
    allowed = []
    for idx, item in enumerate(entries, 1):
        if not isinstance(item, dict):
            raise ValueError(f'--allow-gaps entry {idx} must be an object')
        start = _parse_time_seconds(item.get('start'), allow_zero=True)
        end = _parse_time_seconds(item.get('end'), allow_zero=True)
        raw_reason = item.get('reason')
        if end <= start:
            raise ValueError(f'--allow-gaps entry {idx} must have end > start')
        if not isinstance(raw_reason, str) or not raw_reason.strip():
            raise ValueError(f'--allow-gaps entry {idx} requires a non-empty string reason')
        reason = raw_reason.strip()
        raw_source = item.get('source')
        if raw_source is not None and (not isinstance(raw_source, str) or not raw_source.strip()):
            raise ValueError(f'--allow-gaps entry {idx} source must be a non-empty string when provided')
        audio_verified = item.get('audio_verified', False)
        if not isinstance(audio_verified, bool):
            raise ValueError(f'--allow-gaps entry {idx} audio_verified must be a boolean when provided')
        allowed.append({
            'start': start,
            'end': end,
            'reason': reason,
            'source': _normalize_label(raw_source) if raw_source else None,
            'raw_source': raw_source.strip() if raw_source else None,
            'audio_verified': audio_verified,
        })
    return allowed


def _match_label_in_text(text, label_patterns, *, at_end=False):
    for norm_label, pat, end_pat in label_patterns:
        if (end_pat if at_end else pat).search(text):
            return norm_label
    return None


def _extract_coverage_refs(path, known_labels):
    raw_text = path.read_text(encoding='utf-8-sig')
    _meta, body_text, line_offset = strip_frontmatter(raw_text)
    # Mask fenced code first, then strip hidden HTML comments while preserving newlines.
    unfenced_body = '\n'.join(unfenced(body_text.splitlines()))
    visible_body = HTML_COMMENT_RE.sub(lambda m: re.sub(r'[^\n]', ' ', m.group(0)), unfenced_body)
    lines = visible_body.splitlines()
    ordered_labels = sorted(set(known_labels), key=len, reverse=True)
    label_patterns = [
        (
            lbl,
            re.compile(rf'(?<![A-Za-z0-9]){re.escape(lbl)}(?![A-Za-z0-9])', re.I),
            re.compile(rf'(?<![A-Za-z0-9]){re.escape(lbl)}(?:\s+at\b)?[\s:,\-–—()\[\]~]*$', re.I),
        )
        for lbl in ordered_labels
    ]

    refs = []
    sources_level = None
    heading_labels = []

    def emit_from_chunk(chunk_text, line_no, prefix_before, inherited_label, *, is_code):
        range_spans = []
        for rmatch in TS_RANGE_RE.finditer(chunk_text):
            t1 = parse_timestamp_seconds(rmatch[1])
            t2 = parse_timestamp_seconds(rmatch[2])
            range_spans.append((rmatch.start(), rmatch.end()))
            if t1 > t2:
                continue
            lbl = None
            if label_patterns:
                local_prefix = chunk_text[:rmatch.start()]
                if is_code:
                    lbl = _match_label_in_text(local_prefix, label_patterns, at_end=True)
                if lbl is None:
                    context_before = prefix_before if is_code else local_prefix[-60:]
                    lbl = _match_label_in_text(context_before, label_patterns, at_end=True)
                if lbl is None:
                    lbl = inherited_label
            refs.append({
                'kind': 'range',
                'start': float(t1),
                'end': float(t2),
                'path': path,
                'line': line_no,
                'norm_label': lbl,
                'raw': rmatch[0],
            })
        for tmatch in TS_INLINE_RE.finditer(chunk_text):
            if any(rs <= tmatch.start() and tmatch.end() <= re_ for rs, re_ in range_spans):
                continue
            t = parse_timestamp_seconds(tmatch[1])
            lbl = None
            if label_patterns:
                local_prefix = chunk_text[:tmatch.start()]
                if is_code:
                    lbl = _match_label_in_text(local_prefix, label_patterns, at_end=True)
                if lbl is None:
                    context_before = prefix_before if is_code else local_prefix[-60:]
                    lbl = _match_label_in_text(context_before, label_patterns, at_end=True)
                if lbl is None:
                    lbl = inherited_label
            refs.append({
                'kind': 'point',
                'start': float(t),
                'end': float(t),
                'path': path,
                'line': line_no,
                'norm_label': lbl,
                'raw': tmatch[1],
            })

    for index, line in enumerate(lines):
        number = index + 1 + line_offset
        heading = HEADING.match(line)
        if heading:
            level = len(heading[1])
            heading_text = plain_heading_text(heading[2])
            if sources_level is not None and level <= sources_level:
                sources_level = None
            if level in {2, 3} and SOURCES_HEADING_RE.match(heading_text):
                sources_level = level
            if label_patterns:
                while heading_labels and heading_labels[-1][0] >= level:
                    heading_labels.pop()
                hlbl = _match_label_in_text(heading_text, label_patterns, at_end=False)
                if hlbl is not None:
                    heading_labels.append((level, hlbl))
        if sources_level is not None:
            continue

        inherited = heading_labels[-1][1] if heading_labels else None
        code_ranges = []
        for cmatch in INLINE_CODE.finditer(line):
            code_ranges.append((cmatch.start(), cmatch.end()))
            prefix = line[max(0, cmatch.start() - 60):cmatch.start()]
            emit_from_chunk(cmatch[2], number, prefix, inherited, is_code=True)

        if code_ranges:
            chars = list(line)
            for s_idx, e_idx in code_ranges:
                for pos in range(s_idx, e_idx):
                    chars[pos] = ' '
            prose_line = ''.join(chars)
        else:
            prose_line = line
        emit_from_chunk(prose_line, number, '', inherited, is_code=False)
    return refs


def _evaluate_coverage(specs, all_refs, manuscripts, allow_gaps, *,
                       min_gap, max_range, point_pad, report):
    if not math.isfinite(min_gap) or min_gap <= 0:
        raise ValueError('--min-gap must be finite and positive')
    if not math.isfinite(max_range) or max_range <= 0:
        raise ValueError('--max-range must be finite and positive')
    if not math.isfinite(point_pad) or point_pad < 0:
        raise ValueError('--point-pad must be finite and nonnegative')

    summary = []
    default_file = manuscripts[0]
    single_spec = len(specs) == 1
    matched_allow_indices = set()

    for spec in specs:
        duration = spec['duration']
        scope = spec['scope']
        if scope == 'all':
            refs = list(all_refs)
            fallback_path = default_file
        elif scope == 'file':
            refs = [r for r in all_refs if r['path'] == spec['target_path']]
            fallback_path = spec['target_path']
        else:
            refs = [r for r in all_refs if r['norm_label'] == spec['norm_label']]
            fallback_path = refs[0]['path'] if refs else default_file

        credited = list(spec['skipped_spans'])
        allowed_spans_for_spec = []
        allowed_active_overlaps = []
        for idx, entry in enumerate(allow_gaps):
            esrc = entry['source']
            if esrc is None and single_spec:
                matched = True
            elif esrc is None:
                matched = False
            elif spec['norm_label'] is not None and esrc == spec['norm_label']:
                matched = True
            elif spec['target_path'] is not None and esrc in {
                _normalize_label(spec['target_path'].name),
                _normalize_label(str(spec['target_path'])),
            }:
                matched = True
            else:
                matched = False
            if matched:
                s = max(0.0, min(duration, entry['start']))
                e = max(0.0, min(duration, entry['end']))
                if e > s:
                    matched_allow_indices.add(idx)
                    credited.append((s, e))
                    allowed_spans_for_spec.append((s, e))
                    overlapped_active = False
                    for a_s, a_e in spec.get('active_segments', []):
                        ov_s, ov_e = max(s, a_s), min(e, a_e)
                        if ov_e > ov_s:
                            allowed_active_overlaps.append((ov_s, ov_e))
                            if ov_e - ov_s >= 15.0:
                                overlapped_active = True
                    if overlapped_active and not entry['audio_verified']:
                        label_note = f" for {spec['label']}" if spec['label'] else ''
                        report(
                            fallback_path, 1, 'warning', 'allow_gap_overlaps_active_audio',
                            f"Allowed gap {format_stamp(s, always_hours=duration >= 3600)}–"
                            f"{format_stamp(e, always_hours=duration >= 3600)}{label_note} "
                            f"overlaps active audio in timeline; set \"audio_verified\": true after confirming non-speech",
                        )

        for ref in refs:
            t1, t2 = ref['start'], ref['end']
            if t1 > duration + 1.0 or t2 > duration + 1.0:
                report(ref['path'], ref['line'], 'warning', 'timestamp_out_of_bounds',
                       f"Timestamp {ref['raw']} exceeds source duration {format_stamp(duration, always_hours=duration >= 3600)}")
            if t1 > duration and t2 > duration:
                continue
            if ref['kind'] == 'range':
                span_dur = t2 - t1
                if span_dur > max_range:
                    report(
                        ref['path'], ref['line'], 'warning', 'overbroad_range',
                        f"Range {ref['raw']} ({_format_duration_human(span_dur)}) exceeds --max-range "
                        f"({_format_duration_human(max_range)}); only endpoints credited for coverage",
                    )
                    for edge in (t1, t2):
                        if edge <= duration:
                            s = max(0.0, edge - point_pad)
                            e = min(duration, edge + point_pad)
                            if e > s:
                                credited.append((s, e))
                else:
                    s = max(0.0, min(duration, t1))
                    e = max(0.0, min(duration, t2))
                    if e > s:
                        credited.append((s, e))
                    elif t1 == t2 and t1 <= duration and point_pad > 0:
                        s_p = max(0.0, t1 - point_pad)
                        e_p = min(duration, t1 + point_pad)
                        if e_p > s_p:
                            credited.append((s_p, e_p))
            else:
                s = max(0.0, t1 - point_pad)
                e = min(duration, t1 + point_pad)
                if e > s:
                    credited.append((s, e))

        merged = _merge_spans(credited)
        covered_seconds = sum(e - s for s, e in merged)
        uncovered = []
        cursor = 0.0
        for s, e in merged:
            if s > cursor:
                uncovered.append((cursor, s))
            cursor = max(cursor, e)
        if cursor < duration:
            uncovered.append((cursor, duration))

        gaps = [
            (g_start, g_end, g_end - g_start)
            for g_start, g_end in uncovered
            if (g_end - g_start) >= min_gap
        ]
        gaps.sort(key=lambda item: (-item[2], item[0]))

        always_hours = duration >= 3600
        gap_records = []
        for g_start, g_end, g_dur in gaps:
            if g_start <= 1.0 and g_end >= duration - 1.0:
                position = 'full'
            elif g_start <= 1.0:
                position = 'head'
            elif g_end >= duration - 1.0:
                position = 'tail'
            else:
                position = 'interior'

            before_refs = [r for r in refs if r['end'] <= g_start + point_pad + 1e-6]
            after_refs = [r for r in refs if r['start'] >= g_end - point_pad - 1e-6]
            prev_ref = max(before_refs, key=lambda r: (r['end'], r['line'])) if before_refs else None
            next_ref = min(after_refs, key=lambda r: (r['start'], r['line'])) if after_refs else None

            if prev_ref and next_ref:
                neighbor_desc = f"between {prev_ref['path'].name}:{prev_ref['line']} and {next_ref['path'].name}:{next_ref['line']}"
                anchor_path, anchor_line = prev_ref['path'], prev_ref['line']
            elif prev_ref:
                neighbor_desc = f"after {prev_ref['path'].name}:{prev_ref['line']}"
                anchor_path, anchor_line = prev_ref['path'], prev_ref['line']
            elif next_ref:
                neighbor_desc = f"before {next_ref['path'].name}:{next_ref['line']}"
                anchor_path, anchor_line = next_ref['path'], next_ref['line']
            else:
                neighbor_desc = 'no timestamps found'
                anchor_path, anchor_line = fallback_path, 1

            label_note = f" for {spec['label']}" if spec['label'] else ''
            start_s = format_stamp(g_start, always_hours=always_hours)
            end_s = format_stamp(g_end, always_hours=always_hours)
            report(
                anchor_path, anchor_line, 'warning', 'coverage_gap',
                f"Uncovered {position} gap {start_s}–{end_s} ({_format_duration_human(g_dur)}){label_note} ({neighbor_desc})",
            )
            gap_records.append({
                'start_seconds': round(g_start, 3),
                'end_seconds': round(g_end, 3),
                'duration_seconds': round(g_dur, 3),
                'span': f'{start_s}–{end_s}',
                'position': position,
                'neighbor': neighbor_desc,
            })

        allowed_seconds = sum(e - s for s, e in _merge_spans(allowed_spans_for_spec))
        allowed_active_seconds = sum(e - s for s, e in _merge_spans(allowed_active_overlaps))
        summary.append({
            'source': spec['label'] or 'all',
            'duration_seconds': round(duration, 3),
            'covered_seconds': round(covered_seconds, 3),
            'allowed_gap_seconds': round(allowed_seconds, 3),
            'allowed_active_overlap_seconds': round(allowed_active_seconds, 3),
            'coverage_ratio': round(covered_seconds / duration, 4) if duration > 0 else 0.0,
            'gaps': gap_records,
        })

    for idx, entry in enumerate(allow_gaps):
        if idx not in matched_allow_indices:
            src_desc = f"source={entry['raw_source']!r}" if entry['raw_source'] else 'no source'
            report(
                default_file, 1, 'warning', 'unmatched_allow_gap',
                f"--allow-gaps entry {idx + 1} ({src_desc}) did not match any --coverage specification",
            )
    return summary


def lint_report(paths, *, coverage=None, allow_gaps=None, min_gap=120.0, max_range=600.0, point_pad=30.0):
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

    coverage_summary = None
    if coverage and documents:
        readable = list(documents.keys())
        specs = _parse_coverage_specs(coverage, readable)
        known_labels = [s['norm_label'] for s in specs if s['scope'] == 'label' and s['norm_label']]
        all_refs = []
        for path in readable:
            all_refs.extend(_extract_coverage_refs(path, known_labels))
        allowed = _load_allow_gaps(allow_gaps) if allow_gaps else []
        coverage_summary = _evaluate_coverage(
            specs, all_refs, readable, allowed,
            min_gap=min_gap, max_range=max_range, point_pad=point_pad, report=report,
        )

    return sorted(issues, key=lambda item: (item['file'], item['line'], item['code'])), coverage_summary


def lint(paths, *, coverage=None, allow_gaps=None, min_gap=120.0, max_range=600.0, point_pad=30.0):
    issues, _summary = lint_report(
        paths, coverage=coverage, allow_gaps=allow_gaps,
        min_gap=min_gap, max_range=max_range, point_pad=point_pad,
    )
    return issues


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manuscripts', type=Path, nargs='+')
    parser.add_argument('--json', action='store_true', help='Emit a machine-readable report')
    parser.add_argument('--strict', action='store_true', help='Fail on warnings as well as errors')
    parser.add_argument('--coverage', action='append', default=None,
                        help='Verify manuscript timestamp coverage against SECONDS|HH:MM:SS|timeline.json or TARGET=SPEC (repeatable)')
    parser.add_argument('--allow-gaps', type=Path, default=None,
                        help='JSON file listing verified intentional gaps [{start, end, reason, source?}]')
    parser.add_argument('--min-gap', type=float, default=120.0,
                        help='Minimum uncovered interval in seconds reported as coverage_gap (default 120)')
    parser.add_argument('--max-range', type=float, default=600.0,
                        help='Maximum single cited range credited in full; longer spans credit endpoints only (default 600)')
    parser.add_argument('--point-pad', type=float, default=30.0,
                        help='Half-width in seconds credited around a point timestamp (default 30)')
    args = parser.parse_args()
    try:
        issues, coverage_summary = lint_report(
            args.manuscripts,
            coverage=args.coverage,
            allow_gaps=args.allow_gaps,
            min_gap=args.min_gap,
            max_range=args.max_range,
            point_pad=args.point_pad,
        )
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        parser.error(str(exc))
    errors = sum(item['severity'] == 'error' for item in issues)
    warnings = len(issues) - errors
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    if args.json:
        payload = {'errors': errors, 'warnings': warnings, 'issues': issues}
        if coverage_summary is not None:
            payload['coverage'] = coverage_summary
        print(json.dumps(payload, indent=2))
    else:
        for item in issues:
            print('{file}:{line}: {severity} [{code}] {message}'.format(**item))
        print(f'{errors} errors, {warnings} warnings')
    return int(bool(errors or (args.strict and warnings)))


if __name__ == '__main__':
    sys.exit(main())
