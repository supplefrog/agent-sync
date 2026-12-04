# Bold Expressive Worlds and Art Direction (Mode A)

**Choose an idea strong enough to determine where the content goes, what the visitor does, and what appears next.** If your concept can swap palettes and still sit inside the exact same navbar + hero + boxed-widget grid, the idea is too timid.

## 1. Composition Before Theme (Break the Clone Skeleton)

Before choosing colors, fonts, or micro-interactions for an expressive page:

1. **Sketch three contrasting monochrome openings** with the same headline, essence, and primary action. Change what owns the viewport, where the eye enters, what overlaps, and what scroll reveals.
2. **Kill the default clone skeleton:** Explicitly reject repeating `64px topbar -> ALL-CAPS eyebrow -> 2-col split H1-with-italic-word -> 1px rule + filter pills + tabular counter -> bordered split widget box` across new identities.
3. **Pick from distinct whole-viewport spatial architectures (or invent one):**
   - *Full-bleed world takeover (`100vw × 100dvh`, `y = 0`):* Edge-to-edge living Canvas/WebGL2 sky, atmosphere, terrain, or shader world bleeding behind a borderless header, with monumental display type set cleanly in a natural high-contrast clearing.
   - *Object / machine / board as the whole canvas:* No decorative landing framing outside—the tactile studio board, mechanical keyboard/typewriter platen, drafting table, or stitched manuscript occupies the viewport directly with real material grain, hardware, and shadows.
   - *Wall-to-wall chromatic poster choreography:* Full-viewport saturated pigment (`clamp(3.5rem, 7.5vw, 8rem)`, `0.9–1.0` leading, `<= 25` words of razor-sharp copy, zero eyebrow clutter) driving the composition through scale, alignment, and crop.
   - *Layered depth occlusion:* Giant edge-to-edge display typography passing deliberately *behind* a crisp foreground sculptural, botanical, or 3D object (`z-index` depth planes) with ground-plane contact lighting.
   - *Scroll-driven organic metamorphosis:* Authored botanical or architectural artwork that visibly grows, branches, unfurls, or transforms along the scroll axis rather than sitting in static hero boxes.
   - *Direct live tool-first opening:* When immediate action defines the brand, open directly into a textured live workspace without a marketing banner blocking the mechanism.

Sustain the same conviction below the fold: carry the world's spatial language, lighting, and object continuity through every subsequent band instead of dropping into three generic SaaS feature cards after screen one.

## 2. Make the Product's Verb Drive the Physical World

Never paste tiny theme ornaments (four keycaps, a few dots, a small graph widget) above a generic SaaS app box. Commit make-or-break to the product's core verb:

- If the metaphor is a **pinboard**, let cork or linen texture fill the world with real black/brass pushpins occluding sagging cords and cast shadows—and moving a card on the pins visibly rewires live sequence state.
- If the metaphor is **botanical/living growth**, actually draw multi-layered organic stems, leaves, and veins and grow or unfurl them on scroll or link creation rather than coloring rectangular cards green.
- If the metaphor is **tactile keys/typing**, build the working machine itself (chassis, angled keybed, striking arm/platen, advancing paper sheet driven directly by accessible native text input) so capture happens *on* the depicted instrument.
- If the metaphor is **space, geology, deep water, or architectural studio**, span the cosmos, rock layers, or drafting mat edge-to-edge across the viewport with real 3D perspective, volumetric light, or relief rather than trapping stars or geology inside a small rounded card.

## 3. Physically Honest Pigments, Light, and Typography

- **True-to-life materials (never blue-slate impersonation):** Derive color from actual physical substrates under coherent directional light. Dark stone, volcanic charcoal, iron, copper, sepia ink, textured warm cotton rag paper, sunlit studio white, or saturated editorial pigment are all valid when given authentic hue, grain, specular rims, and cast shadow—never turn rock, metal, or night skies into flat `#0e1117` Tailwind blue-gray labeled "basalt" or "obsidian."
- **Typography freedom without template tics:** Load **1 versatile family** or a purposeful **2-font pairing** via Google Fonts / `next/font` tailored to the concept (avoid cycling through a repetitive serif+sans+mono checklist; skip a 3rd monospace font unless building a code/typewriter/instrumentation surface, using `tabular-nums` for digits).
- **Kill reflexive AI hero tropes:** Start sections directly with `<h1>`/`<h2>`—omit decorative `ALL CAPS` eyebrow kickers, omit synthetic telemetry pills (`14ms`, `01 /`), omit automatic `<br><em>` single-italic-word splits, maintain balanced 3-step body typography (`<= 65ch` prose), and use zero fabricated social proof or `18px`-under-threshold contrast shortcuts.

## 4. Creative Mixed-Media Cohesion and Image-Led Workflow

