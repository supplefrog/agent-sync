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

Use [scripts/blender_preview.py](scripts/blender_preview.py) (with sibling modules [scripts/blender_audit.py](scripts/blender_audit.py), [scripts/blender_contract_v2.py](scripts/blender_contract_v2.py), [scripts/blender_assets.py](scripts/blender_assets.py), and [scripts/blender_review_html.py](scripts/blender_review_html.py)) for deep inspection, two-tier anti-regression diff audits, fast Clay-Cavity + Color-ID playblast gates, multi-option artistic `choice-sheet` pickers, sub-10s lookdev sweeps, CC0 asset discovery/fetch, VRAM-safe progressive clips, and workspace hygiene.

- **Plain Python mode (recommended — auto-discovers installed Blender 5.x/4.x, zero project-local `bpy` installs):**
  `python "<skill-dir>/scripts/blender_preview.py" <subcommand> --blend scene/working.blend ...`
- **Direct Blender mode (also supported):**
  `blender --factory-startup -b scene/working.blend --python "<skill-dir>/scripts/blender_preview.py" -- <subcommand> ...`
- `diff-audit`, `compare-html`, and `clean` also work directly on cached JSON/PNGs without launching Blender.

## 1. Workspace Contract & Anti-Bloat Rules

Keep one fixed layout per project so files never sprawl:

