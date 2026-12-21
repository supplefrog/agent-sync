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

Use when fidelity, architecture, or realism actually matters—skip for simple one-step edits. Respect `AGENTS.md`'s role split: let Astra own general implementation, craft, and self-tooling while Neon orchestrates intent, cuts irrelevant complexity/bloat, audits performance, and enforces clean bounded rounds.

## 1. Outcome-First Delegation & Fast Inner Loops
- **Hand off outcome + bar + invariants, never step-by-step recipes:** Give the specialist the end goal, concrete external bar (reference plate, benchmark, or test suite), and hard physical/technical constraints. Let them choose or build the best technical method from first principles.
- **Keep physics and reference in their lanes:** Concept plates own mood, composition, lighting ratio, and palette; engineering/physics own scale, load paths, and tolerances.
- **Self-tooling charter:** Authorize builders to write small reusable helpers (2D map previewers, shader DSLs, asset/DOM probes) whenever an operation repeats or renders slowly. Iterate on cheap sensors first (2D previews, ROI crops, low-spp / unit checks) before full renders.
- **Empirical sensors before extra critic turns:** Close deterministic coding and bounded UI passes with live dogfooding, automated tests, profiling (`--cpu-prof`/traces), and direct inspection of rendered screenshots (collapse separate spec + build turns into one Astra pass when baselines show the gap). Check `references/ROUTING.md` (`CAPABILITIES.md` / `scripts/capability_probe.py`) only when comparing tools.

## 2. Stateless Multi-Round Loop ("Cheap Persistence")
Get `persistent`-mode tenacity at linear token cost—never accumulate 30 turns of dead ends in one context:
1. **Fresh-context rounds (`max 3–4`):** Start each builder round with a small clean handoff packet—only the reference bar, current outputs (renders/crops/test logs), gate JSON, and Top-3 blocking gaps from the previous critic.
2. **Response-based, zero-overfit gates (`scripts/verify_gate.py`):** Test observable physical/rendered/runtime outcomes (reference-relative ratios, universal physics, live test suites)—never hardcoded scene presets, fixed pixel boxes, or checkbox proxies. Prove new checks catch negative-control mutations.
3. **Risk-gated blind critic (`xhigh`, skip when empirical gates suffice):** Only invoke a fresh-context blind critic (`references/adversarial-critic.md`; zero builder history; prefer fresh Astra or Neon, reserving Opus for 3-family `council`, blind A/B juries, or high-stakes adversarial QA) for **high-risk merges** (destructive mutations, auth/concurrency/storage races, security/CSP) or **high-variance creative builds** (3D/visual/audio where automated gates can't prove fidelity). Split **Blocking** defects from **Non-blocking nits** and strictly ignore nits. Reserve full 3-family `council` for competing directions, high-stakes architecture forks, or breaking deadlocks.
4. **Hands-off stop condition:** Keep iterating silently until **all gates pass (`blocking_failures == 0`)**, **blind critic `blocking_issues == []`**, and marginal gain saturates (`< +0.2–0.3` over a round). Escalate to the user only for genuine subjective forks or final expensive full-res approvals.
5. **Death-loop circuit breaker:** If 2 consecutive rounds stall, regress, or repeat a symptom fix, stop incremental patching immediately—run `invert` (reframe the root bottleneck, delete broken assumptions, or hand off to a fresh continuation thread) instead of burning round 4.

## 3. Self-Improving Hygiene (Compound Without Bloat)
- **Promote primitives, not prose:** After a winning run, only promote general `<150`-line helpers or structured checks (`priors.json`, executable gates, critic checks) that help future scenes—never dump project-specific prose into `SKILL.md`.
- **Supersede stale entries immediately:** Whenever a newer empirical proof beats an older entry in `references/capabilities-ledger.json`, archive the old probe and re-render `ROUTING.md` / `CAPABILITIES.md` via `scripts/capability_probe.py` so outdated advice never poisons future runs.
- **Preserve champions on rewrites:** On layout or architecture rewrites, carry forward verified champion PBR/asset stacks and gate against both the reference and the prior quality champion.
- Optional formal A/B skill evals live in `scripts/skill_eval_runner.py` (`references/shortcut-traps.suite.json`).
