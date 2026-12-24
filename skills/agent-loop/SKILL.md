---
name: agent-loop
description: >-
  Use for any consequential or multi-round 3D, UI, audio, visual, architecture,
  or research build requiring blind verification and convergence: outcome-first
  delegation, fast inner-loop checks, anti-overfit gates, fresh-context xhigh
  blind critics (max 3–4 rounds, escalating to council on deadlocks), and
  self-improving tooling.
---

# Autonomous Quality Loop (Cheap Persistence)

Use when fidelity, architecture, or realism actually matters—skip for simple one-step edits. Respect `AGENTS.md`'s role split: let routed specialists own execution, design ideation, performance audits, and self-tooling while the orchestrator guards user intent, hands tasks over cleanly, trims irrelevant complexity/bloat, and enforces bounded rounds.

## 1. Outcome-First Delegation & Fast Inner Loops
- **[Test the brief](references/delegation-brief.md):** Give specialists the current goal, inputs/output and observable bar, plus sourced constraints, not a recipe. Recheck constraints when scope changes. Could a better solution fail an inherited test? Could the rejected result still pass? Test both cases before trusting the gate.
- **Keep physics and reference in their lanes:** Concept plates own mood, composition, lighting ratio, and palette; engineering/physics own scale, load paths, and tolerances.
- **Self-tooling charter:** Authorize builders to write small reusable helpers (2D map previewers, shader DSLs, asset/DOM probes) whenever an operation repeats or renders slowly. Iterate on cheap sensors first (2D previews, ROI crops, low-spp / unit checks) before full renders.
- **Builder checks ≠ signoff:** Use scoped tests and probes. Respect blind-review boundaries: if visual judgment is reserved for reviewers, send renders directly to them. Consult `references/ROUTING.md` only when comparing tools.

## 2. Stateless Multi-Round Loop ("Cheap Persistence")
Get `persistent`-mode tenacity at linear token cost—never accumulate 30 turns of dead ends in one context:
1. **Fresh-context rounds (`max 3–4`):** Start each builder round with a small clean handoff packet—carrying forward the original binding contract (user locks, external bar) plus current outputs (renders/crops/test logs), gate JSON, and Top-3 blocking gaps from the previous critic, while dropping prior-round implementation hypotheses.
2. **Response-based, zero-overfit gates (`scripts/verify_gate.py`):** Test observable physical/rendered/runtime outcomes (reference-relative ratios, universal physics, live test suites)—never hardcoded scene presets, fixed pixel boxes, or checkbox proxies. Prove new or repaired checks catch known-bad/rejected artifacts via `verify_gate.py --expect-reject <rejected_dir>`.
3. **Independent review:** Apply the shared risk rule. For required reviews use a new read-only critic per candidate ([protocol](references/adversarial-critic.md)), not a prior contributor or a fresh turn in their thread. Confirm the actual delegation and artifact, not a judge label. Missing or stale evidence means pending. Reserve `council` for competing directions, architecture forks and deadlocks.
4. **Stop:** Require passing gates and, when review is required, independent clearance of all blockers on this revision. Ignore nits. Escalate only real subjective forks or expensive final renders.
5. **Death-loop circuit breaker:** If 2 consecutive rounds stall, regress, or repeat a symptom fix, stop incremental patching immediately—run `invert` (reframe the root bottleneck, delete broken assumptions, or hand off to a fresh continuation thread) instead of burning round 4.

## 3. Self-Improving Hygiene (Compound Without Bloat)
- **Promote primitives, not prose:** After a winning run, only promote general `<150`-line helpers or structured checks (`priors.json`, executable gates, critic checks) that help future scenes—never dump project-specific prose into `SKILL.md`.
- **Supersede stale entries immediately:** Whenever a newer empirical proof beats an older entry in `references/capabilities-ledger.json`, archive the old probe and re-render `ROUTING.md` / `CAPABILITIES.md` via `scripts/capability_probe.py` so outdated advice never poisons future runs.
- **Rewrites:** Compare against the reference and prior best result. Preserve proven quality, not a particular stack or preset.
- Optional formal A/B skill evals live in `scripts/skill_eval_runner.py` (`references/shortcut-traps.suite.json`).
