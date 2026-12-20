"""Standalone zero-install WAV acoustic gate & dual-resolution spectrogram sheet CLI.

Audits any set of PCM WAV files (Blender films, foley stems, offline web micro-samples,
music mixes) for objective audio faults (clipping, silence, NaN, DC offset, abrupt
slice cutoffs) and renders one crisp darkroom spectrogram + waveform sheet for visual
and blind listening review.

Usage:
  python audio_audit.py clip1.wav [clip2.wav ...] --out <dir> [--strict]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import wave
from pathlib import Path
from typing import Any

import numpy as np

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    Image = ImageDraw = ImageFont = None  # type: ignore

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import audio_engine as ae  # noqa: E402


BG, INK, DIM, RULE = "#0C111A", "#F2F4F8", "#A3B0C4", "#2B3546"
TEAL, PASS_BG, FAIL_BG = "#73E4D3", "#1C6B43", "#8F2431"
RAMP = np.array(
    [
        [12, 17, 26], [26, 31, 54], [53, 48, 93], [113, 66, 120],
        [193, 79, 110], [242, 130, 91], [255, 197, 118], [255, 242, 189],
    ],
    dtype=np.float64,
)


def read_wav_pcm(path: Path) -> tuple[np.ndarray, int, int, int]:
    """Read 16-bit or 24-bit PCM WAV -> `(stereo_or_mono_float64, sr, bits, clipped_samples)`."""
    with wave.open(str(path), "rb") as wf:
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        sr = wf.getframerate()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)

    if sw == 2:
        ints = np.frombuffer(raw, dtype="<i2")
        clipped = int(np.count_nonzero((ints == 32767) | (ints == -32768)))
        y = ints.astype(np.float64) / 32768.0
        bits = 16
    elif sw == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        pad = np.where((b[:, 2:3] & 0x80) != 0, 0xFF, 0x00).astype(np.uint8)
        ints = np.hstack([b, pad]).view("<i4").reshape(-1)
        clipped = int(np.count_nonzero((ints >= 8388607) | (ints <= -8388608)))
        y = ints.astype(np.float64) / 8388608.0
        bits = 24
    else:
        raise ValueError(f"Unsupported WAV sample width {sw} bytes in {path}")
    return y.reshape(-1, ch), sr, bits, clipped


def analyze_wav(
    path: Path,
    max_peak_db: float = -0.5,
    min_peak_db: float = -50.0,
    max_dc: float = 0.015,
) -> tuple[np.ndarray, int, dict[str, Any]]:
    y, sr, bits, clipped = read_wav_pcm(path)
    n, ch = y.shape
    dur_s = n / max(sr, 1)
    mono = y.mean(axis=1) if ch > 1 else y[:, 0]

    nan_count = int(np.count_nonzero(~np.isfinite(y)))
    pk = ae.peak(y)
    pk_db = round(ae.dbfs(pk), 2)
    rms_db = round(ae.dbfs(ae.rms(y)), 2)
    crest_db = round(pk_db - rms_db, 2) if pk > 1e-9 else 0.0
    dc = round(float(np.max(np.abs(np.mean(y, axis=0)))) if n else 0.0, 6)
    cutoffs = ae.detect_abrupt_cutoffs(y, sr=sr)

    if ch >= 2:
        mid = 0.5 * (y[:, 0] + y[:, 1])
        side = 0.5 * (y[:, 0] - y[:, 1])
        stereo_w = round(min(1.0, ae.rms(side) / max(ae.rms(mid), 1e-9)), 4) if ae.rms(mid) > 1e-7 else 0.0
    else:
        stereo_w = 0.0

    # Spectrum summary
    spec = np.abs(np.fft.rfft(mono * np.hanning(max(len(mono), 1)))) ** 2 if n > 4 else np.zeros(1)
    freqs = np.fft.rfftfreq(len(mono), 1.0 / sr) if n > 4 else np.zeros(1)
    s_sum = float(np.sum(spec)) + 1e-18
    centroid_hz = round(float(np.sum(freqs * spec) / s_sum), 1)
    cum = np.cumsum(spec)
    p50_hz = round(float(freqs[min(len(freqs) - 1, int(np.searchsorted(cum, s_sum * 0.50)))]), 1)
    p90_hz = round(float(freqs[min(len(freqs) - 1, int(np.searchsorted(cum, s_sum * 0.90)))]), 1)
    low_pct = round(100.0 * float(np.sum(spec[freqs < 250.0]) / s_sum), 1)
    mid_pct = round(100.0 * float(np.sum(spec[(freqs >= 250.0) & (freqs < 2500.0)]) / s_sum), 1)
    hi_pct = round(100.0 * float(np.sum(spec[freqs >= 2500.0]) / s_sum), 1)

    blockers: list[str] = []
    if nan_count > 0:
        blockers.append(f"non-finite samples ({nan_count})")
    if clipped > 4 or pk_db > max_peak_db:
        blockers.append(f"clipping/headroom (clipped={clipped}, peak={pk_db} dBFS > {max_peak_db})")
    if pk_db < min_peak_db:
        blockers.append(f"silent/too quiet (peak={pk_db} dBFS < {min_peak_db})")
    if dc > max_dc:
        blockers.append(f"DC offset ({dc} > {max_dc})")
    if len(cutoffs) > 0:
        blockers.append(f"abrupt cutoffs ({len(cutoffs)})")

    report = {
        "file": path.name,
        "path": str(path.resolve()),
        "passed": len(blockers) == 0,
        "blockers": blockers,
        "durationS": round(dur_s, 3),
        "sampleRate": sr,
        "channels": ch,
        "bits": bits,
        "peakDbfs": pk_db,
        "rmsDbfs": rms_db,
        "crestDb": crest_db,
        "maxDcOffset": dc,
        "clippedSamples": clipped,
        "nanSamples": nan_count,
        "abruptCutoffs": len(cutoffs),
        "cutoffSamples": cutoffs[:20],
        "stereoWidth": stereo_w,
        "spectralCentroidHz": centroid_hz,
        "energy50Hz": p50_hz,
        "energy90Hz": p90_hz,
        "bandEnergy": {"low": low_pct, "mid": mid_pct, "high": hi_pct},
    }
    return mono, sr, report


def _heat(db: np.ndarray) -> np.ndarray:
    v = np.clip((db + 87.0) / 81.0, 0.0, 1.0) * (len(RAMP) - 1)
    i = np.minimum(v.astype(int), len(RAMP) - 2)
    return (RAMP[i] + (v - i)[..., None] * (RAMP[i + 1] - RAMP[i])).astype(np.uint8)


def _spectrogram(mono: np.ndarray, sr: int, width: int, height: int) -> "Image.Image":
    hz = np.geomspace(32.0, min(16000.0, sr * 0.48), height + 1)
    levels = np.zeros((height, width), dtype=np.float64)
    centers = np.linspace(0, max(0, len(mono) - 1), width).round().astype(int)
    blend = ae.curve_hermite(np.log(hz[:-1]), np.log([300.0, 880.0]), [0.0, 1.0])
    for n_win, weights in ((6144, 1.0 - blend), (1536, blend)):
        rows = np.flatnonzero(weights > 0.0)
        if len(rows) == 0 or len(mono) < 16:
            continue
        bins = np.maximum(1, np.rint(hz * n_win / sr).astype(int))
        bins = np.minimum(bins, n_win // 2)
        win = np.hanning(n_win)
        padded = np.pad(mono, n_win // 2)
        frames = np.lib.stride_tricks.sliding_window_view(padded, n_win)
        for i in range(0, width, 128):
            sl = centers[i : i + 128]
            mag = np.abs(np.fft.rfft(frames[sl] * win, axis=-1)) * (2.0 / win.sum())
            bands = np.maximum.reduceat(mag, bins[:-1], axis=1)
            levels[rows, i : i + len(sl)] += weights[rows, None] * bands[:, rows].T
    return Image.fromarray(_heat(20.0 * np.log10(np.maximum(levels[::-1], 1e-9))))


def render_audit_sheet(items: list[tuple[np.ndarray, int, dict[str, Any]]], out_path: Path) -> Path | None:
    if Image is None or not items:
        return None
    width, left, right = 1600, 96, 1552
    span, stride = right - left, 274
    height = 104 + len(items) * stride
    img = Image.new("RGB", (width, height), BG)
    draw = ImageDraw.Draw(img)

    font_cache: dict[tuple[str, int], Any] = {}

    def load_font(style: str, size: int) -> Any:
        key = (style, size)
        if key in font_cache:
            return font_cache[key]
        candidates = {
            "bold": ["C:/Windows/Fonts/seguisb.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
            "mono": ["C:/Windows/Fonts/consola.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"],
            "reg": ["C:/Windows/Fonts/segoeui.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"],
        }[style]
        for fp in candidates:
            if Path(fp).is_file():
                font_cache[key] = ImageFont.truetype(fp, size)
                return font_cache[key]
        font_cache[key] = ImageFont.load_default()
        return font_cache[key]

    all_ok = all(r["passed"] for _, _, r in items)
    draw.text((40, 22), "Audio Craft Audit Sheet", fill=INK, font=load_font("bold", 28))
    draw.text(
        (40, 58),
        f"{len(items)} WAV(s)  ·  Dual-resolution log spectrogram (32 Hz – 16 kHz, -87 to -6 dBFS)",
        fill=DIM,
        font=load_font("reg", 15),
    )
    badge = PASS_BG if all_ok else FAIL_BG
    draw.rounded_rectangle((width - 196, 24, width - 40, 62), radius=6, fill=badge)
    draw.text(
        (width - 118, 43),
        "AUDIO PASS" if all_ok else "AUDIO FAIL",
        fill="#FFFFFF",
        font=load_font("mono", 15),
        anchor="mm",
    )

    for idx, (mono, sr, rep) in enumerate(items):
        top = 96 + idx * stride
        draw.line((40, top, width - 40, top), fill=RULE, width=1)
        status_col = "#5EE09B" if rep["passed"] else "#FF7B89"
        draw.text((40, top + 12), f"{idx + 1:02d}  {rep['file']}", fill=INK, font=load_font("bold", 17))
        meta = (
            f"{rep['durationS']:.2f}s · {rep['sampleRate']}Hz/{rep['bits']}b · "
            f"Peak {rep['peakDbfs']} dBFS · RMS {rep['rmsDbfs']} dBFS · Stereo {round(rep['stereoWidth'] * 100)}% · "
            f"Centroid {rep['spectralCentroidHz']} Hz · Cutoffs {rep['abruptCutoffs']} · Clips {rep['clippedSamples']}"
        )
        draw.text((right, top + 15), meta, fill=status_col, font=load_font("mono", 13), anchor="ra")

        # Waveform strip
        wy, wh = top + 44, 62
        draw.rectangle((left, wy, right, wy + wh), fill="#111622", outline=RULE)
        mid_y = wy + wh // 2
        draw.line((left, mid_y, right, mid_y), fill="#212B3D", width=1)
        if len(mono) > 0:
            bins_w = min(span, len(mono))
            step = max(1, len(mono) // bins_w)
            for bx in range(bins_w):
                seg = mono[bx * step : (bx + 1) * step]
                if seg.size == 0:
                    continue
                lo_v, hi_v = float(np.min(seg)), float(np.max(seg))
                px = left + int(bx * span / max(bins_w, 1))
                draw.line((px, mid_y - int(hi_v * (wh * 0.45)), px, mid_y - int(lo_v * (wh * 0.45))), fill=TEAL)

        # Spectrogram strip
        sy, sh = top + 114, 132
        spec_img = _spectrogram(mono, sr, span, sh)
        img.paste(spec_img, (left, sy))
        draw.rectangle((left, sy, right, sy + sh), outline=RULE)
        f_min, f_max = 32.0, min(16000.0, sr * 0.48)
        for freq, lbl in ((60, "60"), (250, "250"), (1000, "1k"), (4000, "4k"), (12000, "12k")):
            if freq > f_max:
                continue
            frac = math.log(freq / f_min) / math.log(f_max / f_min)
            fy = sy + sh - int(frac * sh)
            draw.text((left - 8, fy), lbl, fill=DIM, font=load_font("mono", 11), anchor="rm")
            draw.line((left, fy, right, fy), fill="#263044", width=1)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)
    return out_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit WAV files and render darkroom spectrogram sheet.")
    parser.add_argument("wavs", nargs="+", help="One or more PCM WAV files to audit.")
    parser.add_argument("--out", required=True, help="Output directory for audio_audit.json and audio_audit_sheet.png.")
    parser.add_argument("--strict", action="store_true", help="Exit 1 if any WAV fails objective gates.")
    parser.add_argument("--max-peak-db", type=float, default=-0.5, help="Maximum allowed peak dBFS (default -0.5).")
    parser.add_argument("--min-peak-db", type=float, default=-50.0, help="Minimum allowed peak dBFS (default -50.0).")
    args = parser.parse_args(argv)

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    rendered_items: list[tuple[np.ndarray, int, dict[str, Any]]] = []
    reports: list[dict[str, Any]] = []
    for raw_p in args.wavs:
        p = Path(raw_p)
        if not p.is_file():
            raise FileNotFoundError(f"WAV not found: {p}")
        mono, sr, rep = analyze_wav(p, max_peak_db=args.max_peak_db, min_peak_db=args.min_peak_db)
        rendered_items.append((mono, sr, rep))
        reports.append(rep)

    sheet_path = render_audit_sheet(rendered_items, out_dir / "audio_audit_sheet.png")
    passed = all(r["passed"] for r in reports)
    summary = {
        "schema": "audio-craft-audit/v1",
        "passed": passed,
        "count": len(reports),
        "failedCount": sum(0 if r["passed"] else 1 for r in reports),
        "sheet": str(sheet_path) if sheet_path else None,
        "files": reports,
    }
    json_path = out_dir / "audio_audit.json"
    json_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0 if (passed or not args.strict) else 1


if __name__ == "__main__":
    raise SystemExit(main())
