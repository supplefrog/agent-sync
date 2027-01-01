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
 *     [--flow <flow.json>]
 *
 * --surface full also writes whole-visit sheets (entry, inside, values, ending), scrolls and operates the page at
 * 390px, checks every CSS width breakpoint and 320px at 150% font size, and looks for fixed bars that hide content.
 *
 * --require-interactive compares each input with the page at rest, so ambient animation, clocks and bookkeeping
 * attributes never count as a response. When the page has click controls, at least one of the first few must respond
 * to a click. A page whose only controls are stages (canvas, svg, sliders) may prove itself by a drag instead.
 *
 * --flow runs a JSON array of steps (or { "mobile": bool, "steps": [...] }) on a fresh load of the page, and again at
 * 390px when `mobile` is true (the default on --surface full). See FLOW_STEPS for the actions and their fields.
 * Dialogs are dismissed. `"acceptDialog": true` accepts one dialog, and only while that action runs. An uncaught error
 * cancels the action in flight and ends the journey, as does a failed step. The first `assertCarry` selector is the
 * source of truth for the others.
 *
 * With --extension, a relative target (popup.html) opens as chrome-extension://<id>/popup.html
 * and an http(s):// target exercises the injected content scripts on that host page.
 * Exit codes: 0 pass (or not --strict), 1 --strict blockers, 2 probe error.
 */
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const Module = require('node:module');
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
  'sheet', 'motion_strip', 'scroll_sheet', 'themes_sheet', 'entry', 'inside', 'values', 'ending'];
const OUTPUT_FILES = ['crop.png', 'motion.mp4', 'telemetry.json',
  ...REVIEW_NAMES.flatMap(name => [name + '.jpg', name + '.png'])];
const NARROW = { width: 320, height: 568 };
const MAX_BREAKPOINT_WIDTH = 1440;
const FONT_SCALE = 1.5;
const SEVERE_REFLOW_PX = 32;
const MAX_CONTROLS = 4;
const REST_GAPS_MS = [200, 200];
const IDLE_GAPS_MS = [200, 200, 700, 900]; // the first look is longer, so a clock that ticks every second or two is seen at rest
const MAX_STRIP_TILES = 60;
const RESPONSE_FLOOR = 0.00002; // share of the viewport, about 28px at 1440x960

/** Required and optional fields of every --flow action. */
const FLOW_STEPS = {
  click: { need: ['selector'], may: ['acceptDialog'] },
  fill: { need: ['selector', 'value'], may: ['acceptDialog'] },
  select: { need: ['selector', 'value'], may: ['acceptDialog'] },
  press: { need: ['key'], may: ['selector', 'acceptDialog'] },
  wait: { need: ['ms'] },
  reload: { may: ['acceptDialog'] },
  assertText: { need: ['selector'], oneOf: ['contains', 'equals'] },
  assertCarry: { need: ['selectors'] }, // the first selector is the source, every other one must show its full value
  assertChanged: { may: ['selector'] }, // the whole body when omitted
  denyClipboard: {},
};
const FLOW_CHANGES = ['click', 'fill', 'select', 'press', 'reload'];

