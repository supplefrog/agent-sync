# Media, Mixed-Media Cohesion, and External Components

Load only when integrating raster photography, AI-generated imagery, mixed-media layers, or external component libraries.

## 1. Medium Selection & Mixed-Media Cohesion

- **Keep live behavior in code:** Use SVG, Canvas 2D, or WebGL2 for anything interactive, navigable, or state-driven (orbitable spaces, working instruments, live connectors, progressive drawing). Never replace interactive geometry with a static full-bleed wallpaper or stretch a low-resolution raster across panned/zoomed viewports.
- **Use bespoke raster (`ChatGPT / GPT Images` via `AGENTS.md`) selectively:** Best for PBR 3D material maps wrapped onto lit meshes, contained physical artifacts/toned substrates, or upfront art-direction studies to verify proportion and lighting before coding. Brief audience, real copy, light direction, and medium harmony; inspect outputs for contrast traps before wiring; keep final text and controls in live semantic HTML.
- **Unify layers deliberately:** Match contrast range, saturation ceiling, light temperature/direction, shadow contact, and grain scale across backdrop, subject, and UI. Pull back backdrop contrast so foreground actions dominate, or commit openly to coherent collage/print craft. Never drop ungraded high-contrast stock behind flat UI. For camera pan/orbit or 3D ground shadows, apply [physical-craft.md §4](physical-craft.md).

## 2. Source Boundaries & Vetted Parts

Classify external references cleanly: *desired outcome*, *inspiration* (extract principles only), *code candidate* (audit source, license, dependencies, and a11y), or *tool/service*. Create/update `DESIGN.md` only when requested or building a shared design system.

- **Vetted parts (preview major external parts in isolation unless waived):** [shadcn/ui](https://ui.shadcn.com/), [21st.dev](https://21st.dev/), [GodUI](https://godui.design/), [Aura](https://www.aura.build/components), [Fancy Components](https://www.fancycomponents.dev/), [Toggles.dev](https://toggles.dev/toggles/classic), [Codrops LineHoverStyles](https://tympanus.net/Development/LineHoverStyles/), [Rough Notation](https://roughnotation.com/) (MIT; re-measure after font load), [Phosphor](https://phosphoricons.com/), [`@chenglou/pretext`](https://github.com/chenglou/pretext). Beware [Animate UI](https://github.com/imskyleen/animate-ui/blob/main/LICENSE.md) Commons Clause non-commercial restriction.
