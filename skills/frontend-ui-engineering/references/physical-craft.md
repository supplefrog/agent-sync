# Physical Materiality, Anti-Clipping Invariants, and Motion QA

Load when crafting tactile substrates, physics-linked SVG/Canvas objects, scroll-driven illustrations, WebGL2/3D worlds, motion lifecycles, or Canvas rendering quality controls.

## 1. Tangible Browser Materiality and Physics Recipes

Reject flat CSS gradient placeholders masquerading as textures. Build genuine lighting, occlusion, and response with native browser primitives:

| Material / Mechanic | Execution & Verification Recipe |
|---|---|
| **Substrates (cork, rag paper, stone, metal)** | Give every material real relief or edges via seeded Canvas 2D offscreen noise or SVG `<feTurbulence>` + `<feDiffuseLighting>` multiplied over honest physical pigments—irregular pits for cork, subtle fibers & deckled shadows for rag paper, directional grain + specular rim for metal. Share one light angle scene-wide, pair tight contact shadows with softer cast shadows, and cache static substrate tiles offscreen. |
| **Cords, strings, & pins** | Anchor connectors directly to visible pin heads in the shared card container (`controlY = midY + 2 * sag` catenaries). Keep strict depth order (`board -> card shadow -> card -> cord shadow -> cord -> pin shadow -> dome/cylinder pin`), update dragged cards + cords in the same `requestAnimationFrame` callback, commit state from one source of truth, and offer full keyboard/tap parity. |
| **Scroll-driven organic illustration** | Author the complete botanical or architectural `<svg>` specimen first, animate paths via `pathLength="1"` and `stroke-dashoffset`, and unfurl branches around stem joints along scroll (CSS scroll-timeline or damped rAF spring). Keep masked washes crisp and render a finished state immediately under `prefers-reduced-motion: reduce`. |
| **Working physical instruments** | Build full chassis, keys, striking arm, platen, and paper sheet rather than fake decorative keycaps. Let a native `<textarea>` own typing, selection, paste, IME, and mobile input; mirror strikes, carriage advance, and line-feed cleanly from committed text with zero keystroke lag, filing sheets into a visible archive below. |
| **Full-bleed 3D / spatial worlds** | Bleed `100% × min(100dvh)` from `y = 0` with semantic HTML copy in high-contrast clearings. Separate soft cached nebula/sky buffers from sharp foreground stars/geometry and interactive 3D/parallax layers, carrying world coordinates below the fold with static fallback on WebGL loss or reduced motion. |

## 2. Anti-Clipping Geometry, Camera & Shadow-Catcher Invariants

Panned backdrops, full orbits, and 2D-horizon composites often pass static load checks and fail immediately on drag or scroll:

- **Mathematical overscan + soft edge dissolve on moving plates:** Never rely on a shallow `-3%` CSS inset on a `no-repeat` plate that translates, rotates, or zooms. Size overscan mathematically from worst-case transform bounds (`half-diagonal rotation expansion + max pan + zoom margin`) AND fade perimeter alpha smoothly into the canvas ground so rectangular bounds can never cut diagonally across screen corners.
- **3D ground shadow-catchers over 2D horizons:** Guard shadow-map lookups against out-of-frustum coordinates (`shadeCoord` outside `[0, 1]^3` resolves lit, never clamping depth into phantom sky shadows), AND fade ground shadow-catcher alpha radially beyond the subject footprint and strictly below any 2D painted horizon across 360° orbit.
- **Projected UI connectors:** Recalculate 3D->2D anchor positions every frame in the shared container space and hide or attenuate annotations projecting behind the camera or colliding with primary copy.

## 3. Performance Budgeting (Live 60fps vs. Static Tuning Labs vs. Offline Renders)

Separate real-time worlds from high-precision static inspection/tuning surfaces and offline renders:

- **Live animated `100dvh` WebGL2 / Canvas worlds (Mode A):** Target `16.7ms` (`60fps`). Cap backing buffers sensibly (`min(DPR, 2)` × viewport box), cache static stars/substrates once offscreen, throttle/skip work offscreen (`IntersectionObserver`) or hidden (`visibilitychange`), and decouple lightweight pointer parallax from heavy shaders.
- **Standing static Canvas / 3D render-quality defaults (Mode B tuning labs & inspection views):** Absent explicit override or verified hardware caps, default to **3× physical width and height** (**9× pixel area**), genuine **2× extra supersampling** of the primary rendered field into the backing store (never upscale a coarse intermediate grid), **Tent** final display filter, **SMAA off**, **MSAA off** (honestly labeled unavailable in Canvas 2D), and **zero temporal processing**. Expose Scale (`1x, 1.5x, 2x, 3x`), Extra SS, SMAA, MSAA, and live CSS/DPR/physical/backing-store telemetry honestly.
- **Offline multi-frame renders (weak GPU path):** Keep live preview lightweight; drive final frames deterministically from frame number (never wall clock) and accumulate sub-frames with shutter, light, lens, and sub-pixel jitter.

## 4. Tangible Motion Lifecycles & Multi-Angle / `20 fps` Sweep QA

- **State & scroll continuity:** Drive state through the object itself (shared-SVG morphs `+`↔`−`, play↔pause; drawn underlines). Pair `@starting-style` entries with explicit exit lifecycles and `inert` on leaving controls. Rapid next/prev triggers must smoothly retarget without indicator backtracking; real wheel/touch/key input cancels programmatic scroll locks immediately.
- **Startup, syntax & reduced motion:** Test fresh loads through first paint + font settlement so animations never freeze at `opacity: 0` across init gaps, and verify rapid scroll reversals backward/forward. Name animated properties explicitly, avoid per-frame root CSS variable churn, never combine vendor pseudo-elements (`::-webkit-slider-thumb, ::-moz-range-thumb`), and honor `prefers-reduced-motion: reduce` across elements and `::backdrop`. Audit blur + translucency, straight vs. premultiplied alpha, and contrast on moving grounds.
- **Multi-angle & `20 fps` sweep QA:** Never certify an interactive 3D, panned, or scroll scene from `t = 0` alone. Capture **front, back, left, right, top, and extreme pan/zoom corners**, plus record live GPU scroll/orbit playback inspected at **`20 fps`** to catch interpenetration, shadow-frustum sky streaks, plate-edge clipping, horizon breaches, label collisions, low-contrast transition frames, and jumps.
