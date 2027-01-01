---
name: frontend-ui-engineering
description: "Design, build, tune, repair or review rendered UI: expressive sites, flagship apps, tactile instruments, WebGL2/physics demos, workbenches, extension popups/overlays, multi-concept previews and “build something cool” requests."
license: MIT
---

<!-- Upstream: Addy Osmani frontend-ui-engineering baseline (MIT). -->

# Frontend UI Engineering

Constrain the evidence and the post-render checks, not the design or the technology. Route by what the visitor came to do, then load **only** the reference that route names.

## 1. Surface Router

**Lookbook first (live user only):** for an open-ended build, clean-slate redesign, or major visual upgrade with no stated look, follow [media-and-parts.md §0](references/media-and-parts.md) before app code. Skip it for autonomous briefs, supplied references, bounded repairs, or "just build it".

1. **Public Narrative** (editorial, commerce, venues, portfolios, software marketing): load [editorial-and-copy.md](references/editorial-and-copy.md). Do **not** load `engineering-craft.md`, or `physical-craft.md` unless the brief explicitly warrants a live 3D, physics, or audio demo.
2. **Working Application** (daily-use tools, authoring, search, persistence): build a complete usable tool with realistic content directly from §2 and §3. Load [physical-craft.md](references/physical-craft.md) *only* when a domain-native GPU, Canvas, or audio engine does real user work, and [engineering-craft.md](references/engineering-craft.md) for dense controls or complex DOM redraws.
3. **Physical & Interactive Experience** (tactile instruments, optical/acoustic simulations, WebGL2/physics showcases, scroll-told 3D worlds): load [physical-craft.md](references/physical-craft.md), plus the one matching `motion-3d-playbooks` reference for scroll launches or worlds. Open on the living object, directly manipulable. In a public showcase, pair it with a complete, real product or launch path.
4. **Operational Workbench & Dashboard:** load [engineering-craft.md](references/engineering-craft.md) before coding, plus [physical-craft.md §5](references/physical-craft.md) *only* for static render-quality tuning labs.
5. **Incumbent Surface & Bounded Repair** (existing apps, widgets, extensions): load [engineering-craft.md](references/engineering-craft.md) **only**. Strictly preserve incumbent identity, tokens, spacing, and layout; missing `DESIGN.md` never authorizes redesigning.

Load [media-and-parts.md](references/media-and-parts.md) *only* for Lookbooks, external photos, generated raster assets, or vetted UI libraries.

## 2. Evidence Contract & Anti-Collapse Discipline

- **Separate facts from choices.** Before coding, privately sort supplied or verified facts, reversible creative decisions, and trust-critical limits. Never invent clients, reviews, telemetry, or social handles, ship placeholder copy, or confirm an order or email as sent when the action only saved a local draft.
- **Hold one coherent visual world.** Every ingredient (surface ground, typography, background art, placement, ornament, and controls) must make sense together for this subject, never mashed together from generic AI defaults: avoid unrelated scenic backdrops behind utility UI, reflex paired-fragment or colored-italic split slogans, dark hero banners pasted over stock white grids with no shared ground or motif, cosmic voids, sticky-note moodboards, or signature gadgets (such as a refractive loupe) repeated across unrelated briefs. Supplied references and brand systems outrank this list.
- **Test two openings before committing.** On autonomous builds with no live Lookbook, privately compare two structurally distinct opening compositions at `1440px` and `390px` (different framing, ground, and subject-to-control placement, not a recolor) and build from the more cohesive one instead of settling for the first template impulse.
- **Carry one real choice through the visit.** On multi-section sites and tools, link the opening or picker to a real mid-page consequence and a usable ending or export. Changing or undoing the choice updates its visible objects, terms, media, and totals everywhere.
- **Diversify structure, not paint.** For multiple concepts, build each in an isolated context with a distinct opening relationship, user moment, medium, and mobile reading order. Compare rendered openings and silhouettes; recolored copies of one layout fail.
- **Hold the first-pass craft floor:**
  - Recompose for `390x844` so the deciding detail stays visible; never squash the desktop.
  - Keep nested corners concentric (`inner = outer - padding`) and motion weighted and critically damped, with reduced-motion parity.
  - Use live semantic HTML text and controls, verified contrast, and zero overflow.
  - Check alignment at actual size on populated states: long labels, optional actions, hover, focus, and expanded rows, at wide and narrow widths. Measure visible glyphs, not just boxes.

## 3. Executable Verification & Middle-First Blind Critique

Never certify from code reading, one screenshot, or self-grading.

```powershell
node "<skill>/scripts/ui_live_probe.cjs" <index.html|http://localhost:PORT> <out_dir> --strict [--require-interactive] [--surface full|popup|sidepanel|workbench] [--extension <unpacked_dir>] [--flow <flow.json>]
node "<skill>/scripts/ui_audio_probe.cjs" <index.html|http://localhost:PORT> <out_dir> --strict
```

1. **Probe.** Add `--require-interactive` for interactive builds and `--flow` to prove multi-step carry, reload, and undo (`[{"action":"click","selector":"#pick"},{"action":"assertChanged"},{"action":"assertCarry","selectors":["#picked","#summary"]},{"action":"reload"},{"action":"assertText","selector":"#summary","contains":"Oak"}]`; first `assertCarry` selector is authoritative, unexpected dialogs dismiss unless `acceptDialog:true`, `denyClipboard` tests denial fallback). Run the audio probe whenever shipping sound. Fix every gated failure, then open the images yourself: `telemetry.json` indexes `sheet`, `scroll_sheet`, `themes_sheet`, `crop.png` (1:1), `motion.mp4`, plus `full`-surface visit sheets (`entry`, `ending`, and on multi-screen pages `inside` and `values`; check `skippedSheets` when omitted). Stills are JPEG; use `--lossless` when compression could hide a defect.
2. **Critique.** Give a fresh-context cross-family `xhigh` blind critic (per `AGENTS.md` and `agent-loop`) the request, the probe outputs, any `audition.wav`, and any reference or chosen plate. It must:
   - inspect `inside` and `ending` **before** the opening when present (otherwise use `scroll_sheet` and `sheet` and note `skippedSheets`);
   - give an absolute verdict against real-world peers: `Reject`, `Competent-Interchangeable`, or `Client-Ready`;
   - play the motion and audio and name the files played, or use `motion_strip` and `audio_sheet.png` and say playback was unavailable.
3. **Converge.** Fix only verified blockers, in clean fresh builder rounds, then re-probe. Ignore nits.
