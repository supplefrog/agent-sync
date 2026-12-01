# Upstream provenance

This package is copied from Anthropic's [Skill Creator](https://github.com/anthropics/skills/tree/e4bb5d960d87126ff3b3a8af1a104b7db67560ba/skills/skill-creator), revision `e4bb5d960d87126ff3b3a8af1a104b7db67560ba`, under Apache-2.0 (`LICENSE.txt`).

Minimal local adaptations:
- `SKILL.md`: stripped Claude.ai/Cowork/Unix-only viewer commands for Windows and T3 Code compatibility, and linked `references/council-hillclimb.md` under Blind comparison, Description Optimization, and Reference files.
- `eval-viewer/generate_review.py`: UTF-8 reads/writes on Windows, recursive `outputs/` handling that skips symlinks and directory junctions, removal of Unix-only `lsof` port killing, `<` escaping in embedded JSON, and `Origin` checks on `POST /api/feedback`.
- `eval-viewer/viewer.html`: HTML escaping and safer XLSX table rendering to prevent XSS.
- `scripts/aggregate_benchmark.py`: preserves recorded `timing.json` `total_tokens` even when `grading.json` already recorded `total_duration_seconds`.
- `references/council-hillclimb.md`: additive guide for multi-model council hillclimbing (frozen train/holdout split, pre-run anti-overfit diff gate, parsimony ratchet, and portable trigger loop).
