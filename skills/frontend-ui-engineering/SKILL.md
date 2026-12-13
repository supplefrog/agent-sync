---
name: frontend-ui-engineering
description: Use for frontend design, implementation, and rendered UI review, including expressive sites, flagship interactive apps, tactile instruments, WebGL2/physics showcases, multi-concept explorations, operational workbenches, interactive visual tuning previews, and bounded UI repairs.
license: MIT
---

<!-- Upstream: Addy Osmani frontend-ui-engineering baseline (MIT); v11 redesigned around frontier visual fidelity, live GPU/physics interactivity, everyday app UX, and empirical model-psychology triggers. -->

# Frontend UI Engineering

Push visual fidelity, real-time interactivity, and everyday app user experience to the outer edge of browser craft. Route by surface job first and load **only** the reference file the job requires.

## 1. Mode Router

- **Mode A — Flagship Apps, Tactile Instruments, Expressive Sites & New Identities:** Follow **§2–§4 directly**. **Do not read** `engineering-craft.md`. Load [physical-craft.md](references/physical-craft.md) whenever building WebGL2 shaders, 3D/optical/acoustic simulations, verlet/spring physics, machined hardware, or animated Canvas worlds; load [media-and-parts.md](references/media-and-parts.md) *only* for external photos, generated raster assets, or third-party UI libraries.
- **Mode B — Operational Workbenches, Dashboards & Tuning Labs:** Read [engineering-craft.md](references/engineering-craft.md) **before coding** (plus [physical-craft.md §4](references/physical-craft.md) *only* for static Canvas/3D render-quality controls). Keep operational density and tool completeness first; borrow §2.2–§2.3 only where interactive craft elevates the workspace.
- **Mode C — Embedded Host Surfaces & Bounded Repairs:** Read [engineering-craft.md](references/engineering-craft.md) **only** before coding. Strictly preserve incumbent typography, tokens, spacing, and layout; missing `DESIGN.md` never authorizes redesigning.

## 2. Break Both Attractors — Psychology-First Art Direction

Before writing code on any open-ended app, showcase, or identity brief, explicitly step outside both reflexive comfort zones:

1. **Exile Basin 1 (Static Printmaker Default):** Reject warm cream paper + Georgia serif + vermilion/slate accent + 50/50 text-left/illustration-right split + frozen one-shot Canvas2D spot art (`ambientDelta: 0`) + plain click toggles or enquiry modals. Reject the reflexive SaaS-landing kit too (ALL-CAPS eyebrows, split H1 with one italic word, synthetic metric pills, boxed widget beside headline, fabricated social proof).
2. **Exile Basin 2 (Decorative Mystic Void & Cliché Moodboard Dioramas):** Reject both the dark cosmos/starfield void (giant glowing WebGL2 torus or jellyfish squatting behind 5 radially floating glass cards wired with curved Bezier spokes, sparkle `Synthesize` dimmer modals) **and** the light dot-grid FigJam/Miro moodboard cliché (5–7 tilted yellow stickies, taped polaroids, static `hoverDelta: 0` canvas). Explicitly ban recurring ocean/wave/low-tide/coastal-sunset/`0:24` audio-clip/`"Field journal"` moodboard clichés and non-colliding card drags.
3. **Exile Generic SaaS & Dribbble Hardware Tropes:** Escaping Basin 2 does *not* mean dressing an app in stock white/cobalt Notion-Linear or dark-slate/purple PKM chrome, or defaulting every tactile instrument to bright-orange + aluminum Teenage-Engineering tropes. Invent bespoke materials, surfaces, typography, and controls native to this product's real domain.
4. **Honor Explicit Physical Anchors:** When a brief already names a specific physical medium or venue (print plate, Welsh slate, seaside lido, botanical almanac), commit deeply to that real-world domain craft—still bringing its light, materiality, and direct manipulation alive rather than shipping a flat static poster.

## 3. Functional Engine-As-Tool & Flagship UX

