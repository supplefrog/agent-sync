# Expressive frontend regression briefs

Use these for changes to the **expressive** track, not as examples for designers to emulate. They are now public practice cases, not unseen tests. The first prompt is from the [WhichAI fork](https://github.com/supplefrog/which-ai/blob/0b8ad043000ed0e8d27d37296aa6585f5aa03a70/docs/benchmarks/gpt-6-2-astra/no-skills.prompt.txt), adapted to use offline files, a shared switcher and testable actions. Not leaderboard-comparable.

1. Give a fresh target-model session **one** prompt from `evals.json`, the assigned skill edition (or empty control), and a new output directory. Keep tools and effort matched: standalone offline HTML, original code, system fonts, browser inspection, no outside assets. The five notes pages are one portfolio. Separate source and judge contexts.
2. From a project with Playwright and Chrome (e.g. the WhichAI checkout) run:

   ```sh
   node /path/to/check.cjs notes /path/to/pages /path/to/proofs
   ```

   Use `notes` for `1/index.html` … `5/index.html`; `pier`, `loom`, or `brine` for a single `index.html`. Use separate proof directories per run. The script launches isolated contexts, blocks HTTP(S) resources, checks JS errors and page overflow at five sizes and exercises a state change and return at 1280 and 390. 640px is a reflow proxy, not browser zoom. Compare **every** failure, not just totals.
3. Shuffle anonymized opening, changed and phone screenshots across editions. Have independent blind judges assess distinctive composition (3), typographic and visual execution (3), communication and interaction (2), phone recomposition (2). Inspect the actual work: two different PNGs need not show a meaningful result. Check sound, motion, keyboard operation, contrast, local clipping and visual fidelity separately. Passing the smoke test is not a design score.
4. Freeze revisions before trying unrelated sealed briefs. Require no lost hard passes and improved blind preference on unseen work before replacing a working approach. Don't count devices, portfolio rows or repeated jury votes on the same renders as independent generations.
