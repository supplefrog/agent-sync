---
name: blender-iterative-render
description: >-
  Use whenever creating, editing, troubleshooting, or rendering Blender
  (.blend) scenes—especially small lighting, material, camera, mesh, or
  animation tweaks, before/after visual checks, or full-film Cycles pipelines.
  Enforces a tiny workspace footprint, stages fast keyframe/crop/clip previews
  before committing to full renders, and cleans up caches automatically.
---

# Blender Iterative Render

Keep Blender workspaces lean and verify edits with fast GPU-accelerated single-video or targeted previews before touching a full final render.

Why this exists: saving numbered `.blend` trials filled with packed textures, installing project-local `bpy` wheels, and launching multi-minute renders for minor edits wastes tens of gigabytes and floods directories so every agent burns tokens rediscovering what is current.

## Bundled Tool

Use [scripts/blender_preview.py](scripts/blender_preview.py) for structural inspection, fast keyframe/crop/clip previews, interactive before/after HTML sheets, and workspace hygiene checks.

- Blender commands run through installed Blender (zero project-local `bpy` installs):
  `blender --factory-startup -b <scene.blend> --python "<skill-dir>/scripts/blender_preview.py" -- <subcommand> ...`
- `compare-html` and `clean` also run under plain system Python 3.

## 1. Workspace Contract & Anti-Bloat Rules

Keep a single fixed layout per project so files never sprawl:

```text
<project>/
├── scene/
│   ├── working.blend        # Active editable scene
│   └── prev.blend           # Single rolling backup (max 2 working .blend files)
├── assets/                  # External textures, HDRIs, audio (referenced via //assets/...)
├── scripts/                 # Maintained scene/render scripts (edited in place)
├── preview/
│   ├── before/              # Previous pass PNGs for split-wipe comparison
│   ├── current/             # Latest pass PNGs
│   ├── clip.mp4             # Latest short-window preview clip
│   ├── review.html          # Self-contained interactive before/after review
│   └── last.log             # Overwritten per preview run
├── renders/
│   └── final/               # Active resumable PNG sequence (only after approval)
└── outputs/                 # Approved final deliverables only
```

Follow these invariants across every edit:

- **Enforce a 2-`.blend` rolling cap:** Never save suffixed trials (`_v2`, `_test`, `_fixed`, `_final_new`, `trial.blend`). Before saving a new `working.blend`, move the previous `working.blend` to `prev.blend` (overwriting older `prev.blend`), and set `bpy.context.preferences.filepaths.save_version = 0` so Blender does not generate `.blend1`/`.blend2` backups.
- **Keep assets external while iterating; pack only on delivery:** Store large textures and audio in `assets/` with relative `//assets/...` paths so `working.blend` stays small and fast to save. Pack textures/audio once when writing the final `outputs/<name> - editable.blend`. When editing an already-packed `.blend`, the 2-`.blend` rolling cap is mandatory—even a small packed file duplicated 20 times burns 10+ GB.
- **Never install `bpy` or package caches inside the project:** Run installed Blender (`--factory-startup -b ... --python ...`). Point `OPTIX_CACHE_PATH` and `CUDA_CACHE_PATH` to `%TEMP%/blender-cycles-cache` (`blender_preview.py` sets this automatically) so `optix7cache.db*` never pollutes the project root.
- **Overwrite preview slots and edit scripts in place:** Pass `--save-before` to `still`/`clip` so `preview/current/` rotates cleanly into `preview/before/`. Overwrite `preview/last.log` and edit existing helper scripts in place instead of spawning dozens of single-use `.py` files.

## 2. Staged Preview Ladder

Always choose the **cheapest preview that answers the question**—for a video render, default to **one fast single preview video**, not a mandatory parade of stills, `review.html`, and multiple split section clips.

### Live Progressive Video Previews (Default — "latest preview as it happens")
Render **one** fast GPU-accelerated preview MP4 that becomes playable right after the first chunk and updates cleanly in place as frames finish — **never force the user to wait until 100% completion or open an HTML sheet**:
```powershell
blender --factory-startup -b scene/working.blend --python "<skill-dir>/scripts/blender_preview.py" -- clip `
  --range full --step 2 --scale 50 --samples 4 --fast --delete-frames --flush-every 24 --clip-out preview/preview.mp4
