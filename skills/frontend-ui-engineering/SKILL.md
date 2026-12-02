---
name: frontend-ui-engineering
description: Use for frontend design, implementation, and rendered UI review — including reference-driven visual builds (Cook Loop, /cook), expressive/3D/scroll-motion worlds, image-led new visual identities, operational workbenches, interactive tuning previews, and bounded UI repairs. Match workflow depth to the surface rather than forcing a single house style or loop overhead. For test-only edits, load only when a UI behavior, accessibility, or visual question needs its guidance.
license: MIT
---

<!-- Combines Cook Loop methodology (Leon Lin, MIT), Addy Osmani frontend-ui-engineering baseline (MIT), and personal craft/verification standards. -->

# Frontend UI Engineering

Pair unmistakable artistic direction with solid engineering: a SaaS box wearing decorative tokens is unfinished, and a flashy composition with broken focus, contrast, edge clipping, or state continuity is unfinished too. Route by job first rather than compressing all surfaces into one workflow.

## 1. Mode & Depth Router (Load Only the Matching Track)

| Surface Job | Track & Required Reading | Focus |
|---|---|---|
| **Mode A — Expressive Worlds, Landings, 3D/Motion & New Identities** | Load [references/visual-direction.md](references/visual-direction.md) + [references/physical-craft.md](references/physical-craft.md) first; add [references/cook-loop.md](references/cook-loop.md) for multi-round reference matching, ambitious 3D/motion builds, or `/cook` runs (skip `cook/` ledger scaffolding for single-turn concepts). Run [references/engineering-craft.md](references/engineering-craft.md) post-render only. | Suspend workbench defaults (filter strips, tabular counters, split inspectors, eyebrows, forced 3rd mono fonts). Let one carrying idea own the viewport. |
| **Mode B — Operational Workbenches, Dashboards & Tuning Labs** | Load [references/engineering-craft.md](references/engineering-craft.md) (with §0) + [references/physical-craft.md](references/physical-craft.md) (§3 static Canvas/3D defaults when rendering); read [references/visual-direction.md](references/visual-direction.md) (§2) only if visual direction is open. | Operational completeness (never amputate features), live search, hairline density, unobstructed chips, cognitive order, live curves/sliders/wipe controls. |
| **Mode C — Embedded Host Surfaces & Bounded Repairs** | Load [references/engineering-craft.md](references/engineering-craft.md) ONLY. | Preserve incumbent typography, tokens, spacing, and layout strictly. Never create `DESIGN.md` or `cook/` scaffolding unless requested. |

## 2. Universal Non-Negotiable Floor (All Modes)

1. **Reference-grounded creative unity:** Every visual element — procedural geometry, photography, PBR maps, or deliberate mixed-media collage — traces to a real reference with unified lighting, contrast, saturation, and grain scale. Never upscale a blurry raster across a full-bleed panned viewport.
2. **Static page settled before motion (new builds):** Lock layout, typography, hierarchy, contrast, and responsive structure before tuning animation.
3. **Zero mouse-click focus ring across ALL controls:** Pointer clicks never leave focus rings on `<button>`, `<a>`, `<select>`, `<input>`, `<textarea>`, `[role="button"]`, or `<summary>`. Preserve keyboard/programmatic focus rings, caret/selection continuity, pressed states, and unconditional `@media (forced-colors: active)` outlines.
4. **Composited WCAG AA contrast:** Enforce `>= 4.5:1` normal text on rendered backdrops (including filled accent buttons, active pills, badges, and small colored labels via a darker `--accent-ink` step), plus `>= 3:1` large text (`>= 24px` regular or `>= 18.67px` bold) and UI boundaries.
5. **Anti-clipping & extreme-state integrity:** Compute worst-case mathematical overscan + soft edge dissolve on panned/rotated/zoomed backdrops; guard 3D shadow-map lookups to `[0, 1]^3` and fade/clip ground shadow-catchers radially and below 2D horizons; guarantee zero horizontal overflow (`scrollWidth <= clientWidth`).
6. **Tangible, reversible motion & reduced motion:** Carry state through the depicted object across startup load, exit, and rapid mid-flight/reverse-scroll reversal; name animated properties explicitly and honor `@media (prefers-reduced-motion: reduce)`.
7. **Real browser proof, honest measurement & central preferences:** Verify real user journeys in headless Chrome at desktop (`1280×800`), phone (`390×844`), and `200%` zoom (plus extreme orbit/pan views and `20 fps` motion captures when interactive/3D). Separate measured numbers from eyeballed scores. Resolve reviewer/image-gen model routes and Git cadence from `AGENTS.md`.

## 3. Files in This Skill

| File | Use When |
|---|---|
| [references/cook-loop.md](references/cook-loop.md) | Reference-matched builds, multi-round loops, pre-build selection board, zero-context multi-model critics, `/cook`. |
| [references/visual-direction.md](references/visual-direction.md) | Mode A choreography, mixed-media cohesion, AI slop bans, motion-first landings, 3D storyboards, motion cloning. |
| [references/physical-craft.md](references/physical-craft.md) | Physical substrates/cords/instruments, anti-clipping camera/shadow math, live vs. static Canvas/3D defaults, `20 fps` QA. |
| [references/engineering-craft.md](references/engineering-craft.md) | Mode B workbenches, Mode C bounded repairs, cascade ownership, focus modality, contrast, stress checks. |
| [scripts/side-by-side.mjs](scripts/side-by-side.mjs) | Pairing reference and render captures via Node 18+ and `ffmpeg`. |
