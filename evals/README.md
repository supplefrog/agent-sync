# Model and Skill Benchmarks

Index of both benchmark suites used to evaluate models and skills. Keep this index in `evals/`, not in always-loaded rules or skill descriptions.

## 1. Personal Benches (this repo, `evals/`)

Best for deciding **which model owns each role in your live workflow** and catching regressions in personal skills.

| Suite | Purpose | Entrypoint & Artifacts |
|---|---|---|
| **Role probes** | Screen new models for `lead`, `builder`, `critic`, and `partner` against frozen incumbent baselines with counterbalanced third-family blind judges, wall-time/cost tracking, and optional no-skills controls. | [roles.md](roles.md) (top-level only; never pass to delegates) and frozen artifacts in `evals/baselines/` |
| **Frontend skill regressions** | Four diverse offline UI briefs (`notes`, `pier`, `loom`, `brine`) tested across 5 widths with real interaction/state checks (`check.cjs`) plus live GPU/audio probes (`skills/frontend-ui-engineering/scripts/`). | [frontend-ui-engineering/README.md](frontend-ui-engineering/README.md), [evals.json](frontend-ui-engineering/evals.json), [results.md](frontend-ui-engineering/results.md) |

## 2. WhichAI Benches (`which-ai` sibling repo)

Best for measuring **raw, unassisted visual and motion capability across the wider model field** (20+ models under strict zero-skill isolation).

| Suite | Purpose | Where it lives |
|---|---|---|
| **WhichAI UI Gallery & `/local/compare`** | Side-by-side 5-concept landing-page runs across 20+ models (stock no-skills baseline vs. community and personal design skills), with exact cost logs and SHA-256 provenance. | `which-ai` repo (`README.md`, `docs/benchmarks/<model>/`) |
| **WhichAI Motion Bench (`motion:run`)** | Three 15s 1080p60 deterministic WebGL/Canvas launch videos per model rendered via Framekit inside stripped, credentials-only sandboxes with zero skills, rules, or MCPs. | `which-ai` repo (`docs/benchmarks/motion/README.md`) |

## When to use which

- **Picking or swapping a role model (`models.json`):** Start with [roles.md](roles.md) against the frozen baselines in `evals/baselines/`.
- **Checking if a skill edit actually helped:** Run [frontend-ui-engineering/evals.json](frontend-ui-engineering/evals.json) (`check.cjs` + `ui_live_probe.cjs`) with a matched no-skills control.
- **Checking raw stock visual/motion ceiling vs. peers:** Check or run the stripped `which-ai` UI gallery and Motion bench.
