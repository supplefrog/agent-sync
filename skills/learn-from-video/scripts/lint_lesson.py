"""Check portable lesson Markdown and optional original-source time coverage."""
import argparse
from collections import defaultdict
import html
import json
import math
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit

from lesson_grammar import (
    INLINE_CITE_RE, PROSE_LEAK_RE, SOURCE_DEF_LINE_RE, SOURCES_HEADING_RE,
    TS_PART, TS_SPAN_RE, parse_timestamp_seconds, plain_heading_text, strip_frontmatter,
)

HIDDEN = re.compile(r'(?ms)^ *(`{3,}|~{3,})[^\n]*\n.*?(?:^ *\1[ \t]*$|\Z)|<!--.*?-->')
CODE = re.compile(r'(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)')
HEADING = re.compile(r'^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*#*\s*$')
IMAGE = re.compile(r'(?<!\\)!\[([^\]\n]*)\](?:\((<[^>\n]+>|(?:[^()\n]|\([^()\n]*\))*)\)|\[([^\]\n]*)\])')
CAPTION = re.compile(
    r'\s*(?:([*_])(?=\S)(?:[^\n]|\n(?![ \t]*\n))+?\1[ \t]*(?:\n|$)|(?:Figure \d+[.:]|Caption:)\s+\S)|'
    r'[ \t]*(?:\n[ \t]*)?<figcaption\b[^>]*>\s*(?!</figcaption>)\S', re.I)
RULES = {
    'raw_latex': r'(?<![\\$])\$\$[\s\S]+?(?<!\\)\$\$|(?<![\\$])\$(?![\s$])[^\n$]*?(?<![\\\s])\$(?![\d$])',
    'inline_svg': r'<svg\b',
    'unsafe_html': r'''<(?:script|iframe|object|embed)\b|<[a-z][^>]*\son\w+\s*=|(?:[=(]\s*["']?\s*)java\s*script\s*:''',
    'raw_md_in_html_figure': (r'<figure\b(?![^>]*\bmarkdown\s*=\s*["\x27]?1\b)[^>]*>'
                              r'(?:(?!</figure>)[\s\S])*?(?:!\[|\[[^\]]+\]\(|\*\*\S)'),
}


def seconds(value):
    s = str(value).strip()
    n = parse_timestamp_seconds(s) if re.fullmatch(TS_PART, s) else float(s)
    if not math.isfinite(n) or n < 0:
        raise ValueError(f'Invalid time: {s}')
    return n


def parse_specs(specs):
    result = {}
    seen = set()
    for spec in specs:
        label, _, value = spec.rpartition('=')
        key = label.strip()
        duration = seconds(value)
        if not duration or (not key and (len(specs) > 1 or '=' in spec)) or key.casefold() in seen:
            raise ValueError('Use positive durations and distinct recording labels')
        seen.add(key.casefold())
        result[key] = duration
    return result


def allowances(path, specs):
    result = defaultdict(list)
    if not path:
        return result
    entries = json.loads(path.read_text(encoding='utf-8-sig'))
    if isinstance(entries, dict):
        entries = entries['gaps']
    if not isinstance(entries, list):
        raise ValueError('Expected a JSON list of gaps')
    for item in entries:
        key = item.get('source', next(iter(specs)) if len(specs) == 1 else None)
        start, end = seconds(item['start']), seconds(item['end'])
        if key not in specs or not 0 <= start < end <= specs[key] or not item['reason'].strip():
            raise ValueError('Check gap source, time bounds and reason')
        result[key].append((start, end))
    return result


def label_in(text, labels, suffix=False):
    head = r'(?<!\w)_*' if suffix else r'(?<!\w)'
    tail = r'[\s:,*_()~–-]*$' if suffix else r'(?!\w)'
    for label in sorted(filter(None, labels), key=len, reverse=True):
        if re.search(head + re.escape(label) + tail, text, re.I):
            return label
    return None


