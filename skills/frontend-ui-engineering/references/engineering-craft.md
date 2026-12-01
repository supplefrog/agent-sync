# Frontend Engineering Craft and Stress Checks

Load when writing or debugging CSS, themes, embedded surfaces, focus modality, accessibility, state/DOM redraws, or responsive edge cases.

## 1. CSS Cascade Ownership and Embedded Host Isolation

- **One CSS owner per selector:** Never split competing overrides for the same button or card family across base styles, inline styles, and late utility overrides. Keep specificity predictable so primary/active state variants win cleanly over base control rules.
- **The embedded `@layer` trap:** In widgets or MCP cards mounted inside a host page, **unlayered host CSS resets** (like `button { all: unset; }` or global base rules) **always beat rules inside CSS `@layer`**, regardless of specificity. When embedding into a host shell: either isolate inside Shadow DOM, or scope all widget rules under one root ID/prefix cleanly *outside* `@layer` so specificity is deterministic.

## 2. Theme-Adaptive Tokens, Live Switching, and Composited Contrast

- **Never hardcode light/dark hex in JS inline styles**, and verify every `var(--token)` name exists on the real host stylesheet (an undefined `var(--border)` or `var(--color)` silently falls back to harsh `currentColor`!).
- **Derive tints cleanly:** Compute subtle panel surfaces, hovers, hairline borders, and badges dynamically from host variables using `color-mix(in srgb, var(--foreground) 8%, var(--background))` paired with `light-dark()` fallbacks.
- **Survive live Light↔Dark host switches:** When a host toggles theme classes or CSS variables at runtime, never cache computed hex strings or inline overrides from initial mount—recompute Canvas/SVG strokes on theme mutation or derive styling directly from live CSS custom properties.
- **Composited WCAG AA checks:** Target **≥ 4.5:1** for normal text, **≥ 3:1** for large text (**≥ 18pt / 24px regular or ≥ 14pt / 18.67px bold**—note `18px` regular is NOT large text), and **≥ 3:1** for interactive boundaries, focus rings, and pending/secondary status badges. Sample contrast against the **actual composited pixels** over gradients, textures, or translucency in both themes (especially muted captions). Never fade an ancestor wrapper holding focus outlines or buttons just to dim text.

## 3. Scoped Touch Sizing and Control Proportions

- **Never write blanket `button { min-height: 2.75rem }` rules:** Global tag sizing bloats compact desktop toolbars, copy icons, and disclosure chevrons. Keep desktop icon/chip controls crisp (`28–36px`), ensure ≥ 24×24 CSS px minimum spacing/target compliance (WCAG 2.2 SC 2.5.8), and apply generous `min-height: 44px; min-width: 44px` hit areas specifically inside `@media (pointer: coarse)` across toolbars, disclosures, and action controls—or via explicit primary-button classes.
- **Native `<select>` geometry:** Keep native `<select>` picker semantics unless custom search/rich options genuinely require a listbox. Leave adequate `padding-inline-end` so text never touches an authored SVG chevron (`aria-hidden="true"` inside a positioned wrapper), verify optical alignment at narrow widths, ensure `@media (forced-colors: active)` switches cleanly without hiding or doubling the indicator, and inspect closed state after mouse cancellation.

## 4. Universal Pointer vs. Keyboard Focus Modality

Browsers treat `<input>`, `<textarea>`, and `<select>` as always matching `:focus-visible` even on mouse clicks, while custom `[role="button"]` elements often lack consistent `:focus-visible` and keyboard activation. Enforce the standing zero-mouse-focus-ring preference consistently across ALL controls:

