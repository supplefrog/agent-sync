---
name: blender-iterative-render
description: >-
  Use whenever creating, editing, troubleshooting, auditing, or rendering
  Blender (.blend) scenes—especially lighting, shader, camera, Geometry Nodes,
  mesh, or animation tweaks, regression checks against prior or original
  baselines, pixel-level diagnostic probes, lookdev parameter sweeps, interactive
  light-group relighting, or full-film Cycles pipelines. Enforces a lean
  workspace, probe-before-rebuilding diagnostics, modular single-owner patch
  parity, phase-isolated single-session audits, and VRAM-safe GPU rendering.
---

# Blender Iterative Render

Maximize quality per wall-clock minute and token spent: probe coordinates/physics/audio in seconds before rebuilding, verify motion with fast EEVEE/Workbench clips before Cycles, and keep workspaces & specs crisp.

## 0. The 1-Shot Complaint Loop (Default Daily Workflow)

1. **Read canonical index & closest reference (`< 3 s`):** Read `SCENE_ARCHITECTURE.md` (with its camera-axis sign card & exact object names) or run `scene-index`. Never guess object names in ad-hoc `--python-expr` snippets. Pull the beat window + metrics/recent commits for that beat before editing.
2. **State the hypothesis in measurable screen/world/acoustic units:** Convert user direction words ("bottom right", "closer", "softer") into exact signed targets using the camera sign card (`screen_right`, `screen_up`, `look_forward`) before touching code.
3. **Probe first (`2–8 s`):**
   - **Motion / framing / contact:** `track --object "<glob>" --range A-B [--dist-to "<glob2>"]`
   - **Look / shadow / dark patch / crease:** `xray` + `ab-crop` or `surface-profile`
   - **Audio:** run acoustic pre-flight (crest, spectral centroid, cutoff count) + 3 s isolated stem audition before muxing.
4. **Single-owner edit & fast targeted patch:** Edit the single owning module; patch ONLY the changed subsystem / dirty frame range (never invalidate unrelated heavy caches).
5. **Always verify with side-by-side A/B comparisons at the resolution the change needs:**
   - **Always prefer side-by-side A/B (`ab-clip` reusing cached `--prev`)** so differences against the prior baseline are immediately obvious.
   - **Motion-only complaints (coarse silhouette/timing):** run `ab-clip --engine eevee` (`~15–45 s` at native FPS; or `--engine workbench` for `~10 s` clay) with cached `--prev` first, and explicitly note any expected fast-render artifacts.
   - **Lookdev, mirror reflections, normals, lighting, or fine detail:** whenever low resolution hides the difference, render **full-resolution (`--scale 100`) Cycles** side-by-side A/B (`ab-clip --engine cycles --scale 100 --step 1`, reusing cached `--prev` so only the new side renders) or full-res `style-preview` stills.
6. **One commit per complaint (`old -> new` ledger) & immediate cleanup:** Record every parameter as `old -> new`, report `user's sentence | what changed | old -> new | clip hyperlink`, treat uncriticized items on review as settled without asking, and delete superseded/settled comparison clips and temp scratch promptly.

## 1. Core CLI Tools

Run [scripts/blender_preview.py](scripts/blender_preview.py) from plain Python (auto-discovers Blender; pin `--blender <exe>` to match build & audit). Logs write to `preview/logs/`; stdout emits a concise verdict (`--json` for full JSON):

| Task | Command (prefix `python "<skill-dir>/scripts/blender_preview.py"`) | Cost |
|---|---|---|
| **Scene index & sign card** | `scene-index --blend staging.blend --frame F --out preview/scene-index.json` | ~2 s |
| **Motion & contact probe** | `track --blend staging.blend --object "*Obj*" --range A-B [--dist-to "*Wall*"]` | ~2–3 s |
| **3-tier static lint** | `lint --blend staging.blend --strict [--waivers scripts/lint-waivers.json]` | ~3 s |
| **Pixel ray & A/B crop** | `xray --blend staging.blend --frame F --at "x,y"` / `ab-crop ... --pad 48` | ~3–8 s |
| **Side-by-side A/B clip** | `ab-clip --prev cached.mp4 --new staging.blend --range A-B --engine eevee\|workbench\|cycles [--audio mix.m4a] --out preview/cmp.mp4` | 15 s–4 m |
| **Fast lookdev stills** | `style-preview --blend staging.blend --frames 15,75 --scale 60 --samples 8 [--sweep "..."]` | ~8–25 s |
| **VRAM-safe full clip** | `clip --blend staging.blend --range full --step 2 --scale 50 --samples 4 --fast --delete-frames --clip-out preview/preview.mp4` | streamed |
| **Workspace hygiene** | `clean --root <project> --check\|--apply` (sweeps `.blendN`, `__pycache__`, `.clip_frames_*`, flags in-repo venvs) | ~1 s |

Read sibling references only when needed:
- **Motion, sign cards & continuous contact physics:** [references/motion-and-contact.md](references/motion-and-contact.md)
- **Audio foley slice catalogs & acoustic gates:** [references/audio-foley.md](references/audio-foley.md)
- **Milestone gates (`batch`, `diff-audit`, `golden-flip`, `relight`, `choice-sheet`, `qa-brief`):** [references/diagnostics-and-gates.md](references/diagnostics-and-gates.md)
- **Modular pipelines, per-stage cache hashes & dirty-frame patching:** [references/architecture-template.md](references/architecture-template.md)
- **Blender 5.x API & Cycles GPU traps:** [references/blender-5x-api.md](references/blender-5x-api.md)
- **Model routing, explicit-media boundary & 4-phase film gate:** [references/production-phases.md](references/production-phases.md)

## 2. Non-Negotiable Invariants

1. **Immutable `ORIG` & clean workspace:** Never modify the source `.blend` (verify SHA-256). Build cleanly into staging (`--no-compress` during iteration so loads take ~1.5 s; pack/compress only on delivery), keep `save_version = 0`, keep Python venvs and Cycles caches out of the repo (`OPTIX_CACHE_PATH` / `CUDA_CACHE_PATH` go to `%TEMP%`), and keep `SCENE_ARCHITECTURE.md` under ~45 lines with the coordinate card and exact object names.
2. **Single named timeline (`timeline.json`) & outcome-based spec:** Keep every beat in one declarative timeline file (zero raw frame numbers in code or `DESIGN_SPEC.md`). Split `DESIGN_SPEC.md` into **Approved (Locked)** (observable outcomes, not volatile tuning numbers) and **Open Notes**.
3. **Never fix a complaint by removing the feature:** "X looks glitchy" means keep X and make it smooth/coherent at native FPS—never mute, shrink away, or delete X. If removal is the only fix, ask first.
4. **Honest mechanical safety gate:** Run `lint --strict` (catches `SSS > 0` on single-sided meshes, invalid/non-simple drivers, `STATIC_BVH`, `use_persistent_data=False`) + `ORIG` SHA + freshness/build-ID check + project-specific collision checks. Never trust a stale report.
5. **Final render commit gate:** Never start a Stage 3 full-resolution, full-timeline Cycles render without explicit user approval. Restore full quality, render resumable PNGs into `renders/final/<short-sha>/`, verify frame count/FPS/audio (`ffprobe`), promote `outputs/<name> - editable.blend`, and run `clean --root <project> --apply`.
