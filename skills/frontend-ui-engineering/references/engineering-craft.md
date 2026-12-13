# Frontend Engineering Craft and Stress Checks

Load as the primary track for Mode B (operational workbenches, dashboards, tuning labs) and Mode C (embedded host surfaces, bounded repairs). In Mode A, §3 of `SKILL.md` already covers the standalone floor—consult this file only when troubleshooting complex host CSS, dynamic light/dark themes, modals, or live DOM redraws.

## 0. Operational Density, Surface Hierarchy, and Embedded Cards (Mode B & C)

- **Incumbent identity boundary (Mode C):** In bounded repairs inside an existing product, preserve typography, palette tokens, spacing rhythm, and layout intact—missing `DESIGN.md` never authorizes redesigning or creating a design-system document.
- **Surface hierarchy WITH character:** Separate **reading** (clean editorial ground), **doing** (one tactile workspace surface with crisp semantic micro-icons, physical pressed/active elevation, and one deliberate focal anchor such as an accent edge rule), and **reference** (hairline dividers) instead of uniform 1px gray wireframes or scrubbed colorless controls.
- **Dense-yet-clean operational clarity (ban minimalism by amputation):** On workbenches and inspectors, keep all essential tools intact (live search input, aggregate summary KPIs, secondary technical identifiers/paths, live filter counts). Unify density with hairline dividers, shared control strips, `tabular-nums`, and unobstructed desktop chip bars.
- **Proportional space, measure & compact cards:** Never strand narrow prose inside a wide container leaving a dead empty right strip, or park a small label column beside short content creating a blank vertical gutter. Keep inline schematics inside embedded task cards compact enough that the primary submit CTA stays reachable within an ~800px desktop viewport, organize controls in natural workflow order, keep sibling buttons uniform per role, and follow `AGENTS.md`'s **Interactive Visual Controls** workflow (task-fit sliders/split wipe, scale presets `1x, 1.5x, 2x`, reset, copyable params; curves only for color/tone grading) when tuning visual choices.

## 1. CSS Cascade Ownership, Specificity, and Embedded Hosts

- **One CSS owner per selector & uniform sibling sizing:** Never split overrides across competing stylesheets, and avoid high-specificity resets like `#widget-root button { font: inherit }` overriding class-based compact/secondary buttons and making adjacent buttons mismatched in size. Keep sibling button heights, padding, and radii uniform per role.
- **Embedded `@layer` trap:** In embedded cards/widgets, **unlayered host CSS resets** (like `button { all: unset }`) **always beat `@layer` rules** regardless of specificity. Scope widget CSS cleanly under its root prefix outside `@layer` (or use Shadow DOM).

## 2. Theme-Adaptive Tokens, `color-scheme`, and Composited Contrast

- **Never hardcode hex in JS inline styles**, and verify every `var(--token)` exists on the real host stylesheet (undefined `var(--border)` silently falls back to harsh `currentColor`). Remember shadcn's host `--accent` is usually a neutral hover tint rather than a saturated brand color.
- **Sync `color-scheme` with `light-dark()`:** CSS `light-dark()` follows `color-scheme`, NOT `[data-theme="dark"]` classes. Always set `color-scheme: light` / `dark` cleanly when host theme toggles dynamically, alongside `color-mix(in srgb, var(--foreground) 8%, var(--background))` derived surfaces so dark↔light swaps never leave stale colors.
- **Composited WCAG AA checks:** Require **≥ 4.5:1** normal text—including labels and counts inside **filled accent buttons, active filter pills, small badges**, and **small colored text using your signature accent** (maintain a darker accessible `--accent-ink` token rather than setting small labels directly to a bright CTA fill; verify computed contrast programmatically rather than eyeballing saturated hues)—**≥ 3:1** large text (**≥ 18pt / 24px regular or ≥ 14pt / 18.67px bold**, not `18px` regular), and **≥ 3:1** UI boundaries and focus rings over actual **composited** backdrops in both themes. Never dim ancestor wrappers holding focus outlines.

## 3. Scoped Touch Sizing and Native `<select>` Chrome

