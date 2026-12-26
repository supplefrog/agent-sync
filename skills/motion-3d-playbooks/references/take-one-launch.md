# Take One launch pages

## Choose one carrying idea

Name one visual action in a sentence. The same object or system should develop from opening to climax as the visitor scrolls down and retrace that development smoothly as they scroll up.
Write down the inventory before implementing the sequence.

- **Objects** Record the persistent hero object, its moving parts, and what each part demonstrates.
- **Substrates** Specify the surfaces the objects touch or move across, including what holds the text.
- **Palette** Record actual color values and their roles for objects, substrates, text, and the call to action.
- **Type** Name the typefaces, their roles, and the sizes that need to hold up during a landing.

## Tie the facts to the objects

Build the information surface around a heading and two or three concrete, product-specific facts.
Bind it to the marketing surface by keeping the heading and facts in semantic HTML anchored to the object that demonstrates each fact (even when copy is also rendered visually on a mesh or object face).
Give each fact a visible referent, such as the specific part that opens or a measurement beside the feature being measured.
Keep the complete heading and facts visible at their reading pose, with stable contrast and enough room for mobile wrapping.

## Give each beat a landing

Map scroll position to ordered ranges for transitions and plateaus. Give each plateau a fixed pose, framing, and fully visible copy.
Quantize the settled compositions to those poses and interpolate between them. Check that a half-scroll lands on a balanced composition with whole, readable copy.
Use the same progress mapping in both directions so a mid-motion reversal picks up from the current pose.
Give the climax the longest scroll travel. Finish with a stable view of the primary conversion CTA.

## Review the pacing

Run the `frontend-ui-engineering` visual probe for `motion.mp4` and the scroll sheet listed in `telemetry.json`, then use FFmpeg for a focused pass on any weak transition. Use FFmpeg contact sheets to see how long the story spends on the reveal, hold, and handoff.

```sh
ffmpeg -i scroll.mp4 -vf "fps=1,scale=240:-2,tile=5x4" overview-%03d.png
ffmpeg -ss START -to END -i scroll.mp4 -vf "fps=4,scale=240:-2,tile=5x4" transition-%03d.png
```

Replace `START` and `END` with the source timestamps for the transition window.
Scrub down and up in the browser. Stop halfway, reverse inside transitions, and check the mobile wraps and the final CTA.
Test `prefers-reduced-motion: reduce` with the facts and CTA in readable, composed states in document order.
