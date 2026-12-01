---
name: frontend-ui-engineering
description: Use for frontend design, implementation, and rendered UI review, including image-led new visual identities, major redesigns, interactive tuning previews, and bounded UI repairs. Match engineering depth to the surface rather than forcing a single house style. For test-only edits, load only when a UI behavior, accessibility, or visual question needs its guidance.
license: MIT
---

<!-- Upstream: Addy Osmani frontend-ui-engineering baseline (MIT); adapted for personal taste and frontier models. -->

# Frontend UI Engineering

Keep visual judgment and production engineering together: a striking composition with broken focus, contrast, or state continuity is unfinished, and technically compliant components with generic layout hierarchy are unfinished too. Preserve working conventions inside established products; do not re-architect or force a house style across surfaces.

## Surface Priorities and Scope

Choose visual restraint vs. expression per surface, not per industry—a developer tool's marketing page and its live workbench have different jobs:

| Visitor's job | Priority | Common wrong turn |
|---|---|---|
| **Task UI & embedded tools** (workbenches, forms, host cards) | Stable hierarchy, useful density, compact controls, fast state clarity | Art-directing routine controls or inflating compact toolbars |
| **Reading & documentation** (readers, handbooks, guides) | Readable measure (~45–75 ch), predictable wayfinding, continuous transitions | Huge display banners interrupting flow; abrupt reveal jumps |
| **Expressive landings & campaigns** (new identities, launches) | Subject-specific visual world, real evidence, unmistakable centerpiece | Polite white SaaS shells with zero bugs and zero visual conviction |
| **Portfolios & galleries** | Work/specimens lead; navigation supports inspection | Decorative interface chrome competing with the artifacts |

**Incumbent identity boundary:** On bounded edits inside an existing UI, keep its typography, palette tokens, spacing rhythm, and layout untouched—even when no `DESIGN.md` exists. Missing `DESIGN.md` does not authorize an unsolicited redesign or creation of a new design-system document.

## Purpose Before Parts, Anti-Slop, and Anti-Basic Escape

Before choosing components, copy, or sections, decide what the visitor must understand, feel, or do—and how the visible composition expresses it. Compare your proposed shape with one competing representation and a version omitting its weakest part: if removing a box, border, label, or banner leaves understanding, action, and delight intact, cut it.

Reject these five recurring defaults (preserving meaningful domain IDs, dates, paths, and genuine hierarchical cues):
- **Decorative serial noise:** `01 /`, `02 /` slash badges or faux telemetry indices on ordinary lists.
- **Repeated arrow wallpaper:** Stamping the same arrow onto every card, selector, or button regardless of destination or local state action.
- **Scattered mini-slogans:** Repeating the hero claim in small filler captions instead of letting space, imagery, and proximity pause the rhythm.
- **Duplicate CTAs in one context:** Differently worded buttons triggering the same action side-by-side just to populate bands.
- **One recycled shell:** Recoloring the same generic hero + feature-grid + form template across unrelated products.

**Anti-basic escape for expressive pages:** Zero slop is the baseline, not the goal. On new visual identities, refuse the safe neutral shell (`topbar -> 2-col hero -> boxed widget -> 3-step cards -> dark footer banner`). Let the product's physical or conceptual artifact—printout folds, field-tape spools, archival margins, cartography—dictate the structural frame, control styling, centerpiece interaction, and lower-page bands. Save cool restraint and compact chrome for operational tools and embedded surfaces.

## Standing Personal Preferences

Apply these cross-project defaults automatically unless overridden by the current brief or an established product's approved identity:

1. **Craft floor & proactive finish:** Treat the accepted **Sondara** and **Mindlatch** builds ([frontend-design-lab](https://github.com/supplefrog/frontend-design-lab)) as the minimum craft baseline. Within an approved direction, proactively add cohesive finishing touches so the rendered UI delights without requiring micro-instructions for every detail.
2. **Bold early drafts & no automatic aged paper:** Push bold, idea-rich concepts on first visual drafts (refinement can dial intensity back). Never default to cream, beige, or tinted-paper backgrounds—liking editorial typography does not mean aged paper (an explicit functional reader texture is an opt-in exception). Neither dark mode nor neon is an automatic fallback.
3. **Authored character:** Convey personality through meaningful symbols, playful HTML-era details, domain-authentic copy, and small setup/payoff discoveries—never generic corporate quips.
4. **Zero pointer focus ring across ALL controls:** Mouse clicks must never show or leave an incidental focus ring on `<button>`, `<a>`, `<select>`, `<input>`, `<textarea>`, `[role="button"]`, or `<summary>` (recoloring the ring does not pass). Preserve clear keyboard/programmatic focus rings, caret, selection, validation, pressed states, and unconditional `forced-colors` focus.
5. **Continuous finishing where it fits:**
   - *Sustained-reading surfaces:* Plan smooth, continuous transitions (entry, exit, and mid-flight interruption) across navigation, index panels, disclosures, and light/dark theme switches.
   - *State-symbol changes:* Prefer centered geometry morphs (e.g., plus→minus holding the horizontal bar steady while collapsing the vertical stroke to center; bookmark/check morphs) with clean reversal over instant glyph swaps.
   - *Authored emphasis highlights:* Animate chosen marks with a fitting sweep or draw (animated underlines are a liked option) rather than a static box—never apply to native selection or every heading.
6. **Contextual actions & parts preview:** Put actions where the user already has context (bind practice exercises to the concept/example and carry state; label search/explanation buttons by benefit instead of `?` or `Help`). Prefer installed primitives first, search targeted components before custom builds, **show proposed new external UI parts in an isolated preview before integrating them into the product** (unless waived), and filter inspirations yourself instead of handing the user gallery homework.
7. **Explain consequential taste choices:** Briefly state the purpose and tradeoff of substantial aesthetic or interaction directions before heavy implementation; proceed directly on routine repairs.

## Reference Modules (Load Only When Needed)

- [references/design-and-taste.md](references/design-and-taste.md) — Read for new visual identities, major redesigns, image-led planning, taste-tuning labs, or sourcing components/assets.
- [references/engineering-craft.md](references/engineering-craft.md) — Read when writing or fixing CSS/tokens, embedded host surfaces, focus modality, accessibility, DOM redraws, state, or layout stress cases.
- [references/motion-and-rendering.md](references/motion-and-rendering.md) — Read when designing UI motion, animated navigation/disclosures, expressive illustrations, custom materials/compositing, or Canvas/3D shaders.

## Rendered Review and Commit Cadence

Verify visible work in a real browser at desktop (~1280px), narrow mobile (~390px), and 200% zoom before calling it ready. Audit sibling controls side-by-side in light/dark themes, real mouse vs. keyboard focus, open/closed/re-rendered states, and reduced motion. For animations, capture or test live playback rather than trusting stills. Never claim an unseen UI looks right; report verified checks separately from inferences or untested viewports.

Follow `AGENTS.md` for Git commits: create local verified milestone commits freely, and pause before production deploys, external PRs, or requested user visual sign-off gates.
