---
name: blender-iterative-render
description: "All Blender scenes, assets, scripts, lookdev, lighting and Cycles/EEVEE renders. Calibrate space and motion, use scan PBR, check native pixels and radiometry, protect sources and review blind."
---

# Blender Scene Craft, Reference-Space Lock & Diagnostics

Use the project's Blender version. Keep steering lean: lock **measured 3D space** first, let the artist own modeling/lookdev freely, and gate shortcuts with **reference-relative pixel checks** rather than hardcoded scene presets.

```text
BP="<skill-dir>/scripts/blender_preview.py"
python "$BP" <command> --help
```

## 1. Three-Gate Anti-Shortcut Loop (Zero Overfit)

Set the intended read, delivery camera, and approved invariants. Let the artist choose the modeling/shading recipe; gate **observable outcomes** in three crisp stages:

1. **Stage 0: Lock Reference-Calibrated 3D Space & Choreography in Clay (before any shading).**
   - Measure 3D metric space directly from the reference plate (never eyeball 2D→3D perspective or enforce arbitrary hardcoded room-size presets). Calibrate global monocular depth scale against 1–2 known physical heights (`--anchor "u,v_top,v_bot,height_m[:label]"` or `--eye-height <m>`) to emit `plan_from_ref.png` (1m VP-aligned top-down CAD plan), `blocking_preview.blend`, and `ref_scale_spec.json`:
     ```powershell
     python -B "<skill>/scripts/ref2layout/ref2layout.py" --image <ref.png> --out <ref_dir> --anchor "u,v_top,v_bot,height_m:label" --blend
     python -B "<skill>/scripts/ref2layout/choreography_check.py" --blend <clay.blend> --ref-dir <ref_dir> --out <chk_dir> --strict
     ```
   - Pass `choreography_check.py` (~5–15 s read-only SHA-256-locked check: 50% ghost blend, bilateral structural-edge overlay, scale-invariant inverse-depth rank correlation + Top-3 mismatch objects, horizon/sky deltas, and an elevated 3/4 orbit view) **before** lookdev.
   - Separate **fixed world-space architecture** from **camera-dependent screen choreography**: changing focal length (lower FOV / longer lens) requires budgeting camera dolly + subject travel against the reference anchor plane while keeping distant skyline angular height decoupled.
   - For original hero concepts with no photo reference, choose authentic real-world references for each physical decision (unseen angles, reflections, joinery, load paths) or generate one concept plate at delivery aspect; always build full 3D geometry rather than projecting a 2D card.
