#!/usr/bin/env node
'use strict';
/**
 * Live Web Audio PCM Probe, DSP Telemetry & Spectrogram Sheet Generator (zero native deps).
 *
 * Works on local HTML files OR live http(s):// dev-server URLs. Transparently taps
 * AudioNode.prototype.connect -> destination via Web Audio in headless Chromium,
 * triggers realistic interactions (or calls window.__audioAudition if exposed), and outputs:
 *   - audition.wav           (48kHz 16-bit stereo PCM, directly listenable by humans & multimodal critics)
 *   - audio_sheet.png        (waveform, log-frequency spectrogram, 1:1 transient zoom, active spectrum)
 *   - audio_telemetry.json   (objective DSP metrics, node inventory, and --strict pass/fail blockers)
 *
 * Usage:
 *   node ui_audio_probe.cjs <index.html|http://url> <out-dir> [--strict] [--playwright-dir <dir>]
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
    playwrightDir: null,
    width: 1280,
    height: 800,
    tailMs: 850,
  };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--strict') opts.strict = true;
    else if (a === '--playwright-dir' && argv[i + 1]) opts.playwrightDir = argv[++i];
    else if (a === '--tail-ms' && argv[i + 1]) opts.tailMs = parseInt(argv[++i], 10);
    else if (!a.startsWith('--')) pos.push(a);
  }
  if (pos.length < 2) {
    throw new Error('Usage: node ui_audio_probe.cjs <index.html|url> <out-dir> [--strict]');
  }
  return { target: pos[0], outDir: path.resolve(pos[1]), opts };
}

function resolvePlaywright(targetArg, explicitDir) {
  const candidates = [];
  if (explicitDir) candidates.push(path.resolve(explicitDir));
  if (process.env.PLAYWRIGHT_NODE_MODULES) candidates.push(path.resolve(process.env.PLAYWRIGHT_NODE_MODULES));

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
        const mod = req('playwright');
        if (mod && mod.chromium) return mod;
      } catch {}
    }
  }
  try {
    const mod = require('playwright');
    if (mod && mod.chromium) return mod;
  } catch {}
  throw new Error('Could not resolve "playwright". Install it or pass --playwright-dir <dir>.');
}

async function launchBrowser(chromium) {
  const args = [
    '--autoplay-policy=no-user-gesture-required',
    '--enable-webgl',
    '--ignore-gpu-blocklist',
    '--use-gl=angle',
  ];
  for (const channel of ['chrome', 'msedge', undefined]) {
    try {
      return await chromium.launch({ ...(channel ? { channel } : {}), headless: true, args });
    } catch {}
  }
  throw new Error('Failed to launch Chromium/Chrome/Edge.');
}

// Pure-JS radix-2 Cooley-Tukey FFT (in-place)
function fftRadix2(re, im) {
  const n = re.length;
  for (let i = 1, j = 0; i < n; i++) {
    let bit = n >> 1;
    for (; j & bit; bit >>= 1) j ^= bit;
    j ^= bit;
    if (i < j) {
      let t = re[i]; re[i] = re[j]; re[j] = t;
      t = im[i]; im[i] = im[j]; im[j] = t;
    }
  }
  for (let len = 2; len <= n; len <<= 1) {
    const half = len >> 1;
    const ang = (-2 * Math.PI) / len;
    const wRe = Math.cos(ang);
    const wIm = Math.sin(ang);
    for (let i = 0; i < n; i += len) {
      let curRe = 1, curIm = 0;
      for (let j = 0; j < half; j++) {
        const uRe = re[i + j], uIm = im[i + j];
        const vRe = re[i + j + half] * curRe - im[i + j + half] * curIm;
        const vIm = re[i + j + half] * curIm + im[i + j + half] * curRe;
        re[i + j] = uRe + vRe;
        im[i + j] = uIm + vIm;
        re[i + j + half] = uRe - vRe;
        im[i + j + half] = uIm - vIm;
        const nRe = curRe * wRe - curIm * wIm;
        curIm = curRe * wIm + curIm * wRe;
        curRe = nRe;
      }
    }
  }
}

function writeStereoWav16(outPath, left, right, sampleRate) {
  const numSamples = left.length;
  const numChannels = 2;
  const bitsPerSample = 16;
  const byteRate = sampleRate * numChannels * (bitsPerSample / 8);
  const blockAlign = numChannels * (bitsPerSample / 8);
  const dataSize = numSamples * blockAlign;
  const buf = Buffer.allocUnsafe(44 + dataSize);

  buf.write('RIFF', 0);
  buf.writeUInt32LE(36 + dataSize, 4);
  buf.write('WAVE', 8);
  buf.write('fmt ', 12);
  buf.writeUInt32LE(16, 16);
  buf.writeUInt16LE(1, 20); // PCM
  buf.writeUInt16LE(numChannels, 22);
  buf.writeUInt32LE(sampleRate, 24);
  buf.writeUInt32LE(byteRate, 28);
  buf.writeUInt16LE(blockAlign, 32);
  buf.writeUInt16LE(bitsPerSample, 34);
  buf.write('data', 36);
  buf.writeUInt32LE(dataSize, 40);

  let off = 44;
  for (let i = 0; i < numSamples; i++) {
    const l = Math.max(-1, Math.min(1, Number.isFinite(left[i]) ? left[i] : 0));
    const r = Math.max(-1, Math.min(1, Number.isFinite(right[i]) ? right[i] : 0));
    buf.writeInt16LE(l < 0 ? Math.round(l * 32768) : Math.round(l * 32767), off);
    buf.writeInt16LE(r < 0 ? Math.round(r * 32768) : Math.round(r * 32767), off + 2);
    off += 4;
  }
  fs.writeFileSync(outPath, buf);
}

function analyzeAudio(left, right, sampleRate, events) {
  const n = left.length;
  if (n === 0) {
    return {
      durationSec: 0, sampleRate, samples: 0, peakLinear: 0, peakDbfs: -120,
      rmsDbfs: -120, crestDb: 0, dcOffsetL: 0, dcOffsetR: 0, maxDcOffset: 0,
      clippedSamples: 0, nanSamples: 0, popDiscontinuities: 0, stereoWidth: 0,
      spectralCentroidHz: 0, spectralRolloff85Hz: 0, spectralFlatness: 0,
      bandEnergy: { low: 0, mid: 0, high: 0 }, repeatVariationPct: null,
      loudestSampleIdx: 0, specFrames: [], meanSpectrumDb: [],
    };
  }

  let peak = 0, sumSqL = 0, sumSqR = 0, sumL = 0, sumR = 0;
  let sumMidSq = 0, sumSideSq = 0;
  let clippedSamples = 0, nanSamples = 0, popDiscontinuities = 0;
  let loudestSampleIdx = 0;

  // Running silence tracker for click/pop detection
  let prevMono = 0;
  let quietRun = 0;
  let popCooldown = 0;

  for (let i = 0; i < n; i++) {
    const lRaw = left[i], rRaw = right[i];
    if (!Number.isFinite(lRaw) || !Number.isFinite(rRaw)) {
      nanSamples++;
      continue;
    }
    const al = Math.abs(lRaw), ar = Math.abs(rRaw);
    const aMax = al > ar ? al : ar;
    if (aMax > peak) { peak = aMax; loudestSampleIdx = i; }
    if (al >= 0.999 || ar >= 0.999) clippedSamples++;
    sumL += lRaw; sumR += rRaw;
    sumSqL += lRaw * lRaw; sumSqR += rRaw * rRaw;
    const mid = 0.5 * (lRaw + rRaw);
    const side = 0.5 * (lRaw - rRaw);
    sumMidSq += mid * mid;
    sumSideSq += side * side;

    // Detect raw step discontinuity emerging from silence (>0.35 instant jump after >64 quiet samples)
    const step = Math.abs(mid - prevMono);
    if (popCooldown > 0) popCooldown--;
    if (quietRun > 64 && step > 0.35 && popCooldown === 0) {
      popDiscontinuities++;
      popCooldown = Math.floor(sampleRate * 0.05);
    }
    if (Math.abs(mid) < 0.002) quietRun++;
    else quietRun = 0;
    prevMono = mid;
  }

  const rms = Math.sqrt((sumSqL + sumSqR) / (2 * n));
  const peakDbfs = peak > 1e-9 ? 20 * Math.log10(peak) : -120;
  const rmsDbfs = rms > 1e-9 ? 20 * Math.log10(rms) : -120;
  const crestDb = peak > 1e-9 && rms > 1e-9 ? peakDbfs - rmsDbfs : 0;
  const dcOffsetL = sumL / n;
  const dcOffsetR = sumR / n;
  const maxDcOffset = Math.max(Math.abs(dcOffsetL), Math.abs(dcOffsetR));
  const rmsMid = Math.sqrt(sumMidSq / n);
  const rmsSide = Math.sqrt(sumSideSq / n);
  const stereoWidth = rmsMid > 1e-7 ? Math.min(1, rmsSide / rmsMid) : 0;

  // STFT for spectrogram + spectral descriptors
  const fftSize = 2048;
  const bins = fftSize / 2;
  const hann = new Float32Array(fftSize);
  for (let i = 0; i < fftSize; i++) hann[i] = 0.5 * (1 - Math.cos((2 * Math.PI * i) / (fftSize - 1)));

  const maxFrames = 320;
  const hop = Math.max(256, Math.floor(Math.max(1, n - fftSize) / maxFrames));
  const specFrames = [];
  const accumMag = new Float64Array(bins);
  let activeFrames = 0;

  const re = new Float64Array(fftSize);
  const im = new Float64Array(fftSize);
  const logBins = 96;
  const fMin = 40;
  const fMax = Math.min(16000, sampleRate * 0.48);

  for (let start = 0; start + fftSize <= n; start += hop) {
    let frameSq = 0;
    for (let j = 0; j < fftSize; j++) {
      const m = 0.5 * (left[start + j] + right[start + j]);
      frameSq += m * m;
      re[j] = m * hann[j];
      im[j] = 0;
    }
    const frameRms = Math.sqrt(frameSq / fftSize);
    fftRadix2(re, im);

    // Downsample to log-frequency bins for crisp visualization
    const col = new Float32Array(logBins);
    const scale = 2 / (fftSize * 0.5);
    for (let b = 0; b < logBins; b++) {
      const f0 = fMin * Math.pow(fMax / fMin, b / logBins);
      const f1 = fMin * Math.pow(fMax / fMin, (b + 1) / logBins);
      const k0 = Math.max(1, Math.floor((f0 * fftSize) / sampleRate));
      const k1 = Math.min(bins - 1, Math.max(k0, Math.ceil((f1 * fftSize) / sampleRate)));
      let magMax = 0;
      for (let k = k0; k <= k1; k++) {
        const mag = Math.hypot(re[k], im[k]) * scale;
        if (mag > magMax) magMax = mag;
      }
      col[b] = magMax > 1e-6 ? 20 * Math.log10(magMax) : -120;
    }
    specFrames.push(Array.from(col));

    if (frameRms > Math.max(0.002, rms * 0.25)) {
      activeFrames++;
      for (let k = 1; k < bins; k++) {
        accumMag[k] += Math.hypot(re[k], im[k]) * scale;
      }
    }
  }

  // Spectral descriptors over active frames
  let numCentroid = 0, denCentroid = 0, totalEnergy = 0;
  let lowE = 0, midE = 0, highE = 0;
  let logSum = 0, geoCount = 0;
  const meanMag = new Float64Array(bins);
  if (activeFrames > 0) {
    for (let k = 1; k < bins; k++) {
      const m = accumMag[k] / activeFrames;
      meanMag[k] = m;
      const f = (k * sampleRate) / fftSize;
      const e = m * m;
      numCentroid += f * m;
      denCentroid += m;
      totalEnergy += e;
      if (f < 250) lowE += e;
      else if (f < 2500) midE += e;
      else highE += e;
      if (f >= 40 && f <= fMax) {
        logSum += Math.log(m + 1e-9);
        geoCount++;
      }
    }
  }
  const spectralCentroidHz = denCentroid > 1e-9 ? numCentroid / denCentroid : 0;
  let cumE = 0, spectralRolloff85Hz = 0;
  for (let k = 1; k < bins; k++) {
    cumE += meanMag[k] * meanMag[k];
    if (totalEnergy > 0 && cumE >= totalEnergy * 0.85) {
      spectralRolloff85Hz = (k * sampleRate) / fftSize;
      break;
    }
  }
  const arithMean = geoCount > 0 ? denCentroid / geoCount : 0;
  const geomMean = geoCount > 0 ? Math.exp(logSum / geoCount) : 0;
  const spectralFlatness = arithMean > 1e-9 ? Math.min(1, geomMean / arithMean) : 0;

  // Log-binned mean spectrum curve for plotting
  const meanSpectrumDb = [];
  for (let b = 0; b < logBins; b++) {
    const f0 = fMin * Math.pow(fMax / fMin, b / logBins);
    const f1 = fMin * Math.pow(fMax / fMin, (b + 1) / logBins);
    const k0 = Math.max(1, Math.floor((f0 * fftSize) / sampleRate));
    const k1 = Math.min(bins - 1, Math.max(k0, Math.ceil((f1 * fftSize) / sampleRate)));
    let magMax = 0;
    for (let k = k0; k <= k1; k++) if (meanMag[k] > magMax) magMax = meanMag[k];
    meanSpectrumDb.push(magMax > 1e-6 ? 20 * Math.log10(magMax) : -100);
  }

  // Round-robin variation across REPEAT events (onset-aligned normalized spectral/envelope difference)
  const repeatEvents = events.filter(e => /^HIT\s*[1-3]$/i.test(e.label));
  let repeatVariationPct = null;
  if (repeatEvents.length >= 2) {
    const winLen = Math.min(Math.floor(sampleRate * 0.14), 8192);
    const extractEnv = (sampleIdx) => {
      const searchEnd = Math.min(n - winLen, sampleIdx + Math.floor(sampleRate * 0.12));
      if (searchEnd <= sampleIdx) return null;
      // Align to first onset crossing 15% of local peak
      let locPeak = 0;
      for (let i = sampleIdx; i < searchEnd; i++) {
        const a = Math.abs(left[i]);
        if (a > locPeak) locPeak = a;
      }
      if (locPeak < 0.002) return null;
      let onset = sampleIdx;
      for (let i = sampleIdx; i < searchEnd; i++) {
        if (Math.abs(left[i]) >= locPeak * 0.15) { onset = i; break; }
      }
      // Compute 2048-pt magnitude spectrum of this hit (phase-invariant round-robin comparison!)
      const hRe = new Float64Array(fftSize);
      const hIm = new Float64Array(fftSize);
      for (let j = 0; j < fftSize && onset + j < n; j++) {
        hRe[j] = 0.5 * (left[onset + j] + right[onset + j]) * hann[j];
      }
      fftRadix2(hRe, hIm);
      const mag = new Float32Array(bins);
      let norm = 0;
      for (let k = 1; k < bins; k++) {
        const m = Math.hypot(hRe[k], hIm[k]);
        mag[k] = m;
        norm += m * m;
      }
      norm = Math.sqrt(norm);
      if (norm < 1e-9) return null;
      for (let k = 1; k < bins; k++) mag[k] /= norm;
      return mag;
    };

    const spectra = repeatEvents.map(e => extractEnv(e.sampleIdx)).filter(Boolean);
    if (spectra.length >= 2) {
      let diffSum = 0, pairs = 0;
      for (let i = 0; i < spectra.length; i++) {
        for (let j = i + 1; j < spectra.length; j++) {
          let d2 = 0;
          for (let k = 1; k < bins; k++) {
            const d = spectra[i][k] - spectra[j][k];
            d2 += d * d;
          }
          diffSum += Math.sqrt(d2) / Math.SQRT2;
          pairs++;
        }
      }
      repeatVariationPct = pairs > 0 ? +(100 * (diffSum / pairs)).toFixed(2) : null;
    }
  }

  return {
    durationSec: +(n / sampleRate).toFixed(3),
    sampleRate,
    samples: n,
    peakLinear: +peak.toFixed(5),
    peakDbfs: +peakDbfs.toFixed(2),
    rmsDbfs: +rmsDbfs.toFixed(2),
    crestDb: +crestDb.toFixed(2),
    dcOffsetL: +dcOffsetL.toFixed(6),
    dcOffsetR: +dcOffsetR.toFixed(6),
    maxDcOffset: +maxDcOffset.toFixed(6),
    clippedSamples,
    nanSamples,
    popDiscontinuities,
    stereoWidth: +stereoWidth.toFixed(4),
    spectralCentroidHz: Math.round(spectralCentroidHz),
    spectralRolloff85Hz: Math.round(spectralRolloff85Hz),
    spectralFlatness: +spectralFlatness.toFixed(4),
    bandEnergy: totalEnergy > 0
      ? {
          low: +(100 * lowE / totalEnergy).toFixed(1),
          mid: +(100 * midE / totalEnergy).toFixed(1),
          high: +(100 * highE / totalEnergy).toFixed(1),
        }
      : { low: 0, mid: 0, high: 0 },
    repeatVariationPct,
    loudestSampleIdx,
    specFrames,
    meanSpectrumDb,
  };
}

async function renderAudioSheet(browser, outPath, payload) {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 860 }, deviceScaleFactor: 1 });
  const page = await ctx.newPage();
  await page.setContent('<!doctype html><html><body style="margin:0;background:#0d0f14"><canvas id="c" width="1440" height="860"></canvas></body></html>');
  const b64 = await page.evaluate((d) => {
    const c = document.getElementById('c');
    const g = c.getContext('2d');
    const W = 1440, H = 860;
    g.fillStyle = '#0d0f14';
    g.fillRect(0, 0, W, H);

    // Header HUD
    g.fillStyle = '#151923';
    g.fillRect(0, 0, W, 56);
    g.fillStyle = '#e6eaf2';
    g.font = 'bold 16px system-ui, Segoe UI, sans-serif';
    g.fillText(`AUDIO PROBE — ${d.title}`, 20, 24);
    g.fillStyle = '#9aa6bd';
    g.font = '12px Consolas, Menlo, monospace';
    const repStr = d.metrics.repeatVariationPct === null ? 'n/a' : `${d.metrics.repeatVariationPct}%`;
    g.fillText(
      `${d.metrics.sampleRate}Hz · ${d.metrics.durationSec}s · Peak ${d.metrics.peakDbfs} dBFS · RMS ${d.metrics.rmsDbfs} dBFS · Crest ${d.metrics.crestDb} dB · Centroid ${d.metrics.spectralCentroidHz} Hz · Stereo ${Math.round(d.metrics.stereoWidth * 100)}% · RepeatVar ${repStr} · Clips ${d.metrics.clippedSamples} · Pops ${d.metrics.popDiscontinuities}`,
      20, 44
    );
    const badgeColor = d.passed ? '#1c6b43' : '#8f2431';
    g.fillStyle = badgeColor;
    g.fillRect(W - 154, 12, 134, 32);
    g.fillStyle = '#ffffff';
    g.font = 'bold 13px Consolas, monospace';
    g.fillText(d.passed ? 'AUDIO PASS' : `FAIL (${d.blockers.length})`, W - 140, 33);

    const drawBox = (x, y, w, h, title) => {
      g.fillStyle = '#11151e';
      g.fillRect(x, y, w, h);
      g.strokeStyle = '#252c3d';
      g.strokeRect(x + 0.5, y + 0.5, w - 1, h - 1);
      g.fillStyle = '#181e2c';
      g.fillRect(x + 1, y + 1, w - 2, 24);
      g.fillStyle = '#c8d2e5';
      g.font = 'bold 11px Consolas, monospace';
      g.fillText(title, x + 10, y + 17);
    };

    // Panel 1: Stereo Waveform
    const p1 = { x: 20, y: 70, w: 1400, h: 196 };
    drawBox(p1.x, p1.y, p1.w, p1.h, '1. STEREO WAVEFORM (L cyan / R amber) + INTERACTION MARKERS');
    const wx = p1.x + 12, wy = p1.y + 32, ww = p1.w - 24, wh = p1.h - 42;
    const midY = wy + wh / 2;
    g.strokeStyle = '#263046';
    g.beginPath(); g.moveTo(wx, midY); g.lineTo(wx + ww, midY); g.stroke();

    const drawWave = (minArr, maxArr, color) => {
      g.strokeStyle = color;
      g.lineWidth = 1;
      g.beginPath();
      for (let i = 0; i < minArr.length; i++) {
        const px = wx + (i / Math.max(1, minArr.length - 1)) * ww;
        const y0 = midY - maxArr[i] * (wh * 0.46);
        const y1 = midY - minArr[i] * (wh * 0.46);
        g.moveTo(px, y0); g.lineTo(px, y1);
      }
      g.stroke();
    };
    drawWave(d.waveLMin, d.waveLMax, 'rgba(72, 210, 232, 0.85)');
    drawWave(d.waveRMin, d.waveRMax, 'rgba(245, 168, 72, 0.55)');

    // Timeline event markers (stagger label Y when markers fall close together)
    let prevEx = -999, stackLevel = 0;
    for (const ev of d.events) {
      const frac = d.metrics.samples > 0 ? ev.sampleIdx / d.metrics.samples : 0;
      const ex = wx + Math.max(0, Math.min(1, frac)) * ww;
      if (Math.abs(ex - prevEx) < 52) stackLevel = (stackLevel + 1) % 3;
      else stackLevel = 0;
      prevEx = ex;
      g.strokeStyle = 'rgba(255,255,255,0.26)';
      g.setLineDash([3, 3]);
      g.beginPath(); g.moveTo(ex, wy); g.lineTo(ex, wy + wh); g.stroke();
      g.setLineDash([]);
      g.fillStyle = '#e6eaf2';
      g.font = '10px Consolas, monospace';
      g.fillText(ev.label, ex + 3, wy + 11 + stackLevel * 12);
    }

    // Panel 2: Log-Frequency Spectrogram
    const p2 = { x: 20, y: 280, w: 1400, h: 274 };
    drawBox(p2.x, p2.y, p2.w, p2.h, '2. LOG-FREQUENCY SPECTROGRAM (40 Hz – 16 kHz, -84 to -6 dB)');
    const sx = p2.x + 56, sy = p2.y + 32, sw = p2.w - 68, sh = p2.h - 42;
    const frames = d.specFrames;
    const colormap = (t) => {
      const v = Math.max(0, Math.min(1, t));
      const r = Math.round(255 * Math.min(1, Math.pow(v, 0.72) * 1.45));
      const gr = Math.round(255 * Math.max(0, Math.pow(v, 1.8) * 1.15 - 0.08));
      const b = Math.round(255 * Math.max(0, Math.sin(v * Math.PI * 0.9) * 0.75 + Math.pow(v, 4) * 0.7));
      return `rgb(${r},${gr},${b})`;
    };
    if (frames.length > 0) {
      const bins = frames[0].length;
      const cw = sw / frames.length;
      const ch = sh / bins;
      for (let t = 0; t < frames.length; t++) {
        const col = frames[t];
        const px = sx + t * cw;
        for (let b = 0; b < bins; b++) {
          const norm = (col[b] + 84) / 78;
          if (norm <= 0.02) continue;
          g.fillStyle = colormap(norm);
          g.fillRect(px, sy + sh - (b + 1) * ch, Math.ceil(cw + 0.5), Math.ceil(ch + 0.5));
        }
      }
    }
    const fMin = 40, fMax = Math.min(16000, d.metrics.sampleRate * 0.48);
    g.font = '10px Consolas, monospace';
    for (const freq of [60, 120, 250, 500, 1000, 2000, 4000, 8000, 14000]) {
      if (freq > fMax) continue;
      const frac = Math.log(freq / fMin) / Math.log(fMax / fMin);
      const fy = sy + sh - frac * sh;
      g.strokeStyle = 'rgba(255,255,255,0.12)';
      g.beginPath(); g.moveTo(sx, fy); g.lineTo(sx + sw, fy); g.stroke();
      g.fillStyle = '#8b97b0';
      g.fillText(freq >= 1000 ? `${freq / 1000}k` : `${freq}`, p2.x + 10, fy + 3);
    }

    // Panel 3: Zoomed 1:1 Loudest Transient
    const p3 = { x: 20, y: 568, w: 690, h: 274 };
    drawBox(p3.x, p3.y, p3.w, p3.h, '3. 1:1 TRANSIENT ZOOM (150 ms around peak — attack & smoothness)');
    const zx = p3.x + 12, zy = p3.y + 34, zw = p3.w - 24, zh = p3.h - 46;
    const zMid = zy + zh / 2;
    g.strokeStyle = '#263046';
    g.beginPath(); g.moveTo(zx, zMid); g.lineTo(zx + zw, zMid); g.stroke();
    g.strokeStyle = '#6ce2f0';
    g.lineWidth = 1.3;
    g.beginPath();
    for (let i = 0; i < d.zoomWave.length; i++) {
      const px = zx + (i / Math.max(1, d.zoomWave.length - 1)) * zw;
      const py = zMid - d.zoomWave[i] * (zh * 0.46);
      if (i === 0) g.moveTo(px, py); else g.lineTo(px, py);
    }
    g.stroke();

    // Panel 4: Active Spectrum + Node Inventory
    const p4 = { x: 730, y: 568, w: 690, h: 274 };
    drawBox(p4.x, p4.y, p4.w, p4.h, '4. ACTIVE SPECTRUM (40 Hz–16 kHz) + BAND BALANCE & WEB AUDIO NODES');
    const ax = p4.x + 42, ay = p4.y + 34, aw = p4.w - 56, ah = 152;
    g.strokeStyle = '#263046';
    g.strokeRect(ax, ay, aw, ah);
    if (d.meanSpectrumDb.length > 0) {
      g.strokeStyle = '#f5a848';
      g.lineWidth = 1.8;
      g.beginPath();
      for (let i = 0; i < d.meanSpectrumDb.length; i++) {
        const px = ax + (i / Math.max(1, d.meanSpectrumDb.length - 1)) * aw;
        const norm = Math.max(0, Math.min(1, (d.meanSpectrumDb[i] + 90) / 84));
        const py = ay + ah - norm * ah;
        if (i === 0) g.moveTo(px, py); else g.lineTo(px, py);
      }
      g.stroke();
    }
    g.fillStyle = '#7f8ca6';
    g.font = '9px Consolas, monospace';
    for (const freq of [60, 250, 1000, 4000, 12000]) {
      if (freq > fMax) continue;
      const frac = Math.log(freq / fMin) / Math.log(fMax / fMin);
      const fx = ax + frac * aw;
      g.fillText(freq >= 1000 ? `${freq / 1000}k` : `${freq}`, fx - 8, ay + ah - 4);
    }
    g.fillStyle = '#9aa6bd';
    g.font = '11px Consolas, monospace';
    const b = d.metrics.bandEnergy;
    g.fillText(`Band Energy:  Low (<250Hz) ${b.low}%   ·   Mid (250–2.5kHz) ${b.mid}%   ·   High (>2.5kHz) ${b.high}%`, p4.x + 14, ay + ah + 24);
    const nodeSummary = Object.entries(d.usedNodes).map(([k, v]) => `${k}:${v}`).join('  ') || '(none)';
    g.fillStyle = '#c8d2e5';
    g.fillText(`Nodes: ${nodeSummary.slice(0, 88)}`, p4.x + 14, ay + ah + 46);
    if (d.blockers.length > 0) {
      g.fillStyle = '#ff7b89';
      g.fillText(`BLOCKERS: ${d.blockers.join(' | ').slice(0, 88)}`, p4.x + 14, ay + ah + 68);
    } else {
      g.fillStyle = '#5ee09b';
      g.fillText(`0 objective audio blockers · audition.wav ready for blind audio listening review`, p4.x + 14, ay + ah + 68);
    }

    return c.toDataURL('image/png').split(',')[1];
  }, payload);

  fs.writeFileSync(outPath, Buffer.from(b64, 'base64'));
  await ctx.close();
}

async function main() {
  const { target, outDir, opts } = parseArgs(process.argv.slice(2));
  fs.mkdirSync(outDir, { recursive: true });
  const { chromium } = resolvePlaywright(target, opts.playwrightDir);
  const url = /^https?:\/\//i.test(target) ? target : pathToFileURL(path.resolve(target)).href;

  const browser = await launchBrowser(chromium);
  const pageErrors = [];
  const consoleErrors = [];

  try {
    const context = await browser.newContext({ viewport: { width: opts.width, height: opts.height } });
    const page = await context.newPage();
    page.on('pageerror', err => pageErrors.push(String(err.message || err)));
    page.on('console', msg => { if (msg.type() === 'error') consoleErrors.push(msg.text()); });

    await page.addInitScript(() => {
      const cap = {
        contexts: [],
        left: [],
        right: [],
        sampleRate: 48000,
        totalSamples: 0,
        events: [],
        nodes: {},
      };
      window.__audioCap = cap;
      const track = (k) => { cap.nodes[k] = (cap.nodes[k] || 0) + 1; };
      window.__audioMark = (label) => { cap.events.push({ label, sampleIdx: cap.totalSamples }); };

      const origConnect = AudioNode.prototype.connect;
      const busMap = new WeakMap();

      function getTap(ac) {
        if (busMap.has(ac)) return busMap.get(ac);
        cap.sampleRate = ac.sampleRate || 48000;
        const gain = ac.createGain();
        gain.gain.value = 1;
        const proc = ac.createScriptProcessor(2048, 2, 2);
        gain.__isAudioTap = true;
        proc.__isAudioTap = true;
        proc.onaudioprocess = (ev) => {
          const l = ev.inputBuffer.getChannelData(0);
          const r = ev.inputBuffer.numberOfChannels > 1 ? ev.inputBuffer.getChannelData(1) : l;
          cap.left.push(new Float32Array(l));
          cap.right.push(new Float32Array(r));
          cap.totalSamples += l.length;
          ev.outputBuffer.getChannelData(0).set(l);
          if (ev.outputBuffer.numberOfChannels > 1) ev.outputBuffer.getChannelData(1).set(r);
        };
        origConnect.call(gain, proc);
        origConnect.call(proc, ac.destination);
        busMap.set(ac, gain);
        cap.contexts.push(ac);
        return gain;
      }

      AudioNode.prototype.connect = function (dest, ...rest) {
        if (dest && this.context && dest === this.context.destination && this.__isAudioTap !== true) {
          const tap = getTap(this.context);
          return origConnect.call(this, tap, ...rest);
        }
        return origConnect.call(this, dest, ...rest);
      };

      const factories = [
        ['createOscillator', 'oscillator'],
        ['createBiquadFilter', 'biquad'],
        ['createConvolver', 'convolver'],
        ['createWaveShaper', 'waveshaper'],
        ['createDelay', 'delay'],
        ['createDynamicsCompressor', 'compressor'],
        ['createStereoPanner', 'stereoPanner'],
        ['createBufferSource', 'bufferSource'],
        ['createPeriodicWave', 'periodicWave'],
      ];
      for (const [fn, key] of factories) {
        const orig = BaseAudioContext.prototype[fn];
        if (!orig) continue;
        BaseAudioContext.prototype[fn] = function (...args) {
          track(key);
          return orig.apply(this, args);
        };
      }
      if (window.AudioWorkletNode) {
        const OrigAWN = window.AudioWorkletNode;
        window.AudioWorkletNode = function (...args) {
          track('audioWorklet');
          return new OrigAWN(...args);
        };
        window.AudioWorkletNode.prototype = OrigAWN.prototype;
      }
      if (window.OfflineAudioContext) {
        const OrigOAC = window.OfflineAudioContext;
        window.OfflineAudioContext = function (...args) {
          track('offlineContext');
          return new OrigOAC(...args);
        };
        window.OfflineAudioContext.prototype = OrigOAC.prototype;
      }
    });

    await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 15000 });
    await page.waitForTimeout(300);

    const hasCustomAudition = await page.evaluate(() => typeof window.__audioAudition === 'function');
    if (hasCustomAudition) {
      await page.evaluate(async () => {
        await window.__audioAudition({ mark: (label) => window.__audioMark(label) });
      });
    } else {
      await page.evaluate(() => window.__audioMark('OPEN'));
      await page.waitForTimeout(250);

      // Classify visible interactive controls safely
      const controls = await page.evaluate(() => {
        const els = [...document.querySelectorAll('button, [role="button"], [role="slider"], input[type="range"], [data-note], [data-key], .key, .pad, canvas')];
        const out = [];
        for (const el of els) {
          const st = getComputedStyle(el);
          if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity) < 0.05) continue;
          const r = el.getBoundingClientRect();
          if (r.width < 12 || r.height < 12 || r.bottom < 0 || r.top > window.innerHeight || r.right < 0 || r.left > window.innerWidth) continue;
          const label = ((el.innerText || '') + ' ' + (el.getAttribute('aria-label') || '') + ' ' + (el.getAttribute('title') || '')).trim().replace(/\s+/g, ' ').slice(0, 60);
          out.push({
            tag: el.tagName.toLowerCase(),
            role: el.getAttribute('role') || '',
            type: el.getAttribute('type') || '',
            ariaPressed: el.getAttribute('aria-pressed'),
            hasNote: el.hasAttribute('data-note') || el.hasAttribute('data-key') || /\b[A-G][#b]?[1-7]\b/.test(label),
            label,
            x: r.x + r.width / 2,
            y: r.y + r.height / 2,
            w: r.width,
            h: r.height,
          });
        }
        return out;
      });

      // Unmute if explicitly muted
      const unmuteBtn = controls.find(c => /\b(sound\s*off|unmute|muted)\b/i.test(c.label) || (/sound|audio/i.test(c.label) && c.ariaPressed === 'false'));
      if (unmuteBtn) {
        await page.mouse.click(unmuteBtn.x, unmuteBtn.y);
        await page.waitForTimeout(150);
      }

      const skipRe = /\b(sound\s*on|mute|audio\s*on|guide|help|info|close|cancel|reset|clear)\b/i;
      const playables = controls.filter(c => c.tag !== 'canvas' && c.type !== 'range' && c.role !== 'slider' && !skipRe.test(c.label));
      const noteKeys = playables.filter(c => c.hasNote);
      const actionBtns = playables.filter(c => !c.hasNote);
      const dragTargets = controls.filter(c => c.type === 'range' || c.role === 'slider' || /knob|dial|reel|speed|tone|echo|filter|scrub/i.test(c.label));
      const canvasTarget = controls.find(c => c.tag === 'canvas' && c.w > 180 && c.h > 120);

      // 1. Hover sweep
      await page.evaluate(() => window.__audioMark('HOVER'));
      const sweep = playables.slice(0, 4);
      for (const t of sweep) {
        await page.mouse.move(t.x, t.y, { steps: 4 });
        await page.waitForTimeout(90);
      }

      // 2. 3x repeated triggers on the SAME control (tests round-robin micro-variation)
      const primary = noteKeys[0] || actionBtns[0] || canvasTarget;
      if (primary) {
        for (let k = 1; k <= 3; k++) {
          await page.evaluate(lbl => window.__audioMark(lbl), `HIT ${k}`);
          await page.mouse.move(primary.x, primary.y);
          await page.mouse.down();
          await page.waitForTimeout(140);
          await page.mouse.up();
          await page.waitForTimeout(240);
        }
      }

      // 3. Multi-note / multi-control sweep
      const multiPool = (noteKeys.length >= 3 ? [noteKeys[1], noteKeys[2], noteKeys[Math.min(4, noteKeys.length - 1)]] : actionBtns.slice(1, 4)).filter(Boolean);
      if (multiPool.length > 0) {
        await page.evaluate(() => window.__audioMark('MULTI'));
        for (const t of multiPool) {
          await page.mouse.move(t.x, t.y);
          await page.mouse.down();
          await page.waitForTimeout(160);
          await page.mouse.up();
          await page.waitForTimeout(200);
        }
      }

      // 4. Direct drag / knob / slider / canvas manipulation
      const dragger = dragTargets[0] || canvasTarget;
      if (dragger) {
        await page.evaluate(() => window.__audioMark('DRAG'));
        await page.mouse.move(dragger.x, dragger.y);
        await page.mouse.down();
        await page.mouse.move(dragger.x + Math.min(70, dragger.w * 0.3), dragger.y - Math.min(50, dragger.h * 0.25), { steps: 14 });
        await page.waitForTimeout(180);
        await page.mouse.up();
        await page.waitForTimeout(200);
      }

      // 5. Transport / deep mode + release tail (prefer audio transport over visual inspect modes)
      const playTransport =
        actionBtns.find(c => /\b(play|start|seq|loop|chord|arp|strum)\b/i.test(c.label)) ||
        actionBtns.find(c => /\b(inspect|cutaway|deep|mode)\b/i.test(c.label));
      if (playTransport) {
        await page.evaluate(() => window.__audioMark('DEEP'));
        await page.mouse.click(playTransport.x, playTransport.y);
      }
      await page.evaluate(() => window.__audioMark('TAIL'));
      await page.waitForTimeout(opts.tailMs);
    }

    // Pull captured stereo PCM out of page
    const raw = await page.evaluate(() => {
      const cap = window.__audioCap;
      const total = cap.totalSamples;
      const L = new Float32Array(total);
      const R = new Float32Array(total);
      let pos = 0;
      for (let i = 0; i < cap.left.length; i++) {
        L.set(cap.left[i], pos);
        R.set(cap.right[i], pos);
        pos += cap.left[i].length;
      }
      // Transfer as compact base64 Float32 buffers
      const toB64 = (f32) => {
        const u8 = new Uint8Array(f32.buffer);
        let bin = '';
        const step = 0x8000;
        for (let i = 0; i < u8.length; i += step) {
          bin += String.fromCharCode.apply(null, u8.subarray(i, i + step));
        }
        return btoa(bin);
      };
      return {
        title: document.title || location.pathname.split('/').pop() || 'audio',
        sampleRate: cap.sampleRate,
        totalSamples: total,
        contexts: cap.contexts.length,
        contextStates: cap.contexts.map(c => c.state),
        events: cap.events,
        usedNodes: cap.nodes,
        leftB64: toB64(L),
        rightB64: toB64(R),
      };
    });

    const decodeF32 = (b64) => {
      const buf = Buffer.from(b64, 'base64');
      return new Float32Array(buf.buffer, buf.byteOffset, buf.byteLength / 4);
    };
    const left = decodeF32(raw.leftB64);
    const right = decodeF32(raw.rightB64);

    const wavPath = path.join(outDir, 'audition.wav');
    writeStereoWav16(wavPath, left, right, raw.sampleRate);

    const metrics = analyzeAudio(left, right, raw.sampleRate, raw.events);

    // Anti-overfit objective blockers ONLY (never ban valid synthesis techniques like pure sines!)
    const blockers = [];
    if (pageErrors.length > 0) blockers.push(`pageerror (${pageErrors.length}): ${pageErrors[0]}`);
    if (consoleErrors.length > 0) blockers.push(`console.error (${consoleErrors.length}): ${consoleErrors[0]}`);
    if (raw.contexts === 0 || raw.totalSamples === 0) blockers.push('no AudioContext output captured');
    else if (metrics.peakDbfs < -55) blockers.push(`silent audio output (peak ${metrics.peakDbfs} dBFS)`);
    if (metrics.nanSamples > 0) blockers.push(`NaN/Inf audio samples (${metrics.nanSamples})`);
    if (metrics.clippedSamples > 8 || metrics.peakDbfs >= -0.05) blockers.push(`digital clipping (${metrics.clippedSamples} samples, peak ${metrics.peakDbfs} dBFS)`);
    if (metrics.maxDcOffset > 0.025) blockers.push(`excessive DC offset (${metrics.maxDcOffset})`);
    if (metrics.popDiscontinuities > 2) blockers.push(`unsmoothed click/pop discontinuities (${metrics.popDiscontinuities})`);

    const passed = blockers.length === 0;

    // Downsample waveform + 150ms zoom slice for crisp sheet rendering
    const binsW = 900;
    const waveLMin = [], waveLMax = [], waveRMin = [], waveRMax = [];
    const stride = Math.max(1, Math.floor(left.length / binsW));
    for (let i = 0; i < binsW && i * stride < left.length; i++) {
      let lMin = 1, lMax = -1, rMin = 1, rMax = -1;
      const end = Math.min(left.length, (i + 1) * stride);
      for (let j = i * stride; j < end; j++) {
        if (left[j] < lMin) lMin = left[j];
        if (left[j] > lMax) lMax = left[j];
        if (right[j] < rMin) rMin = right[j];
        if (right[j] > rMax) rMax = right[j];
      }
      waveLMin.push(lMin); waveLMax.push(lMax);
      waveRMin.push(rMin); waveRMax.push(rMax);
    }

    const zoomLen = Math.min(left.length, Math.floor(raw.sampleRate * 0.15));
    const zoomStart = Math.max(0, Math.min(left.length - zoomLen, metrics.loudestSampleIdx - Math.floor(raw.sampleRate * 0.015)));
    const zoomBins = 650;
    const zoomWave = [];
    const peakScale = metrics.peakLinear > 1e-4 ? 1 / metrics.peakLinear : 1;
    for (let i = 0; i < zoomBins && zoomLen > 0; i++) {
      const idx = zoomStart + Math.floor((i / zoomBins) * zoomLen);
      zoomWave.push(0.5 * (left[idx] + right[idx]) * peakScale);
    }

    const sheetPath = path.join(outDir, 'audio_sheet.png');
    await renderAudioSheet(browser, sheetPath, {
      title: raw.title,
      passed,
      blockers,
      metrics,
      usedNodes: raw.usedNodes,
      events: raw.events,
      waveLMin, waveLMax, waveRMin, waveRMax,
      specFrames: metrics.specFrames,
      meanSpectrumDb: metrics.meanSpectrumDb,
      zoomWave,
    });

    const telemetry = {
      target,
      url,
      passed,
      blockers,
      pageErrors,
      consoleErrors,
      audioContexts: raw.contexts,
      contextStates: raw.contextStates,
      usedNodes: raw.usedNodes,
      events: raw.events,
      metrics: {
        durationSec: metrics.durationSec,
        sampleRate: metrics.sampleRate,
        peakDbfs: metrics.peakDbfs,
        rmsDbfs: metrics.rmsDbfs,
        crestDb: metrics.crestDb,
        maxDcOffset: metrics.maxDcOffset,
        clippedSamples: metrics.clippedSamples,
        nanSamples: metrics.nanSamples,
        popDiscontinuities: metrics.popDiscontinuities,
        stereoWidth: metrics.stereoWidth,
        spectralCentroidHz: metrics.spectralCentroidHz,
        spectralRolloff85Hz: metrics.spectralRolloff85Hz,
        spectralFlatness: metrics.spectralFlatness,
        bandEnergy: metrics.bandEnergy,
        repeatVariationPct: metrics.repeatVariationPct,
      },
      outputs: { wav: wavPath, sheet: sheetPath },
    };

    const telPath = path.join(outDir, 'audio_telemetry.json');
    fs.writeFileSync(telPath, JSON.stringify(telemetry, null, 2));
    console.log(JSON.stringify(telemetry, null, 2));

    await context.close();
    if (opts.strict && !passed) process.exitCode = 1;
  } finally {
    await browser.close();
  }
}

main().catch(err => {
  console.error(err && err.stack ? err.stack : String(err));
  process.exit(1);
});
