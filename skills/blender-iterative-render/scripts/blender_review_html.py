"""Unified interactive HTML review and live-grading sheet for Blender previews & lookdev sweeps."""
from __future__ import annotations

import base64
import html
import json
from pathlib import Path
from typing import Any


_UNIFIED_HTML_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title>
<style>
  :root {
    --bg: #0e1015; --panel: #161922; --panel2: #1c202c; --border: #2b3140;
    --text: #e7ebf2; --muted: #949db2; --accent: #5b9cf6; --ok: #5cd08d;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; font-family: ui-sans-serif, system-ui, -apple-system, sans-serif;
    background: var(--bg); color: var(--text);
    display: grid; grid-template-columns: 1fr 330px; min-height: 100vh;
  }
  main { display: flex; flex-direction: column; min-width: 0; padding: 14px; gap: 10px; }
  header { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
  header h1 { font-size: 16px; margin: 0; font-weight: 600; }
  .pillbar { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
  button, select {
    background: #222735; color: var(--text); border: 1px solid var(--border);
    border-radius: 6px; padding: 5px 10px; cursor: pointer; font-size: 12px;
  }
  button:hover, select:hover { border-color: var(--accent); }
  button.active { background: var(--accent); color: #08101c; border-color: var(--accent); font-weight: 600; }
  .stage {
    position: relative; flex: 1; background: #080a0e; border: 1px solid var(--border);
    border-radius: 8px; overflow: auto; display: flex; align-items: center; justify-content: center;
    min-height: 440px; padding: 10px;
  }
  canvas#view { display: block; image-rendering: auto; cursor: ew-resize; }
  .grid-view {
    display: none; width: 100%; gap: 10px;
    grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
    align-items: start;
  }
  .grid-view.visible { display: grid; }
  .grid-card {
    background: var(--panel); border: 1px solid var(--border); border-radius: 8px;
    overflow: hidden; cursor: pointer; transition: border-color .15s;
  }
  .grid-card:hover, .grid-card.selected { border-color: var(--accent); }
  .grid-card img { display: block; width: 100%; height: auto; background: #000; }
  .grid-card .cap { padding: 6px 8px; font-size: 11px; color: var(--muted); display: flex; justify-content: space-between; gap: 6px; }
  .grid-card .cap strong { color: var(--text); font-weight: 600; }
  aside {
    background: var(--panel); border-left: 1px solid var(--border); padding: 12px;
    display: flex; flex-direction: column; gap: 10px; overflow-y: auto; max-height: 100vh;
  }
  .group {
    background: var(--panel2); border: 1px solid var(--border); border-radius: 8px;
    padding: 10px; display: flex; flex-direction: column; gap: 7px;
  }
  .group h2 { font-size: 11px; text-transform: uppercase; letter-spacing: .07em; color: var(--muted); margin: 0; }
  label.row { display: grid; grid-template-columns: 82px 1fr 44px; align-items: center; gap: 8px; font-size: 12px; }
  input[type=range] { width: 100%; accent-color: var(--accent); }
  .val { text-align: right; font-variant-numeric: tabular-nums; color: var(--muted); font-size: 11px; }
  canvas#curve {
    width: 100%; height: 168px; background: #0c0f15; border: 1px solid var(--border);
    border-radius: 6px; cursor: crosshair;
  }
  .note { font-size: 11px; color: var(--muted); line-height: 1.4; }
  .badge { font-size: 11px; color: var(--ok); }
  pre#jsonOut {
    margin: 0; font-size: 11px; background: #0c0f15; border: 1px solid var(--border);
    border-radius: 6px; padding: 8px; overflow-x: auto; max-height: 140px; color: #b9c6dd;
  }
  @media (max-width: 900px) {
    body { grid-template-columns: 1fr; }
    aside { max-height: none; border-left: none; border-top: 1px solid var(--border); }
  }
</style>
</head>
<body>
<main>
  <header>
    <h1>__TITLE__</h1>
    <div class="pillbar" id="itemPills"></div>
  </header>
  <div class="pillbar">
    <button id="prevBtn" title="Left Arrow">&larr; Prev</button>
    <button id="nextBtn" title="Right Arrow">Next &rarr;</button>
    <span class="note" id="frameInfo"></span>
    <span style="flex:1"></span>
    <button id="gridToggleBtn" title="Show all variants side-by-side">All Grid</button>
    <span class="note">Zoom:</span>
    <button class="zoomBtn active" data-z="1">1&times;</button>
    <button class="zoomBtn" data-z="1.5">1.5&times;</button>
    <button class="zoomBtn" data-z="2">2&times;</button>
  </div>
  <div class="stage" id="stage">
    <canvas id="view"></canvas>
    <div class="grid-view" id="gridView"></div>
  </div>
</main>
<aside>
  <div class="group" id="compareGroup">
    <h2>Compare (A vs B)</h2>
    <div class="pillbar">
      <button class="modeBtn active" data-m="split">Split Wipe</button>
      <button class="modeBtn" data-m="side">Side-by-Side</button>
      <button class="modeBtn" data-m="current">Right (B)</button>
      <button class="modeBtn" data-m="before">Left (A)</button>
    </div>
    <label class="row" id="leftPickerRow" style="display:none">
      <span>Left (A)</span>
      <select id="leftSelect" style="grid-column: span 2"></select>
    </label>
    <label class="row">
      <span>Wipe</span>
      <input type="range" id="wipe" min="0" max="100" value="50">
      <span class="val" id="wipeVal">50%</span>
    </label>
    <div class="note">Drag horizontally on the image to move the split wipe.</div>
  </div>

  <div class="group">
    <h2>Live Lookdev Grade</h2>
    <label class="row"><span>Exposure</span><input type="range" id="exposure" min="-2.5" max="2.5" step="0.05" value="0"><span class="val" id="exposureVal">0.00</span></label>
    <label class="row"><span>Contrast</span><input type="range" id="contrast" min="0.5" max="2.0" step="0.02" value="1"><span class="val" id="contrastVal">1.00</span></label>
    <label class="row"><span>Gamma</span><input type="range" id="gamma" min="0.5" max="2.2" step="0.02" value="1"><span class="val" id="gammaVal">1.00</span></label>
    <label class="row"><span>Saturation</span><input type="range" id="saturation" min="0" max="2.0" step="0.02" value="1"><span class="val" id="saturationVal">1.00</span></label>
    <label class="row"><span>Temp</span><input type="range" id="temp" min="-1" max="1" step="0.02" value="0"><span class="val" id="tempVal">0.00</span></label>
    <label class="row"><span>Tint</span><input type="range" id="tint" min="-1" max="1" step="0.02" value="0"><span class="val" id="tintVal">0.00</span></label>
  </div>

  <div class="group">
    <h2>Tone &amp; RGB Curves</h2>
    <div class="pillbar">
      <button class="chBtn active" data-ch="luma">Luma</button>
      <button class="chBtn" data-ch="r">Red</button>
      <button class="chBtn" data-ch="g">Green</button>
      <button class="chBtn" data-ch="b">Blue</button>
    </div>
    <canvas id="curve" width="280" height="168"></canvas>
    <div class="note">Drag points to sculpt shadows/mids/highlights. Double-click canvas to reset active curve.</div>
  </div>

  <div class="group">
    <h2>Exact Blender Parameters</h2>
    <div class="pillbar">
      <button id="copyBtn">Copy JSON</button>
      <button id="resetBtn">Reset Grade</button>
      <span class="badge" id="copyStatus"></span>
    </div>
    <pre id="jsonOut"></pre>
  </div>
</aside>
<script>
const ITEMS = __ITEMS_JSON__;
const META = __META_JSON__;
const defaultPts = () => [[0,0],[0.25,0.25],[0.5,0.5],[0.75,0.75],[1,1]];
const state = {
  idx: 0, leftIdx: -1, zoom: 1, mode: "split", wipe: 0.5, grid: false,
  exposure: 0, contrast: 1, gamma: 1, saturation: 1, temp: 0, tint: 0,
  ch: "luma",
  curves: { luma: defaultPts(), r: defaultPts(), g: defaultPts(), b: defaultPts() }
};
const loaded = [];
const view = document.getElementById("view");
const vctx = view.getContext("2d", { willReadFrequently: true });
const offA = document.createElement("canvas");
const offB = document.createElement("canvas");

function buildLut(pts) {
  const lut = new Uint8Array(256);
  for (let i = 0; i < 256; i++) {
    const x = i / 255;
    let y = x;
    for (let k = 0; k < pts.length - 1; k++) {
      const [x0, y0] = pts[k], [x1, y1] = pts[k + 1];
      if (x <= x1 || k === pts.length - 2) {
        const t = x1 > x0 ? Math.max(0, Math.min(1, (x - x0) / (x1 - x0))) : 0;
        y = y0 + t * (y1 - y0);
        break;
      }
    }
    lut[i] = Math.max(0, Math.min(255, Math.round(y * 255)));
  }
  return lut;
}

function isNeutralGrade() {
  if (state.exposure !== 0 || state.contrast !== 1 || state.gamma !== 1 ||
      state.saturation !== 1 || state.temp !== 0 || state.tint !== 0) return false;
  const def = defaultPts();
  for (const ch of ["luma", "r", "g", "b"]) {
    const pts = state.curves[ch];
    for (let i = 0; i < pts.length; i++) {
      if (pts[i][0] !== def[i][0] || pts[i][1] !== def[i][1]) return false;
    }
  }
  return true;
}

function gradeCanvas(img, target) {
  target.width = img.naturalWidth;
  target.height = img.naturalHeight;
  const ctx = target.getContext("2d", { willReadFrequently: true });
  ctx.drawImage(img, 0, 0);
  if (isNeutralGrade()) return;
  const im = ctx.getImageData(0, 0, target.width, target.height);
  const d = im.data;
  const gain = Math.pow(2, state.exposure);
  const rMul = 1 + state.temp * 0.22 + state.tint * 0.08;
  const gMul = 1 - state.tint * 0.16;
  const bMul = 1 - state.temp * 0.22 + state.tint * 0.08;
  const c = state.contrast;
  const sat = state.saturation;
  const invG = 1 / state.gamma;
  const lutL = buildLut(state.curves.luma);
  const lutR = buildLut(state.curves.r);
  const lutG = buildLut(state.curves.g);
  const lutB = buildLut(state.curves.b);
  for (let i = 0; i < d.length; i += 4) {
    let r = (d[i] / 255) * gain * rMul;
    let g = (d[i + 1] / 255) * gain * gMul;
    let b = (d[i + 2] / 255) * gain * bMul;
    r = (r - 0.5) * c + 0.5;
    g = (g - 0.5) * c + 0.5;
    b = (b - 0.5) * c + 0.5;
    const lum = 0.2126 * r + 0.7152 * g + 0.0722 * b;
    r = lum + (r - lum) * sat;
    g = lum + (g - lum) * sat;
    b = lum + (b - lum) * sat;
    r = Math.pow(Math.max(0, Math.min(1, r)), invG);
    g = Math.pow(Math.max(0, Math.min(1, g)), invG);
    b = Math.pow(Math.max(0, Math.min(1, b)), invG);
    d[i]     = lutL[lutR[Math.round(r * 255)]];
    d[i + 1] = lutL[lutG[Math.round(g * 255)]];
    d[i + 2] = lutL[lutB[Math.round(b * 255)]];
  }
  ctx.putImageData(im, 0, 0);
}

function getLeftImage() {
  const curEntry = loaded[state.idx];
  if (state.leftIdx >= 0 && loaded[state.leftIdx] && loaded[state.leftIdx].cur.complete) {
    return { img: loaded[state.leftIdx].cur, label: ITEMS[state.leftIdx].label || ITEMS[state.leftIdx].name };
  }
  if (curEntry && curEntry.bef && curEntry.bef.complete) {
    return { img: curEntry.bef, label: "Before" };
  }
  return null;
}

function renderView() {
  const entry = loaded[state.idx];
  if (!entry || !entry.cur.complete) return;
  const leftObj = getLeftImage();
  const hasCompare = Boolean(leftObj);
  document.getElementById("compareGroup").style.display = (hasCompare || ITEMS.length > 1) ? "flex" : "none";

  gradeCanvas(entry.cur, offA);
  const w = offA.width, h = offA.height;

  if (!hasCompare || state.mode === "current") {
    view.width = w; view.height = h;
    vctx.drawImage(offA, 0, 0);
  } else if (state.mode === "before") {
    gradeCanvas(leftObj.img, offB);
    view.width = offB.width; view.height = offB.height;
    vctx.drawImage(offB, 0, 0);
  } else if (state.mode === "side") {
    gradeCanvas(leftObj.img, offB);
    const gap = 8;
    view.width = offB.width + gap + w;
    view.height = Math.max(offB.height, h);
    vctx.fillStyle = "#080a0e";
    vctx.fillRect(0, 0, view.width, view.height);
    vctx.drawImage(offB, 0, 0);
    vctx.drawImage(offA, offB.width + gap, 0);
    vctx.fillStyle = "rgba(0,0,0,0.65)";
    vctx.fillRect(8, 8, Math.min(offB.width - 16, 220), 22);
    vctx.fillRect(offB.width + gap + 8, 8, Math.min(w - 16, 220), 22);
    vctx.fillStyle = "#fff"; vctx.font = "12px system-ui,sans-serif";
    vctx.fillText("A: " + leftObj.label, 14, 23);
    vctx.fillText("B: " + (ITEMS[state.idx].label || ITEMS[state.idx].name), offB.width + gap + 14, 23);
  } else {
    gradeCanvas(leftObj.img, offB);
    view.width = w; view.height = h;
    const cut = Math.round(w * state.wipe);
    vctx.drawImage(offB, 0, 0, w, h);
    if (cut < w) {
      vctx.save();
      vctx.beginPath(); vctx.rect(cut, 0, w - cut, h); vctx.clip();
      vctx.drawImage(offA, 0, 0);
      vctx.restore();
    }
    vctx.strokeStyle = "rgba(255,255,255,0.88)"; vctx.lineWidth = 2;
    vctx.beginPath(); vctx.moveTo(cut, 0); vctx.lineTo(cut, h); vctx.stroke();
  }
  view.style.width = Math.round(view.width * state.zoom) + "px";
  view.style.height = Math.round(view.height * state.zoom) + "px";

  const it = ITEMS[state.idx];
  document.getElementById("frameInfo").textContent =
    `${it.label || it.name} (${w}x${h})` + (hasCompare ? ` · vs ${leftObj.label}` : "");

  const outParams = {
    selected_item: it.label || it.name,
    variant_params: it.params || null,
    blender_color_management: {
      exposure_delta: state.exposure,
      gamma: state.gamma
    },
    compositor_grade: {
      contrast: state.contrast,
      saturation: state.saturation,
      temperature: state.temp,
      tint: state.tint,
      rgb_gain: [
        +(1 + state.temp * 0.22 + state.tint * 0.08).toFixed(4),
        +(1 - state.tint * 0.16).toFixed(4),
        +(1 - state.temp * 0.22 + state.tint * 0.08).toFixed(4)
      ],
      curves: state.curves
    }
  };
  document.getElementById("jsonOut").textContent = JSON.stringify(outParams, null, 2);
}

// Drag split wipe directly on main canvas
let wiping = false;
view.addEventListener("mousedown", (e) => {
  if (state.mode !== "split") return;
  wiping = true;
  updateWipeFromEvent(e);
});
window.addEventListener("mousemove", (e) => { if (wiping) updateWipeFromEvent(e); });
window.addEventListener("mouseup", () => { wiping = false; });
function updateWipeFromEvent(e) {
  const rect = view.getBoundingClientRect();
  if (rect.width <= 0) return;
  const pct = Math.max(0, Math.min(100, Math.round(((e.clientX - rect.left) / rect.width) * 100)));
  state.wipe = pct / 100;
  document.getElementById("wipe").value = pct;
  document.getElementById("wipeVal").textContent = pct + "%";
  renderView();
}

// Curves widget
const curveCanvas = document.getElementById("curve");
const cctx = curveCanvas.getContext("2d");
const chColors = { luma: "#e7ebf2", r: "#ef6c6c", g: "#66d18f", b: "#6ea8fe" };
function drawCurve() {
  const W = curveCanvas.width, H = curveCanvas.height, pad = 12;
  cctx.clearRect(0, 0, W, H);
  cctx.strokeStyle = "#242a36"; cctx.lineWidth = 1;
  for (let i = 1; i < 4; i++) {
    const gx = pad + (W - 2 * pad) * (i / 4);
    const gy = pad + (H - 2 * pad) * (i / 4);
    cctx.beginPath(); cctx.moveTo(gx, pad); cctx.lineTo(gx, H - pad); cctx.stroke();
    cctx.beginPath(); cctx.moveTo(pad, gy); cctx.lineTo(W - pad, gy); cctx.stroke();
  }
  cctx.strokeStyle = "rgba(255,255,255,0.12)"; cctx.setLineDash([4, 4]);
  cctx.beginPath(); cctx.moveTo(pad, H - pad); cctx.lineTo(W - pad, pad); cctx.stroke();
  cctx.setLineDash([]);
  const pts = state.curves[state.ch];
  cctx.strokeStyle = chColors[state.ch]; cctx.lineWidth = 2;
  cctx.beginPath();
  pts.forEach(([x, y], idx) => {
    const px = pad + x * (W - 2 * pad), py = H - pad - y * (H - 2 * pad);
    idx === 0 ? cctx.moveTo(px, py) : cctx.lineTo(px, py);
  });
  cctx.stroke();
  pts.forEach(([x, y]) => {
    const px = pad + x * (W - 2 * pad), py = H - pad - y * (H - 2 * pad);
    cctx.fillStyle = chColors[state.ch];
    cctx.beginPath(); cctx.arc(px, py, 4.5, 0, Math.PI * 2); cctx.fill();
  });
}
let dragging = -1;
function canvasToNorm(ev) {
  const rect = curveCanvas.getBoundingClientRect(), pad = 12;
  const sx = (ev.clientX - rect.left) * (curveCanvas.width / rect.width);
  const sy = (ev.clientY - rect.top) * (curveCanvas.height / rect.height);
  return [
    Math.max(0, Math.min(1, (sx - pad) / (curveCanvas.width - 2 * pad))),
    Math.max(0, Math.min(1, (curveCanvas.height - pad - sy) / (curveCanvas.height - 2 * pad)))
  ];
}
curveCanvas.addEventListener("mousedown", (ev) => {
  const [nx, ny] = canvasToNorm(ev);
  const pts = state.curves[state.ch];
  let best = -1, bestD = 0.09;
  pts.forEach(([x, y], i) => {
    const d = Math.hypot(x - nx, y - ny);
    if (d < bestD) { best = i; bestD = d; }
  });
  dragging = best;
});
window.addEventListener("mousemove", (ev) => {
  if (dragging < 0) return;
  const [nx, ny] = canvasToNorm(ev);
  const pts = state.curves[state.ch];
  const minX = dragging === 0 ? 0 : dragging === pts.length - 1 ? 1 : pts[dragging - 1][0] + 0.02;
  const maxX = dragging === 0 ? 0 : dragging === pts.length - 1 ? 1 : pts[dragging + 1][0] - 0.02;
  pts[dragging] = [Math.round(Math.max(minX, Math.min(maxX, nx)) * 100) / 100, Math.round(ny * 100) / 100];
  drawCurve(); renderView();
});
window.addEventListener("mouseup", () => { dragging = -1; });
curveCanvas.addEventListener("dblclick", () => {
  state.curves[state.ch] = defaultPts();
  drawCurve(); renderView();
});

// Build pills, left-variant selector, and side-by-side grid
const pills = document.getElementById("itemPills");
const gridView = document.getElementById("gridView");
const leftSelect = document.getElementById("leftSelect");
const anyBefore = ITEMS.some(i => Boolean(i.before));
if (ITEMS.length > 1) {
  document.getElementById("leftPickerRow").style.display = "grid";
  if (anyBefore) {
    const opt = document.createElement("option");
    opt.value = "-1"; opt.textContent = "Matched Before Frame";
    leftSelect.appendChild(opt);
  }
  ITEMS.forEach((it, idx) => {
    const opt = document.createElement("option");
    opt.value = String(idx); opt.textContent = it.label || it.name;
    leftSelect.appendChild(opt);
  });
  if (!anyBefore) {
    state.leftIdx = 0;
    leftSelect.value = "0";
    if (ITEMS.length > 1) state.idx = 1;
  }
  leftSelect.onchange = () => { state.leftIdx = parseInt(leftSelect.value, 10); renderView(); };
}

ITEMS.forEach((item, idx) => {
  const cur = new Image();
  cur.onload = () => { if (idx === state.idx || idx === state.leftIdx) renderView(); };
  cur.src = item.current;
  let bef = null;
  if (item.before) {
    bef = new Image();
    bef.onload = () => { if (idx === state.idx) renderView(); };
    bef.src = item.before;
  }
  loaded.push({ cur, bef });

  const b = document.createElement("button");
  b.textContent = item.label || item.name;
  if (idx === state.idx) b.classList.add("active");
  b.onclick = () => selectItem(idx);
  pills.appendChild(b);

  const card = document.createElement("div");
  card.className = "grid-card" + (idx === state.idx ? " selected" : "");
  card.innerHTML = `<img src="${item.current}" alt=""><div class="cap"><strong>${item.label || item.name}</strong><span>${item.meta || ""}</span></div>`;
  card.onclick = () => { toggleGrid(false); selectItem(idx); };
  gridView.appendChild(card);
});

function selectItem(idx) {
  state.idx = (idx + ITEMS.length) % ITEMS.length;
  Array.from(pills.children).forEach((b, i) => b.classList.toggle("active", i === state.idx));
  Array.from(gridView.children).forEach((c, i) => c.classList.toggle("selected", i === state.idx));
  renderView();
}
function toggleGrid(forceVal) {
  state.grid = typeof forceVal === "boolean" ? forceVal : !state.grid;
  document.getElementById("gridToggleBtn").classList.toggle("active", state.grid);
  view.style.display = state.grid ? "none" : "block";
  gridView.classList.toggle("visible", state.grid);
}
document.getElementById("gridToggleBtn").onclick = () => toggleGrid();
if (ITEMS.length <= 1) document.getElementById("gridToggleBtn").style.display = "none";
if (META && META.default_grid && ITEMS.length > 1) toggleGrid(true);

document.getElementById("prevBtn").onclick = () => selectItem(state.idx - 1);
document.getElementById("nextBtn").onclick = () => selectItem(state.idx + 1);
window.addEventListener("keydown", (ev) => {
  if (ev.key === "ArrowLeft") selectItem(state.idx - 1);
  if (ev.key === "ArrowRight") selectItem(state.idx + 1);
});
document.querySelectorAll(".zoomBtn").forEach((b) => b.onclick = () => {
  state.zoom = parseFloat(b.dataset.z);
  document.querySelectorAll(".zoomBtn").forEach((x) => x.classList.toggle("active", x === b));
  renderView();
});
document.querySelectorAll(".modeBtn").forEach((b) => b.onclick = () => {
  state.mode = b.dataset.m;
  document.querySelectorAll(".modeBtn").forEach((x) => x.classList.toggle("active", x === b));
  renderView();
});
document.querySelectorAll(".chBtn").forEach((b) => b.onclick = () => {
  state.ch = b.dataset.ch;
  document.querySelectorAll(".chBtn").forEach((x) => x.classList.toggle("active", x === b));
  drawCurve();
});
document.getElementById("wipe").oninput = (e) => {
  state.wipe = e.target.value / 100;
  document.getElementById("wipeVal").textContent = e.target.value + "%";
  renderView();
};
["exposure", "contrast", "gamma", "saturation", "temp", "tint"].forEach((id) => {
  document.getElementById(id).oninput = (e) => {
    state[id] = parseFloat(e.target.value);
    document.getElementById(id + "Val").textContent = state[id].toFixed(2);
    renderView();
  };
});
document.getElementById("resetBtn").onclick = () => {
  state.exposure = 0; state.contrast = 1; state.gamma = 1; state.saturation = 1; state.temp = 0; state.tint = 0;
  state.curves = { luma: defaultPts(), r: defaultPts(), g: defaultPts(), b: defaultPts() };
  [["exposure","0.00",0],["contrast","1.00",1],["gamma","1.00",1],["saturation","1.00",1],["temp","0.00",0],["tint","0.00",0]].forEach(([id, txt, val]) => {
    document.getElementById(id).value = val;
    document.getElementById(id + "Val").textContent = txt;
  });
  drawCurve(); renderView();
};
document.getElementById("copyBtn").onclick = async () => {
  try {
    await navigator.clipboard.writeText(document.getElementById("jsonOut").textContent);
    document.getElementById("copyStatus").textContent = "Copied!";
    setTimeout(() => { document.getElementById("copyStatus").textContent = ""; }, 1500);
  } catch {}
};
drawCurve();
</script>
</body>
</html>
"""


def png_data_uri(path: Path) -> str:
    mime = "image/jpeg" if path.suffix.lower() in (".jpg", ".jpeg") else "image/png"
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def write_review_html(
    items: list[dict[str, Any]],
    out_html: Path,
    title: str = "Blender Lookdev & Preview Review",
    meta: dict[str, Any] | None = None,
) -> Path:
    out_html.parent.mkdir(parents=True, exist_ok=True)
    rendered = (
        _UNIFIED_HTML_TEMPLATE
        .replace("__TITLE__", html.escape(title))
        .replace("__ITEMS_JSON__", json.dumps(items))
        .replace("__META_JSON__", json.dumps(meta or {}))
    )
    out_html.write_text(rendered, encoding="utf-8")
    return out_html


def _srgb_to_linear(arr):
    import numpy as np
    return np.where(arr <= 0.04045, arr / 12.92, ((arr + 0.055) / 1.055) ** 2.4)


def _image_luma_sat_stats(img) -> dict[str, Any]:
    """Compute factual display luminance, linear stops, clipping, saturation, and shadow/highlight B/R tint."""
    import numpy as np

    u8 = np.asarray(img.convert("RGB"), dtype=np.uint8)
    rgb = u8.astype(np.float32) / 255.0
    luma = (0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]) * 255.0
    lin = _srgb_to_linear(rgb)
    lin_y = 0.2126 * lin[..., 0] + 0.7152 * lin[..., 1] + 0.0722 * lin[..., 2]
    cmax = rgb.max(axis=-1)
    cmin = rgb.min(axis=-1)
    sat = np.where(cmax > 1e-6, (cmax - cmin) / np.maximum(cmax, 1e-6), 0.0) * 100.0
    p05_y = float(np.percentile(lin_y, 5))
    p95_y = float(np.percentile(lin_y, 95))
    stops = float(np.log2(max(p95_y, 1e-5) / max(p05_y, 1e-5)))

    # Measure shadow (bottom 20% non-black) vs highlight (top 20%) B/R color temperature ratio
    q20 = float(np.percentile(luma, 20))
    q80 = float(np.percentile(luma, 80))
    sh_mask = (luma <= max(q20, 1.0)) & (luma > 2.0)
    hi_mask = luma >= q80
    sh_br = float(rgb[..., 2][sh_mask].mean() / max(float(rgb[..., 0][sh_mask].mean()), 1e-4)) if sh_mask.any() else 1.0
    hi_br = float(rgb[..., 2][hi_mask].mean() / max(float(rgb[..., 0][hi_mask].mean()), 1e-4)) if hi_mask.any() else 1.0

    return {
        "luma_p05": round(float(np.percentile(luma, 5)), 1),
        "luma_p50": round(float(np.percentile(luma, 50)), 1),
        "luma_p95": round(float(np.percentile(luma, 95)), 1),
        "lin_y_mean": round(float(lin_y.mean()), 5),
        "stops_p95_p05": round(stops, 2),
        "sat_mean": round(float(sat.mean()), 1),
        "shadow_b_over_r": round(sh_br, 3),
        "highlight_b_over_r": round(hi_br, 3),
        "clipped_px": int((u8 >= 255).any(axis=-1).sum()),
        "black_px": int((u8 <= 0).all(axis=-1).sum()),
    }


def _meter_region(img, box: tuple[int, int, int, int]) -> dict[str, Any]:
    import numpy as np

    patch = img.crop(box).convert("RGB")
    u8 = np.asarray(patch, dtype=np.uint8)
    rgb = u8.astype(np.float32) / 255.0
    lin = _srgb_to_linear(rgb)
    lin_y = 0.2126 * lin[..., 0] + 0.7152 * lin[..., 1] + 0.0722 * lin[..., 2]
    r_m, g_m, b_m = [float(u8[..., c].mean()) for c in range(3)]
    return {
        "box": list(box),
        "lin_y": round(float(lin_y.mean()), 5),
        "mean_rgb": [round(r_m, 1), round(g_m, 1), round(b_m, 1)],
        "b_over_r": round(b_m / max(r_m, 1e-3), 3),
        "r_over_b": round(r_m / max(b_m, 1e-3), 3),
    }


def build_crop_check(
    proof_path: Path,
    out_path: Path,
    ref_paths: list[Path] | None = None,
    crops: list[tuple[int, int, int, int]] | None = None,
    regions: dict[str, tuple[int, int, int, int]] | None = None,
) -> dict[str, Any]:
    """Build a 1:1 native-pixel zoom, radiometric meter & reference-comparison sheet for fast CG-tell inspection."""
    from PIL import Image, ImageDraw, ImageOps

    with Image.open(proof_path) as im:
        proof = ImageOps.exif_transpose(im).convert("RGB")
    pw, ph = proof.size
    proof_stats = _image_luma_sat_stats(proof)

    refs: list[tuple[str, Any, dict[str, Any]]] = []
    for rp in (ref_paths or [])[:2]:
        with Image.open(rp) as rim:
            rimg = ImageOps.exif_transpose(rim).convert("RGB")
        refs.append((rp.name, rimg, _image_luma_sat_stats(rimg)))

    region_metrics: dict[str, Any] = {}
    for rname, (x0, y0, x1, y1) in (regions or {}).items():
        clamped = (max(0, min(x0, pw - 1)), max(0, min(y0, ph - 1)), max(1, min(x1, pw)), max(1, min(y1, ph)))
        region_metrics[rname] = _meter_region(proof, clamped)

    # Default 4 native 1:1 inspection crops: upper-left, upper-right (skyline/foliage), center focal, lower foreground contact.
    cw = min(max(pw // 3, 180), pw)
    ch = min(max(ph // 3, 140), ph)
    if crops:
        crop_boxes = [
            (
                max(0, min(x0, pw - 1)),
                max(0, min(y0, ph - 1)),
                max(1, min(x1, pw)),
                max(1, min(y1, ph)),
            )
            for (x0, y0, x1, y1) in crops[:4]
        ]
        crop_labels = [f"Crop {i + 1} ({b[0]},{b[1]}-{b[2]},{b[3]})" for i, b in enumerate(crop_boxes)]
    else:
        crop_boxes = [
            (int(pw * 0.04), int(ph * 0.04), min(pw, int(pw * 0.04) + cw), min(ph, int(ph * 0.04) + ch)),
            (max(0, int(pw * 0.96) - cw), int(ph * 0.04), int(pw * 0.96), min(ph, int(ph * 0.04) + ch)),
            (max(0, (pw - cw) // 2), max(0, (ph - ch) // 2), min(pw, (pw + cw) // 2), min(ph, (ph + ch) // 2)),
            (max(0, (pw - cw) // 2), max(0, int(ph * 0.96) - ch), min(pw, (pw + cw) // 2), int(ph * 0.96)),
        ]
        crop_labels = ["1:1 Upper-Left (Horizon/BG)", "1:1 Upper-Right (Horizon/Foliage)", "1:1 Center (Focal)", "1:1 Lower (Foreground/Contact)"]

    pad = 12
    bar_h = 26
    top_count = 1 + len(refs)
    top_tile_w = 560 if top_count == 2 else (420 if top_count == 3 else 760)
    top_tile_h = int(round(top_tile_w * ph / max(pw, 1)))
    total_w = max(top_count * top_tile_w + (top_count + 1) * pad, 4 * cw + 5 * pad)
    crop_tile_w = (total_w - 5 * pad) // 4
    crop_tile_h = ch
    total_h = pad + bar_h + top_tile_h + pad + bar_h + crop_tile_h + pad

    sheet = Image.new("RGB", (total_w, total_h), (22, 24, 30))
    draw = ImageDraw.Draw(sheet)

    def _paste_fit(img_obj, x: int, y: int, box_w: int, box_h: int) -> None:
        fitted = ImageOps.contain(img_obj, (box_w, box_h), Image.Resampling.LANCZOS)
        sheet.paste(fitted, (x + (box_w - fitted.width) // 2, y + (box_h - fitted.height) // 2))

    # Top row: Proof + optional Refs
    top_items = [(f"PROOF: {proof_path.name}", proof, proof_stats)] + [
        (f"REF: {name}", rimg, rstats) for (name, rimg, rstats) in refs
    ]
    top_x0 = (total_w - (top_count * top_tile_w + (top_count - 1) * pad)) // 2
    for idx, (lbl, img_obj, st) in enumerate(top_items):
        tx = top_x0 + idx * (top_tile_w + pad)
        stat_str = (
            f"{lbl[:20]} | L:{st['luma_p05']:.0f}/{st['luma_p50']:.0f}/{st['luma_p95']:.0f} "
            f"S:{st['sat_mean']:.0f}% B/R:{st['shadow_b_over_r']:.2f}/{st['highlight_b_over_r']:.2f} "
            f"clip:{st['clipped_px']} blk:{st['black_px']}"
        )
        draw.text((tx + 4, pad + 5), stat_str, fill=(235, 240, 248))
        _paste_fit(img_obj, tx, pad + bar_h, top_tile_w, top_tile_h)

    # Bottom row: Native 1:1 crops (unscaled, preserving exact pixel tells!)
    crop_y = pad + bar_h + top_tile_h + pad
    for idx, (box, lbl) in enumerate(zip(crop_boxes, crop_labels)):
        cx = pad + idx * (crop_tile_w + pad)
        draw.text((cx + 4, crop_y + 5), lbl[:38], fill=(170, 210, 255))
        patch = proof.crop(box)
        if patch.width > crop_tile_w or patch.height > crop_tile_h:
            patch = patch.crop((0, 0, min(patch.width, crop_tile_w), min(patch.height, crop_tile_h)))
        sheet.paste(patch, (cx + (crop_tile_w - patch.width) // 2, crop_y + bar_h + (crop_tile_h - patch.height) // 2))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path)
    out_rep: dict[str, Any] = {
        "out": str(out_path),
        "proof_size": [pw, ph],
        "proof_stats": proof_stats,
        "refs": [{"name": name, "stats": rstats} for (name, _, rstats) in refs],
        "crops": [list(b) for b in crop_boxes],
    }
    if region_metrics:
        out_rep["regions"] = region_metrics
    return out_rep