2. **Stage 1: Free Craft (Asset-First PBR) + Reference-Relative Pixel Sensors.**
   - Reuse CC0 Poly Haven models/HDRIs/`--format pbr`, ambientCG PBR packs, Blender [demo files](https://www.blender.org/download/demo-files/), and licensed scans ([asset shelf](references/asset-shelf.md)) before building from scratch, especially for hair, faces, and hero details; verify licensing and camera-view fit, switch to a better source if a custom approach repeatedly misses, and pack with `bpy.ops.file.pack_all()`.
     ```powershell
     python "$BP" assets search --source polyhaven --type model|hdri|texture --query "<terms>" --limit 8
     python "$BP" assets fetch  --source polyhaven --id <id> --format auto|pbr --res 1k --out assets
     python "$BP" assets search --source ambientcg --query "<terms>" --limit 8
     python "$BP" assets fetch  --source ambientcg --id <id> --res 1K --out assets
     ```
   - Keep hero materials **photographic and lean (~10–25 nodes on real 2K–4K scanned PBR + frequency-split normal/16-bit adaptive displacement; zero procedural "Swiss-cheese" cutouts or 200-node Franken-shaders)**: use grunge roughness breakup, darkened albedo on wet/oily/grime patches, **subsurface scattering (SSS)** on thin organic/translucent membranes, micro-bevels (no razor-sharp CG 90° edges), and crevice/contact AO. Match `SUN.angle` (`4°–12°` hazy vs `0.53°` clear), real HDRI/Nishita sky (no pasted sun balls), and shadow temperature to the ref ([kitbashing & weathering](references/kitbash-and-weathering.md); `scripts/blender_pbr_helpers.py`).
   - **Real gravity, zero-float physics & weighted motion (no push-out hacks or floaty splines):** Drape garments as a single zero-thickness sheet with native Blender `CLOTH` + gravity (`-9.81 m/s²`) animated smoothly from **A-pose → target pose**, applying outward-only `Solidify` after settling. Drive soft-tissue/clay/prop contacts with substepped `SDF <= 0` physics (thick hoop stiffness for firm rings, OpenVDB `Points to Volume → Smooth → Volume to Mesh` for clay) and gate zero float/overlap via `blender_contact_audit.py --strict`. Ban constant-velocity/linear sliding: author asymmetric accel/decel with anticipation, contact pinning/friction, secondary inertia, and settle, verified via `motion-proof` ([motion and contact](references/motion-and-contact.md)).
   - **Zero invented text by default:** Never add stencils, warning signs, bay/lot numbers, or logos on objects unless clearly visible in the reference or explicitly requested in the user brief (strip unrelated text from stock assets; pass `--allow-text` only when signage is requested).
   - Gate shortcuts on **actual pixels**, not code inspection: render fast previews (`16–24 spp` Cycles OptiX denoised, AgX), run `blender_ref_diff.py` (Top-5 localized gaps + **radiometry audit** for shadow `B/R`, black floor, clipped sun discs, mercury puddles + **auto 1:1 `hero_crops.png`**), and lock universal physics + **anti-cheese shader, lighting, signage, and scene-agnostic 3×3 crispness** (`blender_craft_audit.py --ref <ref.png> [--champion-render <champ.png>] --strict`). Protect diffuse highlights while letting bare emitters and sunlit wet pinpoints clip naturally with subtle optical halation; keep subtle grain channel-independent (`corr(R,G) < 0.45`).
3. **Stage 2: Stateless Multi-Round Blind Critique (`xhigh`) Until Converged.**
   - Never let a builder self-grade consequential stills or shots. Run fresh-context blind critique (`xhigh`) inspecting `ref` + `hero` + `hero_crops.png` + `alt` without builder history (reserve 3-family `council` for competing ideas, multi-dimensional milestone reviews, or deadlocks; see [shot direction](references/shot-direction.md)). Fix located Blocking defects in clean fresh builder rounds until all gates and blind checks clear (ignoring nits).
   - **Video inspection:** For animated shots, transitions, camera arcs, or audio sync, inspect source/rendered MP4/WebM directly when helpful (in Pi, discover `video_view` via `tool_search` and call it directly if hosted upload is allowed, else use dense consecutive-frame strips). Never claim motion or timing from sparse stills, or sound from numbers: have the final file heard.

## 2. On-Demand Diagnostics & Optional Utilities

Pick only the tool that answers your current question; these are independent CLI utilities, not a mandatory sequence:

| Question | Command and limits |
|---|---|
| Measure 3D space & camera from one reference? | `scripts/ref2layout/ref2layout.py --image <ref> --out <dir> --anchor "u,v0,v1,h_m:lbl" --blend` (anchor-calibrated metric depth, VP focal/horizon, 1m CAD plan, `ref_scale_spec.json`, `blocking_preview.blend`). Stereo / known landmarks: `blender_stereo_layout.py`, `blender_depth_mesh.py`, `plate-fit`/`plate-index`/`plate-track` ([reference cameras](references/reference-cameras.md)). |
| Lock Stage-0 clay choreography vs reference? | `scripts/ref2layout/choreography_check.py --blend <scene.blend> --ref-dir <dir> --out <chk> --strict` (50% ghost, bilateral silhouette edges, BVH inverse-depth rank correlation + object-attributed Top-3 mismatches, horizon/sky deltas, 3/4 spatial-honesty orbit). |
| Audit real-world scale & walkable clearance? | `scripts/blender_scale_audit.py --blend <scene.blend> --from-ref <ref_dir> --out <dir> --clay-proof --strict` (derives bounds from `ref2layout` or explicit `--spec`; avoids hardcoded room presets; drops 1.75 m mannequins + 1 m plan). |
| Lock physics, shaders, lighting, signage & crispness? | `scripts/blender_craft_audit.py --blend <scene.blend> --out <dir> --render <img.png> --ref <ref.png> [--champion-render <champ.png>] [--allow-text] --strict` (read-only SHA-256 check: adaptive 16-bit displacement, anti-cheese/node-soup shader lint, weather-matched lighting/sun-disc check, unrequested text/signage check, cloth, mechanism, grounding/UV stretch, skyline, and 3×3 crispness lock). |
| Build lean PBR shaders & cloud-shoulder HDRIs? | `scripts/blender_pbr_helpers.py` (`ShaderGraph` 10–25 node Principled PBR builder + `compress_hdri_shoulder` / `write_hdri_shoulder` hue-preserving HDRI sun-peak rolloff). |
| Find Top-5 visual gaps, radiometry & 1:1 hero crops? | `scripts/blender_ref_diff.py --render <ren> --ref <ref> --out <dir>` (4-panel Luma/CIELAB/Detail/Specular heatmaps + shadow `B/R`, sun-disc & mirror-puddle radiometry audit + auto 1:1 `hero_crops.png`); `scripts/blender_fast_lookdev.py roi` / `capture-lg` / `relight`; `crop-check`. |
| Extract PBR maps or 3D mesh from one photo? | PBR: `scripts/blender_img2pbr.py <plate> <outdir> [--metal --roughness --relief]`. 3D prop: `scripts/img2mesh/img2mesh.py --image <prop.png> --out <dir> [--height-m 0.5] [--turntable]`. |
| Apply physical 35mm optics or distill a `.cube` LUT? | Optics: `scripts/camera_optics/camera_optics.py <in> -o <out.png> [--ref <ref>|--grade <json>] [--no-warm-shift]`. LUT/Lightgroup distillation: `scripts/distill_look_to_engine.py --render <in> --ref <ref> --out <dir> --no-warm-shift`. |
| Optional procedural surface / dressing helpers | Wetness hydrology: `scripts/blender_wet_surface.py`. Bullet drop + contact seams: `scripts/blender_contact_dress.py`. Corner clutter / cables / runoff: `scripts/blender_story_dress.py`. Use only when native Blender work needs acceleration. |
| Export Cycles master to WebGL2 or animated shot? | WebGL2: `scripts/web_export/web_export.py --blend <in.blend> --out <dir> --tiling-pbr --bake-lightmap --bake-mode indirect --draco`. Animated shot: `scripts/motion_shot/motion_shot.py --preset check\|final [--anchored-cables]` (verify final MP4 with `ffprobe`). |
| Audit zero-float garment/contact clearance? | `scripts/blender_contact_audit.py --blend <scene.blend> --subject <obj> --colliders <a,b> [--frame F \| --range A-B] --max-med-gap-mm 0.45 --strict` (evaluated world-space BVH overlap + `min/p50/p90/max` surface gap gate). |
| Debug geometry, motion, or shader pixels? | `xray`, `ab-crop`, `surface-profile`, `lint --strict`, `diff-audit`, `golden-flip`, `batch` ([diagnostics and gates](references/diagnostics-and-gates.md)); `scene-index`, `track`, `motion-proof`, `motion-scan`, `blender_plant.py` ([motion and contact](references/motion-and-contact.md)); `blender_loft_fit.py`, `blender_uv_audit.py` ([asset shelf](references/asset-shelf.md)). |

[CLI](scripts/blender_preview.py) · [Blender 5.x and GPU](references/blender-5x-api.md) · [Architecture template](references/architecture-template.md) · [Audio](references/audio-foley.md) · [Production phases](references/production-phases.md)

## 3. Production Safeguards

- Keep immutable sources read-only (verify SHA-256), stage edits with `save_version = 0`, preserve approved features and authored master scenes via collection/slot swapping rather than reconstructing them downstream, and keep environments/GPU caches outside repos. On clean-slate layout rewrites, transplant verified hero PBR datablocks from the prior surface champion and lock crispness with `--ref` + `--champion-render` so layout gains never muddy surface fidelity.
- Follow project locks (`timeline.json`, `DESIGN_SPEC.md`, `SCENE_ARCHITECTURE.md`) when present. Before a full-resolution, full-timeline Cycles render, verify the build, run strict lint and collision checks, and get explicit user approval; review `clean --root <project> --check` before removing owned scratch.
