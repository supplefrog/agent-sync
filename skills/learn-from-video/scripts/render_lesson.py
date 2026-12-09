"""Optional offline Markdown reader. No course-specific inputs or synthesis.

Requires markdown, beautifulsoup4 and Pillow. Local images stay byte-identical;
remote images, escaping asset paths, inline <svg>, unsupported MathML, and
active source HTML are rejected. Safe Presentation MathML (<math>) is preserved
for offline STEM rendering.
"""
import argparse
import base64
import hashlib
import html
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET

import markdown
from bs4 import BeautifulSoup, CData, Comment, Declaration, Doctype, NavigableString, ProcessingInstruction
from PIL import Image

from lesson_grammar import (
    EPISTEMIC_CALLOUT_RE,
    EPISTEMIC_MAP,
    INLINE_CITE_RE,
    MATHML_ATTRS,
    MATHML_TAGS,
    SOURCE_NUM_PREFIX_RE,
    SOURCES_HEADING_RE,
    TS_SPAN_RE,
    slugify_heading,
    strip_frontmatter,
)

ASSETS = Path(__file__).resolve().parent.parent / 'assets'
BASE_ALLOWED = set(
    'h1 h2 h3 h4 h5 h6 p a strong em b i s del ul ol li blockquote pre code hr br '
    'table thead tbody tr th td img figure figcaption details summary div span sup sub dl dt dd'.split()
)
ALLOWED = BASE_ALLOWED | MATHML_TAGS
# Strictly element-scoped attribute allowlist: prevents MathML `href` XSS and stray attrs.
GLOBAL_SAFE_ATTRS = {'id', 'title'}
ELEMENT_ATTRS = {
    'a': {'href'},
    'img': {'src', 'alt'},
    'th': {'colspan', 'rowspan'},
    'td': {'colspan', 'rowspan'},
    'ol': {'start'},
}
SAFE_LANG_RE = re.compile(r'^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$')
CODE_LANG_CLASS_RE = re.compile(r'^language-[A-Za-z0-9_+#.-]+$')
TEXT_ALIGN_RE = re.compile(r'text-align\s*:\s*(left|center|right)\b', re.I)

RESERVED_IDS = {
    'reading',
    'figure-dialog',
    'figure-title',
    'figure-size',
    'figure-close',
    'search-dialog',
    'reader-search-title',
    'reader-search-input',
    'reader-search-results',
    'reader-search-status',
    'reader-search-close',
    'reader-shortcut-toggle',
    'reader-search-btn',
    'reader-theme-btn',
    'reader-cite-popover',
    'reader-cite-eyebrow',
    'reader-cite-title',
    'reader-cite-url',
    'reader-cite-jump',
    'reader-cite-close',
}

BARE_URL_RE = re.compile(r'(https?://[^\s<>\]]+)')
SVG_URL_FUNC_RE = re.compile(r'url\(\s*(?:"([^"]*)"|\'([^\']*)\'|([^)\s]*))\s*\)', re.I)


def _toc_slugify(value, separator='-'):
    slug = slugify_heading(value, separator)
    if slug in RESERVED_IDS:
        return f'section-{slug}'
    return slug


def image_info(path):
    data = path.read_bytes()
    if path.suffix.lower() == '.svg':
        text = data.decode('utf-8')
        if re.search(r'<!DOCTYPE|<!ENTITY|<\?(?!xml\s)', text, re.I):
            raise ValueError('SVG declarations are not supported')
        # Declarations/entities are rejected above, before the bounded XML parse.
        root = ET.fromstring(text)
        for element in root.iter():
            if element.tag.split('}')[-1].lower() not in {
                    'svg', 'g', 'defs', 'title', 'desc', 'path', 'rect', 'circle', 'ellipse',
                    'line', 'polyline', 'polygon', 'text', 'tspan', 'textpath', 'use',
                    'clippath', 'mask', 'marker', 'lineargradient', 'radialgradient', 'stop', 'pattern'}:
                raise ValueError('Active SVG is not supported')
            for key, value in element.attrib.items():
                key = key.split('}')[-1].lower()
                if key.startswith('on') or (key == 'href' and not value.startswith('#')):
                    raise ValueError('SVG links/events are not supported')
                for url_match in SVG_URL_FUNC_RE.finditer(value):
                    target = (url_match.group(1) or url_match.group(2) or url_match.group(3) or '').strip()
                    if not target.startswith('#'):
                        raise ValueError('External SVG url() references are not supported')
        view = root.get('viewBox', '').replace(',', ' ').split()
        if len(view) != 4 or float(view[2]) <= 0 or float(view[3]) <= 0:
            raise ValueError('SVG requires a positive viewBox')
        return data, 'image/svg+xml', float(view[2]), float(view[3])
    with Image.open(path) as image:
        dimensions = image.size
        mime = Image.MIME[image.format]
        image.verify()
    return data, mime, *dimensions


