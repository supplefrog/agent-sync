# Cook Loop, Design Selection, and Independent Critique

Load for multi-round visual iteration, strict reference matching, ambitious 3D/motion builds, or `/cook` runs. Skip `cook/` ledger scaffolding for single-turn concepts or bounded repairs, keeping only the browser proof habits.

## 1. State Files & Resume Protocol

Store autonomous run state in `cook/` at the project root so compactions and handoffs resume without rework:

| Path | Holds |
|---|---|
| `cook/BRIEF.md` | Target, stack, per-dimension bar, time budget, rules, hardware, deliverable, permissions. |
| `cook/SHOTS.md` | Fixed camera or viewport+state presets (`S01..`), what each reference contributes, watch-outs. |
| `cook/MOTION.md` | Frame-by-frame timings, easings, and trajectories when rebuilding reference motion. |
| `cook/ROUNDS.md` | Ledger: autonomous decisions, verbatim user feedback inbox (`open` vs. proof path), measured stats, calibrated critic medians, best-so-far commit/round. |
| `cook/refs/` | References numbered `R01`, `R02` (images/screens) and `V01`, `V02` (videos). |
| `cook/stills/rNN/`, `cook/compare/rNN/` | Round renders and reference-left / render-right pairs. |

If `cook/BRIEF.md` exists and is unshipped, read `BRIEF.md`, `SHOTS.md`, and the last two `ROUNDS.md` entries before acting. Archive completed runs to `cook-archive/<date>/`.

## 2. Single-Message Intake (Once)

For open `/cook` requests, ask every unresolved question in **one numbered message with clear defaults**: target & stack, reference handling (close recreation vs. own style at equal quality), per-dimension bar, time floor vs. hard cap, hard rules/asset stance, deliverable spec, hardware/GPU, quota pacing, and download/push permissions. Skip answered items. Write `cook/BRIEF.md` concisely in the user's words (omit irrelevant blanket bans—stray restrictions can unintentionally cripple builds). After intake, decide autonomously, log choices in `cook/ROUNDS.md`, and never stall until a gate applies.

## 3. Pre-Round-1 Design Selection: Unified Visual Board & Two-Pass Planner

When visual direction is open:

1. **Clarify material choices only:** Audience, core action, and intended feel.
2. **Show real references first with provenance:** Search real products via Inspo MCP (when configured), curated libraries (e.g., Mobbin), or live sites, and capture desktop (`1280×800`) + phone (`390×844`) views using a CLI/preview browser (`agent-browser` when installed, Playwright, or shared preview). Present the real screen/clip, name the source tool/URL, and call out exact elements worth keeping.
3. **Combine real picks & generated art on ONE visual board:** Keep zero hard wall between retrieved UI and generated visuals. For unsettled art directions, run **Pass 1 of the Two-Pass Planner**: draft a focused visual brief (real copy, directional light, medium harmony), generate mockups via `AGENTS.md`'s central image route, download them locally, and show them alongside real picks for cherry-picking.
4. **Test variations in context -> compare 3 layouts -> Pass 2 Build Plan:** Drop picks into a steady rough page with real content so component, headline, typographic, or art variants can be toggled in place. Next show **3 comparable full-page layouts** (identical content and primary action, openable at desktop and phone). Once chosen/combined, run **Pass 2**: inspect the actual approved image and derive responsive layouts, interaction states, and reviewer assertions before coding. **Lock the static page before starting motion rounds.**

## 4. Target, Shot List, Per-Dimension Bar & Calibration

