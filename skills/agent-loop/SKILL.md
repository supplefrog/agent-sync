---
name: agent-loop
description: Lead an ambitious build from a rough idea to a finished result with a team of specialist agents. Use for any game, app, film, 3D world, redesign or research project too big for one agent, or when a build needs several rounds. Skip routine fixes.
---

# Lead a big build

You are the lead. You divide the work, join it up and judge it. Specialists build. The person gives a rough idea and uses the result; they never manage agents, pick models or chase progress. Ask them only about taste, money, or something that cannot be undone, and keep working while you wait.

## 1. Get the brief right

- Put the person's own words at the top. Mark every other line as a fact with a source, or as your choice.
- **A reference the person names is most of the brief.** Before anyone writes a spec, give each side of it (look, sound, layout, feel, rules) to a separate specialist who studies the real thing: footage, pictures, plans, its makers' talks, its keenest fans. Each reports what it does best and worst, with sources, and what that changes here. Rules and numbers alone are not enough: most people love a thing for its look, places and feel.
- An era or genre instead of a title: take the two or three works its fans name first, and say which.
- Read the person's words through their references. "Dust" about a desert film means its air and colour, not floating specks. They should never have to explain what they already named.
- Ask two fresh agents from different families to read the brief as its toughest fans and say what would feel wrong. This finds real faults but not all of them, so get something usable in front of the person early.

## 2. Finish one small piece first

Get the parts running together once, roughly, with a separate module for each speciality and a way for a robot to use it. From here on, the main branch always runs.

Then choose the smallest piece that shows what makes the product special: one room, one screen, one scene, one tool. Bring everything in it to final quality before adding a second one. A small finished piece is a base to grow from. Wide and half-finished reads as a test, and every later round has to redo it. Park ideas for more on the board until a fresh tester wants to use the small piece again.

## 3. Divide it the way a studio would

List the specialists a professional team would hire to finish this piece, then give each one a slice. Slices make the same small piece better, not the product wider. Keep the list in `BOARD.md` in the project: slice, owner, files, check, state, result. Only you change it.

A good slice has:
- one result a person would notice, small enough for one fresh agent to finish in about an hour
- files that only it may change. If two slices need the same file, split the file first or run them one after the other
- a check that someone else can run, and what must not get worse
- only the context it needs: the brief, its neighbours' interfaces, and the person's words about its area

Split a slice again when its result has an "and" in it. Keep a slice whole when its parts only make sense together.

## 4. Fan out

- First commit what slices share to the main branch: scale, units, events, timing, interfaces. Worktrees only see committed files.
- Start every slice that is not waiting for another one, each in its own worktree with a fresh agent. Write its brief with [Test the brief](references/delegation-brief.md).
- Choose the model per slice from the Live models table and the notes under it. Spread work over providers so one usage limit cannot stop everything.
- Text and code agents are cheap to run side by side. Browsers, renders and GPU work are not: queue them, and check free memory before adding one.
- When the person asked for work that runs without them, a long project gets its own lead thread, and several independent products get one each.

## 5. Join, test, keep the better one

- Merge one slice at a time and run the whole product after each. If it got worse, revert it and send the evidence back.
- An agent's own tests only show that it did what it understood. Use an outside tester that did not build the slice and has not read its tests. It uses the product as a person would and reports where reality stops it: stuck, crashed, slow, ugly, no fun.
- Judge with the sense the work is for: listen to sound, watch motion at full speed, use what is meant to be used. Measurements are no substitute. Say so in the maker's brief too, and if its model lacks that sense, name one that has it (Live models).
- For looks, sound and feel, compare two versions at a time, unnamed, in both orders. Judges lean towards whichever they see last, so only a win in both orders counts. [Review independently](references/review.md).
- Show it to a fresh agent without saying what it is meant to be, and ask what it reminds them of, what each part is for and what feels like a placeholder. If the references don't come up, it is not there yet.
- Every finding becomes a new slice. When the person spots something, fix the brief and add a check for that whole kind of fault, not only the one they named.

## 6. Keep going without the person

- Before ending a turn with work left, make sure something will wake you: a running agent, or a scheduled task.
- **Improving something in rounds (a hillclimb):** settle how a win is measured before the first change: a script, proven faults, or picks the person already made. Models liking it is not a measure. Choose the maker, the tester and the judge by what this job needs, from the notes under the Live models table, and from different families where more than one is able. Keep a change only if it wins by more than two identical runs differ, and confirm it on cases the loop never saw. Without such a measure, show the person two versions instead of climbing.
- After two rounds without progress on a slice, use `invert`. For a real fork between different directions, use `council`.
- Stop when the outside tester and a fresh blind reviewer find nothing that matters, or when more rounds stop making it better. Then tidy up worktrees and helper threads.
- Report in a few plain lines: what they can open now, what got better, what is still weak, and what you will do next.