def sibling_label(text, specs):
    match = re.search(r'(?:^|[,;])(?:[\s>+*_-]|\d+\.)*(?:(?:see|in|from|for|on|at)\s+)?'
                      r'([A-Za-z][A-Za-z0-9]*)\s+([A-Za-z0-9]+)[*_]*\s*:[*_]*\s*$', text, re.I)
    if not match:
        return None
    stem, identifier = match.groups()
    # "Talk Z" resembles a recording ID, but "Talk overview" is ordinary prose.
    if not (identifier.isdigit() or len(identifier) == 1 or
            (len(identifier) <= 4 and any(c.isdigit() for c in identifier))):
        return None
    if any(k.rpartition(' ')[0].casefold() == stem.casefold() for k in specs):
        return f'{stem} {identifier}'
    return None


def cite_times(line, inherited, specs, spans, n, report):
    previous, key = 0, inherited
    for code in CODE.finditer(line):
        m = TS_SPAN_RE.fullmatch(code[2])
        if not m:
            continue
        prefix = code[2][:m.start(1)].strip(' ~:')
        between = line[previous:code.start()]
        if prefix:
            folded = prefix.casefold()
            key = next((k for k in specs if k.casefold() == folded), None)
            if key is None:
                report(n, 'unknown_source_label', f'Undeclared recording: {prefix}', 'warning')
        elif '' in specs:
            key = ''
        elif found := label_in(between, specs, True):
            key = found
        elif sibling := sibling_label(between, specs):
            report(n, 'unknown_source_label', f'Undeclared recording: {sibling}', 'warning')
            key = None
        elif not previous or not re.fullmatch(r'\s*(?:,|,?\s*and)\s*', between, re.I):
            key = inherited
        previous = code.end()
        if key is None:
            continue
        start = seconds(m[1])
        end = seconds(m[2]) if m[2] else start
        if max(start, end) > specs[key] + 1:
            report(n, 'timestamp_out_of_bounds', f'{code[2]} exceeds {specs[key]:g}s', 'warning')
            continue
        if start > end:
            continue
        # A point anchors its immediate context. Blanket ranges cannot cover a long talk.
        if end == start or end - start > 600:
            for t in {start, end}:
                spans[key].append((t - 30, t + 30))
        else:
            spans[key].append((start, end))


def coverage(label, duration, spans, allowed, threshold, report):
    def measure(ranges):
        cursor, gaps = 0, []
        for a, b in sorted(ranges) + [(duration, duration)]:
            if a > duration:
                continue
            if a > cursor:
                gaps.append((cursor, a))
            cursor = max(cursor, b)
        return duration - sum(b - a for a, b in gaps), gaps

    manuscript, _ = measure(spans)
    credited, gaps = measure(spans + allowed)
    limit = threshold or min(120, max(30, round(duration * 0.25)))
    label = label or 'source'
    if manuscript <= 0:
        report(1, 'no_timestamps', f'{label}: no manuscript time credited')
    for a, b in gaps:
        if b - a >= limit:
            report(1, 'coverage_gap', f'{label}: {a:g} to {b:g}s uncovered', 'warning')
    return dict(label=label, duration_seconds=duration, manuscript_seconds=manuscript,
                credited_seconds=credited, coverage_ratio=credited / duration, gaps=gaps)


def check_images(path, text, offset, report):
    refs = {key.casefold(): value for key, value in re.findall(r'(?m)^ {0,3}\[([^\]\n]+)\]:[ \t]*(.+)$', text)}
    for match in IMAGE.finditer(text):
        line = offset + 1 + text.count('\n', 0, match.start())
        if not match[1].strip():
            report(line, 'missing_alt', 'Add descriptive alt text')
        if not CAPTION.match(text, match.end()):
            report(line, 'uncaptioned_image', 'Place an italic caption below the image')
        target = match[2] if match[2] is not None else refs.get((match[3] or match[1]).casefold(), '')
        ref = re.sub(r'''\s+["'].*["']$''', '', target.strip()).strip('<>')
        url = urlsplit(ref)
        name = unquote(url.path).replace('\\', '/')
        root = path.parent.resolve()
        if (url.scheme or url.netloc or name.startswith('/') or '..' in name.split('/')
                or re.match(r'^[a-z]:', name, re.I) or not (root / name).resolve().is_relative_to(root)):
            report(line, 'image_path', 'Use a path inside the lesson folder')
        elif not (root / name).is_file():
            report(line, 'missing_image', f'Image not found: {name}')


