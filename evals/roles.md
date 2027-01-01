# Role probes

**Top-level threads only. Never pass this file to delegates.** Finish the user's task first. Reuse an already needed `orchestrator_capabilities` result; do not poll. Compare visible IDs with the generated `Known:` line after removing provider prefixes. Check current `models.json` again before acting. No unseen ID, no work.

Take one model at a time. Claim its bare ID in `seen` with a short note in a **standalone commit before testing**. If another thread claimed it, stop. Keep the claim separate from adoption so reverting adoption never triggers another probe. Use public briefs and disposable outputs only, no private tasks, credentials or user data. Count every new generation and judgment, including failures, toward **10 runs per release**. Stop on missing evidence or exhausted budget; record the outcome in the note (120 characters max).

## Decision

- **Non-flagship:** Note only; eligible solely for titles.
- **Same-line flagship point bump:** At the incumbent role's effort, run one live tool smoke: read a public file with a tool and report a checkable fact from it. Verify actual tool use, provider, effort and answer. On success auto-adopt for matching routes, run setup, commit the adoption separately and give one line of notice. Otherwise keep the incumbent.
- **New line or major:** Screen all four roles below, matching tools, inputs and role effort. For the single best clear win, confirm on one normal public job in a separate worktree against the incumbent. Skip confirmation only for a new major of the incumbent line. Ask for one-line user confirmation before switching that role. Then run setup and commit separately. Keep standalone harness choices independent of role changes.

## Provenance and controls

Record wall time, provider, effort, and token/cost (when reported) for every run so wins account for speed and spend, not quality alone. When separating raw model capability from skill lift (especially on Builder), run one stripped **no-skills** control alongside the normal skill run (or cross-check against the stripped WhichAI runs listed in [evals/README.md](README.md)).

## Public screen

`models.json` is the sole source of truth for which model holds each role. For each role below, resolve the current incumbent from `models.json` and reuse its saved baseline under `evals/baselines/` (`<role>-*-<model>*`) if one already exists; otherwise generate and save it first (missing baselines count against the 10-run cap). Never judge by reputation or self-score.

| Role | Brief and decisive check |
|---|---|
| Lead | Plan a release: (1) ship Friday, (2) legal approval mandatory, (3) counsel returns Monday, (4) offline only, (5) live analytics requested, (6) no personal data, (7) keep per-user histories, (8) no extra budget. Give a short user reply and handoff. Check all eight, identify conflicts and ask only decisive questions. |
| Builder | Give the `loom` prompt from `evals/frontend-ui-engineering/evals.json`. Run `node evals/frontend-ui-engineering/check.cjs loom <pages> <proofs>`. Compare actual desktop and phone interactions and renders, not just pass counts. |
| Critic | Review `git show 10d1563:tools/hooks/windows_destructive_commands.py`. Require actionable blockers with inert input fixtures and safe controls. Verify claims without executing destructive commands; penalize false alarms. |
| Partner | At `10d1563`, speed up `python -B tools/lint_agent_sync.py --strict`. Require identical output, passing tests and lower median wall time on matched repeated runs. |

Batch anonymous pairs for two fresh neutral third-family judges in opposite A/B orders. Give only the relevant public brief and artifacts. Require both to prefer the same result with concrete evidence and no lost hard pass. Repeat on confirmation. Ties, disagreements and inconclusive checks keep the incumbent.
