# Antigravity Harness Overrides

Shared across Antigravity-hosted models in T3 Code (Neon, Orchestrator Neon, Claude Opus). Gate Gemini-only rules explicitly.

- **Cross-provider delegation trap (Gemini / Neon only):** Call the eager `delegate_task` tool directly (never via `tool_call` or `call_mcp_tool`—those reject `"delegate_task"` as unknown) when routing to Astra (`pi`) or Opus (`claudeAgent`).
- **Dense multi-agent work (Gemini / Neon only):** Native `invoke_subagent` / `run_workflow` stay on Antigravity (use `delegate_task` whenever Opus 5.6, Astra, or another provider fits better). Prefer **Orchestrator (Neon)** (`gemini-pro-orchestrator-neon`), parallel `delegate_task`, or DAGs (`run_workflow`) over native `/swarm`—never start `/swarm` unprompted.
