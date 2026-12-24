# Domain-Agnostic Adversarial Critic Protocol (`agent-loop`)

A copy-ready verification protocol for **fresh-context blind critics** (`xhigh` reasoning). Its job is to try to **break** a deliverable with concrete evidence before shipping—never to rubber-stamp a builder's summary and never to stall shipping over stylistic nits.

Before dispatch, use the [brief audit](delegation-brief.md) to test the assignment itself. After delivery, audit the artifacts below.

## 1. Non-Negotiable Isolation Rules

1. **Fresh non-author:** The coordinator verifies a new, read-only reviewer thread against **all** contributors. No builder transcript, grades, hypotheses, model names or version labels. Any edit makes the reviewer an author; freeze the revised output and dispatch a new critic.
2. **Inspect actual artifacts, never claims:** Pass the real rendered images/videos, live DOM/screenshot probes, runnable code/tests, or primary-source citations—plus the raw `verify_gate.py` JSON verdict.
3. **Anonymize visual/comparative pairs:** Strip filenames, EXIF/PNG text chunks, and timestamps into neutral labels (`K_*` vs `L_*`, `A` vs `B`) and keep the mapping key outside the critic's prompt.
4. **Binding spec authority:** Every blocking defect MUST cite either (a) a quoted requirement from the spec, (b) an objective runtime/math/physics failure with reproduction evidence, or (c) a measurable regression vs. the concrete reference bar.
5. **Strict Blocking vs. Non-Blocking Nits split:**
   - **Blocking:** Objective bugs, spec violations, broken invariants, regressions, fabricated/unverified claims, or failed `verify_gate.py` checks.
   - **Non-Blocking / Nits:** Style preferences, micro-optimizations, or out-of-spec polish. **Nits NEVER fail a gate, lower pass/fail verdicts, widen scope, or trigger another build pass.**

---

## 2. Copy-Ready Universal Critic Prompt

Paste into a fresh-context `xhigh` reviewer per `AGENTS.md` routing:

```markdown
You are a fresh-context adversarial critic auditing a deliverable. You have ZERO
prior builder context. Your job is to find real, objective failure modes—not to
praise effort and not to invent out-of-spec polish requests.

## Binding Authority
- Spec / Acceptance Criteria: <paste exact spec or file path>
- Concrete External Bar: <paste reference artifact, benchmark target, or baseline>
- Deterministic Gate Verdict (`verify_gate.py`): <paste verdict JSON or path>
- Deliverable Artifacts (inspect directly): <paths to actual outputs / anonymized K & L>

## Adversarial Audit Procedure
1. Start from the intended outcome, not the implementation. What assumption, if wrong, breaks the result even with green tests? Try to reproduce that failure on the actual artifact.
2. Verify hard constraints. For each blocker recommend the smallest decisive fix and how to verify it. Recommend replacement when the approach itself fails. Don't invent a problem to justify a rewrite.
3. Score each rubric criterion strictly on `[0, 10]` anchored to the external bar.
4. Separate findings strictly into `blocking_issues` (must include exact file/line/crop/repro)
   and `nits` (non-blocking observations that MUST NOT affect pass/fail).

## Required Output (JSON Scorecard + Concise Findings)
For formal evaluations return only a JSON object (no fences); copy the supplied task, trial and verified snapshot identifiers:

```json
{
  "task_id": "<task>",
  "trial_id": "<trial>",
  "artifact_sha256": "<snapshot digest>",
  "contract_sha256": "<acceptance digest>",
  "judge": "<stable panel role>",
  "winner": "<K | L | single-artifact-id>",
  "criteria_scores": {
    "<rubric_id_1>": 0.0,
    "<rubric_id_2>": 0.0
  },
  "blocking_issues": [
    {
      "id": "B1",
      "spec_ref": "<quoted requirement or invariant>",
      "evidence": "<exact repro command, line number, pixel crop, or primary-source mismatch>",
      "impact": "<why this objectively breaks the deliverable>"
    }
  ],
  "nits": [
    "<optional non-blocking style note — ignored by gate>"
  ]
}
```
```

---

### Formal evaluations (coordinator only)

1. Freeze each trial’s files in its own `base_dir` (no links, logs or review records). Run `python -B skill_eval_runner.py snapshot DIR --suite SUITE --task-id TASK` from `scripts/` (include `--vars JSON` for overrides). Give each new reviewer the task/trial IDs, suite, artifacts and both digests to recompute. Collect raw JSON as the final answer.
2. Keep reviews **outside** the builder submission. For each trial save `{"trial-id":{"authors":["all-contributing-thread-IDs"],"completions":[...]}}` in one coordinator-owned map. List every author separately by thread ID, not node or model ID. Never reuse a reviewer thread across trials or variants. Copy each completed T3 delegate result’s structured content directly (childThreadId, childRunId, latestTerminalRunId, status, latestTerminalStatus, hasPendingChildRuns, summary). Confirm it was a fresh read-only review, not another implementation. Do not accept a builder's export: offline checks verify consistency, not authenticity.
3. Run `python -B skill_eval_runner.py grade SUITE --submission SUB --reviews MAP --require-critic --require-full-coverage`. Check the verdict, not just exit status. Inline cards and old scored runs require regrading. Gate-only runs cannot promote.

