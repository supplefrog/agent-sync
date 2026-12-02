# UI Motion, Illustrations, and Canvas Rendering

Load when planning or reviewing interactive motion, animated scrolling/disclosures, expressive hero visuals, custom materials/shaders, or Canvas/3D rendering quality.

## 1. Tangible, Meaning-Driven Motion and Full Lifecycles

When motion earns its place, let the depicted object, mark, or symbol physically express what changed rather than adding generic fades across unrelated panels:

- **Tangible cues & continuous transitions:** Connect transitions cleanly across entry, exit, and rapid mid-flight reversal—centered shared-geometry icon morphs (`+`↔`−`, play↔pause, sun↔moon), left-to-right sweep/drawn underline highlights on authored emphasis marks (settled visibly by default or cleanly revealed without leaving offscreen captures blank), and cohesive theme/disclosure transitions. Keep typing and frequent commands instant.
- **Beyond `@starting-style`:** `@starting-style` only animates entry from `display: none`; pair explicit exit lifecycles and disable Tab into outgoing controls (`inert`) while closing.
- **Animated scroll takeover & retargeting:** Rapid next/prev commands retarget smoothly from the current visual offset to the latest destination without rolling indicators backward; real `wheel`, touch, scrollbar, or scroll-key input immediately cancels programmatic scrolling and settlement timers so user control wins. Settle collapsing disclosures before computing anchor targets.
- **Hydration & reduced motion:** Inspect fresh reloads from first paint through settlement so font/state hydration never stalls or restarts transitions. Name explicit properties (`transform`, `opacity`), never mutate inherited root CSS vars per frame, split vendor pseudo-element selectors into separate rules, and honor `prefers-reduced-motion: reduce` across elements and `::backdrop` (settling immediately to visible end states).
- **Combined slides & zooms:** Verify frame clipping and rapid reversal without adding arbitrary corner rounding to mask seams.

## 2. Expressive Front-Page Illustrations

Favor interactive visuals whose behavior completes the subject's idea (manipulating the depicted dial, timeline, diagram, or margin mark directly via both pointer and keyboard) rather than disconnected hover tilts. Keep task controls unobstructed, update touch/mobile hints accurately when drag behavior adapts on narrow screens, and let stillness remain deliberate when motion adds visual noise.

## 3. Material, Compositing, and 3D Diagnostics

Consult only when custom materials, exports, or 3D renders look off:
- **Organic atmospheric materiality:** Build procedural Canvas 2D / WebGL surfaces and centerpieces with multi-layered depth—organic veining or flow fields, directional oblique lighting with soft optical falloff, subtle specular edge rims, and fine micro-crystalline grain—rather than flat stripes or stark gradients.
- Verify continuous background transmission, tint, and blur together for translucency; separate hairline rims from broad dissolve fades/dither; check straight vs. premultiplied alpha across light, dark, and checker backdrops; verify decoded distinct frame cadence on loops; keep silent hovers free of unplanned audio; build accurate 3D rest geometry/depth before motion; isolate heavy drawing in `OffscreenCanvas` if input lags.

## 4. Standing Canvas / 3D Render-Quality Defaults

For bespoke Canvas 2D / WebGL / procedural shaders supporting quality controls, start from these crispness defaults (subject to explicit override or verified viewport limits):
- **Backing buffer:** **3× physical width and height** (**9× pixel area**) plus genuine **2× extra supersampling** of the primary rendered field into the backing store where supported (do not upscale a coarse low-res intermediate grid unless clearly capping for hard hardware limits).
- **Filter & anti-aliasing:** **Tent** final display filter, **SMAA off**, **MSAA off**, and **zero temporal processing** (crispness outranks temporal SMAA softness).
- **Debug telemetry labs:** When investigating blur/shimmer, expose independent controls (scale, extra supersampling, MSAA, spatial SMAA) with live CSS box size, DPR, physical pixels, and backing-store readouts, labeling unsupported paths honestly.
