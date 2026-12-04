# Physical Materiality, Browser Craft, and Motion

Load when crafting tactile materials, physics-linked SVG/Canvas objects, scroll-driven illustrations, WebGL2/3D stages, interactive motion lifecycles, or Canvas rendering quality controls.

## 1. Tangible Browser Materiality and Physics Recipes

Reject flat CSS gradient placeholders masquerading as textures. Build genuine lighting, occlusion, and interactive response using clean browser primitives:

| Material / Mechanic | Execution & Verification Recipe |
|---|---|
| **Substrates (cork, rag paper, stone, metal)** | Give every material real relief or edges. Use seeded Canvas 2D offscreen noise or SVG `<feTurbulence>` luminance mapped into `<feDiffuseLighting>` and multiplied over true physical base pigments—irregular pits/granules for cork, subtle fibers & deckled edge shadow for rag paper, directional brushed grain + narrow specular rim for metal. Use one coherent light angle scene-wide and pair tight contact shadows with softer cast shadows on lifted elements. Cache static substrate tiles so frames never re-synthesize noise. |
| **Cords, strings, & physical pins** | Anchor connectors directly to visible pin heads in the exact same coordinate container as the cards (never offset `%` lines ending in mid-air). Render shallow-catenary quadratic Bézier paths (`controlY = midY + 2 * sag`) layered with an offset cast shadow beneath the pin head (`z-order`: board -> card shadow -> card -> cord shadow -> cord body + highlight -> pin shadow -> tactile dome/cylinder pin). Update dragged cards and incident cords in the same `requestAnimationFrame` callback and commit layout/order from one source of truth. Provide keyboard arrows and tap-to-place controls for identical moves. |
| **Scroll-driven organic illustration** | Compose a convincing finished botanical or architectural `<svg>` specimen first (stems, veins, layered fronds, buds). Animate growth via `pathLength="1"` and `stroke-dashoffset` (`1 -> 0`), unfurling leaves smoothly around their stem joints as scroll progresses (CSS scroll-timeline where supported or lightweight rAF scroll factor + damped spring). Paint/clip washes inside masks cleanly, always leaving a complete visible composition at rest and under `prefers-reduced-motion: reduce`. |
| **Working physical instruments** | Build the full silhouette and linkage (chassis, beveled keys, striking lever, roller platen, advancing paper sheet) rather than decorative static keycaps above an unrelated form. Let a native `<textarea>` or accessible control own real typing, selection, paste, IME, and mobile input; mirror key strikes, carriage pitch advance, and platen line-feed cleanly from committed text state, carrying completed sheets straight into the visible stack below. Keep rapid keystrokes zero-lag. |
| **Full-bleed 3D / cosmic / spatial worlds** | Span edge-to-edge (`width: 100%`, `min-height: 100dvh`) from `y = 0` with live accessible HTML copy in clear high-contrast zones. Separate atmospheric haze/nebula gradients (lower-res soft buffer) from sharp cached foreground geometry/stars and interactive 3D camera/parallax layers (WebGL2 shader or 3D projection Canvas 2D), carrying the spatial coordinate system into lower sections. Provide a composed static render fallback on WebGL loss or `prefers-reduced-motion: reduce`. |

## 2. Live 60fps Budgeting vs. Standing Static Tuning Defaults

Separate real-time animated worlds from high-resolution static/tuning renderers so performance never chokes GPU memory:

- **Live animated `100dvh` WebGL2 / Canvas worlds (Mode A):** Target **16.7ms (60fps)**. Keep backing buffers at sensible display caps (`min(DPR, 2)` × viewport box), pre-cache static substrates/starfields once offscreen, throttle/skip offscreen work when scrolled out of view (`IntersectionObserver`) or hidden (`visibilitychange`), and decouple lightweight pointer parallax from heavy pixel shaders. Never blindly multiply a `1280×800` live animated buffer by `3×` at DPR 2 (~147 MB per RGBA8 layer).
- **Standing static Canvas / 3D render-quality defaults (Mode B tuning labs & inspection views):** When building procedural shader/Canvas labs with explicit render-quality controls (absent explicit user override or verified hardware caps), default to **3× physical width and height** (**9× pixel area**), genuine **2× extra supersampling** of the primary rendered field into the backing store (never upscale a coarse intermediate grid), **Tent** final display filter, **SMAA off**, **MSAA off** (honestly labeled unavailable in Canvas 2D), and **zero temporal processing**. Expose Scale (`1x, 1.5x, 2x, 3x`), Extra SS, SMAA, MSAA, and live CSS/DPR/physical/backing-store telemetry honestly.

## 3. Tangible Motion Lifecycles and Compositing Diagnostics

- **Tangible cues & continuous reversal:** Express state through the depicted object itself—centered shared-SVG morphs (`+`↔`−`, play↔pause, sun↔moon), left-to-right drawn highlights/underlines, and continuous entry, exit, and rapid mid-flight reversal.
- **Beyond `@starting-style`:** Pair `@starting-style` entries with explicit exit lifecycles and set `inert` on outgoing controls during collapse.
- **Animated scroll takeover & retargeting:** Rapid next/prev triggers smoothly retarget from current visual offset to the latest destination without backwards indicator jumps; real `wheel`, touch, scrollbar, or scroll-key input immediately cancels programmatic scrolling and settlement timers.
- **Hydration & syntax hygiene:** Inspect fresh reloads through first paint + font settlement so animations never stall invisible at `opacity: 0`. Name explicit properties (`transform`, `opacity`, `clip-path`), avoid animating inherited root CSS variables every frame, never combine vendor pseudo-elements (`::-webkit-slider-thumb, ::-moz-range-thumb`), and honor `prefers-reduced-motion: reduce` across elements and `::backdrop`.
- **Material checks:** Audit background blur + tint translucency together; distinguish straight vs. premultiplied alpha across light, dark, and checker backdrops; verify continuous contrast on moving substrates.

## 4. Anti-Clipping Invariants & Extreme-State Sweep QA (Interactive Worlds)

Panned plates, full 3D orbits, and 2D-horizon composites often pass static `t = 0` checks and break immediately on drag, pan, or scroll:

- **Worst-case overscan + soft edge dissolve on moving plates:** Never rely on a shallow fixed inset (like `-3%`) on a `no-repeat` plate that translates, rotates, or zooms. Size overscan mathematically from worst-case transform bounds (`half-diagonal rotation expansion + max pan + zoom margin`) and feather perimeter alpha smoothly into the canvas ground so rectangular plate edges never clip diagonally across viewport corners.
- **3D ground shadow-catchers over 2D backdrops:** Guard shadow-map lookups against out-of-frustum coordinates (`shadeCoord` outside `[0, 1]^3` resolves lit rather than clamping depth into phantom sky shadows), and fade ground shadow-catcher alpha radially beyond the subject footprint and strictly below any painted 2D horizon across 360° orbit.
- **Multi-angle & `20 fps` sweep QA:** Never certify an interactive 3D, panned, or scroll scene from `t = 0` alone. Capture extreme states (**front, back, left, right, top, and max pan/zoom/scroll corners**) and inspect live orbit/pan/scroll playback at **`20 fps`** to catch plate-edge clipping, shadow-frustum sky streaks, horizon breaches, interpenetration, and low-contrast transition frames.
