# Editorial Pacing, Copy, and Photography for Public Sites

Load for Route 1: editorial, commerce, venues, portfolios, and software marketing. These are tests to run on the rendered page, not a section template.

## 1. Ground the Offer & Study Real Peers First

Before layout, answer four questions privately in one sentence each:

- **Offer:** what exactly can someone get, visit, read, or use here?
- **Reader:** who is deciding, and what are they unsure about?
- **Proof:** which concrete thing settles that doubt (a real object, process, place, number, or sample)?
- **Next action:** what can they do on this page, and how will they know it worked?

Take answers from the brief first. Fill gaps with reversible creative choices, never with invented facts. If a missing price, date, address, or policy matters to the decision, write honest copy that works without it and name the gap in your handoff. Keep assumptions, strategy notes, and talk about the design out of visitor copy.

**Anchor in real references, then compose freshly:** when network access allows, inspect one or two real flagship sites in this domain (for practical conventions: venue transit/pricing, product specs/shipping, audio limits) and one outside field for pacing or ending structure. Note what makes their elements belong together, then close them and design originally for this brief.

## 2. Copy & Cohesive Opening Grammar

- **Hide the logo:** cover the brand name on the opening screen. At least one visible detail should now be false for a competitor. "Crafted with care" fails; the actual material, route, dish, or limit passes.
- **Cover the paragraph:** hide the body text. Headings, labels, and controls should still say what each part is and what each click does.
- **Direct, unforced headlines:** write one clear headline in ordinary language. Avoid reflex paired-fragment slogans ("Cut X. Keep Y.") and decorative colored or italic accent words pasted onto a generic title; use italic or color contrast only when it genuinely belongs to the typographic system.
- **One visual world from header to footer:** make background art, surface ground, type voice, placement, and controls belong to the same subject. Never mash an unrelated scenic illustration behind a software card, or paste a dark moody banner over a generic white grid with no shared ground, tone, or motif carrying through the page.
- **Follow the action:** use the same verb from the first button to the confirmation. "Save draft" ends in "Draft saved", never "Sent" or "Booked". If nothing leaves the browser, say so beside the button and offer a real export, copy, or contact route.
- **Terms beside the choice:** put dates, prices, units, sizes, and limits next to the control they affect, not in a footnote or a later section.
- **Read it aloud:** use plain everyday sentences with specific nouns. Use zero em dashes. Skip eyebrow labels, decorative section numbers, stacked slogans, and FAQs nobody asked for. Cut any sentence that only praises the offer.

## 3. Pace the Whole Visit (Earn Real Below-the-Fold Depth)

Full public sites, venues, shops, and product landing pages should not stop at a single-screen hero or bare widget (unless explicitly scoped to a single screen). Without padding to an arbitrary section count, earn real multi-act proof below the fold so `inside` has genuine substance:

- Give each stretch a distinct job the opening could not finish: a real side-by-side comparison (e.g. vessel sizes at one scale, before/after boundaries), a material or mechanism close-up, honest practical details (transit, doors-open times, shipping totals, care, or acoustic/tool limits), and a carried closing view.
- Name what each stretch adds in a few words. If two answers match, merge them.
- Avoid repeating the same composition. A run of text-beside-photo splits or card trios reads as one section copied. Change what the eye does as well as which side the picture is on.
- Give the middle the strongest proof. View it alone: if it could sit on any site in the category, it needs better material, not more decoration.
- Let quiet passages stay short. Empty height is not pacing.

**Design an ending worth keeping.** The bottom screen should be useful to someone who sees nothing else. Carry the visitor's active choice and its terms, the location or credits that matter, and one clear next step or export. Never pad the close with a dead legal row under a giant faded brand name. If the visitor made no choice, show a sensible default and how to change it.

## 4. Photography, Crops, and Color from Real Work

- **Use the real thing.** Real subjects need real, supplied, or properly licensed and credited photos. Generate raster plates only when authorized, through the routed image tool in `AGENTS.md`, and never present one as documentary evidence of a real product, person, or place. Never drop a crude cartoon SVG into a photo-shaped hole: if no suitable image exists, compose with type, real data, or a purposeful diagram.
- **Crop around the subject.** Decide what must stay visible, then set `object-position` for each image. On phones, recompose the frame as a portrait crop or supply another source. Put text over naturally quiet areas; if it needs a heavy scrim or covers the subject, move the text.
- **Keep the set related.** Match light direction, white balance, contrast, and grain across images. One shared grade beats a different filter on each. Leave product colors truthful when color affects the purchase.
- **Ground the palette in the work.** When no brand palette is fixed, sample the real images:

  ```powershell
  node "<skill>/scripts/palette_sample.cjs" <img1> [img2 ...] [--json] [--playwright-dir <dir>]
  ```

  It resolves Playwright only from trusted installs, `PLAYWRIGHT_NODE_MODULES`, or `--playwright-dir`. It proposes `paper` (the dominant quiet surface), `ink` (text color checked at 4.5:1 or better), and `accent` (a salient color). Treat these as candidates: give accent one clear job, and recheck contrast for every pairing you actually use, including text on accent. A supplied brand palette always wins.

Before the blind critique, run `ui_live_probe.cjs` with `--surface full`, view `inside` (when present; check `skippedSheets` on single-screen pages and fall back to `scroll_sheet`/`sheet`), then `ending`, then `entry` at desktop and phone sizes, and repeat the copy tests on what actually rendered.
