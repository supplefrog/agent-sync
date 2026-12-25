---
name: frontend-ui-engineering
description: Use for frontend design, implementation, and rendered UI review, including expressive sites, flagship interactive apps, tactile instruments, WebGL2/physics showcases, multi-concept explorations, operational workbenches, browser-extension popups and overlays, open-ended "build me something cool" asks, visual tuning previews, and bounded UI repairs.
license: MIT
---

<!-- Upstream: Addy Osmani frontend-ui-engineering baseline (MIT). -->

# Frontend UI Engineering

Push visual fidelity, real-time interactivity, and everyday app user experience to the outer edge of browser craft. Route by surface job first and load **only** the reference file the job requires.

**Alignment check for every mode.** On the first rendered pass, inspect each affected row at actual size with populated controls, optional actions, and long labels, across resting, hover, focus, and expanded states at wide and narrow widths. Measure centerlines, baselines, edge spacing, and clipping in the browser, including visible glyphs (native selects, chevrons, slider thumbs). Fix drift before handoff and recheck the same views.

## 1. Mode Router

- **Lookbook first (live user, open-ended build, clean-slate redesign, or major visual upgrade with no stated look):** Follow [media-and-parts.md §0](references/media-and-parts.md): reply with one inline sheet of three rendered directions (paired with the real captured current UI when redesigning or upgrading an existing site) before app code. Skip when a reference, bounded repair, chosen direction, or "just build it" settles the look.
- **Mode A: Flagship Apps, Tactile Instruments, Expressive Sites & New Identities.** Follow **§2–§4 directly**. **Do not read** `engineering-craft.md`. Load [physical-craft.md](references/physical-craft.md) whenever building WebGL2 shaders, 3D/optical/acoustic simulations, verlet/spring physics, machined hardware, animated Canvas worlds, or interactive Web Audio/DSP; load [media-and-parts.md](references/media-and-parts.md) *only* for external photos, generated raster assets, or third-party UI libraries. For scroll-told launches or 3D scroll worlds, also load the one matching `motion-3d-playbooks` reference.
- **Mode B: Operational Workbenches, Dashboards & Tuning Labs.** Read [engineering-craft.md](references/engineering-craft.md) **before coding** (plus [physical-craft.md §5](references/physical-craft.md) *only* for static Canvas/3D render-quality controls). Keep operational density and tool completeness first; borrow §2.2–§2.3 only where interactive craft elevates the workspace.
- **Mode C: Embedded Host Surfaces & Bounded Repairs.** Read [engineering-craft.md](references/engineering-craft.md) **only** before coding. Strictly preserve incumbent typography, tokens, spacing, and layout; missing `DESIGN.md` never authorizes redesigning.

## 2. Break Both Attractors & Stay Faithful to Real Anchors

Before writing code on any open-ended app, showcase, or identity brief, explicitly step outside both reflexive comfort zones:

1. **Exile Basin 1 (Static Printmaker Default):** Reject warm cream paper + Georgia serif + vermilion/slate accent + 50/50 text-left/illustration-right split + frozen one-shot Canvas2D spot art (`ambientDelta: 0`) + plain click toggles or enquiry modals. Reject the reflexive SaaS-landing kit too (ALL-CAPS eyebrows, split H1 with one italic word, synthetic metric pills, boxed widget beside headline, fabricated social proof).
2. **Exile Basin 2 (Decorative Mystic Void & Cliché Moodboard Dioramas):** Reject both the dark cosmos/starfield void (giant glowing WebGL2 torus or jellyfish squatting behind 5 radially floating glass cards wired with curved Bezier spokes, sparkle `Synthesize` dimmer modals) **and** the light dot-grid FigJam/Miro moodboard cliché (5–7 tilted yellow stickies, taped polaroids, static `hoverDelta: 0` canvas, recurring ocean/wave/low-tide/`0:24` audio-clip/`"Field journal"` filler, non-colliding card drags).
3. **Exile Generic SaaS & Dribbble Hardware Tropes:** Escaping Basin 2 does *not* mean dressing an app in stock white/cobalt Notion-Linear or dark-slate/purple PKM chrome, or defaulting every tactile instrument to bright-orange + aluminum Teenage-Engineering tropes. Invent bespoke materials, surfaces, typography, and controls native to this product's real domain.
4. **Honor Visual References & Zero-Invented-Filler Discipline:** When a brief supplies a visual reference, mockup, existing app, or physical medium (print plate, Welsh slate, hardware bench), anchor layout hierarchy, density, palette, and domain craft directly to it, bringing its light, materiality, and direct manipulation alive rather than drifting. Never invent fake telemetry numbers, placeholder copy (`Lorem ipsum`/`TODO`), fabricated badges/logos, or unrequested decorative chrome.

