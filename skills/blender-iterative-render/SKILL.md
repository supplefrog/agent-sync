---
name: blender-iterative-render
description: >-
  Use whenever creating, editing, troubleshooting, auditing, or rendering
  Blender (.blend) scenes—especially lighting, shader, camera, Geometry Nodes,
  mesh, or animation tweaks, regression checks against prior or original
  baselines, lookdev parameter sweeps, interactive before/after grading, or
  full-film Cycles pipelines. Enforces a tiny workspace footprint, prevents
  silent regressions to authored choreography, enables fast planner-to-executor
  blueprints, stages sub-10s lookdev or VRAM-safe progressive previews before
  final renders, and cleans up caches automatically.
---

# Blender Iterative Render

Keep Blender workspaces lean, prevent whack-a-mole regressions across passes, and verify every edit with the cheapest honest GPU preview before committing to a full render.

Why this exists: multi-pass Blender edits routinely spiral when agents save bloated `.blend` copies, rediscover scene structure from scratch at high reasoning cost, silently break untouched objects or authored choreography while fixing one metric, crash 6 GB GPUs mid-clip, or re-render entire timelines for tiny lookdev tweaks.

## Bundled Tool

Use [scripts/blender_preview.py](scripts/blender_preview.py) (with sibling modules [scripts/blender_audit.py](scripts/blender_audit.py) and [scripts/blender_review_html.py](scripts/blender_review_html.py)) for deep inspection, anti-regression diff audits, sub-10s lookdev sweeps, VRAM-safe progressive clips, interactive review HTML, and workspace hygiene.

- **Plain Python mode (recommended — auto-discovers installed Blender 5.x/4.x, zero project-local `bpy` installs):**
  `python "<skill-dir>/scripts/blender_preview.py" <subcommand> --blend scene/working.blend ...`
- **Direct Blender mode (also supported):**
  `blender --factory-startup -b scene/working.blend --python "<skill-dir>/scripts/blender_preview.py" -- <subcommand> ...`
- `diff-audit`, `compare-html`, and `clean` also work directly on cached JSON/PNGs without launching Blender.

## 1. Workspace Contract & Anti-Bloat Rules

Keep one fixed layout per project so files never sprawl:

```text
<project>/
├── scene/
│   ├── working.blend        # Active editable scene
│   └── prev.blend           # Single rolling backup (max 2 working .blend files)
├── assets/                  # External textures, HDRIs, audio, linked node-group .blend libs
├── scripts/                 # Maintained scene/render scripts (edited in place)
├── preview/
│   ├── orig-snap.json       # Cached ~50 KB immutable baseline snapshot (captured once from orig)
│   ├── style/               # Fast lookdev crops, sweep PNGs, strip.png, lookdev.html
│   ├── before/              # Previous pass PNGs for split-wipe comparison
│   ├── current/             # Latest pass PNGs
│   ├── preview.mp4          # Live progressive single-video preview
│   └── last.log             # Overwritten per preview run
├── renders/
│   └── final/               # Active resumable PNG sequence (only after approval)
└── outputs/                 # Approved final deliverables only
```

Follow these invariants across every edit:

- **Enforce a 2-`.blend` rolling cap:** Never save suffixed trials (`_v2`, `_test`, `_fixed`, `trial.blend`). Before saving a new `working.blend`, overwrite `prev.blend` with the prior `working.blend`, and set `bpy.context.preferences.filepaths.save_version = 0` so Blender does not generate `.blend1`/`.blend2` files.
- **Keep assets & reusable node groups external while iterating; pack only on delivery:** Keep large images, audio, and shared procedural shader/GeoNodes libraries external (`//assets/...`, linked with `link=True`) so `working.blend` stays small and fast to load/save. Pack assets once into `outputs/<name> - editable.blend` on final delivery.
- **Keep driver caches and Python environments out of the project:** Never install `bpy` or `.venv` inside the project. `blender_preview.py` redirects `OPTIX_CACHE_PATH` and `CUDA_CACHE_PATH` to `%TEMP%/blender-cycles-cache` automatically so `optix7cache.db*` never pollutes the repo.
- **Prefer stateless CLI + in-process batching over Blender MCP or a persistent daemon:** On 400–600 MB animated `.blend` scenes, Blender loads binary datablocks in ~1.5 s, whereas always-on Blender MCP servers burn ~5–7k context tokens per turn, expose an unauthenticated localhost socket, hang on long operations in headless mode, and a persistent daemon accumulates CUDA/OptiX VRAM fragmentation across frames. Use `blender_preview.py` CLI batching for headless pipelines; only use official Blender Lab MCP if the user explicitly wants live interactive GUI co-editing.