Unify every layer—backdrop, hero object, and UI chrome—around a **reference-backed visual thesis** (single-medium or deliberate mixed media), never trading away live generative or interactive behavior for a flat bitmap:
- **Procedural code & authored vector (SVG / Canvas 2D / WebGL2) win** when real-time state, motion, or geometry owns the experience: navigable 3D spaces, interactive mechanical instruments, live cords/physics, scroll-driven organic growth (drawing stems, petals, or architecture progressively), and stylized substrates tuned to match illustrated foregrounds.
- **Bespoke raster (`ChatGPT / GPT Images` via `AGENTS.md`) wins** when graded and lit to belong inside the scene:
  - **PBR material maps wrapped onto live 3D meshes** (stone, metal, plaster) where real-time scene lighting and shadows unify the texture into the world.
  - **Contained physical artifacts & toned substrates** (framed prints, stamps, fine paper tooth, or light-matched wood/stone surfaces) that support rather than replace the interactive centerpiece.
  - **Whole-page art-direction mockups** to judge proportion, lighting, and contrast before implementing cleanly in code.
- **Mixed-media unity (resource-aware craft):** Rather than rigidly banning rasters beside vector/coded UI, match mixed layers deliberately across **contrast range, saturation ceiling, light temperature/direction, and grain scale**—e.g., pulling back live-action backdrop contrast and grain so foreground cards/pins dominate, unifying a studio desk surface and coded instrument under shared warm directional key light (such as an incandescent lamp), or committing openly to reference-backed collage/newsclippings/risograph craft when dense 3D hits resource limits.
- **Hard raster boundaries:** Never drop ungraded high-contrast macro stock behind flat UI, never stretch blurry or low-resolution rasters across panned/zoomed viewports, and never replace procedural/interactive craft with a static full-bleed wallpaper.

When generating via GPT Images: brief audience, real copy, lighting direction, and medium harmony; inspect outputs for contrast traps and style clash before wiring code; always keep text and controls as **live semantic HTML**; and prove the hardest visual claim at desktop and phone crops before coding lower sections.

## 5. Prove, Self-Critique (`4 / 7 / 10`), and Isolate Multi-Concept Runs

- **Calibrated visual bar:** A **4/10** swaps colors/icons while keeping one shared split-hero + widget-box layout; a **7/10** opens strongly above the fold then decays into plain boxes on scroll; a **9–10/10** fuses unmistakable viewport composition, credible light/texture, and a centerpiece interaction that makes the product's thesis felt immediately.
- **Multi-concept freshness:** When designing multiple independent variations or concepts, run each concept from a clean isolated prompt/context so Concept 1 never anchors or clones its skeleton onto Concepts 2–5.

### Source Boundaries and Vetted Expressive References

Classify references cleanly: *desired outcome*, *inspiration* (extract principles only), *code candidate* (audit source/license/deps/a11y), or *tool/service*. Create/update `DESIGN.md` only when requested or building a shared design system.

- **Expressive finish anchors:** [Sondara & Mindlatch (`frontend-design-lab`)](https://github.com/supplefrog/frontend-design-lab) and **Fable 5.1** ([2](https://www.whichai.dev/with-design-skill/fable-5.1/2), [3](https://www.whichai.dev/with-design-skill/fable-5.1/3), [4](https://www.whichai.dev/with-design-skill/fable-5.1/4), [5](https://www.whichai.dev/with-design-skill/fable-5.1/5)).
- **Selective qualities:** [Sonnet 3](https://www.whichai.dev/with-design-skill/sonnet-5.5/3) (cross-refs), [Sonnet 5](https://www.whichai.dev/with-design-skill/sonnet-5.5/5) (route reveal), [Opus 3](https://www.whichai.dev/with-design-skill/opus-5.5/3) (margin contrast), [Mistral 3](https://www.whichai.dev/with-design-skill/mistral-large-4/3) & [5](https://www.whichai.dev/with-design-skill/mistral-large-4/5) (specimen desk), [Kimi K3](https://www.whichai.dev/with-design-skill/kimi-k3/1) (atmosphere—no overlapping labels).
- **Vetted parts (`preview major external parts in isolation` unless waived):** [shadcn/ui](https://ui.shadcn.com/), [21st.dev](https://21st.dev/), [GodUI](https://godui.design/), [Aura](https://www.aura.build/components), [Fancy Components](https://www.fancycomponents.dev/), [Toggles.dev](https://toggles.dev/toggles/classic), [Codrops LineHoverStyles](https://tympanus.net/Development/LineHoverStyles/), [Rough Notation](https://roughnotation.com/) (MIT; re-measure after font load), [Phosphor](https://phosphoricons.com/), [`@chenglou/pretext`](https://github.com/chenglou/pretext). Beware [Animate UI](https://github.com/imskyleen/animate-ui/blob/main/LICENSE.md) Commons Clause non-commercial restriction.
