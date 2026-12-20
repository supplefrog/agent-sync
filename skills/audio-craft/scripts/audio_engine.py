"""Zero-install acoustic DSP, occlusion, phrase-slicing, and modal foley engine.

Uses ONLY Python stdlib + NumPy + system `ffmpeg` (including built-in `rubberband`,
`afir`, `loudnorm`). Designed for Blender film audio, offline web/extension micro-samples,
and music/foley sound design without SciPy, Librosa, or heavy DAW installs.
"""
from __future__ import annotations

import json
import math
import subprocess
import wave
from pathlib import Path
from typing import Any, Callable

import numpy as np

SR_DEFAULT = 48000
TAU = 2.0 * math.pi


def dbfs(val: float) -> float:
    return 20.0 * math.log10(max(abs(float(val)), 1e-12))


def peak(x: np.ndarray) -> float:
    arr = np.asarray(x, dtype=np.float64)
    return float(np.max(np.abs(arr))) if arr.size else 0.0


def rms(x: np.ndarray) -> float:
    arr = np.asarray(x, dtype=np.float64)
    return float(np.sqrt(np.mean(arr * arr))) if arr.size else 0.0


def to_stereo(x: np.ndarray) -> np.ndarray:
    arr = np.asarray(x, dtype=np.float64)
    if arr.ndim == 1:
        return np.column_stack([arr, arr])
    if arr.shape[1] == 1:
        return np.column_stack([arr[:, 0], arr[:, 0]])
    return arr[:, :2].copy()


def to_mono(x: np.ndarray) -> np.ndarray:
    arr = np.asarray(x, dtype=np.float64)
    return arr.mean(axis=1) if arr.ndim == 2 else arr.copy()


def curve_hermite(
    t: np.ndarray | float,
    knots: tuple[float, ...] | list[float],
    values: tuple[float, ...] | list[float],
    log: bool = False,
) -> np.ndarray:
    """C1 smoothstep interpolation over control points (never audio samples)."""
    t_arr = np.asarray(t, dtype=np.float64)
    a = np.asarray(knots, dtype=np.float64)
    b = np.asarray(values, dtype=np.float64)
    if log:
        b = np.log(np.maximum(b, 1e-9))
    idx = np.searchsorted(a, t_arr).clip(1, len(a) - 1)
    u = ((t_arr - a[idx - 1]) / np.maximum(a[idx] - a[idx - 1], 1e-12)).clip(0.0, 1.0)
    v = b[idx - 1] + (b[idx] - b[idx - 1]) * u * u * (3.0 - 2.0 * u)
    return np.exp(v) if log else v