def inspect(path, specs, spans, cited, defined, report):
    _, body, offset = strip_frontmatter(path.read_text(encoding='utf-8-sig'))
    body = HIDDEN.sub(lambda m: '\n' * m[0].count('\n'), body)
    text = CODE.sub('CODE', body)
    check_images(path, text, offset, report)
    for code, pattern in RULES.items():
        for m in re.finditer(pattern, html.unescape(text) if code == 'unsafe_html' else text, re.I):
            report(offset + 1 + text.count('\n', 0, m.start()), code, m[0][:70])
    details = []
    for tag in re.finditer(r'<(/?)details\b[^>]*>', text, re.I):
        if not tag[1]:
            details.append(offset + 1 + text.count('\n', 0, tag.start()))
        elif details:
            details.pop()
    for line in details:
        report(line, 'unclosed_details', 'Missing </details>')

    h1, bibliography, headings = 0, 0, {}
    for n, raw in enumerate(body.splitlines(), offset + 1):
        line = CODE.sub('CODE', raw)
        heading = HEADING.match(raw)
        if heading:
            level, title = len(heading[1]), plain_heading_text(heading[2])
            h1 += level == 1
            headings = {k: v for k, v in headings.items() if k < level}
            if label := label_in(title, specs):
                headings[level] = label
            if level <= bibliography:
                bibliography = 0
            if level == 2 and SOURCES_HEADING_RE.fullmatch(title):
                bibliography = level
        if match := PROSE_LEAK_RE.search(line):
            report(n, 'pipeline_leak', match[0])
        if bibliography:
            if match := SOURCE_DEF_LINE_RE.match(line):
                defined.add(match[1] or match[2])
        else:
            cited.update(INLINE_CITE_RE.findall(IMAGE.sub('', line)))
            if specs:
                cite_times(raw, headings.get(max(headings, default=0)), specs, spans, n, report)
    return h1


def lint(args):
    specs = parse_specs(args.coverage)
    allowed = allowances(args.allow_gaps, specs)
    if args.min_gap is not None and (args.min_gap <= 0 or not math.isfinite(args.min_gap)):
        raise ValueError('--min-gap must be positive and finite')
    issues, spans, cited, defined = [], defaultdict(list), set(), set()

    def report(line, code, message, severity='error'):
        issues.append(dict(file=str(path), line=line, code=code, message=message, severity=severity))

    h1 = 0
    for path in args.files:
        h1 += inspect(path, specs, spans, cited, defined, report)
    path = args.files[0]
    if not h1 or (len(args.files) == 1 and h1 != 1):
        report(1, 'h1_count', f'Expected a lesson title, found {h1}')
    for n in sorted(cited - defined):
        report(1, 'undefined_citation', f'Missing source [{n}]')
    for n in sorted(defined - cited):
        report(1, 'orphan_source', f'Uncited source [{n}]')
    summaries = [coverage(k, d, spans[k], allowed[k], args.min_gap, report) for k, d in specs.items()]
    errors = sum(i['severity'] == 'error' for i in issues)
    warnings = len(issues) - errors
    if args.json:
        print(json.dumps(dict(errors=errors, warnings=warnings, issues=issues, coverage=summaries)))
    else:
        for item in issues:
            print('{file}:{line}: {severity} [{code}] {message}'.format(**item))
        for s in summaries:
            print('Coverage ({label}): {coverage_ratio:.1%} credited ({credited_seconds:g}s / '
                  '{duration_seconds:g}s, {manuscript_seconds:g}s from manuscript)'.format(**s))
        print(f'{errors} errors, {warnings} warnings')
    return int(bool(errors or (args.strict and warnings)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('files', nargs='+', type=Path)
    parser.add_argument('--coverage', action='extend', nargs='+', default=[], metavar='[LABEL=]DURATION')
    parser.add_argument('--allow-gaps', type=Path)
    parser.add_argument('--min-gap', type=float)
    parser.add_argument('--strict', action='store_true')
    parser.add_argument('--json', action='store_true')
    try:
        return lint(parser.parse_args())
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.exit(main())
