---
name: skill-creator
description: Create, edit or audit reusable skills. Choose direct checks or a two-prompt trial for changes that affect judgment.
---

# Skill creator

First try a small script, test or existing rule. A new skill earns always-loaded context only for a recurring task with non-obvious constraints, reusable tools or checks.

Use `skills/<kebab-name>/SKILL.md` with matching YAML `name` and a short trigger-focused `description`. Link rare detail under `references/`; keep executable helpers in `scripts/`. Describe capabilities, not model names. Prefer deleting an ineffective instruction to adding an exception. Explain the invariant, not the last project's particulars.

## Just Ship It vs 2-Prompt Trial

- **Just Ship It:** Mechanical, factual or deterministic change? Run strict repo lint and relevant tests, including a known failure for a new check. Exercise changed tools on real input. Follow the normal review rules.
- **2-Prompt Trial:** Does the change depend on taste or judgment? Pick one representative request and one unseen transfer case before editing. Run old and new in fresh contexts with equal inputs and budgets. Use [blind A/B review](../agent-loop/references/review.md). Keep the change only for a clear improvement without regression; prefer the smaller version on ties. For trigger changes use a positive and near-miss request and check actual skill reads.
