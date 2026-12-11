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

Keep Blender workspaces lean, diagnose artifacts in seconds before rebuilding, prevent whack-a-mole regressions across passes, and verify edits with the cheapest honest preview before committing to full renders.

## Unified CLI Tool

Run [scripts/blender_preview.py](scripts/blender_preview.py) from plain Python (auto-discovers Blender, or pin `--blender <exe>` so builds and audits match identically). Raw Blender/Cycles logs redirect to `preview/logs/<op>.log` and `preview/last.log`, timings append to `preview/timings.jsonl`, and stdout emits a concise verdict (`--verbose` echoes full logs; `--json` prints full JSON):

| Task | Command (prefix `python "<skill-dir>/scripts/blender_preview.py"`) | Cost |
|---|---|---|
| **Deep scene blueprint** | `inspect --deep --compact --blend scene/working.blend --out preview/deep.json` | ~3–6 s |
| **3-tier static lint** | `lint --blend scene/staging.blend --strict [--baseline orig_lint.json] [--waivers lint-waivers.json]` | ~3 s |
| **Geometric ray probe** | `xray --blend scene/staging.blend --frame F --at "x,y" [--images-dir preview/style \| --coord-space scaled --scale 60] [--depth-summary]` | ~3 s |
| **Border-crop A/B isolator** | `ab-crop --blend scene/staging.blend --frame F --at x,y --pad 48 [--hide Obj*] [--noshadow Obj*] [--nolight Light*]` | ~6–10 s |
| **Axial slope / crease probe** | `surface-profile --blend scene/staging.blend --object Obj --frame F --axis Y [--harmonics]` | ~3 s |
| **Single-session audit batch** | `batch --blend scene/staging.blend --ops-file scripts/audit_ops.json --out preview/batch.json` | 1 load |
| **Immutable baseline lock** | `snapshot --blend scene/orig.blend --full-hash --out preview/orig-snap.json` | ~4 s |
| **Anti-regression / parity** | `diff-audit --working staging.blend --orig preview/orig-snap.json --contract scripts/invariants.json --check-freshness --fail-on-regression` (`--parity patched.blend` checks full-vs-patch parity) | ~4–10 s |
| **Fast lookdev / sweeps** | `style-preview --blend staging.blend --frames 15,75 --scale 60 --samples 8 [--sweep "..."] [--fixed-seed] [--clean-out]` | ~8–25 s |
| **Artistic A/B/C picker** | `choice-sheet --blend staging.blend --variants scripts/choices.json --frames 460` (or `--range 60-110 --engine workbench`) | ~10–25 s |
| **Clay-Cavity + Color-ID gate** | `playblast-audit --blend staging.blend --mode both --frames ... --color-map scripts/color_map.json --audit-out preview/color_id_audit.json` | ~8–15 s |
| **NVIDIA FLIP golden gate** | `golden-flip bless\|check --blend staging.blend --zones-file scripts/zones.json [--exclude-zones ...]` | ~1–3 s |
| **Interactive Light-Group relight** | `relight capture --blend staging.blend --frames 75,276 --groups scripts/lg.json` then `relight build-ui` | ~10 s/f -> live UI |
| **Spec-locked VLM QA brief** | `qa-brief --spec DESIGN_SPEC.md --blend staging.blend --preview-dir preview/style --depth-json preview/depth.json [--explicit-media]` | <1 s |
| **VRAM-safe progressive clip** | `clip --blend working.blend --range full --step 2 --scale 50 --samples 4 --fast --delete-frames --clip-out preview/preview.mp4` | streamed |
| **CC0 assets / hygiene** | `assets search\|fetch --source polyhaven\|ambientcg ...` / `clean --root <project> --check\|--apply` | ~1–5 s |

