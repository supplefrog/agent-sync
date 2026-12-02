# Visual Direction, Mixed-Media Cohesion, and Motion Architecture (Mode A)

**Choose a concept strong enough to dictate layout, hierarchy, physics, and scroll behavior.** If a site can swap color variables inside the same navbar + hero + boxed-widget grid, the idea is too timid.

## 1. Composition Before Theme & Product Verb

Before picking palettes, fonts, or micro-interactions:

1. **Sketch three contrasting monochrome openings** sharing the exact headline, essence, and primary action—changing what owns the viewport, entry focal point, overlaps, and scroll reveal.
2. **Kill the clone skeleton:** Reject repeating `64px topbar -> ALL-CAPS eyebrow -> 2-col split serif headline -> filter pills + tabular counter -> bordered widget box` across new identities.
3. **Commit to a whole-viewport architecture (or invent one):**
   - *Full-bleed world takeover (`100vw × 100dvh`, `y = 0`):* Edge-to-edge Canvas/WebGL2 sky, terrain, or shader world bleeding behind a borderless header, with clean high-contrast typography zones.
   - *Object / instrument / board as canvas:* Pinboard, drafting table, mechanical typewriter, or manuscript fills the viewport directly with genuine substrate relief and shadows.
   - *Chromatic poster choreography:* Saturated full-bleed field (`clamp(3.5rem, 7.5vw, 8rem)`, `0.9-1.0` leading, `<= 25` words) driven by scale, crop, and alignment.
   - *Layered depth occlusion:* Oversized display typography passing deliberately *behind* a crisp foreground sculptural, botanical, or 3D centerpiece with ground-plane contact light.
   - *Scroll-driven organic metamorphosis:* Authored botanical or architectural artwork that visibly grows, unfurls, or transforms along scroll.
   - *Direct live tool-first opening:* Open directly into a textured live workspace when immediate creation is the brand.
4. **Carry conviction below the fold:** Extend world coordinates, materials, and lighting into every lower band—never drop into three generic feature cards after screen one. Make the product's verb drive the physical machine (pins rewire real graph edges, keys advance platen/paper, star links bind real notes).

## 2. Creative Mixed-Media Cohesion, Honest Materials & Slop Ban List

- **Design-reference rule:** Every visual inclusion—procedural code, photography, PBR maps, or deliberate mixed-media collage—needs an explicit design reference and unifying creative thesis.
- **Creative mixed-media cohesion (resource-aware craft):** Never impose a rigid ban on mixing rasters with code/vector UI, and never drop ungraded macro stock behind flat vectors. When realistic 3D or dense rendering hits practical limits, unify mixed media deliberately across **contrast range, saturation ceiling, light temperature/direction, and grain scale**:
  - *Controlled cutaway backdrop:* Pair tactile UI objects with photography only after pulling back excessive contrast/saturation and scaling texture grain finer than foreground shadows so cards/pins remain unmistakable hero anchors.
  - *Light-bridged studio vs. intentional collage:* Let warm directional key light (e.g., an incandescent desk lamp) unify a wood desk photo with a coded machine—or commit boldly to an intentional stylized collage (pasted newsprint clippings, risograph layers, paper maquettes) backed by real references rather than half-baked faux realism.
  - *No coarse upscaling or passive swapping:* Never stretch blurry low-res rasters across panned viewports, and never swap live scroll-growing or interactive geometry for a static bitmap.
- **Physically honest pigments & fonts:** Ground color in authentic physical substrates under directional light (stone, iron, copper, sepia ink, warm textured rag paper, sunlit plaster)—never flat `#0e1117` blue-slate impersonation. Load `1` versatile family or a deliberate `2`-font pairing (avoid adding a `3`rd monospace font unless the surface genuinely serves code, typewriters, or telemetry).
- **Slop ban list (unless explicitly requested):** Decorative `ALL CAPS` kickers, monospace uppercase eyebrows, automatic single-italic headline breaks, default purple gradients, `01 / 02 / 03` counters, glowing orbs, shockwave rings, decorative particles, thin hairline divider filler, generic floating icons, em-dash overuse, synthetic telemetry pills, fabricated social proof, and under-threshold `18px` body text shortcuts.

