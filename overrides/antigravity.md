# Antigravity Harness Overrides

Shared across Antigravity-hosted models in T3 Code (Neon, Orchestrator Neon, Claude Opus). Gate Gemini-only rules explicitly.

- **Antigravity-native parallelism (Gemini / Neon only):** Complement `AGENTS.md`'s universal `delegate_task` auto-delegation with native `invoke_subagent` (for same-provider helper/research tasks) or `run_workflow` (for multi-stage fan-out) to keep main-thread context lean. Never start a native `/swarm` unprompted, but proactively suggest `/swarm` (or `/teamwork`) when a large multi-workstream task genuinely warrants a coordinated swarm.
