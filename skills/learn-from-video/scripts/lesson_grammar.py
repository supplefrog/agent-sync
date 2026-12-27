"""Single source of truth for lesson Markdown grammar shared by lint and reader."""

import re
import unicodedata

# Bibliography headings recognized identically by lint_lesson.py and render_lesson.py.
# Exact match prevents prose headings such as "## Sources of error" from becoming bibliographies.
SOURCES_HEADING_RE = re.compile(r'^(?:sources|references)$', re.I)

# Citation markers & numbered reference definitions.
SOURCE_NUM_PREFIX_RE = re.compile(r'^\s*\[(\d+)\]\s*')
SOURCE_DEF_LINE_RE = re.compile(
    r'^\s*(?:[-+*]\s+|\d+\.\s+)?\[(\d+)\](?=[:.\s(]|$)|^\s*(\d+)\.\s+\S'
)
# Ignore Markdown links like [2024](https://...), ref-defs [1]:, escapes \[1], and image alts ![1].
INLINE_CITE_RE = re.compile(r'(?<![\\!\[])\[(\d+)\](?![(:])')

# Groups 1 and 2 must stay the clocks: the reader uses their offsets to retain the label.
TS_PART = r'\d{1,3}:[0-5]\d(?::[0-5]\d)?'
# Labels are words or identifiers, not paths, options, dates or SQL-style commands.
TS_LABEL = r'(?![A-Z]{2,}\s+[A-Z]{2,}\b)[^\W\d_][\w.-]*(?:[ \t]+[\w][\w.-]*)*:?'
TS_SPAN_RE = re.compile(
    # Lowercase words followed by a lone clock look like shell commands, not citations.
    rf'^\s*(?!(?:[a-z]+[ \t]+)+{TS_PART}\s*$)(?:{TS_LABEL}\s+)?'
    rf'~?\s*({TS_PART})(?:\s*[-–\u2014]\s*~?\s*({TS_PART}))?\s*$'
)

# Quiet epistemic marginalia labels shared across docs, lint, and reader.
EPISTEMIC_MAP = {
    'correction': ('note-correction', 'Correction'),
    'design limit': ('note-limit', 'Design limit'),
    'limit': ('note-limit', 'Design limit'),
    'modern update': ('note-update', 'Modern update'),
    'update': ('note-update', 'Modern update'),
}
EPISTEMIC_CALLOUT_RE = re.compile(
    r'^\s*\[!(CORRECTION|DESIGN\s+LIMIT|LIMIT|MODERN\s+UPDATE|UPDATE)\]\s*:?\s*',
    re.I,
)

# Safe Presentation MathML allowlist for offline, zero-JS STEM rendering.
# Never includes active/link attributes (href, xlink:href, on*).
MATHML_TAGS = {
    'math', 'mrow', 'mi', 'mo', 'mn', 'msup', 'msub', 'msubsup',
    'mfrac', 'msqrt', 'mroot', 'mtext', 'mtable', 'mtr', 'mtd',
    'mover', 'munder', 'munderover', 'mspace',
    'mmultiscripts', 'mprescripts', 'none', 'menclose', 'mpadded', 'mphantom', 'mstyle',
}
MATHML_ATTRS = {
    'display', 'mathvariant', 'columnalign', 'rowalign',
    'stretchy', 'lspace', 'rspace', 'width', 'notation',
    'scriptlevel', 'displaystyle',
    'linethickness', 'accent', 'accentunder', 'largeop',
    'movablelimits', 'form', 'fence', 'symmetric', 'minsize',
    'maxsize', 'separator',
}

# Only unmistakable local or clip-specific references, not ordinary media vocabulary.
PROSE_LEAK_RE = re.compile(
    r'(?<![\w/])[A-Za-z]:[\\/]|(?<![\w/])/(?:Users|home|tmp|var/folders|mnt|Volumes)/\S+|'
    r'file:///|\b(?:video_tools|lint_lesson|render_lesson)\.py\b|'
    rf'\bat\s+{TS_PART}\s+in\s+the\s+clip\b', re.I,
)

# Frontmatter extractor (optional leading YAML block for lang: etc.).
FRONTMATTER_RE = re.compile(r'\A---[ \t]*\r?\n([\s\S]*?)\r?\n---[ \t]*(?:\r?\n|\Z)')


def strip_frontmatter(text):
    """Strip optional leading YAML frontmatter, returning (meta_dict, body_text, line_offset)."""
    match = FRONTMATTER_RE.match(text)
    if not match:
        return {}, text, 0
    meta = {}
    for line in match.group(1).splitlines():
        kv = re.match(r'^\s*([A-Za-z0-9_-]+)\s*:\s*(.+?)\s*$', line)
        if kv:
            meta[kv.group(1).lower()] = kv.group(2).strip().strip('"\'')
    offset = match.group(0).count('\n')
    return meta, text[match.end():], offset


def parse_timestamp_seconds(stamp):
    """Convert HH:MM:SS or MM:SS timestamp text into integer seconds."""
    parts = [int(part) for part in stamp.split(':')]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return parts[0] * 60 + parts[1]


def _strip_emphasis(segment):
    segment = re.sub(r'\*\*(?=\S)(.+?)(?<=\S)\*\*', r'\1', segment)
    segment = re.sub(r'(?<![\w])__(?=\S)(.+?)(?<=\S)__(?![\w])', r'\1', segment)
    segment = re.sub(r'(?<![\w])([*_])(?=\S)(.+?)(?<=\S)\1(?![\w])', r'\2', segment)
    return segment


_HEADING_TOKEN_RE = re.compile(
    r'(?P<code>(?<!`)(`+)(?!`)(.+?)(?<!`)\2(?!`))'
    r'|(?P<link>\[(?P<label>(?:`+[^`]+`+|[^\[\]\n`]|\[[^\[\]\n]*\])*)\]\((?:[^()\n]|\([^()\n]*\))*\))'
)


def plain_heading_text(raw):
    """Strip inline Markdown delimiters from a heading while preserving literal underscores inside code or identifiers."""
    segments = []  # list of (is_code, text)
    pos = 0
    for m in _HEADING_TOKEN_RE.finditer(raw):
        if m.start() > pos:
            segments.append((False, raw[pos:m.start()]))
        if m.group('code') is not None:
            # Preserve inline code contents verbatim (e.g. `get_user` stays distinct from `getuser`).
            segments.append((True, m.group(3)))
        else:
            # Recursively unwrap inline code / emphasis inside the link label (e.g. `[`Sources`](url)`).
            segments.append((False, plain_heading_text(m.group('label'))))
        pos = m.end()
    if pos < len(raw):
        segments.append((False, raw[pos:]))

    # Merge adjacent non-code segments so emphasis wrapping a link (e.g. `*[Sources](url)*`)
    # is stripped cleanly while code segments remain untouched.
    merged = []
    for is_code, text in segments:
        if not is_code and merged and not merged[-1][0]:
            merged[-1] = (False, merged[-1][1] + text)
        else:
            merged.append((is_code, text))
    return ''.join(text if is_code else _strip_emphasis(text) for is_code, text in merged).strip()


def slugify_heading(value, separator='-'):
    """Unicode-aware heading slugger for the reader table of contents."""
    text = unicodedata.normalize('NFKC', value).strip().lower()
    cleaned = []
    for ch in text:
        cat = unicodedata.category(ch)
        if cat[0] in {'L', 'M', 'N'} or ch in {' ', '-', '_'}:
            cleaned.append(ch)
    slug = re.sub(r'[-\s_]+', separator, ''.join(cleaned)).strip(separator)
    return slug or 'section'
