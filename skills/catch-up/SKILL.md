---
name: catch-up
description: Use for T3 thread triage, even without "catch up". Resume cold work, find unfinished business, reconcile related threads or worktrees, or decide which threads still matter, overlap or are safe to settle. Skip simple status pings, unconditional settle commands and archiving.
---

# Catch up

**Status questions and shelf reviews are read-only.** Resume work only when requested. Never infer permission to settle the user's threads.

## Find the evidence

- Read the original goal and the full latest turns, including user corrections (`t3_thread_read`, `afterPosition: -1` for the start; raise the character limit if clipped). Check related work with `t3_thread_search` and `t3_thread_list`, including **settled** threads. Follow superseding work to its result.
- For a shelf review, page through unsettled top-level threads across projects plus recent settled ones (`allProjects: true`, `includeSubagents: false`, both values of `settled`). Skip pinned threads and this one unless requested. Say what you couldn't check.
- Verify against the actual outcome: inspect relevant worktrees, dirty files, commits and origin, or live PR, issue and CI state via `github-follow-up`. A plan, a clean tree or an assistant's sign-off is not proof that the goal was met.

## Answer the decision

Lead with what still deserves attention. Group related threads and say what each contributes. For engineering, give verified state, blocker and next action. For research, give the findings and choices themselves. For manual work, list the steps remaining.

- **Still open:** unfinished work, active helpers, conflicts, missing evidence or unclear ownership.
- **Waiting on the user:** decisions, possibly unread results or unconfirmed off-device steps. Silence and age prove nothing. You can't see unsent drafts or know what the user read.
- **Superseded or complete:** show positive proof for each recommendation. Give the original goal, verbatim thread link, what replaced or fulfilled it, where and when (dated successor link, commit on the remote, merged PR or verified local result), and anything left untouched. An answered question can still be waiting on the user.

## When asked to act

For shelf actions, wait for the user's choice of threads and action. Check again for new work. Preserve dirty edits and stop on ambiguity or failure.

- When resuming work, sync clean personal branches with origin. Use `github-follow-up` for all PR and issue actions. Maintain your own PRs automatically only when safe: respect `CONTRIBUTING.md` and reviews, stop on conceptual conflicts upstream. If needed, rebase in a clean worktree, check `git range-diff` and run focused tests before pushing with a lease against the original SHA. Close only your own clearly obsolete items, explaining why. Keep shared issues open for viable alternatives.
- For cleanup, stop only resources you started and can identify by recorded handle (verify PID and command line, never kill by port or name). Unwatch PRs you were watching.
- Settle verified threads via `t3_thread_organize` last: the ones the user chose, and ones you launched yourself once their result is shipped or reported. Report the evidence, actions, failures and what remains open. Archiving settled threads is separate: `archive-t3-codex-threads`.
