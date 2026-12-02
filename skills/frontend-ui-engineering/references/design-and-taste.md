# Design Direction, Taste, and Sourcing

Load for new visual identities, major redesigns, image-led planning, interactive taste labs, or sourcing external components and assets. Bounded bug fixes do not need this file.

## Imaginative Image-Led Direction

For new visual identities or major redesigns—especially when exploring atmospheric, illustrated, or print/instrument aesthetics beyond standard CSS layouts—proactively use ChatGPT / GPT Images via `AGENTS.md`'s signed-in browser route as your visual design partner:

1. **Brief the whole experience:** Specify audience, real domain copy/specimens, interactive states (open drawer, hover, empty/populated), target viewport, and scrolling intent. Treat lighting, translucency, and surface grain as perceptual hypotheses where legibility beats literal skeuomorphism.
2. **Inspect the actual generated image:** Never plan from the prompt text alone. Audit the rendered master for awkward framing, redundant labels, or contrast traps before locking hierarchy. Derive needed states/phone layouts from the master, then implement **one clean semantic codebase** (never ship flat raster buttons).
3. **State construction assumptions upfront:** Note defining silhouettes, proportions, material cues, and 1–2 concrete visual checkpoints before building, proving the defining centerpiece component in context first.

## Authored Typography and Anti-Cliché Color Systems

- **Deliberate webfont pairing & optical craft:** When loading Google Fonts is permitted, pair a domain-authentic display face (high-contrast editorial serif such as `Instrument Serif`, `Newsreader`, or `Fraunces`, or characterful geometric/grotesk display such as `Space Grotesk`, `Bricolage Grotesque`, or `Syne`) with a clean UI sans (`Plus Jakarta Sans`, `DM Sans`, `Inter`) and tabular mono (`IBM Plex Mono`, `JetBrains Mono`) behind graceful fallback stacks. Tune tight display tracking (`-0.025em` to `-0.04em`), tight display line-height (`0.98–1.10`), and deliberate italic/weight contrast so typography reads authored at a glance.
- **Subject-native 60/30/10 palette discipline:** Never default to midnight-navy + glowing cyan + neon amber. Craft an intentional chromatic neutral world (e.g., glacial mineral stone, gallery chalk & graphite, true volcanic charcoal obsidian, oxidized bronze-slate, or warm limestone ink—while honoring the standing ban on default cream/beige) structured by quiet tonal steps and hairline dividers, paired with ONE print-calibrated signature accent (vermilion, cobalt ultramarine, botanical moss, burnished ochre, or signal red) reserved strictly for active state, focus, and primary CTAs.
- **Tactile micro-craft without clutter:** Pair clean containers with expressive small-scale craft—semantic vector micro-icons (signal bars, keycaps, status markers), physical pressed/active states, and a crisp focal accent border—so quiet UIs still feel distinctly designed.

## Composition, Measure, and Copy Discipline

- **Structure follows relationship:** Comparison -> table/matrix; task + inspector -> split workspace; explanation -> editorial prose + margin notes; artifact/specimen -> centerpiece-led frame. Size card/column widths proportionally so text measure matches container geometry cleanly without leaving dead horizontal strips or tall empty sidebar gutters (make short sticky reference columns stick cleanly).
- **Direct manipulation first:** When a hero visual depicts an operable mechanism, let visitors scrub, drag, or toggle the object directly (mirrored identically by keyboard controls) rather than relegating interaction to a separate form. Keep touch/mobile instructions accurate if drag falls back to tap/keys on small viewports.
- **Shared geometry & zero occlusion:** Derive SVG/Canvas connectors from rendered node positions or a shared coordinate transform so resizing and reflow never detach lines. Check every chart/diagram annotation, axis label, and interactive overlay handle (such as split-wipe thumbs) against live data marks and card prose—anchor overlay handles along an uncluttered rail/edge rather than across body text, and keep chart callouts clear of bars and data points.
- **Keep prose crisp & honest:** Use few type roles with clear scale, weight, and spacing steps so eyebrows, metadata, controls, body prose, and headings separate at a glance. Never apply CSS `text-transform: uppercase` to case-sensitive scientific units or symbols (`ms`, `kHz`, `mV`, `µm`), trim filler walls of text, and never fabricate proof metrics, testimonials, or unprovided prices.

## Source Boundaries and Interactive Taste Labs

Classify references cleanly: *desired outcome* (match closely), *inspiration* (extract principles only), *code candidate* (audit source/license/deps/a11y/rollback), or *tool/service* (check account/billing bounds). Create/update a `DESIGN.md` (Google format) only when requested or establishing a reusable multi-page design system; recover undersized images via source pages/`srcset`/reverse search before upscaling.

