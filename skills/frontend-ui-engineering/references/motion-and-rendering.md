# UI Motion, Illustrations, and Canvas Rendering

Load when planning or reviewing state transitions, animated scrolling/disclosures, expressive hero illustrations, custom shaders/materials, or Canvas/3D rendering quality.

## 1. Motion Hypothesis and Full-Lifecycle Craft

Before coding transitions, write a one-line motion hypothesis: *what idea makes this movement believable, what stays anchored, and how does it respond if interrupted mid-flight?* Keep frequent typing, toggles, and command execution immediate—motion should clarify continuity after the command registers, never block input.

Cover **entry, exit, and rapid reversal together** (testing normal speed, not only slow CSS inspection):
- **Do not rely on `@starting-style` alone:** It handles entry from `display: none` only; pair explicit exit transitions (`transition-behavior: allow-discrete` or WAAPI lifecycle management) and ensure outgoing focus/interaction is safe while closing.
- **Animated scroll takeover & retargeting:** In multi-chapter readers or anchored scrolling, rapid next/prev bursts must retarget smoothly from the current visual position toward the latest target (never rolling the active chapter pill backward to stale waypoints). Real manual `wheel`, `touchstart`, scrollbar drag, or scroll-key input must cancel programmatic animation and timers immediately so the user wins—native CSS `scroll-behavior: smooth` offers no cross-browser cancellation hook.
- **Collapsing-disclosure anchor drift:** When animated disclosures close above or beside an anchor target, settle or coordinate geometry before computing destination scroll offsets.
- **Fresh-load entry checks:** Verify entry animations from first paint on hard reload (not only warmed SPA replays) so late font loads or state hydration neither stall, flash unstyled content, nor restart mid-entry.
- **CSS performance & reduced motion:** Name explicit animated properties (`transform`, `opacity`) instead of `transition: all`. Avoid animating inherited custom properties on `<html>` / `:root` per frame—update local elements instead. Honor `@media (prefers-reduced-motion: reduce)` across elements AND `::backdrop`, settling live in-flight animations cleanly to usable visible end states (never leaving panels stuck at `opacity: 0`).
- **Slides & zooms:** Either stands alone cleanly; when combined, check frame clipping and mid-flight reversal without rounding corners solely to mask seam glitches.

## 2. Expressive Front-Page Illustrations

Favor interactive or purposefully revealed hero visuals whose behavior completes the illustration's conceptual idea—such as dragging a hydrophone tape spool, drawing a field margin mark, tracing a continuous route, or rippling an anchored wave—rather than generic opacity fades or recycled button hovers on static SVGs. Match pointer/drag interaction with accessible keyboard equivalents, ensure coarse-pointer usability, keep task controls uncluttered, and let stillness remain deliberate when motion adds noise.

## 3. Material, Compositing, and 3D Diagnostics

Use only when a custom surface material, transparent asset, or 3D scene looks wrong:
- **Translucency/backlighting fails:** Verify continuous underlying background transmission, tint, and blur together—a brighter border shimmer alone looks opaque.
- **Dissolving-pane seams:** Separate hairline rim strokes from broad opacity/tint tails and fade backdrop blur proportionally; add subtle stable dither only if shade banding appears.
- **Transparent export halos/dark edges:** Check straight vs. premultiplied alpha mismatch against light, dark, and checkerboard backdrops in the target compositor.
- **Stepped/stalled exported loops:** Inspect actual decoded distinct frame cadence rather than container metadata frame count.
- **Signal integrity:** Never fake live audio/data reactivity with disconnected looping animations, and keep silent hovers silent.
- **3D rest-anatomy first:** Match outer silhouette, negative space, projected thickness, and camera angle before animating rotation/deformation; do not disguise flat 2D card tilts as volumetric geometry.
- **Off-thread Canvas isolation:** If heavy Canvas rendering drops UI input responsiveness, isolate drawing in `OffscreenCanvas` / Worker (keeping a main-thread fallback) while syncing pointer signals, resize DPI, and async snapshots cleanly.

## 4. Standing Canvas / 3D Render-Quality Defaults

For bespoke Canvas 2D / WebGL / procedural shader renders whose pipeline supports resolution and filter controls, start from the user's standing crispness defaults (subject to explicit override or real hardware limits verified in preview):
- **Output buffer size:** **3× physical output width and height** (**9× pixel area**).
- **Extra supersampling:** **2× supersampling** above that in each dimension where supported.
- **Display filtering & AA:** **Tent** final display filter, **SMAA off**, **MSAA off**, and **zero temporal processing** (temporal SMAA softness is explicitly unwanted compared to crisp spatial oversampling).
- **Render-quality debug labs:** When diagnosing blur, shimmer, or aliasing complaints, expose independent controls for base canvas scale, extra supersampling, MSAA, and spatial SMAA alongside live readouts for CSS box size, `devicePixelRatio`, physical output pixels, and render-target backing dimensions—explicitly labeling unsupported hardware/browser combinations instead of showing dummy toggles.
