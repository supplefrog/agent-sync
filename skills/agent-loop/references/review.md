# Blind review: single result or A/B

**Coordinator.** Freeze the deliverable and record its revision. Use a fresh read-only non-author at xhigh (or high for opening-only visual taste triage). Verify reviewer identity against all contributors; a builder's own model family never judges its own visual taste. Give the original verbatim request, sourced constraints, and real artifacts: runnable code, rendered frames, audio, citations or data. Omit builder history, suggested fixes, earlier grades, identities, skill jargon, and version hints. Run destructive checks only on disposable copies.

**For a pair**, give both sides identical inputs, budgets and viewing conditions. Randomize neutral labels, remove metadata and keep the key private. Where order could decide a close call, ask independent judges in opposite orders.

## General engineering, architecture & research reviews

1. Inspect each result directly against the request before comparing. What could still be wrong if every supplied test passed? Try that case. Exercise interactions, inspect motion and edges, or reproduce the claimed measurements as applicable.
2. Use stable finding IDs (`S1`, `S2`, ...). For each blocker give the binding requirement or objective regression, exact repro or artifact location, impact and smallest decisive retest. Distinguish a missing measurement from a measured failure. Flag unneeded code, guards or low-value/redundant tests (delete, trim or fold). Separate taste, rare edge cases, UI polish, and bare "add a test" asks that do not name a realistic missed regression into nits; they never change the verdict.
3. Return pass, blocked or pending per candidate. For A/B name the stronger result or tie and cite the deciding evidence. A relative winner can still fail. Reward task completion, not effort, verbosity or resemblance to an assumed workflow.

## Rendered UI reviews (Three separate, non-averaged ledgers)

Never average runtime defects, visual taste, and page length into one composite score, and never edit a skill and its taste rubric in the same cycle.

1. **Gate (automated pass/fail only):** Run runtime, overflow, audio, and interaction probes as a strict pass/fail ship gate. Do **not** feed probe telemetry, section counts, or skill vocabulary into the taste critique.
2. **Taste (opening-first blind critique):** Give a cross-family reviewer (any family but the builder's) ONLY the verbatim user request and unlabeled native-scale desktop and phone openings (`telemetry.json` names the files). Ask before any rationale: *"Which would you rather enter and use for this request (A, B, or tie), and what specific pixels pull you in or trigger generic AI-slop repulsion?"* For a single build, ask whether the opening is `Client-Ready`, `Competent-Interchangeable`, or `Reject` against real-world peers. Never reward extra chrome, loud poster cosplay, or decorative banners over restraint and clarity. Use this to find faults, not to pick a winner: across 49 pairs of blurred openings a person had already judged, the best model agreed 73% of the time and the weakest under half. A blind human ranking decides taste.
3. **Use (task & whole-visit usability):** Separately inspect that the main action really completes, by operating it or by a passing `--flow` (the probe's `action` picture is taken before the flow runs), phone usability, and any continuation (`inside`/`ending` only when multi-screen). Never penalize a focused single-screen workspace for lacking below-the-fold sections, and never reward unasked-for widgets, hearts, clocks, or export slabs.

**Closeout.** Confirm the reviewed revision and reproduce blockers. After the independent pass, check prior failures with neutral repros. Missing, stale or inaccessible evidence means pending. Keep the incumbent on a tie. Re-review material fixes on the new revision with a fresh critic; an editor is an author. Ignore nits.
