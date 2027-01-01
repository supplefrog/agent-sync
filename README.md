# agent-sync

Shared instructions, skills and Windows harness defaults. Edit the repo sources, not generated files.

## Apply

Run from the repo root with Python 3.11+ and Node available:

```powershell
.\setup-links.ps1
```

Strict lint runs before destination writes. Setup refreshes the Git pre-commit check, links skills and atomically replaces each generated file. Re-run after editing rules, overrides, models, defaults, hook registration or MCPs. Existing shared skill junctions reflect edits immediately. Use `-SkipCodex` to leave Codex alone. For isolated testing use a disposable checkout and an explicit temporary `-HomeDir`.

## Rules and routing

- `AGENTS.md` holds shared behavior and adaptive effort. Choose effort for the job, not a fixed delegation default: low for obvious chores, medium for bounded tested edits, high for interacting parts or retained craft, xhigh for reviews and high-risk decisions. Persistent is for long, verifiable Codex work, never signoff.
- `models.json` owns role routes, council, new threads, standalone Pi and Codex defaults, and known model IDs. Change matching entries together for a fleet upgrade; changing the builder role alone must not silently retarget standalone tools. Keep model names out of rules, examples and portable defaults.
- `tools/model_routes.py` renders the Live models table and Known line. Setup composes them with the shared rules and applicable `overrides/<harness>.md` into `~/.pi/agent/AGENTS.md`, `~/.claude/CLAUDE.md`, `~/.codex/AGENTS.md`, `~/.gemini/config/AGENTS.md` and existing T3 Antigravity provider config directories. Old hardlinks are replaced without writing through them.
- [Benchmarks](evals/README.md) index both personal evals and the `which-ai` sibling suites. [Role probes](evals/roles.md) run only after the current task in top-level threads, using already observed models. Revert adoption separately from its discovery claim, then run setup again.

## Settings and skills

- `harness-defaults.json` and `tools/sync_harness_defaults.py` manage portable Pi and Claude settings and lean flags in existing Codex TOML. Each run replaces only T3's new-thread and title selections, including options. Project pins are reported, not overwritten. Hidden models, custom models, MCPs and unrelated UI preferences remain local. `-ExportT3` and `-RestoreT3` additionally snapshot or merge portable preferences; neither owns model selections or visibility.
- `skills/<name>/SKILL.md` is shared via `~/.agents/skills`, Claude per-skill junctions and Antigravity links. Use `skills-codex/` or `skills-antigravity/` only for exclusive skills. Unmanaged Claude and Codex entries remain untouched.
- `mcps.json` feeds Pi codemode and Codex through the sync scripts. Mirror shared entries to T3 with `t3_mcp_server_update`. `tools/codex_workspace_mcp.py` handles Codex-only workspace and cloud operations.

## Native video in Pi

After setup, start a fresh Pi session or use `/reload`. Ask: “Use native video on this MP4 and tell me when the sound changes.” Pi can discover `video_view` via `tool_search`. Call it directly, not through codemode. No default tool declaration, MCP server, npm install or local decoder is required. The declaration remains on that branch once discovered.

This uses the existing ChatGPT Codex login and OpenAI's hosted Video Understanding service. It requires a supported audio-capable model. **Approval uploads the entire local MP4 or WebM (up to 512 MiB) to OpenAI**, even for a short window. The upload stays on the account. Pi holds a file-sized snapshot in memory while uploading so concurrent edits cannot change the outgoing stream. In a UI, confirm the canonical path. A person starting headless Pi can authorize a specific absolute path with `--video-upload <path>` for that process. Never relaunch Pi to bypass a denial.

The model chooses windows, cadence and modalities. Supply start/end seconds to batch a passage, including late audio. For a fast transition use `fps: "source"` on a short window. This requests the reported source rate (up to 60 fps); it does not prove consecutive decoded frames or frame-exact boundaries. For a single page use `auto_page: false` or omit the end time.

Check each receipt for timestamps, gaps, missing audio and any continuation. Specify a frame rate to assess sampling gaps; without it, the tool cannot verify the expected spacing. If a large page won't fit, lower the requested short-side `resolution` or inspect a shorter interval using the same alias. Batches stop at resource limits, not a project page quota. Reuse `source_ref` with identical parameters and `next_cursor` as `cursor` when needed. Older attachments can retire from memory, leaving only text receipts. Save notes as you go; see [course windows](skills/learn-from-video/references/course-windows.md). Pi history can retain paths, references, metadata and answers. Don't switch private sessions to other providers. Service availability and limits can change; failures do not trigger local sampling or paid API calls.

If a window fails after upload, use the `source_ref` from the error, not the file path. Errors identify the stage and window and classify recognized service failures without copying raw responses. Stop on denial or policy errors. There is no automatic reupload. A failed read is not evidence about the video.

On Windows, new uploads can survive a restart. Resume the same saved Pi session and branch under the same Windows user and Codex login. The extension saves the hosted reference in a Windows-protected (DPAPI) custom entry outside model context, not the media or sign-in token. Only the local alias is shown. References can expire at OpenAI. Other platforms, unsaved sessions or failed protection keep references in memory only. References from before this change cannot be restored.

Adapted only the video path from [pi-openai-codex-compat](https://github.com/2h2d-co/pi-openai-codex-compat/tree/6f9f28098bd7200706e7c01cd9361099d281f88e) ([MIT](tools/pi/video/LICENSE)).

## Destructive command guard

`tools/hooks/destructive_guard.js` checks shell commands for protected-root deletion and destructive disk operations. It is an accident guard, not a sandbox: it does not execute or fully interpret shell code. Parser/runtime faults fail open.

Setup registers Pi's `tool_call` extension (including nested bash and powershell calls), merges Claude's shell PreToolUse hook and updates Codex's Bash hook in `config.toml`. For Antigravity, setup replaces only the named `destructive-guard` entry (`PreToolUse` on `run_command`) in `~/.gemini/config/hooks.json` and each existing `~/.t3/userdata/providers/antigravity/*/config/` directory's `hooks.json`. Verify the local Node path in the sync tool. Review and trust changed hooks in the host; setup never manufactures trust hashes. Restart hosts after registration.

## Verify

```powershell
python -B tools/lint_agent_sync.py --strict
python -B -m unittest discover -s tests
node --test tests/test_destructive_guard.js tests/test_pi_video*.js
```

Lint caps the largest composed prompt plus skill descriptions at 16,000 bytes and the four meta-skills plus `evals/roles.md` at 30,000 tracked bytes excluding license and notice files. Reader tests require the optional packages and browser listed in `tests/test_learn_from_video_reader.py`. Earlier tooling is preserved at Git tag `archive/codex-era-2026`.