```text
<project>/
├── DESIGN_SPEC.md           # Cumulative user design spec (read FIRST on every pass/thread; append only, never wipe older rules)
├── AGENTS.md                # Project rules pointing every agent/thread to DESIGN_SPEC.md & immutable orig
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

- **Enforce a 2-`.blend` rolling cap + Clean-from-`ORIG` parametric rebuilds:** Never save suffixed trials (`_v2`, `_test`, `_fixed`, `trial.blend`). Keep the original user `.blend` as an immutable source asset (full SHA-256 locked via `snapshot --full-hash`), and when iterating > 2 passes on procedural/cached geometry or retimed animation, **rebuild cleanly from `ORIG` + versioned modular Python scripts** rather than mutating `prev.blend` cumulatively ("Ship of Theseus" drift). Build into a staging `.blend`, audit independently, and promote atomically only on pass. Before overwriting `working.blend`, rotate it to `prev.blend` (`save_version = 0`).
- **Prefer real CC0 assets & native physics over crude hand-coded placeholders:** Before sculpting organic rocks, props, PBR shaders, or faking fluid lofts by hand, search & fetch free CC0 assets (`blender_preview.py assets search|fetch --source polyhaven|ambientcg|extensions`) and use Blender 5.x's native physics/GeoNodes (**OpenVDB SDF `PointsToVolume -> GridMean -> GridToMesh` / `SDFGridBoolean`** or **Mantaflow high-viscosity liquid / SPH viscoelastic springs**) for realistic merging/breaking viscous liquids and mucus instead of rigid hand-lofted cylinders.
- **Fast Iteration vs Promotion Split (10× Faster Loops):** Keep `working.blend` / staging **uncompressed (`compress=False`)** during active lookdev so saves take `~1.5 s` and loads `< 1 s`; compress & pack only on final delivery. Pre-strip and downscale heavy external character/prop `.blend` libraries once into a lean local cache (`work/*_cache.blend`, gitignored). Provide a safe modular `--patch <subsystem>` mode in your build script (updating only mirror/pose, shaders, mucus, or debris without re-running 100s+ full-timeline BVH checks or double-retiming `scene` actions!), and run **ONE** full clean-from-`ORIG` build + full `1`-frame-step BVH + full `diff-audit` / `color-id` only at milestone/promotion gates.
- **Blender 5.3+ Cycles GPU Stability (Zero CUDA 700 Crashes):** On Blender 5.3 with shape-keyed meshes or `visible_shadow = False` / single-sided surfaces, prefer `--device cuda` with `debug_bvh_type = "STATIC_BVH"`, `debug_use_spatial_splits = False`, `use_auto_tile = False`, `use_persistent_data = False`, and **`Subsurface Weight = 0.0`** (including inside nested shader Node Groups!) on shadowless/single-sided meshes (use `Translucent BSDF` instead of Random Walk SSS). Render only the **3–7 affected frames** in a single Blender launch (`--scale 45..50 --samples 6..8 --no-html`) during tuning; render the full contact strip once targeted fixes pass.
- **Keep driver caches and Python environments out of the project:** Never install `bpy` or `.venv` inside the project. `blender_preview.py` redirects `OPTIX_CACHE_PATH` and `CUDA_CACHE_PATH` to `%TEMP%/blender-cycles-cache` automatically so `optix7cache.db*` never pollutes the repo.
- **Prefer stateless CLI + in-process batching over Blender MCP or a persistent daemon:** On 400–600 MB animated `.blend` scenes, Blender loads binary datablocks in ~1.5 s, whereas always-on Blender MCP servers burn ~5–7k context tokens per turn, expose an unauthenticated localhost socket, hang on long operations in headless mode, and a persistent daemon accumulates CUDA/OptiX VRAM fragmentation across frames. Use `blender_preview.py` CLI batching for headless pipelines; only use official Blender Lab MCP if the user explicitly wants live interactive GUI co-editing.

## 2. Anti-Regression & Authored-Choreography Contract

**Core rule:** *Never silently alter authored user choreography, timing windows, or untouched objects without asking.*

Why: enforcing an invented metric (e.g. forcing monotonic closing radii) can erase authored end-of-shot animation; rebuilding a cache or modifier can wipe out subtle silhouette harmonics, bloat adjacent parts, or introduce localized mesh kinks/bends on objects you did not mean to touch.

1. **Capture the immutable original baseline ONCE with full SHA-256 lock:**
   ```powershell
   python "<skill-dir>/scripts/blender_preview.py" snapshot --blend scene/orig.blend --full-hash --out preview/orig-snap.json
   ```
2. **Use Two-Tier Contracts (`blender-contract/v2` in `scripts/invariants.json`) to eliminate both silent drift AND over-rigidity:**
   - **`hard_user_rules` (non-waivable, blocking):** Put ONLY explicit user-stated rules here (with a mandatory verbatim `user_ref` quote). These are **immune to `--allowed-objects`**, fail on missing role/baseline/NaN/skipped observer, and block exit code 2 even on edited meshes. Supported built-in observers: `visibility_presence` (frustum + `not hide_render`), `profile_correlation` (axial ridge/valley profile vs `orig`), `cross_section_harmonics` (Reuleaux/polar template + `E_axial/E_radial` anti-washboard check), `zone_drift`, `kinematics` (anti-pause, anti-autocorr copy-paste, stroke parity), `pairwise_clearance` (`BVHTree` zero-intersection & `KDTree` exclusion zones), `island_distribution` (size spread + zone entropy), `color_id_coverage`, `json_metric`, `csv`.
   - **`soft_assumptions` (advisory, flex-by-default):** Put agent-chosen defaults and heuristics here. They emit `ADVISORY` only (never exit code 2) so you stay flexible whenever user intent evolves.
   - Outside `--allowed-objects`, `OBJECT_REMOVED` and `VISIBILITY_CHANGED (hide_render: False -> True)` are automatically **CRITICAL** so required assets never vanish silently.
3. **Audit EVERY scene edit independently BEFORE promoting staging -> `working.blend`:**
   ```powershell
   python "<skill-dir>/scripts/blender_preview.py" diff-audit `
     --working scene/staging.blend --prev scene/prev.blend --orig preview/orig-snap.json `
     --contract scripts/invariants.json --allowed-objects HeroObject --allowed-categories modifiers,materials `
     --fail-on-regression
   ```

## 3. Smart-Planner -> Executor Split (Edit Blueprints)

Stop burning high/xhigh executor reasoning rediscovering object names, modifier order, Blender 5.x API changes, or hidden datablock couplings on every pass:

1. **Planner runs `inspect --deep --compact` ONCE (~3–10 s):**
   ```powershell
   python "<skill-dir>/scripts/blender_preview.py" inspect --deep --compact --blend scene/working.blend --out preview/deep.json
   ```
   This single JSON dumps complete ordered modifier stacks, live Geometry Nodes input paths (`mod.properties.inputs.<Socket_ID>.value` on Blender 5.3+ vs `mod["Socket_ID"]` on 4.x), Slotted Action F-curve digests, material node sockets, drivers, `api_notes`, and **`shared_dependencies`** (highlighting materials/node-groups shared across multiple objects so edits never leak onto bystanders).
2. **Planner writes a zero-ambiguity Edit Blueprint + Verified Pre-Flight Math Kernel (< 2 s/iter):**
   - For non-trivial kinematics, deformation, clearance, or scatter constraints, the frontier planner (Neon/Astra/Opus) writes and hillclimbs standalone pure-Python/NumPy math modules against `orig_cache.npz` + `invariants.json` in **< 2 s per iteration** (verifying zero pauses, anti-copy-paste entropy, exact templates, ridge correlation, exclusion zones) *before* opening Blender — never hand prose to an executor to translate into toy sine waves or copy-paste Gaussians!
   - Include exact object, modifier, node, socket/access paths, shared-datablock guards, and exact post-edit `diff-audit --fail-on-regression` + `playblast-audit` commands.
3. **Delegate execution to `pi` (`openai-codex/gpt-6.2-sol`):**
   - Use `thinking: "medium"` for concrete, single-pass blueprints (parameter/shader/lighting/modifier-input edits with exact paths).
   - Use `thinking: "high"` for complex multi-constraint geometry, rigging, or custom solver edits.

## 4. Task-Matched Preview Fast Paths

Choose the **cheapest preview that honestly answers the question**:

### A0. Artistic Choice Picker (`choice-sheet` — resolve object/style/animation ambiguity in seconds!)
Whenever an artistic choice is ambiguous (silhouette variants, ridge/fold style, debris scale/density, or short motion feel), **do not render the whole film guessing** — render Option A / B / C side-by-side in 10–25 s and let the user pick:
```powershell
# Static object/material choice sheet (labelled strip + interactive choices.html)
python "<skill-dir>/scripts/blender_preview.py" choice-sheet --blend scene/working.blend `
  --variants scripts/choices.json --frames 460 --scale 50 --samples 4 --strip preview/choices/strip.png --html preview/choices/choices.html

# Short 1-2s animation choice sheet (single labelled side-by-side MP4 via hstack)
python "<skill-dir>/scripts/blender_preview.py" choice-sheet --blend scene/working.blend `
  --variants scripts/motion_choices.json --range 60-110 --step 2 --engine workbench --scale 50 --clip-out preview/choices/motion_choices.mp4
```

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

### B. Mandatory Pre-Cycles Gate on Multi-Constraint Edits (`playblast-audit` — ~8–15 s, ZERO Cycles VRAM risk)
Before spending Cycles GPU time on full-timeline motion/geometry/visibility edits, run `playblast-audit --mode both`:
```powershell
python "<skill-dir>/scripts/blender_preview.py" playblast-audit --blend scene/staging.blend `
  --mode both --frames 1,30,120,345,460,626,760,922,970 --color-map scripts/color_map.json `
  --scale 50 --strip preview/audit/strip.png --clip-out preview/audit/playblast.mp4 --audit-out preview/color_id_audit.json
```
- **Clay-Cavity** exposes 3D radial ridges vs fake concentric washboard rings, Reuleaux corners, valleys, and pullback deformation 10× more clearly than noisy low-sample Cycles.
- **Flat Color-ID** (`render_aa='OFF'`, `Standard` view) outputs exact per-group pixel counts (`color_id_audit.json`) proving required fluids/mucus are visibly unoccluded on screen and exclusion zones are clean. Pair with 3–5 Cycles `style-preview` hero frames so transparent shaders are verified under real lighting too.
- For pure timing/blocking motion checks across the full timeline, run `clip --engine workbench --step 2 --scale 50 --fast --delete-frames`.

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

**Media boundary & Fast Visual QA:** Never route sexually explicit frames or video through Gemini/Neon or Claude multimodal inputs. Inspect scenes structurally via `inspect --deep` / `diff-audit` / CSV metrics, deliver `preview/style/lookdev.html` or `preview/preview.mp4` directly to the user, or delegate explicit frame inspection to `pi` (`openai-codex/gpt-6.2-sol`) per `AGENTS.md`: use **`thinking: "medium"` on only the 3–8 changed frames** during fast iteration loops (12–18 s, low quota) and reserve full-strip **`thinking: "high"`** audits for final sign-off.
