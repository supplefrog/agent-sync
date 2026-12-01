# Design Direction, Taste, and Sourcing

Load for new visual identities, major redesigns, image-led reference planning, interactive taste tuning, or discovering components and assets. Routine code fixes inside an existing UI do not need this file.

## Image-Led Direction and Reconstruction

For a new identity or major redesign, pursue wide visual range across typography, controls, surfaces, imagery, and pacing rather than repeating one font pairing or page silhouette. Use the `AGENTS.md` image-generation route (ChatGPT / GPT Images) as a whole-page design partner:

1. **Brief before pixels:** Specify the visitor's task, authentic domain copy/specimens, consequential states (hover, open disclosure, populated vs. empty), target viewport, and whether scrolling is intended. Treat light, shadow, texture, and material depth as perceptual hypotheses—readability always wins over literal skeuomorphism.
2. **Inspect the actual image first:** Never extrapolate from the prompt alone. Inspect the generated master critically for invented chrome, weak spacing, or legibility flaws before locking structure. Generate derivative phone/state views from the chosen master when needed, then build **one cohesive semantic codebase** (never ship fixed raster mockups as controls).
3. **Show assumptions and prove the centerpiece:** Before reconstructing a visual reference, state compact construction assumptions (defining silhouettes, proportions, material/light cues, estimated dimensions) plus 1–2 concrete inspection checkpoints (e.g., *wheel vs. pill*, *moving bolt travels with bracket*). Build the defining component in context first and verify geometry at viewing sizes.

## Composition, Diagrams, and Copy Honesty

- **Choose structure from content:** Comparison -> table/matrix; task + support -> split workspace; argument -> editorial column + margin notes; specimen/artifact -> image-led layout; workflow -> live interactive walkthrough. Avoid defaulting every section to rounded boxes with top pills.
- **Direct manipulation first:** When an illustration or diagram shows an operable object, let visitors interact with the depicted object directly (matching keyboard activation) rather than hiding control behind a remote form.
- **Shared diagram geometry:** Anchor SVG/Canvas connectors directly to rendered DOM/coordinate positions so font loads, resizing, and scrolling never detach lines from nodes.
- **Type discipline:** Pick the fewest type roles needed (~45–75 ch for Latin prose), tune leading per face and line length, test real wrapping strings instead of `overflow: hidden` clips, and keep factual claims honest (never invent testimonials, prices, or telemetry proof).
- **Five critique checks before finishing:** (1) Primary task clear at a glance? (2) Scale/contrast reflect true hierarchy? (3) Unmistakably tailored to this product's specimens rather than brand-swappable? (4) Visuals explain instead of repeating captions? (5) What single structural weakness remains?

## Source Boundaries and Asset Recovery

