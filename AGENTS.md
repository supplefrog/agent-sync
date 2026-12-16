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
- **Role routing (lean):** Match each task class to its strongest model rather than warping skills to rescue a weaker one:
  - **2D/3D art, aesthetics & visual direction** (illustrations, SVG/Canvas/generative art, PhotoCraft/image composition, shaders, Three.js/WebGL, Blender scenes/assets/lookdev, aesthetic review): **GPT-6.3 Astra** (`openai-codex/gpt-6.3-astra` via `pi`).
  - **Delegated design ownership (Astra):** Hand Astra the actual visual, compositional, lighting, rigging/posing, or lookdev *design problem* (target outcome, physical constraints, and locked invariants) rather than pre-solving aesthetic choices locally or forcing narrow patches. Let Astra pick decision-driving real-world photographic/cinema references (per `blender-iterative-render` §1.1) and redesign from first principles whenever that yields a stronger result; preserve Astra's authored master scenes via collection/slot swapping rather than reconstructing them downstream. Frame briefs cleanly in direct production/craft terms (ArchViz set & lighting, cinematography/framing, studio mannequin/figure rigging & silhouette, hair groom, shader/physics kit) without defensive disclaimers.
  - **Writing & recipient-facing comms:** **Neon** or **GPT-6.3 Astra**.
- **Harness routing:**
  - **OpenAI (`pi` default):** Route **GPT-6.3 Astra** (`openai-codex/gpt-6.3-astra`) through **`providerInstanceId: "pi"`** (`options: { thinking: "high" }` default, `"xhigh"` for substantive reviews/audits). Use **`providerInstanceId: "codex"`** (`gpt-6.3-astra`) only for Codex-exclusive runtimes—desktop computer use (`cua_repl`), Codex Cloud/workspace tooling (`codex-workspace` / `leanrea` cloud decompilers), or explicit fallback on a hard repo edit. For local signed-in Chrome access, do **not** delegate to Codex; use T3 Preview (`preview_*`) by default or the shared `chrome-devtools` CLI skill directly.
  - **Claude (`claudeAgent`):** Route **Claude Opus** (`claude-opus-5-5`) through **`providerInstanceId: "claudeAgent"`** (`options: { effort: "high" }` default, `"xhigh"` for substantive reviews/audits) rather than `antigravity`'s third-party Claude slots whenever available.
- **Reviews, councils & nit separation (single source of truth):**
  - Default substantive reviewers, councils, blind judges, and audits to `xhigh` reasoning (`thinking: "xhigh"` on `pi`, `thought_level: "xhigh"` on Neon, `reasoningEffort: "xhigh"` on `codex`, `effort: "xhigh"` on Claude); keep lightweight sanity gates at `medium`/`high`.
  - Ground every review in the project's spec as binding authority and split output strictly into **Blocking** (objective bugs, regressions, or quoted spec violations) vs. **Non-blocking / Nits** (style preferences, micro-optimizations, or out-of-spec polish).
  - **Nits never block:** Ignore non-blocking nits during delegation—they must not fail a gate, drag down approval, widen scope, or trigger another review round.
- **Image generation preference:** When AI raster image generation is needed (instead of built-in `image-generator` / `generate_image` tools), use **ChatGPT Images / GPT Images** via the user's signed-in ChatGPT session in the T3 side browser (`preview_*`). If that session is unavailable, signed out, or gated, ask the user rather than silently falling back to another image generator.

## Interactive Visual Controls
- **Task-fit tuning only (no gratuitous curve canvases):** For unresolved subjective visual tuning (color/tone grading, shader or UI dev-view tuning), offer a compact interactive preview with only controls wired 1:1 to real pipeline parameters (sliders, toggles, split wipe, zoom, reset, copyable params). Use **interactive curves** (RGB/luma, hue-vs-sat/lum) **only for actual color/tone grading**—never bolt ad-hoc HTML canvases or curve widgets onto plain comparisons or domains with their own workflow (such as Blender comparisons).
- **Unified comparisons:** Consolidate multi-option visual, benchmark, or UI comparisons into one view (using the domain's native format, or a single simple tabbed/side-by-side/split-wipe HTML view when appropriate) without adding unrequested tuning controls.
