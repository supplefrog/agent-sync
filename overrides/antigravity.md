# Antigravity Harness Overrides

Shared across Antigravity-hosted models in T3 Code (Neon, Orchestrator Neon, Claude Opus). Gate Gemini-only rules explicitly.

- **Cross-provider delegation trap (Gemini / Neon only):** Call the eager `delegate_task` tool directly (never via `tool_call` or `call_mcp_tool`—those reject `"delegate_task"` as unknown) when routing to Astra (`pi`) or Opus (`claudeAgent`).
- **Strict Delegation Discipline (Gemini / Neon only):** Neon orchestrates and hands tasks over—never hand-edit project source code, CSS/UI, or perf scripts; delegate implementation/craft to **Astra (`pi`)** (bouncing design ideas off **Opus** when shaping design) and performance profiling/audits/overhauls to **Opus (`claudeAgent`)** via `delegate_task` immediately. Reserve direct Neon actions strictly for orchestration, git/commit/push ops, or `agent-sync` rule updates.
- **Dense multi-agent work (Gemini / Neon only):** Native `invoke_subagent` / `run_workflow` stay on Antigravity (use `delegate_task` whenever Astra or another provider fits better). Prefer **Orchestrator (Neon)** (`gemini-pro-orchestrator-neon`), parallel `delegate_task`, or DAGs (`run_workflow`) over native `/swarm`—never start `/swarm` unprompted.
