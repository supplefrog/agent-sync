# Markdown lessons and offline readers

Use this contract when authoring standalone Markdown lessons, coursebooks, or self-contained offline HTML readers. Substitute the skill’s `scripts` directory for `S` and your output directory for `W`.

*(Reconstructing an operational **AI LABS** channel workflow rather than writing a teaching lesson? Use [ai-labs-workflow-extraction.md](ai-labs-workflow-extraction.md) instead.)*

## Editorial & cross-channel quality bar

- **Preserve distinct substance at proportional density:** Teach every distinct mechanism, numerical value, table/chart reading, worked example, speaker caveat, audience Q&A insight, and no-slide verbal explanation **once** in its strongest format. Cut filler and duplicate recap tables, never distinct claims or caveats.
- **Cross-check speech against visuals:** Read on-screen bullets, tables, axis directions, units, scales, and legends alongside speech to catch live spoken slips, reversed definitions, and slide-vs-speech contradictions.
- **Audit evidence & verify consequential claims:** Check what demos, polls, derivations, or experiments actually control for (missing control arms, baselines, confounds, unstated assumptions) and verify consequential domain claims or material updates against current primary sources.
- **Clean epistemic boundaries, zero boilerplate:** Keep *source presentation*, *direct corrections / design limits*, and *modern updates* distinct in prose or callouts. State genuine inferential or safety limits sharply once where they change understanding; never emit generic CYA disclaimers (*"for educational purposes only"*, *"as an AI"*).
- **Honest partial-channel provenance:** If any chapter relied on audio+stills or captions+stills instead of full video, include one plain-language closing sentence naming the channels used and any unrecovered motion or audio intervals.

## Author a Markdown file

- **Structure:** Use a single `#` title (0–1 per file in multi-file coursebooks, at least 1 across the set), distinct headings, and a blank line before every list.
- **Dense source timestamps:** Anchor every coherent passage (`<=10 min`), Q&A, no-slide explanation, and session tail with original source time ranges in inline code, e.g., `` `14:22–18:40` `` or `` `Day 1 01:40:15–01:45:40` ``. Identify the recording when covering multiple videos. Avoid overbroad umbrella ranges (`>10 min`); `--coverage` credits only their endpoints.
- **Epistemic callouts & citations:** Place corrections, design limits, and updates beside the claim using `> **Correction:**`, `> **Design limit:**`, `> **Modern update:**` (or `> [!CORRECTION]`, `> [!LIMIT]`, `> [!UPDATE]`). Match every inline citation `[1]` to a numbered entry (`- [1] [Title](https://example.org/)`) under `## Sources` or `## References`, renumbered consistently across chapters.
- **Zero pipeline leakage:** Keep local file paths (`C:\...`, `/Users/...`), clip-local offsets (`at 01:20 in the clip`), frame/packet counts (`extracted 12 frames`), and script names (`slice_clip.py`, `frame_sheet.py`, etc.) out of learner prose.
- **Figures:** Prefer matching PDF originals; capture the recording (`capture_frames.py`) for live annotations, cursor context, or states absent from slides. Verify labels, scales, axes, and legends at reading size. Preserve original bytes/credits; label added teaching diagrams clearly and link them as local `.svg` files (never paste raw inline `<svg>`). Keep figures inside the lesson directory with alt text and an italic caption explaining *what to notice*:

```markdown
![Two runs on the same axes](figures/runs.png)

*The curves separate only after the intervention. Source at `04:20`.*
```

- **Equations & retrieval checks:** Use Unicode or Presentation MathML (`<math>`) for equations, never raw `$...$` or `$$...$$` LaTeX, active HTML, or literal strikethrough. Place answers in collapsible disclosures (2–3 quick checks for short clips; deeper application problems for full lectures):

```markdown
<details markdown="1"><summary>Check your answer</summary>

Explain why the answer follows and where it would change.

</details>
```

## Verify and render

Run the deterministic linter before delivering Markdown or rendering HTML. Resolve all errors and review warnings (add `--coverage` and `--strict` for complete-recording lessons):

```text
python S/lint_lesson.py W/lesson.md
python S/lint_lesson.py W/lesson.md --coverage W/timeline.json --allow-gaps W/gaps.json --strict
```

For a self-contained offline HTML reader, use fresh output paths and set the BCP 47 language via `--lang` or frontmatter `lang:` (rendering needs `markdown`, `beautifulsoup4`, and `Pillow`; browser checks also need `websockets` and Chromium/Edge):

```text
python S/render_lesson.py W/lesson.md W/reader.html --lang en
python S/check_reader.py W/reader.html --output W/render-check
```

Inspect the rendered output for readable figures, equations, and tables, and resolve any browser-check failures before delivery.

## Maintenance

With the above dependencies and PyYAML, run `python -m unittest discover -s S -p "test_*.py"`. After changing media scripts, run `python S/test_portability_smoke.py CLIP.mp4 --duration SECONDS --output NEW_DIR` with an authorized bounded clip for an isolated end-to-end check.
