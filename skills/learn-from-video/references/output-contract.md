# Lessons and offline readers

`S` = this skill's `scripts`. `OUT` = permanent deliverables (`lesson.md`, `figures/`, `lesson.html`). `TMP` = disposable scratch outside repos; never put deliverables there.

## Editorial bar

- **Teach each distinct idea once, in its strongest form.** Keep mechanisms, numbers, worked examples, caveats, Q&A insights and explanations given without a slide. Cut filler and duplicate recaps.
- **Cross-check speech against the screen.** Verify labels, units, axes, scales and final states. Catch spoken slips and slide contradictions.
- **Audit claims.** Check what a demo or experiment controls for: baselines, confounds, unstated assumptions. Verify consequential or dated claims against primary sources.
- **Separate the source from your additions.** Put these beside the claim: `> **Correction:**`, `> **Design limit:**`, `> **Modern update:**`. State a real limit once. Never add generic disclaimers.
- **Be honest about partial channels.** If any part lacked full video + audio, close with one sentence naming the channels used and what was not recovered.
- **Keep the pipeline out of the prose:** no local paths, clip-relative times, frame counts or script names.

## Markdown structure

- One `#` title, distinct headings, and a blank line before every list.
- Backtick original source times on every coherent passage, Q&A and tail: `` `0:00-4:00` `` or `` `00:00-04:00` ``. For several recordings, prefix the label: `` `Talk B 0:00-6:00` ``. Keep ranges to 10 minutes or less; coverage credits only the endpoints of wider ones.
- Add `## Sources` only when citing `[N]`. Number entries from 1: `- [1] [Title](https://example.org/)`.
- Use Unicode or Presentation MathML (`<math>`), never raw `$...$`.
- Put retrieval checks in `<details>`: 2-3 for a short clip, applied problems for a lecture.

```markdown
<details markdown="1"><summary>Check your answer</summary>

Explain why the answer follows and where it would change.

</details>
```

**Figures:** use the original slide or PDF when it matches; otherwise capture a clean still. Check legibility at reading size. Rename kept images by content, and give each alt text and an italic caption saying what to notice.

```text
python S/video_tools.py still SOURCE.mp4 --output OUT/figures --times 260 415.5
```

```markdown
![Two runs on the same axes](figures/runs.png)

*The curves separate only after the intervention. Source at `04:20`.*
```

## Verify and render

Lint with the real duration. Fix every error and review every warning:

```text
python S/lint_lesson.py OUT/lesson.md --coverage 00:08:30 --strict
python S/lint_lesson.py OUT/lesson.md --coverage "Talk A=10:00" --coverage "Talk B=08:30" --strict
```

Coverage auto-scales its gap limit for short clips (30-120 s; override with `--min-gap`). Reopen each flagged window, then teach what was missed. Never add a timestamp for a passage you did not inspect. For a break you confirmed by watching and listening, pass `--allow-gaps TMP/gaps.json`:

```json
[{"start": "00:45:00", "end": "00:52:00", "reason": "coffee break", "source": "Talk A"}]
```

Omit `source` for a single recording. A pass shows where timestamps fall, not that the lesson is right.

For an offline HTML reader (requires `markdown`, `beautifulsoup4` and Pillow to render; `websockets` and Chromium or Edge to check), set the language with `--lang`:

```text
python S/render_lesson.py OUT/lesson.md OUT/lesson.html --lang en
python S/check_reader.py OUT/lesson.html --output TMP/render-check
```

Look at the rendered figures, equations and tables, and fix any check failure before delivery.