Classify supplied references before acting: *desired outcome* (match closely), *inspiration* (transfer principles, never pixels/branding), *code candidate* (audit license, deps, a11y, rollback), or *tool/service* (check billing/account boundaries). Only author or expand a `DESIGN.md` (following Google's `DESIGN.md` format: normative tokens + rationale) when requested or establishing a reusable multi-page design system. When an image asset is undersized or blurry, check supplied originals, `srcset`, or reverse search (within a bounded ~3-query search) before upscaling, and label upscaled derivatives honestly.

## Interactive Visual Labs and Benchmarking

For unresolved look/feel decisions or after repeated visual tweaks miss the mark, follow `AGENTS.md`'s **Interactive Visual Controls** workflow (inline/dev-view lab with RGB/tone/hue curves, sliders, toggles, before/after split wipe, magnification, reset, and copyable CSS/render parameters):
- **Separate axes cleanly:** Keep palette, border geometry, density, typography, and motion independently adjustable—liking tighter corners never implies wanting less color or sparse layout.
- **Frontend lab basics:** Populate every preview with identical real content, order numeric view-scale presets ascending (`1x, 1.5x, 2x`), offer clear feedback paths (*choose / more like this / mix axes / go wider*), and inspect live interactive sites in a browser rather than judging motion from static screenshots.

### Standing WhichAI Taste Anchors

Inspect these live references when calibrating visual ambition on expressive surfaces—borrow coherent structural relationships, not literal skins or broken mock links:
- **Fable 5.1 polish floor:** [Fable 2](https://www.whichai.dev/with-design-skill/fable-5.1/2), [3](https://www.whichai.dev/with-design-skill/fable-5.1/3), [4](https://www.whichai.dev/with-design-skill/fable-5.1/4), [5](https://www.whichai.dev/with-design-skill/fable-5.1/5) — typography, diagramming, controls, and lower-page sections all inhabit the same conceptual world (e.g., tractor-feed spooler, marginalia index, blueprint geometry).
- **Editorial & atmospheric anchors:** [Sonnet 3](https://www.whichai.dev/with-design-skill/sonnet-5.5/3) (zettelkasten index & cross-refs), [Sonnet 5](https://www.whichai.dev/with-design-skill/sonnet-5.5/5) (cartographic route reveal), [Opus 3](https://www.whichai.dev/with-design-skill/opus-5.5/3) (handwritten highlight separating note from prose), [Mistral 3](https://www.whichai.dev/with-design-skill/mistral-large-4/3) & [5](https://www.whichai.dev/with-design-skill/mistral-large-4/5) (taped specimen desk), [Kimi K3](https://www.whichai.dev/with-design-skill/kimi-k3/1) (strong observatory/archive vibe; watch label overlaps and plain lower bands).
- **Anti-basic counter-anchor:** [Gemini 4 Neon 1](https://www.whichai.dev/with-design-skill/gemini-4-neon/1) & [3](https://www.whichai.dev/with-design-skill/gemini-4-neon/3) show how clean spacing and zero slop still read as ordinary template SaaS when lower bands and structural framing stay generic.

## Component Discovery and Vetted Suppliers

Check installed UI primitives first. For missing interactions, search by *role + behavior + stack* (e.g., *accessible disclosure morph React*, *text sweep highlight MIT*). Audit license, CSS collisions, bundle weight, keyboard semantics, and reduced-motion behavior—then **present candidate external components in a scoped isolated preview before integrating into product code** (unless explicitly waived).

| Resource | Best fit | License & integration caveat |
|---|---|---|
| [shadcn/ui](https://ui.shadcn.com/), [21st.dev](https://21st.dev/) | Accessible primitives & searchable React/Tailwind blocks | MIT/per-item; inspected code becomes yours—strip demo styling & fix tokens |
| [GodUI](https://godui.design/), [Aura](https://www.aura.build/components) | Motion primitives & vanilla HTML/JS or React parts | Check per-component license/entitlement before copying |
| [Fancy Components](https://www.fancycomponents.dev/) | [Text Highlighter](https://www.fancycomponents.dev/docs/components/text/text-highlighter), [underline animation](https://www.fancycomponents.dev/docs/components/text/underline-animation), [simple marquee](https://www.fancycomponents.dev/docs/components/blocks/simple-marquee) | Adds Motion deps; inline highlighter is not a full textbox sweep |
| [Toggles.dev](https://toggles.dev/toggles/classic) | [Classic](https://toggles.dev/toggles/classic) & [Expand](https://toggles.dev/toggles/expand) shared-SVG theme morphs | MIT; verify rapid reversal & separate whole-page transition if desired |
| [Codrops LineHoverStyles](https://tympanus.net/Development/LineHoverStyles/) | Expressive SVG/CSS animated underlines | Code is MIT; demo fonts carry separate commercial licenses—strip demo font CSS |
| [Rough Notation](https://roughnotation.com/) | Hand-drawn emphasis marks/circles/underlines | MIT; re-measure on font load/resize; note hide is instant by default |
| [Animate UI](https://animate-ui.com/), [Magic UI](https://magicui.design/) | Animated theme toggler & motion components | **License trap:** [Animate UI](https://github.com/imskyleen/animate-ui/blob/main/LICENSE.md) adds Commons Clause (non-commercial restriction on original components) |
| [Phosphor Icons](https://phosphoricons.com/), [Dembrandt](https://github.com/dembrandt/dembrandt) | Consistent icon family; live computed-CSS token inspection | Never mix icon weights/families casually; Dembrandt reads CSS values, not semantics |
| [Pretext (`@chenglou/pretext`)](https://github.com/chenglou/pretext) | Pre-render text dimensions, virtualized feeds, shape-aware wrapping | Prepare once & reuse across resize; match CSS font/tracking; native CSS wins for normal text |
