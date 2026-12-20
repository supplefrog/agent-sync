# agent-sync

Lean personal skill and agent instruction repository, wired directly into local harnesses via Windows NTFS junctions.

## Layout

- `AGENTS.md` — Shared behavioral rules (verification, Git-first workflow, workspace hygiene).
- `skills/<name>/SKILL.md` — Reusable workflow skills shared across hosts.
- `skills-codex/<name>/SKILL.md`, `skills-antigravity/<name>/SKILL.md` — Optional harness-exclusive skills (created only when needed).
- `overrides/<harness>.md` — Harness-specific operational guardrails (`antigravity.md`, `codex.md`).
- `mcps.json` & `tools/sync_codex_mcps.py` — Shared MCP server manifest (`exa`, `parallel`, `learnharness`), synced into `~/.codex/config.toml` and `~/.pi/agent/mcp.json` (with `exposure: "codemode"`) by `setup-links.ps1` while preserving harness-only entries; mirror shared entries into T3 Code via `t3_mcp_server_update`.
- `harness-defaults.json` & `tools/sync_harness_defaults.py` — Single source of truth for portable lean defaults across Claude (`~/.claude/settings.json`), Pi (`~/.pi/agent/settings.json`), Codex (`~/.codex/config.toml` lean flags), and sanitized T3 Code prefs (opt-in snapshot/restore via `-ExportT3` / `-RestoreT3`, never touching secrets or `mcpServers`).
- `tools/codex_workspace_mcp.py` — Codex-only gap adapter for Codex Cloud environment creation/publication, ChatGPT project creation, durable cloud threads, and private cloud-file export; runs on system Python 3.12 + `~/.local/share/codex-workspace-mcp/deps` with auto-resolved `codex.exe` (no repo `.venv`).
- `tools/lint_agent_sync.py` — Pure-stdlib anti-bloat & hygiene linter (enforces `AGENTS.md`/`SKILL.md` and total always-loaded system-prompt budgets, non-blocking skill-sprawl warnings, zero orphaned/versioned playbook dumps, zero project/scratch leaks, ledger sync, and Python syntax; auto-run by `setup-links.ps1` and installed as `.git/hooks/pre-commit`).
- `setup-links.ps1` — Idempotent Windows script that wires:
  - `~/.agents/skills` -> `skills/` (NTFS junction)
  - `~/.gemini/config/skills` -> `skills/` (NTFS junction; or per-skill junctions overlaying `skills-antigravity/` when non-empty) and `~/.t3/userdata/providers/antigravity/*/config/skills` -> `~/.gemini/config/skills`
  - `~/.codex/skills/<name>` -> `skills-codex/<name>` (per-skill NTFS junctions when `skills-codex/` is non-empty, leaving unmanaged Codex skills untouched)
  - `~/.gemini/config/AGENTS.md` and `~/.t3/userdata/providers/antigravity/*/config/AGENTS.md` <- composed from `AGENTS.md` + `overrides/antigravity.md`
  - `~/.pi/agent/AGENTS.md` -> `AGENTS.md` (hardlink), `~/.pi/agent/settings.json` <- `harness-defaults.json`, and `~/.pi/agent/mcp.json` <- `mcps.json` (`exposure: "codemode"`); Pi discovers `~/.agents/skills/` natively
  - `~/.claude/CLAUDE.md` -> `AGENTS.md` (hardlink), `~/.claude/skills/<name>` -> `skills/<name>` (per-skill NTFS junctions leaving unmanaged Claude entries intact), and `~/.claude/settings.json` <- `harness-defaults.json`
  - `~/.codex/AGENTS.md` <- composed from `AGENTS.md` + `overrides/codex.md`, `~/.codex/config.toml` <- shared MCPs from `mcps.json` + lean flags from `harness-defaults.json` (pass `-SkipCodex` to skip)
  - Optional T3 Code portable prefs backup/restore (`-ExportT3` / `-RestoreT3` -> `harness-defaults.json`)

## Usage

Run once (or anytime you edit `AGENTS.md`, `overrides/*.md`, or `mcps.json`, or a harness directory resets):

```powershell
.\setup-links.ps1
```

Edits under `skills/` take effect immediately via NTFS junctions; re-run `.\setup-links.ps1` after editing `AGENTS.md`, `overrides/*.md`, or `mcps.json` to refresh composed instructions and Codex MCP entries (and apply `mcps.json` shared servers in T3 Code via `t3_mcp_server_update`).

## History

Pre-reboot harness tooling and meta-skills are preserved at Git tag `archive/codex-era-2026`.