- **References set the floor:** Inspect every reference at full size first. Bind each `cook/SHOTS.md` entry (`Shot | Ref | Shows | Camera / Viewport+State | Take from it | Watch for`) to an immutable camera or viewport+state preset in code.
- **Score every dimension per shot separately:** `Composition / Layout`, `Light / Contrast`, `Color`, `Materials / Typography`, `Detail (near & far)`, and `Motion / Interaction` (map cleanly for UI). Set a stretch bar (`99.9%` similarity for stills; `>= 9/10` video against `~8.5/10` references) so weak dimensions cannot hide inside averages.
- **Measured vs. Eyeballed:** Label every logged number explicitly; write `not measured` if skipped. Pair human/critic scores with real checks:
  - *4×4 HSV grid color delta* (catches "too grey" saturation/brightness drift per region before review):
    ```python
    from PIL import Image; import numpy as np, sys
    def cells(p, g=4):
        a = np.asarray(Image.open(p).convert("RGB").resize((256, 144)).convert("HSV"), float) / 255.0
        return np.array([(a[y*36:(y+1)*36, x*64:(x+1)*64, 1].mean(), a[y*36:(y+1)*36, x*64:(x+1)*64, 2].mean()) for y in range(g) for x in range(g)])
    d = cells(sys.argv[2]) - cells(sys.argv[1])
    for k, i in (("sat", 0), ("val", 1)):
        print(f"{k}: mean {d[:,i].mean():+.3f}, worst {d[np.abs(d[:,i]).argmax(),i]:+.3f}")
    ```
  - *Real browser user journeys:* Run full tasks at desktop (`1280×800`), phone (`390×844`), and `200%` zoom—keyboard navigation, error recovery, reload persistence, focus rings, and `prefers-reduced-motion: reduce`.
  - *Render telemetry:* Frame time (`ms`), offline seconds per frame, sub-frame counts.
- **Calibration & blind pair test:** Models over-score themselves. Log any user estimate gap as a fixed calibration offset and subtract it from all subsequent critic medians. Run blind pair checks (*"Which image was rendered in code, and why?"*) to expose synthetic tells.

## 5. Harness, Multi-Model Zero-Context Critics, Gate & Ship

- **Harness before Round 1:** Shot presets, still/clip capturer, `node <skill>/scripts/side-by-side.mjs --out cook/compare/rNN/all.jpg cook/refs/R01.png cook/stills/rNN/S01.png ...`, color-delta script, and contact-sheet script.
- **Round discipline:** Prioritize (1) open user feedback inbox first, (2) lowest calibrated dimension in weakest shot, (3) far/edge detail. Favor **depth over breadth** (polish one shot/element cleanly before expanding) and parallelize independent modules under one integrator. Commit locally on every runnable, non-regressing round; update `Best so far` or revert regressions.
- **Independent Multi-Model Critics:** Spawn **at least two fresh zero-context reviewers on different authorized models** from central `AGENTS.md` preferences at `xhigh` reasoning (or equivalent; log if only one model is eligible). Supply ONLY side-by-side images + rubric (+ live URL for interactive UI)—never code, history, or your own score (log yours, never let it decide). Take per-dimension medians (add a 3rd critic if divergence `> 10` pts or `> 1.0/10`) and apply calibration.
  - *Still critic:* `Strict art director: left is reference, right is render. Score 0-100 per shot on composition, light, color, materials, detail (near & far) vs. [99]. Name top 3 concrete gaps (region, flaw, fix) + single weakest area.`
  - *Motion critic:* `Strict film editor: rate 1-10 vs. [8.5] refs on first frame, composition, light, color, motion/transitions, pacing. Name 5 weakest timecoded moments with exact fixes.`
- **Gate & Ship:** Share side-by-side stills, diffs, calibrated scores, measured metrics, and next focus after every round without stalling, **never running expensive final exports before user approval** and never hitting `100%` of a quota window. Before shipping, smoke-test `3-5 s` at final encode settings, cache frames to disk, inspect output via `ffprobe` + frame 1 + contact sheet, credit external assets/audio cleanly, omit third-party ref clip names from public files, and scan secrets with `git grep -nIE "(sk-[A-Za-z0-9]|api[_-]?key|secret|token|BEGIN [A-Z ]*PRIVATE KEY)"`.
