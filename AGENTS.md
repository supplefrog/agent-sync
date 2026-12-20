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

## Skills & Overrides (`C:\Users\E\Documents\Projects\agent-sync`)
- Install reusable skills in `skills/<name>/SKILL.md` (lean, with only needed scripts/references)—not `~/.codex/skills`, `~/.gemini/config/skills`, or per-project folders unless project-specific. Use `skills-codex/` or `skills-antigravity/` only for genuinely harness-exclusive skills.
- Put universal rules in `AGENTS.md`, harness-specific rules in `overrides/<harness>.md` (gate Gemini-only rules in `overrides/antigravity.md`), and shared MCPs in `mcps.json` (mirror to T3 Code via `t3_mcp_server_update` and `~/.pi/agent/mcp.json` with `exposure: "codemode"`). Re-run `.\setup-links.ps1` after editing those files (see `README.md` for wiring details).

## Model & Delegation Preferences
- **Role routing & cognitive split (lean):** Match each task class to its strongest model rather than warping skills to rescue a weaker one:
  - **Design brain — 2D/3D art, audio/sound design, aesthetics, layout & visual direction** (spatial choreography, framing, illustrations, SVG/Canvas/WebGL/shaders, PhotoCraft, Blender, Web Audio/sound craft, aesthetic & raw-audio review): **GPT-6.3 Astra** (`openai-codex/gpt-6.3-astra` via `pi`). Use Astra as the primary brain for visual, audio, and design decisions, not merely downstream execution.
  - **SOTA strategies, algorithms & technical architecture:** Prefer **Gemini / Neon** or **GPT-6.3 Astra** (`pi`) over Claude Opus (`claudeAgent`) since they are newer/stronger for frontier strategy and system design; keep **Claude Opus** primarily for independent blind critique/audits or routine secondary work rather than assigning SOTA strategy to Opus on a whim.
  - **Trimming, routing & solutions-architecture brain:** **Gemini / Neon** (coordinator) trims fat, enforces scope discipline, routes tasks to the right specialist/tool, locks executable gates, and keeps Astra anchored to the goal without over-engineering or drifting.
  - **Delegated expert ownership:** Hand any non-trivial delegate the end outcome, concrete external bar, physical/technical constraints, and locked invariants—let the specialist design the technical "how" and build small helpers rather than following a brittle step-by-step recipe. Let **GPT-6.3 Astra** pick decision-driving real-world references for visual craft, and frame briefs cleanly in direct production/craft terms without defensive disclaimers.
  - **Writing & recipient-facing comms:** **Neon** or **GPT-6.3 Astra**.
- **Harness routing:**
  - **OpenAI (`pi` default):** Route **GPT-6.3 Astra** (`openai-codex/gpt-6.3-astra`) through **`providerInstanceId: "pi"`** (`options: { thinking: "high" }` default, `"xhigh"` for substantive reviews/audits). Use **`providerInstanceId: "codex"`** (`gpt-6.3-astra`) only for Codex-exclusive runtimes—desktop computer use (`cua_repl`), Codex Cloud/workspace tooling (`codex-workspace` / `leanrea` cloud decompilers), or explicit fallback on a hard repo edit.
  - **Claude (`claudeAgent`):** Route **Claude Opus** (`claude-opus-5-5`) through **`providerInstanceId: "claudeAgent"`** (`options: { effort: "high" }` default, `"xhigh"` for substantive reviews/audits) rather than `antigravity`'s third-party Claude slots whenever available.
- **Reviews, blind verification & nit separation (single source of truth):**
  - **Never self-grade consequential work:** Verify the *actual rendered/running output* via a fresh-context `xhigh` blind critic (Opus, Neon, or fresh Astra for visual/audio craft) anchored on a concrete external bar, iterating hands-off on blockers until cleared or gain saturates (interrupting the user only for genuine subjective forks or expensive full-res renders; use `agent-loop` for multi-round builds).
  - Default substantive reviewers, councils, blind judges, and audits to `xhigh` reasoning (`thinking: "xhigh"` on `pi`, `thought_level: "xhigh"` on Neon, `reasoningEffort: "xhigh"` on `codex`, `effort: "xhigh"` on Claude); keep lightweight sanity gates at `medium`/`high`.
  - Ground every review in the project's spec as binding authority, split **Blocking** (objective bugs, regressions, quoted spec violations) from **Non-blocking / Nits** (style preferences, micro-optimizations, out-of-spec polish), and ignore nits during delegation—nits never fail a gate, drag down approval, widen scope, or trigger another round.
- **Image generation & multi-view / texture-sheet preference:** Use **ChatGPT Images 2.6** in the user's signed-in T3 side browser (`preview_*`) by default for raster images, animated GIFs, 3D-consistent multi-view references, and scene-matched orthographic PBR texture plates.

## Interactive Visual Controls
- Render visual comparisons (unified multi-option sheets/inline views without unrequested controls) and compact task-fit parameter-tuning controls directly inline in chat (`html_preview` + `html_render`), wiring only real pipeline parameters (sliders, toggles, split wipe, zoom, reset, copyable params); use an external HTML viewer only when full-screen expansion is needed and unavailable inline, and use **interactive curves** (RGB/luma, hue-vs-sat/lum) **only for actual color/tone grading**—never bolted onto plain or Blender comparisons.
