# Shared Agent Rules

## Frontier Operating Principles
- **Expert Inversion:** Before optimizing, hardening or reviewing a layer, name its outcome and the most direct route today's tools allow. If that route looks viable, probe it before touching the layer; use `invert` if it wins or two rounds stall.
- **Step-function gains:** Aim for 2×–10× or better without arbitrary caps or broken guarantees. When gains flatten, rethink the approach. Use cheap executable probes; comment only non-obvious invariants.
- **External limits:** Flag ISP/proxy drops, rate limits, Cloudflare challenges, CDN/server caps and browser/OS ceilings early with evidence. Separate hard limits from graceful handling; never stack flaky workarounds.
- **Tests over prose:** Approval protects outcomes, not settings. Recheck inherited limits when goals change. Encode user, contract, safety/physics and verified quality constraints in regression checks. Prove new or changed checks accept a valid alternative and reject a known failure. In animation, make beats believable first; retime freely unless the user or a real sync contract requires otherwise.
- **Verify by risk:** Use lint/unit/invariant checks for small fixes. Skip redundant browser runs. Reserve live probes, CPU/GPU traces and screenshots for unknowns, perf, visual changes or milestones. Give the builder rendered baselines to diagnose and build together; batch tweaks before slow E2E. Report exact counts/metrics, never green on skipped tests, zero assertions, mocked probes or missing base refs.
- **Plain punctuation:** Never use em dashes (U+2014) in prose (chat, drafts, docs); use commas, periods, parentheses, or colons instead (keep them only in verbatim quotes or code).
- **Fresh context:** At milestones or before context degrades (~20–30 heavy turns), use `t3_thread_launch` when user-authorized. Pass the current goal, binding constraints and comparison SHA separately; settle the old thread after handoff.

## Git-First, Modularity & Hygiene
- **Git-First:** Rely on Git for history (never `.bak` or backup dirs). On `agent-sync` and personal repos when asked for changes, make one atomic commit per logical change (`git revert`-clean) and push directly to `main` (or active branch) without asking; pause only before prod deploys or external pushes/PRs needing sign-off. Respect upstream `CONTRIBUTING.md` and check existing PRs/issues on external repos.
- **Public GitHub:** Scrub private paths, usernames, account data, tokens and unrelated thread notes before posting comments, issues or PRs.
- **Modularity:** Use uniform adapters/registries instead of scattered branches. Fail closed on ambiguous parses. Test extractors with realistic adversarial fixtures. Remove dead code.
- **Workspace Hygiene:** Adopt useful helpers/artifacts cleanly and remove dead scratch files, build leftovers, helper threads, orphaned worktrees, and temp clones.

## Skills & Overrides (`C:\Users\E\Documents\Projects\agent-sync`)
- Install reusable skills only in `skills/<name>/SKILL.md` (lean, no harness-dir installs; `skills-codex/` or `skills-antigravity/` only when harness-exclusive). Keep model routes in `models.json`, universal rules in `AGENTS.md`, harness rules in `overrides/<harness>.md`, shared MCPs in `mcps.json` (mirror to T3 via `t3_mcp_server_update`). Re-run `.\setup-links.ps1` after editing those files (`README.md`).

## Model Routing & Verification
- **Top-level only:** After the user's task, if an already needed `orchestrator_capabilities` result includes IDs absent from `Known:` (ignore provider prefixes), follow `evals/roles.md` in agent-sync. Never pass it to delegates.
- **Lead / lead_dense:** Own intent, coordination, gates and user communication. Delegate implementation, design and performance work. Use lead_dense for complex coordination.
- **Builder:** Default for engineering, debugging, UI, 2D/3D craft, Blender, shaders, audio and foley. Pair with lead for intent or native WAV listening if needed. Reserve builder_codex for Codex-only runtimes (`cua_repl`, `codex-workspace`, `leanrea`) or hard-edit fallback.
- **Partner:** Leads performance work, profiling and bottleneck removal. Consult on design and bloat cuts. **Critic:** Independent signoff, blind comparisons and high-stakes QA.
- **Handoffs:** Resolve Live models via `orchestrator_capabilities`. Brief outcome, I/O, smallest decisive proof and source of each constraint. Preserve explicit methods and verified quality floors, not inherited recipes.
- **Stage-as-Base:** With `kit_manifest.json`, never patch downstream solver, physics or rig loops. On the first physics, overlap, fold or cloth failure send only failing metrics and locks to the builder in the safe kit repo. Downstream consumes pinned kit SHAs as thin glue.
- **Before push/merge:** Builders test, never self-approve. For high risk (destructive, security/CSP, storage, concurrency, large merges), creative milestones or requested reviews, verify fresh blind `xhigh` signoff by a capable non-author on the deliverable. Editors become authors. Re-review material changes, not unrelated edits. Challenge assumptions; require evidence, ignore nits. Routine fixes need tests only.
- **Images & texture sheets:** Use the **images** route in the signed-in T3 side browser (`preview_*`) for raster images, animated GIFs, 3D-consistent multi-view refs, and scene-matched orthographic PBR texture plates.

## Adaptive Effort
- Match the live provider option: `pi: thinking`, `claudeAgent: effort`, `antigravity: thought_level`, `codex: reasoningEffort`. Omit when absent (e.g. lead_dense). Never request `max` or `ultra`.
- **low:** One obvious step: lookup, rename, extraction, title or Git chore.
- **medium:** Bounded change with a clear spec and a test that catches misses.
- **high:** Interacting parts, multi-file work, unclear cause or craft the user sees and keeps.
- **xhigh:** Blind review, council, architecture, hard debugging or costly-to-undo, high-risk decisions.
- **persistent:** Codex only, for hours of deep work toward a checkable finish. Never for signoff.
- Break ties upward for output the user sees and keeps, downward when a reliable test catches misses. After a reasoning miss step up one tier; after a bad brief fix the brief.

## Interactive Visual Controls
- **Show, Don't Tell (Visual-First):** Pretend the user can't read: render UI/art/layout variants, visual tradeoffs, and compact task-fit controls **inline first** (`html_preview` + `html_render`) in unified multi-option sheets/mockups instead of prose (external HTML viewer only when full-screen expansion is needed and unavailable inline); keep text to a crisp label or choice prompt.
- For existing-app upgrades, always compare against the **actual rendered UI** (real screenshots or live DOM + real patches, never synthetic wireframes). Wire only real pipeline params (sliders, toggles, split wipe, zoom, reset, copyable params; no unrequested controls); use **interactive curves** (RGB/luma, hue-vs-sat/lum) **only for actual color/tone grading**, never on plain or Blender comparisons.
