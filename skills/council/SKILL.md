---
name: council
description: Trigger when the user says 'council', or when escalating a deadlock or high-stakes multi-family architecture fork (use one blind xhigh critic for routine reviews).
---

# Council

Before an audit, address outstanding PR comments, fix known issues, and run
relevant checks. Give council the updated implementation; do not defer known
fixes until reviews return. If the user wants to discard the implementation
and explore new ideas, skip fixes to code being replaced.

Bring in three delegates—when the user invokes `council`, or when escalating a
genuine deadlock or high-stakes multi-family architecture fork (keep routine
reviews on a single fresh-context `xhigh` blind critic—prefer fresh Astra or
Neon per `AGENTS.md`, reserving Opus for 3-family councils, blind A/B juries,
and high-stakes adversarial QA). Use one strong model from each of three
different model families at `xhigh` reasoning effort. Two models may share a
provider or gateway as long as they come from different families. If the user's
instructions name council members, use those. Otherwise follow `AGENTS.md`'s
harness routing for the default flagship panel:
- **GPT-6.3 Astra:** `providerInstanceId: "pi"`, `model: "openai-codex/gpt-6.3-astra"`, `options: { thinking: "xhigh" }` (not `codex` unless user-requested)
- **Claude Opus:** `providerInstanceId: "claudeAgent"`, `model: "claude-opus-5-5"`, `options: { effort: "xhigh" }` (over `antigravity`'s Claude slot when available)
- **Gemini Neon:** `providerInstanceId: "antigravity"`, `model: "gemini-4-neon"`, `options: { thought_level: "xhigh" }`

In T3 Code, use `orchestrator_capabilities` to resolve the models, then
`delegate_task` to start one delegate per model in parallel. Elsewhere, use
the harness's subagent tools. If you cannot reach three model families, or a
named member is unavailable, report it instead of substituting.

Give each delegate the request and relevant context. For review or feedback,
keep their work read-only. Collect their responses and summarize the useful
findings, disagreements, and recommended next steps.

Do not wait idle. When a result arrives, check its findings against the code
at once and decide what to fix while the other delegates run. Do not edit
files while a delegate still reviews the same checkout. If the user's
instructions mark a delegate as non-blocking, do not wait for it; treat a
late result as feedback and do not record its score.

For a code review, ask each delegate for a score out of 10.
Count each full review pass as one round.
A fresh review after fixes starts a new round.

If the work ends in a pull request, put the results in the PR description.
Put this section before the model and harness line at the end:

```markdown
## Council review

Rounds: 2

| Delegate | Round 1 | Round 2 |
| --- | --- | --- |
| Claude Opus | 7/10 | 9/10 |
| GPT-6.3 Astra | 8/10 | 10/10 |
| Gemini Neon | 7/10 | 9/10 |
```

If a delegate gives no score, write `no score`. Do not invent one.
If the PR is open, edit the description. Do not post a comment for this.
If there is no PR, put the same results in the final reply only.

Fix agreed blocking defects (or adopt genuine step-function insights) and
request a fresh review until no blocking defects remain. Follow `AGENTS.md`'s
nit-immunity rule strictly: whenever a council runs for review or a second
opinion, ignore non-blocking nits—nits never trigger another round, widen
scope, or drag the thread into micro-polish death loops.
