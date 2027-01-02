---
name: frontend-ui-engineering
description: "Design, build, tune, repair or review rendered UI: expressive sites, flagship apps, tactile instruments, WebGL2/physics demos, workbenches, extension popups/overlays, multi-concept previews and “build something cool” requests."
license: MIT
---

# Frontend UI Engineering

Strong models answer the same request with the same page. What lifts one above the rest is a picture made for this request, with the words fitted into it, and true, useful things underneath. Spend your effort there.

**Repair or addition inside an existing product, whatever it is made of:** keep its identity, load [engineering-craft.md](references/engineering-craft.md) and skip the steps. **New extension, popup, overlay, embedded widget, dashboard or workbench:** load that file too; the working surface is the picture. Skip step 2, take type and color from the surface or its host, and invent an animation only where it helps the task. **Instrument, simulation, WebGL or physics:** follow the steps and load [physical-craft.md](references/physical-craft.md). **Everything else new:** follow the steps.

## 1. Find the subject

Search real sources first: the actual place, object, drawing or data, in archives, museums, Wikimedia Commons, Flickr, Unsplash, agency libraries. Open candidates at full size. Use a picture only if its license allows this use and your edits; otherwise it is a reference to draw from. Record source, license and credit.

In `plate/notes.md` write two lines:

- the page you would build by reflex. Do not build it.
- one visible fact that belongs to this request and would be false for a competitor. That is your subject.

Then follow the material, not your preference. A real picture or drawing of the subject exists: start from it. None exists: draw it from references. When the request leaves the place open, choose a real one with real facts and say you are not it.

**A tool opens in the tool.** Its working part, filled with real entries, is on the first screen and is the subject. It still has to look like the front of something: name, picture and controls in one composition.

## 2. Make the plate

The plate is the opening picture **with no words on it**, made by a script or page you can rerun, composed separately at 1440x900 and 390x844.

- **Ground:** one continuous place, paper or light, running under the header to every edge.
- **Subject:** one, dominant, large enough to read its parts.
- **Light:** one source, one direction. It lands on the subject, the ground and something nearby. Where the subject touches the ground there is shadow or reflection.
- **Depth:** near, middle and far differ in scale, detail and contrast.
- **Quiet area:** shaped inside the picture, for the title.
- **One hand:** every layer shares grade, grain and edge softness, photographed or drawn.

A raw photo under text is not a plate; neither is an object on flat cream. If a good photo fights the words, move, mask or relight it. Do not swap it for a drawing.

Look at it whole, then crop 1:1 on the subject and where it meets the ground. Write down the three worst faults, fix them, and do it once more. Delete stock decoration: sparkles, birds, blobs, badges. No page code before this is done.

## 3. Set the words

Put the name, one plain line and the main action in the quiet area. Choose type for this name and material. Take ink and action color from the plate. If words need a box or heavy shadow to be read, change the plate.

Carry this one opening through. Do not ask a model which version is prettiest. Show several only when the user wants to choose.

## 4. Build the page

Continue the same ground, light and type. Give the visitor what they need to act: real dates, prices, limits, working choices. Each section shows something the opening could not, and a choice visibly changes the picture or the result.

**Invent one animation that belongs to this subject and put it in the visitor's hands.** Drag a slider and the straight glass heats, sags and bends into their word; pick a sound and that bird's breath draws its song. It shows how the thing works or is made, and it would make no sense on another site. Fades, parallax and hover lifts do not count. Check frames from the middle of the movement, not only its ends.

Each choice gets one control. Two pickers for the same setting read as undecided.

## 5. Rebuild the weakest part

Save captures of the draft in `draft/`. Cover the opening and the ending and look only at the middle. Finish this sentence in the notes: “Protect ___; the visitor still can't see ___ because ___.” The weak stretch is usually a run of heading-left, text-right bands.

Merge it, or rebuild it around a second picture at another scale: inside, close up, from above. Recompose the view; do not restyle it. Close on a picture or the action. Capture the same states in `revised/`. If before and after look the same, you have not done this step. A single-screen tool or instrument has no middle: rebuild its weakest interaction or state instead, and add no sections. If the opening got busier or blander than the plate, restore it.

## Always

No invented clients, reviews, live status or confirmations. The main action works, survives reload where it should, and can be undone. Pictures agree with the facts beside them. Readable contrast, keyboard and touch use, no sideways scroll, reduced motion respected.

## Check

```sh
node "<skill>/scripts/ui_live_probe.cjs" <index.html|http://localhost:PORT> <out_dir> --strict [--require-interactive] [--flow <flow.json>]
node "<skill>/scripts/ui_audio_probe.cjs" <index.html|http://localhost:PORT> <out_dir> --strict   # sound made with Web Audio
```

Add `--require-interactive` whenever the page has something to click or drag: without it a dead button passes. Add `--flow` when the main action is typing, takes several steps, must survive reload or can be undone (a JSON list such as `[{"action":"click","selector":"#pick"},{"action":"assertChanged"},{"action":"reload"},{"action":"assertText","selector":"#summary","contains":"Oak"}]`; every action is in `FLOW_STEPS` near the top of the script).

The audio probe cannot hear `<audio>` or `<video>` unless the page routes them through Web Audio: play recordings yourself and confirm that they advance, and that a before and an after really differ. Give the page its own tab icon, because a missing `/favicon.ico` counts as an error.

Fix every failure, then open the screenshots yourself. The probe finds breakage; it cannot see beauty.