When visual direction remains unresolved or tweaks miss the mark, follow `AGENTS.md`'s **Interactive Visual Controls** workflow (inline curves, sliders, toggles, split wipe, ascending numeric scale presets `1x, 1.5x, 2x`, reset, copyable params, and live browser comparisons over static thumbnails), keeping orthogonal axes (palette, corners, density, type, motion) independent.

### Standing WhichAI & Benchmark Anchors (Expressive Sites Only)

Consult these live examples strictly to calibrate finish and coherence on **expressive/custom landing pages**—never treat them as a mandatory house template for dashboards, forms, or embedded cards:
- **Expressive finish anchors:** [Sondara & Mindlatch (`frontend-design-lab`)](https://github.com/supplefrog/frontend-design-lab) and **Fable 5.1** ([2](https://www.whichai.dev/with-design-skill/fable-5.1/2), [3](https://www.whichai.dev/with-design-skill/fable-5.1/3), [4](https://www.whichai.dev/with-design-skill/fable-5.1/4), [5](https://www.whichai.dev/with-design-skill/fable-5.1/5)), where typography, diagramming, controls, and lower sections inhabit one unified world cleanly without widget bloat.
- **Selective qualities:** [Sonnet 3](https://www.whichai.dev/with-design-skill/sonnet-5.5/3) (zettelkasten cross-refs), [Sonnet 5](https://www.whichai.dev/with-design-skill/sonnet-5.5/5) (route reveal), [Opus 3](https://www.whichai.dev/with-design-skill/opus-5.5/3) (margin annotation contrast), [Mistral 3](https://www.whichai.dev/with-design-skill/mistral-large-4/3) & [5](https://www.whichai.dev/with-design-skill/mistral-large-4/5) (specimen desk), [Kimi K3](https://www.whichai.dev/with-design-skill/kimi-k3/1) (atmosphere—avoid label overlaps).
- **Avoid:** Both basic white-box SaaS templates ([Neon 1](https://www.whichai.dev/with-design-skill/gemini-4-neon/1), [3](https://www.whichai.dev/with-design-skill/gemini-4-neon/3)) and over-stuffed extra telemetry/box borders added only to fill space.

## Component Discovery and Vetted Suppliers

Inspect local primitives first (reusing them inside apps keeps controls uniform and accessible, without forcing stock shells onto custom landings). Search by *role + behavior + stack*, audit exact per-item license/deps, and **preview major new external UI parts in isolation before integrating** (unless waived).

| Resource | Best fit | License & integration caveat |
|---|---|---|
| [shadcn/ui](https://ui.shadcn.com/), [21st.dev](https://21st.dev/) | Accessible primitives & React/Tailwind blocks | MIT/per-item; strip demo styling & normalize tokens |
| [GodUI](https://godui.design/), [Aura](https://www.aura.build/components) | Motion primitives & vanilla HTML/JS or React parts | Verify per-component license/entitlement |
| [Fancy Components](https://www.fancycomponents.dev/) | [Text Highlighter](https://www.fancycomponents.dev/docs/components/text/text-highlighter), [underline](https://www.fancycomponents.dev/docs/components/text/underline-animation), [marquee](https://www.fancycomponents.dev/docs/components/blocks/simple-marquee) | Motion deps; inline highlighter != full textbox sweep |
| [Toggles.dev](https://toggles.dev/toggles/classic) | [Classic](https://toggles.dev/toggles/classic) & [Expand](https://toggles.dev/toggles/expand) shared-SVG morphs | MIT; verify rapid reversal cleanly |
| [Codrops LineHoverStyles](https://tympanus.net/Development/LineHoverStyles/) | Expressive SVG/CSS animated underlines | Code MIT; strip commercially licensed demo fonts |
| [Rough Notation](https://roughnotation.com/) | Hand-drawn marks/underlines/circles | MIT; re-measure after font load/resize |
| [Animate UI](https://animate-ui.com/), [Magic UI](https://magicui.design/) | Animated theme toggler & effects | **License trap:** [Animate UI](https://github.com/imskyleen/animate-ui/blob/main/LICENSE.md) adds Commons Clause (non-commercial restriction) |
| [Phosphor](https://phosphoricons.com/), [Dembrandt](https://github.com/dembrandt/dembrandt), [`@chenglou/pretext`](https://github.com/chenglou/pretext) | Icons; live token extraction; pre-render text wrapping | Consistent icon weight; reuse prepared Pretext layouts on resize |
