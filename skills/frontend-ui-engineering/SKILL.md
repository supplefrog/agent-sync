---
name: frontend-ui-engineering
description: Use for frontend design, implementation, and rendered UI review, including image-led new visual identities, major redesigns, interactive tuning previews, and bounded UI repairs. Match engineering depth to the surface rather than forcing a single house style. For test-only edits, load only when a UI behavior, accessibility, or visual question needs its guidance.
license: MIT
---

<!-- Upstream: Addy Osmani frontend-ui-engineering baseline (MIT); adapted for personal taste and frontier models. -->

# Frontend UI Engineering

Combine unmistakable artistic judgment with rock-solid frontend engineering: a timid SaaS box wearing a couple of theme ornaments is unfinished, and a flashy composition with broken focus, contrast, or state continuity is unfinished too. Route by the job first rather than compressing expressive sites and operational tools into the same layout.

## 1. Mode Router (Load Only the Matching Track)

**Opt-in: [Against the grain](references/against-the-grain.md).** When the user asks for a radical alternative in Mode A, use this track instead of the usual Mode A reading list for that variant. Start from the brief, not the first design's code. Compare both openings, first meaningful actions and phone layouts side by side. Keep the engineering and accessibility requirements below.

| Surface Job | Track & Required Reading | Explicit Focus |
|---|---|---|
| **Mode A — Expressive Worlds, Landings & New Identities** (campaigns, product launches, showcases, multi-concept explorations) | Read [references/expressive-worlds.md](references/expressive-worlds.md) + [references/physical-craft.md](references/physical-craft.md) **first**. Run [references/engineering-craft.md](references/engineering-craft.md) as a post-render audit pass only. | Suspend workbench defaults (no mandatory filter strips, tabular counters, split-inspector boxes, ALL-CAPS eyebrows, or forced 3rd monospace fonts). Let one bold idea drive the entire viewport. |
| **Mode B — Operational Workbenches, Dashboards & Tuning Labs** (inspectors, data tables, settings consoles, interactive visual controls) | Read [references/engineering-craft.md](references/engineering-craft.md) (including §0) + [references/physical-craft.md](references/physical-craft.md) (§2 static Canvas/3D tuning defaults when rendering). | Operational completeness (ban minimalism by amputation), live search, hairline density, unobstructed chips, cognitive task order, interactive curves/sliders. |
| **Mode C — Embedded Host Surfaces & Bounded Repairs** (cards inside host shells, surgical contrast/focus/a11y fixes) | Read [references/engineering-craft.md](references/engineering-craft.md) ONLY. | Preserve incumbent typography, tokens, spacing, and layout strictly. Missing `DESIGN.md` never authorizes redesigning or creating a design-system doc. |

## 2. Universal Non-Negotiable Floor (All Modes)

1. **Fearless craft & honest palettes:** Go bold on expressive concepts—no holding back, no flat untextured Tailwind reflexes. No palette (including warm cream rag paper) is banned flat out when realized with artist-grade grain, true-to-life pigments, and directional light rather than flat hex fills or fake dark-blue-slate defaults.
2. **Mixed-media cohesion & selective GPT Images:** Unify background, subject, and UI around a reference-backed visual thesis—matching contrast range, saturation ceiling, light temperature, and grain scale across single-medium or deliberate mixed-media layers (toned live-action/studio textures, warm lamp-lit studio scenes, or intentional collage). Never drop ungraded stock backdrops behind flat UI, stretch blurry rasters across panned viewports, or replace live interactive/generative geometry with a static bitmap. Use ChatGPT / GPT Images (`AGENTS.md` signed-in browser route) selectively for PBR 3D surface maps, toned substrates/artifacts, or concept references, inspecting rendered results before shipping.
3. **Zero mouse-click focus ring across ALL controls:** Pointer clicks must never add or leave an incidental focus ring on `<button>`, `<a>`, `<select>`, `<input>`, `<textarea>`, `[role="button"]`, or `<summary>` (recoloring the ring fails). Keep crisp keyboard/programmatic focus rings, caret, selection, pressed states, and unconditional `@media (forced-colors: active)` outlines.
4. **Composited WCAG AA contrast:** Maintain **>= 4.5:1** normal text across rendered backdrops—including text inside filled accent buttons, active pills, badges, and small colored accent labels (use a darker accessible `--accent-ink` step rather than setting small labels to a bright CTA fill)—plus **>= 3:1** large text and UI boundaries.
5. **Tangible, meaning-driven motion & reduced motion:** Let the depicted object, mark, or world carry state changes smoothly across entry, exit, and rapid reversal, naming explicit animated properties and honoring `@media (prefers-reduced-motion: reduce)`.
6. **Browser proof loop:** Prove the opening screen and hardest visual claim in a real browser at desktop (`1280×800`), thumbnail crop, narrow mobile (`390×844`), and `200%` zoom (plus light/dark when applicable, and extreme orbit/pan/scroll states on interactive worlds) before writing secondary lower sections. Defer Git commit/push cadence to `AGENTS.md`.
