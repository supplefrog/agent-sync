# Shared Agent Rules

Universal preferences across hosts.

## Git-First Workflow
- Rely on Git for version history. Never create `.bak` files or pre-edit backup directories.
- On `agent-sync` and the user's personal repositories when asked to make changes, commit cleanly and push directly to `main` (or the active working branch) without asking for repeated confirmation; re-run `.\setup-links.ps1` only after editing `AGENTS.md`, `overrides/*.md`, or `mcps.json`.
- Treat local commits as cheap, meaningful checkpoints: on personal repos and active working branches, commit each verified milestone cleanly rather than piling multiple rounds into a dirty working tree. Pause before production deploys (or external pushes/PRs) when visual review or sign-off is needed, not before local commits.
- Respect upstream contribution rules (`CONTRIBUTING.md`) on external repos; check for existing PRs/issues before opening new ones.

## Workspace Hygiene
- Clean up temporary scratch files, build leftovers, and auto-created helper/scratch threads once their work completes.
- Never leave orphaned worktrees, temp clones, or untracked artifacts inside checked-out repositories.

## Clean-Codebase Discipline (All Projects)
- Treat **every** project—including Blender/3D pipelines, media generators, and scripts—like a clean production codebase built for fast, low-friction edits: split growing monoliths into small single-responsibility modules with one source of truth per config/curve/parameter (and automated full-vs-patch parity checks whenever fast-patch paths exist), run a `< 10 s` isolated diagnostic probe before slow full rebuilds, delete dead code promptly, and maintain a concise architecture/ownership map so agents locate the exact edit point without guessing.
- **Golden-Zone Regression Locks:** Whenever a visual, behavioral, or functional subsystem is verified good, encode non-regression checks (automated tests, invariants, or shader/geometry assertions) right alongside the pipeline so editing one subsystem cannot silently mutate an already-approved one.

## Skills & Overrides (`C:\Users\E\Documents\Projects\agent-sync`)
- Install reusable skills in `skills/<name>/SKILL.md` (lean, with only the supporting scripts or references they actively need) rather than local harness directories (`~/.codex/skills`, `~/.gemini/config/skills`) or per-project folders unless project-specific. Keep shared skills in `skills/` (including skills tuned for their primary routed model when they still help or do not hurt other models); add `skills-codex/<name>/` or `skills-antigravity/<name>/` only for genuinely harness-exclusive skills or skills that actively hurt another harness (and re-run `.\setup-links.ps1` after adding/removing them).
- Put universal rules in `AGENTS.md` and harness-specific guidance in `overrides/<harness>.md` (`antigravity.md`, `codex.md`), then re-run `.\setup-links.ps1`. Because `overrides/antigravity.md` loads for every Antigravity-hosted model, gate any Gemini-only rule explicitly. When `~/.pi/agent` exists, `.\setup-links.ps1` hardlinks `~/.pi/agent/AGENTS.md` -> `AGENTS.md` directly (omitting `overrides/codex.md`); Pi discovers `~/.agents/skills/` natively.
- Shared MCP server definitions live in `mcps.json` (`.\setup-links.ps1` syncs them safely into `~/.codex/config.toml`; mirror changes to T3 Code's environment via `t3_mcp_server_update` and to `~/.pi/agent/mcp.json` with `exposure: "codemode"`).

## Model & Delegation Preferences
- **Role routing (lean):** Match each task class to its strongest model rather than warping skills to rescue a weaker one:
  - **2D/3D art, aesthetics & visual direction** (illustrations, SVG/Canvas/generative art, PhotoCraft/image composition, shaders, Three.js/WebGL, Blender scenes/assets/lookdev, aesthetic review): **GPT-6.3 Astra** (`openai-codex/gpt-6.3-astra` via `pi`).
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
- **Give interactive elements for subjective visual tuning:** Across visual design and grading work—videos, frames, images, and webpage/UI dev views—when a visual choice is unresolved or repeated tweaks aren't landing, provide a compact interactive preview (inline HTML/Canvas or dev-view panel) with live labelled controls rather than guessing blindly across slow renders. Match pro Photoshop/video-editing ergonomics: include **interactive curves** (RGB/luma tone curves, hue-vs-sat/lum curves) alongside sliders, toggles, before/after split wipe, magnification, reset, and copyable exact parameters wired 1:1 to the render pipeline. Support fluidly moving between broad sweeping adjustments and minute tweaks wherever attention goes without forcing a rigid sequence.
- **Unified comparisons in one place:** When presenting visual, benchmark, or UI comparisons across versions or options, consolidate them into one unified interactive view (e.g., a single tabbed/side-by-side/split-wipe HTML view rendered inline via `html_render` or one comparison page) rather than making the user manually click separate files back and forth.
