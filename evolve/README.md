# Evolve

Two scheduled runs keep this setup tuned on the owner's PC. Work in the live checkout, never in a worktree T3 may have started you in: that copy goes stale. Private notes, test cases and results stay in `%LOCALAPPDATA%\agent-sync\evolve`; a running test unpacks its case in the temp folder. Never copy anything from there, or from the owner's threads, into a repo.

**Only one thing ships without a yes:** the critic's line in `models.json`, when the bench says so. Everything else is a proposal, because no test here can show that new wording helps.

## Before either run

1. `git pull --ff-only`, then `git status -sb`. Go on only if the first line is exactly `## main...origin/main` and every edit below it is in `skills/`, `evals/` or `tests/`. Anything else is somebody's unfinished work: stop for today, because a half-finished model list would send private text to the wrong model. Mention it once it has lasted three days.
2. `.\setup-links.ps1`, so every tool runs what is on `main`.

## Every morning: new models

1. `python -B -m evolve.evolve new`. Nothing new or gone, as on most days: settle the thread and stop. A provider it could not check: say so in one line.
2. **Gone:** tell the owner which role lost its model and name the closest one still offered.
3. **New**, one at a time. Aliases, dated copies and small budget models: only step 5. The same model on several providers: test it through Claude or Pi, otherwise skip the test.
4. `python -B -m evolve.bench <provider> <model>` in the background, up to an hour. Keep the thread waiting for it. Stopped by a usage limit: end here, and tomorrow's run continues where it stopped. No known price: tell the owner and go on. If it prints `SWITCH`:
   - Look at `git status` once more. Someone started working there meanwhile: tell the owner the result instead.
   - Otherwise change the critic's `provider` and `model`, put the printed note under `seen`, and touch nothing else. Commit only `models.json`, with the repo's usual identity. If the commit check refuses, for example because the builder has the same family, undo the edit and tell the owner. Push, then run `.\setup-links.ps1`.
5. `python -B -m evolve.evolve done <provider> <model>` for every provider that listed it.
6. **Show the owner.** Give the new model and today's builder the same small brief at the same effort, each in a fresh delegate in its own folder: one screen or object at final quality, after a real reference. Play or show both results in the thread as A and B and ask which is better. Only after the answer say which was which, with one line on the bench result and what you saw it do with pictures and sound, or "not tested". Ask which roles should move, and change exactly those like any other change.

## Every Sunday: the complaint that keeps coming back

1. `python -B -m evolve.evolve complaints`. Incomplete after a second try: stop for this week.
2. Group them by meaning. Take the one raised in the most unrelated threads, at least three, without a proposal from the past month in `proposals\` in the private folder. None: settle the thread and stop.
3. Read three of those threads and find what caused it. Removing a bad instruction or setting beats adding one.
4. Save the exact change in `proposals\<date>.md` with the threads behind it. If a tool or default is at fault, include the check that fails today. Delete proposals older than two months.
5. Tell the owner in two plain lines what keeps going wrong and what you would change, and ask for a yes. On a yes, do it in this thread like any other change, with tests and review.

End with at most a few plain lines. No news: settle silently.

## Undo

Revert the commit, push, run `.\setup-links.ps1`. Pause or delete the two tasks in T3 Code's scheduled tasks.

## How the bench works

Sixteen real code changes hold 30 faults, each proven by running it. A model reviews all of them twice. It takes over when both passes miss at most half as many faults as the critic's best for up to double the price, or both miss no more for half the price, without drowning them in false alarms.

| Reviewer at `xhigh` | Faults found of 30 | API price of a pass |
|---|---|---|
| GPT-6.3 Astra | 26 and 26 | $13 |
| Gemini 4 Neon | 16 | unknown |
| Claude Opus 5.6 | 12 and 14 | $14 |

Most changes come from one Python project, so this ranks reviewers, not models in general. Once the critic misses fewer than three, add harder cases from bugs fixed since.

## Tried and dropped

- Scoring whether new wording helps a model foresee the owner's corrections. Random noise was larger than the effect of any real edit, and it accepted 57% of changes that did nothing.
- Letting the loop publish fixes it wrote after reading private threads. Two reviews in a row found ways for private details to get out.
- A script that commits, pushes and installs the switch. Three reviews in a row broke it. Every agent here already does these steps, so this one does too.
- Small repairs as a test. Every model fixed all twelve bugs.
