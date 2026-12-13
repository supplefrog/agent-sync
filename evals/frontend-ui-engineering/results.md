# Frontend UI Engineering — Empirical Hillclimb & v10 Redesign

## Phase 1: Baseline audit & opt-in track (`9fa059f` → `daf5447`)

Pi GPT-6.3 Astra, `xhigh`, one fresh context per assignment, offline standalone HTML/CSS/JS, system fonts, zero external art. Starting skill: v8.1 (`L`, 3,944 words across 4 files). Empty-body control (`Y`, 91 words) saw host and skill metadata only.

Three blind image judges (Opus 5.5, Astra 6.3, Gemini 4 Neon, `xhigh`) saw randomized desktop, phone, and post-action sheets. All 517 automated probes passed.

| Brief | `Y` (Empty, 91w) | `L` (v8.1, 3,944w) | Challenger (`X`/`F`) | External mean (`Y` / `L` / Chal.) |
|---|---:|---:|---:|---|
| WhichAI adapted | 7.20 | 8.90 | 9.10 (`X`) | 6.60 / 8.65 / 8.90 |
| North Pier | 7.87 | 8.93 | 8.33 (`X`) | 7.35 / 8.70 / 7.95 |
| Field Loom (held out) | 8.20 | 7.73 | 9.27 (`X`) | 7.70 / 7.30 / 8.95 |
| Brine Time (held out) | 8.40 | 8.33 | 9.07 (`X`) | 7.90 / 7.95 / 8.70 |
| FENDA (confirm) | 9.03 | 8.23 | 8.47 (`F`) | 8.70 / 7.80 / 8.00 |

**Key Phase 1 signal:** `L` (3,944 words) lost to unguided Astra (`Y`) on 3 of 5 briefs (Field Loom, FENDA, and Opus on Brine Time). On the WhichAI desktop rematch against archived Fable 5.1 (`8.50` external mean), adding `t = 0` visible product proof (`M`, 1 `xhigh` session) jumped from `X` (`7.45`) to `8.30`, and commissioning 5 independent `max`-effort sessions (`H`, Tandem, 588KB) reached `9.10` (beating Fable 5.1 in all four external comparisons, including reversed-order head-to-head).

## Phase 2: Pareto decomposition & v10 redesign (promoted default)

Auditing all 57 Phase 1 pages and 30+ judge critiques separated **Astra's innate baseline** from **actual high-leverage gaps**:

- **Already strong unguided (`Y`):** Code-authored SVG/Canvas illustration, semantic `aria-*` (9/9), `:focus-visible` (9/9), fluid `clamp()` (9/9), zero JS errors, zero overflow, zero `axe-core` WCAG AA violations (9/9).
- **Empirically missed unguided (`Y`):** `prefers-reduced-motion` (1/9), `forced-colors` (0/9), pointer-vs-keyboard focus modality / zero mouse-click focus rings (0/9), and `@media (pointer: coarse)` 44×44px hit areas (0/9).
- **Instruction tax:** Loading 3,000–4,000 words of upfront reference prose degraded Astra on concrete briefs (`L` lost to `Y` on Field Loom, FENDA, and Mode B VX-40).
- **Workflow leverage vs. model budget:** Isolating a casting pass + per-concept fresh contexts unlocked almost all of Tandem's leap at standard `xhigh` (not `max`) and 4.5× smaller code size.

### Redesigned v10 architecture (`V` / `V2` → promoted `SKILL.md`)

- **~77% smaller Mode A upfront load:** `SKILL.md` (~940w) is self-contained for Mode A; `engineering-craft.md` is strictly skipped in Mode A unless debugging host CSS/themes/modals/DOM redraws; `physical-craft.md` (Canvas/WebGL2/3D/physics) and `media-and-parts.md` (rasters/GPT Images/libraries) load strictly on demand. Superseded `expressive-worlds.md` (1,220w) and the opt-in `against-the-grain.md` split were removed.
- **Exact 4-item universal floor in `SKILL.md` §3:** Verified AA contrast, bug-free `data-pointer-focus` mechanism (armed on `pointerdown`, cleared on next tick *and* immediate non-modifier `keydown`), `forced-colors` border/system-color state cues, `prefers-reduced-motion`, and non-distorting `>= 44×44px` coarse hit areas.
- **Unified Mode A engine + autonomous multi-concept casting workflow:** Scoped cliché-cluster rejection for open/template-prone briefs while deepening vivid domain anchors; visible `t = 0` product proof + real entry CTA/nav + everyday workspace UI; diegetic in-place transformation + aligned tabular comparisons; mobile fact preservation.

### Phase 2 blind external results (Opus 5.5 + fresh Gemini 4 Neon, `xhigh`, counterbalanced orders)

All 28 newly generated Phase 2 pages passed 100% of Playwright hard checks with **0 `axe-core` violations**. Across all 21 `V`/`V2` pages, `data-pointer-focus` and `forced-colors` hit **21/21 (100%)** (vs. `0/2` on `L` holdouts and `0/2` on `Y` holdouts).

| Panel | Brief Type | `Y` (Null) | `L` (v8.1) | `V` / `V2` | Reference / Notes |
|---|---|---:|---:|---:|---|
| **GrandV2** (WhichAI 5-way) | Open product ceiling | — | — | **`0V5` Foldwing: 9.20** (`8.9 / 9.5`) | Beat **Fable 5.1 (8.80)** unanimously (`+0.40`); matched `max` parent-directed **Tandem (9.25)** at `xhigh`, 130KB vs. 588KB, `axe=0` (vs. 1) |
| **Single0V2** (WhichAI 1-sess) | Matched ~16k single session | — | — | **`0V2`: 8.40** (`8.1 / 8.7`) | `+0.85` over `0V1` (`7.55`); `M` (single-brand Ditto) `8.80` |
| **PierV2** (North Pier) | Festival + door utility | 7.25 | **8.80** | **`1V`: 8.30** (`7.8 / 8.8`) | Beat `X` (`8.05`) and `Y` (`7.25`) unanimously |
| **ConfirmV2b** (FENDA) | Field print + comparison | 8.65 | 7.95 | **`4V2`: 8.90** (`8.6 / 9.2`) | **#1 unanimously** (`+0.95` over `L`, `+0.65` over `F`, `+0.25` over `Y`) |
| **Holdout 5** (Thornhallow, unseen Mode A) | Pomological plate + planner | 7.35 | **9.00** | **`5V`: 8.90** (`9.0 / 8.8`) | `+1.55` over `Y`; Opus #1 (`9.0`); led desktop (`7.7/8.0`), mobile spec preservation tightened in `V2` |
| **Holdout 6** (VX-40, unseen Mode B) | Hardware test workbench | 8.70 | 7.85 | **`6V`: 8.95** (`8.6 / 9.3`) | **#1 unanimously** (`+1.10` over `L`, `+0.25` over `Y`); skipped `physical-craft.md` cleanly |
| **Holdout 7** (Llythyren, unseen Mode A) | Letter-cutter's bench | 8.75 | 8.75 | **`7V2`: 8.15** (`7.9 / 8.4`) | Unconditional cliché-rejection caused departure from the brief's pinned-proof bench; §2.1 scoped to open/template briefs in final v10 |

**Honest limitations:** One draw per arm/brief (not statistical significance across repeated seeds); the final §2.1 scope-boundary tweak informed by Holdout 7 is a targeted boundary condition rather than a separate fourth holdout cycle.
