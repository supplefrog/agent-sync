---
name: frontend-ui-engineering
description: Use for frontend design, implementation, and rendered UI review, including image-led new visual identities, major redesigns, interactive tuning previews, and bounded UI repairs. Match engineering depth to the surface rather than forcing a single house style. For test-only edits, load only when a UI behavior, accessibility, or visual question needs its guidance.
license: MIT
---

<!-- Upstream: Addy Osmani frontend-ui-engineering baseline (MIT); adapted for personal taste and frontier models. -->

# Frontend UI Engineering

Combine visual judgment with rock-solid frontend engineering: a distinctive composition with broken focus, contrast, or state continuity is unfinished, and compliant components with flat hierarchy or dead empty gutters are unfinished too. Preserve working conventions in established products rather than imposing a single house style.

## Surface Priorities and Scope

Match restraint, density, and visual expression to the surface's job rather than industry clichés:

| Visitor's job | Priority | Common wrong turn |
|---|---|---|
| **Task UI & embedded tools** (workbenches, forms, host cards) | Clear hierarchy, full operational density (search, key metrics, sub-paths), tactile character, cognitive order | Wireframe box overload—or "minimalism by amputation" that strips search/metrics or scrubs controls into sterile gray |
| **Reading & documentation** (readers, handbooks, guides) | Balanced measure aligned to container width, wayfinding, continuous transitions | Constraining narrow prose inside a much wider card; abrupt reveal jumps |
| **Expressive landings & campaigns** (new identities, launches) | Subject-native palette, authored display typography, one memorable centerpiece with real artifacts | Polite white SaaS shells—or generic AI neon-on-navy templates mismatched to the subject and bare system fonts |
| **Portfolios & galleries** | Work/specimens lead cleanly | Decorative interface chrome competing with the artifacts |

**Incumbent identity boundary:** For bounded repairs inside an existing product, keep its typography, palette tokens, spacing rhythm, and layout intact—missing `DESIGN.md` never authorizes an unsolicited redesign or creating a new design-system document.

## Spatial Intelligence, Cohesion, and Anti-Slop

Before choosing elements, decide what the visitor must understand, feel, or do, then let space and grouping show what matters:

- **Surface hierarchy WITH character (never sterility):** Separate **reading** (bare/editorial surface), **doing** (one tactile workspace surface with crisp semantic micro-icons, physical active elevation, and one deliberate focal anchor such as an accent edge rule), and **reference** (flat hairline dividers) instead of uniform 1px gray wireframes or washed-out flat gray controls. Reserve signature accent color for meaningful focus, selection, and verdicts.
- **Dense-yet-clean operational clarity (ban minimalism by amputation):** On workbenches and inspectors, never delete essential controls (live search input, aggregate summary KPIs, secondary technical identifiers/paths, live filter counts) just to look minimal. Unify full operational density via hairline dividers, shared control strips, and tabular typography, keeping desktop filter bars unobstructed so edge chips never clip.
- **Authored typography & subject-native palettes:** Avoid bare system `Georgia`/`Arial` fallbacks on expressive surfaces when webfont loading is permitted, and never slap generic neon-cyan dark-mode or purple SaaS gradients onto unrelated domains. Derive a 60/30/10 chromatic palette from the subject's actual world—its real light, materials, and atmosphere—paired with ONE restrained signature accent.
- **Proportional space & balanced measure:** Never strand narrow prose inside a much wider container leaving a dead empty right strip, or park a tiny label column beside a short/medium section leaving an empty vertical void underneath (use multi-column splits only when both columns carry real weight or the shorter column genuinely scrolls-sticks). Size containers to fit content naturally, keep above-the-fold hero frames unclipped, keep inline schematics inside embedded task cards compact enough that the primary submit action remains reachable within an ~800px desktop viewport, and cut filler bottom cards or walls of prose.
- **Cognitive order & visual restraint:** Arrange controls in the order a person actually performs the task (inspect context -> enter or choose input -> set secondary options -> confirm/submit). Keep sibling buttons uniform in size inside control groups, omit unnecessary borders on plain utility links/tabs, and never duplicate identical telemetry readouts right above a live widget showing the same data.
- **Reject recurring slop defaults:** Never stamp `01 /` serial numbering onto ordinary lists, slap identical arrows onto non-navigational cards/toggles, scatter captions repeating the hero headline, duplicate identical CTA actions side-by-side, or recolor one generic template across unrelated products.
- **Cohesive worlds on expressive pages:** On new identities, replace the generic stock SaaS shell (`topbar -> 2-col hero -> card -> 3 steps -> dark banner`) with a composition shaped by the domain's real artifact—achieving originality through structure, typography, and one memorable centerpiece rather than extra widget clutter.

## Standing Personal Preferences

1. **Bold first drafts & intentional palettes:** Push bold, idea-rich first visual concepts on new identities (dial intensity back later if needed). Choose palettes deliberately for the subject; never default to cream, beige, or tinted-paper backgrounds (explicit functional reader texture is an opt-in exception).
2. **Authored character with restraint:** Express voice through small domain-specific discoveries—like a calibrated margin stamp, an honest `<kbd>`/`<abbr>` detail, or an interactive specimen cue with setup and payoff—never corny slogans or filler banners.
3. **Imaginative references via GPT Images:** When designing a new identity or major visual leap where rich art direction goes beyond standard CSS layouts, proactively generate whole-page visual references via ChatGPT / GPT Images (`AGENTS.md`'s signed-in browser route) and inspect the actual rendered image before coding.
4. **Zero mouse-click focus ring across ALL controls:** Pointer clicks must never add or leave an incidental focus highlight on `<button>`, `<a>`, `<select>`, `<input>`, `<textarea>`, `[role="button"]`, or `<summary>` (recoloring the ring does not pass). Preserve visible keyboard/programmatic focus rings, caret, selection, pressed states, and unconditional Windows `forced-colors` outlines.
5. **Tangible, meaning-driven motion:** When motion earns its place, let the actual object, mark, or symbol carry the state change—directly manipulating depicted geometry, centered SVG morphs (`+`→`−`, play→pause, sun→moon), smooth sweep/draw highlights or animated underlines on chosen passages, and continuous entry/exit/reversal across reading disclosures and theme switches—rather than generic opacity fades.
6. **Contextual actions & integrated parts:** Place actions where context is understood (tie practice directly to concepts and carry state; name search/explanation controls by benefit rather than `?` or `Help`). Reuse installed primitives first for consistency and accessible behavior inside apps (never to flatten expressive landings into stock kits), filter inspirations yourself, and show proposed major external UI parts in an isolated preview before integrating (unless waived).

## Reference Modules (Load Only When Needed)

- [references/design-and-taste.md](references/design-and-taste.md) — New visual identities, image-led planning, taste labs, WhichAI anchors, and component/asset discovery.
- [references/engineering-craft.md](references/engineering-craft.md) — Embedded host cascades, theme tokens, pointer-vs-keyboard focus, CSS specificity/syntax traps, DOM redraws, and responsive stress checks.
- [references/motion-and-rendering.md](references/motion-and-rendering.md) — Interactive motion lifecycles, expressive hero illustrations, material/3D diagnostics, and standing Canvas render defaults.

## Verification and Commit Cadence

Inspect visible changes in a real browser at desktop (~1280px), narrow mobile (~390px), and 200% zoom across light/dark themes, real mouse vs. keyboard focus, open/closed/re-rendered sibling states, and reduced motion. Deliver runnable/live previews when comparing designs or interactions rather than relying only on static descriptions. Defer Git commit/push cadence to `AGENTS.md`.
