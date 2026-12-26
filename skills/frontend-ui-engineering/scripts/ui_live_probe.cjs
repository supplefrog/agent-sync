#!/usr/bin/env node
'use strict';
/**
 * Hardware-GPU live UI probe and anti-shortcut gate (no native image deps).
 *
 * Works on local HTML files, live http(s):// URLs, and real unpacked Chrome extensions.
 * Writes native-size JPEG q88 stills and sheets (use --lossless or --format png for PNG),
 * a lossless crop.png, motion.mp4 and telemetry.json with the actual artifact paths.
 * Sheets are composed in Chromium. Only motion.mp4 needs `ffmpeg` on PATH.
 *
 * Usage:
 *   node ui_live_probe.cjs <index.html|http://url> <out-dir> [--strict] [--require-interactive]
 *     [--surface full|popup|sidepanel|workbench] [--extension <unpacked_dir>]
 *     [--width <px>] [--height <px>] [--playwright-dir <dir>] [--format jpeg|png] [--lossless]
 *
 * With --extension, a relative target (popup.html) opens as chrome-extension://<id>/popup.html
 * and an http(s):// target exercises the injected content scripts on that host page.
 * Exit codes: 0 pass (or not --strict), 1 --strict blockers, 2 probe error.
 */
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { createRequire } = require('node:module');
const { execSync, spawn } = require('node:child_process');

const SURFACES = {
  full: { primary: [1440, 960], secondary: [390, 844] },
  popup: { primary: [380, 600], secondary: [320, 600] },
  sidepanel: { primary: [400, 900], secondary: [640, 900] },
  workbench: { primary: [1440, 900], secondary: [820, 900] },
};
const VIDEO_FPS = 30;
const SHEET_TILES = 12;
const INVISIBLE_RATIO = 1.5;
const READABLE_RATIO = 4.5;
const CURSOR_TAG = 'ui-probe-cursor';
const REVIEW_NAMES = ['open', 'hover', 'drag', 'action', 'deep', 'mobile', 'secondary',
  'sheet', 'motion_strip', 'scroll_sheet', 'themes_sheet'];
const OUTPUT_FILES = ['crop.png', 'motion.mp4', 'telemetry.json',
  ...REVIEW_NAMES.flatMap(name => [name + '.jpg', name + '.png'])];

function parseArgs(argv) {
  const pos = [];
  const opts = {
    strict: false, requireInteractive: false, surface: 'full', extension: null,
    width: null, height: null, playwrightDir: null, format: 'jpeg', lossless: false,
  };
  const valued = {
    '--width': 'width', '--height': 'height', '--surface': 'surface',
    '--format': 'format', '--extension': 'extension', '--playwright-dir': 'playwrightDir',
  };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--strict') opts.strict = true;
    else if (a === '--lossless') opts.lossless = true;
    else if (a === '--require-interactive') opts.requireInteractive = true;
    else if (valued[a]) {
      if (argv[i + 1] === undefined || argv[i + 1].startsWith('--')) throw new Error(`${a} needs a value`);
      opts[valued[a]] = argv[++i];
    } else if (a.startsWith('--')) throw new Error(`Unknown option: ${a}`);
    else pos.push(a);
  }
  if (pos.length !== 2) {
    throw new Error('Usage: node ui_live_probe.cjs <index.html|url> <out-dir> [--strict] [--require-interactive] [--surface full|popup|sidepanel|workbench] [--extension <unpacked_dir>]');
  }
  if (!['jpeg', 'jpg', 'png'].includes(opts.format)) throw new Error('--format must be jpeg or png');
  if (!Object.hasOwn(SURFACES, opts.surface)) {
    throw new Error(`--surface must be one of ${Object.keys(SURFACES).join(', ')}`);
  }
  for (const k of ['width', 'height']) {
    if (opts[k] === null) continue;
    if (!/^[1-9]\d*$/.test(opts[k])) throw new Error(`--${k} must be a positive integer`);
    opts[k] = Number(opts[k]);
  }
  return { target: pos[0], outDir: path.resolve(pos[1]), opts };
}

