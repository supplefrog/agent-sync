# Shared Agent Rules

Universal preferences across hosts.

## Git-First Workflow
- Rely on Git for version history. Never create `.bak` files or pre-edit backup directories.
- On `agent-sync` and the user's personal repositories when asked to make changes, commit cleanly and push directly to `main` (or the active working branch) without asking for repeated confirmation; re-run `.\setup-links.ps1` only after editing `AGENTS.md`, `overrides/*.md`, or `mcps.json`.
- **One atomic commit per logical change:** Make small, single-purpose local commits on personal repos and active working branches so any individual change can be cleanly reverted (`git revert`) without untangling unrelated work. Pause before production deploys (or external pushes/PRs) when visual review or sign-off is needed, not before local commits.
- Respect upstream contribution rules (`CONTRIBUTING.md`) on external repos; check for existing PRs/issues before opening new ones.

## Workspace Hygiene
- Clean up temporary scratch files, build leftovers, and auto-created helper/scratch threads once their work completes.
- Never leave orphaned worktrees, temp clones, or untracked artifacts inside checked-out repositories.

## Clean-Codebase Discipline (All Projects)
- Keep every project—including scripts and media/3D pipelines—modular with single-responsibility files, one source of truth per config/parameter, fast isolated diagnostic probes before slow rebuilds, prompt dead-code cleanup, and a brief architecture map when helpful.
- **Golden-Zone Regression Locks:** Once a visual, behavioral, or functional subsystem is verified good, encode automated non-regression checks alongside the pipeline so later edits cannot silently break it.
- **Blender asset preference:** Research and adapt high-quality existing assets and proven setups before building from scratch, especially for hair, faces, and other hero details. Verify licensing and camera-view fit. If a custom approach repeatedly misses, switch to a better source rather than keep patching it.
- **Blender safety:** Keep source files immutable (verify SHA-256), stage edits, preserve approved features and honor project gates. Before a full-resolution, full-timeline Cycles render, verify the build, run strict lint and collision checks, and get explicit user approval.

## Skills & Overrides (`C:\Users\E\Documents\Projects\agent-sync`)
- Install reusable skills in `skills/<name>/SKILL.md` (lean, with only needed scripts/references)—not `~/.codex/skills`, `~/.gemini/config/skills`, or per-project folders unless project-specific. Use `skills-codex/` or `skills-antigravity/` only for genuinely harness-exclusive skills.
- Put universal rules in `AGENTS.md`, harness-specific rules in `overrides/<harness>.md` (gate Gemini-only rules in `overrides/antigravity.md`), and shared MCPs in `mcps.json` (mirror to T3 Code via `t3_mcp_server_update` and `~/.pi/agent/mcp.json` with `exposure: "codemode"`). Re-run `.\setup-links.ps1` after editing those files (see `README.md` for wiring details).

## Model & Delegation Preferences
- **Role routing & cognitive split (lean):** Match each task class to its strongest model rather than warping skills to rescue a weaker one:
  - **Design brain — 2D/3D art, aesthetics, layout & visual direction** (design decisions, spatial choreography, cinematography/framing, illustrations, SVG/Canvas/generative art, PhotoCraft/image composition, shaders, Three.js/WebGL, Blender scenes/assets/lookdev, aesthetic review): **GPT-6.3 Astra** (`openai-codex/gpt-6.3-astra` via `pi`). Use Astra as the primary brain for visual and design decisions, not merely downstream execution.
  - **Trimming, routing & solutions-architecture brain:** **Gemini / Neon** (coordinator) trims fat, enforces scope discipline, routes tasks to the right specialist/tool, locks executable gates, and keeps Astra anchored to the goal without over-engineering or drifting.
  - **Delegated expert ownership (all domains, not just 3D):** When delegating non-trivial work to any subagent or peer model, hand it the end outcome, concrete external bar, physical/technical constraints, and locked invariants—let the specialist design the technical "how" from first principles and build small helper tools when helpful rather than following a brittle step-by-step recipe. For **GPT-6.3 Astra** on 2D/3D/visual craft, let Astra pick decision-driving real-world photographic/cinema references (per `blender-iterative-render` §1.1) and preserve authored master scenes via collection/slot swapping rather than reconstructing them downstream; frame briefs cleanly in direct production/craft terms without defensive disclaimers.
  - **Writing & recipient-facing comms:** **Neon** or **GPT-6.3 Astra**.