## 2. Anti-Regression & Authored-Choreography Contract

**Core rule:** *Never silently alter authored user choreography, timing windows, or untouched objects without asking.*

Why: enforcing an invented metric (e.g. forcing monotonic closing radii) can erase authored end-of-shot animation; rebuilding a cache or modifier can wipe out subtle silhouette harmonics, bloat adjacent parts, or introduce localized mesh kinks/bends on objects you did not mean to touch.

1. **Capture the immutable original baseline ONCE** (before your first edit, ~50 KB JSON — avoids keeping a 3rd 600 MB `.blend` on disk):
   ```powershell
   python "<skill-dir>/scripts/blender_preview.py" snapshot --blend scene/working.blend --out preview/orig-snap.json
   ```
2. **Audit EVERY scene edit BEFORE returning to the user** by running `diff-audit` against `prev.blend` and `preview/orig-snap.json`, declaring your exact intended edit scope (`--allowed-objects`, `--allowed-categories`, where `lookdev` expands to `lighting,materials,compositor`):
   ```powershell
   python "<skill-dir>/scripts/blender_preview.py" diff-audit `
     --working scene/working.blend --prev scene/prev.blend --orig preview/orig-snap.json `
     --allowed-objects HeroObject --allowed-categories modifiers,materials `
     --fail-on-regression
   ```
   - Automatically checks per-object world bounding-box/scale envelopes across sampled frames, modifier stacks/enabled states/GeoNodes inputs, material sockets, camera/light/exposure curves, compositor changes, mesh sanity (NaN/Inf, degenerate face regressions, frame-to-frame jump spikes, localized edge-kink spikes, axial bend spikes, cross-section contour flattening), and **opening/middle/closing authored motion preservation**.
   - Optionally attach domain-specific numeric bounds via `--contract scripts/invariants.json` (`csv`, `object_bbox`, or `expr` metrics with `min`, `max`, `eq`, `max_delta_from_prev`, `max_delta_from_orig`).
   - Review the **Side-Effects & Diff Report** before reporting done: fix unintended regressions immediately, or ask the user explicitly before keeping any drift to authored choreography.

## 3. Smart-Planner -> Executor Split (Edit Blueprints)

Stop burning high/xhigh executor reasoning rediscovering object names, modifier order, Blender 5.x API changes, or hidden datablock couplings on every pass:

1. **Planner runs `inspect --deep --compact` ONCE (~3–10 s):**
   ```powershell
   python "<skill-dir>/scripts/blender_preview.py" inspect --deep --compact --blend scene/working.blend --out preview/deep.json
   ```
   This single JSON dumps complete ordered modifier stacks, live Geometry Nodes input paths (`mod.properties.inputs.<Socket_ID>.value` on Blender 5.3+ vs `mod["Socket_ID"]` on 4.x), Slotted Action F-curve digests, material node sockets, drivers, `api_notes`, and **`shared_dependencies`** (highlighting materials/node-groups shared across multiple objects so edits never leak onto bystanders).
2. **Planner writes a zero-ambiguity Edit Blueprint** containing:
   - Exact object, modifier, node, socket/access paths, and formulas.
   - Explicit shared-datablock guards (e.g., copy shared material/node-group before editing one object) and untouched objects/windows.
   - Exact post-edit `diff-audit --fail-on-regression` and preview commands.
3. **Delegate execution to `pi` (`openai-codex/gpt-6.2-sol`):**
   - Use `thinking: "medium"` for concrete, single-pass blueprints (parameter/shader/lighting/modifier-input edits with exact paths).
   - Use `thinking: "high"` for complex multi-constraint geometry, rigging, or custom solver edits.

## 4. Task-Matched Preview Fast Paths

Choose the **cheapest preview that honestly answers the question**:

### A. Small Style / Lookdev Tweaks (`style-preview` — ~6–20 s, never re-render a full clip)
For lighting, exposure/gamma, AgX look, tint, roughness, SSS, specular, DoF, or compositor tweaks:
```powershell
# 1) Native-res border crop on 1 hero frame (25% area, ~8-13 s cold even on 600 MB scenes)
python "<skill-dir>/scripts/blender_preview.py" style-preview --blend scene/working.blend `
  --frames 180 --crop-center 0.5 --scale 100 --samples 6 --out preview/style --no-html

# 2) In-process non-destructive parameter sweep + contact strip + unified live-grade HTML
python "<skill-dir>/scripts/blender_preview.py" style-preview --blend scene/working.blend `
  --frames 180 --sweep "exposure=-0.4,0.0,0.4" --scale 50 --samples 4 `
  --out preview/style --strip preview/style/strip.png --html preview/style/lookdev.html
```
- Supported `--sweep` targets: `exposure`, `gamma`, `look`, `cam.fstop`, `light:<name|*>.<energy|energy_scale|temp_tint>`, `mat:<Mat[:Node]|*>.<Socket>`, `prop:<bpy_path>`. Automatically mutes conflicting F-curves/drivers during variant renders and restores everything without modifying the `.blend`.
- `lookdev.html` gives the user one unified interactive panel (variant grid, variant A/B split wipe, side-by-side compare, live Exposure/Contrast/Gamma/Sat/Temp/Tint sliders, interactive RGB/Luma tone curves, zoom, reset, and copyable Blender-mapped JSON) instead of guessing blindly across slow renders.