def raised_cosine_fade(
    x: np.ndarray,
    fade_in_s: float = 0.012,
    fade_out_s: float = 0.040,
    sr: int = SR_DEFAULT,
) -> np.ndarray:
    y = np.asarray(x, dtype=np.float64).copy()
    n = y.shape[0]
    if n < 4:
        return y
    fi = min(n // 2, max(0, int(round(fade_in_s * sr))))
    fo = min(n // 2, max(0, int(round(fade_out_s * sr))))
    if fi > 1:
        w = 0.5 - 0.5 * np.cos(np.linspace(0.0, math.pi, fi))
        y[:fi] *= w if y.ndim == 1 else w[:, None]
    if fo > 1:
        w = 0.5 + 0.5 * np.cos(np.linspace(0.0, math.pi, fo))
        y[-fo:] *= w if y.ndim == 1 else w[:, None]
    return y


def load_approved_manifest(manifest_path: str | Path) -> dict[str, Path]:
    """Return mapping of approved recording filenames -> verified local Paths."""
    mp = Path(manifest_path)
    data = json.loads(mp.read_text(encoding="utf-8"))
    recs = data.get("recordings", {})
    approved: dict[str, Path] = {}
    for name, info in recs.items():
        if isinstance(info, dict) and info.get("status") == "approved":
            p = mp.parent / name
            if p.is_file():
                approved[name] = p
    return approved


def decode_audio(path: str | Path, sr: int = SR_DEFAULT, mono: bool = False) -> np.ndarray:
    """Decode any ffmpeg-readable audio file to float64 @ `sr` Hz."""
    ch = 1 if mono else 2
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error",
        "-i", str(path), "-ar", str(sr), "-ac", str(ch), "-f", "f32le", "pipe:1",
    ]
    raw = subprocess.check_output(cmd)
    arr = np.frombuffer(raw, dtype="<f4").astype(np.float64)
    return arr if mono else arr.reshape(-1, 2)


def write_wav(path: str | Path, data: np.ndarray, sr: int = SR_DEFAULT, bits: int = 16) -> Path:
    """Write stereo or mono float64 [-1, 1] array to exact 16-bit or 24-bit PCM WAV."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    arr = np.asarray(data, dtype=np.float64)
    if not np.isfinite(arr).all():
        raise ValueError(f"Non-finite audio samples before writing {out}")
    if arr.ndim == 1:
        channels = 1
        flat = arr
    else:
        channels = arr.shape[1]
        flat = arr.reshape(-1)
    clipped = np.clip(flat, -0.999999, 0.999999)
    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(channels)
        wf.setframerate(sr)
        if bits == 24:
            wf.setsampwidth(3)
            ints = np.rint(clipped * 8388607.0).astype("<i4")
            wf.writeframes(ints.view(np.uint8).reshape(-1, 4)[:, :3].tobytes())
        elif bits == 16:
            wf.setsampwidth(2)
            ints = np.rint(clipped * 32767.0).astype("<i2")
            wf.writeframes(ints.tobytes())
        else:
            raise ValueError(f"Unsupported bit depth: {bits} (use 16 or 24)")
    return out


def encode_audio(wav_path: str | Path, out_path: str | Path, bitrate: str = "192k") -> Path:
    """Transcode WAV to .m4a / .ogg / .opus / .mp3 via system ffmpeg."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    ext = out.suffix.lower()
    codec = {
        ".m4a": ["-c:a", "aac", "-b:a", bitrate],
        ".ogg": ["-c:a", "libvorbis", "-b:a", bitrate],
        ".opus": ["-c:a", "libopus", "-b:a", bitrate],
        ".mp3": ["-c:a", "libmp3lame", "-b:a", bitrate],
    }.get(ext, ["-b:a", bitrate])
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(wav_path), *codec, str(out)],
        check=True,
    )
    return out


def fft_bandpass(
    x: np.ndarray,
    lo_hz: float | None = None,
    hi_hz: float | None = None,
    order: int = 4,
    sr: int = SR_DEFAULT,
) -> np.ndarray:
    """Zero-phase smooth Butterworth-magnitude FFT bandpass filter (mono or stereo)."""
    arr = np.asarray(x, dtype=np.float64)
    is_1d = arr.ndim == 1
    if is_1d:
        arr = arr[:, None]
    n = arr.shape[0]
    nfft = 1 << (n + 2047).bit_length()
    freqs = np.fft.rfftfreq(nfft, d=1.0 / sr)
    h = np.ones_like(freqs)
    if lo_hz is not None and lo_hz > 0.0:
        f_safe = np.maximum(freqs, 1e-6)
        h /= np.sqrt(1.0 + (lo_hz / f_safe) ** (2 * order))
        h[0] = 0.0
    if hi_hz is not None and hi_hz > 0.0:
        h /= np.sqrt(1.0 + (freqs / hi_hz) ** (2 * order))
    y = np.fft.irfft(np.fft.rfft(arr, n=nfft, axis=0) * h[:, None], n=nfft, axis=0)[:n]
    return y[:, 0] if is_1d else y


