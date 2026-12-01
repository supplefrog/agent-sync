# agent-sync

Lean personal skill and agent instruction repository, wired directly into local harnesses via Windows NTFS junctions.

## Layout

- `AGENTS.md` — Shared behavioral rules (verification, Git-first workflow, workspace hygiene).
- `skills/<name>/SKILL.md` — Reusable workflow skills shared across hosts.
- `skills-codex/<name>/SKILL.md`, `skills-antigravity/<name>/SKILL.md` — Optional harness-exclusive skills (created only when needed).
- `overrides/<harness>.md` — Harness-specific operational guardrails (`antigravity.md`, `codex.md`).
- `tools/codex_workspace_mcp.py` — Codex-only gap adapter for Codex Cloud environment creation/publication, ChatGPT project creation, durable cloud threads, and private cloud-file export; runs on system Python 3.12 + `~/.local/share/codex-workspace-mcp/deps` with auto-resolved `codex.exe` (no repo `.venv`).
- `setup-links.ps1` — Idempotent Windows script that wires:
  - `~/.agents/skills` -> `skills/` (NTFS junction)
  - `~/.gemini/config/skills` -> `skills/` (NTFS junction; or per-skill junctions overlaying `skills-antigravity/` when non-empty) and `~/.t3/userdata/providers/antigravity/*/config/skills` -> `~/.gemini/config/skills`
  - `~/.codex/skills/<name>` -> `skills-codex/<name>` (per-skill NTFS junctions when `skills-codex/` is non-empty, leaving unmanaged Codex skills untouched)
  - `~/.gemini/config/AGENTS.md` and `~/.t3/userdata/providers/antigravity/*/config/AGENTS.md` <- composed from `AGENTS.md` + `overrides/antigravity.md`
  - `~/.codex/AGENTS.md` <- composed from `AGENTS.md` + `overrides/codex.md` by default (pass `-SkipCodex` to skip)

## Usage

Run once (or anytime you edit `AGENTS.md` / `overrides/*.md`, or a harness directory resets):

```powershell
.\setup-links.ps1
```

Edits under `skills/` take effect immediately via NTFS junctions; re-run `.\setup-links.ps1` after editing `AGENTS.md` or `overrides/*.md` to refresh the composed harness instruction files.

## History

Pre-reboot harness tooling and meta-skills are preserved at Git tag `archive/codex-era-2026`.
