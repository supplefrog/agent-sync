# Upstream Provenance

`agents/comparator.md` and `scripts/quick_validate.py` are adapted from Anthropic's [Skill Creator](https://github.com/anthropics/skills/tree/e4bb5d960d87126ff3b3a8af1a104b7db67560ba/skills/skill-creator) (`e4bb5d960d87126ff3b3a8af1a104b7db67560ba`) under Apache-2.0 (`LICENSE.txt`).

Local evolution:
- `SKILL.md`: replaced with a lean frontier-first guide anchored on tools/gates over prose and a right-sized verification ladder.
- `references/council-hillclimb.md`: multi-model council hillclimbing protocol for high-variance creative/subjective skills.
- `scripts/quick_validate.py`: hardened for UTF-8 and Windows CRLF line endings.
- Legacy POSIX `claude -p` / Cowork viewer scripts were pruned (recoverable via git history).