def varispeed_sinc(x: np.ndarray, rate: float) -> tuple[np.ndarray, float]:
    """Bandlimited padded Fourier sinc resampling (>85 dB alias rejection).

    `rate > 1` plays faster/higher pitch; `rate < 1` plays slower/deeper.
    Returns `(resampled_audio, realized_rate)`.
    """
    arr = np.asarray(x, dtype=np.float64)
    if abs(rate - 1.0) < 1e-5:
        return arr.copy(), 1.0
    is_1d = arr.ndim == 1
    if is_1d:
        arr = arr[:, None]
    n_in = arr.shape[0]
    pad = min(2048, max(256, n_in // 4))
    n_fft = 1 << (n_in + 2 * pad - 1).bit_length()
    m_fft = max(64, 32 * round((n_fft / rate) / 32))
    padded = np.pad(arr, ((pad, n_fft - n_in - pad), (0, 0)))
    spec = np.fft.rfft(padded, axis=0)
    edge = min(n_fft, m_fft) // 2
    roll = max(2, edge // 25)
    taper = 0.5 + 0.5 * np.cos(np.arange(roll, dtype=np.float64) * math.pi / roll)
    spec[edge - roll : edge] *= taper[:, None]
    spec[edge:] = 0.0
    y = np.fft.irfft(spec, n=m_fft, axis=0) * (m_fft / n_fft)
    start = round(pad * m_fft / n_fft)
    length = max(4, round(n_in * m_fft / n_fft))
    out = y[start : start + length]
    realized = n_fft / m_fft
    return (out[:, 0] if is_1d else out), realized


def rubberband_shift(
    x: np.ndarray,
    pitch: float = 1.0,
    tempo: float = 1.0,
    preserve_formant: bool = True,
    sr: int = SR_DEFAULT,
) -> np.ndarray:
    """Formant-preserving pitch/tempo shift via system ffmpeg `rubberband` filter."""
    arr = np.asarray(x, dtype=np.float64)
    is_1d = arr.ndim == 1
    ch = 1 if is_1d else arr.shape[1]
    pad = int(round(0.14 * sr))
    padded = np.pad(arr, (pad, pad)) if is_1d else np.pad(arr, ((pad, pad), (0, 0)))
    formant_opt = "preserved" if preserve_formant else "shifted"
    fx = (
        f"rubberband=pitch={pitch:.6f}:tempo={tempo:.6f}:"
        f"formant={formant_opt}:pitchq=quality:transients=mixed:detector=soft"
    )
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error",
        "-f", "f32le", "-ar", str(sr), "-ac", str(ch), "-i", "pipe:0",
        "-af", fx, "-ar", str(sr), "-ac", str(ch), "-f", "f32le", "pipe:1",
    ]
    raw = subprocess.check_output(cmd, input=padded.astype("<f4").tobytes())
    out = np.frombuffer(raw, dtype="<f4").astype(np.float64)
    if not is_1d:
        out = out.reshape(-1, ch)
    # Trim excess silence around Rubber Band's variable lookahead latency without ever chopping tails
    mono = to_mono(out)
    active = np.flatnonzero(np.abs(mono) > max(peak(mono) * 1e-3, 1e-5))
    if len(active) > 0:
        margin = int(round(0.025 * sr))
        start = max(0, int(active[0]) - margin)
        end = min(out.shape[0], int(active[-1]) + margin)
    else:
        start, end = 0, out.shape[0]
    return raised_cosine_fade(out[start:end], 0.015, 0.055, sr=sr)


def find_valley(
    x: np.ndarray,
    approx_s: float,
    search_s: float = 0.08,
    window_ms: float = 14.0,
    sr: int = SR_DEFAULT,
) -> tuple[int, float]:
    """Locate the lowest-RMS energy valley near `approx_s` (returns `(sample_idx, rms_dbfs)`)."""
    mono = to_mono(x)
    half_w = max(8, int(round(0.5 * window_ms * 0.001 * sr)))
    step = max(1, int(round(0.001 * sr)))
    left = max(half_w, int(round((approx_s - search_s) * sr)))
    right = min(len(mono) - half_w, int(round((approx_s + search_s) * sr)))
    if right <= left:
        idx = int(np.clip(round(approx_s * sr), 0, max(0, len(mono) - 1)))
        return idx, dbfs(rms(mono[max(0, idx - half_w) : min(len(mono), idx + half_w)]))
    seg = mono[left - half_w : right + half_w]
    frames = np.lib.stride_tricks.sliding_window_view(seg, 2 * half_w)[::step]
    e = np.mean(frames * frames, axis=-1)
    best = int(np.argmin(e))
    return left + best * step, round(dbfs(math.sqrt(float(e[best]))), 2)


def cut_phrase_valley(
    x: np.ndarray,
    start_s: float,
    end_s: float,
    search_s: float = 0.06,
    fade_in_s: float = 0.016,
    fade_out_s: float = 0.045,
    max_boundary_db: float | None = None,
    sr: int = SR_DEFAULT,
) -> tuple[np.ndarray, float, float]:
    """Slice a clean phrase anchored at energy valleys (eliminates abrupt cutoffs)."""
    i, db0 = find_valley(x, start_s, search_s=search_s, sr=sr)
    j, db1 = find_valley(x, end_s, search_s=search_s, sr=sr)
    if j <= i + 16:
        raise ValueError(f"Empty phrase valley slice ({start_s}s..{end_s}s -> {i}..{j})")
    if max_boundary_db is not None and max(db0, db1) > max_boundary_db:
        raise ValueError(
            f"Boundary not quiet enough ({db0} / {db1} dBFS > {max_boundary_db} dBFS) at {i/sr:.3f}..{j/sr:.3f}s"
        )
    return raised_cosine_fade(x[i:j], fade_in_s, fade_out_s, sr=sr), i / sr, j / sr


def extract_phrase_pool(
    x: np.ndarray,
    min_dur_s: float = 0.30,
    max_dur_s: float = 3.20,
    silence_db: float | None = None,
    min_gap_s: float = 0.12,
    pad_s: float = 0.035,
    fade_in_s: float = 0.018,
    fade_out_s: float = 0.055,
    sr: int = SR_DEFAULT,
) -> list[dict[str, Any]]:
    """Auto-segment a recording into distinct quiet-bounded phrases for round-robin playback.

    When `silence_db` is None, automatically adapts to the recording's room-noise floor.
    """
    mono = to_mono(x)
    win = int(round(0.020 * sr))
    hop = int(round(0.010 * sr))
    if len(mono) < win * 2:
        return []
    frames = np.lib.stride_tricks.sliding_window_view(mono, win)[::hop]
    rms_arr = np.sqrt(np.mean(frames * frames, axis=-1) + 1e-18)
    if silence_db is None:
        rms_db = 20.0 * np.log10(np.maximum(rms_arr, 1e-12))
        floor_db = float(np.percentile(rms_db, 18))
        top_db = float(np.percentile(rms_db, 96))
        thresh_db = min(top_db - 10.0, max(floor_db + 6.5, top_db - 24.0))
    else:
        thresh_db = silence_db
    thresh = 10.0 ** (thresh_db / 20.0)
    active = rms_arr >= thresh
    min_gap_frames = max(1, int(round(min_gap_s / 0.010)))

    # Bridge gaps shorter than min_gap_s
    bridged = active.copy()
    gap = 0
    in_seg = False
    for idx in range(len(bridged)):
        if bridged[idx]:
            if in_seg and 0 < gap < min_gap_frames:
                bridged[idx - gap : idx] = True
            in_seg = True
            gap = 0
        elif in_seg:
            gap += 1

    phrases: list[dict[str, Any]] = []
    idx = 0
    n_f = len(bridged)
    while idx < n_f:
        if not bridged[idx]:
            idx += 1
            continue
        start_f = idx
        while idx < n_f and bridged[idx]:
            idx += 1
        end_f = idx
        dur_s = (end_f - start_f) * 0.010
        if min_dur_s <= dur_s <= max_dur_s:
            s0 = max(0, start_f * hop - int(round(pad_s * sr)))
            s1 = min(len(mono), end_f * hop + win + int(round(pad_s * sr)))
            clip = raised_cosine_fade(x[s0:s1], fade_in_s, fade_out_s, sr=sr)
            phrases.append({
                "start_s": round(s0 / sr, 4),
                "end_s": round(s1 / sr, 4),
                "duration_s": round((s1 - s0) / sr, 4),
                "rms_dbfs": round(dbfs(rms(clip)), 2),
                "audio": clip,
            })
    return phrases


def wola_filter(
    x: np.ndarray,
    response_fn: Callable[[np.ndarray, np.ndarray], np.ndarray],
    n_fft: int = 4096,
    sr: int = SR_DEFAULT,
) -> np.ndarray:
    """75%-overlap centered Hann^2 COLA time-varying spectral filter (<1e-10 unity error)."""
    arr = np.asarray(x, dtype=np.float64)
    if arr.ndim == 2:
        return np.column_stack([wola_filter(arr[:, c], response_fn, n_fft=n_fft, sr=sr) for c in range(arr.shape[1])])
    hop = n_fft // 4
    win = np.hanning(n_fft + 1)[:-1]
    padded = np.pad(arr, n_fft)
    frames = np.lib.stride_tricks.sliding_window_view(padded, n_fft)[::hop]
    y = np.zeros_like(padded)
    freqs = np.fft.rfftfreq(n_fft, 1.0 / sr)[None, :]
    for i in range(0, len(frames), 48):
        block = frames[i : i + 48]
        t_col = ((i + np.arange(len(block), dtype=np.float64)) * hop - n_fft / 2.0)[:, None] / sr
        spec = np.fft.rfft(block * win, axis=-1)
        spec *= response_fn(t_col, freqs)
        shaped = np.fft.irfft(spec, n=n_fft, axis=-1) * (win / 1.5)
        for j, frame in enumerate(shaped):
            start = (i + j) * hop
            y[start : start + n_fft] += frame
    return y[n_fft : n_fft + len(arr)]


def diffuse_stereo(
    x: np.ndarray,
    seed: int = 4041,
    mix: float | np.ndarray = 0.18,
    tail_s: float = 0.28,
    lo_hz: float = 65.0,
    hi_hz: float = 1600.0,
    stereo_corr: float = 0.72,
    sr: int = SR_DEFAULT,
) -> np.ndarray:
    """Tap-free smooth stereo velvet diffusion IR (zero metallic comb resonance).

    `stereo_corr` in [0, 1] controls stereo focus (0.72 = natural room, 0.94+ = tight localized visceral cavity).
    """
    arr = to_stereo(x)
    rng = np.random.default_rng(seed)
    n_t = max(64, int(round(tail_s * sr)))
    t = np.arange(n_t, dtype=np.float64) / sr
    env = (1.0 - np.exp(-t / 0.004)) ** 2 * np.exp(-6.9 * t / max(tail_s, 1e-3))
    n_fft = 1 << (arr.shape[0] + n_t - 2).bit_length()
    mid_noise = rng.normal(size=n_t)
    corr = float(np.clip(stereo_corr, 0.0, 1.0))
    side_w = math.sqrt(max(0.0, 1.0 - corr * corr))
    out = np.empty_like(arr)
    for ch in range(2):
        ir = fft_bandpass(corr * mid_noise + side_w * rng.normal(size=n_t), lo_hz, hi_hz, order=2, sr=sr) * env
        ir_rms = max(rms(ir), 1e-12)
        ir /= ir_rms * math.sqrt(n_t)
        wet = np.fft.irfft(np.fft.rfft(arr[:, ch], n=n_fft) * np.fft.rfft(ir, n=n_fft), n=n_fft)[: arr.shape[0]]
        out[:, ch] = arr[:, ch] + mix * wet
    return out


# Source-band-aware continuous physical occlusion profiles.
# Depth `d` in [0.0, 1.0]: 0.0 = open/direct, 1.0 = deepest barrier/cavity.
OCCLUSION_PROFILES: dict[str, dict[str, Any]] = {
    "full_band": {
        "fc_open": 16500.0, "fc_deep": 420.0, "order": 3,
        "loss_deep_db": -6.5, "body_hz": 285.0, "body_boost": 0.34,
        "diff_lo": 110.0, "diff_hi": 1650.0, "diff_mix_open": 0.09, "diff_mix_deep": 0.28,
        "stereo_corr": 0.78, "tail_s": 0.30, "n_fft": 2048,
    },
    "low_band": {
        # Calibrated for pre-muffled sources (<350 Hz, e.g. heartbeats / arterial pulses)
        "fc_open": 440.0, "fc_deep": 58.0, "order": 4,
        "loss_deep_db": -11.5, "body_hz": 62.0, "body_boost": 0.42,
        "diff_lo": 36.0, "diff_hi": 340.0, "diff_mix_open": 0.06, "diff_mix_deep": 0.28,
        "stereo_corr": 0.88, "tail_s": 0.32, "n_fft": 4096,
    },
    "abdominal_gi": {
        # Tightly localized visceral cavity: suppresses >740 Hz splash & avoids wide underwater stereo
        "fc_open": 740.0, "fc_deep": 260.0, "order": 4,
        "loss_deep_db": -5.0, "body_hz": 185.0, "body_boost": 0.58,
        "diff_lo": 65.0, "diff_hi": 680.0, "diff_mix_open": 0.10, "diff_mix_deep": 0.20,
        "stereo_corr": 0.96, "tail_s": 0.22, "n_fft": 4096,
    },
    "room_door": {
        "fc_open": 15000.0, "fc_deep": 620.0, "order": 3,
        "loss_deep_db": -9.0, "body_hz": 210.0, "body_boost": 0.25,
        "diff_lo": 85.0, "diff_hi": 2200.0, "diff_mix_open": 0.10, "diff_mix_deep": 0.34,
        "stereo_corr": 0.70, "tail_s": 0.42, "n_fft": 2048,
    },
}


def apply_continuous_occlusion(
    x: np.ndarray,
    depth_knots_s: tuple[float, ...] | list[float],
    depth_values: tuple[float, ...] | list[float],
    profile: str = "full_band",
    seed: int = 4041,
    sr: int = SR_DEFAULT,
) -> np.ndarray:
    """Apply smooth WOLA time-varying occlusion (`depth` in `[0, 1]`) + tap-free stereo diffusion."""
    if profile not in OCCLUSION_PROFILES:
        raise ValueError(f"Unknown occlusion profile '{profile}'. Choose from {sorted(OCCLUSION_PROFILES)}")
    p = OCCLUSION_PROFILES[profile]
    log_open = math.log(p["fc_open"])
    log_deep = math.log(p["fc_deep"])
    order2 = 2 * p["order"]
    body = p["body_hz"]

    def response(t: np.ndarray, f: np.ndarray) -> np.ndarray:
        d = curve_hermite(t, depth_knots_s, depth_values).clip(0.0, 1.0)
        fc = np.exp(log_open + d * (log_deep - log_open))
        loss_lin = 10.0 ** ((d * p["loss_deep_db"]) / 20.0)
        cavity = 1.0 + (p["body_boost"] * d) / (1.0 + ((f - body) / (0.55 * body)) ** 2)
        return cavity * loss_lin / np.sqrt(1.0 + (f / fc) ** order2)

    filtered = wola_filter(x, response, n_fft=p["n_fft"], sr=sr)
    t_s = np.arange(filtered.shape[0], dtype=np.float64) / sr
    d_curve = curve_hermite(t_s, depth_knots_s, depth_values).clip(0.0, 1.0)
    mix_curve = p["diff_mix_open"] + d_curve * (p["diff_mix_deep"] - p["diff_mix_open"])
    return diffuse_stereo(
        filtered,
        seed=seed,
        mix=mix_curve,
        tail_s=p["tail_s"],
        lo_hz=p["diff_lo"],
        hi_hz=p["diff_hi"],
        stereo_corr=p.get("stereo_corr", 0.72),
        sr=sr,
    )


def active_rms_normalize(
    x: np.ndarray,
    target_db: float = -20.0,
    gate_db: float = -48.0,
    peak_cap_db: float = -3.0,
    sr: int = SR_DEFAULT,
) -> np.ndarray:
    """Calibrate audio by active non-silent RMS with one linear scalar (zero compression)."""
    arr = np.asarray(x, dtype=np.float64)
    pk = peak(arr)
    if pk < 1e-10:
        return arr.copy()
    mono = to_mono(arr)
    win = max(32, int(round(0.050 * sr)))
    n_b = len(mono) // win
    if n_b < 2:
        act_rms = rms(arr)
    else:
        blk = mono[: n_b * win].reshape(n_b, win)
        b_rms = np.sqrt(np.mean(blk * blk, axis=1) + 1e-18)
        act = b_rms[b_rms >= 10.0 ** (gate_db / 20.0)]
        act_rms = float(np.sqrt(np.mean(act * act))) if len(act) else float(np.sqrt(np.mean(b_rms * b_rms)))
    gain = (10.0 ** (target_db / 20.0)) / max(act_rms, 1e-10)
    max_gain = (10.0 ** (peak_cap_db / 20.0)) / pk
    return arr * min(gain, max_gain)


def _swept_ring(t: np.ndarray, freq_hz: np.ndarray, tau_s: float, drive: np.ndarray, sr: int) -> np.ndarray:
    pole = np.exp(-t / max(tau_s, 1e-4) + 1j * (TAU / sr) * np.cumsum(freq_hz))
    return (pole * np.cumsum(drive / pole)).imag


def synthesize_modal_impact(
    material: str = "wood",
    velocity: float = 0.8,
    seed: int = 0,
    sr: int = SR_DEFAULT,
) -> np.ndarray:
    """Procedural rigid/hollow/compliant physical impact with +/-3% modal jitter & micro-texture."""
    specs = {
        "steel":  (0.55, 980.0,  [(1.0, 1.0, 0.16), (2.76, 0.72, 0.11), (5.40, 0.48, 0.065), (8.93, 0.25, 0.032)], (1800, 11000), 0.0018, 0.11),
        "wood":   (0.32, 340.0,  [(1.0, 1.0, 0.042), (2.42, 0.62, 0.025), (4.35, 0.34, 0.014), (6.80, 0.14, 0.009)], (450, 5200),  0.0028, 0.14),
        "rubber": (0.26, 138.0,  [(1.0, 1.0, 0.036), (1.72, 0.45, 0.018), (2.95, 0.18, 0.010)], (180, 1650),  0.0065, 0.16),
        "flesh":  (0.26, 108.0,  [(1.0, 1.0, 0.038), (1.58, 0.52, 0.020), (2.65, 0.22, 0.011)], (220, 2600),  0.0055, 0.15),
    }
    if material not in specs:
        raise ValueError(f"Unknown material '{material}'. Choose from {sorted(specs)}")
    dur_s, base_hz, modes, tex_band, exc_tau, room_mix = specs[material]
    rng = np.random.default_rng(seed)
    vel = float(np.clip(velocity, 0.15, 1.0))
    n = int(round(dur_s * sr))
    t = np.arange(n, dtype=np.float64) / sr

    # Short physical contact impulse + micro surface friction
    exc = np.exp(-((t - 0.0025) / exc_tau) ** 2)
    surf = fft_bandpass(rng.normal(size=n), tex_band[0], tex_band[1] * (0.65 + 0.35 * vel), order=2, sr=sr)
    surf *= np.exp(-t / (exc_tau * 3.5))
    drive = exc + 0.42 * surf

    body = np.zeros(n, dtype=np.float64)
    base_jitter = base_hz * rng.uniform(0.965, 1.035)
    for ratio, amp, tau in modes:
        f_mode = base_jitter * ratio * rng.uniform(0.975, 1.025)
        f_env = f_mode * (1.0 + 0.06 * np.exp(-t / 0.012))
        tau_j = tau * rng.uniform(0.92, 1.08) * (0.85 + 0.25 * vel)
        part = _swept_ring(t, f_env, tau_j, drive, sr)
        part_rms = max(rms(part), 1e-12)
        body += (part / part_rms) * amp

    # Add subtle tactile skin-slap/contact transient on soft materials
    body += (surf / max(rms(surf), 1e-12)) * (0.28 if material in ("flesh", "rubber") else 0.18)
    body = raised_cosine_fade(body, 0.0005, 0.045, sr=sr)
    body = body * (vel / max(peak(body), 1e-9)) * 0.72
    return diffuse_stereo(body, seed=seed + 911, mix=room_mix, tail_s=0.18, lo_hz=120.0, hi_hz=tex_band[1], sr=sr)


def synthesize_heartbeat(
    duration_s: float = 4.0,
    bpm_start: float = 68.0,
    bpm_end: float = 110.0,
    seed: int = 0,
    room_floor_db: float = -54.0,
    sr: int = SR_DEFAULT,
) -> np.ndarray:
    """Procedural dual-valve heartbeat (with subtle organic body-floor continuity)."""
    rng = np.random.default_rng(seed)
    n = int(round(duration_s * sr))
    buf = np.zeros(n, dtype=np.float64)
    # Organic low vascular floor so intervals between beats are never sterile digital silence
    floor = fft_bandpass(rng.normal(size=n), 28.0, 145.0, order=3, sr=sr)
    floor *= (10.0 ** (room_floor_db / 20.0)) / max(rms(floor), 1e-12)
    buf += floor

    slope = (bpm_end - bpm_start) / max(duration_s, 1e-3)
    k = 0
    while True:
        if abs(slope) < 1e-6:
            at = (k + 0.2) * (60.0 / bpm_start)
        else:
            disc = bpm_start ** 2 + 120.0 * slope * (k + 0.2)
            if disc <= 0:
                break
            at = (math.sqrt(disc) - bpm_start) / slope
        if at > duration_s - 0.35:
            break
        bpm_now = bpm_start + slope * at
        lag = max(0.18, 0.295 - 0.0012 * (bpm_now - 60.0))
        for second in (False, True):
            onset = at + (lag if second else 0.0)
            dur = 0.23 if second else 0.25
            t = np.arange(int(round(dur * sr)), dtype=np.float64) / sr
            f0 = (84.0 if second else 57.0) * rng.uniform(0.955, 1.045)
            decay = 0.027 if second else 0.038
            split = rng.uniform(0.012, 0.022)
            pulse = np.exp(-((t - 0.009) / 0.0025) ** 2) + 0.62 * np.exp(-((t - 0.009 - split) / 0.003) ** 2)
            pressure = pulse + 0.16 * rng.normal(size=len(t)) * np.exp(-((t - 0.028) / 0.021) ** 2)
            beat = np.zeros_like(t)
            for ratio, amp, tau_m in ((1.0, 0.94, 1.0), (1.41, 0.64, 0.83), (2.12, 0.48, 0.69), (3.3, 0.21, 0.48)):
                freq = f0 * ratio * (0.86 + 0.43 * np.exp(-t / 0.039))
                part = _swept_ring(t, freq, decay * tau_m, pressure, sr)
                beat += (part / max(rms(part), 1e-12)) * amp
            rasp = fft_bandpass(rng.normal(size=len(t)), 82.0, 380.0 if second else 265.0, order=3, sr=sr)
            rasp *= (1.0 - np.exp(-t / 0.007)) * np.exp(-t / 0.042)
            beat += (rasp / max(rms(rasp), 1e-12)) * 0.38
            beat = raised_cosine_fade(beat, 0.005, 0.055, sr=sr)
            gain = (0.64 if second else 1.0) * rng.uniform(0.95, 1.05) / max(peak(beat), 1e-9) * 0.55
            i0 = max(0, int(round((onset - 0.02) * sr)))
            i1 = min(n, i0 + len(beat))
            if i1 > i0:
                buf[i0:i1] += beat[: i1 - i0] * gain
        k += 1
    return raised_cosine_fade(buf, 0.015, 0.09, sr=sr)


def detect_abrupt_cutoffs(x: np.ndarray, sr: int = SR_DEFAULT) -> list[int]:
    """Flag abrupt hard-chop silence drops (>=22 dB collapse in 40 ms from >-33 to <-55 dBFS)."""
    mono = to_mono(x)
    win = max(16, int(round(0.010 * sr)))
    hop = max(8, int(round(0.005 * sr)))
    step_40 = 8
    n_w = (len(mono) - win) // hop + 1
    if n_w <= step_40:
        return []
    frames = np.lib.stride_tricks.sliding_window_view(mono, win)[::hop]
    rms_db = 20.0 * np.log10(np.maximum(np.sqrt(np.mean(frames * frames, axis=-1)), 1e-12))
    bad: list[int] = []
    for i in range(n_w - step_40):
        if rms_db[i] > -33.0 and rms_db[i + step_40] < -55.0 and (rms_db[i] - rms_db[i + step_40]) >= 22.0:
            bad.append(i * hop)
    return bad