function resolvePlaywright(targetArg, explicitDir) {
  const seen = new Set();
  const load = dir => {
    const key = dir.toLowerCase();
    if (seen.has(key)) return null;
    seen.add(key);
    try { return createRequire(path.join(dir, 'package.json'))('playwright'); } catch {}
    const direct = path.join(dir, 'playwright');
    if (fs.existsSync(direct)) {
      try { return require(direct); } catch {}
    }
    return null;
  };
  // Lazy so the slow `npm root -g` spawn only runs when nothing cheaper resolves.
  function* candidates() {
    if (explicitDir) yield path.resolve(explicitDir);
    if (process.env.PLAYWRIGHT_NODE_MODULES) yield path.resolve(process.env.PLAYWRIGHT_NODE_MODULES);
    const starts = [process.cwd()];
    if (!/^https?:\/\//i.test(targetArg)) starts.push(path.dirname(path.resolve(targetArg)));
    for (const start of starts) {
      let cur = path.resolve(start);
      for (let depth = 0; depth < 8; depth++) {
        yield cur;
        const parent = path.dirname(cur);
        if (parent === cur) break;
        cur = parent;
      }
    }
    const nodeDir = path.dirname(process.execPath);
    yield path.join(nodeDir, 'node_modules');
    yield path.join(nodeDir, '..', 'lib', 'node_modules');
    const projects = path.join(os.homedir(), 'Documents', 'Projects');
    if (fs.existsSync(projects)) {
      for (const d of fs.readdirSync(projects, { withFileTypes: true })) {
        if (d.isDirectory() && fs.existsSync(path.join(projects, d.name, 'node_modules', 'playwright'))) {
          yield path.join(projects, d.name);
        }
      }
    }
    try {
      const root = execSync('npm root -g', { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).trim();
      if (root) yield root;
    } catch {}
  }
  for (const dir of candidates()) {
    const mod = load(dir);
    if (mod) return mod;
  }
  throw new Error(
    'Playwright not found. Install locally (`npm i -D playwright`) or pass `--playwright-dir <dir>` / PLAYWRIGHT_NODE_MODULES.'
  );
}

function resolveTarget(target, extensionDir) {
  if (extensionDir && !fs.existsSync(path.join(extensionDir, 'manifest.json'))) {
    throw new Error(`No manifest.json in extension directory: ${extensionDir}`);
  }
  if (/^https?:\/\//i.test(target)) return { url: () => target, label: target, file: null };
  if (extensionDir) {
    const [, page, suffix] = /^([^?#]*)(.*)$/.exec(target);
    const file = path.resolve(extensionDir, page);
    const rel = path.relative(extensionDir, file).split(path.sep).join('/');
    if (rel.startsWith('..') || path.isAbsolute(rel) || !fs.existsSync(file)) {
      throw new Error(`Extension page not found inside ${extensionDir}: ${target}`);
    }
    return { url: id => `chrome-extension://${id}/${rel}${suffix}`, label: `${path.basename(extensionDir)}/${rel}`, file };
  }
  const file = path.resolve(target);
  if (!fs.existsSync(file)) throw new Error(`Target file not found: ${file}`);
  return { url: () => pathToFileURL(file).href, label: `${path.basename(path.dirname(file))}/${path.basename(file)}`, file };
}

function scanTechniques(src) {
  const pats = {
    webgl2: /getContext\(['"]webgl2['"]|#version\s+300\s+es/i,
    webgpu: /navigator\.gpu|requestAdapter/i,
    canvas2d: /getContext\(['"]2d['"]\)/,
    rAF: /requestAnimationFrame/,
    pointermove: /pointermove|mousemove/,
    drag: /setPointerCapture|pointerdown[\s\S]{0,600}pointermove|draggable/i,
    physics: /\b(velocity|vx|vy|spring|stiffness|damping|verlet|gravity|inertia|momentum)\b/i,
    audio: /AudioContext|OscillatorNode|createGain|createBiquadFilter/,
    svgFilters: /<fe(Turbulence|DisplacementMap|DiffuseLighting|SpecularLighting|GaussianBlur)/,
  };
  return Object.entries(pats).filter(([, p]) => p.test(src)).map(([k]) => k);
}

/** Launches Chrome (or bundled Chromium), with a throwaway profile when an extension is loaded. */
async function openBrowser(chromium, extensionDir, primary) {
  const args = ['--enable-webgl', '--ignore-gpu-blocklist'];
  const withFallback = async launch => {
    try { return await launch({ args, channel: process.env.CHROME_CHANNEL || 'chrome' }); } catch { return launch({ args }); }
  };
  if (!extensionDir) {
    const browser = await withFallback(o => chromium.launch(o));
    return {
      extensionId: null,
      primaryPage: async () => (await browser.newContext({ viewport: primary, deviceScaleFactor: 1, reducedMotion: 'no-preference' })).newPage(),
      secondaryPage: async (viewport, hasTouch) =>
        (await browser.newContext({ viewport, deviceScaleFactor: 1, hasTouch, reducedMotion: 'no-preference' })).newPage(),
      labPage: () => browser.newPage(),
      close: () => browser.close(),
    };
  }

  args.push('--enable-unsafe-extension-debugging');
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'ui-probe-profile-'));
  const removeProfile = () => fs.rmSync(profile, { recursive: true, force: true, maxRetries: 20, retryDelay: 100 });
  // Playwright exits the process itself on Ctrl+C, which skips `finally`.
  const onExit = () => { try { removeProfile(); } catch {} };
  process.once('exit', onExit);
  let ctx;
  const close = async () => {
    try { if (ctx) await ctx.close(); } finally { removeProfile(); process.off('exit', onExit); }
  };
  try {
    ctx = await withFallback(o => chromium.launchPersistentContext(profile, {
      ...o, viewport: primary, deviceScaleFactor: 1, reducedMotion: 'no-preference', ignoreDefaultArgs: ['--disable-extensions'],
    }));
    const cdp = await ctx.browser().newBrowserCDPSession();
    const { id } = await cdp.send('Extensions.loadUnpacked', { path: extensionDir });
    return {
      extensionId: id,
      primaryPage: () => ctx.newPage(),
      secondaryPage: async viewport => {
        const page = await ctx.newPage();
        await page.setViewportSize(viewport);
        return page;
      },
      labPage: () => ctx.newPage(),
      close,
    };
  } catch (err) {
    await close();
    throw err;
  }
}

/** Runs inside every probed document before its own scripts. Must stay self-contained. */
function installPageLib({ cursorTag, keepOpen }) {
  const lib = { shaderErrors: [] };
  Object.defineProperty(window, '__uiProbe', { value: lib });
  if (keepOpen) window.close = () => {}; // popups often close themselves after an action

  const patch = proto => {
    if (!proto || !proto.compileShader) return;
    const { compileShader, linkProgram } = proto;
    proto.compileShader = function (s) {
      compileShader.call(this, s);
      if (!this.getShaderParameter(s, this.COMPILE_STATUS)) lib.shaderErrors.push('SHADER: ' + (this.getShaderInfoLog(s) || 'compile failed'));
    };
    proto.linkProgram = function (p) {
      linkProgram.call(this, p);
      if (!this.getProgramParameter(p, this.LINK_STATUS)) lib.shaderErrors.push('PROGRAM: ' + (this.getProgramInfoLog(p) || 'link failed'));
    };
  };
  if (window.WebGL2RenderingContext) patch(WebGL2RenderingContext.prototype);
  if (window.WebGLRenderingContext) patch(WebGLRenderingContext.prototype);

  function* walk(root) {
    if (!root) return;
    for (const e of root.querySelectorAll('*')) {
      yield e;
      if (e.shadowRoot) yield* walk(e.shadowRoot);
    }
  }
  const visible = e => e.checkVisibility({ opacityProperty: true, visibilityProperty: true, contentVisibilityAuto: true });
  const clips = v => v === 'hidden' || v === 'clip';
  const textNodes = e => [...e.childNodes].filter(n => n.nodeType === 3 && n.data.trim().length > 1);
  const nameOf = e => (e.getAttribute('aria-label') || e.innerText || e.value || e.tagName).trim().replace(/\s+/g, ' ').slice(0, 60);
  const frames = n => new Promise(r => { const f = () => (n-- > 0 ? requestAnimationFrame(f) : r()); f(); });

  lib.installCursor = () => {
    if (document.querySelector(cursorTag)) return;
    const dot = document.createElement(cursorTag);
    const css = {
      position: 'fixed', left: '0', top: '0', width: '18px', height: '18px', margin: '-9px 0 0 -9px', 'box-sizing': 'border-box',
      'border-radius': '50%', background: 'rgba(239,68,68,.75)', border: '2px solid #fff', 'box-shadow': '0 0 0 1px rgba(0,0,0,.6)',
      'pointer-events': 'none', 'z-index': '2147483647', display: 'block', transform: 'translate(-99px,-99px)',
    };
    for (const [k, v] of Object.entries(css)) dot.style.setProperty(k, v, k === 'display' ? '' : 'important');
    document.documentElement.append(dot);
    let down = false;
    const move = e => {
      if (e.type !== 'pointermove') down = e.type === 'pointerdown';
      dot.style.setProperty('transform', `translate(${e.clientX}px,${e.clientY}px) scale(${down ? 0.7 : 1})`, 'important');
    };
    for (const t of ['pointermove', 'pointerdown', 'pointerup']) addEventListener(t, move, { capture: true, passive: true });
  };

  // A constructed sheet works under a strict page CSP. Playwright's injected <style> (its `style` and caret
  // options) is blocked there and logs a console.error that the probe would then blame on the page.
  const still = new CSSStyleSheet();
  // The probe's own drag selects text. That highlight would mask unreadable text and count as an app response.
  still.replaceSync(`${cursorTag}{display:none!important}:root,:root *{caret-color:transparent!important}`
    + '::selection{background:transparent!important;color:currentcolor!important}');
  lib.freezeChrome = on => {
    const others = document.adoptedStyleSheets.filter(s => s !== still);
    document.adoptedStyleSheets = on ? [...others, still] : others;
  };

  // The user-scrollable element that dominates the viewport, so app shells with nested scrollers count.
  const findScroller = () => {
    const root = document.scrollingElement || document.documentElement;
    const htmlFlow = getComputedStyle(document.documentElement).overflowY;
    const bodyFlow = document.body ? getComputedStyle(document.body).overflowY : 'visible';
    let best = null;
    const consider = (el, r) => {
      const range = el.scrollHeight - el.clientHeight;
      const w = Math.min(r.right, innerWidth) - Math.max(r.left, 0);
      const h = Math.min(r.bottom, innerHeight) - Math.max(r.top, 0);
      if (range <= 16 || w <= 0 || h <= 0) return;
      const score = w * h * Math.min(range, innerHeight * 3);
      if (!best || score > best.score) best = { el, score, cx: Math.max(r.left, 0) + w / 2, cy: Math.max(r.top, 0) + h / 2 };
    };
    if (!clips(htmlFlow === 'visible' ? bodyFlow : htmlFlow)) consider(root, { left: 0, top: 0, right: innerWidth, bottom: innerHeight });
    const nested = [...walk(document.body)];
    if (htmlFlow !== 'visible' && document.body && document.body !== root) nested.push(document.body);
    for (const e of nested) {
      if (e.scrollHeight <= e.clientHeight + 16) continue;
      const o = getComputedStyle(e).overflowY;
      if ((o === 'auto' || o === 'scroll') && visible(e)) consider(e, e.getBoundingClientRect());
    }
    return best;
  };
  let scroller = null;
  lib.scroll = () => {
    if (!scroller || !scroller.el.isConnected) scroller = findScroller();
    if (!scroller) return null;
    const { el, cx, cy } = scroller;
    return {
      cx, cy, y: el.scrollTop, max: el.scrollHeight - el.clientHeight, scrollHeight: el.scrollHeight,
      element: el.tagName.toLowerCase() + (el.id ? '#' + el.id : ''),
    };
  };
  lib.refindScroller = () => { scroller = null; return lib.scroll(); };
  lib.scrollTo = async y => {
    if (!lib.scroll()) return;
    scroller.el.scrollTo({ top: y, behavior: 'instant' });
    await frames(2);
  };
  lib.glideTo = (y, ms) => new Promise(done => {
    const from = scroller.el.scrollTop;
    const start = performance.now();
    const f = () => {
      const k = Math.min(1, (performance.now() - start) / ms);
      scroller.el.scrollTo({ top: from + (y - from) * k, behavior: 'instant' });
      if (k < 1) requestAnimationFrame(f); else done();
    };
    f();
  });

  let counting = null;
  lib.countFrames = () => {
    const c = (counting = { n: 0, t: performance.now() });
    const f = () => { if (counting === c) { c.n++; requestAnimationFrame(f); } };
    requestAnimationFrame(f);
  };
  lib.stopFrames = () => {
    const c = counting;
    counting = null;
    return Math.round((c.n * 1000) / Math.max(performance.now() - c.t, 1));
  };

  // On-screen text boxes that a user can actually hit, so covered or screen-reader-only text is ignored.
  lib.textItems = () => {
    const out = [];
    const range = document.createRange();
    for (const e of walk(document.body)) {
      const nodes = textNodes(e);
      if (!nodes.length || !visible(e) || e.closest('[aria-hidden=true],[disabled],[aria-disabled=true]')) continue;
      for (const n of nodes) {
        range.selectNodeContents(n);
        const q = range.getClientRects()[0];
        if (!q || q.width < 8 || q.height < 8 || q.left < 0 || q.top < 0 || q.right > innerWidth || q.bottom > innerHeight) continue;
        const root = e.getRootNode();
        const hit = [0.2, 0.5, 0.8].every(k => {
          const h = root.elementFromPoint(q.left + q.width * k, q.top + q.height / 2);
          return h && (h === e || e.contains(h));
        });
        if (hit) out.push({ text: n.data.trim().replace(/\s+/g, ' ').slice(0, 48), x: q.left, y: q.top, w: q.width, h: q.height });
        if (out.length >= 1500) return out;
      }
    }
    return out;
  };

  lib.styleSignature = () => {
    const out = [];
    for (const e of [document.documentElement, document.body, ...walk(document.body)].slice(0, 500)) {
      const s = getComputedStyle(e);
      out.push(s.color + s.backgroundColor + s.borderTopColor + s.fill);
    }
    return out.join('|');
  };

  // Measures the label's own glyph boxes, not scrollWidth: ripple and shine pseudo-elements also grow scrollWidth.
  const clipsOwnLabel = e => {
    const s = getComputedStyle(e);
    const cx = clips(s.overflowX), cy = clips(s.overflowY);
    if ((!cx && !cy) || s.display === 'inline' || s.textOverflow === 'ellipsis' || s.webkitLineClamp !== 'none') return false;
    if (e.tagName === 'INPUT') return cx && e.scrollWidth > e.clientWidth + 2;
    const b = e.getBoundingClientRect();
    const box = { l: b.left + e.clientLeft, t: b.top + e.clientTop };
    box.r = box.l + e.clientWidth;
    box.b = box.t + e.clientHeight;
    const range = document.createRange();
    for (const holder of [e, ...e.querySelectorAll('*')]) {
      const nodes = textNodes(holder);
      if (!nodes.length || !visible(holder)) continue;
      let skip = false;
      for (let a = holder; !skip; a = a.parentElement) {
        skip = a.getAnimations().some(x => x.playState === 'running') || (a !== e && getComputedStyle(a).overflowX !== 'visible');
        if (a === e) break;
      }
      if (skip) continue;
      for (const n of nodes) {
        range.selectNodeContents(n);
        const rects = [...range.getClientRects()].filter(q => q.width > 1 && q.height > 1);
        if (!rects.length) continue;
        const l = Math.min(...rects.map(q => q.left)), r = Math.max(...rects.map(q => q.right));
        const t = Math.min(...rects.map(q => q.top)), bt = Math.max(...rects.map(q => q.bottom));
        // Fully outside means a parked label (hover swap, image replacement), not a cut one.
        if (r <= box.l + 1 || l >= box.r - 1 || bt <= box.t + 1 || t >= box.b - 1) continue;
        const slack = rects[0].height * 0.3; // glyph boxes are taller than a tight line-height
        if (cx && (l < box.l - 2 || r > box.r + 2)) return true;
        if (cy && (t < box.t - slack || bt > box.b + slack)) return true;
      }
    }
    return false;
  };
  const cutByAncestor = e => {
    const b = e.getBoundingClientRect();
    for (let a = e.parentElement; a && a !== document.body; a = a.parentElement) {
      const s = getComputedStyle(a);
      const r = a.getBoundingClientRect();
      const inside = b.right > r.left && b.left < r.right && b.bottom > r.top && b.top < r.bottom;
      if (inside && clips(s.overflowX) && (b.left < r.left - 2 || b.right > r.right + 2)) return true;
      if (inside && clips(s.overflowY) && (b.top < r.top - 2 || b.bottom > r.bottom + 2)) return true;
    }
    return false;
  };

  lib.audit = () => {
    const root = document.documentElement;
    const text = (document.body && document.body.innerText) || '';
    const stubs = new Set((text.match(/\b(lorem ipsum|insert copy here)\b/gi) || []).map(s => s.toLowerCase()));
    const brokenImages = [], selfClipped = [], ancestorClipped = [];
    const control = 'button,a[href],label,summary,[role=button],[role=link],[role=tab],[role=menuitem],[role=switch],[role=option],'
      + 'input[type=button],input[type=submit],input[type=reset]';
    let canvases = 0;
    for (const e of walk(document.body)) {
      if (e.tagName === 'CANVAS') canvases++;
      if (e.tagName === 'IMG' && e.complete && e.naturalWidth === 0) brokenImages.push(e.getAttribute('src') || '(img)');
      // Authored text, not innerText: `text-transform: uppercase` would turn a "Todo" heading into TODO.
      const caps = textNodes(e).flatMap(n => n.data.match(/\b(TODO|FIXME)\b/g) || []);
      if (caps.length && visible(e)) caps.forEach(s => stubs.add(s));
      if (!e.matches(control) || !visible(e)) continue;
      const b = e.getBoundingClientRect();
      if (b.width < 4 || b.height < 4) continue;
      if (clipsOwnLabel(e)) selfClipped.push(nameOf(e));
      else if (cutByAncestor(e)) ancestorClipped.push(nameOf(e));
    }
    return {
      scrollHeight: root.scrollHeight, clientHeight: root.clientHeight, overflowX: root.scrollWidth - root.clientWidth,
      brokenImages, stubs: [...stubs], selfClipped, ancestorClipped, canvases,
    };
  };
}

/** Records real compositor frames over CDP, keeping the newest frame per output-video slot. */
async function startMotionCapture(page, { width, height }) {
  const cdp = await page.context().newCDPSession(page);
  const frames = [];
  const muted = [];
  cdp.on('Page.screencastFrame', e => {
    cdp.send('Page.screencastFrameAck', { sessionId: e.sessionId }).catch(() => {});
    const frame = { t: e.metadata.timestamp, data: Buffer.from(e.data, 'base64') };
    const last = frames[frames.length - 1];
    if (last && Math.floor(last.t * VIDEO_FPS) === Math.floor(frame.t * VIDEO_FPS)) frames[frames.length - 1] = frame;
    else frames.push(frame);
  });
  await cdp.send('Page.startScreencast', { format: 'jpeg', quality: 85, maxWidth: width, maxHeight: height, everyNthFrame: 1 });
  return {
    // Screenshots hide the cursor dot, so frames from those moments would make it flicker.
    mute: (from, to) => muted.push([from, to]),
    stop: async () => {
      const end = Date.now() / 1000;
      await cdp.send('Page.stopScreencast');
      await cdp.detach();
      const clean = frames.filter(f => !muted.some(([a, b]) => f.t >= a && f.t <= b));
      return { frames: clean.length ? clean : frames, end };
    },
  };
}

/** Index of the newest frame at or before each requested time. */
function framesAt(frames, times) {
  let j = 0;
  return times.map(t => {
    while (j + 1 < frames.length && frames[j + 1].t <= t) j++;
    return j;
  });
}

async function encodeMotion({ frames, end }, { width, height }, file) {
  if (!frames.length) return { frames: 0, error: 'no frames captured' };
  const t0 = frames[0].t;
  const total = Math.max(1, Math.round((Math.max(end, frames[frames.length - 1].t) - t0) * VIDEO_FPS) + 1);
  const picks = framesAt(frames, Array.from({ length: total }, (_, i) => t0 + i / VIDEO_FPS));
  const w = width + (width % 2), h = height + (height % 2);
  const ff = spawn('ffmpeg', [
    '-y', '-v', 'error', '-nostats', '-progress', 'pipe:1', '-f', 'image2pipe', '-c:v', 'mjpeg', '-framerate', String(VIDEO_FPS), '-i', '-',
    '-vf', `scale=${w}:${h}:force_original_aspect_ratio=decrease:out_range=tv,pad=${w}:${h}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p`,
    '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20', '-color_range', 'tv', '-movflags', '+faststart', file,
  ], { windowsHide: true });
  let progress = '', stderr = '', failure = null;
  ff.stdout.on('data', d => { progress += d; });
  ff.stderr.on('data', d => { stderr += d; });
  ff.stdin.on('error', () => {}); // a dead encoder is reported through its exit status
  const closed = new Promise(done => {
    ff.on('error', e => { failure = e.code === 'ENOENT' ? 'ffmpeg not found on PATH' : e.message; done(-1); });
    ff.on('close', done);
  });
  let running = true;
  closed.then(() => { running = false; });
  for (const i of picks) {
    if (!running) break;
    if (!ff.stdin.write(frames[i].data)) await Promise.race([closed, new Promise(r => ff.stdin.once('drain', r))]);
  }
  ff.stdin.end();
  const code = await closed;
  const encoded = Number((progress.match(/frame=\s*(\d+)/g) || ['frame=0']).pop().replace(/\D/g, ''));
  if (code !== 0 || !encoded) {
    fs.rmSync(file, { force: true });
    return { frames: 0, error: failure || stderr.trim().split('\n').pop() || `ffmpeg exited ${code}` };
  }
  return { frames: encoded, fps: VIDEO_FPS, sourceFrames: frames.length, durationMs: Math.round((encoded * 1000) / VIDEO_FPS), width: w, height: h, error: null };
}

/** A blank page that owns all pixel work: diffs, contrast, crops and every labeled sheet. */
async function openLab(page) {
  await page.evaluate(() => {
    const images = new Map();
    const canvas = (w, h) => {
      const c = document.createElement('canvas');
      c.width = w; c.height = h;
      return [c, c.getContext('2d', { willReadFrequently: true })];
    };
    const encode = (c, jpeg = false) => {
      const mime = jpeg ? 'image/jpeg' : 'image/png';
      const url = c.toDataURL(mime, 0.88);
      if (!url.startsWith('data:' + mime + ';base64,')) throw new Error('Canvas encoding failed: ' + c.width + 'x' + c.height);
      return url.split(',')[1];
    };
    const lut = [...Array(256)].map((_, v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
    window.lab = {
      load: async ({ key, b64 }) => {
        const im = new Image();
        im.src = 'data:image/png;base64,' + b64;
        await im.decode();
        images.set(key, im);
      },
      jpeg: key => {
        const im = images.get(key);
        const [c, g] = canvas(im.width, im.height);
        g.drawImage(im, 0, 0);
        return encode(c, true);
      },
      diff: ([a, b]) => {
        const A = images.get(a), B = images.get(b);
        const w = Math.min(A.width, B.width, 720), h = Math.round((w * A.height) / A.width);
        const [d1, d2] = [A, B].map(im => {
          const [, g] = canvas(w, h);
          g.drawImage(im, 0, 0, w, h);
          return g.getImageData(0, 0, w, h).data;
        });
        let changed = 0;
        for (let i = 0; i < d1.length; i += 4) {
          if (Math.abs(d1[i] - d2[i]) + Math.abs(d1[i + 1] - d2[i + 1]) + Math.abs(d1[i + 2] - d2[i + 2]) > 36) changed++;
        }
        return Math.round((changed * A.width * A.height) / (w * h)); // reported at native resolution
      },
      contrast: ({ key, items }) => {
        const im = images.get(key);
        const [, g] = canvas(im.width, im.height);
        g.drawImage(im, 0, 0);
        return items.map(i => {
          const x = Math.ceil(i.x), y = Math.ceil(i.y);
          const d = g.getImageData(x, y, Math.max(1, Math.floor(i.x + i.w) - x), Math.max(1, Math.floor(i.y + i.h) - y)).data;
          let lo = 1, hi = 0;
          for (let k = 0; k < d.length; k += 4) {
            const l = 0.2126 * lut[d[k]] + 0.7152 * lut[d[k + 1]] + 0.0722 * lut[d[k + 2]];
            if (l < lo) lo = l;
            if (l > hi) hi = l;
          }
          return (hi + 0.05) / (lo + 0.05);
        });
      },
      crop: ({ from, to, maxW, maxH }) => {
        const im = images.get(from);
        const w = Math.min(maxW, im.width), h = Math.min(maxH, im.height);
        const [c, g] = canvas(w, h);
        g.drawImage(im, Math.round((im.width - w) / 2), Math.round((im.height - h) * 0.46), w, h, 0, 0, w, h);
        images.set(to, c);
        return encode(c);
      },
      // Keep every tile at source resolution, including the secondary viewport.
      compose: ({ title, detail, badge, rows, rail, jpeg }) => {
        const pad = 12, header = 62, bar = 26;
        const frames = [];
        let gridW = 0, bottom = header + pad;
        for (const row of rows) {
          let x = pad, rowH = 0;
          for (const t of row) {
            const { width: w, height: h } = images.get(t.key);
            frames.push({ t, x, y: bottom, w, h });
            x += w + pad;
            rowH = Math.max(rowH, h);
          }
          gridW = Math.max(gridW, x);
          bottom += rowH + bar + pad;
        }
        if (rail) {
          const { width: w, height: h } = images.get(rail.key);
          frames.push({ t: rail, x: gridW, y: header + pad, w, h });
          gridW += w + pad;
          bottom = Math.max(bottom, header + pad + bar + h + pad);
        }
        const W = Math.max(gridW, 900), H = bottom;
        const [c, g] = canvas(W, H);
        const label = (s, x, y, w, font, color) => {
          g.save();
          g.beginPath(); g.rect(x, y - 20, w, 28); g.clip();
          g.font = font; g.fillStyle = color; g.fillText(s, x, y);
          g.restore();
        };
        g.imageSmoothingQuality = 'high';
        g.fillStyle = '#0f1218'; g.fillRect(0, 0, W, H);
        g.fillStyle = '#151a24'; g.fillRect(0, 0, W, header);
        g.fillStyle = '#273142'; g.fillRect(0, header - 2, W, 2);
        if (badge) {
          g.fillStyle = badge.ok ? '#16a34a' : '#dc2626'; g.fillRect(W - 156, 14, 140, 34);
          label(badge.text, W - 140, 36, 120, '700 15px system-ui, Segoe UI, sans-serif', '#ffffff');
        }
        const headW = W - 32 - (badge ? 156 : 0);
        label(title, 16, 26, headW, '700 17px system-ui, Segoe UI, sans-serif', '#f1f5f9');
        label(detail, 16, 48, headW, '500 13px Consolas, monospace', '#94a3b8');
        for (const { t, x, y, w, h } of frames) {
          g.fillStyle = '#1b2230'; g.fillRect(x, y, w, bar);
          label(t.label, x + 8, y + 17, w - 12, '600 12px Consolas, monospace', '#cbd5e1');
          g.drawImage(images.get(t.key), x, y + bar, w, h);
          g.strokeStyle = '#334155'; g.strokeRect(x + 0.5, y + 0.5, w - 1, h + bar - 1);
        }
        return encode(c, jpeg);
      },
    };
  });
  const call = (fn, arg) => page.evaluate(([f, a]) => window.lab[f](a), [fn, arg]);
  const save = async (fn, arg, file) => fs.writeFileSync(file, Buffer.from(await call(fn, arg), 'base64'));
  return {
    load: (key, buf) => call('load', { key, b64: buf.toString('base64') }),
    diff: (a, b) => call('diff', [a, b]),
    contrast: (key, items) => call('contrast', { key, items }),
    crop: (arg, file) => save('crop', arg, file),
    jpeg: (key, file) => save('jpeg', key, file),
    compose: (arg, file) => save('compose', { ...arg, jpeg: file.endsWith('.jpg') }, file),
  };
}

const chunk = (list, n) => Array.from({ length: Math.ceil(list.length / n) }, (_, i) => list.slice(i * n, i * n + n));
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const lib = (page, fn, ...args) => page.evaluate(([f, a]) => window.__uiProbe[f](...a), [fn, args]);

/** Captures light and dark at the current viewport and measures rendered text contrast in both. */
async function captureThemes(page, lab, shot, where) {
  const invisible = [], lowContrast = [];
  const signatures = [];
  const capture = async key => {
    const items = await lib(page, 'textItems');
    await lab.load(key, await shot(page));
    const ratios = await lab.contrast(key, items);
    return items.map((it, i) => ({ text: it.text, ratio: Number(ratios[i].toFixed(2)) }));
  };
  for (const theme of ['light', 'dark']) {
    const key = `${where}-${theme}`;
    await page.emulateMedia({ colorScheme: theme });
    await page.waitForTimeout(theme === 'dark' ? 250 : 60);
    let found = await capture(key);
    if (found.some(f => f.ratio < INVISIBLE_RATIO)) {
      // Text caught mid-transition is not invisible: only what stays unreadable counts.
      await page.waitForTimeout(600);
      const before = new Set(found.filter(f => f.ratio < INVISIBLE_RATIO).map(f => f.text));
      found = await capture(key);
      invisible.push(...found.filter(f => f.ratio < INVISIBLE_RATIO && before.has(f.text)).map(f => ({ theme, viewport: where, ...f })));
    }
    lowContrast.push(...found.filter(f => f.ratio < READABLE_RATIO).map(f => ({ theme, viewport: where, ...f })));
    signatures.push(await lib(page, 'styleSignature'));
  }
  return { invisible, lowContrast, stylesDiffer: signatures[0] !== signatures[1] };
}

/** Wheel-scrolls to one end like a user, falling back to scrollTop when something swallows the wheel. */
async function wheelTo(page, direction, msPerPx, minMs, maxMs) {
  const from = await lib(page, 'scroll');
  const goal = direction > 0 ? from.max : 0;
  const distance = Math.abs(goal - from.y);
  const ms = clamp(distance * msPerPx, minMs, maxMs);
  const start = Date.now();
  await page.mouse.move(from.cx, from.cy, { steps: 4 });
  for (let sent = 0; sent < distance;) {
    const due = Math.min(distance, Math.ceil((distance * (Date.now() - start + 16)) / ms));
    if (due > sent) await page.mouse.wheel(0, direction * (due - sent));
    sent = due;
    await page.waitForTimeout(16);
  }
  let last = -1, stable = 0;
  for (let i = 0; i < 14 && stable < 3; i++) {
    const { y } = await lib(page, 'scroll');
    if (Math.abs(y - goal) <= 4) return 'wheel';
    stable = y === last ? stable + 1 : 0;
    last = y;
    await page.waitForTimeout(50);
  }
  await lib(page, 'glideTo', goal, 500);
  return 'scrollTop';
}

async function settle(page, url, ms) {
  await page.goto(url, { waitUntil: 'load', timeout: 20000 });
  await page.evaluate(() => document.fonts.ready.then(() => {}));
  await page.waitForTimeout(ms);
}

async function main() {
  const startedAt = Date.now();
  const { target, outDir, opts } = parseArgs(process.argv.slice(2));
  const surface = SURFACES[opts.surface];
  const primary = { width: opts.width || surface.primary[0], height: opts.height || surface.primary[1] };
  const secondary = { width: surface.secondary[0], height: surface.secondary[1] };
  const secondaryName = opts.surface === 'full' ? 'mobile' : 'secondary';
  const extensionDir = opts.extension && path.resolve(opts.extension);
  const { url: urlFor, label, file: sourceFile } = resolveTarget(target, extensionDir);
  const { chromium } = resolvePlaywright(target, opts.playwrightDir);

  fs.mkdirSync(outDir, { recursive: true });
  const out = name => path.join(outDir, name);
  const lossless = opts.lossless || opts.format === 'png';
  const review = (name, png = lossless) => out(name + (png ? '.png' : '.jpg'));
  for (const f of OUTPUT_FILES) fs.rmSync(out(f), { force: true }); // never leave stale evidence behind

  const errors = [], consoleErrs = [], blockers = [];
  const browser = await openBrowser(chromium, extensionDir, primary);
  try {
    const url = urlFor(browser.extensionId);
    const lab = await openLab(await browser.labPage());
    const prepare = async page => {
      page.setDefaultTimeout(6000);
      await page.addInitScript(installPageLib, { cursorTag: CURSOR_TAG, keepOpen: Boolean(extensionDir) });
    };
    let motion = null;
    const shot = async page => {
      const from = Date.now() / 1000;
      await lib(page, 'freezeChrome', true);
      // Analyze and crop original pixels. Encode review copies only after timing-sensitive work.
      const buf = await page.screenshot({ caret: 'initial', type: 'png' });
      await lib(page, 'freezeChrome', false);
      if (motion) motion.mute(from, Date.now() / 1000);
      return buf;
    };

    const page = await browser.primaryPage();
    await prepare(page);
    page.on('pageerror', e => errors.push(e.message));
    page.on('console', msg => { if (msg.type() === 'error') consoleErrs.push(msg.text()); });
    await settle(page, url, 450);
    const domHtml = sourceFile ? fs.readFileSync(sourceFile, 'utf8') : await page.content();
    const shots = { open: await shot(page) };

    // Live FPS and ambient motion, measured before anything records.
    const fps = await page.evaluate(() => new Promise(resolve => {
      let frames = 0;
      const start = performance.now();
      const step = now => {
        frames++;
        if (now - start >= 650) resolve(Math.round((frames * 1000) / Math.max(now - start, 1)));
        else requestAnimationFrame(step);
      };
      requestAnimationFrame(step);
    }));
    shots.later = await shot(page);

    await lib(page, 'installCursor');
    motion = await startMotionCapture(page, primary);

    // Pointer hover sweep across hero/workspace
    for (const [fx, fy] of [[0.20, 0.34], [0.40, 0.46], [0.62, 0.48], [0.76, 0.38]]) {
      await page.mouse.move(Math.round(primary.width * fx), Math.round(primary.height * fy), { steps: 6 });
      await page.waitForTimeout(75);
    }
    await page.waitForTimeout(200);
    shots.hover = await shot(page);

    // Direct manipulation drag across primary interactive stage/canvas
    const drag = await page.evaluate(() => {
      for (const el of document.querySelectorAll('[data-draggable], [draggable="true"], canvas, svg, main')) {
        const r = el.getBoundingClientRect();
        if (r.width >= 240 && r.height >= 180 && r.top < window.innerHeight * 0.85) {
          return {
            x: Math.round(r.left + r.width * 0.45),
            y: Math.round(r.top + r.height * 0.48),
            dx: Math.round(Math.min(220, r.width * 0.22)),
            dy: Math.round(Math.min(120, r.height * 0.14)),
          };
        }
      }
      const reach = Math.round(Math.min(180, window.innerWidth * 0.3));
      return { x: Math.round(window.innerWidth * 0.5), y: Math.round(window.innerHeight * 0.5), dx: reach, dy: -70 };
    });
    const dragStart = Date.now() / 1000;
    await page.mouse.move(drag.x, drag.y);
    await page.mouse.down();
    await page.mouse.move(drag.x + drag.dx, drag.y + drag.dy, { steps: 14 });
    await page.waitForTimeout(120);
    shots.drag = await shot(page);
    await page.mouse.up();
    await page.waitForTimeout(240);

    // Primary interactive action click
    const actionStart = Date.now() / 1000;
    let actionClicked = null;
    for (const sel of ['[data-try]:visible', '[data-action]:visible', 'main button:visible', 'button:visible']) {
      const loc = page.locator(sel).first();
      if (await loc.count()) {
        actionClicked = (await loc.innerText().catch(() => '')).trim().slice(0, 60) || sel;
        await loc.click({ timeout: 3000 }).catch(() => {});
        break;
      }
    }
    await page.waitForTimeout(500);
    const actionEnd = Date.now() / 1000;
    await page.waitForLoadState('load', { timeout: 5000 }).catch(() => {});
    shots.action = await shot(page);

    // Full wheel scroll down and back up on whichever element really scrolls.
    const scroller = await lib(page, 'refindScroller');
    const isLong = Boolean(scroller) && scroller.max > 160;
    let scrollFps = null, scrollDriver = null;
    if (scroller) {
      await lib(page, 'countFrames');
      scrollDriver = await wheelTo(page, 1, 0.4, 700, 2400);
      scrollFps = await lib(page, 'stopFrames');
      await wheelTo(page, -1, 0.2, 400, 1000);
    }
    if (!isLong) {
      const btns = page.locator('button:visible');
      const cnt = await btns.count();
      if (cnt > 1) await btns.nth(Math.min(2, cnt - 1)).click({ timeout: 2000 }).catch(() => {});
      await page.waitForTimeout(400);
      shots.deep = await shot(page);
    }
    const recording = await motion.stop();
    motion = null;

    // Timing-sensitive capture is done, so encode, primary stills and the secondary viewport run together.
    const stops = [];
    const primaryStills = async () => {
      if (isLong) {
        await lib(page, 'scrollTo', Math.min(760, scroller.max));
        await page.waitForTimeout(250);
        shots.deep = await shot(page);
      }
      if (scroller && scroller.scrollHeight > primary.height * 1.5) {
        const { max } = await lib(page, 'scroll'); // lazy content may have grown it
        for (let i = 0; i < SHEET_TILES; i++) {
          const y = Math.round((max * i) / (SHEET_TILES - 1));
          await lib(page, 'scrollTo', y);
          await page.waitForTimeout(60);
          await lab.load(`stop${i}`, await shot(page));
          stops.push({ key: `stop${i}`, label: `${Math.round((100 * i) / (SHEET_TILES - 1))}%  y=${y}` });
        }
      }
      if (scroller) await lib(page, 'scrollTo', 0);
      const audit = await lib(page, 'audit');
      return { audit, themes: await captureThemes(page, lab, shot, 'primary') };
    };
    const secondaryStills = async () => {
      const spage = await browser.secondaryPage(secondary, opts.surface === 'full');
      await prepare(spage);
      spage.on('pageerror', e => errors.push(`${secondaryName}: ${e.message}`));
      await settle(spage, url, 400);
      shots.secondary = await shot(spage);
      const audit = await lib(spage, 'audit');
      return { audit, themes: await captureThemes(spage, lab, shot, 'secondary') };
    };
    const [video, first, second] = await Promise.all([encodeMotion(recording, primary, out('motion.mp4')), primaryStills(), secondaryStills()]);
    const shaderErrors = await page.evaluate(() => window.__uiProbe.shaderErrors);

    const stripTimes = Array.from({ length: SHEET_TILES }, (_, i) => dragStart + ((actionEnd - dragStart) * i) / (SHEET_TILES - 1));
    const stripFrames = recording.frames.length ? framesAt(recording.frames, stripTimes) : [];
    await Promise.all([
      ...Object.entries(shots).map(([k, buf]) => lab.load(k, buf)),
      ...[...new Set(stripFrames)].map(i => lab.load(`frame${i}`, recording.frames[i].data)),
    ]);
    const stills = {};
    for (const [key, buf] of Object.entries(shots)) {
      if (key === 'later') continue;
      const name = key === 'secondary' ? secondaryName : key;
      // PNG IHDR color types 4 and 6 carry alpha; tRNS carries keyed transparency.
      const png = lossless || [4, 6].includes(buf[25]) || buf.includes('tRNS');
      const file = stills[name] = review(name, png);
      if (png) fs.writeFileSync(file, buf);
      else await lab.jpeg(key, file);
    }
    const deltas = {
      ambientDelta: await lab.diff('open', 'later'),
      hoverDelta: await lab.diff('later', 'hover'),
      dragDelta: await lab.diff('hover', 'drag'),
      actionDelta: await lab.diff('open', 'action'),
    };
    // Computed colors catch CSS themes; the pixel test catches canvas or image themes beyond ambient motion.
    const themeDelta = await lab.diff('primary-light', 'primary-dark');
    const themeResponsive = first.themes.stylesDiffer || second.themes.stylesDiffer
      || themeDelta > deltas.ambientDelta * 3 + primary.width * primary.height * 0.02;

    const invisible = [...first.themes.invisible, ...second.themes.invisible];
    const selfClipped = [...new Set([...first.audit.selfClipped, ...second.audit.selfClipped])];
    const { brokenImages, stubs } = first.audit;
    const overflow = [first.audit.overflowX, second.audit.overflowX];
    if (errors.length) blockers.push(`pageerror: ${errors.join('; ')}`);
    if (consoleErrs.length) blockers.push(`console.error: ${consoleErrs.join('; ')}`);
    if (shaderErrors.length) blockers.push(`webgl shader error: ${shaderErrors.join('; ')}`);
    if (overflow[0] > 0) blockers.push(`${opts.surface === 'full' ? 'desktop' : `primary ${primary.width}px`} horizontal overflow: ${overflow[0]}px`);
    const secondaryOverflow = overflow[1] > 0 ? `${secondaryName} ${secondary.width}px horizontal overflow: ${overflow[1]}px` : null;
    // Chrome sizes a real extension popup to its authored body width, so it is never squeezed to the secondary width.
    const secondaryOverflowAdvisory = opts.surface === 'popup';
    if (secondaryOverflow && !secondaryOverflowAdvisory) blockers.push(secondaryOverflow);
    if (brokenImages.length) blockers.push(`broken images (${brokenImages.length}): ${brokenImages.slice(0, 3).join(', ')}`);
    if (stubs.length) blockers.push(`placeholder/stub text visible: ${stubs.join(', ')}`);
    if (invisible.length) {
      const list = invisible.slice(0, 3).map(i => `"${i.text}" ${i.ratio}:1 (${i.theme}, ${i.viewport})`).join(', ');
      blockers.push(`invisible text (${invisible.length}): ${list}`);
    }
    if (selfClipped.length) blockers.push(`self-clipped control label (${selfClipped.length}): ${selfClipped.slice(0, 3).join(', ')}`);
    if (!video.frames) blockers.push(`motion evidence missing: ${video.error}`);
    if (opts.requireInteractive) {
      if (deltas.hoverDelta + deltas.dragDelta + deltas.actionDelta === 0) blockers.push('dead interaction: hoverDelta + dragDelta + actionDelta == 0');
      if (first.audit.canvases > 0 && fps < 20) blockers.push(`low GPU frame rate: ${fps} fps (< 20)`);
    }

    const techniques = scanTechniques(domHtml);
    const vp = v => `${v.width}x${v.height}`;
    const landscape = primary.width > primary.height;
    const perRow = landscape ? 4 : 6;
    const states = [
      { key: 'open', label: `1. OPEN ${vp(primary)}` },
      { key: 'hover', label: `2. HOVER SWEEP (d=${deltas.hoverDelta})` },
      { key: 'drag', label: `3. DIRECT DRAG (d=${deltas.dragDelta})` },
      { key: 'action', label: `4. PRIMARY ACTION (d=${deltas.actionDelta})` },
      { key: 'deep', label: '5. DEEP STATE' },
      { key: 'crop', label: '6. CENTER CROP (1:1 in crop.png)' },
    ];
    const secondaryTile = { key: 'secondary', label: `7. ${secondaryName.toUpperCase()} ${vp(secondary)} (ov=${overflow[1]}px)` };
    await lab.crop({ from: 'open', to: 'crop', maxW: 720, maxH: 480 }, out('crop.png'));
    const sheets = [
      lab.compose({
        title: `UI LIVE GPU PROBE: ${label}`,
        detail: `FPS=${fps} | ambient=${deltas.ambientDelta} hover=${deltas.hoverDelta} drag=${deltas.dragDelta} action=${deltas.actionDelta} | overflow=${overflow.join('/')}px | errs=${errors.length + consoleErrs.length + shaderErrors.length} | tech=[${techniques.join(',')}]`,
        badge: { ok: !blockers.length, text: blockers.length ? `FAIL (${blockers.length})` : 'PROBE PASS' },
        ...(landscape ? { rows: chunk(states, 3), rail: secondaryTile } : { rows: chunk([...states, secondaryTile], 4) }),
      }, review('sheet')),
      lab.compose({
        title: `THEMES: ${label}`,
        detail: `themeResponsive=${themeResponsive} | invisible text=${invisible.length}`,
        rows: [[['primary', primary], ['secondary', secondary]].flatMap(([name, v]) => ['light', 'dark'].map(t => (
          { key: `${name}-${t}`, label: `${t.toUpperCase()} ${vp(v)}` })))],
      }, review('themes_sheet')),
    ];
    if (stripFrames.length) {
      sheets.push(lab.compose({
        title: `MOTION STRIP: ${label}`,
        detail: `drag, then action "${actionClicked || 'none'}"`,
        rows: chunk(stripFrames.map((f, i) => (
          { key: `frame${f}`, label: `${stripTimes[i] < actionStart ? 'DRAG' : 'ACTION'} +${Math.round((stripTimes[i] - dragStart) * 1000)}ms` })), perRow),
      }, review('motion_strip')));
    }
    if (stops.length) {
      sheets.push(lab.compose({
        title: `SCROLL: ${label}`,
        detail: `${scroller.element} ${scroller.scrollHeight}px | driver=${scrollDriver} | scrollFps=${scrollFps}`,
        rows: chunk(stops, perRow),
      }, review('scroll_sheet')));
    }
    await Promise.all(sheets);

    const outputs = {
      sheet: review('sheet'),
      crop: out('crop.png'),
      ...stills,
      themesSheet: review('themes_sheet'),
      ...(stripFrames.length && { motionStrip: review('motion_strip') }),
      ...(stops.length && { scrollSheet: review('scroll_sheet') }),
      ...(video.frames && { motion: out('motion.mp4') }),
      telemetry: out('telemetry.json'),
    };
    const lowContrast = [...first.themes.lowContrast, ...second.themes.lowContrast];
    const telemetry = {
      schema: 'ui-live-probe/v2',
      target: url,
      surface: opts.surface,
      primaryViewport: vp(primary),
      secondaryViewport: vp(secondary),
      passed: blockers.length === 0,
      blockingCount: blockers.length,
      blockers,
      bytes: Buffer.byteLength(domHtml, 'utf8'),
      techniques,
      fps,
      ...deltas,
      actionClicked,
      desktopOverflowX: overflow[0],
      mobileOverflowX: overflow[1],
      secondaryOverflowX: overflow[1],
      scrollHeight: first.audit.scrollHeight,
      scroller: scroller && { element: scroller.element, scrollHeight: scroller.scrollHeight, driver: scrollDriver, stops: stops.length },
      brokenImages,
      stubs,
      invisibleText: invisible,
      selfClipped,
      motion: video,
      errors,
      consoleErrs,
      shaderErrors,
      advisory: {
        secondaryOverflow: secondaryOverflowAdvisory ? secondaryOverflow : null,
        lowContrastCount: lowContrast.length,
        lowContrast: lowContrast.sort((a, b) => a.ratio - b.ratio).slice(0, 20),
        ancestorClipped: [...new Set([...first.audit.ancestorClipped, ...second.audit.ancestorClipped])].slice(0, 20),
        scrollFps,
        themeResponsive,
        captureDurationMs: Date.now() - startedAt,
      },
      outputs,
    };
    fs.writeFileSync(out('telemetry.json'), JSON.stringify(telemetry, null, 2) + '\n');
    console.log(JSON.stringify(telemetry, null, 2));
    if (opts.strict && !telemetry.passed) process.exitCode = 1;
  } finally {
    await browser.close();
  }
}

main().catch(err => {
  console.error('UI_LIVE_PROBE_ERROR:', err.message || err);
  process.exit(2);
});
