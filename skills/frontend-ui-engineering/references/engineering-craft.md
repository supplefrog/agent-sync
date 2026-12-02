# Frontend Engineering Craft and Stress Checks

Load when writing or debugging CSS cascades, host theming, focus modality, accessibility, DOM redraws, or responsive layout stress cases.

## 1. CSS Cascade Ownership, Specificity, and Embedded Hosts

- **One CSS owner per selector & uniform sibling sizing:** Never split overrides across competing stylesheets, and avoid high-specificity resets like `#widget-root button { font: inherit }` overriding class-based compact/secondary buttons and making adjacent buttons mismatched in size. Keep sibling button heights, padding, and radii uniform per role.
- **Embedded `@layer` trap:** In embedded cards/widgets, **unlayered host CSS resets** (like `button { all: unset }`) **always beat `@layer` rules** regardless of specificity. Scope widget CSS cleanly under its root prefix outside `@layer` (or use Shadow DOM).

## 2. Theme-Adaptive Tokens, `color-scheme`, and Composited Contrast

- **Never hardcode hex in JS inline styles**, and verify every `var(--token)` exists on the real host stylesheet (undefined `var(--border)` silently falls back to harsh `currentColor`). Remember shadcn's host `--accent` is usually a neutral hover tint rather than a saturated brand color.
- **Sync `color-scheme` with `light-dark()`:** CSS `light-dark()` follows `color-scheme`, NOT `[data-theme="dark"]` classes. Always set `color-scheme: light` / `dark` cleanly when host theme toggles dynamically, alongside `color-mix(in srgb, var(--foreground) 8%, var(--background))` derived surfaces so dark↔light swaps never leave stale colors.
- **Composited WCAG AA checks:** Require **≥ 4.5:1** normal text, **≥ 3:1** large text (**≥ 18pt / 24px regular or ≥ 14pt / 18.67px bold** — `18px` regular is NOT large text), and **≥ 3:1** UI boundaries, focus rings, and secondary/pending badges—measured over actual **composited** backdrops in both themes. Never dim ancestor wrappers holding focus outlines.

## 3. Scoped Touch Sizing and Native `<select>` Chrome

- **No blanket `button { min-height: 2.75rem }`:** Keep desktop toolbar icons/chips crisp (`28–36px`) and ≥ 24×24px (WCAG 2.2 SC 2.5.8); expand interactive controls to `min-height: 44px; min-width: 44px` inside `@media (pointer: coarse)` across toolbars, disclosures, and actions. Use `16px` font-size on inputs/textareas to prevent mobile focus zoom.
- **Native `<select>` geometry:** Preserve native picker semantics, provide ample `padding-inline-end` for an authored `aria-hidden="true"` chevron, ensure no double arrow appears, and handle `@media (forced-colors: active)` cleanly.

## 4. Universal Pointer vs. Keyboard Focus Modality and Selector Traps

Browsers treat `<input>`, `<textarea>`, and `<select>` as `:focus-visible` on mouse clicks while omitting focus/Enter/Space behavior on custom `[role="button"]` elements:

- Track document-level `data-input-modality="pointer" | "keyboard"` (`AbortController` cleanup):
  - **`pointerdown`/`mousedown`:** Set `"pointer"`; clear pointer state on `blur`/zero-timeout so subsequent programmatic `focus()` retains a visible focus ring.
  - **`keydown`:** Ignore modifier keys (`Shift`, `Control`, `Alt`, `Meta`); switch to `"keyboard"` on `Tab`, arrows, `Enter`, `Space`, `Escape`. Give custom `[role="button"]` controls `tabindex="0"`, `aria-pressed`, and `Enter`/`Space` handling without page scrolling.
- **Transparent-outline `forced-colors` safeguard & selector hygiene:** Suppress focus visually only under pointer modality while keeping `outline: 2px solid transparent` on controls where appropriate—or declare `@media (forced-colors: active) { ... outline: 2px solid Highlight !important; }` beating `#id` rules on textareas and buttons. **Never combine vendor pseudo-elements** like `::-webkit-slider-thumb, ::-moz-range-thumb` in a single rule—Chromium drops the entire block on the unrecognized selector!

## 5. Typography Separation, Accessible State, and DOM Redraw Continuity

- Separate eyebrows, tabular metadata, controls, body prose, and active prompts into distinct typographic roles (via scale, weight, and rhythm) without leaking raw internal status/ID strings (`state=pending_v2`).
- Hide duplicated animated/crossfade label spans with `aria-hidden="true"` so only the active state announces cleanly.
- **Survive `render()` redraws cleanly:** Patch DOM in place or preserve active focus, caret `selectionStart`/`selectionEnd`, open disclosures, and scroll position rather than destroying focused inputs.
- **True modal focus containment & root-cause overflow:** Use `dialog.showModal()` (not `aria-modal="true"` on a `<div>`) and restore focus to the triggering element synchronously on close/`Escape` (never strand focus on `<body>` behind an `inert` attribute or delayed exit timer). Use `history.replaceState` for local filter/reading state, non-flashing async feedback on fast (<150ms) actions, and `min-width: 0` + local scrollers instead of masking horizontal overflow with `body { overflow-x: hidden }`.

## 6. Rendered Stress Checks (Desktop, 390px Mobile, 200% Zoom)

Check focus-halo clipping (`padding` on `overflow-x: auto` chip bars), adjacent textarea label collisions, `documentElement.scrollWidth <= clientWidth` (not `innerWidth`), mobile mid/bottom nav reachability, repeat nav clicks not jumping scroll, `tabular-nums` column stability (`0 -> 1 -> many`), exit-time `inert` focus safety on closing disclosures, and `@chenglou/pretext` for pre-render text layout when needed.
