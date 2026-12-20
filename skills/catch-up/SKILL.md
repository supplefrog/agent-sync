---
name: catch-up
description: Trigger when the user says 'catch up', 'catch me up', 'catch up my threads', or 'catchup my threads' to re-enter a cold thread, drop and settle obsolete work, or triage the unsettled T3 thread shelf.
---

# Catch Up

Get back into flow on a cold thread in 15 seconds, clear out finished/obsolete work, or triage the unsettled T3 shelf.

A single-thread "catch up" authorizes:
- Syncing personal repos with `origin` (fetch, fast-forward/rebase clean branches, push unpushed clean commits).
- Auto-closing this thread's own clearly obsolete/superseded PRs or issues, and auto-rebasing own PR branches with `--force-with-lease` when clearly needed and safe.
- Stopping task-started resources by recorded handle, calling `unwatch_pull_request`, and settling on Drop (`t3_thread_organize`).

Never merge or close someone else's PR, touch uncommitted user edits, or kill processes by port/name/pattern. Delegate every GitHub inspection, comment, and PR/issue mutation to `github-follow-up`.

## Single-Thread Catch-Up (`catch up` / `catch me up`)

Detect the thread's mode, then choose **DROP** (only when evidence is clear) vs **CONTINUE** (still needed or borderline).

### Mode A — External OSS PR / Issue

1. **Verify live state** via `github-follow-up` against freshly fetched base and live GitHub:
   - Already merged/closed, or problem fixed/obsoleted on the default branch?
   - Another open PR *actually viable* (active reviews/CI, not merely existing) and further along?
2. **DROP:**
   - Close this thread's own open PR(s) and obsolete issues we opened with a concise, humanized one-line reason. Leave shared bug/feature issues open if another open PR will close them. Skip coworker-style handoff pings on external OSS PRs unless there is real technical evidence to share.
   - Run **Clean Up**, call `unwatch_pull_request` if watching, and if every write succeeded, call `t3_thread_organize` (`settle`) last + brief receipt. On any failure, report the blocker and leave unsettled.
3. **CONTINUE:**
   - Check base-branch changes since divergence for conceptual conflicts (changed APIs, invariants, moved/deleted paths). If the implementation no longer fits, stop before pushing and note the smallest credible rewrite in the ELI5.
   - Otherwise, when a rebase is clearly needed (conflicts, stale base, or requested) and safe (respecting `CONTRIBUTING.md` and active line-by-line reviews), rebase onto the freshly fetched base (disposable worktree if dirty), verify intent with `git range-diff`, run focused checks, and push with `--force-with-lease` against the pre-rebase head SHA.
   - Leave unsettled and post the **15-Second ELI5**.

### Mode B — Personal Repo / Local Project (No PR)

1. **Verify `origin` and local reality:** `git fetch origin` (if `origin` exists), inspect commits landed on `main`/active branch since the thread paused, check `git status`, unpushed commits, orphan worktrees, newer superseding repos/versions, and the thread tail for unfinished delegates, blind-critic blockers, or stray background tasks.
2. **DROP** (already shipped, superseded, or no longer needed):
   - Auto-sync clean unpushed commits to `origin` (fast-forward/rebase if clean and push); leave dirty user edits untouched and note them.
   - Run **Clean Up**, call `t3_thread_organize` (`settle`) last, and post a brief receipt.
3. **CONTINUE:**
   - Auto-sync clean branches with `origin` (fetch, fast-forward/rebase, push clean unpushed commits; leave dirty edits untouched).
   - Leave unsettled and post the **15-Second ELI5**.

### Mode C — Scratch / Research / Ops (No Repo)

1. Check the tail of the thread and any local files, settings, or processes it touched.
2. **DROP** (answered, fixed, or stale): run **Clean Up**, call `t3_thread_organize` (`settle`) last, and post a brief receipt.
3. **CONTINUE:** leave unsettled and post the **15-Second ELI5**.

### Clean Up (All Modes)

Stop task-started processes and resources (dev servers, watchers, tunnels, preview processes, temp DBs/branches/worktrees) strictly by recorded handle (task ID, PID after checking its command line, exact DB/branch/worktree name) — never by port, process name, or pattern. Leave shared data, unhandled items, and dirty user worktree files untouched and note them.

### 15-Second ELI5 (All Continue Paths)

Scannable in 15 seconds (no commit logs or diff play-by-play):
- **What this is:** one sentence on the problem/goal and why it still matters.
- **Where it's at:** PR/issue link or repo/branch/`origin` sync state, what's built, rebase/rework status, and live CI/review/local state.
- **What's left:** 1–3 bullets on actual blockers or remaining work.
- **Next step:** one concrete action or single decision, recommendation first.

## Shelf Triage (`catch up my threads` / `catchup my threads`)

1. List unsettled top-level threads via `t3_thread_list` (`allProjects: true`, `settled: false`), excluding subagents, the current thread, and pinned threads (unless asked).
2. Classify using status, age, linked PRs, and—only where ambiguous—light tail checks via `t3_thread_read`.
3. Present a compact report linking every thread verbatim by its `link`:
   - **Safe to Drop & Settle:** finished one-offs, merged/closed PRs, superseded threads.
   - **Still Active / Needs Catch-Up:** open PRs, failed/waiting runs, unresolved blockers (one-line status each).
4. Ask once before bulk-settling the Drop list (unless the user already asked to settle done threads). Mention `archive-t3-codex-threads` only if the user wants settled threads archived.