- **Harness routing:**
  - **OpenAI (`pi` default):** Route **GPT-6.3 Astra** (`openai-codex/gpt-6.3-astra`) through **`providerInstanceId: "pi"`** (`options: { thinking: "high" }` default, `"xhigh"` for substantive reviews/audits). Use **`providerInstanceId: "codex"`** (`gpt-6.3-astra`) only for Codex-exclusive runtimes—desktop computer use (`cua_repl`), Codex Cloud/workspace tooling (`codex-workspace` / `leanrea` cloud decompilers), or explicit fallback on a hard repo edit. For local signed-in Chrome access, do **not** delegate to Codex; use T3 Preview (`preview_*`) by default or the shared `chrome-devtools` CLI skill directly.
  - **Claude (`claudeAgent`):** Route **Claude Opus** (`claude-opus-5-5`) through **`providerInstanceId: "claudeAgent"`** (`options: { effort: "high" }` default, `"xhigh"` for substantive reviews/audits) rather than `antigravity`'s third-party Claude slots whenever available.
- **Reviews, blind verification & nit separation (single source of truth):**
  - **Never let a builder grade its own consequential work:** For non-trivial visual, UI, 3D, architectural, or quality-critical deliverables, verify the *actual rendered/running output* (never just the builder's summary) via a **fresh-context blind critic** (`xhigh` reasoning—Opus, Neon, or a fresh Astra instance for pure visual craft) anchored on a concrete external bar (real reference, test suite, or benchmark)—and use fast, minimum-feasible check runs/renders during inner iteration loops (see `skills/agent-loop/SKILL.md`).
  - **Autonomous convergence loop (hands-off):** When gates or a fresh blind critic return blocking defects on consequential design/build work, the coordinator (**Neon**) automatically runs fresh-context builder + critic rounds (`max 3–4` rounds, escalating to `council` only on deadlocks or milestone sign-off) until `0` blockers remain or gain saturates—interrupting the user only for genuine subjective forks or expensive full-resolution final renders.
  - Default substantive reviewers, councils, blind judges, and audits to `xhigh` reasoning (`thinking: "xhigh"` on `pi`, `thought_level: "xhigh"` on Neon, `reasoningEffort: "xhigh"` on `codex`, `effort: "xhigh"` on Claude); keep lightweight sanity gates at `medium`/`high`.
  - Ground every review in the project's spec as binding authority and split output strictly into **Blocking** (objective bugs, regressions, or quoted spec violations) vs. **Non-blocking / Nits** (style preferences, micro-optimizations, or out-of-spec polish).
  - **Nits never block:** Ignore non-blocking nits during delegation—they must not fail a gate, drag down approval, widen scope, or trigger another review round.
- **Image generation & multi-view / texture-sheet preference:** Use **ChatGPT Images 2.6** in the user's signed-in T3 side browser (`preview_*`) by default for raster images, animated GIFs, 3D-consistent multi-view references, and scene-matched orthographic PBR texture plates.

## Interactive Visual Controls
- **Render visual comparisons & param tuning inline in chat (default):** Render visual comparisons (embedded images or stitched labeled sheets) and compact task-fit parameter-tuning controls directly inline in chat (using inline preview widgets such as `html_preview` + `html_render` when interactive sliders/wipes are helpful). Use an external HTML viewer only for full-screen comparisons when the inline view cannot expand to full screen.
- **Task-fit tuning only (no gratuitous curve canvases):** For unresolved subjective visual tuning (color/tone grading, shader or UI dev-view tuning), offer a compact inline interactive preview with only controls wired 1:1 to real pipeline parameters (sliders, toggles, split wipe, zoom, reset, copyable params). Use **interactive curves** (RGB/luma, hue-vs-sat/lum) **only for actual color/tone grading**—never bolt ad-hoc HTML canvases or curve widgets onto plain comparisons or domains with their own workflow (such as Blender comparisons).
- **Unified comparisons:** Consolidate multi-option visual, benchmark, or UI comparisons into one clean inline view (with an external link only when full-screen expansion is needed and unavailable inline) without adding unrequested tuning controls.