function parseArgs(argv) {
  const pos = [];
  const opts = {
    strict: false, requireInteractive: false, surface: 'full', extension: null,
    width: null, height: null, playwrightDir: null, format: 'jpeg', lossless: false, flow: null,
  };
  const valued = {
    '--width': 'width', '--height': 'height', '--surface': 'surface',
    '--format': 'format', '--extension': 'extension', '--playwright-dir': 'playwrightDir',
    '--flow': 'flow',
  };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--strict') opts.strict = true;
    else if (a === '--lossless') opts.lossless = true;
    else if (a === '--require-interactive') opts.requireInteractive = true;
    else if (valued[a]) {
      if (!argv[i + 1]?.trim() || argv[i + 1].startsWith('-')) throw new Error(`${a} needs a value`);
      opts[valued[a]] = argv[++i];
    } else if (a.startsWith('--')) throw new Error(`Unknown option: ${a}`);
    else pos.push(a);
  }
  if (pos.length !== 2) {
    throw new Error('Usage: node ui_live_probe.cjs <index.html|url> <out-dir> [--strict] [--require-interactive] [--surface full|popup|sidepanel|workbench] [--extension <unpacked_dir>] [--flow <flow.json>]');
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

/** Reads and fully validates a journey before any browser starts, so a typo never passes as a skipped step. */
function loadFlow(file, surface) {
  const fail = why => { throw new Error(`Invalid --flow: ${why}`); };
  let doc;
  try { doc = JSON.parse(fs.readFileSync(path.resolve(file), 'utf8').replace(/^\uFEFF/, '')); } catch (e) { fail(e.message); }
  const steps = Array.isArray(doc) ? doc : doc && doc.steps;
  if (!Array.isArray(steps) || !steps.length) fail('expected a non-empty array of steps');
  if (!Array.isArray(doc) && doc.mobile !== undefined && typeof doc.mobile !== 'boolean') fail('"mobile" must be true or false');
  let changes = 0;
  steps.forEach((step, i) => {
    const at = `step ${i + 1}`;
    if (!step || !Object.hasOwn(FLOW_STEPS, step.action)) fail(`${at} has unknown action ${JSON.stringify(step && step.action)}`);
    const { need = [], may = [], oneOf = [] } = FLOW_STEPS[step.action];
    for (const k of need) if (step[k] === undefined) fail(`${at} (${step.action}) needs "${k}"`);
    if (oneOf.length && oneOf.filter(k => step[k] !== undefined).length !== 1) fail(`${at} (${step.action}) needs exactly one of ${oneOf.join(', ')}`);
    for (const [k, v] of Object.entries(step)) {
      if (k === 'action' || k === 'note') continue;
      if (![...need, ...may, ...oneOf].includes(k)) fail(`${at} (${step.action}) has unknown field "${k}"`);
      const ok = k === 'acceptDialog' ? typeof v === 'boolean' : k === 'ms' ? Number.isFinite(v) && v >= 0 && v <= 10000
        : k === 'selectors' ? Array.isArray(v) && v.length >= 2 && v.every(s => typeof s === 'string' && s.trim())
          : typeof v === 'string' && (k === 'value' || k === 'equals' || v.trim());
      if (!ok) fail(`${at} (${step.action}) has an invalid "${k}"`);
    }
    if (FLOW_CHANGES.includes(step.action)) changes++;
    if (step.action === 'assertChanged' && !changes) fail(`${at} (assertChanged) has no earlier step that could change anything`);
  });
  return { steps, mobile: Array.isArray(doc) || doc.mobile === undefined ? surface === 'full' : doc.mobile };
}

/** Loads Playwright from `explicitDir`, the environment, the ancestors of `roots` and this script, or a global install.
 * Loading runs code, so `roots` must never hold the folder of an untrusted input file. `allowSiblingProjects` also
 * trusts every project under ~/Documents/Projects, so it stays off unless the caller already runs project code.
 * Only absolute package folders are loaded: a bare `require('playwright')` would also search NODE_PATH. */
function resolvePlaywright(roots, explicitDir, { allowSiblingProjects = false } = {}) {
  // Playwright itself asks for optional packages by bare name, and a relative NODE_PATH would take those from the working directory.
  delete process.env.NODE_PATH;
  Module._initPaths();
  const named = explicitDir && path.resolve(explicitDir);
  const seen = new Set();
  const load = dir => {
    const key = dir.toLowerCase();
    if (seen.has(key)) return null;
    seen.add(key);
    const packages = [path.join(dir, 'node_modules', 'playwright')];
    if (dir === named || path.basename(dir).toLowerCase() === 'node_modules') packages.push(path.join(dir, 'playwright'));
    for (const pkg of packages) {
      if (!fs.existsSync(path.join(pkg, 'package.json'))) continue;
      try { return require(pkg + '/'); } catch {}
    }
    return null;
  };
  // Lazy so the slow `npm root -g` spawn only runs when nothing cheaper resolves.
  function* candidates() {
    if (named) yield named;
    if (process.env.PLAYWRIGHT_NODE_MODULES) yield path.resolve(process.env.PLAYWRIGHT_NODE_MODULES);
    for (const start of [...roots, __dirname]) {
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
    if (allowSiblingProjects && fs.existsSync(projects)) {
      for (const d of fs.readdirSync(projects, { withFileTypes: true })) {
        if (d.isDirectory() && d.name.toLowerCase() !== 'node_modules') yield path.join(projects, d.name);
      }
    }
    try {
      const root = execSync('npm root -g', { cwd: __dirname, encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).trim();
      if (root) yield root;
    } catch {}
  }
  for (const dir of candidates()) {
    const mod = load(dir);
    if (mod) return mod;
  }
  throw new Error(
    'Playwright not found in a trusted place. Pass `--playwright-dir <project that has it>`, set PLAYWRIGHT_NODE_MODULES, or run `npm i -g playwright`.'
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
function installPageLib({ cursorTag, keepOpen, haltOnError }) {
  const lib = { shaderErrors: [] };
  let fatal = null;
  /** The uncaught error that ended this document, unless the page handled it with preventDefault. */
  lib.failure = () => (fatal && !fatal.event.defaultPrevented ? fatal.message : null);
  if (haltOnError) {
    // The probe hears about an error a moment later. Until then the page itself must refuse any action already on its way.
    const fail = (event, message) => { if (event.isTrusted && !lib.failure()) fatal = { event, message }; };
    addEventListener('error', e => { if (e instanceof ErrorEvent && !/^ResizeObserver loop/.test(e.message)) fail(e, e.message); });
    addEventListener('unhandledrejection', e => fail(e, String((e.reason && e.reason.message) || e.reason)));
    const refuse = e => { if (lib.failure()) { e.preventDefault(); e.stopImmediatePropagation(); } };
    for (const t of ['pointerdown', 'pointerup', 'mousedown', 'mouseup', 'click', 'dblclick', 'auxclick', 'touchstart', 'touchend',
      'keydown', 'keypress', 'keyup', 'beforeinput', 'input', 'change', 'submit']) addEventListener(t, refuse, { capture: true, passive: false });
  }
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
  /** Like `visible`, but for elements without a box of their own: display:contents, options and sound. */
  const shown = e => visible(e) || e.localName === 'audio'
    || (e.matches('option,optgroup') ? Boolean(e.closest('select')) && visible(e.closest('select'))
      : getComputedStyle(e).display === 'contents' && (!e.parentElement || shown(e.parentElement)));
  const clips = v => v === 'hidden' || v === 'clip';
  const textNodes = e => [...e.childNodes].filter(n => n.nodeType === 3 && n.data.trim().length > 1);
  const nameOf = e => (e.getAttribute('aria-label') || e.innerText || e.value || e.tagName).trim().replace(/\s+/g, ' ').slice(0, 60);
  const frames = n => new Promise(r => { const f = () => (n-- > 0 ? requestAnimationFrame(f) : r()); f(); });
  lib.frames = frames;
  const describe = e => e.localName + (e.id ? '#' + e.id : '');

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

  const rootScrolls = () => {
    const flow = getComputedStyle(document.documentElement).overflowY;
    return !clips(flow === 'visible' && document.body ? getComputedStyle(document.body).overflowY : flow);
  };
  // The user-scrollable element that dominates the viewport, so app shells with nested scrollers count.
  const findScroller = () => {
    const root = document.scrollingElement || document.documentElement;
    const htmlFlow = getComputedStyle(document.documentElement).overflowY;
    let best = null;
    const consider = (el, r) => {
      const range = el.scrollHeight - el.clientHeight;
      const w = Math.min(r.right, innerWidth) - Math.max(r.left, 0);
      const h = Math.min(r.bottom, innerHeight) - Math.max(r.top, 0);
      if (range <= 16 || w <= 0 || h <= 0) return;
      const score = w * h * Math.min(range, innerHeight * 3);
      if (!best || score > best.score) best = { el, score, cx: Math.max(r.left, 0) + w / 2, cy: Math.max(r.top, 0) + h / 2 };
    };
    if (rootScrolls()) consider(root, { left: 0, top: 0, right: innerWidth, bottom: innerHeight });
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
      cx, cy, y: el.scrollTop, max: el.scrollHeight - el.clientHeight, scrollHeight: el.scrollHeight, view: el.clientHeight,
      isRoot: el === document.scrollingElement, element: describe(el),
    };
  };
  lib.refindScroller = () => { scroller = null; return lib.scroll(); };
  lib.scrollTo = async y => {
    if (!lib.scroll()) return;
    scroller.el.scrollTo({ top: y, behavior: 'instant' });
    await frames(2);
  };
  /** As far down as a reader can get. A range too small to count as a scroller still uncovers a last line. */
  lib.scrollToEnd = async () => {
    const at = lib.scroll();
    const el = at ? scroller.el : rootScrolls() ? document.scrollingElement : null;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: 'instant' });
    await frames(2);
    return el ? Math.round(el.scrollTop) : 0;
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

  // Cause and effect, part one: whose turn is it? Work that timers and frame loops had already scheduled before an input
  // is the page's own life. Handlers of the input, and whatever those handlers schedule, belong to the input.
  lib.id = Math.random();
  const SLOW_MS = 250, PROMPT_MS = 150;
  const later = window.setTimeout.bind(window), micro = window.queueMicrotask.bind(window);
  let mode = 'off', epoch = 0, turn = null, lastInput = -Infinity, lastTick = -Infinity;
  const endTurn = (mine, hops) => micro(() => { if (hops) endTurn(mine, hops - 1); else if (turn === mine) turn = null; }); // outlives `await`
  const owned = (fn, delay) => {
    if (typeof fn !== 'function') return fn;
    const born = turn ? turn.born : epoch;
    return function (...args) {
      const mine = turn = { born, slow: delay >= SLOW_MS };
      if (mine.slow && born < epoch) lastTick = performance.now();
      try { return fn.apply(this, args); } finally { endTurn(mine, 12); }
    };
  };
  for (const name of ['setTimeout', 'setInterval']) {
    const native = window[name];
    window[name] = function (fn, delay, ...args) { return native.call(window, owned(fn, Number(delay) || 0), delay, ...args); };
  }
  const nativeFrame = window.requestAnimationFrame;
  window.requestAnimationFrame = fn => nativeFrame.call(window, owned(fn, 0));
  const onInput = e => {
    if (mode !== 'input' || !(e.isTrusted || e.type === 'input' || e.type === 'change')) return;
    const mine = turn = { born: epoch, direct: true };
    lastInput = performance.now();
    later(() => { if (turn === mine) turn = null; }, 0);
  };
  for (const t of ['pointerdown', 'pointermove', 'pointerup', 'mousedown', 'mousemove', 'mouseup', 'click', 'touchstart', 'touchmove', 'touchend',
    'dragstart', 'keydown', 'keyup', 'input', 'change']) addEventListener(t, onInput, { capture: true, passive: true });
  /** True when the running code answers to the page's own schedule instead of the input. */
  const selfDriven = () => {
    const now = performance.now();
    if (!turn) return now - lastTick < 60; // a framework may commit a timer's update from a later task
    if (turn.direct || turn.born === epoch) return false;
    return turn.slow || now - lastInput > PROMPT_MS; // a loop that was already running may still draw the result
  };

  const activeDeep = () => {
    let e = document.activeElement;
    while (e && e.shadowRoot && e.shadowRoot.activeElement) e = e.shadowRoot.activeElement;
    return e === document.body || e === document.documentElement ? null : e;
  };
  // Any press moves focus by itself, even on a dead control. Only a handler that sends focus somewhere is a result.
  let placed = null, focusedBefore = null;
  for (const proto of [HTMLElement.prototype, SVGElement.prototype]) {
    const native = proto.focus;
    proto.focus = function (...args) {
      native.apply(this, args);
      if (mode === 'input' && !selfDriven()) placed = activeDeep();
    };
  }

  // Part two: what changed? Whatever the DOM does by itself while the probe is idle can never count as a response.
  const ambient = new WeakMap();
  const watched = new WeakSet();
  let changed = new Map(), restless = new Set(), before = new WeakSet();
  let carried = false; // `changed` already holds what the coming press did through focus alone
  const ledger = new MutationObserver(take);
  function take(records) {
    if (mode === 'off' || !records.length) return;
    const self = mode === 'input' && selfDriven();
    const direct = Boolean(turn && turn.direct);
    for (const r of records) {
      const t = r.target.nodeType === 1 ? r.target : r.target.parentElement || r.target.host;
      if (!t || t.localName === cursorTag) continue;
      const key = r.type === 'attributes' ? '@' + r.attributeName : 'content';
      if (mode === 'rest') {
        if (!ambient.has(t)) ambient.set(t, new Set());
        ambient.get(t).add(key);
        continue;
      }
      if (self || (!direct && ambient.has(t) && ambient.get(t).has(key))) { restless.add(t); continue; }
      if (!changed.has(t)) changed.set(t, { attrs: new Map(), text: new Map(), added: new Set(), removed: new Set() });
      const c = changed.get(t);
      if (r.type === 'attributes') { if (!c.attrs.has(r.attributeName)) c.attrs.set(r.attributeName, r.oldValue); }
      else if (r.type === 'characterData') { if (!c.text.has(r.target)) c.text.set(r.target, r.oldValue); }
      else { r.addedNodes.forEach(n => c.added.add(n)); r.removedNodes.forEach(n => c.removed.add(n)); }
    }
  }
  /** Switches the ledger between 'rest' (learn ambient churn), 'input' (collect effects) and 'off'. */
  lib.observe = next => {
    take(ledger.takeRecords());
    const options = { subtree: true, childList: true, attributes: true, attributeOldValue: true, characterData: true, characterDataOldValue: true };
    for (const root of [document, ...[...walk(document)].map(e => e.shadowRoot).filter(Boolean)]) {
      if (!watched.has(root)) { watched.add(root); ledger.observe(root, options); }
    }
    placed = null;
    focusedBefore = activeDeep();
    if (next === 'input') {
      if (!carried) {
        changed = new Map(); before = new WeakSet();
        for (const e of walk(document)) if (shown(e)) before.add(e);
      }
      carried = false;
      restless = new Set();
      epoch++;
      lastTick = -Infinity;
    }
    mode = next;
  };

  // Attributes that say nothing by themselves. They count only when taking the change back alters what is drawn.
  const silent = name => /^(data-|on)/.test(name) || ['class', 'style', 'id', 'name', 'title', 'tabindex', 'nonce'].includes(name);
  const LOOK = ['display', 'visibility', 'opacity', 'color', 'background-color', 'background-image', 'background-position', 'border-top-color',
    'border-bottom-color', 'border-left-color', 'border-top-width', 'border-bottom-width', 'border-top-left-radius', 'outline-style', 'outline-color',
    'outline-width', 'box-shadow', 'transform', 'translate', 'scale', 'rotate', 'filter', 'clip-path', 'fill', 'stroke', 'stroke-width',
    'stroke-dashoffset', 'font-size', 'font-weight', 'text-decoration-line', 'animation-name', 'content'];
  const look = region => region.map(e => {
    if (!shown(e)) return '-';
    const r = e.getBoundingClientRect();
    const paint = [null, '::before', '::after'].map(part => {
      const s = getComputedStyle(e, part);
      return part && /^(none|normal)$/.test(s.content) ? '' : LOOK.map(p => s.getPropertyValue(p)).join() + (part ? s.width + s.height + s.left + s.top : '');
    });
    return [r.left, r.top, r.width, r.height, ...paint].join();
  }).join('|');
  const put = (e, name, value) => {
    if (value === null) e.removeAttribute(name);
    else if (name === 'style') e.style.cssText = value; // a strict CSP blocks the attribute, not the property
    else e.setAttribute(name, value);
  };
  /** Takes the silent changes back for an instant. Same look without them means nobody can see them. */
  const drawsDifferently = (e, attrs) => {
    if (((customElements.get(e.localName) || {}).observedAttributes || []).some(n => attrs.has(n))) return false; // would run page code
    const now = [...attrs.keys()].map(name => [name, e.getAttribute(name)]);
    const around = e.parentElement || e;
    const region = [...new Set([e, ...e.querySelectorAll('*'), ...around.querySelectorAll('*')])].slice(0, 200);
    const running = new Set(around.getAnimations({ subtree: true }));
    const current = look(region);
    for (const [name, old] of attrs) put(e, name, old);
    // A transition hides its end value at first, but starting one is a difference by itself.
    const differs = look(region) !== current || around.getAnimations({ subtree: true }).some(a => !running.has(a));
    for (const [name, value] of now) put(e, name, value);
    ledger.takeRecords();
    return differs;
  };
  const within = (scope, e) => { for (let a = e; a; a = a.parentNode || a.host) if (a === scope) return true; return false; };
  /** Net visible or stated changes since observe('input'), inside `scope` when given. A press style added and removed again is no result. */
  lib.changes = scope => {
    take(ledger.takeRecords());
    const out = [];
    const perceivable = n => (n.nodeType === 1 ? shown(n) || before.has(n) : n.nodeType === 3 && n.data.trim());
    const html = nodes => nodes.filter(perceivable).map(n => n.outerHTML || n.data || '').join('');
    for (const [t, c] of changed) {
      if (!t.isConnected || !(shown(t) || before.has(t)) || (scope && !within(scope, t))) continue;
      const moved = [...c.attrs].filter(([name, old]) => t.getAttribute(name) !== old);
      for (const [name] of moved) if (!silent(name)) out.push(`${describe(t)} @${name}`);
      const quiet = new Map(moved.filter(([name]) => silent(name)));
      const key = [...quiet.keys()].map(name => name + '=' + t.getAttribute(name)).join();
      if (quiet.size && (!c.seen || c.seen.key !== key)) c.seen = { key, draws: drawsDifferently(t, quiet) };
      if (quiet.size && c.seen.draws) out.push(`${describe(t)} @${[...quiet.keys()].join(' @')}`);
      const added = [...c.added].filter(n => n.isConnected), removed = [...c.removed].filter(n => !n.isConnected);
      if ([...c.text].some(([n, old]) => n.isConnected && n.data !== old) || html(added) !== html(removed)) out.push(`${describe(t)} content`);
    }
    return out;
  };

  let controls = [], control = null;
  let rehearsed = true, home = null, guest = null;
  const CLICK = 'button,a[href],summary,select,input:not([type=hidden],[type=range]),[role=button],[role=tab],[role=switch],[role=menuitem],[role=link]';
  const SLIDER = 'input[type=range],[role=slider]';
  const area = b => Math.max(0, Math.min(b.right, innerWidth) - Math.max(b.left, 0)) * Math.max(0, Math.min(b.bottom, innerHeight) - Math.max(b.top, 0));
  /** Something to move on rather than press: a slider, or a drawing surface that fills the element. */
  const isStage = e => {
    if (e.matches(SLIDER)) return true;
    if (e.matches(CLICK)) return false;
    const art = e.matches('canvas,svg') ? e : e.querySelector('canvas,svg');
    if (!art) return false;
    const a = art.getBoundingClientRect(), b = e.getBoundingClientRect();
    return (art.localName === 'canvas' || (a.width >= 120 && a.height >= 90)) && a.width * a.height >= b.width * b.height * 0.5;
  };
  /** Visible, enabled, reachable controls: the page's declared primary action first, then reading order. Stages are
   * offered only when there is nothing to click, so a working stage never vouches for a dead button. */
  lib.controls = limit => {
    const all = [...walk(document.body)].filter(e => {
      const b = e.getBoundingClientRect();
      return visible(e) && b.width > 4 && b.height > 4 && b.right > 0 && b.left < innerWidth
        && !e.matches(':disabled,[aria-disabled=true]') && !e.closest('[inert]');
    });
    const tiers = ['[data-try]', '[data-action]', 'main button', 'button', '[role=button],summary,select,input:not([type=hidden])', SLIDER];
    const found = [...new Set(tiers.flatMap(sel => all.filter(e => e.matches(sel))))].map(e => ({ e, stage: isStage(e) }));
    const press = found.filter(c => !c.stage);
    const offered = (press.length ? press : found).slice(0, limit);
    controls = offered.map(c => c.e);
    return offered.map(c => ({ name: nameOf(c.e), stage: c.stage }));
  };
  lib.control = i => (control = controls[i]);
  lib.aim = e => { control = e; rehearsed = true; };
  /** A drag inside the visible part of `e` that really lands on it. A press below the fold only makes the browser auto-scroll. */
  const dragPath = (e, back = false) => {
    const r = e.getBoundingClientRect();
    const left = Math.max(r.left, 0), top = Math.max(r.top, 0);
    const w = Math.min(r.right, innerWidth) - left, h = Math.min(r.bottom, innerHeight) - top;
    if (w < 4 || h < 4) return null;
    const spots = [[0.45, 0.48], [0.25, 0.3], [0.25, 0.7], [0.7, 0.3], [0.7, 0.7]];
    for (const [fx, fy] of back ? spots.reverse() : spots) {
      const x = Math.round(left + w * fx), y = Math.round(top + h * fy);
      const hit = e.getRootNode().elementFromPoint(x, y);
      if (!hit || !within(e, hit)) continue;
      const reach = Math.round(Math.min(220, Math.max(60, w * 0.22)));
      return { x, y, dx: !back && x + reach < innerWidth - 2 ? reach : -reach, dy: Math.round(Math.min(120, h * 0.14)), target: describe(e) };
    }
    return null;
  };
  /** Runs the other way, because repeating the first drag could end on the very same picture. */
  lib.controlDrag = () => dragPath(control, true);
  /** The most concrete thing to drag on screen. `main` stands in only when the page has no stage of its own. */
  lib.dragTarget = () => {
    const all = [...walk(document.body)].filter(visible).map(e => ({ e, r: e.getBoundingClientRect() }))
      .filter(({ r }) => r.top < innerHeight * 0.85 && area(r) > 400);
    const big = ({ r }) => r.width >= 240 && r.height >= 180;
    const tiers = [
      c => c.e.matches('[data-draggable],[draggable="true"]') && big(c), c => c.e.matches('[data-try]') && isStage(c.e),
      c => c.e.matches('canvas') && c.r.width >= 120 && c.r.height >= 90, c => c.e.matches(SLIDER), c => c.e.matches('svg') && big(c),
      c => c.e.matches('[data-try]:not(button,a,input,select,summary)') && big(c), c => c.e.matches('main') && big(c),
    ];
    for (const fits of tiers) {
      for (const { e } of all.filter(fits).sort((p, q) => area(q.r) - area(p.r))) {
        const at = dragPath(e);
        if (at) { control = e; return at; } // focus landing on the thing being dragged is no result
      }
    }
    return { x: Math.round(innerWidth * 0.5), y: Math.round(innerHeight * 0.5), dx: Math.round(Math.min(180, innerWidth * 0.3)), dy: -70, target: null };
  };
  const types = e => Boolean(e) && (e.isContentEditable
    || e.matches('textarea,input:not([type=button],[type=submit],[type=reset],[type=image],[type=checkbox],[type=radio],[type=range],[type=color],[type=file])'));
  const place = e => {
    if (e && e.isConnected) e.focus({ preventScroll: true });
    else if (activeDeep()) activeDeep().blur();
  };
  /** Runs `go`, which moves focus. When that alone shows or hides something readable it is a result, so it is taken back. */
  const moveFocus = async go => {
    const from = activeDeep(), readable = () => lib.mark(document.body).print;
    const was = readable(), running = new Set(document.getAnimations());
    go();
    for (let i = 0; i < 8; i++) await null; // frameworks commit in a microtask, and no clock can tick in between
    for (const a of document.getAnimations()) if (a instanceof CSSTransition && !running.has(a)) a.finish();
    if (readable() === was) return { moved: true };
    place(from);
    for (let i = 0; i < 8; i++) await null;
    return { moved: false, lasting: readable() !== was };
  };
  /** Puts focus where pressing the control will put it, so a focus ring, also one drawn by a wrapper, is part of the
   * resting picture. Text fields are left alone: pages open panels on their focus and close them on their blur. */
  lib.settleFocus = async () => {
    home = activeDeep();
    rehearsed = !control;
    const label = control && control.closest('label');
    if (!control || types(control) || (label && types(label.control)) || (types(home) && home !== control)) return;
    lib.observe('input');
    const { moved, lasting } = await moveFocus(() => {
      for (let e = control; e; e = e.parentElement || e.getRootNode().host) {
        const to = (e.localName === 'label' && e.control) || e;
        to.focus({ preventScroll: true });
        const now = activeDeep();
        if (now && (now === to || (to.shadowRoot && to.shadowRoot.delegatesFocus && within(to, now)))) return;
      }
      place(null); // pressing something that takes no focus drops it
    });
    lib.observe('off');
    rehearsed = moved;
    carried = Boolean(lasting); // a tab that opens on focus stays open, and the press has to get the credit
  };
  const unobserved = async fn => {
    take(ledger.takeRecords());
    const was = mode;
    mode = 'off';
    try { return await fn(); } finally { ledger.takeRecords(); mode = was; }
  };
  /** After a press that could not be rehearsed: hands focus back to where it was. False when there is nothing to tell apart. */
  lib.lendFocus = async () => {
    guest = activeDeep();
    if (rehearsed || guest === home) return false;
    return unobserved(async () => (await moveFocus(() => place(home))).moved);
  };
  lib.reclaimFocus = () => unobserved(async () => place(guest));
  /** The boxes whose hover, press and focus paint proves nothing: the control, and whatever loses its focus ring to it.
   * A stage-sized or canvas target has none. */
  const ownPaint = () => [...new Set([control, activeDeep()])].flatMap(e => {
    if (!e || !e.isConnected) return [];
    const b = e.getBoundingClientRect();
    if (b.width * b.height > innerWidth * innerHeight * 0.25 || e.matches('canvas') || e.querySelector('canvas')) return [];
    return [{ x: b.left - 12, y: b.top - 12, w: b.width + 24, h: b.height + 24 }];
  });
  /** Boxes whose pixels prove nothing: the pressed control (when `own`) and parts that changed on their own schedule.
   * Measured from the top left corner of `origin`, or of the viewport. */
  lib.mute = (own, origin) => {
    take(ledger.takeRecords());
    const o = origin ? origin.getBoundingClientRect() : { left: 0, top: 0 };
    const self = [...restless].filter(e => e.isConnected && !changed.has(e) && shown(e)).map(e => e.getBoundingClientRect())
      .map(b => ({ x: b.left - 4, y: b.top - 4, w: b.width + 8, h: b.height + 8 }));
    return [...(own ? ownPaint() : []), ...self].map(b => ({ ...b, x: b.x - o.left, y: b.y - o.top }));
  };
  const fieldsIn = root => [root, ...walk(root)].filter(e => e.matches && e.matches('input:not([type=hidden]),select,textarea') && shown(e))
    .map(e => (e.matches('[type=checkbox],[type=radio]') ? e.checked : e.value)).join('|');
  /** Results that never touch the DOM tree: navigation, scrolling, focus sent elsewhere by a handler, form values. */
  lib.state = () => {
    let focus = activeDeep();
    if (focus !== placed || focus === focusedBefore || (focus && control && (control.contains(focus) || focus.contains(control)))) focus = null;
    const at = lib.scroll();
    return {
      url: location.href.replace(/#$/, ''), scroll: `${Math.round(scrollY)}/${at ? Math.round(at.y) : 0}`, focus: focus ? describe(focus) : '',
      fields: fieldsIn(document.body),
    };
  };
  /** What a person could read off `e` now, kept for comparing later, even across a reload. */
  lib.mark = e => {
    const read = n => [...n.childNodes].map(c => {
      if (c.nodeType === 3) return c.data.trim();
      if (c.nodeType !== 1 || c.localName === cursorTag || !shown(c)) return '';
      const stated = [...c.attributes].filter(a => !silent(a.name)).map(a => a.name + '=' + a.value).sort().join(' ');
      return `<${c.localName} ${stated}>${read(c)}${c.shadowRoot ? read(c.shadowRoot) : ''}`;
    }).join(' ');
    const opened = carried && [...changed.values()].some(c => [...c.added].some(n => n.isConnected && within(n, e))); // was not there before the press
    return { id: lib.id, print: opened ? '' : read(e) + [...e.attributes].filter(a => !silent(a.name)).map(a => a.name + '=' + a.value).join(' '), fields: fieldsIn(e), state: lib.state() };
  };
  /** Evidence that `e` changed because of the input since `old` was marked. */
  lib.since = (e, old) => {
    const now = lib.mark(e);
    if (now.id !== old.id) return now.print !== old.print || now.fields !== old.fields ? ['content changed'] : [];
    const swapped = [...changed.values()].some(c => [...c.added].some(n => n.isConnected && within(n, e)));
    return [
      ...lib.changes(e), ...(swapped && now.print !== old.print ? ['content replaced'] : []),
      ...(now.fields !== old.fields && !old.restless.includes('fields') ? ['form value changed'] : []),
      ...(e === document.body ? Object.keys(now.state).filter(k => k !== 'fields' && now.state[k] !== old.state[k] && !old.restless.includes(k)).map(k => `${k} changed`) : []),
    ];
  };
  let parked = [];
  lib.parkScroll = () => { parked = [document.scrollingElement, ...walk(document.body)].filter(e => e && (e.scrollTop || e.scrollLeft || e === document.scrollingElement)).map(e => [e, e.scrollLeft, e.scrollTop]); };
  lib.unparkScroll = async () => { for (const [e, left, top] of parked) e.scrollTo({ left, top, behavior: 'instant' }); await frames(1); };

  const pinned = e => { const p = getComputedStyle(e).position; return p === 'fixed' || p === 'sticky'; };
  /** Height of the wide bars pinned to the top and bottom edges, which a stitched page must not repeat. */
  lib.pinnedInsets = () => {
    const inset = { top: 0, bottom: 0 };
    for (const e of walk(document.body)) {
      if (!pinned(e) || !visible(e)) continue;
      const r = e.getBoundingClientRect();
      if (r.width < innerWidth * 0.4 || r.height > innerHeight * 0.4) continue;
      if (r.top <= 4 && r.bottom > 0) inset.top = Math.max(inset.top, Math.ceil(r.bottom));
      if (r.bottom >= innerHeight - 4 && r.top < innerHeight) inset.bottom = Math.max(inset.bottom, Math.ceil(innerHeight - r.top));
    }
    return inset;
  };
  const alphaOf = s => { const m = /rgba\([^)]*,\s*([\d.]+)\)/.exec(s.backgroundColor) || /\/\s*([\d.]+)\)/.exec(s.backgroundColor); return m ? Number(m[1]) : 1; };
  /** What is left of `e` after its own opacity and that of everything around it. */
  const strength = e => { let k = 1; for (let a = e; a; a = a.parentElement || a.getRootNode().host) k *= Number(getComputedStyle(a).opacity); return k; };
  const filled = (e, floor) => {
    const s = getComputedStyle(e);
    if (strength(e) < floor) return false;
    return s.backgroundImage !== 'none' || (s.backdropFilter && s.backdropFilter !== 'none') || alphaOf(s) * strength(e) >= floor || e.matches('canvas,img,video');
  };
  /** The boxes of a bar that really draw something. An empty transparent wrapper hides nothing. */
  const paintedParts = e => {
    if (!shown(e) || strength(e) < 0.05) return [];
    if (filled(e, 0.02) || e.matches('button,a[href],input,select,textarea,summary,[role=button],svg,iframe')) return [e.getBoundingClientRect()];
    const range = document.createRange();
    const text = textNodes(e).flatMap(n => { range.selectNodeContents(n); return [...range.getClientRects()]; });
    return [...text, ...[...e.children, ...(e.shadowRoot ? e.shadowRoot.children : [])].flatMap(paintedParts)];
  };
  /** Anything the reader can send away: dialogs, consent banners and bars with their own close button. */
  const dismissible = e => {
    const modal = 'dialog,[role=dialog],[role=alertdialog],[aria-modal=true],[popover]';
    return Boolean(e.closest(modal)) || [...e.querySelectorAll(modal)].some(shown) || /cookie|consent/i.test(e.id + ' ' + e.className + ' ' + e.textContent.slice(0, 400))
      || [...e.querySelectorAll('button,[role=button]')].some(b => shown(b) && /^([×✕✖✗]|(close|dismiss|hide|got it|no,? thanks|not now)\b)/i.test(nameOf(b)));
  };
  // `pointer-events: none` lets a tap through, not the eye. This makes the browser's own stacking order include such paint.
  const hittable = new CSSStyleSheet();
  hittable.replaceSync('*{pointer-events:auto!important}');
  const withAllHittable = (roots, fn) => {
    const old = roots.map(root => root.adoptedStyleSheets);
    roots.forEach(root => { root.adoptedStyleSheets = [...root.adoptedStyleSheets, hittable]; });
    try { return fn(); } finally { roots.forEach((root, i) => { root.adoptedStyleSheets = old[i]; }); }
  };
  /** Two elements lifted out of their shadow trees until they share one. */
  const inOneTree = (a, b) => {
    for (let x = a; x; x = x.getRootNode().host) for (let y = b; y; y = y.getRootNode().host) if (x.getRootNode() === y.getRootNode()) return [x, y];
    return [a, b];
  };
  const layer = e => { let z = 0; for (let a = e; a; a = a.parentElement || a.getRootNode().host) z = Number(getComputedStyle(a).zIndex) || z; return z; };
  /** Is `bar` painted over `owner` at this point? */
  const paintedOver = (bar, owner, x, y) => {
    const [top, under] = inOneTree(bar, owner);
    const stack = top.getRootNode().elementsFromPoint(x, y);
    const at = stack.findIndex(n => within(top, n));
    if (at >= 0) return at < stack.findIndex(n => within(under, n) || within(n, under));
    // Inert or inline-!important parts never show up in a hit test, so their z-index has to answer.
    return Boolean(bar.closest('[inert]') || getComputedStyle(bar).pointerEvents === 'none') && layer(bar) >= layer(owner);
  };
  /** Wide fixed or sticky bars, other than the top header, that sit on top of running text or controls right now. */
  lib.occlusion = () => {
    const everything = [...walk(document.body)];
    return withAllHittable([document, ...everything.map(e => e.shadowRoot).filter(Boolean)], () => findOcclusion(everything));
  };
  const findOcclusion = everything => {
    const bars = [];
    for (const e of everything) {
      if (e.localName === cursorTag || !pinned(e) || !visible(e) || bars.some(b => b.e.contains(e))) continue;
      const r = e.getBoundingClientRect();
      if (r.width < innerWidth * 0.4 || r.height < 20 || r.height > innerHeight * 0.4 || r.bottom <= 0 || r.top >= innerHeight) continue;
      const header = r.top <= 4 || (r.top <= 32 && (e.matches('header,nav,[role=banner],[role=navigation]') || e.querySelector('nav')));
      if (!header) bars.push({ e, r, parts: paintedParts(e), text: 0, controls: 0, sample: '', opaque: true });
    }
    if (!bars.length) return [];
    const covered = (owner, rect, bar) => bar.parts.some(part => coveredBy(owner, rect, bar, part));
    const coveredBy = (owner, rect, bar, part) => {
      let { left, top, right, bottom } = rect;
      for (let a = owner; a && a !== document.body; a = a.parentElement || (a.getRootNode().host ?? null)) {
        if (pinned(a)) return false;
        const s = getComputedStyle(a);
        const c = a.getBoundingClientRect();
        if (s.overflowX !== 'visible') { left = Math.max(left, c.left); right = Math.min(right, c.right); }
        if (s.overflowY !== 'visible') { top = Math.max(top, c.top); bottom = Math.min(bottom, c.bottom); }
      }
      const x1 = Math.max(left, part.left), x2 = Math.min(right, part.right), y1 = Math.max(top, part.top), y2 = Math.min(bottom, part.bottom);
      if (x2 - x1 < 8 || y2 - y1 < rect.height * 0.5) return false;
      const x = (x1 + x2) / 2, y = (y1 + y2) / 2;
      if (!paintedOver(bar.e, owner, x, y)) return false;
      const hit = bar.e.getRootNode().elementsFromPoint(x, y).find(n => bar.e.contains(n)) || bar.e;
      let solid = false;
      for (let a = hit; a && !solid; a = a === bar.e ? null : a.parentElement) solid = filled(a, 0.5);
      if (!solid) bar.opaque = false;
      return true;
    };
    const meets = (r, b) => r.right > b.r.left && r.left < b.r.right && r.bottom > b.r.top && r.top < b.r.bottom;
    const range = document.createRange();
    for (const e of everything) {
      const nodes = textNodes(e);
      const isControl = e.matches('button,a[href],input:not([type=hidden]),select,textarea,summary,[role=button]');
      if ((!nodes.length && !isControl) || !visible(e)) continue;
      const box = e.getBoundingClientRect();
      for (const bar of bars) {
        if (bar.e.contains(e) || e.contains(bar.e)) continue;
        if (isControl && meets(box, bar) && covered(e, box, bar)) { bar.controls++; bar.sample ||= nameOf(e); continue; }
        for (const n of nodes) {
          range.selectNodeContents(n);
          for (const q of range.getClientRects()) {
            if (q.height < 6 || !meets(q, bar) || !covered(e, q, bar)) continue;
            bar.text++;
            bar.sample ||= n.data.trim().replace(/\s+/g, ' ').slice(0, 48);
          }
        }
      }
    }
    return bars.filter(b => b.text + b.controls).map(({ e, r, text, controls: count, sample, opaque }) => ({
      bar: describe(e), position: getComputedStyle(e).position, top: Math.round(r.top), height: Math.round(r.height), text, controls: count, sample, opaque,
      atBottom: r.bottom >= innerHeight - 48 && r.top > innerHeight / 2, midScreen: Math.abs((r.top + r.bottom) / 2 / innerHeight - 0.5) < 0.2,
      dismissible: dismissible(e),
    }));
  };

  lib.overflowX = () => document.documentElement.scrollWidth - document.documentElement.clientWidth;
  /** First widths of the wider side of every CSS width breakpoint, so N-1 and N straddle each edge. */
  lib.breakpoints = () => {
    const found = new Set();
    const px = (n, unit) => Number(n) * (unit === 'px' ? 1 : 16);
    const media = text => {
      for (const [, side, n, unit] of text.matchAll(/(?<![-\w])(min|max)-width:\s*([\d.]+)(px|r?em)/g)) found.add(side === 'min' ? Math.ceil(px(n, unit)) : Math.floor(px(n, unit)) + 1);
      for (const [, op, n, unit] of text.matchAll(/(?<![-\w])width\s*([<>]=?)\s*([\d.]+)(px|r?em)/g)) found.add(op === '>=' || op === '<' ? Math.ceil(px(n, unit)) : Math.floor(px(n, unit)) + 1);
      for (const [, n, unit, op] of text.matchAll(/([\d.]+)(px|r?em)\s*([<>]=?)\s*width/g)) found.add(op === '<=' || op === '>' ? Math.ceil(px(n, unit)) : Math.floor(px(n, unit)) + 1);
    };
    const read = sheet => {
      if (sheet.media) media(sheet.media.mediaText);
      let rules;
      try { rules = sheet.cssRules; } catch { return; } // cross-origin sheets stay private
      visit(rules);
    };
    const visit = rules => {
      for (const r of rules) {
        if (r.media) media(r.media.mediaText);
        if (r.styleSheet) read(r.styleSheet);
        else if (r.cssRules) visit(r.cssRules);
      }
    };
    [...document.styleSheets, ...document.adoptedStyleSheets].forEach(read);
    return [...found].sort((a, b) => a - b);
  };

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
      // A hidden slot with no source yet (a closed photo viewer) requested nothing, so nothing broke.
      if (e.tagName === 'IMG' && e.complete && e.naturalWidth === 0 && (e.currentSrc || e.getAttribute('src') || visible(e))) brokenImages.push(e.getAttribute('src') || '(img)');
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
      /** Native pixels in `after` that fall outside everything the resting frames showed at that spot. */
      novel: ({ rest, after, exclude = [] }) => {
        const A = images.get(after);
        const w = Math.min(A.width, 720), k = w / A.width, h = Math.max(1, Math.round(A.height * k));
        const read = key => {
          const [, g] = canvas(w, h);
          g.drawImage(images.get(key), 0, 0, w, h);
          return g.getImageData(0, 0, w, h).data;
        };
        const before = rest.map(read), now = read(after);
        const muted = exclude.map(b => [b.x * k, (b.x + b.w) * k, b.y * k, (b.y + b.h) * k]);
        let count = 0;
        for (let i = 0; i < now.length; i += 4) {
          let off = 0;
          for (let c = i; c < i + 3; c++) {
            let lo = 255, hi = 0;
            for (const d of before) { if (d[c] < lo) lo = d[c]; if (d[c] > hi) hi = d[c]; }
            off += Math.max(0, lo - now[c], now[c] - hi);
          }
          if (off <= 24) continue;
          const x = (i / 4) % w, y = Math.floor(i / 4 / w);
          if (!muted.some(([x1, x2, y1, y2]) => x >= x1 && x < x2 && y >= y1 && y < y2)) count++;
        }
        return { novel: Math.round(count / (k * k)), total: A.width * A.height };
      },
      drop: keys => keys.forEach(k => images.delete(k)),
      /** Keeps only a thumbnail, so a long page can be stitched from every screen. */
      shrink: ({ key, width }) => {
        const im = images.get(key);
        const [c, g] = canvas(width, Math.max(1, Math.round((im.height * width) / im.width)));
        g.imageSmoothingQuality = 'high';
        g.drawImage(im, 0, 0, c.width, c.height);
        images.set(key, c);
      },
      /** One page squeezed into a small grayscale strip; `levels` flattens it to a few values. */
      strip: ({ to, tiles, width, height, outW, outH, levels }) => {
        const cells = Math.min(64, Math.max(24, Math.round(width / 18)));
        const k = cells / width;
        const [small, g] = canvas(cells, Math.max(1, Math.round(height * k)));
        g.imageSmoothingQuality = 'high';
        // `reach` stretches a tile to the next one, so a page too long to photograph whole still has no holes.
        const draw = (t, top, bottom, reach = 0) => {
          const im = images.get(t.key), f = im.width / width, h = im.height / f - top - bottom;
          g.drawImage(im, 0, top * f, im.width, h * f, 0, (t.y + top) * k, cells, Math.max(h, reach) * k);
        };
        tiles.forEach((t, i) => draw(t, 0, 0, (i < tiles.length - 1 ? tiles[i + 1].y : height) - t.y));
        // Repaint without pinned bars, so a sticky header shows once instead of reading as page rhythm.
        tiles.forEach((t, i) => t.inset && draw(t, i ? t.inset.top : 0, i < tiles.length - 1 ? t.inset.bottom : 0));
        const px = g.getImageData(0, 0, small.width, small.height);
        for (let i = 0; i < px.data.length; i += 4) {
          let v = 0.2126 * px.data[i] + 0.7152 * px.data[i + 1] + 0.0722 * px.data[i + 2];
          if (levels) v = (Math.round((v / 255) * (levels - 1)) * 255) / (levels - 1);
          px.data[i] = px.data[i + 1] = px.data[i + 2] = v;
          px.data[i + 3] = 255; // a fractional tile edge is not a shadow
        }
        g.putImageData(px, 0, 0);
        const [c, big] = canvas(outW, outH);
        big.imageSmoothingEnabled = false;
        big.drawImage(small, 0, 0, outW, outH);
        images.set(to, c);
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
      // Tiles stay at source resolution unless one asks for a `scale` or a `crop` band ({ y, h } in source pixels).
      compose: ({ title, detail, badge, rows, rail, jpeg }) => {
        const pad = 12, header = 62, bar = 26;
        const frames = [];
        const source = t => { const im = images.get(t.key); return t.crop || { y: 0, h: im.height }; };
        const tileSize = t => ({
          width: Math.round(images.get(t.key).width * (t.scale || 1)), height: Math.round(source(t).h * (t.scale || 1)),
        });
        let gridW = 0, bottom = header + pad;
        for (const row of rows) {
          let x = pad, rowH = 0;
          for (const t of row) {
            const { width: w, height: h } = tileSize(t);
            frames.push({ t, x, y: bottom, w, h });
            x += w + pad;
            rowH = Math.max(rowH, h);
          }
          gridW = Math.max(gridW, x);
          bottom += rowH + bar + pad;
        }
        if (rail) {
          const { width: w, height: h } = tileSize(rail);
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
          const im = images.get(t.key), from = source(t);
          g.drawImage(im, 0, from.y, im.width, from.h, x, y + bar, w, h);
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
    novel: arg => call('novel', arg),
    drop: keys => call('drop', keys),
    strip: arg => call('strip', arg),
    shrink: (key, width) => call('shrink', { key, width }),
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

/**
 * Judges whether one input caused one result. Three frames at rest set the page's own ambient motion over the same
 * time window. A response is a DOM or state change the resting page never makes, or pixels well above that motion.
 */
function createJudge(lab) {
  let serial = 0;
  const frame = async take => {
    const key = `judge${serial++}`;
    await lab.load(key, await take());
    return key;
  };
  const control = async keys => Math.max(...await Promise.all(
    keys.slice(1).map(async after => (await lab.novel({ rest: [keys[0]], after })).novel)));
  return {
    control,
    frame,
    drop: keys => lab.drop(keys.filter(k => k.startsWith('judge'))),
    rest: async (take, gaps = REST_GAPS_MS) => {
      const keys = [await frame(take)];
      for (const gap of gaps) {
        await new Promise(r => setTimeout(r, gap));
        keys.push(await frame(take));
      }
      return { keys, ambient: await control(keys) };
    },
    compare: async (rest, after, exclude) => {
      const { novel, total } = await lab.novel({ rest: rest.keys, after, exclude });
      const { ambient } = rest;
      // Full-screen ambient motion would push 3x past the whole viewport, so cap it at a third of what is left.
      const threshold = Math.round(Math.min(ambient * 3, ambient + (total - ambient) * 0.35) + total * RESPONSE_FLOOR);
      return { novel, ambient, threshold, above: novel > threshold };
    },
  };
}

/** Pixels that are gone once focus is back where it was are a focus ring, not a result. */
async function withoutFocusPaint(page, pixels, retake) {
  if (!pixels.above || !await lib(page, 'lendFocus')) return pixels;
  await page.waitForTimeout(250);
  const plain = await retake();
  await lib(page, 'reclaimFocus');
  return plain.above ? pixels : plain;
}

/** Runs `act` once against a resting baseline and reports the evidence that it changed anything. `own` mutes the control's box. */
async function provoke(page, judge, take, { act, waitMs, rest, gaps, floor = 0, own = false, effects = [], patient = false }) {
  let base = rest, before;
  if (!base) {
    await lib(page, 'observe', 'rest');
    const first = await lib(page, 'state');
    base = await judge.rest(take, gaps);
    before = await lib(page, 'state');
    base.unstable = Object.keys(first).filter(k => first[k] !== before[k]);
  } else before = await lib(page, 'state');
  base.ambient = Math.max(base.ambient, floor);
  effects.length = 0;
  const box = await lib(page, 'mute', own);
  await lib(page, 'observe', 'input');
  await act();
  await page.waitForTimeout(waitMs);
  await page.waitForLoadState('load', { timeout: 5000 }).catch(() => {});
  const proof = async () => {
    const after = await lib(page, 'state');
    const moved = Object.keys(before).filter(k => before[k] !== after[k] && !(base.unstable || []).includes(k));
    return [...effects, ...moved.map(k => `${k} changed`), ...await lib(page, 'changes')];
  };
  let evidence = await proof();
  const shot = await take();
  const keys = [];
  const compare = async source => {
    keys.push(await judge.frame(source));
    return judge.compare(base, keys.at(-1), [...box, ...await lib(page, 'mute', false)]);
  };
  let pixels = await compare(() => shot);
  if (own && !evidence.length) pixels = await withoutFocusPaint(page, pixels, () => compare(take));
  if (!evidence.length && !pixels.above && patient) { // a fetch or timer may still be on its way
    await page.waitForTimeout(700);
    evidence = await proof();
  }
  await lib(page, 'observe', 'off');
  await judge.drop([...base.keys, ...keys]);
  return {
    shot,
    result: {
      responded: evidence.length > 0 || pixels.above, evidence: [...new Set(evidence)].slice(0, 5),
      pixels: pixels.novel, ambientPixels: pixels.ambient, threshold: pixels.threshold,
    },
  };
}

/** Presses at `at`, moves along its path and returns the release. Touch goes through real touch events. */
async function pressAndMove(page, at, touch) {
  const end = { x: at.x + at.dx, y: at.y + at.dy }, steps = 14;
  if (!touch) {
    await page.mouse.down();
    await page.mouse.move(end.x, end.y, { steps });
    return () => page.mouse.up();
  }
  const cdp = await page.context().newCDPSession(page);
  const send = (type, touchPoints) => cdp.send('Input.dispatchTouchEvent', { type, touchPoints });
  await send('touchStart', [{ x: at.x, y: at.y }]);
  for (let i = 1; i <= steps; i++) await send('touchMove', [{ x: at.x + (at.dx * i) / steps, y: at.y + (at.dy * i) / steps }]);
  return async () => { await send('touchEnd', []); await cdp.detach(); };
}

/** Clicks (or taps) up to `limit` controls until one responds. A stage that ignores the click is dragged as well.
 * A control that cannot be clicked is recorded, not hidden. */
async function operateControls(page, judge, take, { limit, gated, touch = false, floor = 0, effects, onStart = () => {} }) {
  const targets = await lib(page, 'controls', limit);
  const tried = [];
  let shot = null;
  for (const [i, { name, stage }] of targets.entries()) {
    const target = (await page.evaluateHandle(n => window.__uiProbe.control(n), i)).asElement();
    let clickError = null;
    const attempt = async fn => { try { await fn(); } catch (e) { clickError = e.message.replace(/\u001b\[\d+m/g, '').split('\n').filter(l => /Timeout|intercepts|not visible|not stable|outside|detached|Error/.test(l)).slice(0, 2).join(' ').trim() || e.message.split('\n')[0]; } };
    const common = { floor, effects, gaps: gated && !i ? IDLE_GAPS_MS : undefined };
    // Arrive first, so hover and focus styling belong to the resting baseline instead of the click. A tap leaves :hover behind as well.
    await attempt(async () => { await target.hover({ timeout: 3000 }); await lib(page, 'settleFocus'); });
    if (!clickError) {
      await page.waitForTimeout(250);
      const out = await provoke(page, judge, take, {
        ...common, waitMs: 500, own: true, patient: true,
        act: () => (onStart(), attempt(() => (touch ? target.tap({ timeout: 3000 }) : target.click({ timeout: 3000 })))),
      });
      shot = out.shot;
      tried.push({ control: name, ...(stage && { stage }), ...out.result, ...(clickError && { responded: false, clickError }) });
    } else tried.push({ control: name, ...(stage && { stage }), responded: false, evidence: [], clickError });
    if (tried.at(-1).responded) break;
    for (const finger of stage ? (touch ? [true, false] : [false]) : []) {
      const at = await lib(page, 'controlDrag');
      if (!at) break;
      if (!finger) await page.mouse.move(at.x, at.y);
      let release = async () => {};
      const out = await provoke(page, judge, take, { floor, effects, waitMs: 120, act: async () => { onStart(); release = await pressAndMove(page, at, finger); } });
      await release();
      await page.waitForTimeout(120);
      shot = out.shot;
      if (!out.result.responded) continue;
      tried[tried.length - 1] = { control: name, stage, ...out.result, via: finger ? 'touch drag' : 'drag' };
      break;
    }
    if (tried.at(-1).responded) break;
  }
  return { tried, shot, responded: tried.some(t => t.responded) };
}

const deadList = tried => tried.map(t => `"${t.control}"${t.clickError ? ` (click failed: ${t.clickError})` : ''}`).join(', ');

/** Scrolls a page top to bottom, capturing stops and checking overflow and covered content at each one. */
async function tourPage(page, lab, shot, { prefix, count }) {
  const { max } = await lib(page, 'scroll'); // lazy content may have grown it
  const tour = { stops: [], occlusion: [], overflowX: 0, scroller: await lib(page, 'scroll') };
  for (let i = 0; i < count; i++) {
    const y = Math.round((max * i) / (count - 1));
    await lib(page, 'scrollTo', y);
    await page.waitForTimeout(60);
    const key = `${prefix}${i}`;
    await lab.load(key, await shot(page));
    tour.stops.push({ key, y, inset: await lib(page, 'pinnedInsets'), label: `${Math.round((100 * i) / (count - 1))}%  y=${y}` });
    tour.overflowX = Math.max(tour.overflowX, await lib(page, 'overflowX'));
    tour.occlusion.push(...(await lib(page, 'occlusion')).map(o => ({ ...o, y, atEnd: i === count - 1 })));
  }
  return tour;
}

/** Covered content in the last viewport of a page that is too short for a tour. */
async function endingOcclusion(page) {
  const y = await lib(page, 'scrollToEnd');
  await page.waitForTimeout(60);
  return (await lib(page, 'occlusion')).map(o => ({ ...o, y, atEnd: true }));
}

/** What one viewport shows over a whole visit: middle bands without the opening or closing screen, and the ending. */
async function captureVisit(page, lab, shot, { prefix, viewport, openKey, tour }) {
  const at = await lib(page, 'scroll');
  const visit = { prefix, viewport, openKey, stops: tour ? tour.stops : [], scrollHeight: at ? at.scrollHeight : viewport.height, inside: [], ending: openKey,
    strip: [{ key: openKey, y: 0 }], stripHeight: viewport.height };
  if (!at) return visit;
  const grab = async (key, y) => {
    await lib(page, 'scrollTo', y);
    await page.waitForTimeout(80);
    await lab.load(key, await shot(page));
    return key;
  };
  const band = at.max - at.view; // content below the first screen and above the last one
  const clear = visit.stops.filter(s => s.y >= at.view && s.y <= band);
  if (clear.length) {
    const n = Math.min(4, clear.length);
    visit.inside = Array.from({ length: n }, (_, i) => clear[n === 1 ? clear.length >> 1 : Math.round((i * (clear.length - 1)) / (n - 1))])
      .map(s => ({ key: s.key, y: s.y }));
  } else if (band >= at.view * 0.15 && (at.isRoot || band >= at.view)) {
    const tile = { key: await grab(`${prefix}-inside`, at.view), y: at.view };
    visit.inside = [band < at.view ? { ...tile, crop: { y: 0, h: band } } : tile];
  }
  visit.ending = visit.stops.length ? visit.stops.at(-1).key : await grab(`${prefix}-ending`, at.max);
  // The grayscale strip needs every screen, not samples: reuse the stops when they overlap, otherwise shoot the page again.
  const pinned = side => Math.max(0, ...visit.stops.map(s => s.inset[side]));
  const step = Math.max(at.view * 0.4, at.view - pinned('top') - pinned('bottom') - 2);
  visit.strip = visit.stops;
  if (!visit.stops.length || visit.stops.some((s, i) => i && s.y - visit.stops[i - 1].y > step)) {
    const n = Math.min(MAX_STRIP_TILES, Math.ceil(at.max / step) + 1);
    visit.strip = [];
    for (let i = 0; i < n; i++) {
      const y = n === 1 ? 0 : Math.round((at.max * i) / (n - 1));
      const key = await grab(`${prefix}-strip${i}`, y);
      await lab.shrink(key, 160);
      visit.strip.push({ key, y, inset: await lib(page, 'pinnedInsets') });
    }
  }
  visit.stripHeight = at.max + at.view;
  return visit;
}

/** Folds per-stop overlaps into one entry per bar, and marks only the ones that really cost the reader content. */
function summarizeOcclusion(found, neverSevere) {
  const bars = new Map();
  for (const o of found) {
    const id = `${o.viewport} ${o.bar}`;
    if (!bars.has(id)) bars.set(id, { viewport: o.viewport, bar: o.bar, position: o.position, stops: 0, text: 0, controls: 0, sample: o.sample, severe: null, mid: 0, clash: 0, dismissible: false });
    const b = bars.get(id);
    b.stops++;
    b.dismissible ||= o.dismissible;
    b.text = Math.max(b.text, o.text);
    b.controls = Math.max(b.controls, o.controls);
    if (o.midScreen && (o.controls || o.text >= 3)) b.mid++;
    if (!o.opaque && o.text >= 2) b.clash++;
    // Content passing under a bottom bar is normal scrolling. Content still under it at the very end is unreachable.
    if (o.atEnd && o.atBottom && (o.controls || o.text >= 2)) { b.severe = 'hides content at the end of the page'; b.sample = o.sample; }
  }
  return [...bars.values()].map(({ mid, clash, ...b }) => {
    const severe = b.severe || (clash >= 2 && 'see-through bar collides with text') || (mid >= 2 && 'covers the middle of the screen') || null;
    return { ...b, severe: neverSevere || b.dismissible ? null : severe };
  });
}

/** Fresh 320px load: opening view, 150% text reflow, then both sides of every CSS width breakpoint. */
async function checkResponsive(page, url, shot) {
  await settle(page, url, 250);
  const entry = await shot(page);
  const overflowAt = async ms => { await page.waitForTimeout(ms); await lib(page, 'frames', 2); return lib(page, 'overflowX'); };
  const narrowOverflowX = await overflowAt(0);
  // Scale the size the page really computed: `150%` on the root would restart from the browser default instead.
  const previous = await page.evaluate(factor => {
    const { style } = document.documentElement;
    const old = { value: style.getPropertyValue('font-size'), priority: style.getPropertyPriority('font-size'), px: parseFloat(getComputedStyle(document.documentElement).fontSize) };
    style.setProperty('font-size', `${old.px * factor}px`, 'important');
    return old;
  }, FONT_SCALE);
  let scaled = await overflowAt(80);
  if (scaled > 0) scaled = await overflowAt(300);
  const reached = await page.evaluate(() => parseFloat(getComputedStyle(document.documentElement).fontSize)) / previous.px;
  await page.evaluate(({ value, priority }) => document.documentElement.style.setProperty('font-size', value, priority), previous);

  const all = (await lib(page, 'breakpoints')).filter(w => w >= NARROW.width && w <= MAX_BREAKPOINT_WIDTH + 1);
  const breakpoints = [];
  for (const width of [...new Set(all.flatMap(w => [w - 1, w]))].filter(w => w >= NARROW.width && w <= MAX_BREAKPOINT_WIDTH)) {
    await page.setViewportSize({ width, height: 844 });
    let overflowX = await overflowAt(40);
    if (overflowX > 0) { // give resize handlers time, then believe only a fresh load at this width
      await page.reload({ waitUntil: 'load', timeout: 20000 });
      overflowX = await overflowAt(300);
    }
    breakpoints.push({ width, overflowX });
  }
  return {
    entry, narrowOverflowX, breakpointsFound: all, breakpoints,
    // Only what the larger text adds counts here. Overflow at the normal size is its own fault.
    fontReflow320: { fontScale: Number(reached.toFixed(2)), basePx: previous.px, overflowX: scaled, severe: scaled - Math.max(0, narrowOverflowX) > SEVERE_REFLOW_PX },
  };
}

/** Runs a validated journey on a freshly loaded page. An uncaught error or a failed step ends it before the next action;
 * checks that directly follow a failed check still run, because they only read the same state. */
async function runFlow(page, url, steps, { judge, shot, viewport, touch }) {
  const uncaught = [], consoleErrors = [], dialogs = [], results = [];
  let running = 0, consent = false; // the step that answers for a dialog, and whether it may still accept one
  let abort = null;
  page.on('pageerror', e => { uncaught.push(e.message); if (abort) abort(); });
  page.on('console', m => { if (m.type() === 'error') consoleErrors.push(m.text()); });
  page.on('dialog', d => {
    const accepted = consent;
    consent = false;
    dialogs.push({ viewport, step: running, type: d.type(), message: d.message().slice(0, 200), accepted });
    (accepted ? d.accept(d.defaultValue()) : d.dismiss()).catch(() => {});
  });
  await settle(page, url, 400);
  const visible = selector => page.locator(selector).locator('visible=true');
  const textOf = loc => loc.evaluate(e => (e.matches('select') ? [...e.selectedOptions].map(o => o.label).join(' ')
    : e.matches('input,textarea') ? e.value : e.innerText ?? e.textContent).trim().replace(/\s+/g, ' '));
  const poll = async check => {
    const until = Date.now() + 2000;
    for (;;) {
      const r = await check();
      if (r.ok || Date.now() > until) return r;
      await page.waitForTimeout(80);
    }
  };
  // Word-bounded, so "1" is not carried by "12" and "5" is not carried by "1.50".
  const carries = (long, source) => new RegExp(`(?<![\\p{L}\\p{N}]|\\p{N}[.,])${source.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}(?![\\p{L}\\p{N}]|[.,]\\p{N})`, 'iu').test(long);
  const part = selector => (selector === 'body' ? page.locator('body') : visible(selector).first());
  /** Runs `fn(element, arg)` on the watched part. Null when it is not there, or the page is between two documents. */
  const inspect = async (selector, fn, arg) => {
    const loc = part(selector);
    try { return await loc.count() ? await loc.evaluate(fn, arg, { timeout: 1000 }) : null; } catch { return null; }
  };
  const markOf = selector => inspect(selector, e => window.__uiProbe.mark(e));
  const muted = (selector, own) => inspect(selector, (e, mine) => window.__uiProbe.mute(mine, e === document.body ? null : e), own).then(r => r || []);
  // A picture of one element may scroll the page to reach it, which must never look like a result of the step.
  const takeOf = selector => (selector === 'body' ? () => shot(page) : async () => {
    await lib(page, 'parkScroll');
    try { return await part(selector).screenshot({ type: 'png', caret: 'initial', timeout: 3000 }); } finally { await lib(page, 'unparkScroll'); }
  });
  /** Goes to the target first, so scrolling to it and its hover and focus styling belong to the baseline instead of the step. */
  const arrive = async step => {
    const loc = visible(step.selector).first();
    if (step.action === 'click') await loc.hover({ timeout: 3000 });
    else await loc.scrollIntoViewIfNeeded({ timeout: 3000 });
    await loc.evaluate(e => { window.__uiProbe.aim(e); return window.__uiProbe.settleFocus(); });
    await page.waitForTimeout(250);
  };
  let before = new Map();
  const ambientOf = new Map();
  const remember = async index => {
    before = new Map();
    const next = steps.slice(index + 1);
    const end = next.findIndex(s => FLOW_CHANGES.includes(s.action));
    const watching = new Set(next.slice(0, end < 0 ? next.length : end).filter(s => s.action === 'assertChanged').map(s => s.selector || 'body'));
    if (!watching.size) return;
    await lib(page, 'aim', null);
    if (steps[index].selector) await arrive(steps[index]);
    await lib(page, 'observe', 'rest');
    for (const selector of watching) {
      const mark = await markOf(selector);
      const rest = mark && await judge.rest(takeOf(selector), ambientOf.has(selector) ? undefined : IDLE_GAPS_MS).catch(() => null); // an empty element has no picture
      if (rest) rest.ambient = Math.max(rest.ambient, ambientOf.get(selector) || 0);
      if (rest) ambientOf.set(selector, rest.ambient);
      const again = await markOf(selector);
      if (mark && again) {
        mark.restless = Object.keys(mark.state).filter(k => mark.state[k] !== again.state[k]);
        if (mark.fields !== again.fields) mark.restless.push('fields');
        if (mark.print !== again.print) mark.restless.push('print');
      }
      before.set(selector, { mark, rest, boxes: await muted(selector, true) });
    }
    await lib(page, 'observe', 'input');
  };
  const act = {
    click: s => visible(s.selector).first()[touch ? 'tap' : 'click']({ timeout: 3000 }),
    fill: s => visible(s.selector).first().fill(s.value, { timeout: 3000 }),
    select: s => visible(s.selector).first().selectOption(s.value, { timeout: 3000 }),
    press: s => (s.selector ? visible(s.selector).first().press(s.key, { timeout: 3000 }) : page.keyboard.press(s.key)),
    wait: s => page.waitForTimeout(s.ms),
    reload: async () => { await page.reload({ waitUntil: 'load', timeout: 20000 }); await page.waitForTimeout(250); },
    denyClipboard: async () => {
      const deny = () => {
        const refuse = () => Promise.reject(new DOMException('Write permission denied.', 'NotAllowedError'));
        if (!navigator.clipboard) Object.defineProperty(navigator, 'clipboard', { configurable: true, value: {} });
        for (const name of ['writeText', 'write']) Object.defineProperty(navigator.clipboard, name, { configurable: true, value: refuse });
      };
      await page.addInitScript(deny); // survives a later reload step
      await page.evaluate(deny);
    },
  };
  /** Runs one action. An uncaught error closes the page under it, so an action still waiting for its target never lands. */
  const perform = async step => {
    const stopped = new Promise(done => { abort = () => { page.close().catch(() => {}); done(); }; });
    consent = step.acceptDialog === true;
    try { await Promise.race([act[step.action](step), stopped]); } finally { abort = null; consent = false; }
  };
  const assert = {
    assertText: s => poll(async () => {
      const loc = visible(s.selector).first();
      if (!await loc.count()) return { ok: false, detail: 'no visible element' };
      const text = await textOf(loc);
      const want = (s.equals ?? s.contains).trim().replace(/\s+/g, ' ');
      return { ok: s.equals !== undefined ? text === want : text.includes(want), detail: `found "${text.slice(0, 120)}"` };
    }),
    assertCarry: s => poll(async () => {
      const seen = [];
      for (const selector of s.selectors) {
        const all = await visible(selector).all();
        if (!all.length) return { ok: false, detail: `no visible element for ${selector}` };
        for (const loc of all) seen.push({ selector, text: await textOf(loc) });
      }
      const source = seen[0].text;
      return { ok: Boolean(source) && seen.every(x => carries(x.text, source)), detail: seen.map(x => `${x.selector}="${x.text.slice(0, 60)}"`).join(' ') };
    }),
    assertChanged: async s => {
      const selector = s.selector || 'body';
      const { mark, rest, boxes } = before.get(selector);
      const dom = await poll(async () => {
        if (!mark) return await markOf(selector) ? { ok: true, detail: 'appeared' } : { ok: false, detail: 'no visible element' };
        const proof = await inspect(selector, (e, old) => window.__uiProbe.since(e, old), mark);
        if (!proof) return part(selector).count().then(n => (n ? { ok: false, detail: 'could not be read' } : { ok: true, detail: 'no longer visible' }));
        if (mark.restless.includes('print') && proof[0] === 'content changed') return { ok: false, detail: 'changes by itself' };
        return { ok: proof.length > 0, detail: proof.slice(0, 5).join(', ') };
      });
      if (dom.ok || !rest) return dom;
      const compare = async () => judge.compare(rest, await judge.frame(takeOf(selector)), [...boxes, ...await muted(selector, false)]);
      const pixels = await withoutFocusPaint(page, await compare(), compare);
      return { ok: pixels.above, detail: `${pixels.novel}px changed, ${pixels.threshold}px needed above ambient motion and the control's own hover, press and focus styling` };
    },
  };
  let counted = 0;
  /** Waits out the step, then returns the errors nobody has answered for yet. */
  const newErrors = async ms => {
    await new Promise(r => setTimeout(r, ms)); // the page may be closed by now
    const failure = await lib(page, 'failure').catch(() => null); // errors raised before this round trip have arrived by now
    if (failure && !uncaught.length) uncaught.push(failure);
    const fresh = uncaught.slice(counted);
    counted = uncaught.length;
    return fresh;
  };
  const onLoad = await newErrors(0);
  if (onLoad.length) results.push({ viewport, step: 0, action: 'load', passed: false, uncaught: onLoad });
  let halted = onLoad.length > 0, checkFailed = false;
  for (const [i, step] of steps.entries()) {
    const entry = { viewport, step: i + 1, action: step.action, ...(step.selector && { selector: step.selector }), passed: false };
    results.push(entry);
    const check = assert[step.action];
    halted ||= checkFailed && !check;
    if (halted) { entry.detail = 'not run: an earlier step failed'; entry.skipped = true; continue; }
    running = i + 1;
    try {
      if (check) {
        const { ok, detail } = await check(step);
        Object.assign(entry, { passed: ok, detail });
      } else {
        if (FLOW_CHANGES.includes(step.action)) await remember(i);
        // The page may have failed on its own since the last step, and a broken page must not receive another action.
        entry.uncaught = await newErrors(0);
        if (!entry.uncaught.length) await perform(step);
        entry.passed = true;
      }
    } catch (e) {
      entry.detail = e.message.split('\n')[0];
      halted = !check;
    }
    const raised = [...(entry.uncaught || []), ...await newErrors(check ? 0 : 250)];
    delete entry.uncaught;
    if (raised.length) { Object.assign(entry, { passed: false, uncaught: raised }); halted = true; }
    checkFailed ||= !entry.passed;
  }
  return { results, consoleErrors, dialogs };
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
  const flow = opts.flow === null ? null : loadFlow(opts.flow, opts.surface);
  const full = opts.surface === 'full';
  const { chromium } = resolvePlaywright([process.cwd(), ...(sourceFile ? [path.dirname(sourceFile)] : [])], opts.playwrightDir, { allowSiblingProjects: true });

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
    const prepare = async (page, haltOnError = false) => {
      page.setDefaultTimeout(6000);
      await page.addInitScript(installPageLib, { cursorTag: CURSOR_TAG, keepOpen: Boolean(extensionDir), haltOnError });
    };
    const judge = createJudge(lab);
    /** Results outside the document that a click may cause. */
    const watchEffects = page => {
      const effects = [];
      page.on('popup', p => { effects.push('opened a tab'); p.close().catch(() => {}); });
      page.on('download', () => effects.push('started a download'));
      page.on('filechooser', () => effects.push('opened a file picker'));
      page.on('dialog', d => { effects.push('opened a dialog'); (d.type() === 'beforeunload' ? d.accept() : d.dismiss()).catch(() => {}); });
      return effects;
    };
    let motion = null;
    const shot = async page => {
      const from = Date.now() / 1000;
      await lib(page, 'freezeChrome', true);
      // Analyze and crop original pixels. Encode review copies only after timing-sensitive work.
      const buf = await page.screenshot({ caret: 'initial', type: 'png' });
      await lib(page, 'freezeChrome', false);
      if (motion && page === motion.page) motion.capture.mute(from, Date.now() / 1000);
      return buf;
    };

    /** The whole visit comes from its own untouched load. */
    const landingStills = async () => {
      const vpage = await browser.secondaryPage(primary, false);
      await prepare(vpage);
      vpage.on('pageerror', e => errors.push(e.message));
      vpage.on('console', msg => { if (msg.type() === 'error') consoleErrs.push(msg.text()); });
      await settle(vpage, url, 450);
      const audit = await lib(vpage, 'audit');
      const at = await lib(vpage, 'scroll');
      const tour = at && at.scrollHeight > primary.height * 1.5
        ? await tourPage(vpage, lab, shot, { prefix: 'stop', count: SHEET_TILES }) : null;
      const visit = full ? await captureVisit(vpage, lab, shot, { prefix: 'desktop', viewport: primary, openKey: 'open', tour }) : null;
      const occlusion = !full ? [] : tour ? tour.occlusion : await endingOcclusion(vpage);
      await vpage.close();
      return { audit, tour, visit, occlusion };
    };
    const openSecondary = async () => {
      const spage = await browser.secondaryPage(secondary, full);
      await prepare(spage);
      spage.on('pageerror', e => errors.push(`${secondaryName}: ${e.message}`));
      return spage;
    };
    const secondaryStills = async () => {
      const spage = await openSecondary();
      await settle(spage, url, 400);
      shots.secondary = await shot(spage);
      const audit = await lib(spage, 'audit');
      const done = { audit, themes: await captureThemes(spage, lab, shot, 'secondary') };
      if (full) {
        await spage.emulateMedia({ colorScheme: null });
        const at = await lib(spage, 'scroll');
        done.tour = at && at.scrollHeight > secondary.height * 1.5
          ? await tourPage(spage, lab, shot, { prefix: 'mstop', count: clamp(Math.ceil((at.scrollHeight / at.view) * 1.4), 3, SHEET_TILES) }) : null;
        done.visit = await captureVisit(spage, lab, shot, { prefix: 'mobile', viewport: secondary, openKey: 'secondary', tour: done.tour });
        done.occlusion = done.tour ? done.tour.occlusion : await endingOcclusion(spage);
      }
      await spage.close();
      return done;
    };
    const responsiveStills = async () => {
      if (!full) return null;
      const rpage = await browser.secondaryPage(NARROW, true);
      await prepare(rpage);
      rpage.on('pageerror', e => errors.push(`narrow: ${e.message}`));
      const { entry, ...checks } = await checkResponsive(rpage, url, shot);
      await rpage.close();
      shots.narrow = entry;
      return checks;
    };
    // A click can change what a server, or the shared profile of an extension, hands to every later load.
    // So everything that shows or measures the untouched page is finished before the first input.
    const shots = {};
    const [landing, second, responsive] = await Promise.all([landingStills(), secondaryStills(), responsiveStills()]);

    const page = await browser.primaryPage();
    await prepare(page);
    page.on('pageerror', e => errors.push(e.message));
    page.on('console', msg => { if (msg.type() === 'error') consoleErrs.push(msg.text()); });
    const effects = watchEffects(page);
    await settle(page, url, 450);
    await lib(page, 'observe', 'rest');
    const domHtml = sourceFile ? fs.readFileSync(sourceFile, 'utf8') : await page.content();
    shots.open = await shot(page);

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
    await Promise.all(['open', 'later'].map(k => lab.load(k, shots[k])));
    const openRest = { keys: ['open', 'later'], ambient: await judge.control(['open', 'later']) };

    await lib(page, 'installCursor');
    motion = { page, capture: await startMotionCapture(page, primary) };
    const take = () => shot(page);

    // Pointer hover sweep across hero/workspace
    const hover = await provoke(page, judge, take, {
      rest: openRest, waitMs: 200, effects,
      act: async () => {
        for (const [fx, fy] of [[0.20, 0.34], [0.40, 0.46], [0.62, 0.48], [0.76, 0.38]]) {
          await page.mouse.move(Math.round(primary.width * fx), Math.round(primary.height * fy), { steps: 6 });
          await page.waitForTimeout(75);
        }
      },
    });
    shots.hover = hover.shot;

    // Direct manipulation drag across primary interactive stage/canvas
    const drag = await lib(page, 'dragTarget');
    await page.mouse.move(drag.x, drag.y);
    await lib(page, 'settleFocus');
    let dragStart = 0, release = async () => {};
    const openModals = () => page.evaluate(() => document.querySelectorAll('dialog:modal').length).catch(() => 0);
    const modalsAtRest = await openModals();
    const dragged = await provoke(page, judge, take, {
      waitMs: 120, effects,
      act: async () => {
        dragStart = Date.now() / 1000;
        release = await pressAndMove(page, drag, false);
      },
    });
    const dragEnd = Date.now() / 1000;
    shots.drag = dragged.shot;
    await release();
    await page.waitForTimeout(240);
    // The drag can end as a click that opens a modal over every control. Escape is the reader's way out; a modal that refuses it still blocks.
    if (await openModals() > modalsAtRest) {
      await page.keyboard.press('Escape');
      await page.waitForTimeout(240);
    }

    // Full wheel scroll down and back up on whichever element really scrolls, before a click can swap the page.
    const scroller = await lib(page, 'refindScroller');
    const isLong = Boolean(scroller) && scroller.max > 160;
    let scrollFps = null, scrollDriver = null;
    if (scroller) {
      await lib(page, 'countFrames');
      scrollDriver = await wheelTo(page, 1, 0.4, 700, 2400);
      scrollFps = await lib(page, 'stopFrames');
      await wheelTo(page, -1, 0.2, 400, 1000);
    }

    // Primary interactive action click
    let actionStart = Date.now() / 1000;
    const action = await operateControls(page, judge, take, {
      limit: opts.requireInteractive ? MAX_CONTROLS : 1, gated: opts.requireInteractive, floor: dragged.result.ambientPixels, effects,
      onStart: () => { actionStart = Date.now() / 1000; },
    });
    const actionEnd = Date.now() / 1000;
    const actionClicked = action.tried.length ? action.tried.at(-1).control : null;
    shots.action = action.shot || await shot(page);

    let deepClickError = null;
    if (!isLong) {
      const btns = page.locator('button:visible');
      const cnt = await btns.count();
      if (cnt > 1) await btns.nth(Math.min(2, cnt - 1)).click({ timeout: 2000 }).catch(e => { deepClickError = e.message.split('\n')[0]; });
      await page.waitForTimeout(400);
      shots.deep = await shot(page);
    }
    const recording = await motion.capture.stop();
    motion = null;

    // Timing-sensitive capture is done, so encode, primary stills and the secondary viewport run together.
    const primaryStills = async () => {
      if (isLong) {
        await lib(page, 'scrollTo', Math.min(760, scroller.max));
        await page.waitForTimeout(250);
        shots.deep = await shot(page);
      }
      if (scroller) await lib(page, 'scrollTo', 0);
      const audit = await lib(page, 'audit');
      return { audit, themes: await captureThemes(page, lab, shot, 'primary') };
    };
    const mobileTaps = async () => {
      if (!full) return null;
      const spage = await openSecondary();
      const mobileEffects = watchEffects(spage);
      await settle(spage, url, 400);
      const action = await operateControls(spage, judge, () => shot(spage), {
        limit: opts.requireInteractive ? MAX_CONTROLS : 1, gated: opts.requireInteractive, touch: !extensionDir, effects: mobileEffects,
      });
      const overflowX = await lib(spage, 'overflowX');
      await spage.close();
      return { action, overflowX };
    };
    const flowRuns = async () => {
      if (!flow) return [];
      const at = async (viewport, size, touch) => {
        const fpage = await browser.secondaryPage(size, touch);
        await prepare(fpage, true);
        const run = await runFlow(fpage, url, flow.steps, { judge, shot, viewport, touch: touch && !extensionDir });
        await fpage.close();
        return run;
      };
      return Promise.all([at('primary', primary, false), ...(flow.mobile ? [at('mobile', { width: 390, height: 844 }, true)] : [])]);
    };
    const [video, first, taps, journeys] = await Promise.all([
      encodeMotion(recording, primary, out('motion.mp4')), primaryStills(), mobileTaps(), flowRuns()]);
    if (full) {
      second.action = taps.action;
      second.scrollOverflowX = Math.max(taps.overflowX, second.tour ? second.tour.overflowX : 0);
    }
    const stops = landing.tour ? landing.tour.stops : [];
    const shaderErrors = await page.evaluate(() => window.__uiProbe.shaderErrors);

    // Half the tiles show the drag and half the action, skipping the resting baseline between them.
    const half = SHEET_TILES / 2;
    const span = (from, to) => Array.from({ length: half }, (_, i) => from + ((to - from) * i) / (half - 1));
    const stripTimes = [...span(dragStart, dragEnd), ...span(actionStart, actionEnd)];
    const stripFrames = recording.frames.length ? framesAt(recording.frames, stripTimes) : [];
    await Promise.all([
      ...Object.entries(shots).map(([k, buf]) => lab.load(k, buf)),
      ...[...new Set(stripFrames)].map(i => lab.load(`frame${i}`, recording.frames[i].data)),
    ]);
    const stills = {};
    for (const [key, buf] of Object.entries(shots)) {
      if (key === 'later' || key === 'narrow') continue;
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
    // The primary page is judged as it lands and again after the click.
    const merged = (key, ...audits) => [...new Set(audits.flatMap(a => a[key]))];
    const selfClipped = merged('selfClipped', landing.audit, first.audit, second.audit);
    const brokenImages = merged('brokenImages', landing.audit, first.audit), stubs = merged('stubs', landing.audit, first.audit);
    const overflow = [Math.max(landing.audit.overflowX, first.audit.overflowX), second.audit.overflowX];
    if (errors.length) blockers.push(`pageerror: ${[...new Set(errors)].join('; ')}`);
    if (consoleErrs.length) blockers.push(`console.error: ${[...new Set(consoleErrs)].join('; ')}`);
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
    const scrollOverflow = full && second.scrollOverflowX > Math.max(0, overflow[1]) ? second.scrollOverflowX : 0;
    if (scrollOverflow) blockers.push(`mobile ${secondary.width}px horizontal overflow while scrolling or after a tap: ${scrollOverflow}px`);
    const stickyOcclusion = full ? summarizeOcclusion([['desktop', landing.occlusion], ['mobile', second.occlusion]]
      .flatMap(([viewport, found]) => found.map(o => ({ viewport, ...o }))), Boolean(extensionDir)) : [];
    const hiding = stickyOcclusion.filter(o => o.severe);
    if (hiding.length) blockers.push(`fixed bar hides content (${hiding.length}): ${hiding.slice(0, 3).map(o => `${o.bar} ${o.severe}, over "${o.sample}" (${o.viewport})`).join(', ')}`);
    if (responsive) {
      const wide = responsive.breakpoints.filter(b => b.overflowX > 0 && b.width > NARROW.width);
      if (wide.length) blockers.push(`breakpoint horizontal overflow: ${wide.map(b => `${b.overflowX}px at ${b.width}px`).join(', ')}`);
      // A page that already overflows at 390px has one fault, not three.
      if (responsive.narrowOverflowX > 0 && overflow[1] <= 0) blockers.push(`narrow 320px horizontal overflow: ${responsive.narrowOverflowX}px`);
      if (Math.abs(responsive.fontReflow320.fontScale - FONT_SCALE) > 0.05) blockers.push(`font reflow not measured: the page kept its root font at ${responsive.fontReflow320.fontScale}x instead of ${FONT_SCALE}x`);
      if (responsive.fontReflow320.severe && overflow[1] <= 0) blockers.push(`320px at 150% font size horizontal overflow: ${responsive.fontReflow320.overflowX}px`);
    }
    const flowSteps = journeys.flatMap(j => j.results);
    const flowFailed = flowSteps.filter(f => !f.passed && !f.skipped);
    if (flowFailed.length) {
      blockers.push(`flow failed (${flowFailed.length}): ${flowFailed.slice(0, 4).map(f => `${f.viewport} step ${f.step} ${f.action}${f.uncaught ? ` uncaught ${f.uncaught[0]}` : `: ${f.detail}`}`).join('; ')}`);
    }
    // Moving a stage proves a page that has nothing to click. It never vouches for a button that was clicked and stayed dead.
    const moved = hover.result.responded || dragged.result.responded;
    const alive = action.responded || (action.tried.every(t => t.stage) && moved);
    const interaction = {
      responded: alive, hover: hover.result, drag: { target: drag.target, ...dragged.result }, controls: action.tried,
      ...(full && { mobile: { responded: second.action.responded, controls: second.action.tried } }),
    };
    if (opts.requireInteractive) {
      if (!alive) {
        blockers.push(action.tried.length ? `dead interaction: no response beyond ambient motion from ${deadList(action.tried)}`
          : 'dead interaction: no controls, and neither hover nor drag changed anything beyond ambient motion');
      } else if (full && second.action.tried.length && !second.action.responded) {
        blockers.push(`mobile dead interaction: no response beyond ambient motion from ${deadList(second.action.tried)}`);
      }
      if (landing.audit.canvases > 0 && fps < 20) blockers.push(`low GPU frame rate: ${fps} fps (< 20)`);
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
          { key: `frame${f}`, label: `${i < half ? 'DRAG' : 'ACTION'} +${Math.round((stripTimes[i] - (i < half ? dragStart : actionStart)) * 1000)}ms` })), perRow),
      }, review('motion_strip')));
    }
    if (stops.length) {
      sheets.push(lab.compose({
        title: `SCROLL: ${label}`,
        detail: `${landing.tour.scroller.element} ${landing.tour.scroller.scrollHeight}px | driver=${scrollDriver} | scrollFps=${scrollFps}`,
        rows: chunk(stops, perRow),
      }, review('scroll_sheet')));
    }
    const visitSheets = {};
    const skipped = {};
    if (full) {
      const visits = [landing.visit, second.visit];
      const scaleOf = v => (v.viewport.width > 700 ? 0.5 : 1);
      const tile = (v, t, text) => ({ ...t, scale: scaleOf(v), label: `${v.prefix.toUpperCase()} ${text}` });
      const add = (name, sheet) => { visitSheets[name] = review(name); sheets.push(lab.compose(sheet, review(name))); };
      add('entry', {
        title: `ENTRY: ${label}`, detail: 'y=0, before any scroll or input | phones at 1:1',
        rows: [[
          { key: 'open', scale: 0.6, label: `DESKTOP ${vp(primary)} (60%)` }, { key: 'secondary', label: `PHONE ${vp(secondary)} (1:1)` },
          { key: 'narrow', label: `NARROW ${vp(NARROW)} (1:1, ov=${responsive.narrowOverflowX}px)` },
        ]],
      });
      const middles = visits.filter(v => v.inside.length);
      if (middles.length) {
        add('inside', {
          title: `INSIDE: ${label}`, detail: 'middle of the page only, opening and closing screens excluded',
          rows: middles.flatMap(v => chunk(v.inside.map(t => tile(v, t, `y=${t.y} of ${v.scrollHeight}`)), v.viewport.width > 700 ? 2 : 4)),
        });
      } else skipped.inside = 'single-screen page: nothing between the opening and closing screens';
      if (visits.some(v => v.stops.length)) {
        const strips = await Promise.all(visits.flatMap(v => [0, 4].map(async levels => {
          const k = Math.min((v.viewport.width > 700 ? 280 : 140) / v.viewport.width, 1600 / v.stripHeight);
          const to = `${v.prefix}-values${levels}`;
          await lab.strip({
            to, levels, width: v.viewport.width, height: v.stripHeight, outW: Math.round(v.viewport.width * k), outH: Math.round(v.stripHeight * k),
            tiles: v.strip.map(({ key, y, inset }) => ({ key, y, inset })),
          });
          return { key: to, label: `${v.prefix.toUpperCase()} ${levels ? 'MASSES' : 'GRAY'}` };
        })));
        add('values', { title: `VALUES: ${label}`, detail: 'whole page as light and dark masses | look for repeated or empty bands', rows: [strips] });
      } else skipped.values = 'single-screen page: no vertical rhythm to compare';
      add('ending', {
        title: `ENDING: ${label}`, detail: 'last screen, with any fixed controls in place',
        rows: [visits.map(v => tile(v, { key: v.ending }, `END of ${v.scrollHeight}px`))],
      });
    }
    await Promise.all(sheets);

    const outputs = {
      sheet: review('sheet'),
      crop: out('crop.png'),
      ...stills,
      themesSheet: review('themes_sheet'),
      ...(stripFrames.length && { motionStrip: review('motion_strip') }),
      ...(stops.length && { scrollSheet: review('scroll_sheet') }),
      ...visitSheets,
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
      interaction,
      flow: flow && { passed: !flowFailed.length, mobile: flow.mobile, steps: flowSteps, consoleErrors: journeys.flatMap(j => j.consoleErrors), dialogs: journeys.flatMap(j => j.dialogs) },
      ...(full && {
        stickyOcclusion, breakpoints: responsive.breakpoints, breakpointsFound: responsive.breakpointsFound,
        narrowOverflowX: responsive.narrowOverflowX, fontReflow320: responsive.fontReflow320,
        mobileScrollOverflowX: second.scrollOverflowX, skippedSheets: skipped,
      }),
      desktopOverflowX: overflow[0],
      mobileOverflowX: overflow[1],
      secondaryOverflowX: overflow[1],
      scrollHeight: landing.audit.scrollHeight,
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
        ancestorClipped: merged('ancestorClipped', landing.audit, first.audit, second.audit).slice(0, 20),
        deepStateClickError: deepClickError,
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

module.exports = { resolvePlaywright };
if (require.main === module) {
  main().catch(err => {
    console.error('UI_LIVE_PROBE_ERROR:', err.message || err);
    process.exit(2);
  });
}