```
- **Live progressive streaming (`--flush-every 24`, default on `clip`):** `preview/preview.mp4` is written atomically after the first 24 rendered frames (~seconds) and grows smoothly at every chunk via zero-reencode chunk concatenation (`-c:v copy` + `-movflags +faststart`), emitting flushed `{"event": "preview_updated", ...}` lines to stdout. If the output file is open in a Windows player during an intermediate flush, that flush skips safely (`preview_locked`) and final completion falls back to `<name>-latest.mp4` only if still locked.
- **Agent UX Rule:** Run long preview renders in the background and surface the playable `preview/preview.mp4` link to the user **as soon as the first `preview_updated` chunk or quick pass lands**, then update on completion — instead of blocking silently until 100% or building `review.html`.
- Add `--audio assets/mix.wav` when audio exists, or use `--engine eevee` / `--engine workbench` for near-instant pure motion/blocking previews.
- **Skip Stage 1 stills, `review.html`, and split section clips** unless the user explicitly asks for side-by-side still grading or localized crop debugging.
- Built-in GPU speedups: `blender_preview.py` enables `OPTIX` GPU rendering, switches the denoiser from slow CPU `OPENIMAGEDENOISE` to the **`OPTIX` GPU denoiser**, keeps `use_persistent_data = False` by default (preventing CUDA OOM on 6–8 GB GPUs with animated Geometry Nodes; opt in via `--persistent-data` only on higher-VRAM GPUs), and with `--fast` caps preview bounces (`4/2/2/4/6`, `volume=0`), sets adaptive threshold `0.1`, writes uncompressed fast temp PNGs (`compression=0`), and encodes with `ultrafast` (`--delete-frames` cleans temp PNGs chunk by chunk). Also keep `cycles.device = 'GPU'` and `cycles.denoiser = 'OPTIX'` saved in the working `.blend`.

### Stage 0 — Structural check (0s render)
Verify geometry, frame range, active camera, samples, and missing assets before rendering any pixels:
```powershell
blender --factory-startup -b scene/working.blend --python "<skill-dir>/scripts/blender_preview.py" -- inspect
```

### Stage 1 — Optional targeted keyframes or border crop (seconds; skip if 1 video suffices)
When debugging a localized shader, seam, or contact issue on 1–6 keyframes, render **only** those keyframes at low scale and samples, archiving the prior pass into `preview/before/`:
```powershell
blender --factory-startup -b scene/working.blend --python "<skill-dir>/scripts/blender_preview.py" -- still `
  --frames 1,569,577 --scale 50 --samples 6 --fast --save-before
```
- Use `--engine workbench` or `--engine eevee` for pure camera blocking, silhouette, or motion checks.
- Use `--crop x,y,w,h` (pixel region from top-left at native scene resolution) for localized shader, seam, or contact fixes so GPU time focuses solely on the edited region.

### Stage 2 — Optional short window & before/after HTML sheet (skip if 1 video suffices)
When isolating a short sub-window (`--step 2` is enough for pacing checks) or building an explicit before/after still comparison:
```powershell
blender --factory-startup -b scene/working.blend --python "<skill-dir>/scripts/blender_preview.py" -- clip `
  --range 555-590 --step 1 --scale 60 --samples 8 --fast --save-before --audio assets/mix.wav
python "<skill-dir>/scripts/blender_preview.py" compare-html --current preview/current --before preview/before --out preview/review.html
```
Only generate `review.html` when the user explicitly requests before/after still inspection; otherwise surface the progressive `preview/preview.mp4` link as it updates. (`still` also emits per-frame `still_ready` JSON events as each frame finishes.)

### Stage 3 — Final render commit gate
**Do not start a full-timeline, full-resolution Cycles render until the user explicitly approves the preview.** Once approved:
1. Lock the source `.blend` SHA-256 and render resumable PNGs into `renders/final/<short-sha>/`, skipping already-valid frames (`<frame>.png`).
2. Delete any superseded frame-cache directories under `renders/final/` immediately whenever the scene changes.
3. Encode `outputs/<name>.mp4`, verify exact frame count, FPS, duration, and audio sync (`ffprobe`), pack the final editable scene once into `outputs/`, and ask/clean `renders/final/` once verified.

## 3. Pre-Reply Hygiene Gate

Before ending a turn or handing off a Blender project, audit the workspace and clean stale leftovers:
```powershell
python "<skill-dir>/scripts/blender_preview.py" clean --root <project> --check
python "<skill-dir>/scripts/blender_preview.py" clean --root <project> --apply
```
Fix any warning where `> 2` `.blend` files exist outside `outputs/`, remove `.blend1`/`.blend2`, `optix7cache.db*`, `__pycache__`, and stale frame caches, and keep the directory clean for the next session.

## 4. Delegation & Media Boundary

- When delegating a small Blender edit or verification pass to another agent, give it the exact `.blend` path, affected frame numbers, exact `blender_preview.py` command, and explicit instruction not to create extra `.blend` files, `.venv`s, or unrequested full renders.
- Follow the active host/workspace media-routing rules when inspecting explicit imagery (for Antigravity/Gemini or Claude hosts, deliver `preview/review.html` directly to the user or delegate visual inspection of explicit frames to OpenAI `gpt-6.2-sol` via `pi` per `AGENTS.md` rather than viewing explicit media directly).
