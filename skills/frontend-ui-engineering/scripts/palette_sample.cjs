#!/usr/bin/env node
'use strict';
/**
 * Samples 1 to 8 local images (png, jpg, webp, avif) into a starting palette: quiet paper, readable ink, focal accent.
 *
 * Usage: node palette_sample.cjs <img1> [img2 ...] [--json] [--playwright-dir <dir>]
 *
 * Gives a light and a dark set and recommends the one closer to the images. `sampled` colors come straight from the
 * pixels; `derived` ones keep a sampled hue at a usable lightness. Ink always reaches 4.5:1 on its paper.
 * Accent contrast is reported as measured, and `accentText` is the same hue moved to 4.5:1 for small text.
 * Playwright is loaded only from --playwright-dir, PLAYWRIGHT_NODE_MODULES, the folders above this script, or a global
 * install. It is never taken from the images' folders, the working directory or other projects, because loading runs code.
 * Exit codes: 0 ok, 2 bad arguments or an unreadable image.
 */
const fs = require('node:fs');
const path = require('node:path');
const { resolvePlaywright } = require('./ui_live_probe.cjs');

const MIME = { '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp', '.avif': 'image/avif' };
const USAGE = 'Usage: node palette_sample.cjs <img1> [img2 ... up to 8] [--json] [--playwright-dir <dir>]';
const SIDE = 96;
const QUIET = 0.06, CHROMATIC = 0.07; // OKLab chroma

const linear = v => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
const gamma = v => (v <= 0.0031308 ? v * 12.92 : 1.055 * v ** (1 / 2.4) - 0.055);
function toLab(rgb) {
  const [r, g, b] = rgb.map(v => linear(v / 255));
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return [0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s, 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s];
}
function toRgb([L, a, b]) {
  const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3, m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3;
  const s = (L - 0.0894841775 * a - 1.291485548 * b) ** 3;
  return [4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s, -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s].map(v => Math.round(gamma(Math.min(1, Math.max(0, v))) * 255));
}
const hexOf = lab => '#' + toRgb(lab).map(v => v.toString(16).padStart(2, '0')).join('');
const luminance = lab => toRgb(lab).reduce((sum, v, i) => sum + linear(v / 255) * [0.2126, 0.7152, 0.0722][i], 0);
const contrast = (p, q) => { const [hi, lo] = [luminance(p), luminance(q)].sort((x, y) => y - x); return (hi + 0.05) / (lo + 0.05); };
const floor2 = n => Math.floor(n * 100) / 100; // never round 4.496 up to a pass
const chroma = ([, a, b]) => Math.hypot(a, b);
const tone = (lab, L, maxChroma) => { const k = Math.min(1, maxChroma / (chroma(lab) || 1)); return [L, lab[1] * k, lab[2] * k]; };

/** Groups every image's pixels into color families, each image weighing the same. `edge` marks background use. */
function cluster(images) {
  const bins = new Map();
  for (const { w, h, data } of images) {
    const solid = data.filter((_, i) => i % 4 === 3 && data[i] >= 128).length;
    if (!solid) throw new Error('image is fully transparent');
    for (let i = 0; i < data.length; i += 4) {
      if (data[i + 3] < 128) continue;
      const lab = toLab([data[i], data[i + 1], data[i + 2]]);
      const id = [lab[0] / 0.06, lab[1] / 0.03, lab[2] / 0.03].map(Math.round).join();
      const bin = bins.get(id) || { lab: [0, 0, 0], share: 0, edge: 0 };
      const x = (i / 4) % w, y = Math.floor(i / 4 / w), n = 1 / (solid * images.length);
      lab.forEach((v, c) => { bin.lab[c] = (bin.lab[c] * bin.share + v * n) / (bin.share + n); });
      bin.share += n;
      if (Math.min(x, w - 1 - x) < w * 0.12 || Math.min(y, h - 1 - y) < h * 0.12) bin.edge += n;
      bins.set(id, bin);
    }
  }
  const groups = [];
  for (const b of [...bins.values()].sort((p, q) => q.share - p.share)) {
    const near = groups.find(g => Math.hypot(...g.seed.map((v, c) => v - b.lab[c])) < 0.07);
    if (!near) { groups.push({ ...b, seed: b.lab }); continue; }
    near.lab = near.lab.map((v, c) => (v * near.share + b.lab[c] * b.share) / (near.share + b.share));
    near.share += b.share;
    near.edge += b.edge;
  }
  return groups;
}

function buildSet(groups, dark) {
  const best = (list, score) => list.reduce((top, g) => (!top || score(g) > score(top) ? g : top), null);
  const quiet = groups.filter(g => chroma(g.lab) < QUIET && g.share > 0.01);
  const surface = g => g.share + g.edge;
  const found = best(quiet.filter(g => (dark ? g.lab[0] <= 0.32 : g.lab[0] >= 0.85)), surface);
  const paper = found ? found.lab : tone((best(quiet, surface) || best(groups, surface)).lab, dark ? 0.2 : 0.965, dark ? 0.025 : 0.015);
  /** Walks lightness away from the paper until the pair is readable, and keeps the hue. */
  const readable = (lab, goal) => {
    let out = lab;
    for (let L = lab[0]; contrast(out, paper) < goal && L > 0 && L < 1;) { L = dark ? Math.min(1, L + 0.01) : Math.max(0, L - 0.01); out = [L, lab[1], lab[2]]; }
    return contrast(out, paper) >= goal ? out : [dark ? 1 : 0, 0, 0];
  };
  const inked = best(quiet.filter(g => contrast(g.lab, paper) >= 7), g => g.share);
  const ink = inked ? inked.lab : readable(tone(paper, dark ? 0.93 : 0.24, 0.02), 7);
  const focal = best(groups.filter(g => chroma(g.lab) >= CHROMATIC && g.share > 0.002), g => chroma(g.lab) * g.share ** 0.25 * Math.min(1, contrast(g.lab, paper) / 3));
  const accent = focal ? focal.lab : ink;
  return {
    paper: hexOf(paper), ink: hexOf(ink), accent: hexOf(accent), accentText: hexOf(readable(accent, 4.5)),
    source: { paper: found ? 'sampled' : 'derived', ink: inked ? 'sampled' : 'derived', accent: focal ? 'sampled' : 'ink fallback (no clear color)' },
    contrast: { ink: floor2(contrast(ink, paper)), accent: floor2(contrast(accent, paper)), accentText: floor2(contrast(readable(accent, 4.5), paper)) },
  };
}

