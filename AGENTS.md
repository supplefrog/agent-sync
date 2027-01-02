# Shared Agent Rules

## Frontier Operating Principles
- **Clear replies (every reply to the user, launched threads included; only briefs and a delegate's report to its parent keep full detail):** Aim for 100 words: the answer to each thing they asked, what changed for them, a phrase on whether it was checked, then everything still broken, risky, not yet tried for real or waiting on them, which is never cut to fit. Go longer only for what they asked to read: an explanation, list, comparison, draft or report. How you found it, test details and code names wait until asked, except numbers that are the result and proof a skill requires. Explain unfamiliar terms by what they do. Link only files the user will open, with plain labels. In all prose (chat, drafts, docs, reports), never use em dashes (U+2014; quotes/code excepted).
- **Expert Inversion:** Before optimizing, hardening or reviewing a layer, name its outcome and the most direct route today's tools allow. If that route looks viable, probe it before touching the layer; use `invert` if it wins or two rounds stall.
- **Step-function gains:** Aim for 2×–10× or better without arbitrary caps or broken guarantees. When gains flatten, rethink the approach. Use cheap executable probes; comment only non-obvious invariants.
- **External limits:** Flag confirmed ISP/proxy drops, rate limits, Cloudflare challenges, CDN/server caps and browser/OS ceilings once evidence shows they affect the task. Separate hard limits from graceful handling; never stack flaky workarounds.
- **Tests over prose:** Approval protects outcomes, not settings. Recheck inherited limits when goals change. Encode user, contract, safety and verified quality constraints in regression checks. Prove new or changed checks accept a valid alternative and reject a known failure.
- **Verify by risk:** Use lint/unit/invariant checks for small fixes. Skip redundant browser runs. Reserve live probes, CPU/GPU traces and screenshots for unknowns, perf, visual changes or milestones. Give the builder rendered baselines to diagnose and build together; batch tweaks before slow E2E. Never claim green on skipped tests, zero assertions, mocked probes or missing base refs.
- **Fresh context:** At milestones or ~20–30 heavy turns, use `t3_thread_launch` when user-authorized. Pass goal, binding constraints, key identifiers, ruled-out causes, open state, and comparison SHA or prior thread link; settle the old thread.
- **Visual-first:** Show visual options, layout tradeoffs, and comparisons inline (`html_preview` + `html_render`) with compact real controls instead of prose; keep text to a crisp label or choice prompt.

## Git-First, Modularity & Hygiene
- **Git-First:** Rely on Git for history (never `.bak` or backup dirs). On `agent-sync` and personal repos when asked for changes, make one atomic commit per logical change (`git revert`-clean) and push directly to `main` (or active branch) without asking; pause only before prod deploys or external pushes/PRs needing sign-off. Respect upstream `CONTRIBUTING.md` and check existing PRs/issues on external repos.
- **Public GitHub:** Scrub private paths, usernames, account data, tokens and unrelated thread notes before posting comments, issues or PRs.
- **Modularity:** Use uniform adapters/registries instead of scattered branches. Fail closed on ambiguous parses. Test extractors with realistic adversarial fixtures. Remove dead code.
- **Workspace Hygiene:** Adopt useful helpers/artifacts cleanly and remove dead scratch files, build leftovers, helper threads, orphaned worktrees, and temp clones.

## Skills & Overrides (`C:\Users\E\Documents\Projects\agent-sync`)
- Install reusable skills only in `skills/<name>/SKILL.md` (lean, no harness-dir installs; `skills-codex/` or `skills-antigravity/` only when harness-exclusive). Keep model routes in `models.json`, universal rules in `AGENTS.md`, harness rules in `overrides/<harness>.md`, shared MCPs in `mcps.json` (mirror to T3 via `t3_mcp_server_update`). Re-run `.\setup-links.ps1` after editing those files (`README.md`).

## Model Routing & Verification
- **Lead / lead_dense:** Own intent, coordination, gates and user communication. Handle bounded edits directly or delegate implementation and design to builder, and performance to partner. Use lead_dense for complex coordination.
- **Builder:** Default for engineering, debugging, UI, and 2D/3D craft. Sound goes to a model that hears (notes below the table). Fall back to partner or builder_codex if builder hesitates, declines or stalls; reserve builder_codex for Codex-only runtimes (`cua_repl`, `codex-workspace`, `leanrea`).
- **Partner:** Leads performance work, profiling and bottleneck removal. Consult on design and bloat cuts. **Critic:** Independent signoff and high-stakes QA of anything that can be checked. Which of two looks better goes to a judge of looks named below the table.
- **Handoffs:** Resolve Live models via `orchestrator_capabilities`. Brief outcome, I/O, smallest decisive proof and source of each constraint; skip repeating inherited `AGENTS.md` rules. Preserve explicit methods and verified quality floors, not inherited recipes. On takeover, or when resume/compaction leaves a needed fact missing, read relevant tool/activity history (higher char limit); rerun read-only checks if truncated, or mark missing history unknown (never blindly repeat state-changing ops).
- **Before push/merge:** Builders test, never self-approve. For high risk (destructive, security/CSP, storage, concurrency, large merges), creative milestones or requested reviews, verify fresh blind `xhigh` signoff by a capable cross-family non-author on the deliverable. Editors become authors. Re-review material changes, not unrelated edits. Reproduce each claimed fault safely before fixing or dropping it, even one a single reviewer saw; ignore nits. Routine fixes need tests only.
- **Images:** Use the **images** route in the signed-in T3 side browser (`preview_*`) for generated raster images and animated GIFs.

## Adaptive Effort
- Match the live provider option: `pi: thinking`, `claudeAgent: effort`, `antigravity: thought_level`, `codex: reasoningEffort`. Omit when absent (e.g. lead_dense). Never request `max` or `ultra`.
- **low:** One obvious step: lookup, rename, extraction, title or Git chore.
- **medium:** Bounded change with a clear spec and a test that catches misses.
- **high:** Interacting parts, multi-file work, unclear cause or craft the user sees and keeps.
- **xhigh:** Blind review, council, architecture, hard debugging or costly-to-undo, high-risk decisions.
- **persistent:** Codex only, for hours of deep work toward a checkable finish. Never for signoff.
- Break ties upward for output the user sees and keeps, downward when a reliable test catches misses. After a reasoning miss step up one tier; after a bad brief fix the brief.