def _first_meaningful_node(element):
    for node in element.contents:
        if isinstance(node, NavigableString) and not str(node).strip():
            continue
        return node
    return None


def _strip_leading_colon_ws(node):
    if isinstance(node, NavigableString):
        cleaned = re.sub(r'^[\s:]+', '', str(node))
        node.replace_with(NavigableString(cleaned))


def _match_and_strip_epistemic(p):
    first_node = _first_meaningful_node(p)
    if first_node is None:
        return None
    if getattr(first_node, 'name', None) == 'strong':
        key = re.sub(r'\s+', ' ', first_node.get_text(' ', strip=True)).rstrip(':').lower()
        if key in EPISTEMIC_MAP:
            matched = EPISTEMIC_MAP[key]
            next_sib = first_node.next_sibling
            first_node.decompose()
            if next_sib is not None:
                _strip_leading_colon_ws(next_sib)
            return matched
    elif isinstance(first_node, NavigableString):
        m = EPISTEMIC_CALLOUT_RE.match(str(first_node))
        if m:
            key = re.sub(r'\s+', ' ', m.group(1)).lower()
            matched = EPISTEMIC_MAP.get(key)
            if matched:
                remainder = str(first_node)[m.end():]
                first_node.replace_with(NavigableString(remainder))
                return matched
    return None


def _transform_epistemic_blockquotes(soup):
    for bq in list(soup.find_all('blockquote')):
        segments = []
        has_epistemic = False
        for child in list(bq.contents):
            if isinstance(child, NavigableString) and not str(child).strip():
                continue
            matched = _match_and_strip_epistemic(child) if getattr(child, 'name', None) == 'p' else None
            if matched:
                has_epistemic = True
                keep = bool(child.get_text(strip=True) or child.find(True))
                segments.append((matched, [child] if keep else []))
                if not keep:
                    child.decompose()
            else:
                if not segments:
                    segments.append((None, []))
                segments[-1][1].append(child)

        if not has_epistemic:
            continue

        replacements = []
        for matched, nodes in segments:
            if not matched and not nodes:
                continue
            if matched:
                note_class, label = matched
                # Use role="note" instead of nested unnamed <aside> complementary landmarks inside <main>.
                box = soup.new_tag('div', attrs={
                    'class': ['epistemic-note', note_class],
                    'role': 'note',
                    'aria-label': label,
                })
                eyebrow = soup.new_tag('p', attrs={'class': 'epistemic-label'})
                eyebrow.string = label
                box.append(eyebrow)
            else:
                box = soup.new_tag('blockquote')
            for node in nodes:
                box.append(node.extract())
            replacements.append(box)

        for box in replacements:
            bq.insert_before(box)
        bq.decompose()


def _transform_timestamps(soup):
    for code in list(soup.find_all('code')):
        if code.find_parent('pre') is not None:
            continue
        if any(getattr(child, 'name', None) is not None for child in code.contents):
            continue
        raw = code.get_text()
        m = TS_SPAN_RE.match(raw)
        if not m:
            continue
        prefix = raw[:m.start(1)].strip()
        start, end = m.group(1), m.group(2)
        formatted = f'{start}–{end}' if end else start
        if prefix:
            formatted = f'{prefix} {formatted}'
        badge = soup.new_tag('span', attrs={'class': 'ts-badge'})
        badge.string = formatted
        code.replace_with(badge)


