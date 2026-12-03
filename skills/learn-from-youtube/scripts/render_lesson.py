"""Optional offline Markdown reader. No course-specific inputs or synthesis.

Requires markdown, beautifulsoup4 and Pillow. Local images stay byte-identical;
remote images, escaping asset paths and active source HTML are not accepted.
"""
import argparse
import base64
import html
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

import markdown
from bs4 import BeautifulSoup, NavigableString
from PIL import Image

ASSETS = Path(__file__).resolve().parent.parent / 'assets'
ALLOWED = set('h1 h2 h3 h4 h5 h6 p a strong em b i s del ul ol li blockquote pre code hr br table thead tbody tr th td img details summary div span sup sub dl dt dd'.split())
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
    'reader-search-btn',
    'reader-theme-btn',
    'reader-cite-popover',
    'reader-cite-eyebrow',
    'reader-cite-title',
    'reader-cite-url',
    'reader-cite-jump',
    'reader-cite-close',
}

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

TS_PART = r'(?:\d{1,2}:[0-5]\d:[0-5]\d|\d{1,3}:[0-5]\d)'
TS_RE = re.compile(rf'^\s*({TS_PART})(?:\s*[-–—]\s*({TS_PART}))?\s*$')

SOURCES_HEADING_RE = re.compile(r'^(sources|references)\b', re.I)
SOURCE_NUM_PREFIX_RE = re.compile(r'^\s*\[(\d+)\]\s*')
BARE_URL_RE = re.compile(r'(https?://[^\s<>)\]]+)')
INLINE_CITE_RE = re.compile(r'\[(\d+)\]')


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
                if key.startswith('on') or (key == 'href' and not value.startswith('#')) or re.search(r'url\(\s*[\"\x27]?(?!#)', value, re.I):
                    raise ValueError('SVG links/events are not supported')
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
                box = soup.new_tag('aside', attrs={'class': ['epistemic-note', note_class]})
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
        m = TS_RE.match(raw)
        if not m:
            continue
        start, end = m.group(1), m.group(2)
        formatted = f'{start}–{end}' if end else start
        badge = soup.new_tag('span', attrs={'class': 'ts-badge'})
        badge.string = formatted
        code.replace_with(badge)


def _clean_url_tail(url):
    return url.rstrip('.,;:)')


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
                raw_lines = [line.strip() for line in sib.get_text('\n').splitlines() if line.strip()]
                if len(raw_lines) > 1 and all(SOURCE_NUM_PREFIX_RE.match(line) for line in raw_lines):
                    next_sib = sib.find_next_sibling()
                    ol = soup.new_tag('ol', attrs={'class': 'sources-list'})
                    source_container_ids.add(id(ol))
                    for line in raw_lines:
                        m = SOURCE_NUM_PREFIX_RE.match(line)
                        num = m.group(1)
                        li = soup.new_tag('li', value=num)
                        li.string = line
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


def render(manuscript, target):
    manuscript, target = Path(manuscript).resolve(), Path(target).resolve()
    if manuscript == target or target.exists():
        raise ValueError('Choose a new output file; source and existing outputs are protected')
    text = manuscript.read_text(encoding='utf-8')
    if len(text.encode('utf-8')) > 2_000_000:
        raise ValueError('Manuscript exceeds 2 MB')
    soup = BeautifulSoup(
        markdown.markdown(text, extensions=['tables', 'toc', 'md_in_html', 'footnotes', 'fenced_code']),
        'html.parser',
    )
    # Source-derived HTML is data, not executable UI code.
    for tag in list(soup.find_all(['script', 'style', 'iframe', 'object', 'embed', 'base', 'link', 'meta', 'form'])):
        tag.decompose()
    for tag in list(soup.find_all(True)):
        if tag.name not in ALLOWED:
            tag.unwrap()
            continue
        for key in list(tag.attrs):
            if key not in {'id', 'href', 'src', 'alt', 'title', 'colspan', 'rowspan', 'start'}:
                del tag[key]
        if tag.name == 'a':
            href = tag.get('href', '').strip()
            if urlsplit(href).scheme.lower() not in {'', 'https', 'http'}:
                del tag['href']
    titles = soup.find_all('h1')
    if len(titles) != 1:
        raise ValueError('Use exactly one top-level title')
    ids = [tag['id'] for tag in soup.select('[id]')]
    if len(ids) != len(set(ids)) or set(ids) & RESERVED_IDS:
        raise ValueError('Duplicate or reserved ID')
    used_ids = set(ids) | RESERVED_IDS
    for anchor in soup.select('a[href^="#"]'):
        if anchor['href'][1:] not in ids:
            raise ValueError('Broken in-document reference: ' + anchor['href'])

    # Trusted renderer transforms (after untrusted source HTML sanitization).
    _transform_epistemic_blockquotes(soup)
    _transform_timestamps(soup)
    _transform_citations(soup, used_ids)

    total = 0
    for image in list(soup.find_all('img')):
        src = image.get('src', '')
        path = (manuscript.parent / src).resolve()
        if re.match(r'^[a-zA-Z][\w+.-]*:', src) or not path.is_relative_to(manuscript.parent):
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
        figure = soup.new_tag('figure')
        parent = image.parent
        if parent.name == 'p' and not parent.get_text(strip=True) and len(parent.find_all('img')) == 1:
            parent.replace_with(figure)
        else:
            image.replace_with(figure)
        button = soup.new_tag('button', attrs={
            'type': 'button',
            'class': 'zoom',
            'aria-haspopup': 'dialog',
            'aria-controls': 'figure-dialog',
            'aria-label': 'Enlarge: ' + image['alt'],
        })
        button.append(image.extract())
        hint = soup.new_tag('span', attrs={'class': 'zoom-hint', 'aria-hidden': 'true'})
        hint.string = 'Enlarge figure ↗'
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
        for header in table.find_all('th'):
            header['scope'] = 'col'
        table.wrap(soup.new_tag('div', attrs={'class': 'table-scroll', 'tabindex': '0', 'aria-label': 'Comparison table; scroll if needed'}))

    headings = soup.find_all(['h2', 'h3'])
    for heading in headings:
        heading['tabindex'] = '-1'

    actions_html = (
        '<div class="tools-actions">'
        '<button id="reader-search-btn" type="button" class="tool-btn" aria-haspopup="dialog" aria-controls="search-dialog">'
        '<span>Search</span><kbd aria-hidden="true">/</kbd></button>'
        '<button id="reader-theme-btn" type="button" class="tool-btn" aria-pressed="false" aria-label="Switch to dark theme">'
        '<span class="theme-label">Dark</span></button>'
        '</div>'
    )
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
        headings[0].insert_before(BeautifulSoup(tools_html, 'html.parser'))
    else:
        tools_html = '<div class="reading-tools reading-tools-compact" role="region" aria-label="Reading tools">' + actions_html + '</div>'
        titles[0].insert_after(BeautifulSoup(tools_html, 'html.parser'))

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
        '<span id="reader-search-status" class="search-status" aria-live="polite"></span>'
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
    page = (
        '<!doctype html><html lang="en" class="no-js"><head>'
        '<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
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
    return {'output': str(target), 'image_count': len(soup.find_all('img')), 'bytes': target.stat().st_size, 'semantic_review': False}


def main():
    import json
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manuscript', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(render(args.manuscript, args.output), indent=2))
    except (OSError, ValueError, ET.ParseError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
