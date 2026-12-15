# Markdown lessons and offline readers

Use the teaching checks in [SKILL.md](../SKILL.md) for content. These additional checks cover files. Substitute the skill's `scripts` directory for `S` and your output directory for `W`.

## Author a Markdown file

- Use a single `#` title and distinct headings. Leave a blank line before lists. Put source times in inline code, e.g. `14:22` or `01:40:15–01:41:40`. Identify which recording each time belongs to.
- Place corrections, design limits and updates beside the claim. The reader styles blockquotes starting with `> **Correction:**`, `> **Design limit:**` or `> **Modern update:**`. Match each external citation `[1]` to an entry like `- [1] [Title](https://example.org/)` under `## Sources` or `## References`. Renumber consistently across chapters.
- For figures, prefer a matching PDF original. Capture the recording for live annotations, actions or changes. Check labels, scales, axes and legends at reading size. Preserve original bytes and credits. Identify added diagrams. Place each local image or static SVG beside its explanation with alt text and an italic caption explaining what to notice.

```markdown
![Two runs on the same axes](figures/runs.png)

*The curves separate only after the intervention. Source at `04:20`.*
```

- Use Unicode or Presentation MathML (`<math>`) for equations. Avoid raw dollar-delimited TeX, inline SVG, active HTML and strikethrough. Keep figures inside the lesson directory.
- Put answers in disclosures. Give a short clip two or three quick checks and a full lecture deeper application problems, adjusted to the requested length.

```markdown
<details markdown="1"><summary>Check your answer</summary>

Explain why the answer follows and where it would change.

</details>
```

## Verify the deliverable

Run the linter with Python 3 before delivering Markdown or rendering HTML. Resolve errors and review warnings. Lint checks structure, references, notation, captions, time ranges and leaked processing details. Check factual accuracy and completeness separately.

```text
python S/lint_lesson.py W/lesson.md
```

For a self-contained HTML reader, use fresh output paths. Rendering needs `markdown`, `beautifulsoup4` and Pillow. Browser checks also need `websockets` and Chromium or Edge. Set the appropriate BCP 47 language with `--lang` or frontmatter `lang:`.

```text
python S/render_lesson.py W/lesson.md W/reader.html --lang en
python S/check_reader.py W/reader.html --output W/render-check
```

Check the rendered lesson for readable figures, equations and tables. The browser checks cover layout, themes, offline search, citations, disclosures, print and no-JS behavior. Resolve failures before delivering the reader.

## Maintenance

With the above dependencies and PyYAML, run `python -m unittest discover -s S -p "test_*.py"`. After changing tools, run `python S/test_portability_smoke.py CLIP.mp4 --duration SECONDS --output NEW_DIR` with an authorized bounded clip for an isolated end-to-end check.
