---
name: council
description: Trigger when the user says 'council', or when escalating a deadlock or high-stakes multi-family architecture fork (use one blind xhigh critic for routine reviews).
---

# Council

Address outstanding PR comments, fix known issues, and run relevant checks
before an audit only when keeping the current architecture. If the premise
itself may be wrong or the user wants to explore a cleaner approach, run the
premise check first instead of patching code you may delete.

Bring in three delegates when the user invokes `council`, or when escalating a
genuine deadlock or high-stakes multi-family architecture fork (keep routine
reviews on a single fresh-context `xhigh` blind critic per `AGENTS.md`). Use one
strong model from each of three different model families at `xhigh` reasoning
effort. Two models may share a provider or gateway as long as they come from
different families. If the user's instructions name council members, use those.
Otherwise use the Council roles in the generated Live models table, each through
its assigned provider.

In T3 Code, use `orchestrator_capabilities` to resolve the models, then
`delegate_task` to start one delegate per model in parallel. Elsewhere, use
the harness's subagent tools. If you cannot reach three model families, or a
named member is unavailable, report it instead of substituting.

Give each delegate the request, relevant context, and the target runtime's real
tool capabilities (so delegates on different harnesses do not assume only their
own tools exist). For review or feedback, keep their work read-only and require
a **premise check before line-level review**:
- Verify the deliverable against actual target runtime and platform capabilities
  (not just the deliverable's assumed constraints). Ask whether the layer solves
  the real goal or wraps an obsolete workaround.
- If the architecture is fit for purpose, state that in one line and focus on
  blocking defects; never invent a rewrite for clean, right-sized code.
- If the premise is wrong or a major layer should be deleted or inverted, flag
  that as the top blocker ahead of line-level bugs, and pause incremental
  patching until the architecture fork is resolved.

Never vote. Keep every distinct finding, whoever raised it, and let a run decide:
- Reproduce it with the smallest safe script that would show it, with and without
  the change. Mark it unverified when no safe test exists; don't drop it. About half of the findings only one member raised turn out real.
- Then check the docs, request and tests: of 24 faults two models had both
  reproduced, 6 were documented, intended behaviour.
- Severity labels and confident wording are not evidence either way.

Measured on 16 real changes holding 30 proven faults, nits left out: one critic at
`xhigh` found 26, three families together 28, a majority vote only 17 to 19.
Everyone finds the worst ones; a vote loses the merely serious. So use the critic
alone for routine code review, and a council for changes that are costly to undo
or for choosing between directions, where the value is in the different ideas.

Summarize what was proven, the real disagreements, and the recommended next
steps. Do not wait idle: check each result against the code as
it arrives, without editing files while another delegate still reviews the same
checkout. If the user marks a delegate non-blocking, do not wait for it; treat a
late result as feedback and omit its score.

For a code review or `council N`, ask each delegate for a score out of 10. Tell
reviewers to flag low-value or redundant tests and not deduct points for missing
permanent tests on narrow fixes or UI polish when verification proof is
provided. Count each full pass as one round; a fresh review after fixes starts
a new round. Put the table in the PR description (before the model/harness
line, never as a comment), or in the final reply when there is no PR:

```markdown
## Council review

Rounds: 2

| Delegate | Round 1 | Round 2 |
| --- | --- | --- |
| Partner | 7/10 | 9/10 |
| Builder | 8/10 | 10/10 |
| Lead | 7/10 | 9/10 |
```

Write `no score` if a delegate omits one; never invent it. Fix agreed blocking
defects (or adopt genuine step-function inversions) and re-review until every
delegate hits `N/10` (or no blockers remain). Follow `AGENTS.md`'s nit-immunity
rule: ignore non-blocking nits, never add tests or helpers solely to chase a
higher score, and if review changes start growing the PR meaningfully, stop and
check with the user.
