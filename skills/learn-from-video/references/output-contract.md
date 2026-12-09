# Teaching artifact contract

## Outcome: complete replacement + stronger mastery

Produce a standalone learning article that **completely replaces watching the video** within the requested scope (default: the whole source) and leaves the reader with **clearer, deeper, more accurate mastery** than watching alone.

- **Complete substance, proportional density:** Preserve every distinct teaching point needed for the scope — mechanisms, distinctions, exact values, chart axes/readings, table counts, worked examples, vivid analogies, speaker caveats, audience Q&A insights, embedded-clip arguments, and reproducible steps. Naming a topic is not teaching it. Cut *redundancy* (duplicate recap tables, filler, bibliography padding), never distinct source claims, caveats, visual states, or key corrections. Match length and citation depth to the source's conceptual density: a short clip earns a tight, high-signal study note, not a multi-thousand-word review article.
- **Teach once in the strongest format:** Give each point, correction, and update **one primary treatment** in prose, a table, or a figure. Do not re-tell the same material in a redundant summary or corrections-recap table; reserve closing recaps strictly for synthesis or transfer practice.
- **Verify claims, audit inferences, and add contrasting cases where helpful:** Catch live slips, reversed definitions, slide-vs-speech contradictions, embedded-clip errors, and outdated literature. For demos, polls, experiments, derivations, or charts, check what the setup/data actually licenses (controls, grouping, baseline priors, decisive assumptions, units, and scale) and state any material inferential limit sharply **once** beside the claim. Where the speaker skips a key causal link or gives only one happy-path example, supply a brief, clearly marked missing step or **contrasting boundary case** showing where the principle breaks down.
- **Let the material govern the medium:** Balance prose, data tables, readable figures, equations, and worked sequences to fit the subject rather than forcing a rigid template.

## Editorial craft, equations, & clean provenance

Write like a master textbook or explainer author — clear, vivid, tight, and pleasant to read — **not** like an internal compliance audit or extraction log.

- **Natural epistemic separation (and quiet reader marginalia):** Keep three layers unmistakable wherever consequential:
  1. **Source presentation** (natural attribution such as *"The lecturer argues..."*, *"The slide prints..."*, with one inline-code source timestamp like `` `01:40:15–01:41:40` `` or `` `14:22` `` per coherent passage and precise anchors for key figures or corrections — `render_lesson.py` automatically styles standalone `HH:MM:SS` or two-digit `MM:SS` spans as muted tabular numerals while leaving short ratios like `` `1:10` `` untouched).
  2. **Direct corrections & design limits** (what slipped, contradicted the slide, or exceeded what the demo/derivation proves — stated crisply inline beside the claim, or as quiet marginalia blockquotes beginning with `> **Correction:**` / `> [!CORRECTION]` or `> **Design limit:**` / `> [!LIMIT]`).
  3. **Modern / primary-source updates** (current consensus, replications, or updated specs — stated inline or as `> **Modern update:**` / `> [!UPDATE]`, supported by **selective, decisive primary citations** using inline `[N]` markers matched to `- [N] https://... — Title` or `[N] [Title](https://...)` entries under `## Sources` or `## References`).
- **Equations & STEM notation (zero raw LaTeX):** Never leave raw `$...$` or `$$...$$` LaTeX in rendered lessons (neither offline Markdown nor zero-JS HTML renders raw TeX). Write simple inline formulas with clean Unicode symbols (`α = β`, `x²`, `≤`, `→`, `∑`) and use standard **Presentation MathML** (`<math display="block"><mfrac>...</mfrac></math>`) for fractions, roots, matrices, or multi-part equations — browsers render MathML natively offline with zero JavaScript, and both `lint_lesson.py` and `render_lesson.py` support it directly.
- **Figures & diagrams:** Link local raster images or static `.svg` files (`![Descriptive alt](figures/diagram.svg)`) followed immediately by an italic caption line (`*What to notice. Source: ...*`). Never paste raw inline `<svg>` into Markdown.
- **Methodological scrutiny, never disclaimer bloat:** Explaining *why* a demo lacks a control arm or *why* a mechanism doesn't generalize teaches the learner to think. Repeating generic CYA lines (*"this is not medical advice"*, *"for educational purposes only"*, *"as an AI"*) degrades the lesson — cut them.
- **Zero pipeline leakage:** Keep script names, local workspace/file paths (other than clean deliverable figure links), clip-relative or stream offsets (`at 01:20 in the clip`), media hashes, ffmpeg receipts, coverage ledgers, and frame/tile inspection counts (`extracted 12 frames`) strictly out of learner-facing prose. Emit only original human-readable source timestamps.
- **Honest provenance for non-full-video coverage:** Whenever a lesson or chapter relied on **audio + stills** (middle tier or audio-native runtime) or **captions/ASR + stills** (fallback runtime), tuck one plain-language sentence at the end naming the source channels used and any unrecovered motion or audio intervals — without tooling jargon, script names, local paths, or frame counts — and bridge gaps transparently through slides and primary sources marked as external context.
- **Document language:** For non-English lessons, add `lang: hi` (or the appropriate BCP 47 tag) in optional YAML frontmatter or pass `--lang` to `render_lesson.py`.