## 3. Motion-First "Carrying Idea" Landing Pages

When motion drives the narrative:

1. **Name one carrying idea:** Define one continuous visual device that evolves cleanly on scroll down and reverses seamlessly on scroll up, backed by an explicit inventory of objects, substrates, palette values, and typefaces.
2. **Fuse two surfaces:** Never bolt decorative motion beside detached blurbs. Bind the **information surface** (heading + `2-3` concrete facts) directly onto or tightly coupled with objects inside the **marketing surface**.
3. **Engineer scroll landings:** Quantize beat plateaus so a half-scroll still settles on balanced compositions with whole, readable copy; allocate the longest travel to the climax; end on the primary conversion action. Review motion pacing via `ffmpeg` contact sheets (`1 fps` overview + `4 fps` transition detail).

## 4. Real 3D Scroll-Directed Worlds

For Three.js, React Three Fiber, or WebGL2 hero experiences:

1. **Build hero objects separately, then assemble:** Author distinct sub-objects in isolation (parallel subagents where useful) with locked real relative proportions before scene assembly.
2. **6-Angle GPU review (`review.html`) BEFORE wiring the page:** Render real GPU Chrome captures from **front, back, left, right, top, and hero angle** for every object alongside reference images + a live orbit preview in `review.html`, fixing seams and silhouettes before page layout begins.
3. **Photographic lighting & physical seams:** Pair a coherent world HDRI, primary key light aligned to the HDRI's brightest lobe (side and slightly behind), soft shadows, and Neutral/ACES tone mapping. Derive liquid/liner geometry directly from container inner walls, light glass with dark rim separation in-scene, and run a dedicated *"what looks computer-made?"* realism pass.
4. **Scroll as video edit playhead:** Compose `3-5` full-screen storyboard beats. Hold the camera disciplined while **ONE unified scroll progress table** drives smooth interpolation, building **hard pauses (`>= 0.5` screen of scroll)** where motion rests so copy reads effortlessly. Recompute dynamic connectors every frame, transition backgrounds cleanly between beats, and hand off smoothly into regular flow sections.

## 5. Reference-Motion Reconstruction

Screenshots miss timing completely. When reconstructing high-bar motion:

- Capture reference clips or sites at fixed FPS (`ffmpeg -vf fps=10`, plus frame-exact `-ss`/`-to` ranges on cuts), transcribe timings, easings, and trajectories into `cook/MOTION.md` across CSS, WAAPI, Canvas, and WebGL, rebuild and compare recordings until numbers align, then map bespoke style-matched assets onto equivalent story beats (blend multiple refs; never clone 1:1 or cite third-party clips publicly).
- **Web motion stack:** Prefer **GSAP ScrollTrigger** for bidirectional interactive scroll scenes and **HyperFrames** / headless Chrome + `ffmpeg` frame capture for deterministic looping product films.

## 6. Calibrated Critique (`4 / 7 / 10`), Isolation, and Vetted Sources

- **Visual rubric:** `4/10` swaps palette inside a cloned skeleton; `7/10` opens well above the fold then decays into plain boxes; `9-10/10` unifies bold spatial composition, physical light, and immediate interactive proof.
- **Multi-concept freshness:** Generate competing directions from isolated contexts so Concept 1 never stamps its layout onto Concepts 2-5.
- **Source hygiene & vetted parts:** Classify references (`desired outcome`, `inspiration` principles only, `code candidate` with license/deps/a11y check, or `tool`). Preview major external pieces in isolation and watch non-commercial licenses (e.g., Animate UI Commons Clause). Useful anchors: `shadcn/ui`, `21st.dev`, `GodUI`, `Aura`, `Fancy Components`, `Toggles.dev`, `Codrops LineHoverStyles`, `Rough Notation` (re-measure post-font-load), `Phosphor Icons`, `@chenglou/pretext`, `Inspo MCP`, `Mobbin`, and `Sondara / Mindlatch (frontend-design-lab)` finish references.
