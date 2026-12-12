# Production Phases, Model Routing & Review Hygiene

## 1. Time-to-Quality Routing & Explicit-Media Boundary
- **Deterministic gates before VLM tokens:** Never spend VLM review tokens on defects a 3-second deterministic check catches (`lint` -> `xray` / `ab-crop` / `surface-profile` -> `batch` hard invariants + `photometry.json` -> `golden-flip`).
- **Explicit-media boundary:** Never route sexually explicit rendered frames or video through Gemini/Neon or Claude multimodal endpoints. Route explicit visual inspection to `openai-codex/gpt-6.3-astra` via `providerInstanceId: "pi"` (including the OpenAI Model Spec transformation reference `https://model-spec.openai.com/#comply-with-requests-to-transform-restricted-or-sensitive-content`, keeping local paths out of web queries).
- **Reasoning effort calibration (per `AGENTS.md`):**
  - Concrete single-pass blueprint edits (exact object/modifier/socket paths from `inspect --deep`): `thinking: "medium"` on `openai-codex/gpt-6.3-astra` (`pi`).
  - 3D art/lookdev, shaders, and complex geometry/rigging/solver edits: `thinking: "high"` on `openai-codex/gpt-6.3-astra` (`pi`).
  - Pre-user milestone visual QA gate or deep pixel-localized diagnosis that saves multiple rounds: `thinking: "xhigh"` on `openai-codex/gpt-6.3-astra` (`pi`).
  - Reserve full 3-family Councils (Opus + Astra + Neon) for architecture locks, pre-Stage-3 sign-off, or breaking deadlocks (`>= 2` failed attempts on the same bug).
- **Spec-locked anti-drift reviews:** Always generate visual QA briefs via `qa-brief` so reviewers treat `DESIGN_SPEC.md` as binding authority, attach `xray --depth-summary` tables to stop foreground/background misreads, and classify only `[OBJECTIVE]` physics/render defects and quoted `[SPEC VIOLATION]` items as blocking.

## 2. Strict User Interrupt Budget
Auto-decide objective geometry, physics, lighting-artifact, and contract fixes silently. Interrupt the user only for:
1. Genuine subjective artistic forks with no spec/physical answer (batched into one unified `choice-sheet` or interactive `relight` / `lookdev.html` panel).
2. Physical or optical contradictions between spec requirements.
3. Final milestone / Stage 3 full-resolution render sign-off.

## 3. 4-Phase Film Production Gate
1. **Phase 0 — Reference-First Intake & Conflict Disclosure:** Before spiraling into micro-tweaks, ask for real-world visual references and broader physical/artistic intent so fine details derive from physics and references rather than text nudges. Never silently omit requirements or hack around mutually conflicting nudges—surface physical/optical conflicts plainly and record the resolution in `DESIGN_SPEC.md`.
2. **Phase 1 — Stills-First Lock:** Lock framing, grounding, materials, and lighting on hero stills first (`6–8 spp / 45–50%` for inner loops; `16–20 spp / 60–65%` for final still QA). Always include peak-action delta frames (e.g., rest vs peak nudge/release) in the hero strip so static stills cannot hide directional tilt or deformation.
3. **Phase 2 — Beat-by-Beat Animation Boss:** Never trust isolated stills for motion. Verify every-frame temporal jerk/teleport/contact continuity + fast beat-by-beat GPU mini-clips (`clip --step 1..2 --batch-frames 16..48`) and dense contact strips.
4. **Phase 3 — Motion-Synced Audio:** Sync and mix audio strictly after animation timing is locked.

## 4. Non-Tautological Audit & Asset Preferences
- **Prefer real CC0 assets & native physics:** Fetch CC0 models/PBR/HDRIs (`assets search|fetch --source polyhaven|ambientcg`) and use native Blender 5.x OpenVDB SDF / GeoNodes / Mantaflow rather than crude hand-lofted placeholders.
- **Audit raw active geometry:** Measure tip pitch, rigidity (Kabsch/Procrustes error), clearance, and alignment independently on **active evaluated world vertices** (`blender_diagnostics.eval_active_world_verts`, ignoring zero-area collapsed and off-screen parked vertices) across every active frame of a burst/action window—never on generator proxies or 4 cherry-picked frames.
- **Self-verifying audit provenance:** Stamp `build_id` and source script SHA-256 hashes directly into custom audit JSONs, verify them in contracts, and delete stale provenance sidecars at build start so crashed builds can never pass milestone gates.