Read sibling references only when needed:
- **Blender 5.x API & Cycles GPU traps:** [references/blender-5x-api.md](references/blender-5x-api.md)
- **Diagnostic probes, 3-tier lint, `batch`, FLIP & relight:** [references/diagnostics-and-gates.md](references/diagnostics-and-gates.md)
- **Modular single-owner pipelines & patch parity:** [references/architecture-template.md](references/architecture-template.md)
- **Model routing, explicit-media boundary & 4-phase film gate:** [references/production-phases.md](references/production-phases.md)

## 1. Workspace Contract & Anti-Bloat Invariants

Keep one fixed layout (`DESIGN_SPEC.md`, `AGENTS.md`, `SCENE_ARCHITECTURE.md`, `scene/{working,prev}.blend`, `assets/`, `scripts/`, `preview/{orig-snap.json,style/,before/,current/,logs/,timings.jsonl,last.log}`, `renders/final/`, `outputs/`):

1. **2-`.blend` rolling cap & Clean-from-`ORIG` rebuilds:** Never save suffixed trials (`_v2`, `_fixed`, `trial.blend`). Lock the user's original `.blend` with `snapshot --full-hash`. For multi-pass procedural/animated work, rebuild cleanly from immutable `ORIG` + modular Python scripts into an explicit `--staging <path>` (uncompressed `--no-compress` during active lookdev so loads take ~1.5–2.7 s; compress & pack only on final delivery). Rotate `working.blend -> prev.blend` (`save_version = 0`) and promote atomically only after full milestone verification.
2. **Same environment everywhere:** Run build scripts with `--factory-startup --python-exit-code 1` and pin the same `--blender` executable across build, render, and audit so user add-ons, auto-exec driver rules, and Blender versions never diverge.
3. **Keep caches & venvs out of the repo:** Never install `bpy` or `.venv` inside a project. `blender_preview.py` redirects `OPTIX_CACHE_PATH` and `CUDA_CACHE_PATH` to `%TEMP%/blender-cycles-cache`.
4. **Stateless CLI + ephemeral `batch` (no persistent daemon):** Collapse multi-step audit pipelines into one `batch` open (Phase 1 read-only -> Phase 2 playblast/crop -> Phase 3 pure-Python diff/flip) rather than running an always-on daemon that risks Windows file locks, stale `.blend` state, or GPU VRAM accumulation.

## 2. Core Iterative Loop (Probe First -> Single-Owner Edit -> Verified Gate)

1. **Probe before rebuilding (NEVER guess blindly across slow rebuilds):**
   - For any unexpected crease, dark patch, leak, or silhouette anomaly, run `xray` (~3 s) + `ab-crop` (~8 s, base vs transmissive-safe clay vs `--hide`/`--noshadow`/`--nolight`) or `surface-profile` (~3 s) FIRST to isolate the exact object, material, ray-visibility flag, or light responsible in one shot.
   - For unresolved subjective lighting/exposure/grade tweaks, capture Cycles Light Groups once (`relight capture` + `relight build-ui`) instead of guessing across slow Cycles renders.
2. **Modular single-owner edits & patch-parity discipline:**
   - Every shader socket, mesh attribute, light curve, and object property has **exactly one owning module** mapped in `SCENE_ARCHITECTURE.md`.
   - Fast `--patch <subsystem>` mode must call the exact same stage function as full build, validate patch names, key caches to `build_id` (written *after* staging save succeeds), and prove zero divergence via `diff-audit --working full.blend --parity patched.blend --tol 1e-4`. Milestone promotion requires a full clean-from-`ORIG` build.
   - For non-trivial kinematics, deformation, or clearance math, write and verify a pure-Python/NumPy pre-flight kernel against cached `ORIG` geometry (< 2 s/iter) before opening Blender.