### B. Pure Motion / Timing / Blocking Checks (Playblast — fastest, zero Cycles VRAM risk)
Before spending Cycles GPU time on timing, silhouette, or camera-blocking checks, render a fast playblast (automatically disables heavy compositor stacks with `--fast`):
```powershell
python "<skill-dir>/scripts/blender_preview.py" clip --blend scene/working.blend `
  --range full --step 2 --engine workbench --scale 50 --fast --delete-frames --clip-out preview/playblast.mp4
```
Use `--engine eevee` when lighting/material silhouettes also matter during motion blocking.

### C. Motion & Full-Shot Cycles Previews (`clip` — Live Progressive MP4 + VRAM-Safe Recycling)
For motion/animation verification in Cycles, render **one** progressive OptiX GPU preview MP4 that becomes playable after the first chunk and updates cleanly in place:
```powershell
python "<skill-dir>/scripts/blender_preview.py" clip --blend scene/working.blend `
  --range full --step 2 --scale 50 --samples 4 --fast --delete-frames `
  --flush-every 24 --batch-frames 48 --clip-out preview/preview.mp4
```
- **Live progressive streaming (`--flush-every 24`):** Updates `preview/preview.mp4` atomically via zero-reencode chunk concat (`-c:v copy -movflags +faststart`), emitting `{"event": "preview_updated", ...}`. Run long clips in the background and share the playable `preview/preview.mp4` link as soon as the first chunk lands instead of blocking until 100%.
- **VRAM-safe worker recycling & OOM recovery (`--batch-frames 48`, auto-enabled on Cycles > 48 frames):** Recycles fresh Blender subprocesses per batch (~4% overhead) so 6 GB GPUs (e.g. RTX 3060 Laptop) never accumulate CUDA/OptiX allocator fragmentation or abort mid-render. If a worker hits CUDA OOM, `Illegal address in CUDA queue`, or stalls (`--frame-timeout 180`), completed PNGs are preserved, the trigger frame retries on alternate GPU (`CUDA` + `--safe-bvh` `STATIC_BVH` + 192 px tiles) and falls back to `CPU` if needed, and remaining frames continue on a fresh GPU worker.
- **Skip `still`, `compare-html`, and split section clips** unless the user explicitly asks for still grading or localized crop debugging. Add `--audio assets/mix.wav` when synced audio exists.

### D. Final Render Commit Gate
**Never start a full-resolution, full-timeline Cycles render until the user approves the preview.** Once approved:
1. Lock the source `.blend` SHA-256 and render resumable PNGs into `renders/final/<short-sha>/`, skipping valid existing `<frame>.png`.
2. Delete superseded frame-cache directories under `renders/final/` whenever the scene changes.
3. Encode `outputs/<name>.mp4`, verify exact frame count, FPS, duration, and audio sync (`ffprobe`), pack final assets once into `outputs/<name> - editable.blend`, and clean `renders/final/` once verified.

## 5. Pre-Reply Hygiene & Media Routing Gate

Before ending a turn or handing off a Blender project:
```powershell
python "<skill-dir>/scripts/blender_preview.py" clean --root <project> --check
python "<skill-dir>/scripts/blender_preview.py" clean --root <project> --apply
```
Resolve any warning where `> 2` `.blend` files exist outside `outputs/`, remove `.blend1`/`.blend2`, `optix7cache.db*`, `__pycache__`, and stale frame caches.

**Media boundary:** Never route sexually explicit frames or video through Gemini/Neon or Claude multimodal inputs. Inspect scenes structurally via `inspect --deep` / `diff-audit` / CSV metrics, deliver `preview/style/lookdev.html` or `preview/preview.mp4` directly to the user, or delegate explicit frame inspection to `pi` (`openai-codex/gpt-6.2-sol`) per `AGENTS.md`.
