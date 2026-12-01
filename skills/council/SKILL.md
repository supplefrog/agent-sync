---
name: council
description: "Use when the user asks for a 'council' or a multi-model review across different model families. Do not trigger for ordinary single-model work."
---

<!-- Adapted from t3dotgg/tstack skills/council (MIT). -->

# Council

Before an audit, address outstanding PR comments, fix known issues, and run relevant checks. Give council the updated implementation; do not defer known fixes until reviews return. If the user wants to discard the implementation and explore new ideas, skip fixes to code being replaced.

## Panel selection

Bring in 2–3 genuinely strong models from distinct **model families** (e.g., Anthropic Claude, OpenAI GPT/Sol, Google Gemini) at high reasoning effort. Distinguish model families from harness provider IDs—for example, Antigravity can host both Gemini and Claude alongside Codex.

- If the user names council members, use those. Otherwise pick the models strongest for the specific artifact and domain (pass Codex `serviceTier: "priority"` fast mode when applicable).
- Never pad the panel with a weaker or noisy model just to reach three. If a requested model or family is unavailable, report it instead of silently substituting.
- In T3 Code, use `orchestrator_capabilities` to resolve the models, then `delegate_task` in parallel. Elsewhere, use the harness's subagent tools.

## Review brief

Give each delegate the request, relevant context, and a concrete review focus matched to the artifact type (bugs/correctness/architecture for code; hierarchy/usability for UI; clarity/voice/truthfulness for writing; real failure modes for plans). Instruct delegates to prioritize **material, actionable issues** over stylistic trivia or hypothetical padding.

- Keep review delegates read-only and independent: never share one delegate's output with another within the same round.
- When comparing versions or options, use blind labels (`A`/`B`).
- Ask for concrete, evidence-backed findings **before** any optional `/10` score.

## Triaging findings and scores

Treat scores strictly as a rough calibration signal, **never** as a gate or optimization target—different models penalize different trivia depending on what they review.

- Do not wait idle. As each result arrives, check its claims against the actual code or artifact while others run, without editing files while delegates still review the same checkout. If the user marked a delegate non-blocking, do not wait for it; treat a late result as feedback without recording its score.
- Separate **material fixes** from **nitpicks, taste, and noise**. Explicitly **reject** unhelpful or pedantic advice rather than applying it to raise a score.
- Surface **per-model signal** in your summary—useful findings, real disagreements, dropped noise, and which delegate produced which—so the user can manually judge which models earn their seat for that review type.

## Reporting and scope control

Count each full review pass as one round. Only run another round after substantive fixes if real blockers remain or the user asks—do **not** loop chasing unanimous `9/10` scores, and actively fight scope creep.

If the work ends in a pull request, put this summary in the PR description before the final model and harness line (edit the open PR description rather than posting a comment). If there is no PR, put it in the final reply only:

```markdown
## Council review

Rounds: 1

| Delegate | Round 1 |
| --- | --- |
| Claude Opus | 8/10 |
| GPT Sol | 8/10 |
```

If a delegate gives no score, write `no score` rather than inventing one. Add columns (`Round 2`, ...) when multiple rounds run.
