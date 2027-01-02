# Production Phases, Model Routing & Review Hygiene

## 1. Time-to-Quality Routing
- **Deterministic gates before VLM tokens:** Never spend VLM review tokens on defects a 3-second deterministic check catches (`lint` -> `xray` / `ab-crop` / `surface-profile` -> `batch` hard invariants + `photometry.json` -> `golden-flip`).
- **Reasoning effort calibration (model/harness per `AGENTS.md`):**
  - Concrete single-pass blueprint edits (exact object/modifier/socket paths from `inspect --deep`): `medium` reasoning effort on the routed craft model.
  - 3D art/lookdev, shaders, and complex geometry/rigging/solver edits: `high` reasoning effort on the routed craft model.
  - Pre-user milestone visual QA gate or deep pixel-localized diagnosis that saves multiple rounds: `xhigh` reasoning effort on a fresh-context blind critic.
  - Reserve full 3-family Councils (per `AGENTS.md`) for architecture locks, pre-Stage-3 sign-off, or breaking deadlocks (`>= 2` failed attempts on the same bug).
- **Spec-locked anti-drift reviews:** Always generate visual QA briefs via `qa-brief` so reviewers treat `DESIGN_SPEC.md` as binding authority, attach `xray --depth-summary` tables to stop foreground/background misreads, and classify only `[OBJECTIVE]` physics/render defects and quoted `[SPEC VIOLATION]` items as blocking.

## 2. Strict User Interrupt Budget
Auto-decide objective geometry, physics, lighting-artifact, and contract fixes silently. Interrupt the user only for:
1. Genuine subjective artistic forks with no spec/physical answer (batched into one unified `choice-sheet` or interactive `relight` / `lookdev.html` panel, wiring only real pipeline params and reserving RGB/luma or hue-vs-sat/lum curves strictly for actual color/tone grading, never plain Blender comparisons).
2. Physical or optical contradictions between spec requirements.
3. Final milestone / Stage 3 full-resolution render sign-off.

## 3. 4-Phase Film Production Gate
1. **Phase 0: Reference-First Intake & Conflict Disclosure.** Before spiraling into micro-tweaks, ask for real-world visual references and broader physical/artistic intent so fine details derive from physics and references rather than text nudges. Never silently omit requirements or hack around mutually conflicting nudges; surface physical/optical conflicts plainly and record the resolution in `DESIGN_SPEC.md`.
2. **Phase 1: Stills-First Lock.** Lock framing, grounding, materials, and lighting on hero stills first (`6–8 spp / 45–50%` for inner loops; `16–20 spp / 60–65%` for final still QA). Always include peak-action delta frames (e.g., rest vs peak nudge/release) in the hero strip so static stills cannot hide directional tilt or deformation.
3. **Phase 2: Beat-by-Beat Animation Boss.** Never trust isolated stills for motion. Verify every-frame temporal jerk/teleport/contact continuity + fast beat-by-beat GPU mini-clips (`clip --step 1..2 --batch-frames 16..48`) and dense contact strips.
4. **Phase 3: Motion-Synced Audio.** Sync and mix audio strictly after animation timing is locked.

## 4. Non-Tautological Audit & Asset Preferences
- **Prefer real CC0 assets & native physics:** Fetch CC0 models/PBR/HDRIs (`assets search|fetch --source polyhaven|ambientcg`) and use native Blender 5.x OpenVDB SDF / GeoNodes / Mantaflow rather than crude hand-lofted placeholders.
- **Audit raw active geometry:** Measure tip pitch, rigidity (Kabsch/Procrustes error), clearance, and alignment independently on **active evaluated world vertices** (`blender_diagnostics.eval_active_world_verts`, ignoring zero-area collapsed and off-screen parked vertices) across every active frame of a burst/action window, never on generator proxies or 4 cherry-picked frames.
- **Self-verifying audit provenance:** Stamp `build_id` and source script SHA-256 hashes directly into custom audit JSONs, verify them in contracts, and delete stale provenance sidecars at build start so crashed builds can never pass milestone gates.

## 5. Multi-Pillar Delegation & Stage-as-Base Assembly
- **Stage-as-Base collection swapping (preserve authored masters):** Author standalone staged `.blend` masters at strict `1.0 BU = 1.0 m` in three top-level collections: `00_Cameras`, `01_Set_And_Lights`, and `02_StandIn_Mannequin`. Downstream assembly opens a copy of the approved master directly and swaps **only** `02_StandIn_Mannequin`, never reconstructing cameras, aperture blades, practical lamp rigs, support deformations, color management, or compositors from scratch.
- **Kit boundary (`kit_manifest.json`):** With `kit_manifest.json`, never patch downstream solver, physics, or rig loops. On the first physics, overlap, fold, or cloth failure, send only failing metrics and locks to the builder in the safe kit repo. Downstream consumes pinned kit SHAs as thin glue.
- **Exact-skeleton neutral stand-in proxy:** When hero figures stay separate from standalone visual design, generate a neutral clothed proxy directly from the target deform skeleton (identical bone names, joint centers, rolls, twist bones, and joint-corrective shapes baked at target stature with `scale = 1`, explicit `SOCKET_Head` / eye focus empties, contact vertex groups, and a skeleton fingerprint). Author poses on that proxy so joint deformation evaluates truthfully during design, then transfer evaluated local bone quaternions in pure FK (`<= 0.5°` max drift) instead of hand-guessing IK targets downstream.
- **Units, sockets & collider hygiene:** Keep `units_per_meter` strictly for physical world units; never pass figure stature scale through it. Contain legacy non-metric scenes behind one explicit scaled instance root (`s²` for non-sun lights). Pass `SOCKET_Head` directly to hair grooms and exclude head/face polygons from `collision_bvh` so scalp duplication never explodes hair bounds.
- **Fail-closed assembly & stand-in parity:** Fail loudly on any missing manifest name or contact failure. Verify evaluated-BVH per-patch contact gaps, hair envelope radius/root distance, limb cross-section ratios, and collection-owned View-Layer visibility (no name allowlists). Verify stand-in parity against approved design plates before substituting the hero figure.
