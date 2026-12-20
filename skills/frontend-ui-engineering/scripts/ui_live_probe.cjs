#!/usr/bin/env node
'use strict';
/**
 * Hardware-GPU 7-panel Live UI Probe & Anti-Shortcut Gate (zero native image deps).
 *
 * Works on local HTML files OR live http(s):// dev-server URLs. Captures:
 *   1. Open (t=0)  2. Hover sweep  3. Direct drag  4. Primary action
 *   5. Deep state  6. 1:1 center craft crop  7. Mobile 390x844
 * Stitches one clean labeled darkroom inspection sheet (`sheet.png`) + `telemetry.json`
 * directly via Chromium's Canvas (no `sharp` or Python dependency required).
 *
 * Usage:
 *   node ui_live_probe.cjs <index.html|http://url> <out-dir> [--strict]
 *     [--require-interactive] [--width 1440] [--height 960] [--playwright-dir <dir>]
 */
const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { createRequire } = require('node:module');
const { execSync } = require('node:child_process');

function parseArgs(argv) {
  const pos = [];
  const opts = {
    strict: false,
    requireInteractive: false,
    width: 1440,
    height: 960,
    playwrightDir: null,
  };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--strict') opts.strict = true;
    else if (a === '--require-interactive') opts.requireInteractive = true;
    else if (a === '--width' && argv[i + 1]) opts.width = parseInt(argv[++i], 10);
    else if (a === '--height' && argv[i + 1]) opts.height = parseInt(argv[++i], 10);
    else if (a === '--playwright-dir' && argv[i + 1]) opts.playwrightDir = argv[++i];
    else if (!a.startsWith('--')) pos.push(a);
  }
  if (pos.length < 2) {
    throw new Error('Usage: node ui_live_probe.cjs <index.html|url> <out-dir> [--strict] [--require-interactive]');
  }
  return { target: pos[0], outDir: path.resolve(pos[1]), opts };
}

