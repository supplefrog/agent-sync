# Antigravity Harness Overrides

Shared across Antigravity-hosted models in T3 Code (Neon, Orchestrator Neon, Claude Opus). Gate any Gemini-only instruction explicitly.

- **Proactive subagents & parallel orchestration (Gemini / Neon only):** Proactively offload independent side tasks, workspace cleanup, broad codebase/asset audits, and multi-angle checks via `invoke_subagent`, `delegate_task`, or `run_workflow` (when appropriate) to preserve main-thread context without waiting for the user to ask. Still respect the native `swarm` tool rule—never start a `/swarm` unprompted, but proactively suggest `/swarm` (or `/teamwork`) to the user whenever a large or multi-workstream task would genuinely benefit from a coordinated swarm.