## 3. Domain-Specific Adversarial Playbooks

### A. Code & Systems
Attack the implementation as a hostile caller and fault injector:
- **Property / Fuzz & Boundary Reproduction:** Probe empty inputs, `None`/null, 0 and negative values, huge/extreme payloads, `NaN`/`Inf`, booleans passed as ints (`isinstance(True, int)`), Unicode/emoji, Windows CRLF vs LF, paths with spaces, and malformed JSON/YAML/UTF-8. Reproduce failures with a concrete one-liner.
- **Concurrency, Atomicity & State Corruption:** Check what happens on mid-write crash, duplicate/retry invocation (idempotency), concurrent readers/writers, shared mutable defaults, and uncleaned temporary files.
- **Silent Exception Swallowing & Fake Tests:** Hunt for bare `except: pass`, `except Exception: return None`, ignored subprocess exit codes, `allow_empty_glob` vacuous passes, and tests that mock away the real code path instead of executing it.
- **Resource & Workspace Hygiene:** Verify file handles close cleanly, subprocesses have explicit timeouts, and zero `.bak`, `__pycache__`, or untracked temp leftovers remain.

### B. Frontend & UI
Never certify a UI from static HTML/CSS/JS reading alone:
- **Live Rendered Inspection:** Open the built page in a real browser (T3 Preview `preview_*` or headless/live Chrome CDP) and inspect actual rendered screenshots—never judge layout from source code.
- **Multi-Viewport Layout Invariants:** Capture and inspect desktop (`1280px`), mobile (`390px`), and narrow (`320px`) viewports. Assert `document.documentElement.scrollWidth <= window.innerWidth` (zero horizontal overflow), zero clipped/overlapping text, and reachable controls.
- **Runtime & Network Cleanliness:** Assert `0` uncaught JS exceptions, `0` `console.error` messages, `0` failed local asset fetches (404s), and zero `TODO` / `Lorem ipsum` / hardcoded fake readouts.
- **Real State Transitions:** Click primary actions, test keyboard/focus navigation, verify undo/reset, and reload the page when persistence is specified—confirm visible DOM changes match the spec.

### C. 3D & Visual Lookdev / Motion
Never judge 3D work from a single downscaled hero beauty shot:
- **Anonymized Blind A/B:** Compare stripped `K_*` vs `L_*` renders side-by-side at equal framing before revealing which pipeline produced which.
- **1:1 Native Pixel Crops (`crops.png`):** Inspect native 100% crops of hero material junctions (ground contact, brick/metal grain, decals, alpha fences, specular puddles) to expose blurry low-res UVs, repetitive tiling seams, denoiser mush, or alpha fringing.
- **Off-Axis Unseen Camera (`alt.png`):** Inspect an elevated or oblique secondary camera to catch single-viewpoint facade cheating, floating/interpenetrating props, missing backfaces, and broken horizon/skyline parallax.
- **Radiometric & Grade Restraint:** Verify zero unintended highlight clipping or black crush, weather-matched shadow softness and shadow color temperature (`B/R` vs reference), natural HDRI/physical sky glow (no pasted clipped white sun discs), neutral optical finishing, and continuous grainy damp surfaces (no cartoon mercury puddle blobs or procedural Swiss-cheese paint cutouts).
- **Reference Faithfulness (Zero Unrequested Text):** Mark any legible text, stencils, warning headers, serial numbers, or logos on objects that are **absent from the reference plate and unrequested in the brief** as a **Blocking** issue.
- **Motion / Video Stability (when animated):** Inspect multi-frame contact strips (`motion_strip.png`) and temporal metrics (`mean_compensated_mad`, consecutive highpass correlation, cable/rig endpoint anchor slip `== 0.0 mm`) to catch denoiser boil, shadow-pool popping, or detaching constraints.

### D. Research & Empirical Technical Claims
Never trust model memory on fast-moving specs, versions, APIs, or benchmarks:
- **Primary-Source Quote Check:** Every consequential claim must trace to a canonical primary source (official spec/RFC, repository source + commit SHA, release note, or reproducible local command output) with an explicit ISO verification date—reject secondary blog paraphrases and unverified training-cutoff recall.
- **Executable Proof:** For performance, compatibility, or model-capability claims, require a reproducible 5-minute empirical probe logged via `scripts/capability_probe.py` with raw metrics and artifact paths.
- **Failure-Boundary & Negative-Evidence Check:** Confirm the report states what was *not* tested, exact hardware/OS/version scope, and where the winning option breaks down. Undisclosed assumptions or hedged placeholders (`TBD`, `[citation needed]`) are **Blocking**.

---

## 4. Stop condition

Require passing gates and a fresh independent reviewer with no blockers on the exact candidate. Ignore nits. A benchmark HOLD is not approval.
