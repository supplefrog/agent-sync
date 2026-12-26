# Direct a shot, not a list of modifiers

Use this when a technically sound render still doesn't convince, or several plausible directions compete. A single still or a routine fix does not need every step.

## Give the builder a visual problem

State **the read** (what should register first, what changes, what should linger), the delivery view or beat, the approved elements and the visual question still open. Let the builder own art direction and implementation within those locks. Choose the least expensive evidence that could reverse the decision.

| If the problem is… | Try before another full build |
|---|---|
| Wrong world or style despite correct colors | Inspect an actual source frame at the delivery aspect. Compare near/mid/far area, skyline, silhouettes against light, shadow masses, clutter distribution and local construction. Try different staging, lens or time of day in a small `choice-sheet`. Don't histogram-match different compositions. |
| No image of an original design | If it would resolve a major fork, use a concept plate from the user's approved image workflow. On this setup use the `images` route in the signed-in side browser; ask if unavailable, don't silently substitute or upload private assets. Resolve impossible joins and unseen sides against real examples. Block in 3D, check another view. |
| The hero looks synthetic | Audition a licensed authored base in the actual camera, lighting, moving rig and an unforgiving alternate view. Check joins, load, scale, outline, and what reflects. Adapt the strongest source. If shape fails, more samples, denser remeshing or finer noise won't rescue it. |
| Geometry reads but the surface doesn't | Compare like surfaces in labeled native crops. Separate wear by material and use: worn edges, rubbed handles, sheltered dust, runoff. Inspect UV orientation across corners, thickness, dry/wet transitions, attachment points, repeated curves and contact shadows. Change the responsible layer, not the global grade. |
| Clean but dead light | Compare patches with similar albedo and orientation in sun and shade. Check fill color, shadow shape, light sources vs reflections and depth contrast. Distinguish encoded luma from linear ratios. Try `relight` on a compatible capture. Verify the choice with a fresh render. |
| Suspect optics or sampling | Test a small higher-sample border. Inspect high-contrast edges, near/far focus, highlight falloff, repeated noise and denoising in both texture and smooth areas. Check across frames. Don't bake one camera's grain, clipping or chromatic aberration into a universal rule. |
| Motion exists but the beat vanishes | [Scan and inspect](motion-and-contact.md). Compare the moving edge to its support. Is the action occluded, moving with the camera, too brief, or never happening? Test the camera against the same baked action first if framing is suspect. Check the shadow, not just the mesh. |

If an approved layout already works, branch from the authored master and change only the relevant collection, action, camera or material. If the premise is wrong and redesign is allowed, explore genuinely different solutions before polishing. Keep production locks in both cases.

## Ask an outside viewer to choose

```powershell
python "$BP" blind-pair base.png take.png --out review/still
python "$BP" blind-pair base.mp4 take.mp4 --out review/motion
```

- Supply two matched, flattened **sRGB PNGs** or two **5–600 frame constant-rate SDR MP4s** with square pixels, even dimensions, no rotation tags or burned-in clues. Match framing unless it's the variable; freeze assets, range, seed, samples, color, shutter and encode. The tool checks dimensions and clip cadence/count, not content alignment or budgets.
- Give one fresh reviewer **only** the files in `one/`, another **only** `two/`, with the same brief and references. They show opposite orders. Keep `key.json` and source paths out of the brief. This is presentation blinding, not a security boundary. Stills are losslessly repacked without metadata. Movies are silent re-encodes, A left/B right, plus ordered every-frame sheets (1-based clip numbers). Use originals for pixel checks, sound and final playback.
- Ask: **What happens or draws your eye first? A, B or tie for this brief? Where exactly does the illusion break? Which detail must survive?** Explicitly inspect 1:1 native crops (`hero_crops.png`) for **CG realism & faithfulness tells**: procedural "Swiss-cheese" / leopard-spot paint cutouts, hard-edged mercury mirror puddle blobs on muddy ground, razor-hard desert shadows under hazy/cloudy skies, cold-blue shadows fighting warm sunset light, pasted hard-edged white sun discs, and **unrequested/invented text, stencils, or labels absent from the reference**. Ask separately about reference fidelity, aesthetic preference and objective violations. Require a crop or time range and viewing mode. No invented playback. If the jury splits, inspect the disputed evidence; try a reversed repeat or ask the user about taste. Two votes in opposite orders do not isolate position bias.
- Verify measurements and alleged blockers independently. Send the builder a short list of high-impact, located problems, the desired visible outcome and a **preserve** list. Don't turn speculative diagnoses into mandatory techniques. Retest the same views plus one unseen angle or intervening beat. A technical improvement without a perceptual win isn't a reason to replace the approved take.

## Calibrate with the actual viewer

For unresolved taste, run `python scripts/blender_preferences.py pairs.json --out selects` outside the skill directory using the absolute script path. The input is a list of at least three `{"question":"Which opening suits the brief?","files":["wide.png","close.png"]}` items. Images are relative to the JSON. Use matched, flattened, opaque sRGB stills and neutral questions.

Give the viewer only the self-contained **review.html**. Use A/B or Space to flip at the same zoom, 1:1 for native pixels, scroll/pinch to zoom and drag to pan. Check small features with a true high-resolution render or a matched border render; magnifying a thumbnail cannot restore missing detail. For inspection without votes, add `--inspect`: one or more pairs or trios, fixed file order, optional `"labels":["Initial","Repair"]` and `"detail":{"label":"Seam","x":410,"y":735}` in image pixels from top left. Don't disclose which take changed in a blind exercise. Choices and notes stay in memory until the viewer exports or copies them. Map the returned selection codes through **key.json**. A pair is repeated in the opposite order: count it only once if consistent, leave it unresolved if split. Accept ties and neither. Ask which visible choice mattered; a winning image doesn't isolate the effects of every difference. Record preferences only in the agreed scope; never invent votes or silently write universal rules.

For workflow experiments, hold out unfamiliar briefs, include a planted control, freeze budgets, separate the repair critic from final judges and report ties and regressions. Track time to useful evidence, rendering, queueing and model/media costs separately. Never count tool calls or judge decimals as direct measures of quality.
