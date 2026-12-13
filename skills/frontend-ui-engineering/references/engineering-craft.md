# Operational Workbench & Embedded Engineering Craft (Mode B & C Only)

Load **only** for Mode B (operational workbenches, dashboards, tuning labs) and Mode C (embedded host surfaces, bounded repairs). Mode A expressive sites, flagship apps, and tactile instruments do **not** need this file.

## 1. Operational Density, Surface Hierarchy, and Boundaries

- **Incumbent identity boundary (Mode C):** In bounded repairs inside an existing product, preserve incumbent typography, palette tokens, spacing rhythm, and layout intact—missing `DESIGN.md` never authorizes redesigning or inventing a design-system doc.
- **Surface hierarchy with character:** Separate **reading** (clean editorial ground), **doing** (tactile active workspace surface with crisp semantic micro-icons, clear pressed/active elevation, and one focal accent edge), and **reference** (hairline dividers) rather than flat 1px gray wireframes.
- **Dense-yet-clean operational clarity (ban minimalism by amputation):** Keep every essential workbench tool intact (live search, aggregate summary KPIs, secondary technical identifiers/paths, live filter counts). Unify density with hairline dividers, shared control strips, `tabular-nums`, and unobstructed desktop chip bars.
- **Proportional space & task-fit tuning:** Never strand narrow prose inside a wide container leaving a dead right strip. Keep embedded schematics compact enough that the primary action stays reachable within an ~800px desktop viewport, organize controls in natural workflow order, keep sibling buttons uniform per role, and follow `AGENTS.md`'s **Interactive Visual Controls** workflow (task-fit sliders/split wipe, scale presets `1x, 1.5x, 2x`, reset, copyable params; curves only for actual color/tone grading).

## 2. Host CSS Cascade, Dynamic Themes, and Contrast Integrity

- **One CSS owner per selector:** Avoid competing overrides or broad resets (`#widget-root button { font: inherit }`) that make adjacent sibling buttons mismatched in height, padding, or radius.
- **Embedded `@layer` trap:** In embedded widgets/cards, unlayered host resets (`button { all: unset }`) always beat `@layer` rules regardless of specificity. Scope widget CSS cleanly under its root prefix outside `@layer` (or isolate via Shadow DOM).
- **Theme-adaptive tokens & `color-scheme`:** Never hardcode hex colors inside JS inline styles when inheriting a host theme, and verify every `var(--token)` actually exists on the host stylesheet (remember shadcn's `--accent` is usually a neutral hover tint). CSS `light-dark()` follows `color-scheme`, not `[data-theme="dark"]` classes—always sync `color-scheme: light` / `dark` on dynamic theme swaps alongside `color-mix(in srgb, var(--foreground) 8%, var(--background))` derived surfaces.
- **Verified composited readability:** Ensure clean legible contrast across both light and dark themes—especially labels inside filled accent buttons, active filter pills, small badges, and colored accents (use a darker `--accent-ink` token when a bright fill lacks readability on light grounds). Never combine vendor pseudo-elements (`::-webkit-slider-thumb, ::-moz-range-thumb`) in one CSS rule, as Chromium drops the whole block.

## 3. DOM Stability, Modals, and Overflow Hygiene

- **Survive `render()` redraws cleanly:** Patch DOM in place or preserve active focus, caret `selectionStart`/`selectionEnd`, open disclosures, and scroll position instead of destroying focused inputs on re-render.
- **Clean dialogs & state:** Use native `dialog.showModal()`, restore focus cleanly on close/`Escape`, verify clipboard writes honestly (`try/catch`), preserve host URL fragments when calling `history.replaceState`, and avoid flashing loaders on fast (<150ms) actions.
- **Root-cause overflow & mobile stability:** Fix overflow structurally with `min-width: 0`, wrapping, or local `overflow-x: auto` scrollers (never mask bugs with `body { overflow-x: hidden }`). Verify `documentElement.scrollWidth <= clientWidth` across desktop, `390px` mobile, and narrow split panes, keep `tabular-nums` on live tables/counters so buttons never jitter in width, and give native `<select>` elements ample `padding-inline-end` for authored chevrons without double arrows.
