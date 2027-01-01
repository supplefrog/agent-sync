# Media, Mixed-Media Cohesion, and External Components

Load only when integrating raster photography, AI-generated imagery, mixed-media layers, external component libraries, or running a lookbook.

## 0. Lookbook (Blank-Slate, Redesign & Major Upgrade)

Use only in a live interactive session, when the user wants something new, a clean-slate redesign, or a major visual upgrade with no specific look chosen yet. Skip it on autonomous single-prompt runs, where nobody can answer: choose one direction and build. The user-facing lead runs this; builders receive only the chosen direction.

1. **First reply: one inline sheet, three directions, one recommendation.** State the assumed user and core task in one line. Keep the name, content, and features identical. Vary what the user does first, the layout, and the visual medium, not just the palette. Show each opening screen with a short label and its signature interaction.
2. **Use the cheapest medium that shows the difference.** Static HTML frames for apps, dashboards, and extensions, where real text and density decide. Generated concept plates when material, light, or 3D carries the idea.
3. **Ask one question:** which one, or which parts to combine? "You choose" means build the recommendation. If all three miss, ask which felt closest and make one more sheet at most.
4. **Then show a playable slice:** the opening view plus its signature interaction at real size. Build the rest once the direction holds.
5. **Limit what a plate decides.** It owns mood, composition, light, and palette. The brief owns facts, copy, and features; garbled text, impossible geometry, and invented data are never requirements. Give the critic the chosen plate, and keep rejected ones away from the builder.
6. **Existing site redesigns & major upgrades:** Capture the actual rendered current UI first (real screenshots or live DOM, never synthetic wireframes) and put it beside the three directions on the same sheet. For a **clean-slate redesign**, keep real product copy, routes, and core features intact while freely rethinking architecture, layout, and visual medium. For a **major upgrade**, preserve working workflows and real controls while showing three distinct craft/polish leaps directly on the real app's data and structure.

## 1. Medium Selection & Mixed-Media Cohesion

- **Keep live behavior in code:** Use SVG, Canvas 2D, or WebGL2 for anything interactive, navigable, or state-driven (orbitable spaces, working instruments, live connectors, progressive drawing). Never replace interactive geometry with a static full-bleed wallpaper or stretch a low-resolution raster across panned/zoomed viewports.
- **Use bespoke raster (the routed image tool in `AGENTS.md`) selectively:** Best for PBR 3D material maps wrapped onto lit meshes, contained physical artifacts/toned substrates, or upfront art-direction studies to verify proportion and lighting before coding. Brief audience, real copy, light direction, and medium harmony; inspect outputs for contrast traps before wiring; keep final text and controls in live semantic HTML.
- **Unify layers deliberately:** Match contrast range, saturation ceiling, light temperature/direction, shadow contact, and grain scale across backdrop, subject, and UI. Pull back backdrop contrast so foreground actions dominate, or commit openly to coherent collage/print craft. Never drop ungraded high-contrast stock behind flat UI. For camera pan/orbit or 3D ground shadows, apply [physical-craft.md §4](physical-craft.md).
- **Derive palette harmony from supplied imagery:** run `node "<skill>/scripts/palette_sample.cjs" <img1> [img2 ...] [--json] [--playwright-dir <dir>]` (uses trusted Playwright installs, `PLAYWRIGHT_NODE_MODULES`, or `--playwright-dir`) for `paper`, `ink`, and `accent` candidates.

## 2. Source Boundaries & Vetted Parts

Classify external references cleanly: *desired outcome*, *inspiration* (extract principles only), *code candidate* (audit source, license, dependencies, and a11y), or *tool/service*. Create/update `DESIGN.md` only when requested or building a shared design system.

- **Vetted parts (preview major external parts in isolation unless waived):** [shadcn/ui](https://ui.shadcn.com/), [21st.dev](https://21st.dev/), [GodUI](https://godui.design/), [Aura](https://www.aura.build/components), [Fancy Components](https://www.fancycomponents.dev/), [Toggles.dev](https://toggles.dev/toggles/classic), [Codrops LineHoverStyles](https://tympanus.net/Development/LineHoverStyles/), [Rough Notation](https://roughnotation.com/) (MIT; re-measure after font load), [Phosphor](https://phosphoricons.com/), [`@chenglou/pretext`](https://github.com/chenglou/pretext). Beware [Animate UI](https://github.com/imskyleen/animate-ui/blob/main/LICENSE.md) Commons Clause non-commercial restriction.
