---
name: invert
description: Trigger when the user says 'invert' or 'step-function audit' to rethink a repo, skill, architecture, or stalled thread without incumbent bias.
---

# Expert Inversion (Step-Function Audit)

Stop incremental patching. Inspect the live repo, skill, or thread with zero attachment to prior code (best run from the orchestrator or a fresh pass, never defending prior diffs), and assume permission to discard the incumbent approach when a clean redesign wins.

## Pass (Apply Only What Fits)
1. **10× Root Bottleneck & Reframing:** Name the actual upstream constraint, wrong abstraction, or unstated premise capping the ceiling. State what a 2×–10× leap looks like without breaking locked invariants—rejecting arbitrary small caps and local symptom fixes.
2. **Ruthless Deletion List:** List concrete targets to delete instead of maintain: overscoped layers, artificial blockers, dead code, technical debt, stale/misdirecting comments (keep comments for non-obvious invariants *only*), and hand-holding prose scaffolding that frontier models no longer need.
3. **Targeted Probes (Only When Cause Is Unknown or Recurring):** For a known targeted refactor/redesign, skip extra scaffolding and fix the component directly. Only when root cause is unclear or the same failure class keeps recurring, add a cheap upfront check or non-regression lock at the earliest boundary.
4. **Anti-Context-Rot Handoff:** If this thread has accumulated dead ends or heavy bloat (~20–30+ turns or a stalled loop), package the locked baseline, commit SHAs, inversion plan, and next concrete goal into a fresh continuation thread (`t3_thread_launch`) and settle the old thread.

## Output & Action Contract
- Ground every finding in inspected files, measurements, or observed failures—never generic advice.
- Rank proposed moves by leverage (highest step-function gain or deletion impact first) and name any locked invariants that must hold.
- If execution is authorized, apply the deletions and highest-leverage move immediately (with real end-to-end verification) instead of stopping at a manifesto; otherwise ask only for decisions that materially fork the architecture.