3. **Non-tautological independent verification & aggregated gates:**
   - Run all independent deterministic gates in one `batch` / pipeline pass and inspect the single combined verdict so all defects get fixed in one turn (abort early only on build crash or CUDA-blocking lint failure).
   - Measure geometric/kinematic/alignment invariants independently on **active evaluated world vertices** (excluding collapsed zero-area polygons and off-screen parked vertices — see `blender_diagnostics.eval_active_world_verts`), never trusting builder-internal proxies or sparse frame samples.
   - Guard descending interval helpers (`smooth5(a, b, x)` raises on `b <= a`), and never overwrite existing `ORIG` Actions/F-curves without retiming and asserting survival.
4. **Freshness-bound previews & perceptual golden locks:**
   - `style-preview` preserves unrelated existing PNGs by default on explicit `--frames` (`--clean-out` wipes explicitly) and stamps per-frame `{build_id, settings_hash}` into `.render-manifest.json`.
   - `golden-flip check`, contact-strip stitching, and `qa-brief` verify manifest freshness so stale pre-rebuild frames can never produce false-PASS results.
   - Use **two-tier contracts** (`blender-contract/v2`: non-waivable `hard_user_rules` with verbatim `user_ref` quotes vs flexible `soft_assumptions`) and Golden-Zone locks so editing one subsystem cannot silently mutate an approved one.

## 3. Task-Matched Preview Escalation & Final Commit Gate

1. **Ambiguous artistic fork:** `choice-sheet` (10–25 s side-by-side Option A/B/C still strip or Workbench MP4).
2. **Lookdev / lighting / grading:** `style-preview --frames <affected>` (VRAM-safe default `--batch-frames 8` with per-frame manifest & automatic OOM retry) or `relight` interactive OCIO-LUT workbench.
3. **Multi-constraint geometry / visibility:** `playblast-audit --mode both` (8–15 s Workbench Clay-Cavity + Color-ID; pair with `xray` since Workbench ignores Cycles ray visibility and transparency).
4. **Full-shot motion:** `clip --range full --step 2 --scale 50 --samples 4 --fast --delete-frames --batch-frames 48` (recycled GPU workers with CUDA/CPU OOM fallback and live progressive MP4 updates).
5. **Final render commit gate:** Never start a full-resolution, full-timeline Cycles render until the user approves the preview. Restore full production complexity (removing any temporary preview LODs), render resumable PNGs into `renders/final/<short-sha>/`, encode `outputs/<name>.mp4`, verify frame count/FPS/audio sync (`ffprobe`), pack final assets into `outputs/<name> - editable.blend`, and run `clean --root <project> --apply`.

## 4. Complaint-Driven Polish & Anti-Overcorrection Rules

1. **Single named timeline (`timeline.json`) & two-part spec:** Put every beat by name in one timeline file and reference named beats everywhere (zero raw frame numbers in code or `DESIGN_SPEC.md`). Keep `DESIGN_SPEC.md` split into **Approved (Locked)** and **Open Notes** without all-caps emphasis; treat timeline/spec refactors as pure zero-visual-change commits proven by matching frames before touching look or motion.
2. **Never fix a complaint by removing the feature:** "X looks glitchy" means preserve X and make it physically smooth/coherent at native FPS—never mute, shrink away, or delete X (and never cripple native-FPS motion to dodge half-rate preview aliasing). If the only fix removes X, ask the user first.
3. **One commit per complaint & `old -> new` ledger:** Never bundle unrelated fixes; record every changed parameter as `old -> new` so any single fix reverts cleanly in one `git revert`.
4. **Evidence is full-res before/after footage, not counters:** For each complaint, render only the affected 1.5–3.5 s at full resolution (`100%` scale, native FPS, step 1) with the previous build side-by-side beside the new build (do not re-render the full timeline until every comparison clip is approved). Report fixes as `user's sentence | what changed | old -> new | clip hyperlink`. Treat items the user does not criticize on review as settled without asking, and delete superseded or settled comparison clips and temp scratch files promptly.
5. **Ear-verify audio assets & mixes:** Never trust foley filenames or comments; listen to raw recordings (recording actual sounds in `recordings/manifest.json`) and rendered slices before committing audio changes.