## 3. Functional Engine-As-Tool & Flagship UX

1. **Every GPU, shader, physics, and audio cycle must do real product work:** Never paint a frozen backdrop when the subject begs to be touched, and never park an ambient 3D screensaver behind text where it fights legibility. Reach for real-time **WebGL2 (`#version 300 es`)** shaders (SDF raymarching, optical refraction & RGB dispersion, live caustics, directional lighting, or `2.2×` procedurally fabricated material layers composited under a live refractive lens/cutaway), **continuous spring/verlet direct manipulation** (inertial 3D orbit, steerable light handles, pluckable cables with cast shadows, knurled rotary knobs, collision-avoidant dragging), and **synthesized Web Audio micro-foley/DSP** (with mute toggle), all wired directly into the user's task. Load [physical-craft.md](references/physical-craft.md) for proven GPU and physics architectures.
2. **Lead with a playable, unmistakable payoff at `t = 0`:**
   - **On product showcases & instruments:** Put the living object front and center at `t = 0` so visitors immediately drag, tilt, light, pluck, scrub, or dissect it in place, complete with a genuinely transformative deeper mode (e.g., live optical ray-trace cutaway, X-ray layer peel, active sequence/modulation flow) paired with a complete maker/product launch path (craft story, specs, pricing or entry CTA) rather than stripping the page down to a toy with no purchase path or a dead modal form.
   - **On flagship apps & workspaces:** Build a real, daily-usable tool, never a 5-card diorama. Populate realistic hierarchical density (10+ meaningful items/groups), instant inline creation & editing, fast search/`⌘K` command palette, live linked references/backlinks, split/focus workflows, and local persistence, keeping the functional GPU/interactive engine immediately visible and active in the opening workspace rather than hidden behind a secondary modal.
3. **Autonomous casting & isolated builds for multi-concept sets:** Hold one brand name, promise, and mark across rival concepts unless separate brands are requested. Cast concepts that differ sharply in user moment, visual medium, spatial architecture, and interactive mechanism; isolate each concept in a fresh build context so Concept 1 never anchors or starves the rest.
4. **First-class mobile, crisp geometry & non-floaty motion:** Treat `390×844` mobile as a deliberately recomposed experience: never clip cards off-screen, leave orphaned connectors, or shrink labels illegible. Keep nested corners **concentric** (`inner radius = outer − padding`), use **critically damped springs / fast-out slow-in curves** with velocity-preserving drag release (zero linear slides or syrupy floaty overshoot), keep copy/controls in live semantic HTML with clear contrast over moving substrates, zero JS/console/WebGL shader errors, zero broken images, zero horizontal overflow (`documentElement.scrollWidth <= clientWidth`), and clean undo/return paths for every interactive state.

## 4. Executable Live-GPU & Audio Probes + Stateless Convergence Loop

Never certify interactive work from static code reading, a single screenshot, or self-grading alone:

1. **Run the visual probe, plus the audio probe whenever shipping sound:**
   ```powershell
   node "<skill>/scripts/ui_live_probe.cjs"  <index.html|http://localhost:PORT> <out_dir> --strict [--require-interactive] [--surface popup|sidepanel|workbench] [--extension <unpacked_dir>]
   node "<skill>/scripts/ui_audio_probe.cjs" <index.html|http://localhost:PORT> <out_dir> --strict
   ```
   The visual probe writes labeled state, scroll, and theme sheets, a `1:1` crop, `motion.mp4`, `motion_strip.png`, and `telemetry.json`. It gates errors, broken images, stubs, overflow, invisible text, and controls clipping their own labels; `--require-interactive` also rejects dead interaction and low canvas FPS. The audio probe writes `audition.wav` and a spectrogram sheet, gating errors, silence, clipping, DC offset, and clicks.
2. **Fresh-context blind critique → bounded Pass 2/3 escalation (per `AGENTS.md` & `agent-loop`):** Hand every probe output and any user reference or chosen plate to a **fresh-context `xhigh` blind critic** (reserve 3-family `council` for multi-concept ideation, deadlocks, or flagship milestones). Use a critic that can play `.mp4` and `.wav` for motion and sound, and have it name the files it played; without playback, use `motion_strip.png`. Fix Blocking defects in clean fresh builder rounds (ignoring nits):
   - Kill `1:1` visual & audio flaws (raymarch step aliasing, grazing Fresnel speckle, clipped controls, dragged overlaps, invented filler, dry microwave-beep foley on physical objects, robotic identical repeats, harsh clicks).
   - Deepen tactile light, material, and acoustic response using [physical-craft.md](references/physical-craft.md) recipes.
   - Replace any passive or duplicate state with a dramatic, functional transformation tied directly to user manipulation.