- Use a project focus primitive (e.g., React Aria `useFocusRing`) or a compact document-level modality tracker setting `data-input-modality="pointer" | "keyboard"` on `document.documentElement`:
  - **Capture `pointerdown` / `mousedown`:** Mark `"pointer"`; clear pointer flag on `blur` or microtask/zero-timeout when unrelated so subsequent programmatic `el.focus()` restores retain a visible keyboard ring.
  - **Capture `keydown`:** Ignore pure modifier keys (`Shift`, `Control`, `Alt`, `Meta`); switch to `"keyboard"` on navigation/activation keys (`Tab`, arrows, `Enter`, `Space`, `Escape`). Ensure custom `[role="button"]` controls also support `tabindex="0"` plus `Enter`/`Space` activation cleanly without scrolling or ghost rings.
  - **Single unified CSS focus rule & `forced-colors` safety:** Bind focus-outline suppression strictly to `[data-input-modality="pointer"] :focus { outline: none; box-shadow: none; }` (or `:focus-visible` where safe), show one crisp high-contrast `2px solid var(--focus-ring)` outline during keyboard modality across native AND custom controls, and add an unconditional `@media (forced-colors: active)` override with high enough specificity to beat `#id` buttons and textareas (`outline: 2px solid Highlight !important;`).
  - Always clean up global listeners (`AbortController`) on unmount.

## 5. Typography Separation, Uniform Chrome, and Human Copy

- Separate body prose, active prompt questions (consistent typography whether in teaching or practice mode), compact interactive controls, and secondary metadata through distinct scale, weight, measure, and vertical rhythm.
- Keep collapsible disclosures visually unified across sibling sections (matching chevron morphs, headers, and spacing).
- Never render raw internal status enums, schema keys, or concatenated state/ID strings in visible labels (`pending_v2 | id=card_4`). Associate field errors explicitly with inputs, preserve user typing, and state concrete recovery actions visibly (never hide critical feedback inside hover tooltips or fleeting toasts).

## 6. DOM Redraw Continuity, State Ownership, and Safe Modals

- **Survive full `render()` redraws:** Never wipe and recreate a subtree containing a focused `<textarea>`, active text caret, open `<details>`, or scrolled container without patching in place or explicitly restoring focus, `selectionStart`/`selectionEnd`, open state, and scroll offset (marking programmatic restore as keyboard-visible if appropriate).
- **Resilient async & URL state:** Narrow state ownership (`local` -> `lifted` -> `context` -> `URL` -> `server cache`). Use `history.replaceState` for local filter/reading state so browser Back stays clean; verify external `#hash` links and Back/Forward restoration stay synced with rendered state. Avoid spinner/width flashes on fast (<150ms) async actions.
- **True modal focus containment:** Open modals with native `dialog.showModal()` (or a focus-trapping primitive) and restore focus cleanly on Escape/close; `open` or `aria-modal="true"` on a `<div>` does not trap keyboard Tab.
- **Fix overflow at its cause:** Use `min-width: 0` on flex/grid children, wrapping control rows, and local horizontal scrollers for wide code/tables—never mask horizontal breakage with `body { overflow-x: hidden }`.

## 7. Rendered Stress Checks (Test in Playwright at Desktop, 390px, and 200% Zoom)

Check these recurring failure points interactively at the real scrolled position—not just at `y = 0`:
- **Focus-halo clipping inside scrollers:** Local `overflow-x: auto` chip bars or nested boxes clipping `outline-offset` at the first/last item; give scrollers slight padding matching the focus halo.
- **Adjacent label collisions:** Thick textarea/input focus rings colliding visually with tight floating/neighbor labels.
- **`scrollWidth` vs. `clientWidth` & scrollbars:** Measure `document.documentElement.scrollWidth <= clientWidth` (not `window.innerWidth`, which ignores desktop scrollbar gutters).
- **Mobile scrolled navigation & repeat taps:** Verify sticky/mobile chapter menus work from middle and bottom scroll positions at 390px without landing offscreen; re-clicking an already active nav/tab item must not unexpectedly jump scroll.
- **Numeric & content stability:** Use `font-variant-numeric: tabular-nums` on changing counters/tables, check `0 -> 1 -> many` item transitions and very long strings so anchored buttons don't jitter horizontally.
- **Exit focus safety:** During animated disclosure/panel closes, immediately disallow Tab into hidden outgoing controls and ensure active focus moves cleanly before collapse finishes.
- **Pre-render text measurement:** Consider `@chenglou/pretext` for virtualized feeds/chat or wrapping text around bespoke canvas shapes before rendering.
