# Multi-Model Council Hillclimbing

Use this protocol **only for high-variance creative or subjective skills** (writing, visual/audio direction, taste-heavy workflows) when optimizing for the skill's **primary routed model(s)** (chosen by **post-skill ceiling**, not raw no-skill defaults). Deterministic and tool skills should use unit tests, end-to-end dogfooding, and blind `xhigh`/council design review instead.

## 1. Frozen Train / Holdout Eval Split

Before editing the skill, partition test prompts and freeze assertions:

- **Train set (2–4 prompts):** Cases whose failures and transcripts the editor inspects when proposing revisions.
- **Holdout set (2–4 unseen prompts):** Realistic tasks covering edge cases and format/register variety that the editor never sees. Score holdout solely for accept/reject gating.
- **Baseline & isolation:** Snapshot the starting champion outside live `skills/` directories (e.g., in an isolated scratch `champion/` folder). Keep `without_skill` control runs cached for each prompt to confirm the skill continues to outperform no-skill execution.
- **Hard assertions:** Freeze objective pass/fail checks upfront in `eval_metadata.json` so optimization cannot relax requirements to raise scores.

## 2. Split-Role Council Protocol

Separate generation, judging, editing, and diff review so no single model grades its own prose or patches examples verbatim:

1. **Execution arms (isolated fresh delegates):** Run Champion and Challenger in fresh, isolated sessions on the skill's **primary routed model(s)** (e.g., Neon for writing) with equivalent tools and inputs. Do not add non-target models to the optimization average just because they exist; only run multi-model writer arms when the skill genuinely has multiple primary writers. Save outputs to `iteration-N/<eval>/<arm>/run-1/outputs/` and verify skill exposure (`without_skill` = 0 skill reads; `champion` / `challenger` read only from the draft path outside live `skills/`).
2. **Blind cross-family jury (`council`):** Shuffle all candidate outputs per prompt under opaque IDs (e.g., `E1-A`, `E1-B`). Invoke a cross-family council (e.g., Claude Opus, GPT-6.3 Astra, Gemini Neon) with [agents/comparator.md](../agents/comparator.md) framing and zero filesystem access to the workspace key. Cross-family voting cancels single-model self-preference; record per-judge ranks, rubric scores, and concise failure reasons before unblinding.
3. **Single proposer + pre-run anti-overfit diff gate:** Feed only **train** failures and transcript observations to one editor to propose the smallest general revision following `SKILL.md`'s *Anti-Overfit & Ablation Discipline*. Before spending generation tokens on a rerun, pass the proposed `SKILL.md` diff to a fast critic and reject it if it:
   - Hardcodes train prompts, entities, or phrasing instead of generalizable rules.
   - Adds rigid `ALWAYS`/`NEVER` patches where explaining *why* would generalize cleanly.
   - Patches a single model's quirk into a shared skill rather than isolating model-specific guidance or improving general clarity.
   - Increases skill length without pruning weaker or redundant instructions.

## 3. Parsimony-First Ratchet & Stop Rules

- **Promote Challenger -> Champion only if:**
  1. Zero regressions on frozen hard assertions.
  2. Blind council consensus improves on **holdout** (or improves **train** with zero holdout regression) on the primary target model(s)—never promote a challenger via a combined multi-model mean if the primary model regresses on holdout or loses frozen hard assertions.
  3. On a tie within judge noise, the **shorter skill wins**.
- **Periodic ablation rounds:** Every 2–3 iterations (or whenever the skill grows), test a **deletion candidate** that removes the weakest rule or paragraph; accept the cut whenever holdout performance holds.
- **Stop when:**
  - Frozen hard assertions are saturated (near 100%) and holdout score deltas fall within judge run-to-run variance (~±0.2 points)—stop rather than chasing a literal 10.0 on subjective tasks.
  - Holdout fails to improve for 2 consecutive iterations.
  - Remaining differences are subjective taste—present the final Champion vs. Baseline comparison concisely (or inline via `html_preview` + `html_render` for visual outputs).
  - `with_skill` stops meaningfully beating `without_skill` (retire or move the rule out of a skill).

## 4. Portable Trigger Hillclimbing (Windows / Multi-Model)

Run trigger optimization portably across hosts without POSIX-only CLI loops:

1. Build ~20 concrete queries (`should_trigger: true` and tricky near-miss `should_trigger: false`).
2. Split 60% train / 40% holdout, stratified by `should_trigger`.
3. Run fresh isolated target-model delegates with the candidate `description` (and no body hints) against the queries; record binary trigger rate from observed skill reads (`SKILL.md` loaded or not).
4. Revise `description` using only **train** misses (false positives / false negatives), keeping it concise and free of catchalls.
5. Select the winning `description` strictly by **holdout** score (tie-breaking on shorter length).

## 5. Autonomous by Default

Run the hillclimbing loop end-to-end without blocking on the user. Use supplied edge cases or derive realistic train/holdout prompts directly from the task, promote the verified Champion into `agent-sync/skills/`, and report the final Champion vs. Baseline diff and holdout deltas.