- **No blanket `button { min-height: 2.75rem }`:** Keep desktop toolbar icons/chips crisp (`28–36px`) and ≥ 24×24px (WCAG 2.2 SC 2.5.8); expand interactive controls to `min-height: 44px; min-width: 44px` inside `@media (pointer: coarse)` across toolbars, disclosures, and actions. Use `16px` font-size on inputs/textareas to prevent mobile focus zoom.
- **Native `<select>` geometry:** Preserve native picker semantics, provide ample `padding-inline-end` for an authored `aria-hidden="true"` chevron, ensure no double arrow appears, and handle `@media (forced-colors: active)` cleanly.

## 4. Universal Pointer vs. Keyboard Focus Modality and Selector Traps

Browsers treat `<input>`, `<textarea>`, and `<select>` as `:focus-visible` on mouse clicks while omitting focus/Enter/Space behavior on custom `[role="button"]` elements:

- Track pointer-origin focus cleanly (`AbortController` cleanup):
  - **`pointerdown`:** Arm a boolean flag cleared on the next tick (`setTimeout(..., 0)`) and cleared immediately on any non-modifier `keydown`.
  - **`focusin`:** If armed, set `data-pointer-focus` on `event.target` (cleared on that element's `blur` or any non-modifier `keydown` such as `Tab`, arrows, `Enter`, `Space`, `Escape`). This avoids both the `click field A -> field B` blur race and clearing focus rings on programmatic `focus()` inside a click-opened dialog.
  - Give custom `[role="button"]` controls `tabindex="0"`, `aria-pressed`, and `Enter`/`Space` handling without page scrolling.
- **Transparent-outline `forced-colors` safeguard & selector hygiene:** Suppress visual outlines *only* on `[data-pointer-focus]` while keeping crisp `:focus-visible` / programmatic rings, caret, selection, and pressed states—and declare `@media (forced-colors: active) { ... outline: 2px solid Highlight !important; }` plus border/system-color state cues (never background fill alone). **Never combine vendor pseudo-elements** like `::-webkit-slider-thumb, ::-moz-range-thumb` in a single rule—Chromium drops the entire block on the unrecognized selector!

## 5. Typography Separation, Accessible State, and DOM Redraw Continuity

- Separate distinct typographic roles cleanly without leaking raw internal status/ID strings (`state=pending_v2`).
- Hide duplicated animated/crossfade label spans with `aria-hidden="true"` so only the active state announces cleanly.
- **Survive `render()` redraws cleanly:** Patch DOM in place or preserve active focus, caret `selectionStart`/`selectionEnd`, open disclosures, and scroll position rather than destroying focused inputs.
- **True modal focus containment & root-cause overflow:** Use `dialog.showModal()` (not `aria-modal="true"` on a `<div>`), explicitly save the opener trigger reference (not just `document.activeElement` in case of programmatic activation), and restore focus synchronously on close/`Escape` without leaving focus stranded on `<body>` behind `inert` or exit timers. Verify clipboard writes honestly (`try/catch` + `execCommand` return value) rather than announcing `Copied` on failure. Use `history.replaceState` cleanly without overwriting host fragments/state (`#...`), non-flashing async feedback on fast (<150ms) actions, and `min-width: 0` + local scrollers instead of masking horizontal overflow with `body { overflow-x: hidden }`.

## 6. Rendered Stress Checks (Verify in Headless Browser at Desktop, 390px Mobile, and 200% Zoom)

- **Focus-halo clearance in EVERY scroller:** Any local `overflow-x: auto` container (chip strips, sortable table wrappers, code blocks) clips outset `:focus-visible` outlines on first/last edge buttons unless you add matching inner padding or use `outline-offset: -2px` on edge controls.
- **No vertical/horizontal clipping on narrow viewports:** Check `documentElement.scrollWidth <= clientWidth` (not `innerWidth`), ensure preview/card stages grow naturally on `390px` mobile instead of clipping footers inside fixed-height frames, keep multi-item telemetry strips wrapping cleanly without orphaned truncated tiles, and verify mobile scrolled nav reachability without jump-on-repeat-tap.
- **Numeric, redraw & exit stability:** Keep `tabular-nums` on live tables/counters (`0 -> 1 -> many` without button width jitter), verify adjacent textarea label clearance, guard exit-time `inert`/focus safety on closing disclosures, and consider `@chenglou/pretext` for pre-render text measurement when needed.