async function readImages(files, playwrightDir) {
  const { chromium } = resolvePlaywright([], playwrightDir, { allowSiblingProjects: false });
  const browser = await chromium.launch({ channel: process.env.CHROME_CHANNEL || 'chrome' }).catch(() => chromium.launch());
  try {
    const page = await browser.newPage();
    const images = [];
    for (const file of files) {
      const url = `data:${MIME[path.extname(file).toLowerCase()]};base64,${fs.readFileSync(file).toString('base64')}`;
      const read = await page.evaluate(async ([src, side]) => {
        const im = new Image();
        im.src = src;
        try { await im.decode(); } catch { return null; }
        const k = Math.min(1, side / Math.max(im.width, im.height));
        const c = document.createElement('canvas');
        c.width = Math.max(1, Math.round(im.width * k)); c.height = Math.max(1, Math.round(im.height * k));
        const g = c.getContext('2d');
        g.imageSmoothingQuality = 'high';
        g.drawImage(im, 0, 0, c.width, c.height);
        return { width: im.width, height: im.height, w: c.width, h: c.height, data: [...g.getImageData(0, 0, c.width, c.height).data] };
      }, [url, SIDE]);
      if (!read) throw new Error(`Cannot decode image: ${file}`);
      images.push({ file, ...read });
    }
    return images;
  } finally {
    await browser.close();
  }
}

async function main(argv) {
  const files = [];
  let json = false, playwrightDir = null;
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--help' || argv[i] === '-h') {
      console.log(USAGE + '\nSamples light and dark paper, ink and accent colors with their contrast ratios.');
      return;
    }
    if (argv[i] === '--json') json = true;
    else if (argv[i] === '--playwright-dir') {
      if (!argv[i + 1]?.trim() || argv[i + 1].startsWith('-')) throw new Error(`--playwright-dir needs a value\n${USAGE}`);
      playwrightDir = argv[++i];
    } else if (argv[i].startsWith('-')) throw new Error(`Unknown option: ${argv[i]}\n${USAGE}`);
    else files.push(path.resolve(argv[i]));
  }
  if (!files.length || files.length > 8) throw new Error(USAGE);
  for (const f of files) {
    if (!fs.existsSync(f) || !fs.statSync(f).isFile()) throw new Error(`Image not found: ${f}`);
    if (!MIME[path.extname(f).toLowerCase()]) throw new Error(`Unsupported image type: ${f} (use png, jpg, webp or avif)`);
  }
  const images = await readImages(files, playwrightDir);
  const groups = cluster(images);
  const mean = list => list.reduce((sum, g) => sum.map((v, c) => v + g.lab[c] * g.share), [0, 0, 0]);
  const describe = lab => {
    const warmth = Number((lab[1] * 0.5 + lab[2]).toFixed(3)); // toward red and yellow is warm, toward blue is cool
    return { luminance: Number(luminance(lab).toFixed(3)), warmth, tone: `${lab[0] > 0.7 ? 'light' : lab[0] < 0.42 ? 'dark' : 'mid-tone'}, ${warmth > 0.012 ? 'warm' : warmth < -0.012 ? 'cool' : 'neutral'}` };
  };
  const overall = mean(groups);
  const light = buildSet(groups, false), dark = buildSet(groups, true);
  const mode = overall[0] >= 0.55 ? 'light' : 'dark';
  const pick = mode === 'light' ? light : dark;
  const result = {
    schema: 'palette-sample/v1', mode, ...pick, summary: describe(overall), light, dark,
    images: images.map(im => ({ file: path.basename(im.file), width: im.width, height: im.height, ...describe(mean(cluster([im]))) })),
    clusters: groups.sort((p, q) => q.share - p.share).slice(0, 8).map(g => ({ hex: hexOf(g.lab), share: Number(g.share.toFixed(3)), chroma: Number(chroma(g.lab).toFixed(3)) })),
  };
  if (json) { console.log(JSON.stringify(result, null, 2)); return; }
  const row = (name, hex, ratio, from) => `  ${name.padEnd(12)}${hex}  ${ratio ? `${ratio.toFixed(2)}:1 on paper`.padEnd(20) : ''.padEnd(20)}${from || ''}`;
  console.log(`${images.length} image(s): ${result.summary.tone} (luminance ${result.summary.luminance}). Recommended set: ${mode}.`);
  for (const [name, set] of [['LIGHT', light], ['DARK', dark]]) {
    console.log([`${name}${name.toLowerCase() === mode ? ' (recommended)' : ''}`, row('paper', set.paper, 0, set.source.paper), row('ink', set.ink, set.contrast.ink, set.source.ink),
      row('accent', set.accent, set.contrast.accent, set.source.accent), row('accent text', set.accentText, set.contrast.accentText)].join('\n'));
  }
}

main(process.argv.slice(2)).catch(err => {
  console.error('PALETTE_SAMPLE_ERROR:', err.message || err);
  process.exit(2);
});
