"""Check Markdown lessons and coursebooks for editorial contract violations."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import sys


FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})(.*)$')
INLINE_CODE = re.compile(r'(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)', re.DOTALL)
HEADING = re.compile(r'^ {0,3}(#{1,6})[ \t]+(.+?)\s*#*\s*$')
SOURCE_ID = re.compile(r'^\s*(?:[-+*]\s+|\d+\.\s+)?\[(\d+)\](?=[:.\s(]|$)|^\s*(\d+)\.\s+\S')
CITATION = re.compile(r'(?<![\\!])\[(\d+)\](?!:)')
STAMP = re.compile(r'(?<![\d:])\d{2,}:[0-5]\d:[0-5]\d(?![\d:])')
LIST = re.compile(r'^ {0,3}(?:[-+*]|\d+[.)])[ \t]+\S')
IMAGE = re.compile(r'(?<!\\)!\[[^\]]*\](?:\((?:[^()\n]|\([^()\n]*\))*\)|\[[^\]]*\])')
CAPTION = re.compile(r'^\s*(?:\*[^*\n]+\*|_[^_\n]+_|(?:Figure\s+\d+[.:]|Caption:)\s+\S.+)\s*$', re.I)
MATH = re.compile(r'(?<![\\$])(\${1,2})(?![$\s])(.+?)(?<![\\$\s])\1(?![\d$])')
DISPLAY_MATH = re.compile(r'(?m)^[ \t]*\$\$[ \t]*\n([\s\S]*?)^[ \t]*\$\$[ \t]*$')
MATH_TOKEN = re.compile(
    r'\\|[\^_=+*/<>±≤≥√∑]|[α-ωΑ-Ω]|'
    r'\b(?:alpha|beta|gamma|delta|epsilon|zeta|eta|theta|iota|kappa|lambda|mu|nu|'
    r'xi|omicron|pi|rho|sigma|tau|upsilon|phi|chi|psi|omega)\b', re.I,
)
LEAK = re.compile(
    r'\b[A-Z]:[\\/]|file:///|\bd\d+_p\d+\.(?:mp4|wav|m4a)\b|'
    r'\b(?:capture_frames|check_reader|clean_vtt|lint_lesson|map_timeline|render_lesson|'
    r'scout_video|slice_clip|source_ready)\.py\b', re.I,
)
SPELLING_PAIRS = (
    (r'behaviours?', r'behaviors?'), (r'colours?(?:ed|ing)?', r'colors?(?:ed|ing)?'),
    (r'centres?', r'centers?'), (r'favourites?', r'favorites?'),
    (r'organis(?:e[ds]?|ing|ations?)', r'organiz(?:e[ds]?|ing|ations?)'),
    (r'recognis(?:e[ds]?|ing)', r'recogniz(?:e[ds]?|ing)'),
    (r'analys(?:e[ds]?|ing)', r'analyz(?:e[ds]?|ing)'),
)


def unfenced(lines):
    """Mask fenced samples while retaining original line numbering."""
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


def scan(path, report):
    raw_lines = path.read_text(encoding='utf-8-sig').splitlines()
    lines = list(unfenced(raw_lines))
    for number, line in enumerate(raw_lines, 1):
        if LEAK.search(line):
            report(path, number, 'error', 'pipeline_leakage', 'Private path or pipeline filename')

    joined = '\n'.join(lines)
    for match in DISPLAY_MATH.finditer(joined):
        if MATH_TOKEN.search(match[1]):
            report(path, joined.count('\n', 0, match.start()) + 1, 'error',
                   'raw_math', 'Raw LaTeX display math')
    code_times = []
    for match in INLINE_CODE.finditer(joined):
        number = joined.count('\n', 0, match.start()) + 1
        if re.search(r'</?[A-Za-z][\w:-]*(?:\s[^<>]*|/?)>', match[2]):
            report(path, number, 'error', 'backticked_html', 'HTML tag inside inline backticks')
        if STAMP.search(match[2]):
            code_times.append(number)
    prose = INLINE_CODE.sub(lambda match: re.sub(r'[^\n]', ' ', match[0]), joined).split('\n')

    definitions = {}
    citations = []
    sources = False
    saw_sources = False
    in_list = False
    plain_times = []
    punctuation = {'before': [], 'after': []}
    for index, line in enumerate(prose):
        number = index + 1
        heading = HEADING.match(line)
        if heading and len(heading[1]) <= 2:
            sources = len(heading[1]) == 2 and heading[2].strip().lower() == 'sources'
            saw_sources |= sources
        definition = SOURCE_ID.match(line) if sources else None
        if definition:
            source_id = int(definition[1] or definition[2])
            if source_id in definitions:
                report(path, number, 'error', 'duplicate_source', f'Duplicate source [{source_id}]')
            definitions[source_id] = number
        elif not sources:
            for match in CITATION.finditer(line):
                citations.append((int(match[1]), number))
                if line[match.start() - 1:match.start()] == '.':
                    punctuation['before'].append(number)
                if line[match.end():match.end() + 1] == '.':
                    punctuation['after'].append(number)

        original = lines[index]
        if any(MATH_TOKEN.search(match[2]) for match in MATH.finditer(original)):
            report(path, number, 'error', 'raw_math', 'Raw LaTeX math in lesson prose')
        if re.search(r'\[NEW:[^\]]*\]', original, re.I):
            report(path, number, 'error', 'new_tag', 'Leftover [NEW:...] marker')
        if re.search(r'(?<!\\)~~\S.*?~~', line):
            report(path, number, 'error', 'strikethrough', 'Literal Markdown strikethrough')
        if STAMP.search(line):
            plain_times.append(number)

        if LIST.match(line):
            previous = prose[index - 1] if index else ''
            if previous.strip() and not in_list and not HEADING.match(previous) and not re.match(
                    r'\s*(?:[>|<]|\*\*\*|---|___)', previous):
                report(path, number, 'error', 'collapsed_list', 'Add a blank line before the list')
            in_list = True
        elif not line.strip() or not line.startswith((' ', '\t')):
            in_list = False

        images = list(IMAGE.finditer(line))
        if images:
            following = next((item for item in prose[index + 1:] if item.strip()), '')
            if len(images) > 1 or not (CAPTION.match(following) or
                                      re.match(r'\s*<figcaption\b[^>]*>\s*\S', following, re.I)):
                report(path, number, 'error', 'uncaptioned_image', 'Add a visible caption below each image')

    if saw_sources and not definitions:
        report(path, 1, 'warning', 'missing_source_ids', 'Sources section has no numbered definitions')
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
                number = words.count('\n', 0, match.start()) + 1
                styles.append(('mixed_spelling', uk, variant, number,
                               f'Use a consistent spelling for {match[0]}'))
    if not re.search(r'<details\b[^>]*>[\s\S]*?<summary\b[^>]*>[\s\S]*?</details>',
                     words, re.I):
        report(path, 1, 'warning', 'missing_retrieval_checks', 'Add a collapsible retrieval check')
    return definitions, citations, saw_sources, styles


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

    if documents and not available and not any(doc[2] for doc in documents.values()):
        report(next(iter(documents)), 1, 'warning', 'missing_source_ids',
               'No numbered definitions under a Sources heading')
    used = set()
    for path, (definitions, citations, saw_sources, styles) in documents.items():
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
    for path, (definitions, _, _, _) in documents.items():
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
