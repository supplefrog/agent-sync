---
name: catch-up
description: Trigger when the user says 'catch up', 'catch me up', 'catch up my threads', or 'catchup my threads' to re-enter a cold thread, drop and settle obsolete work, or triage the unsettled T3 thread shelf.
---

# Catch Up

Get back into flow on a cold thread in 15 seconds, clear out verified-obsolete work, or triage the unsettled T3 shelf.

A single-thread "catch up" authorizes:
- Syncing personal repos with `origin` (fetch, fast-forward/rebase clean branches, push unpushed clean commits).
- Auto-closing this thread's own clearly obsolete/superseded PRs or issues, and auto-rebasing own PR branches with `--force-with-lease` when clearly needed and safe.
- Stopping task-started resources by recorded handle, calling `unwatch_pull_request`, and settling on Drop (`t3_thread_organize`).

Never merge or close someone else's PR, touch uncommitted user edits, or kill processes by port/name/pattern. Delegate every GitHub inspection, comment, and PR/issue mutation to `github-follow-up`.

## Evidence & Anti-False-Closure Rules (Always Apply)

- **Cross-check settled threads first:** Always scan recent settled top-level threads (`t3_thread_list` with `settled: true`, `includeSubagents: false`, `limit: 50`) alongside unsettled ones (plus `git`/GitHub state) to catch work solved or superseded elsewhere.
- **Read both ends without truncation blindness:** Check both the opening user goal (`afterPosition: -1`) and the full final turn (`maxCharsPerItem: 2500+`), not just a clipped snippet of the last message.
- **Never treat assistant completion or age as closure:** Unsettled threads often act as an unread reading/decision queue or off-device action list (reading an audit/strategy, deleting a phone app, replying to an email). **DROP** requires positive proof: superseded by a settled thread/commit, merged/closed/already-covered upstream, or 100% executed and verified on-machine with no unread deliverable, open decision, or off-machine step remaining. Borderline = keep unsettled.

## Single-Thread Catch-Up (`catch up` / `catch me up`)

Check recent settled threads and the thread's opening goal + full tail, detect its mode, then choose **DROP** (positive proof only) vs **CONTINUE** (still needed, waiting on user, or borderline).

### Mode A — External OSS PR / Issue

1. **Verify live state** via `github-follow-up` against freshly fetched base and live GitHub: already merged/closed, fixed/obsoleted on default branch, already covered upstream with nothing to add, or superseded by an *actually viable* open PR (active reviews/CI, not merely existing)?
2. **DROP:** Close this thread's own open PR(s) and obsolete issues we opened with a concise, humanized one-line reason (leave shared issues open if another open PR will close them; skip coworker-style handoff pings unless sharing genuine technical evidence). Run **Clean Up**, call `unwatch_pull_request` if watching, and if every write succeeded, call `t3_thread_organize` (`settle`) last + brief receipt. On any failure, report the blocker and leave unsettled.
3. **CONTINUE:** Check base-branch changes for conceptual conflicts (changed APIs, invariants, moved/deleted paths); if the implementation no longer fits, stop before pushing and note the smallest credible rewrite in the ELI5. Otherwise, when a rebase is clearly needed and safe (respecting `CONTRIBUTING.md` and active reviews), rebase onto freshly fetched base (disposable worktree if dirty), verify with `git range-diff`, run focused checks, and push with `--force-with-lease` against the pre-rebase head SHA. Leave unsettled + **15-Second ELI5**.

### Mode B — Personal Repo / Local Project (No PR)

1. **Verify `origin`, local reality, and sibling threads:** `git fetch origin` (if `origin` exists), inspect commits since the thread paused, check `git status`, unpushed commits, orphan worktrees, newer repos/versions, recent settled threads, and the thread tail for unfinished delegates or blockers.
2. **DROP** (positive proof it shipped, was superseded, or is obsolete with no pending user step): auto-sync clean unpushed commits to `origin` (leave dirty edits untouched and note them), run **Clean Up**, call `t3_thread_organize` (`settle`) last + brief receipt.
3. **CONTINUE:** Auto-sync clean branches with `origin` (fetch, fast-forward/rebase, push clean unpushed commits; leave dirty edits untouched), leave unsettled + **15-Second ELI5**.

### Mode C — Scratch / Research / Ops (No Repo)

1. Cross-check recent settled threads, the thread's opening goal + full tail, and any local files/settings/processes it touched.
2. **DROP** (positive proof only: solved/superseded by a settled thread, or executed & verified on-machine with no unread report, decision, or off-device user step): run **Clean Up**, call `t3_thread_organize` (`settle`) last + brief receipt.
3. **CONTINUE:** Leave unsettled + **15-Second ELI5** (explicitly naming any unread deliverable or off-machine action waiting on the user).

### Clean Up & 15-Second ELI5

- **Clean Up:** Stop task-started processes/resources (dev servers, watchers, tunnels, preview processes, temp DBs/branches/worktrees) strictly by recorded handle (task ID, PID after checking command line, exact DB/branch/worktree name) — never by port, process name, or pattern. Leave shared data, unhandled items, and dirty user files untouched and note them.
- **15-Second ELI5 (Continue paths; no commit logs or diff play-by-play):**
  - **What this is:** one sentence on the goal/problem and why it still matters.
  - **Where it's at:** PR/issue link or repo/branch/`origin` state, what's built/delivered, and live CI/review/local state.
  - **What's left:** 1–3 bullets on actual blockers, unread deliverables, or off-machine actions waiting on you.
  - **Next step:** one concrete action or single decision, recommendation first.

## Shelf Triage (`catch up my threads` / `catchup my threads`)

1. Fetch **both** unsettled (`settled: false`) and recent settled (`settled: true`, `limit: 50`) top-level threads via `t3_thread_list` (`allProjects: true`, `includeSubagents: false`), excluding subagents, the current thread, and pinned threads (unless asked).
2. For each unsettled thread, check its opening goal (`afterPosition: -1, limit: 1`), full final turn (`maxCharsPerItem: 2500+`), linked PRs/repos, and matches against recent settled threads.
3. Present a compact report linking every thread verbatim by its `link`, split into **3 honest buckets**:
   - **Verified Drop / Superseded:** Positive proof only — cite the superseding settled thread, merged/closed/already-covered upstream item, or verified on-machine execution with zero pending user read/action.
   - **Waiting on You (Unread / Off-Device Action / Decision):** Assistant delivered an audit, strategy, recommendation, or off-machine step with no user reply/closure yet. State *what's waiting on you* in one line.
   - **Active / Blocked:** Running now, failed/interrupted, open PR with CI/review blockers, or unfinished local work.
4. Offer to bulk-settle **only** the Verified Drop list (never auto-pitch settling Waiting on You items). Mention `archive-t3-codex-threads` only if the user asks to archive settled threads.