1. **Every GPU, shader, physics, and audio cycle must do real product work:** Never paint a frozen backdrop when the subject begs to be touched, and never park an ambient 3D screensaver behind text where it fights legibility. Reach for real-time **WebGL2 (`#version 300 es`)** shaders (SDF raymarching, optical refraction & RGB dispersion, live caustics, directional lighting, or `2.2×` procedurally fabricated material layers composited under a live refractive lens/cutaway), **continuous spring/verlet direct manipulation** (inertial 3D orbit, steerable light handles, pluckable cables with cast shadows, knurled rotary knobs, collision-avoidant dragging), and **synthesized Web Audio micro-foley/DSP** (with mute toggle)—wired directly into the user's task. Load [physical-craft.md](references/physical-craft.md) for proven GPU and physics architectures.
2. **Lead with a playable, unmistakable payoff at `t = 0`:**
   - **On product showcases & instruments:** Put the living object front and center at `t = 0` so visitors immediately drag, tilt, light, pluck, scrub, or dissect it in place—complete with a genuinely transformative deeper mode (e.g., live optical ray-trace cutaway, X-ray layer peel, active sequence/modulation flow) paired with a complete maker/product launch path (craft story, specs, pricing or entry CTA) rather than stripping the page down to a toy with no purchase path or a dead modal form.
   - **On flagship apps & workspaces:** Build a real, daily-usable tool—never a 5-card diorama. Populate realistic hierarchical density (10+ meaningful items/groups), instant inline creation & editing, fast search/`⌘K` command palette, live linked references/backlinks, split/focus workflows, and local persistence, keeping the functional GPU/interactive engine immediately visible and active in the opening workspace rather than hidden behind a secondary modal.
3. **Autonomous casting & isolated builds for multi-concept sets:** Hold one brand name, promise, and mark across rival concepts unless separate brands are requested. Cast concepts that differ sharply in user moment, visual medium, spatial architecture, and interactive mechanism; when subagents/budget allow, isolate each concept in a fresh build context so Concept 1 never anchors or starves the rest.
4. **First-class mobile & crisp baseline hygiene:** Treat `390×844` mobile as a deliberately recomposed experience—never clip cards off-screen, leave orphaned connectors, or shrink labels illegible. Keep copy and controls in live semantic HTML with clear readable contrast over moving substrates, zero JS/console/WebGL shader errors, zero horizontal overflow (`documentElement.scrollWidth <= clientWidth`), and clean undo/return paths for every interactive state.

## 4. Mandatory Live-GPU Inspection & Escalation Loop

Never certify interactive work from a single static screenshot or software-rasterized capture:

1. **Probe on real GPU across 6 live states:** Inspect headless Chromium with hardware WebGL enabled (`--enable-webgl --ignore-gpu-blocklist`) across: **(1) open (`t=0`)**, **(2) pointer hover sweep**, **(3) direct drag/orbit/knob/loupe move**, **(4) primary action**, **(5) deep state**, **(6) `1:1` center craft crop**, plus **`390×844` mobile**. Verify smooth FPS, zero JS/console/GLSL errors, zero horizontal overflow, and substantial visual response to hover, drag, and action (not just ambient drift).
2. **Always run a ruthless Pass 2 escalation:** Single-pass self-assessment systematically overlooks flat materials, dead drag/deep states, and `1:1` artifacts. Critique Pass 1's 6-state filmstrip and `1:1` crop adversarially, then upgrade **structure, physics, and material craft** in Pass 2:
   - Eliminate `1:1` flaws (raymarch step aliasing, grazing Fresnel speckle, flat shadows, clipped controls, dragged overlaps).
   - Deepen tactile light & material response (subsurface LED scatter, chromatic caustics, phosphor persistence, anisotropic brushed grain, traveling signal pulses, cast cable shadows).
   - Replace any passive or duplicate state with a dramatic, functional transformation tied directly to user manipulation.
   - For flagship work, recommend an external cross-family art-direction critique pass rather than relying solely on self-review.

Git cadence and image generation (`ChatGPT Images`): per `AGENTS.md`.