## Multi-hour Map-Reduce coordination

When splitting a long recording (`>20 min`) across chapter workers (or serial fresh-context passes):

- **Pre-Map Concept-Ownership & Style Contract:** Before dispatching Map workers, the parent issues a short shared contract fixing:
  1. **Concept ownership:** Which chapter owns each recurring term, model, or worked example (later chapters cross-reference rather than re-defining).
  2. **Notation & voice:** Consistent terminology, units, prose register, and heading hierarchy (`#` single lesson title, `##` chapters, `###` subsections).
  3. **Epistemic & citation conventions:** Use `> **Correction:**`, `> **Design limit:**`, `> **Modern update:**` (or `[!CORRECTION]` / `[!LIMIT]` / `[!UPDATE]`) for marginalia, consistent inline-code source timestamps (`01:40:15`), and chapter-scoped source URLs + titles so Reduce can renumber `[N]` cleanly.
- **Structured Map-to-Reduce handoff:** Every Map worker returns two distinct deliverables: (1) its prose chapter draft and (2) its structured **timecoded coverage ledger** (using the template below). Reduce checks the ledgers plus `map_timeline.py`'s `skipped_spans` to confirm complete `[0, duration]` coverage, strips cross-session recaps, unifies `[N]` numbering under `## Sources` or `## References`, and keeps all ledgers strictly out of the final learner artifact.

## Transfer-oriented retrieval & application

Include concise self-checks calibrated to the scope (2–3 sharp questions for a short clip; deeper synthesis for a full lecture) testing **transfer and discrimination** on fresh scenarios rather than repeating the source's own example or trivia. Use collapsible `<details markdown="1"><summary>Check your answer</summary>...</details>` blocks in standalone Markdown/HTML.

## Coverage ledger template (internal only — never paste into the lesson)

| Source time | Topic / visual state | Load-bearing substance (claims, values, examples, Q&A) | Slips / contradictions / design limits / updates | Destination |
|---|---|---|---|---|
| `01:40:15–01:41:40` | ... | exact conditions, counts, analogy | missing control arm + original study + scope | Section 2 |

## Editorial & deterministic lint gate (pre-delivery pass)

1. **Deterministic Reduce gate (`scripts/lint_lesson.py`):** Run `python SKILL_DIR/scripts/lint_lesson.py WORK/lesson.md` before delivery (and before rendering HTML). Sharing `scripts/lesson_grammar.py` with `render_lesson.py`, it blocks: missing/multiple `#` H1 titles, duplicate heading slugs, broken/orphan/duplicate `[N]` citations under `## Sources` or `## References`, prose pipeline leakage (Windows/Unix private paths, `packet-NNN.*`, prose `frame-NNN.png`, script names, clip offsets, frame-count logs), raw `$...$`/`$$...$$` LaTeX in prose, inline `<svg>`, accidental backticked formatting/control HTML (without flagging code generics or HTML tutorial tags), literal `~~` strikethrough, reversed timestamp ranges, collapsed lists, and uncaptioned images; and warns on generic boilerplate disclaimers, noncontiguous source IDs, mixed timestamp/punctuation/spelling style, and missing retrieval checks. Resolve every error before handoff.
2. **Standalone completeness:** Read the finished lesson without opening the video — would watching the recording add any distinct concept, number, example, Q&A nuance, or visual relationship that the lesson missed?
3. **Factual & inferential rigor:** Were live slips, slide-vs-speech mismatches, embedded-clip errors, unjustified causal/design leaps, and outdated domain claims caught and resolved with selective primary citations?
4. **Proportional density & non-duplication:** Does length fit the source's density, with each point taught once (no redundant recap tables, bibliography padding, or generic boilerplate disclaimers)?