def _clean_url_tail(url):
    """Trim sentence-ending punctuation without truncating balanced-parenthesis URLs (e.g. Wikipedia)."""
    while url:
        last = url[-1]
        if last in '.,;:!?':
            url = url[:-1]
        elif last == ')' and url.count(')') > url.count('('):
            url = url[:-1]
        elif last == ']' and url.count(']') > url.count('['):
            url = url[:-1]
        else:
            break
    return url


def _linkify_bare_urls(soup, container):
    for node in list(container.descendants):
        if not isinstance(node, NavigableString):
            continue
        if node.find_parent('a') is not None or node.find_parent('code') is not None:
            continue
        text = str(node)
        if 'http://' not in text and 'https://' not in text:
            continue
        parts = []
        last = 0
        for m in BARE_URL_RE.finditer(text):
            raw_url = m.group(1)
            url = _clean_url_tail(raw_url)
            if urlsplit(url).scheme.lower() not in {'http', 'https'}:
                continue
            if m.start() > last:
                parts.append(NavigableString(text[last:m.start()]))
            link = soup.new_tag('a', attrs={'href': url, 'target': '_blank', 'rel': 'noopener noreferrer'})
            link.string = url
            parts.append(link)
            trailing = raw_url[len(url):]
            if trailing:
                parts.append(NavigableString(trailing))
            last = m.end()
        if parts:
            if last < len(text):
                parts.append(NavigableString(text[last:]))
            for part in parts:
                node.insert_before(part)
            node.extract()


def _split_paragraph_lines(p):
    """Split a paragraph's child DOM nodes across newline boundaries while preserving inline tags (<a href>, <em>)."""
    lines = [[]]
    for child in list(p.contents):
        if isinstance(child, NavigableString):
            chunks = str(child).split('\n')
            if chunks[0]:
                lines[-1].append(NavigableString(chunks[0]))
            for chunk in chunks[1:]:
                lines.append([NavigableString(chunk)] if chunk else [])
        elif getattr(child, 'name', None) == 'br':
            lines.append([])
        else:
            lines[-1].append(child.extract())
    non_empty = []
    for line_nodes in lines:
        plain = ''.join(n.get_text() if hasattr(n, 'get_text') else str(n) for n in line_nodes).strip()
        if plain:
            non_empty.append((plain, line_nodes))
    return non_empty


def _extract_source_meta(item, num):
    url = ''
    existing_a = item.find('a', href=True)
    if existing_a and urlsplit(existing_a['href']).scheme.lower() in {'http', 'https'}:
        url = existing_a['href'].strip()
        existing_a['target'] = '_blank'
        existing_a['rel'] = 'noopener noreferrer'
    else:
        m = BARE_URL_RE.search(item.get_text(' ', strip=True))
        if m:
            candidate = _clean_url_tail(m.group(1))
            if urlsplit(candidate).scheme.lower() in {'http', 'https'}:
                url = candidate

    raw_text = item.get_text(' ', strip=True)
    title = SOURCE_NUM_PREFIX_RE.sub('', raw_text, count=1).strip()
    if url:
        title = title.replace(url, '').strip()
    title = re.sub(r'^[\s—–\-:|]+|[\s—–\-:|]+$', '', title)
    if not title:
        title = url or f'Source {num}'
    return title, url


