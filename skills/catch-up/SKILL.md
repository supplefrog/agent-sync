---
name: catch-up
description: Trigger when the user says 'catch up', 'catch me up', 'catch up my threads', or 'catchup my threads' to re-enter a cold thread, connect & reconcile related threads/worktrees, settle verified-done work with a provenance receipt, or map the unsettled T3 shelf.
---

# Catch Up

Re-enter cold work, connect dots across related threads/worktrees without making the user bridge them manually, and only settle work with auditable proof.

A single-thread "catch up" authorizes:
- Searching related unsettled and settled threads (`t3_thread_search`, `t3_thread_list`), inspecting their worktrees/uncommitted edits, and absorbing/reconciling relevant work into the active thread.
- Syncing personal repos with `origin` (fetch, fast-forward/rebase clean branches, push unpushed clean commits).
- Auto-closing this thread's own clearly obsolete/superseded PRs or issues, and auto-rebasing own PR branches with `--force-with-lease` when clearly needed and safe.
- Stopping task-started resources by recorded handle, calling `unwatch_pull_request`, and settling THIS thread (or a related thread whose work was verifiably absorbed/landed) via `t3_thread_organize`.

Never merge or close someone else's PR, touch uncommitted user edits without verifying where they belong, or kill processes by port/name/pattern. Delegate every GitHub inspection, comment, and PR/issue mutation to `github-follow-up`.

## Trust, Blind Spots & Anti-False-Closure

- **Cross-thread context first:** Before deciding anything, scan recent **settled** (`settled: true`, `limit: 50`) and **unsettled** top-level threads plus `t3_thread_search` for related topics/repos/PRs, and read **both** opening goals (`afterPosition: -1`) and full final turns (`maxCharsPerItem: 2500+`).
- **Respect hard blind spots:** T3 tools **cannot see unsent composer drafts** in threads, whether the user has read a deliverable, or off-device actions (phone/manual steps). Never treat assistant completion or thread age as closure.
- **No trust-me 1-liners:** Every Drop/settle recommendation — and every settled thread — must include a verifiable **Receipt** (*where, what, when, how*): original goal, exact repo/branch/worktree/commit SHA/`origin` state or PR/issue link, verbatim `link` + date of any superseding/absorbed thread, what was settled or left untouched, and any blind spots (e.g., invisible UI drafts).

## Single-Thread Catch-Up (`catch up` / `catch me up`)

1. **Connect the dots:** Search related unsettled + settled threads (`t3_thread_search` / `t3_thread_list`), check their worktrees, uncommitted files, local branches, `origin`, and live GitHub PRs/issues. If a related thread's remaining work belongs here, reconcile/absorb it (or flag conflicts), sync clean personal repo commits to `origin`, and settle the absorbed thread only after verifying its work is safely landed (include it in the Receipt).
2. **Choose DROP vs CONTINUE:**
   - **DROP (positive proof only):** Superseded by a settled thread/commit, merged/closed/already-covered upstream, or 100% executed & verified on-machine with no unread deliverable, open decision, or off-device step.
     - *External OSS PR/issue:* Close own open PR(s)/obsolete issues via `github-follow-up` with a concise humanized reason (leave shared issues open for another viable open PR; skip coworker-style handoff pings unless sharing real technical evidence). Call `unwatch_pull_request` if watching.
     - *Personal repo:* Auto-sync clean unpushed commits to `origin`; leave dirty user edits untouched and note them.
     - Run **Clean Up**, call `t3_thread_organize` (`settle`) last if all writes succeeded, and post the **Receipt**. On any failure, report the blocker and leave unsettled.
   - **CONTINUE (still needed, waiting on user, or borderline):**
     - *External OSS PR:* Check base-branch changes for conceptual conflicts; if the approach no longer fits, stop before pushing and note the smallest credible rewrite. Otherwise, when a rebase is clearly needed and safe (respecting `CONTRIBUTING.md` and active reviews), rebase in a clean/disposable worktree, verify with `git range-diff`, run focused checks, and push with `--force-with-lease` against the pre-rebase head SHA.
     - *Personal repo:* Auto-sync clean branches with `origin` (fetch, fast-forward/rebase, push clean commits; leave dirty edits untouched).
     - Leave unsettled and give an **Adaptive Re-Entry Brief** (below).

## Clean Up & Adaptive Re-Entry Brief

- **Clean Up:** Stop task-started processes/resources (dev servers, watchers, tunnels, preview processes, temp DBs/branches/worktrees) strictly by recorded handle (task ID, PID after checking command line, exact DB/branch/worktree name). Leave shared data, unhandled items, and dirty user edits untouched and note them.
- **Pick the brief format that fits the thread (never force a 1-sentence ELI5 onto everything):**
  - *Engineering / PR / Pipeline:* **Goal**, **Verified State** (exact repo/branch/worktree/`origin`/PR/CI + connected sibling threads), **Blockers**, and **Next Step** (recommendation first).
  - *Unread Audit / Strategy / Research:* Skip meta-summary; surface the **key takeaways, concrete options, and open decisions** directly so the user can decide without re-reading the thread.
  - *Pending Off-Device / User Action:* List the **exact remaining manual checklist** and what's already done on-machine.

## Shelf Radar (`catch up my threads` / `catchup my threads`)

Use this as a **dot-connecting radar**, not an aggressive auto-dropper:
1. Fetch unsettled (`settled: false`) and recent settled (`settled: true`, `limit: 50`) top-level threads (`allProjects: true`, `includeSubagents: false`), skipping subagents, this thread, and pinned threads (unless asked). Read opening goals + full final turns for unsettled threads.
2. Report verbatim `link`s grouped into:
   - **Clusters / Overlap to Consolidate:** Related threads that can be bridged or absorbed into one thread (name which threads connect and why).
   - **Verified Superseded / Drop Candidates:** Positive proof only, with a compact **where / what / when / how** receipt for each — plus a reminder that **unsent UI drafts are invisible**, so never settle unconfirmed threads.
   - **Active / Blocked** vs **Waiting on You** (unread takeaways, open decisions, or off-device checklists — stating concretely what's pending, never pitching them as Done).
3. Wait for the user to pick which threads to settle or consolidate. Mention `archive-t3-codex-threads` only if asked to archive settled threads.
