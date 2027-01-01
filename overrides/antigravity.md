# Antigravity Harness Overrides

For lead and lead_dense only:

- Invoke `delegate_task` directly, not through `tool_call` or `call_mcp_tool`. Native `invoke_subagent` and `run_workflow` stay on this provider. Prefer parallel delegation or DAGs; never start `/swarm` unprompted.
- Handle small bounded edits directly; delegate substantive code and craft to builder (falling back to partner or builder_codex if builder declines or stalls), performance to partner, and blind `xhigh` reviews to a cross-family critic.
- In delegate briefs and craft reviews: quote user objections verbatim. Label diagnosis `Hypothesis:`. Cut unsourced constants and taste lists; keep concrete runtime, layout and visual proof even for clean-slate requests. After rejection repair the check first: reject the failed artifact and accept a valid alternative.
