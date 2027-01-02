---
name: council
description: Trigger when the user says 'council', or when escalating a deadlock or high-stakes multi-family architecture fork (use one blind xhigh critic for routine reviews).
---

# Council

Fix known issues and run the relevant checks first, unless the premise itself may
be wrong. Then check the premise before patching code you may delete.

Bring in three delegates when the user invokes `council`, or for a genuine
deadlock or high-stakes architecture fork. Use one strong model from each of
three different families at `xhigh` effort; they may share a provider. If the
user names council members, use those. Otherwise use the Council roles in the
generated Live models table, each through its assigned provider.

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
steps. Do not wait idle: check each result against the code as it arrives,
without editing files while another delegate still reviews the same checkout. If
the user marks a delegate non-blocking, do not wait for it; treat a late result
as feedback. Fix proven blockers, then have only those fixes reviewed again.
Ignore nits, don't demand permanent tests for narrow fixes that were proven
another way, and if review changes start growing the work meaningfully, stop and
check with the user.

## Looks

No vote here either. On 49 pairs of web page openings the owner had already
judged, two models found the owner's pick 29 to 36 times over four runs each, the
third 21 to 26 times, a coin flip, and a three-model majority 31. Give both
versions, unlabeled and in both orders, to one judge of looks named below the
Live models table whose family built neither. The same pick twice settles an
everyday choice: that matched the owner on 33 of 46 pairs for one judge and 26 of
37 for the other, and asking both added almost nothing. If it flips, or no such
judge is left, show the owner both. The choices that matter are always the
owner's, and so are other kinds of visual work, where this is untested. Rendered
UI reviews follow `agent-loop`'s review page.

## Never the target of a loop

Do not ask for scores out of 10, and never repeat work until a council or any
model likes it. A skill here climbed to unanimous model scores and then lost the
owner's blind comparison. Improve in a loop only against something real: proven
faults, counts, timings, or picks the owner already made. Keep some cases aside
that the loop never sees and believe only those.