def _transform_citations(soup, used_ids):
    sources_map = {}
    source_container_ids = set()

    for heading in soup.find_all(['h2', 'h3']):
        if not SOURCES_HEADING_RE.match(heading.get_text(' ', strip=True)):
            continue
        heading_level = int(heading.name[1])
        sib = heading.find_next_sibling()
        while sib is not None:
            if getattr(sib, 'name', None) in {'h1', 'h2', 'h3'} and int(sib.name[1]) <= heading_level:
                break
            if getattr(sib, 'name', None) in {'ul', 'ol'}:
                source_container_ids.add(id(sib))
                is_ordered = sib.name == 'ol'
                try:
                    counter = int(sib.get('start', 1))
                except (TypeError, ValueError):
                    counter = 1
                for li in sib.find_all('li', recursive=False):
                    text = li.get_text(' ', strip=True)
                    m = SOURCE_NUM_PREFIX_RE.match(text)
                    num = m.group(1) if m else (str(counter) if is_ordered else None)
                    counter += 1
                    if not num or num in sources_map:
                        continue
                    _linkify_bare_urls(soup, li)
                    title, url = _extract_source_meta(li, num)
                    anchor_id = f'source-{num}'
                    if li.get('id'):
                        anchor_id = li['id']
                    elif anchor_id not in used_ids:
                        li['id'] = anchor_id
                        used_ids.add(anchor_id)
                    else:
                        continue
                    li['data-source-num'] = num
                    li['data-source-title'] = title
                    if url:
                        li['data-source-url'] = url
                    sources_map[num] = {'id': anchor_id, 'title': title, 'url': url}
            elif getattr(sib, 'name', None) == 'p':
                preview_lines = []
                buf = []
                for child in sib.contents:
                    if isinstance(child, NavigableString):
                        parts = str(child).split('\n')
                        buf.append(parts[0])
                        for part in parts[1:]:
                            joined_line = ''.join(buf).strip()
                            if joined_line:
                                preview_lines.append(joined_line)
                            buf = [part]
                    elif getattr(child, 'name', None) == 'br':
                        joined_line = ''.join(buf).strip()
                        if joined_line:
                            preview_lines.append(joined_line)
                        buf = []
                    else:
                        buf.append(child.get_text())
                if ''.join(buf).strip():
                    preview_lines.append(''.join(buf).strip())

                if (
                    len(preview_lines) > 1
                    and SOURCE_NUM_PREFIX_RE.match(preview_lines[0])
                    and sum(1 for line in preview_lines if SOURCE_NUM_PREFIX_RE.match(line)) >= 2
                ):
                    next_sib = sib.find_next_sibling()
                    ol = soup.new_tag('ol', attrs={'class': 'sources-list'})
                    source_container_ids.add(id(ol))
                    grouped_entries = []
                    for plain_line, line_nodes in _split_paragraph_lines(sib):
                        m = SOURCE_NUM_PREFIX_RE.match(plain_line)
                        if m:
                            grouped_entries.append([m.group(1), list(line_nodes)])
                        elif grouped_entries:
                            grouped_entries[-1][1].append(NavigableString(' '))
                            grouped_entries[-1][1].extend(line_nodes)
                    for num, entry_nodes in grouped_entries:
                        li = soup.new_tag('li', value=num)
                        for node in entry_nodes:
                            li.append(node)
                        _linkify_bare_urls(soup, li)
                        title, url = _extract_source_meta(li, num)
                        anchor_id = f'source-{num}'
                        if num not in sources_map and anchor_id not in used_ids:
                            li['id'] = anchor_id
                            used_ids.add(anchor_id)
                            li['data-source-num'] = num
                            li['data-source-title'] = title
                            if url:
                                li['data-source-url'] = url
                            sources_map[num] = {'id': anchor_id, 'title': title, 'url': url}
                        ol.append(li)
                    sib.replace_with(ol)
                    sib = next_sib
                    continue
                text = sib.get_text(' ', strip=True)
                m = SOURCE_NUM_PREFIX_RE.match(text)
                if m:
                    source_container_ids.add(id(sib))
                    num = m.group(1)
                    if num not in sources_map:
                        _linkify_bare_urls(soup, sib)
                        title, url = _extract_source_meta(sib, num)
                        anchor_id = f'source-{num}'
                        if sib.get('id'):
                            anchor_id = sib['id']
                        elif anchor_id not in used_ids:
                            sib['id'] = anchor_id
                            used_ids.add(anchor_id)
                        else:
                            anchor_id = None
                        if anchor_id:
                            sib['data-source-num'] = num
                            sib['data-source-title'] = title
                            if url:
                                sib['data-source-url'] = url
                            sources_map[num] = {'id': anchor_id, 'title': title, 'url': url}
            sib = sib.find_next_sibling()

    if not sources_map:
        return

    skip_tags = {'a', 'code', 'pre', 'script', 'style', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6'}
    for node in list(soup.descendants):
        if not isinstance(node, NavigableString):
            continue
        if any(parent.name in skip_tags or id(parent) in source_container_ids for parent in node.parents):
            continue
        text = str(node)
        if '[' not in text:
            continue
        parts = []
        last = 0
        for m in INLINE_CITE_RE.finditer(text):
            num = m.group(1)
            if num not in sources_map:
                continue
            info = sources_map[num]
            if m.start() > last:
                parts.append(NavigableString(text[last:m.start()]))
            link = soup.new_tag('a', attrs={
                'class': 'citation',
                'href': '#' + info['id'],
                'data-cite': num,
                'aria-label': f'Source {num}: {info["title"]}',
                'aria-haspopup': 'dialog',
                'aria-controls': 'reader-cite-popover',
                'aria-expanded': 'false',
            })
            link.string = f'[{num}]'
            parts.append(link)
            last = m.end()
        if parts:
            if last < len(text):
                parts.append(NavigableString(text[last:]))
            for part in parts:
                node.insert_before(part)
            node.extract()


def _nearest_heading_text(element):
    for prev in element.find_all_previous(['h2', 'h3', 'h4']):
        if prev.find_parent('details') is None:
            return prev.get_text(' ', strip=True)
    return ''


def render(manuscript, target, *, lang=None):
    manuscript, target = Path(manuscript).resolve(), Path(target).resolve()
    if manuscript == target or target.exists():
        raise ValueError('Choose a new output file; source and existing outputs are protected')
    raw_text = manuscript.read_text(encoding='utf-8-sig')
    if len(raw_text.encode('utf-8')) > 2_000_000:
        raise ValueError('Manuscript exceeds 2 MB')
    meta, body_text, _offset = strip_frontmatter(raw_text)
    resolved_lang = (lang or meta.get('lang') or 'en').strip()
    if not SAFE_LANG_RE.match(resolved_lang):
        raise ValueError(f'Invalid BCP 47 language code: {resolved_lang!r}')

    soup = BeautifulSoup(
        markdown.markdown(
            body_text,
            extensions=['tables', 'toc', 'md_in_html', 'footnotes', 'fenced_code'],
            extension_configs={'toc': {'slugify': _toc_slugify}},
        ),
        'html.parser',
    )
    # Reject raw CDATA / XML declarations / processing instructions (which browsers parse as bogus comments
    # outside SVG/MathML, allowing `<![CDATA[><script>...` injection) and strip HTML comments before sanitization.
    for node in list(soup.descendants):
        if isinstance(node, (CData, Declaration, Doctype, ProcessingInstruction)):
            raise ValueError('Raw CDATA, XML declarations, and processing instructions are not supported')
        if isinstance(node, Comment):
            node.extract()

    # Fail loudly on raw inline <svg> rather than unwrapping it into stray text.
    if soup.find('svg') is not None:
        raise ValueError('Inline <svg> is not supported; save it as a local .svg file and link it with ![Alt](diagram.svg)')

    # Fail loudly on unsupported MathML elements or active/link attributes instead of flattening formulas.
    for math_el in soup.find_all('math'):
        for el in [math_el, *math_el.find_all(True)]:
            if el.name not in MATHML_TAGS:
                raise ValueError(f'Unsupported MathML element <{el.name}>; rewrite using supported Presentation MathML')
            for attr_name in el.attrs:
                low_attr = attr_name.lower()
                if low_attr in {'href', 'xlink:href'} or low_attr.startswith('on'):
                    raise ValueError(f'Active or link attribute {attr_name!r} is not supported on MathML element <{el.name}>')

    # Source-derived HTML is data, not executable UI code.
    for tag in list(soup.find_all(['script', 'style', 'iframe', 'object', 'embed', 'base', 'link', 'meta', 'form'])):
        tag.decompose()
    for tag in list(soup.find_all(True)):
        if tag.name not in ALLOWED:
            tag.unwrap()
            continue
        allowed_attrs = set(GLOBAL_SAFE_ATTRS) | ELEMENT_ATTRS.get(tag.name, set())
        if tag.name in MATHML_TAGS:
            allowed_attrs |= MATHML_ATTRS
        keep_classes = []
        if tag.name == 'code' and tag.get('class'):
            raw_classes = tag['class'] if isinstance(tag['class'], list) else str(tag['class']).split()
            keep_classes = [cls for cls in raw_classes if CODE_LANG_CLASS_RE.match(cls)]
        align_class = None
        if tag.name in {'th', 'td'} and tag.get('style'):
            align_m = TEXT_ALIGN_RE.search(str(tag['style']))
            if align_m:
                align_class = f'align-{align_m.group(1).lower()}'
        for key in list(tag.attrs):
            if key not in allowed_attrs:
                del tag[key]
        if keep_classes:
            tag['class'] = keep_classes
        if align_class:
            tag['class'] = [align_class]
        if tag.name == 'a' and 'href' in tag.attrs:
            href = tag.get('href', '').strip()
            norm = href.replace('\\', '/')
            parsed = urlsplit(norm)
            if (
                parsed.scheme.lower() not in {'', 'https', 'http'}
                or (parsed.scheme == '' and (bool(parsed.netloc) or norm.startswith('/') or href.startswith('\\')))
            ):
                del tag['href']

    titles = soup.find_all('h1')
    if len(titles) != 1:
        raise ValueError('Use exactly one top-level title')

    initial_ids = [tag['id'] for tag in soup.select('[id]')]
    if len(initial_ids) != len(set(initial_ids)) or set(initial_ids) & RESERVED_IDS:
        raise ValueError('Duplicate or reserved ID')
    used_ids = set(initial_ids) | RESERVED_IDS

    # Trusted renderer transforms (after untrusted source HTML sanitization).
    _transform_epistemic_blockquotes(soup)
    _transform_timestamps(soup)
    _transform_citations(soup, used_ids)

    total = 0
    for image in list(soup.find_all('img')):
        src = image.get('src', '').strip()
        decoded_src = unquote(src)
        # Reject URI schemes, UNC paths (//host/share), POSIX roots (/...), and Windows drive paths
        # BEFORE calling Path.resolve() so Windows never triggers an SMB lookup.
        if (
            not decoded_src
            or re.match(r'^[a-zA-Z][\w+.-]*:', src)
            or decoded_src.startswith(('/', '\\'))
            or re.match(r'^[A-Za-z]:', decoded_src)
        ):
            raise ValueError('Images must be local to the manuscript workspace')
        path = (manuscript.parent / decoded_src).resolve()
        if not path.is_relative_to(manuscript.parent):
            raise ValueError('Images must be local to the manuscript workspace')
        total += path.stat().st_size
        if total > 20_000_000:
            raise ValueError('Image input budget exceeds 20 MB')
        data, mime, width, height = image_info(path)
        if not image.get('alt', '').strip():
            raise ValueError('Every teaching image needs alternative text')
        image['src'] = f'data:{mime};base64,' + base64.b64encode(data).decode('ascii')
        image['width'], image['height'] = str(width), str(height)
        image['loading'] = 'lazy'
        button = soup.new_tag('button', attrs={
            'type': 'button',
            'class': 'zoom',
            'aria-haspopup': 'dialog',
            'aria-controls': 'figure-dialog',
            'aria-label': 'Enlarge: ' + image['alt'],
        })
        hint = soup.new_tag('span', attrs={'class': 'zoom-hint', 'aria-hidden': 'true'})
        hint.string = 'Enlarge figure ↗'

        existing_figure = image.find_parent('figure')
        if existing_figure is not None:
            image.replace_with(button)
            button.append(image)
            button.append(hint)
            continue

        figure = soup.new_tag('figure')
        parent = image.parent
        if parent.name == 'p' and not parent.get_text(strip=True) and len(parent.find_all('img')) == 1:
            parent.replace_with(figure)
        else:
            image.replace_with(figure)
        button.append(image.extract())
        button.append(hint)
        figure.append(button)
        following = figure.find_next_sibling()
        if following and following.name == 'p' and following.find('em') and following.get_text(strip=True) == following.find('em').get_text(strip=True):
            caption = soup.new_tag('figcaption')
            for node in list(following.find('em').contents):
                caption.append(node.extract())
            figure.append(caption)
            following.decompose()

    for table in soup.find_all('table'):
        thead = table.find('thead')
        tbody = table.find('tbody')
        if thead:
            for header in thead.find_all('th'):
                header['scope'] = 'col'
        if tbody:
            for header in tbody.find_all('th'):
                header['scope'] = 'row'
        elif not thead:
            first_row = table.find('tr')
            if first_row:
                for header in first_row.find_all('th'):
                    header['scope'] = 'col'
                for row in table.find_all('tr')[1:]:
                    for header in row.find_all('th'):
                        header['scope'] = 'row'
        heading_ctx = _nearest_heading_text(table)
        table_label = f'Scrollable table: {heading_ctx}' if heading_ctx else 'Scrollable data table'
        table.wrap(soup.new_tag('div', attrs={
            'class': 'table-scroll',
            'role': 'region',
            'tabindex': '0',
            'aria-label': table_label,
        }))

    all_headings = soup.find_all(['h2', 'h3'])
    for heading in all_headings:
        heading['tabindex'] = '-1'
    # Exclude headings inside <details> from Contents TOC so hidden self-check answers are never spoiled.
    headings = [h for h in all_headings if h.find_parent('details') is None]

    actions_html = (
        '<div class="tools-actions">'
        '<button id="reader-search-btn" type="button" class="tool-btn" aria-haspopup="dialog" aria-controls="search-dialog">'
        '<span>Search</span><kbd aria-hidden="true">Ctrl+K</kbd></button>'
        '<button id="reader-theme-btn" type="button" class="tool-btn" aria-pressed="false" aria-label="Switch to dark theme">'
        '<span class="theme-label">Dark</span></button>'
        '</div>'
    )
    top_headings = [h for h in headings if h.parent == soup]
    if headings:
        toc_items = []
        for h in headings:
            hid = h.get('id')
            if not hid:
                continue
            cls = 'toc-h3' if h.name == 'h3' else 'toc-h2'
            toc_items.append(f'<li class="{cls}"><a href="#{html.escape(hid, quote=True)}">{html.escape(h.get_text())}</a></li>')
        tools_html = (
            '<div class="reading-tools" role="region" aria-label="Reading tools">'
            '<details class="contents"><summary>Contents</summary>'
            '<nav aria-label="Lesson contents"><ul>' + ''.join(toc_items) + '</ul></nav></details>'
            + actions_html + '</div>'
        )
        if top_headings:
            top_headings[0].insert_before(BeautifulSoup(tools_html, 'html.parser'))
        else:
            titles[0].insert_after(BeautifulSoup(tools_html, 'html.parser'))
    else:
        tools_html = '<div class="reading-tools reading-tools-compact" role="region" aria-label="Reading tools">' + actions_html + '</div>'
        titles[0].insert_after(BeautifulSoup(tools_html, 'html.parser'))

    # Post-transform ID uniqueness & internal-anchor integrity check.
    final_ids = [tag['id'] for tag in soup.select('[id]')]
    if len(final_ids) != len(set(final_ids)):
        raise ValueError('Duplicate ID after rendering transforms')
    valid_targets = set(final_ids) | {'reading'}
    for anchor in soup.select('a[href^="#"]'):
        ref = anchor['href'][1:]
        if ref and ref not in valid_targets:
            raise ValueError('Broken in-document reference: ' + anchor['href'])

    title = html.escape(titles[0].get_text())
    style, script = ((ASSETS / name).read_text(encoding='utf-8') for name in ['reader.css', 'reader.js'])

    # Keep #figure-dialog first so document.querySelector("dialog") targets it cleanly.
    figure_dialog = (
        '<dialog id="figure-dialog" aria-labelledby="figure-title">'
        '<div class="dialog-head"><span id="figure-title">Figure detail</span>'
        '<div class="zoom-actions">'
        '<button id="figure-size" type="button" class="dialog-btn" aria-pressed="false">Actual size</button>'
        '<button id="figure-close" type="button" class="dialog-btn" autofocus>Close</button>'
        '</div></div><div class="image-view"></div></dialog>'
    )
    search_dialog = (
        '<dialog id="search-dialog" aria-labelledby="reader-search-title">'
        '<div class="dialog-head"><span id="reader-search-title">Search lesson</span>'
        '<div class="zoom-actions"><button id="reader-search-close" type="button" class="dialog-btn">Close</button></div></div>'
        '<div class="search-body">'
        '<div class="search-input-wrap">'
        '<label class="sr-only" for="reader-search-input">Search headings, passages, notes, tables, and figures</label>'
        '<input id="reader-search-input" type="search" placeholder="Search concepts, figures, notes…" autocomplete="off" spellcheck="false">'
        '<div class="search-meta-row">'
        '<span id="reader-search-status" class="search-status" aria-live="polite"></span>'
        '<label class="shortcut-pref"><input id="reader-shortcut-toggle" type="checkbox" checked> Enable <kbd>/</kbd> shortcut</label>'
        '</div>'
        '</div>'
        '<ul id="reader-search-results" class="search-results" aria-label="Search results"></ul>'
        '</div></dialog>'
    )
    cite_popover = (
        '<div id="reader-cite-popover" class="cite-popover" role="dialog" aria-labelledby="reader-cite-title" hidden>'
        '<div class="cite-popover-head">'
        '<span id="reader-cite-eyebrow" class="cite-eyebrow">Source</span>'
        '<button id="reader-cite-close" type="button" class="cite-close" aria-label="Close source preview">×</button>'
        '</div>'
        '<p id="reader-cite-title" class="cite-title"></p>'
        '<div class="cite-actions">'
        '<a id="reader-cite-url" class="cite-link" target="_blank" rel="noopener noreferrer" hidden>Open source ↗</a>'
        '<a id="reader-cite-jump" class="cite-jump" href="#reading">Jump to References ↓</a>'
        '</div></div>'
    )

    # Single bundled <script> in <head> runs zero-FOUC theme bootstrap synchronously before body paint.
    # Hash-pinned CSP ensures no injected inline script or external network resource can execute.
    script_hash = base64.b64encode(hashlib.sha256(script.encode('utf-8')).digest()).decode('ascii')
    csp = (
        f"default-src 'none'; img-src data:; style-src 'unsafe-inline'; "
        f"script-src 'sha256-{script_hash}'; base-uri 'none'; form-action 'none'"
    )
    page = (
        f'<!doctype html><html lang="{html.escape(resolved_lang, quote=True)}" class="no-js"><head>'
        '<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<meta http-equiv="Content-Security-Policy" content="{csp}">'
        '<title>' + title + '</title>'
        '<style>' + style + '</style>'
        '<script>' + script + '</script>'
        '</head><body>'
        '<a class="skip" href="#reading">Skip to lesson</a>'
        '<main id="reading" tabindex="-1">' + str(soup) + '</main>'
        + figure_dialog + search_dialog + cite_popover +
        '</body></html>'
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open('x', encoding='utf-8') as output:
        output.write(page)
    return {
        'output': str(target),
        'lang': resolved_lang,
        'image_count': len(soup.find_all('img')),
        'bytes': target.stat().st_size,
        'semantic_review': False,
    }


def main():
    import json
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manuscript', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--lang', default=None, help='BCP 47 document language tag (overrides frontmatter lang:, default en)')
    args = parser.parse_args()
    try:
        print(json.dumps(render(args.manuscript, args.output, lang=args.lang), indent=2))
    except (OSError, ValueError, ET.ParseError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
