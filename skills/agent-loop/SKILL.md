---
name: agent-loop
description: >-
  Cross-domain meta-agent architecture for high-leverage builds, research, UI,
  3D, and systems work: domain + harness Expert Inversion, atomic verifiable
  slices, fresh blind critic separation, fast minimum-feasible check sensors,
  and explicit diminishing-returns stop conditions. Load when tackling complex
  or quality-critical work where standard one-shot prompting settles too early.
---

# Meta-Agent Loop (Expert Inversion + Blind Gauntlet)

Use this workflow when quality, architecture, or visual/behavioral fidelity actually matters—not for trivial one-step edits.

## 1. Expert Inversion (Before Touching Files or Spawning Workers)
- **Throw out the naive "how":** Keep the user's end outcome, constraints, and invariants, then ask: *how would the #1 domain specialist + #1 AI systems architect solve this from first principles?*
- **Identify real bottlenecks & modern leverage:** Check current tools, model capabilities, and native representations before committing to an implementation (e.g., tiling UV0 + baked UV2 lightmaps instead of low-res unique bakes; multi-view/texture-sheet generation instead of hunting mismatched stock assets).
- **Keep it lean (anti-bloat rule):** Only add subagents or loops where they unlock a real step-function jump. If one tight loop beats five workers, use one.

## 2. Decompose into Smallest Independently Judgeable Units
- Break large goals into atomic pieces that can be built, tested, and verified independently (e.g., one shader/prop/subsystem, one API boundary, one core interaction).
- When delegating to a subagent or peer model, hand it the **end outcome, concrete bar, and house rules**—and explicitly authorize it to invert/improve the technical "how" from first principles rather than blindly following a weak recipe.

## 3. Concrete Bar + Fast Minimum-Feasible Check Sensors
- **Real bar, never adjectives:** Anchor every loop on an inspectable artifact—a reference photo/frame, real competitor UX, quantitative latency/accuracy/FPS target, or adversarial test suite—never *"make it polished"*.
- **Fast check renders/runs during iteration:** Keep inner-loop checks cheap and fast (minimum feasible resolution/samples, fast real-time/EEVEE or isolated ROI/unit probes, headless screenshot checks) so you iterate 10× faster. Reserve slow full-res/full-timeline passes for final verification.
- **Inspect real outputs:** Always open the actual screenshot, video, metric log, or live behavior—never certify from a builder's text summary.

## 4. Fresh-Context Blind Critic + Explicit Saturation Stop
- **Never let a builder grade its own work:** For consequential quality, design, UI, 3D, or architectural deliverables, spawn a **fresh-context critic** (`xhigh` reasoning) with zero builder history—only the spec, concrete bar, and anonymized actual outputs (metadata stripped for visual A/Bs).
- **Split Blocking vs. Non-Blocking Nits:** Only objective bugs, regressions, or quoted spec violations trigger another build pass; nits never block approval.
- **Stop at saturation:** Define the diminishing-returns threshold upfront. Once blocking defects reach zero and the next step would yield only minor incremental polish (`< +0.2–0.3`), stop and ship.
