# Model and Skill Benchmarks

Index of both benchmark suites used to evaluate models and skills. Keep this index in `evals/`, not in always-loaded rules or skill descriptions.

## 1. Personal Benches (this repo, `evals/`)

Best for deciding **which model owns each role in your live workflow** and catching regressions in personal skills.

| Suite | Purpose | Entrypoint & Artifacts |
|---|---|---|
| **New models** | A daily run tries each new model on reviews with proven faults, on design pairs the owner has judged, and on hearing and seeing a clip. Only the critic can switch by itself; the owner decides the other roles. | [evolve/README.md](../evolve/README.md) |
| **Frontend skill regressions** | Offline UI briefs with real interaction/state checks (`check.cjs`), short real-world briefs, and live probes (`skills/frontend-ui-engineering/scripts/`). A blind human ranking against no skill and an outside challenger decides major skill rewrites. | [frontend-ui-engineering/README.md](frontend-ui-engineering/README.md), [evals.json](frontend-ui-engineering/evals.json), [results.md](frontend-ui-engineering/results.md) |

## 2. WhichAI Benches ([which-ai](https://github.com/SunkenInTime/which-ai) on GitHub)

Best for measuring **raw, unassisted visual and motion capability across the wider model field** (20+ models under strict zero-skill isolation).

| Suite | Purpose | Where it lives |
|---|---|---|
| **WhichAI UI Gallery & `/local/compare`** | Side-by-side 5-concept landing-page runs across 20+ models (stock no-skills baseline vs. community and personal design skills), with exact cost logs and SHA-256 provenance. | `which-ai` repo (`README.md`, `docs/benchmarks/<model>/`) |
| **WhichAI Motion Bench (`motion:run`)** | Three 15s 1080p60 deterministic WebGL/Canvas launch videos per model rendered via Framekit inside stripped, credentials-only sandboxes with zero skills, rules, or MCPs. | `which-ai` repo (`docs/benchmarks/motion/README.md`) |

## When to use which

- **Picking or swapping a role model (`models.json`):** Follow [evolve/README.md](../evolve/README.md). It doesn't test planning or performance work, so for the lead or partner first compare both models on one real task of that role.
- **Checking if a skill edit actually helped:** Run [frontend-ui-engineering/evals.json](frontend-ui-engineering/evals.json) (`check.cjs` + `ui_live_probe.cjs`) with a matched no-skills control.
- **Checking raw stock visual/motion ceiling vs. peers:** Check or run the stripped `which-ai` UI gallery and Motion bench.
