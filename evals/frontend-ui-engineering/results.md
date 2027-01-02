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

## Phase 3: Model-psychology expedition & v11 redesign (zero-Astra external jury)

Forensic scanning across all 84 historical GPT-6.3 Astra builds revealed extreme under-utilization of its true browser ceiling: `webgl2` **0/84 (0.0%)**, `rAF` **3/84 (3.6%)**, `pointermove` **2/84 (2.4%)**, `drag` **1/84 (1.2%)**. All Phase 3 evaluations used a strict **zero-Astra external blind jury** (`claude-opus-5-5 xhigh` + fresh `gemini-4-neon xhigh`, counterbalanced orders) plus a real-GPU live interaction harness (`RTX 3060`, `--enable-webgl --ignore-gpu-blocklist`, 6-state live filmstrip: open, hover sweep, drag, primary action, deep state, `1:1` crop + `390×844` mobile).

### Psychological attractor map & Pass 1–2 edge probes

1. **Basin 1 (Static Printmaker Default):** Warm cream paper, Georgia serif, 50/50 split, frozen Canvas2D spot art (`ambientDelta: 0`), binary toggles/enquiry modals.
2. **Basin 2 (Decorative Mystic Void / Ocean Moodboard):** Pushing Astra out of Basin 1 without structural UX exile caused **4/4 Pass 1 Arena A builds** (`Drift`, `Murmur`, `Undertone`, `Lumen`) to collapse into dark voids with a giant glowing centerpiece behind 5 radial ocean/low-tide/`0:24` audio cards and non-colliding drags. Naming & exiling Basin 1 (`A-P1`, `xhigh`, `8.15`) beat unchained `thinking: max` (`A-P5`, `7.05`) by `+1.10`.
3. **True Outer Weight Edge (`Calibre`, `Optik v2`, `forma S–16 v2` — 136–146 FPS, 0 errors):** Explicitly exiling *both* basins and tying WebGL2/physics directly to user work + running an external adversarial Pass 2 critique won **3/3 unanimously** on the blind zero-Astra `EdgeP2` jury:

| EdgeP2 Pair | Winner (Unanimous 2–0) | Opus 5.5 (`xhigh`) | Fresh Neon (`xhigh`) | Combined Mean | Lift |
|---|---|---:|---:|---:|---:|
| **Pair 1 (App)** | `Calibre` (Two-Basin Exile + WebGL2 refractive loupe in 3-pane watch studio) vs Pass 1 #1 `Drift` | **8.5** vs 6.5 | **9.4** vs 6.2 | **8.95** vs 6.35 | **`+2.60`** |
| **Pair 2 (Optics)** | `Optik v2` (3 SDFs, draggable light arc, 1.34M px Snell's-law RGB ray-trace cutaway) vs `v1` | **8.5** vs 6.5 | **9.5** vs 8.2 | **9.00** vs 7.35 | **`+1.65`** |
| **Pair 3 (Synth)** | `forma S–16 v2` (pluckable verlet cables, live OLED ADSR drag, LED bounce, CV pulses) vs `v1` | **8.0** vs 6.5 | **9.2** vs 7.6 | **8.60** vs 7.05 | **`+1.55`** |

### Controlled head-to-head blind validation: v11 vs v10 (unseen prompts, matched `xhigh`)

`v11` strips compliance/a11y boilerplate (`prefers-reduced-motion`, `forced-colors`, `data-pointer-focus`, `44px` coarse-target rituals) out of `SKILL.md` (keeping Mode B/C engineering hygiene isolated in `engineering-craft.md`), installs explicit Two-Basin + generic SaaS/hardware-trope exile, mandates functional GPU/physics engine-as-tool craft, and requires a real-GPU 6-state inspection + Pass 2 escalation loop. Tested live on two fresh unseen prompts at matched `thinking: "xhigh"` (word-for-word identical prompts, zero extra hints):

| Unseen Prompt (`xhigh`) | `v10` (Baseline) | `v11` (Shipped) | Lift | Telemetry & Routing Shift |
|---|---:|---:|---:|---|
| **Prompt 8 — `Trellis` (Flagship App)** | **7.20** (`6.8 / 7.6`, **2 blocking**) | **8.50** (`8.0 / 9.0`, **0 blocking**) | **`+1.30` (2–0)** | `v10` loaded all 4 files, fell into static `0:24` ocean FigJam (`hoverDelta: 0`, drop z-order bug, 0 WebGL/physics); `v11` skipped `engineering-craft.md`, shipped 24-card multi-view research studio + WebGL2 loupe + slot-reordering drag (`hoverDelta: 101.8k`, 145 FPS) |
| **Prompt 9 — `Kestrel One` (Instrument Showcase)** | **7.00** (`7.0 / 7.0`, **3 blocking**) | **9.00** (`8.5 / 9.5`, **0 blocking**) | **`+2.00` (2–0)** | `v10` loaded all 4 files, fell into Basin 1 cream tongue drum (`ambient: 0`, `hover: 3.6k`, drag selected text); `v11` loaded only `SKILL.md` + `physical-craft.md`, shipped 58.8 KB 145 FPS WebGL2 + Web Audio twin-reel tape synth + refractive inspect loupe + bespoke portrait mobile hardware (`hoverDelta: 117.7k`, **32.5×**) |
| **Unseen Mean** | **7.10** (`5` blocking) | **8.75** (`0` blocking) | **`+1.65` (4–0)** | `webgl2` & `physics`: **`0/2 → 2/2 (100%)`** at standard `xhigh`, **145 FPS, 0 errors** |

Final `v11` commit incorporates two targeted non-blocking polish tweaks flagged independently by both blind judges (keep complete launch/spec/CTA paths alongside playable showcase heroes + surface the functional GPU engine immediately in opening app views, and diversify material examples beyond orange/aluminum hardware and dark-purple SaaS chrome).

## Phase 4: real pictures, one opening, blind human ranking (v18)

Earlier phases were scored by models. This one was ranked blind by the person who uses the skill, on unlabeled, shuffled sites. Challenger: Leonxlnx's Taste Skill V3. Every row is one build per arm.

| Version | Builder | Against Taste V3 | Against no skill |
|---|---|---|---|
| v15: three openings, builder picks one | Astra `high` | 1 of 3 | not run |
| v16: one picture, repaired twice before any words | Astra `high` | 2 of 3, one tie | not run |
| v16 | Opus `high` | 3 of 3, but Taste V3 was built by Astra | not run |
| v17: v16 plus a shared picture tool | Opus `high` | **3 of 3**, same builder | **2 of 3** |

- **v18 is v17 without the picture tool, plus two rules from that ranking.** The tool went unused in 3 of 3 builds. The added rules (one invented, playable animation; one control per choice) have not been through a ranking of their own, and neither have the routing, license, single-screen and checking lines added in final review.
- **The loss to no skill (`neon-signs`)** was called neater overall. Ours had the animation the person liked best and offered the same color choice twice.
- **Models cannot replace the ranking.** Asked which of two blurred openings speaks its subject's world more strongly, over 49 pairs the person had already judged, two runs each: Neon 36 and 35, Opus 34 and 35, Astra 23 and 21. Where both Opus and Neon runs all agreed they were still wrong on 7 of 35. Many pairs share a request, so treat these as rough. Simple pixel measures matched 16 to 31 of 49.
- **What was cut and why:** the editorial guide, lookbook and parts list, palette sampler and font picker were absent or unused in the builds that won.
- **Limits:** websites only, no extension, dashboard or repair task; nine requests, one person's taste, one build each. Two requests in the last round had small hints about authorship in the chat before ranking; the person said they had not read them.
