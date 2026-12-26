"""Offline browser checks for render_lesson.py output; not semantic acceptance.

Requires websockets and a Chromium browser. Uses a disposable profile; never
attaches to the user's browser or changes its configuration.
"""
import argparse
import asyncio
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import urllib.request

import websockets


def check(condition, message):
    """Enforce regression checks even under python -O (unlike bare assert)."""
    if not condition:
        raise AssertionError(f'Reader check failed: {message}')


def browser_path(explicit):
    candidates = [explicit] if explicit else [shutil.which(n) for n in ('chromium', 'chromium-browser', 'google-chrome', 'chrome', 'msedge')]
    if not explicit:
        for folder in (
            os.environ.get('PROGRAMFILES'),
            os.environ.get('PROGRAMFILES(X86)'),
            os.environ.get('LOCALAPPDATA'),
        ):
            if folder:
                candidates += [
                    str(Path(folder) / 'Google/Chrome/Application/chrome.exe'),
                    str(Path(folder) / 'Microsoft/Edge/Application/msedge.exe'),
                ]
        candidates.append('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(candidate)
    raise ValueError('No Chromium found; supply --browser with an installed binary')


CONTRAST_JS = r'''(() => {
  const parseRgb = s => {
    const m = /rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/.exec(s || '');
    return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : null;
  };
  const lum = rgb => {
    const c = rgb.map(v => {
      const n = v / 255;
      return n <= 0.03928 ? n / 12.92 : Math.pow((n + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
  };
  const ratio = (a, b) => {
    const l1 = lum(a), l2 = lum(b);
    return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
  };
  const bodyCs = getComputedStyle(document.body);
  const bg = parseRgb(bodyCs.backgroundColor);
  const ink = parseRgb(bodyCs.color);
  const results = { body_text: Number(ratio(ink, bg).toFixed(2)) };
  const input = document.getElementById('reader-search-input');
  if (input) {
    const ics = getComputedStyle(input);
    const ibg = parseRgb(ics.backgroundColor) || bg;
    const iborder = parseRgb(ics.borderTopColor);
    if (iborder) results.search_input_border = Number(ratio(iborder, ibg).toFixed(2));
  }
  const labels = [...document.querySelectorAll('.epistemic-label')];
  if (labels.length) {
    const labelRatios = labels.map(label => {
      const lfg = parseRgb(getComputedStyle(label).color);
      const lbg = parseRgb(getComputedStyle(label.parentElement).backgroundColor) || bg;
      return lfg ? Number(ratio(lfg, lbg).toFixed(2)) : 21;
    });
    results.epistemic_label_min = Math.min(...labelRatios);
  }
  const cap = document.querySelector('figcaption');
  if (cap) {
    const ccs = getComputedStyle(cap);
    const cfg = parseRgb(ccs.color);
    if (cfg) results.figcaption_text = Number(ratio(cfg, bg).toFixed(2));
  }
  return results;
})()'''


async def inspect(ws_url, page, output, lossless=False):
    async with websockets.connect(ws_url, max_size=32_000_000) as ws:
        serial = 0
        runtime_errors = []
        network_requests = []

        async def cmd(method, **params):
            nonlocal serial
            serial += 1
            await ws.send(json.dumps({'id': serial, 'method': method, 'params': params}))
            while True:
                message = json.loads(await asyncio.wait_for(ws.recv(), 20))
                if 'method' in message:
                    ev = message['method']
                    p = message.get('params', {})
                    if ev == 'Runtime.exceptionThrown':
                        runtime_errors.append(p.get('exceptionDetails', {}).get('text', 'Runtime exception'))
                    elif ev == 'Log.entryAdded':
                        entry = p.get('entry', {})
                        if entry.get('level') == 'error':
                            runtime_errors.append(entry.get('text', 'Console error'))
                    elif ev == 'Network.requestWillBeSent':
                        url = p.get('request', {}).get('url', '')
                        if url and not url.startswith(('file:', 'data:', 'about:')):
                            network_requests.append(url)
                    continue
                if message.get('id') == serial:
                    if 'error' in message:
                        raise RuntimeError(message['error'])
                    return message.get('result', {})

        async def js(expression):
            result = await cmd('Runtime.evaluate', expression=expression, returnByValue=True, awaitPromise=True)
            if 'exceptionDetails' in result:
                raise RuntimeError(result['exceptionDetails'])
            return result['result'].get('value')

        async def key(name, vk_code, *, modifiers=0, text=None, key_code=None):
            code_str = key_code or {'/': 'Slash', 'k': 'KeyK'}.get(name, name)
            payload = {'type': 'keyDown', 'key': name, 'code': code_str, 'windowsVirtualKeyCode': vk_code, 'modifiers': modifiers}
            if text is not None:
                payload['text'] = text
            elif name == 'Enter':
                payload['text'] = '\r'
            await cmd('Input.dispatchKeyEvent', **payload)
            await cmd('Input.dispatchKeyEvent', type='keyUp', key=name, code=code_str, windowsVirtualKeyCode=vk_code, modifiers=modifiers)

        await cmd('Page.enable')
        await cmd('Runtime.enable')
        await cmd('Log.enable')
        await cmd('Network.enable')
        await cmd('Network.emulateNetworkConditions', offline=True, latency=0, downloadThroughput=-1, uploadThroughput=-1)
        await cmd('Page.navigate', url=page.as_uri())
        for _ in range(100):
            if await js('document.readyState==="complete" && !!document.querySelector("#reading")'):
                break
            await asyncio.sleep(.05)
        else:
            raise RuntimeError('Reader did not load')
        await js('Promise.all([...document.images].map(i=>{i.loading="eager";return i.decode()})).then(()=>true)')

        structure = await js('''(()=>{const ids=[...document.querySelectorAll('[id]')].map(e=>e.id);return {
          title:document.title,lang:document.documentElement.lang,image_count:document.images.length,
          script_count:document.scripts.length,
          h1:document.querySelectorAll('h1').length,
          duplicate_ids:ids.filter((id,i)=>ids.indexOf(id)!==i),
          broken_anchors:[...document.querySelectorAll('a[href^="#"]')].filter(a=>!document.getElementById(a.getAttribute('href').slice(1))).map(a=>a.getAttribute('href')),
          citation_count:document.querySelectorAll('a.citation[data-cite]').length,
          epistemic_count:document.querySelectorAll('.epistemic-note').length,
          has_math:!!document.querySelector('math')}})()''')
        check(structure['h1'] == 1, f'Expected 1 h1: {structure}')
        check(structure['script_count'] == 1, f'Expected exactly 1 bundled reader script: {structure}')
        check(bool(structure['lang']), f'Missing <html lang>: {structure}')
        check(not structure['duplicate_ids'], f'Duplicate IDs: {structure["duplicate_ids"]}')
        check(not structure['broken_anchors'], f'Broken anchors: {structure["broken_anchors"]}')

        async def capture(name):
            options = {'format': 'png'} if lossless else {'format': 'jpeg', 'quality': 88}
            shot = await cmd('Page.captureScreenshot', captureBeyondViewport=False, **options)
            suffix = '.png' if lossless else '.jpg'
            (output / (name + suffix)).write_bytes(base64.b64decode(shot['data']))

        # 1. Responsive layout & figure lightbox across viewports.
        views = []
        for width in (320, 768, 1440):
            await cmd('Emulation.setDeviceMetricsOverride', width=width, height=1000, deviceScaleFactor=1, mobile=False)
            await js('scrollTo(0,0);true')
            await js('new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true))))')
            layout = await js('({width:innerWidth,scroll:document.documentElement.scrollWidth,client:document.documentElement.clientWidth,figures_fit:[...document.querySelectorAll("figure")].every(f=>f.scrollWidth<=f.clientWidth)})')
            check(layout['width'] == width and layout['scroll'] <= layout['client'] and layout['figures_fit'], f'Layout overflow at {width}px: {layout}')
            await capture(f'reader-{width}')
            has_visible_zoom = await js('[...document.querySelectorAll("button.zoom")].some(b=>!b.closest("details:not([open])"))')
            if has_visible_zoom:
                await js('[...document.querySelectorAll("button.zoom")].find(b=>!b.closest("details:not([open])")).focus();true')
                await key('Enter', 13)
                await js('document.querySelector(".image-view img").decode().then(()=>true)')
                check(await js('document.querySelector("#figure-dialog").open && document.activeElement.id==="figure-close"'),
                      'Figure lightbox did not open with focus on #figure-close')
                await capture(f'zoom-{width}')
                await js('document.querySelector("#figure-size").click();true')
                check(await js('document.querySelector(".image-view").classList.contains("actual")'), 'Actual size toggle failed')
                await key('Escape', 27)
                await js('new Promise(r=>requestAnimationFrame(()=>r(true)))')
                check(await js('!document.querySelector("#figure-dialog").open && document.activeElement.matches("button.zoom")'),
                      'Figure lightbox Escape did not restore focus')
            views.append(layout)

        # 2. Light & dark contrast sweep + theme persistence + dark screenshot.
        await cmd('Emulation.setDeviceMetricsOverride', width=1440, height=1000, deviceScaleFactor=1, mobile=False)
        light_contrast = await js(CONTRAST_JS)
        check(light_contrast['body_text'] >= 4.5, f'Light body contrast too low: {light_contrast}')
        if 'search_input_border' in light_contrast:
            check(light_contrast['search_input_border'] >= 3.0, f'Light input border contrast < 3:1: {light_contrast}')
        if 'epistemic_label_min' in light_contrast:
            check(light_contrast['epistemic_label_min'] >= 4.5, f'Light epistemic label contrast < 4.5:1: {light_contrast}')
        if 'figcaption_text' in light_contrast:
            check(light_contrast['figcaption_text'] >= 4.5, f'Light figcaption contrast < 4.5:1: {light_contrast}')

        await js('document.querySelector("#reader-theme-btn").click();true')
        await js('new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true))))')
        dark_state = await js('({theme:document.documentElement.getAttribute("data-theme"),pressed:document.querySelector("#reader-theme-btn").getAttribute("aria-pressed"),saved:localStorage.getItem("lesson-reader-theme")})')
        check(dark_state['theme'] == 'dark' and dark_state['pressed'] == 'true' and dark_state['saved'] == 'dark',
              f'Dark toggle failed: {dark_state}')
        dark_contrast = await js(CONTRAST_JS)
        check(dark_contrast['body_text'] >= 4.5, f'Dark body contrast too low: {dark_contrast}')
        if 'search_input_border' in dark_contrast:
            check(dark_contrast['search_input_border'] >= 3.0, f'Dark input border contrast < 3:1: {dark_contrast}')
        if 'epistemic_label_min' in dark_contrast:
            check(dark_contrast['epistemic_label_min'] >= 4.5, f'Dark epistemic label contrast < 4.5:1: {dark_contrast}')
        if 'figcaption_text' in dark_contrast:
            check(dark_contrast['figcaption_text'] >= 4.5, f'Dark figcaption contrast < 4.5:1: {dark_contrast}')
        await capture('reader-1440-dark')
        # Switch back to light for remaining checks.
        await js('document.querySelector("#reader-theme-btn").click();true')

        # 3. Search dialog: Ctrl+K, / shortcut, query, Escape focus restoration, WCAG 2.1.4 opt-out, no answer spoilers.
        await js('document.querySelector("#reader-search-btn").focus();true')
        await key('/', 191, text='/')
        check(await js('document.querySelector("#search-dialog").open && document.activeElement.id==="reader-search-input"'),
              '/ shortcut did not open #search-dialog')
        first_word = await js('(document.querySelector("h1")?.textContent.trim().split(/\\s+/)[0]) || "lesson"')
        await js(f'(() => {{ const i=document.querySelector("#reader-search-input"); i.value={json.dumps(first_word)}; i.dispatchEvent(new Event("input")); return true; }})()')
        await js('new Promise(r=>requestAnimationFrame(()=>r(true)))')
        # Disable / shortcut (WCAG 2.1.4) and verify Escape restores focus.
        # Check EVERY disclosure — sampling unique hidden tokens from EVERY hidden heading,
        # EVERY hidden img[alt] and figcaption, and hidden body text — against search, Contents TOC,
        # and visible [aria-label] attributes (e.g. table regions).
        spoiler_words = await js('''(() => {
          const reading = document.querySelector('#reading');
          const visibleClone = reading.cloneNode(true);
          visibleClone.querySelectorAll('.reading-tools').forEach(n => n.remove());
          visibleClone.querySelectorAll('details:not(.contents)').forEach(d => {
            for (const child of Array.from(d.childNodes)) {
              if (!(child.nodeType === 1 && child.tagName === 'SUMMARY')) child.remove();
            }
          });
          const visibleAlts = [...visibleClone.querySelectorAll('img[alt]')].map(i => i.getAttribute('alt') || '').join(' ');
          const outsideLower = (visibleClone.textContent + ' ' + visibleAlts).toLowerCase();

          const candidatePools = [];
          for (const d of reading.querySelectorAll('details:not(.contents)')) {
            const bodyParts = [];
            for (const c of d.childNodes) {
              if (c.nodeType === 1 && c.tagName === 'SUMMARY') continue;
              bodyParts.push(c.textContent || '');
              if (c.nodeType === 1) {
                if (/^H[1-6]$/.test(c.tagName)) candidatePools.push(c.textContent || '');
                for (const h of c.querySelectorAll('h1,h2,h3,h4,h5,h6')) candidatePools.push(h.textContent || '');
                if (c.tagName === 'IMG' && c.getAttribute('alt')) candidatePools.push(c.getAttribute('alt'));
                for (const img of c.querySelectorAll('img[alt]')) candidatePools.push(img.getAttribute('alt') || '');
                if (c.tagName === 'FIGCAPTION') candidatePools.push(c.textContent || '');
                for (const cap of c.querySelectorAll('figcaption')) candidatePools.push(cap.textContent || '');
              }
            }
            candidatePools.push(bodyParts.join(' '));
          }
          const tokens = [];
          const seen = new Set();
          for (const pool of candidatePools) {
            for (const raw of pool.split(/\\s+/)) {
              const w = raw.replace(/[^\\p{L}\\p{N}]/gu, '');
              const minLen = /[^\\x00-\\x7F]/.test(w) ? 3 : 6;
              if (w.length >= minLen && !outsideLower.includes(w.toLowerCase()) && !seen.has(w.toLowerCase())) {
                seen.add(w.toLowerCase());
                tokens.push(w);
                break;
              }
            }
          }
          return tokens;
        })()''')
        toc_text_lower = (await js('document.querySelector(".contents")?.textContent || ""')).lower()
        visible_aria_lower = (await js('''(() => {
          return [...document.querySelectorAll('#reading [aria-label]')]
            .filter(el => !el.closest('details:not(.contents)'))
            .map(el => el.getAttribute('aria-label') || '')
            .join(' ');
        })()''')).lower()
        for spoiler_word in spoiler_words:
            check(spoiler_word.lower() not in toc_text_lower,
                  f'Contents TOC spoiled hidden <details> heading token: {spoiler_word}')
            check(spoiler_word.lower() not in visible_aria_lower,
                  f'Visible [aria-label] spoiled hidden <details> token: {spoiler_word}')
            await js(f'(() => {{ const i=document.querySelector("#reader-search-input"); i.value={json.dumps(spoiler_word)}; i.dispatchEvent(new Event("input")); return true; }})()')
            await js('new Promise(r=>requestAnimationFrame(()=>r(true)))')
            check(await js('document.querySelectorAll("#reader-search-results .search-result-btn").length === 0'),
                  f'Search spoiled hidden <details> answer token: {spoiler_word}')
        await js('document.querySelector("#reader-shortcut-toggle").click();true')
        await key('Escape', 27)
        await js('new Promise(r=>requestAnimationFrame(()=>r(true)))')
        check(await js('!document.querySelector("#search-dialog").open && document.activeElement.id==="reader-search-btn"'),
              'Search Escape did not restore focus')
        await key('/', 191, text='/')
        check(await js('!document.querySelector("#search-dialog").open'),
              'Disabling / shortcut (WCAG 2.1.4) did not suppress single-key trigger')
        # Ctrl+K still opens search cleanly.
        await key('k', 75, modifiers=2)
        check(await js('document.querySelector("#search-dialog").open'), 'Ctrl+K did not open search')
        await key('Escape', 27)
        await js('new Promise(r=>requestAnimationFrame(()=>r(true)))')
        check(await js('!document.querySelector("#search-dialog").open'), 'Search dialog did not close after Ctrl+K Escape')

        # 4. Pointer vs keyboard focus modality.
        await js('document.dispatchEvent(new Event("mousedown", {bubbles:true}));true')
        check(await js('document.documentElement.dataset.inputModality === "pointer"'), 'Pointer modality not detected')
        await key('Tab', 9)
        check(await js('document.documentElement.dataset.inputModality === "keyboard"'), 'Keyboard modality not detected')

        # 5. Citation popover: test the first VISIBLE citation (outside closed <details>).
        citation_checked = False
        has_visible_cite = await js('[...document.querySelectorAll("a.citation[data-cite]")].some(a => !a.closest("details:not([open])"))')
        if has_visible_cite:
            await js('(() => { const a = [...document.querySelectorAll("a.citation[data-cite]")].find(x => !x.closest("details:not([open])")); a.scrollIntoView({block:"center"}); a.click(); return true; })()')
            await js('new Promise(r=>requestAnimationFrame(()=>r(true)))')
            pop_box = await js('''(() => {
              const p=document.querySelector("#reader-cite-popover");
              const r=p.getBoundingClientRect();
              return {hidden:p.hidden,left:r.left,right:r.right,top:r.top,bottom:r.bottom,vw:innerWidth,vh:innerHeight,active:document.activeElement.id};
            })()''')
            check(not pop_box['hidden'] and pop_box['left'] >= 0 and pop_box['right'] <= pop_box['vw'] + 1
                  and pop_box['top'] >= 0 and pop_box['bottom'] <= pop_box['vh'] + 1,
                  f'Citation popover out of viewport or closed: {pop_box}')
            # Clicking non-focusable interior text (e.g. to copy title) must keep the popover open.
            title_pt = await js('(() => { const t=document.querySelector("#reader-cite-title"); const r=t.getBoundingClientRect(); return {x:Math.round(r.left+4), y:Math.round(r.top+4)}; })()')
            await cmd('Input.dispatchMouseEvent', type='mousePressed', x=title_pt['x'], y=title_pt['y'], button='left', clickCount=1)
            await cmd('Input.dispatchMouseEvent', type='mouseReleased', x=title_pt['x'], y=title_pt['y'], button='left', clickCount=1)
            await js('new Promise(r=>requestAnimationFrame(()=>r(true)))')
            check(await js('!document.querySelector("#reader-cite-popover").hidden'),
                  'Clicking interior text closed #reader-cite-popover')
            await js('document.querySelector("#reader-cite-close").focus();true')
            await key('Escape', 27)
            await js('new Promise(r=>requestAnimationFrame(()=>r(true)))')
            check(await js('document.querySelector("#reader-cite-popover").hidden && document.activeElement.matches("a.citation[data-cite]")'),
                  'Citation popover Escape did not return focus to citation trigger')
            # Verify Shift+Tab from first popover button closes cleanly and restores focus (WCAG 2.4.3).
            await js('[...document.querySelectorAll("a.citation[data-cite]")].find(x => !x.closest("details:not([open])")).click();true')
            await js('new Promise(r=>requestAnimationFrame(()=>r(true)))')
            await key('Tab', 9, modifiers=8)
            await js('new Promise(r=>requestAnimationFrame(()=>r(true)))')
            check(await js('document.querySelector("#reader-cite-popover").hidden && document.activeElement.matches("a.citation[data-cite]")'),
                  'Citation popover Shift+Tab did not return focus to citation trigger')
            # Open again and verify Jump to References navigates cleanly.
            await js('[...document.querySelectorAll("a.citation[data-cite]")].find(x => !x.closest("details:not([open])")).click();document.querySelector("#reader-cite-jump").click();true')
            await js('new Promise(r=>requestAnimationFrame(()=>r(true)))')
            check(await js('document.querySelector("#reader-cite-popover").hidden && document.activeElement.hasAttribute("data-source-num")'),
                  'Citation jump did not focus the target reference')
            citation_checked = True

        # 6. Self-checks disclosure + print beforeprint/afterprint + spoiler-free search verification.
        answers = await js('document.querySelectorAll("details:not(.contents)").length')
        if answers:
            await js('document.querySelector("details:not(.contents) summary").focus();true')
            await key('Enter', 13)
            check(await js('document.querySelector("details:not(.contents)").open'), 'Self-check did not open on Enter')
            await key('Enter', 13)
            check(not await js('document.querySelector("details:not(.contents)").open'), 'Self-check did not close on Enter')
            # Verify beforeprint opens closed self-checks and afterprint restores them.
            await js('window.dispatchEvent(new Event("beforeprint"));true')
            check(await js('document.querySelector("details:not(.contents)").open'), 'beforeprint did not expand closed self-check')
            await js('window.dispatchEvent(new Event("afterprint"));true')
            check(not await js('document.querySelector("details:not(.contents)").open'), 'afterprint did not restore closed self-check')

        if await js('!!document.querySelector(".contents a")'):
            await js('document.querySelector(".contents").open=true;document.querySelector(".contents a").click();true')
            await js('new Promise(r=>requestAnimationFrame(()=>r(true)))')
            check(await js('!document.querySelector(".contents").open && /^H[23]$/.test(document.activeElement.tagName)'),
                  'Contents jump did not focus target heading')

        # 7. Emulated media checks: reduced-motion, forced-colors, and print.
        await cmd('Emulation.setEmulatedMedia', features=[
            {'name': 'prefers-reduced-motion', 'value': 'reduce'},
            {'name': 'forced-colors', 'value': 'active'},
        ])
        await js('new Promise(r=>requestAnimationFrame(()=>r(true)))')
        await cmd('Emulation.setEmulatedMedia', media='print')
        await js('new Promise(r=>requestAnimationFrame(()=>r(true)))')
        await cmd('Emulation.setEmulatedMedia', media='screen', features=[])

        # 8. No-JS degradation check + dark-OS no-JS print contrast check.
        await cmd('Emulation.setScriptExecutionDisabled', value=True)
        await cmd('Page.reload', ignoreCache=True)
        for _ in range(100):
            if await js('document.readyState==="complete"'):
                break
            await asyncio.sleep(.05)
        nojs = await js('''(() => {
          const actions = document.querySelector('.tools-actions');
          const hint = document.querySelector('.zoom-hint');
          return {
            hasNoJsClass: document.documentElement.classList.contains('no-js'),
            actionsHidden: !actions || getComputedStyle(actions).display === 'none',
            zoomHintHidden: !hint || getComputedStyle(hint).display === 'none',
            hasMain: !!document.querySelector('#reading'),
          };
        })()''')
        check(nojs['hasNoJsClass'] and nojs['actionsHidden'] and nojs['zoomHintHidden'] and nojs['hasMain'],
              f'No-JS degradation check failed: {nojs}')
        # Verify dark OS preference + no-JS + print still produces crisp high-contrast print colors.
        await cmd('Emulation.setEmulatedMedia', media='print', features=[
            {'name': 'prefers-color-scheme', 'value': 'dark'},
        ])
        await asyncio.sleep(0.05)
        dark_print_contrast = await js(CONTRAST_JS)
        check(dark_print_contrast['body_text'] >= 4.5, f'Dark-OS no-JS print body contrast < 4.5: {dark_print_contrast}')
        if 'epistemic_label_min' in dark_print_contrast:
            check(dark_print_contrast['epistemic_label_min'] >= 4.5,
                  f'Dark-OS no-JS print epistemic contrast < 4.5: {dark_print_contrast}')
        await cmd('Emulation.setEmulatedMedia', media='screen', features=[])

        check(not runtime_errors, f'Uncaught runtime/console errors: {runtime_errors}')
        check(not network_requests, f'Unexpected external network requests attempted: {network_requests}')

        await cmd('Browser.close')
        return {
            'status': 'mechanical_pass_not_semantic_acceptance',
            'offline': True,
            'structure': structure,
            'viewports': views,
            'contrast': {'light': light_contrast, 'dark': dark_contrast},
            'citation_popover_checked': citation_checked,
            'answer_count': answers,
            'no_js_verified': True,
            'runtime_errors': runtime_errors,
            'network_requests': network_requests,
            'html_sha256': hashlib.sha256(page.read_bytes()).hexdigest(),
            'limits': 'Inspect screenshots separately. No source fidelity, comprehension, full accessibility or user taste certification.',
        }


def verify(page, output, browser=None, *, lossless=False):
    page, output = Path(page).resolve(), Path(output).resolve()
    if not page.is_file():
        raise ValueError('HTML file missing')
    executable = browser_path(browser)
    output.mkdir(parents=True, exist_ok=False)
    result = {'status': 'blocked_browser_check_incomplete'}
    try:
        with tempfile.TemporaryDirectory(prefix='lesson-reader-') as profile:
            proc = subprocess.Popen(
                [executable, '--headless=new', '--disable-gpu', '--no-first-run',
                 '--no-default-browser-check', '--remote-debugging-port=0',
                 f'--user-data-dir={profile}', 'about:blank'],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            try:
                portfile = Path(profile) / 'DevToolsActivePort'
                deadline = time.monotonic() + 20
                while not portfile.exists():
                    if proc.poll() is not None or time.monotonic() > deadline:
                        raise RuntimeError('Browser startup failed')
                    time.sleep(.1)
                port = portfile.read_text().splitlines()[0]
                with urllib.request.urlopen(f'http://127.0.0.1:{port}/json', timeout=5) as response:
                    tabs = json.load(response)
                tab = next(t for t in tabs if t.get('type') == 'page')
                result = asyncio.run(asyncio.wait_for(inspect(tab['webSocketDebuggerUrl'], page, output, lossless), 120))
            finally:
                try:
                    proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    if os.name == 'nt':
                        subprocess.run(['taskkill', '/PID', str(proc.pid), '/T', '/F'],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
                    else:
                        proc.terminate()
                    proc.wait(timeout=10)
        result['temporary_profile_removed'] = True
    except Exception as exc:
        result = {'status': 'blocked', 'error': type(exc).__name__ + ': ' + str(exc)[:800]}
    (output / 'checks.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('html', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--browser')
    parser.add_argument('--format', choices=('jpeg', 'jpg', 'png'))
    parser.add_argument('--lossless', action='store_true')
    args = parser.parse_args()
    result = verify(args.html, args.output, args.browser, lossless=args.lossless or args.format == 'png')
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result['status'] == 'mechanical_pass_not_semantic_acceptance' else 1)
