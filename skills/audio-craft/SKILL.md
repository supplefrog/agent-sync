---
name: audio-craft
description: Zero-install acoustic sound design, physical foley, continuous time-varying occlusion, formant-preserving resampling, and objective WAV/spectrogram auditing across Blender films, web/extension micro-samples, and audio production.
license: MIT
---

# Audio Craft

Build realistic, artifact-free soundscapes, foley, physical impacts, biological acoustics, and occlusion mixes using zero extra installs (`numpy` + `ffmpeg` with `rubberband` + stdlib `wave` + `PIL`).

## 1. Empirical Source Rule (Procedural vs. Hybrid)

Match the source to real acoustic physics instead of forcing procedural hacks past their physical ceiling, and never ban intentional creative primitives:

| Sound Class | Best Route | Why / Trap to Avoid |
|---|---|---|
| **Continuous occlusion, cavity/room IRs, binaural/stereo space** | **Pure DSP (`audio_engine.py`)** | `wola_filter` + `apply_continuous_occlusion` is physically exact, 54+ dB cleaner than static stepping, and renders in `< 1s`. Match the profile to source bandwidth (`low_band` sweeps `440 → 58 Hz` for sub-350 Hz heartbeats; `full_band` sweeps `16.5 kHz → 420 Hz` for open-air voices/foley). |
| **Synths, waves, audio-manipulation labs, rigid/hollow/compliant dry impacts** | **Pure DSP (`synthesize_modal_impact` / Web Audio)** | Pure sines, chiptune squares, raw noise, intentional mono, and deterministic clocks stay first-class whenever artistically intended. For physical objects (steel, wood, rubber, flesh), add `±2–4%` per-hit modal jitter, contact friction, and subtle tap-free room diffusion (`diffuse_stereo`). |
| **Biological heartbeat, wet/mushy/viscous foley, GI/stomach movement, human vocals/breath** | **Hybrid: ear-verified dry/CC0 recordings + DSP** | Pure procedural noise/formant synthesis hits a hard uncanny ceiling (`2.5–3.5/10`) on human voice and wet viscosity. Load only manifest-verified dry recordings (`load_approved_manifest`), slice silence-bounded multi-take pools (`extract_phrase_pool` / `cut_phrase_valley`), shift pitch/tempo without aliasing (`rubberband_shift` / `varispeed_sinc`), and shape occlusion dynamically (`abdominal_gi` suppresses `> 780 Hz` open-water splash). |

## 2. Zero-Install Toolkit ([audio_engine.py](scripts/audio_engine.py))

Import `audio_engine` directly from Python scripts (Blender film audio, offline micro-sample baking for web/Chrome extensions via `encode_audio` to `.ogg`/`.opus`/`.m4a`, or music stems):

- **No aliasing, no abrupt chops, no metallic comb reverb:** Prefer `varispeed_sinc` or `rubberband_shift` over linear `np.interp`, slice phrases on energy valleys (`cut_phrase_valley` / `extract_phrase_pool`) to prevent abrupt cutoffs and single-phrase looping, and use tap-free `diffuse_stereo` instead of sparse metallic delay taps.
- **Linear stem balance, co-located occlusion & ducking:** Calibrate stems with `active_rms_normalize` (single linear scalar, zero crest-squashing compression), match occlusion bandwidth across co-located sources (never leave breathing dry when voice in the same cavity is occluded), apply gentle sidechain/envelope ducking on secondary ambient/breath beds under primary vocal transients, and leave `>= 1.0 dB` headroom before PCM export (`write_wav(..., bits=16|24)`).

## 3. Mandatory Gate & Fresh Blind Listening Loop

Never certify audio from code review or numeric stats alone:

1. **Run the objective acoustic gate & spectrogram sheet ([audio_audit.py](scripts/audio_audit.py)):**
   ```powershell
   python "<skill>/scripts/audio_audit.py" out1.wav [out2.wav ...] --out <audit_dir> --strict
   ```
   Gates clipping, silence, `NaN`, DC offset (`> 0.015`), and abrupt slice cutoffs (`>= 22 dB` drop in `40 ms`), and renders a dual-resolution darkroom `audio_audit_sheet.png` + `audio_audit.json`. (For live browser Web Audio, use `frontend-ui-engineering/scripts/ui_audio_probe.cjs --strict`.)
2. **Fresh-context blind raw-`.wav` listening (`xhigh`, per `AGENTS.md` & `agent-loop`):** Hand the rendered `.wav` files + `audio_audit_sheet.png` (without builder narrative) to a fresh blind critic per `AGENTS.md` whose harness can natively listen to raw `.wav` audio (e.g., via native `read_file` audio playback). Fix **Blocking** defects (broken occlusion range, splashy/uncanny texture, obvious phrase looping, artifacts) in clean fresh rounds; ignore non-blocking nits.
