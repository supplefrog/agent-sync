# Frontend Skill Benchmark & Regression Suite

This suite splits **offline craft regressions** (`loom`, `brine`) from **sparse real-world frontier development briefs** (`live-venue`, `own-photos`, `hear-it`, `maker-shop`, `afternoon-route`, `which-group-changed`, `bounded-repair`). All briefs in `evals.json` are public development anchors, never final promotion proof.

## Tracks

1. **`offline-regression` (`loom`, `brine`, plus legacy `notes` / `pier`):** Standalone offline HTML, system fonts, zero network requests, smoke-tested for state and layout by `check.cjs` (only these four names; run it from a folder with Playwright installed):
   ```sh
   node /path/to/check.cjs loom /path/to/pages /path/to/proofs
   ```
   It does not judge drawing or sound. Look at the captures, and run `ui_audio_probe.cjs` on `brine`.
2. **`frontier-dev` (`live-venue` through `bounded-repair`):** Short real-world briefs with zero artificial `data-testid` hooks and normal asset/font access. Serve statically over local HTTP and run neutral `ui_live_probe.cjs` (plus `ui_audio_probe.cjs` where a page makes sound with Web Audio; it cannot hear `<audio>` or `<video>` unless routed there, so play the recordings on `hear-it`). Never force a specific route in the test wrapper; let the skill route itself.
3. **`blind-ranking` (`glasshouse-walk` through `neon-signs`):** The one-sentence requests behind the current skill. Already used, so they are practice, not proof.
4. **Sealed Holdouts (for the next major rewrite; the v18 release used three unseen site requests and no analytical or repair task):** Before promoting one, mint 4 to 6 unseen sibling briefs (one spatial/task tool, one editorial/photo monograph, one craft/commerce store, one audio/software product, plus one analytical or incumbent repair) written outside the skill author's prompt. Retire any holdout once inspected.

## Fair Arm & Three-Ledger Judging Protocol

Run matched fresh contexts on the same model, effort, tooling, and verbatim prompt across at least **Strong No-Skill** (general coding tools + browser check, zero taste coaching) and the **Candidate Skill** (plus any external challenger). Cut any skill rule that fails to beat Strong No-Skill.

Keep three ledgers strictly separate and never average them into one composite score:
1. **Gate (automated pass/fail):** JS errors, broken assets, horizontal overflow (`1440`/`390`/`320` + 1.5x font), dead controls, and audio clips/pops. Never show probe telemetry or section counts to a taste judge.
2. **Opening Taste (blind cross-family, never self-judging):** Show ONLY the verbatim request and unlabeled desktop and phone openings (`telemetry.json` names the live probe's files; `check.cjs` writes `<brief>-<width>-open.png`) in both presentation orders, with zero skill prose or 10-point rubrics. No model has matched the person's picks well enough to promote a skill (73% at best on blurred openings, see [results.md](results.md)), so use models to find faults and a blind human ranking to decide. Offer the sites live as well as in stills: interaction and animation change the ranking.
3. **Use & Whole Visit:** Independently verify phone usability, actual main-action completion by operating it or by a passing `--flow` (the `action` picture is taken before the flow runs), and honest continuation (`inside`/`ending` only when multi-screen). Never penalize a focused single-screen workspace for lacking below-the-fold sections.
