---
name: skill-creator
description: Create, edit, or audit reusable skills for frontier models. Prefer executable tools and gates over prose; use unit tests plus blind review for deterministic skills, and council hillclimbing only for high-variance creative/subjective skills.
---

# Skill Creator (Frontier-First)

Build lean skills for radically capable frontier models. Never ship hand-holding prose tutorials that duplicate what frontier models already do natively.

## Rule 0: Tools & Gates Over Prose
Before writing a skill, check whether a deterministic script, linter rule, or 2-line `AGENTS.md` principle solves the problem better. A skill earns its permanent system-prompt description slot only when it packages **non-obvious domain invariants**, **reusable executable tools/sensors**, or **hard non-regression checks**.

## 1. Anatomy & Budgets
```
skills/<skill-name>/
├── SKILL.md            # Required: YAML frontmatter (name, description) + compact instructions
├── scripts/            # Optional: deterministic CLI tools, probes, validators, unit tests
├── references/         # Optional: deep domain docs loaded strictly on demand (must be linked)
└── agents/             # Optional: specialized blind judge/comparator rubrics
```
- Keep `name` kebab-case matching the folder name and `description` tight (<350 chars target; loaded on every turn) with concrete trigger conditions and clear non-trigger boundaries.
- Keep `SKILL.md` compact (<5 KB target, strictly under `tools/lint_agent_sync.py` budgets). Put rare detail in linked `references/` docs; never leave orphaned files, versioned dump docs (`*_v2.md`), or project/scratch path leaks.

## 2. Right-Sized Verification Ladder
Match verification to skill variance; do not run heavy multi-arm loops where deterministic checks suffice:
- **Deterministic / tool / workflow skills (default):**
  1. Validate structure and repo budgets via `python -B tools/lint_agent_sync.py --strict` (or [scripts/quick_validate.py](scripts/quick_validate.py) for standalone skills).
  2. Write fast unit and negative-control tests proving scripts and gates catch real failures.
  3. Dogfood the skill end-to-end on real inputs, then run a fresh-context `xhigh` blind review per `AGENTS.md` (use 3-family `council` only for genuine architectural tradeoffs), acting strictly on Blocking defects or step-function insights and ignoring nits.
- **High-variance creative / subjective skills (writing, art, aesthetics, judgment-heavy prompts):**
  - Use the frozen train/holdout multi-arm hillclimbing protocol in [references/council-hillclimb.md](references/council-hillclimb.md) with [agents/comparator.md](agents/comparator.md) as the blind A/B comparator rubric.

## 3. Anti-Overfit & Ablation Discipline
- Explain *why* a non-obvious invariant matters instead of stacking rigid `ALWAYS`/`NEVER` patches around a single failure case.
- Never hardcode example entities or one-model quirks into a shared skill.
- Keep skills model-agnostic: model preferences, slugs, and role splits live exclusively in `AGENTS.md` (enforced by `tools/lint_agent_sync.py`); inside skills, state only required capabilities or provider safety policies.
- When refining a skill, test deletions first: if removing a paragraph or rule preserves output quality, keep the deletion.
- Verify trigger accuracy portably via isolated fresh delegates (checking observed `SKILL.md` reads on positive and near-miss negative queries) only when triggering is genuinely ambiguous.