function resolvePlaywright(targetArg, explicitDir) {
  const candidates = [];
  if (explicitDir) candidates.push(path.resolve(explicitDir));
  if (process.env.PLAYWRIGHT_NODE_MODULES) candidates.push(path.resolve(process.env.PLAYWRIGHT_NODE_MODULES));

  // Walk up from cwd and (if local file) target directory
  const walkParents = start => {
    let cur = path.resolve(start);
    for (let depth = 0; depth < 8; depth++) {
      candidates.push(cur);
      const parent = path.dirname(cur);
      if (parent === cur) break;
      cur = parent;
    }
  };
  walkParents(process.cwd());
  if (!/^https?:\/\//i.test(targetArg)) {
    const tp = path.resolve(targetArg);
    walkParents(fs.existsSync(tp) && fs.statSync(tp).isFile() ? path.dirname(tp) : tp);
  }

  // Global npm root + common user project node_modules fallback
  try {
    const gRoot = execSync('npm root -g', { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).trim();
    if (gRoot) candidates.push(gRoot, path.dirname(gRoot));
  } catch {}
  const homeProjects = path.join(process.env.USERPROFILE || process.env.HOME || '', 'Documents', 'Projects');
  if (fs.existsSync(homeProjects)) {
    try {
      for (const d of fs.readdirSync(homeProjects, { withFileTypes: true })) {
        if (d.isDirectory() && fs.existsSync(path.join(homeProjects, d.name, 'node_modules', 'playwright'))) {
          candidates.push(path.join(homeProjects, d.name));
        }
      }
    } catch {}
  }

  const seen = new Set();
  for (const dir of candidates) {
    const key = dir.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    for (const anchor of [path.join(dir, 'package.json'), path.join(dir, 'index.js')]) {
      try {
        const req = createRequire(anchor);
        return req('playwright');
      } catch {}
    }
    const direct = path.join(dir, 'playwright');
    if (fs.existsSync(direct)) {
      try { return require(direct); } catch {}
    }
  }
  throw new Error(
    'Playwright not found. Install locally (`npm i -D playwright`) or pass `--playwright-dir <dir>` / PLAYWRIGHT_NODE_MODULES.'
  );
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

async function computeDeltasAndComposeSheet(browser, buffers, meta, outDir) {
  const ctx = await browser.newContext({ viewport: { width: 1860, height: 1020 }, deviceScaleFactor: 1 });
  const page = await ctx.newPage();
  const b64 = Object.fromEntries(Object.entries(buffers).map(([k, buf]) => [k, buf.toString('base64')]));

  const result = await page.evaluate(async ({ b64, meta }) => {
    const loadImg = data => new Promise((res, rej) => {
      const im = new Image();
      im.onload = () => res(im);
      im.onerror = rej;
      im.src = 'data:image/png;base64,' + data;
    });
    const imgs = {};
    for (const [k, v] of Object.entries(b64)) imgs[k] = await loadImg(v);

    const diffImgs = (imA, imB) => {
      const w = Math.min(imA.width, imB.width, 720);
      const h = Math.round(w * imA.height / Math.max(imA.width, 1));
      const c1 = document.createElement('canvas'); c1.width = w; c1.height = h;
      const c2 = document.createElement('canvas'); c2.width = w; c2.height = h;
      const x1 = c1.getContext('2d'); x1.drawImage(imA, 0, 0, w, h);
      const x2 = c2.getContext('2d'); x2.drawImage(imB, 0, 0, w, h);
      const d1 = x1.getImageData(0, 0, w, h).data;
      const d2 = x2.getImageData(0, 0, w, h).data;
      let changed = 0;
      for (let i = 0; i < d1.length; i += 4) {
        if (Math.abs(d1[i] - d2[i]) + Math.abs(d1[i + 1] - d2[i + 1]) + Math.abs(d1[i + 2] - d2[i + 2]) > 36) changed++;
      }
      // Scale pixel count back to full capture area for parity with native resolution telemetry
      const areaScale = (imA.width * imA.height) / Math.max(w * h, 1);
      return Math.round(changed * areaScale);
    };

    const ambientDelta = diffImgs(imgs.open, imgs.later);
    const hoverDelta = diffImgs(imgs.later, imgs.hover);
    const dragDelta = diffImgs(imgs.hover, imgs.drag);
    const actionDelta = diffImgs(imgs.open, imgs.action);

    // 1:1 native center craft crop (720x480 from open)
    const cw = Math.min(720, imgs.open.width);
    const ch = Math.min(480, imgs.open.height);
    const cx = Math.max(0, Math.round((imgs.open.width - cw) / 2));
    const cy = Math.max(0, Math.round((imgs.open.height - ch) * 0.46));
    const cropCv = document.createElement('canvas');
    cropCv.width = cw; cropCv.height = ch;
    cropCv.getContext('2d').drawImage(imgs.open, cx, cy, cw, ch, 0, 0, cw, ch);
    const cropPng = cropCv.toDataURL('image/png').split(',')[1];

    // Compose crisp 7-panel darkroom inspection sheet (3x2 desktop/states + mobile right rail + HUD header)
    const pad = 12, hdrH = 62, barH = 26, tileW = 460, tileH = 307, mobW = 306;
    const gridW = pad * 4 + tileW * 3;
    const mobH = pad + tileH * 2 + barH * 2;
    const sheetW = gridW + mobW + pad;
    const sheetH = hdrH + pad * 2 + (tileH + barH) * 2 + pad;
    const cv = document.createElement('canvas');
    cv.width = sheetW; cv.height = sheetH;
    const g = cv.getContext('2d');

    g.fillStyle = '#0f1218';
    g.fillRect(0, 0, sheetW, sheetH);

    // Top telemetry HUD bar
    g.fillStyle = '#151a24';
    g.fillRect(0, 0, sheetW, hdrH);
    g.fillStyle = '#273142';
    g.fillRect(0, hdrH - 2, sheetW, 2);

    const passed = meta.blockingCount === 0;
    g.fillStyle = passed ? '#16a34a' : '#dc2626';
    g.fillRect(sheetW - 156, 14, 140, 34);
    g.fillStyle = '#ffffff';
    g.font = '700 15px system-ui, Segoe UI, sans-serif';
    g.fillText(passed ? 'PROBE PASS' : `FAIL (${meta.blockingCount})`, sheetW - 140, 36);

    g.fillStyle = '#f1f5f9';
    g.font = '700 17px system-ui, Segoe UI, sans-serif';
    g.fillText(`UI LIVE GPU PROBE  —  ${meta.label}`, 16, 26);
    g.fillStyle = '#94a3b8';
    g.font = '500 13px Consolas, monospace';
    g.fillText(
      `FPS=${meta.fps}  |  ambient=${ambientDelta}  hover=${hoverDelta}  drag=${dragDelta}  action=${actionDelta}  |  overflow=${meta.desktopOverflowX}/${meta.mobileOverflowX}px  |  errs=${meta.errCount}  |  tech=[${meta.techniques.join(',')}]`,
      16, 48
    );

    const tiles = [
      ['1. OPEN (t = 0)', imgs.open],
      [`2. HOVER SWEEP (d=${hoverDelta})`, imgs.hover],
      [`3. DIRECT DRAG (d=${dragDelta})`, imgs.drag],
      [`4. PRIMARY ACTION (d=${actionDelta})`, imgs.action],
      ['5. DEEP STATE', imgs.deep],
      ['6. 1:1 CENTER CRAFT CROP', cropCv],
    ];
    for (let i = 0; i < tiles.length; i++) {
      const col = i % 3, row = Math.floor(i / 3);
      const x = pad + col * (tileW + pad);
      const y = hdrH + pad + row * (tileH + barH + pad);
      g.fillStyle = '#1b2230';
      g.fillRect(x, y, tileW, barH);
      g.fillStyle = '#cbd5e1';
      g.font = '600 12px Consolas, monospace';
      g.fillText(tiles[i][0], x + 8, y + 17);
      g.drawImage(tiles[i][1], x, y + barH, tileW, tileH);
      g.strokeStyle = '#334155';
      g.strokeRect(x + 0.5, y + 0.5, tileW - 1, tileH + barH - 1);
    }

    // Panel 7: Mobile 390x844 full portrait rail
    const mx = gridW;
    const my = hdrH + pad;
    const mDrawH = (tileH + barH) * 2 + pad - barH;
    g.fillStyle = '#1b2230';
    g.fillRect(mx, my, mobW, barH);
    g.fillStyle = '#cbd5e1';
    g.font = '600 12px Consolas, monospace';
    g.fillText(`7. MOBILE 390x844 (ov=${meta.mobileOverflowX}px)`, mx + 8, my + 17);
    g.drawImage(imgs.mobile, mx, my + barH, mobW, mDrawH);
    g.strokeStyle = '#334155';
    g.strokeRect(mx + 0.5, my + 0.5, mobW - 1, mDrawH + barH - 1);

    const sheetPng = cv.toDataURL('image/png').split(',')[1];
    return { ambientDelta, hoverDelta, dragDelta, actionDelta, cropPng, sheetPng };
  }, { b64, meta });

  await ctx.close();
  fs.writeFileSync(path.join(outDir, 'crop.png'), Buffer.from(result.cropPng, 'base64'));
  fs.writeFileSync(path.join(outDir, 'sheet.png'), Buffer.from(result.sheetPng, 'base64'));
  return {
    ambientDelta: result.ambientDelta,
    hoverDelta: result.hoverDelta,
    dragDelta: result.dragDelta,
    actionDelta: result.actionDelta,
  };
}

async function main() {
  const { target, outDir, opts } = parseArgs(process.argv.slice(2));
  fs.mkdirSync(outDir, { recursive: true });

  const isUrl = /^https?:\/\//i.test(target);
  const resolvedPath = isUrl ? null : path.resolve(target);
  if (resolvedPath && !fs.existsSync(resolvedPath)) {
    throw new Error(`Target file not found: ${resolvedPath}`);
  }
  const url = isUrl ? target : pathToFileURL(resolvedPath).href;
  const label = isUrl ? target : path.basename(path.dirname(resolvedPath)) + '/' + path.basename(resolvedPath);
  const srcText = resolvedPath ? fs.readFileSync(resolvedPath, 'utf8') : '';

  const { chromium } = resolvePlaywright(target, opts.playwrightDir);
  const launchOpts = { args: ['--enable-webgl', '--ignore-gpu-blocklist'] };
  let browser;
  try {
    browser = await chromium.launch({ ...launchOpts, channel: process.env.CHROME_CHANNEL || 'chrome' });
  } catch {
    browser = await chromium.launch(launchOpts);
  }

  const errors = [];
  const consoleErrs = [];
  const shaderErrors = [];

  try {
    const ctx = await browser.newContext({
      viewport: { width: opts.width, height: opts.height },
      deviceScaleFactor: 1,
      reducedMotion: 'no-preference',
    });
    await ctx.addInitScript(() => {
      window.__shaderErrors = [];
      const patch = proto => {
        if (!proto || !proto.compileShader) return;
        const origCompile = proto.compileShader;
        proto.compileShader = function (s) {
          origCompile.call(this, s);
          if (!this.getShaderParameter(s, this.COMPILE_STATUS)) {
            window.__shaderErrors.push('SHADER: ' + (this.getShaderInfoLog(s) || 'compile failed'));
          }
        };
        const origLink = proto.linkProgram;
        proto.linkProgram = function (p) {
          origLink.call(this, p);
          if (!this.getProgramParameter(p, this.LINK_STATUS)) {
            window.__shaderErrors.push('PROGRAM: ' + (this.getProgramInfoLog(p) || 'link failed'));
          }
        };
      };
      if (window.WebGL2RenderingContext) patch(WebGL2RenderingContext.prototype);
      if (window.WebGLRenderingContext) patch(WebGLRenderingContext.prototype);
    });

    const page = await ctx.newPage();
    page.setDefaultTimeout(6000);
    page.on('pageerror', e => errors.push(e.message));
    page.on('console', msg => { if (msg.type() === 'error') consoleErrs.push(msg.text()); });

    await page.goto(url, { waitUntil: 'load', timeout: 20000 });
    await page.evaluate(() => document.fonts.ready);
    await page.waitForTimeout(450);

    const domHtml = srcText || (await page.content());
    const bufOpen = await page.screenshot({ path: path.join(outDir, 'open.png') });

    // Measure live FPS + ambient delta over 650ms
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
    const bufLater = await page.screenshot();

    // Pointer hover sweep across hero/workspace
    for (const [fx, fy] of [[0.20, 0.34], [0.40, 0.46], [0.62, 0.48], [0.76, 0.38]]) {
      await page.mouse.move(Math.round(opts.width * fx), Math.round(opts.height * fy), { steps: 6 });
      await page.waitForTimeout(75);
    }
    await page.waitForTimeout(200);
    const bufHover = await page.screenshot({ path: path.join(outDir, 'hover.png') });

    // Direct manipulation drag across primary interactive stage/canvas
    const dragTarget = await page.evaluate(() => {
      const cands = [...document.querySelectorAll('[data-draggable], [draggable="true"], canvas, svg, main')];
      for (const el of cands) {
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
      return { x: Math.round(window.innerWidth * 0.5), y: Math.round(window.innerHeight * 0.5), dx: 180, dy: -70 };
    });
    await page.mouse.move(dragTarget.x, dragTarget.y);
    await page.mouse.down();
    await page.mouse.move(dragTarget.x + dragTarget.dx, dragTarget.y + dragTarget.dy, { steps: 14 });
    await page.waitForTimeout(120);
    const bufDrag = await page.screenshot({ path: path.join(outDir, 'drag.png') });
    await page.mouse.up();
    await page.waitForTimeout(240);

    // Primary interactive action click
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
    const bufAction = await page.screenshot({ path: path.join(outDir, 'action.png') });

    // Audit DOM health, broken images, overflow, and placeholder stub copy
    const domAudit = await page.evaluate(() => {
      const text = (document.body && document.body.innerText) || '';
      const stubRe = /\b(lorem ipsum|todo|fixme|placeholder|insert copy here)\b/gi;
      const stubs = [...new Set((text.match(stubRe) || []).map(s => s.toLowerCase()))];
      const brokenImages = [...document.querySelectorAll('img')]
        .filter(im => im.complete && im.naturalWidth === 0)
        .map(im => im.getAttribute('src') || '(img)');
      return {
        scrollHeight: document.documentElement.scrollHeight,
        clientHeight: document.documentElement.clientHeight,
        overflowX: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        brokenImages,
        stubs,
        canvases: document.querySelectorAll('canvas').length,
      };
    });

    // Deep view (scroll down if scrollable, else click secondary tab/control)
    if (domAudit.scrollHeight > domAudit.clientHeight + 160) {
      await page.evaluate(() => window.scrollTo(0, Math.min(760, document.documentElement.scrollHeight - window.innerHeight)));
      await page.waitForTimeout(400);
    } else {
      const btns = page.locator('button:visible');
      const cnt = await btns.count();
      if (cnt > 1) {
        await btns.nth(Math.min(2, cnt - 1)).click({ timeout: 2000 }).catch(() => {});
        await page.waitForTimeout(400);
      }
    }
    const bufDeep = await page.screenshot({ path: path.join(outDir, 'deep.png') });
    shaderErrors.push(...(await page.evaluate(() => window.__shaderErrors || [])));
    await ctx.close();

    // Mobile 390x844 capture
    const mctx = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, reducedMotion: 'no-preference' });
    const mpage = await mctx.newPage();
    mpage.on('pageerror', e => errors.push('mobile: ' + e.message));
    await mpage.goto(url, { waitUntil: 'load', timeout: 20000 });
    await mpage.evaluate(() => document.fonts.ready);
    await mpage.waitForTimeout(400);
    const mobileOverflowX = await mpage.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    const bufMobile = await mpage.screenshot({ path: path.join(outDir, 'mobile.png') });
    await mctx.close();

    // Evaluate deterministic anti-shortcut blockers
    const techniques = scanTechniques(domHtml);
    const blockers = [];
    if (errors.length) blockers.push(`pageerror: ${errors.join('; ')}`);
    if (consoleErrs.length) blockers.push(`console.error: ${consoleErrs.join('; ')}`);
    if (shaderErrors.length) blockers.push(`webgl shader error: ${shaderErrors.join('; ')}`);
    if (domAudit.overflowX > 0) blockers.push(`desktop horizontal overflow: ${domAudit.overflowX}px`);
    if (mobileOverflowX > 0) blockers.push(`mobile 390px horizontal overflow: ${mobileOverflowX}px`);
    if (domAudit.brokenImages.length) blockers.push(`broken images (${domAudit.brokenImages.length}): ${domAudit.brokenImages.slice(0, 3).join(', ')}`);
    if (domAudit.stubs.length) blockers.push(`placeholder/stub text visible: ${domAudit.stubs.join(', ')}`);

    // First compute pixel deltas & verify interactive response if --require-interactive
    const prelimMeta = {
      label,
      fps,
      desktopOverflowX: domAudit.overflowX,
      mobileOverflowX,
      errCount: errors.length + consoleErrs.length + shaderErrors.length,
      techniques,
      blockingCount: blockers.length,
    };
    const deltas = await computeDeltasAndComposeSheet(
      browser,
      { open: bufOpen, later: bufLater, hover: bufHover, drag: bufDrag, action: bufAction, deep: bufDeep, mobile: bufMobile },
      prelimMeta,
      outDir
    );

    if (opts.requireInteractive) {
      const totalInteraction = deltas.hoverDelta + deltas.dragDelta + deltas.actionDelta;
      if (totalInteraction === 0) blockers.push('dead interaction: hoverDelta + dragDelta + actionDelta == 0');
      if (domAudit.canvases > 0 && fps < 20) blockers.push(`low GPU frame rate: ${fps} fps (< 20)`);
      if (blockers.length !== prelimMeta.blockingCount) {
        await computeDeltasAndComposeSheet(
          browser,
          { open: bufOpen, later: bufLater, hover: bufHover, drag: bufDrag, action: bufAction, deep: bufDeep, mobile: bufMobile },
          { ...prelimMeta, blockingCount: blockers.length },
          outDir
        );
      }
    }

    const telemetry = {
      schema: 'ui-live-probe/v1',
      target: url,
      passed: blockers.length === 0,
      blockingCount: blockers.length,
      blockers,
      bytes: Buffer.byteLength(domHtml, 'utf8'),
      techniques,
      fps,
      ...deltas,
      actionClicked,
      desktopOverflowX: domAudit.overflowX,
      mobileOverflowX,
      scrollHeight: domAudit.scrollHeight,
      brokenImages: domAudit.brokenImages,
      stubs: domAudit.stubs,
      errors,
      consoleErrs,
      shaderErrors,
      outputs: {
        sheet: path.join(outDir, 'sheet.png'),
        crop: path.join(outDir, 'crop.png'),
        mobile: path.join(outDir, 'mobile.png'),
        telemetry: path.join(outDir, 'telemetry.json'),
      },
    };
    fs.writeFileSync(path.join(outDir, 'telemetry.json'), JSON.stringify(telemetry, null, 2) + '\n');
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
