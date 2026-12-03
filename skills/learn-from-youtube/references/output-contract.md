# Teaching artifact contract

## Outcome: complete replacement + stronger mastery

Produce a standalone learning article that **completely replaces watching the video** within the requested scope (default: the whole source) and leaves the reader with **clearer, deeper, more accurate mastery** than watching alone.

- **Complete substance, proportional density:** Preserve every distinct teaching point needed for the scope — mechanisms, distinctions, exact values, chart axes/readings, table counts, worked examples, vivid analogies, speaker caveats, audience Q&A insights, embedded-clip arguments, and reproducible steps. Naming a topic is not teaching it. Cut *redundancy* (duplicate recap tables, filler, bibliography padding), never distinct source claims, caveats, visual states, or key corrections. Match length and citation depth to the source's conceptual density: a short clip earns a tight, high-signal study note, not a multi-thousand-word review article.
- **Teach once in the strongest format:** Give each point, correction, and update **one primary treatment** in prose, a table, or a figure. Do not re-tell the same material in a redundant summary or corrections-recap table; reserve closing recaps strictly for synthesis or transfer practice.
- **Verify claims and inferences:** Catch live slips, reversed definitions, slide-vs-speech contradictions, embedded-clip errors, and outdated literature. For demos, polls, experiments, derivations, or charts, check what the setup/data actually licenses (controls, grouping, baseline priors, decisive assumptions, units, and scale) and state any material inferential limit sharply **once** beside the claim.
- **Let the material govern the medium:** Balance prose, data tables, readable figures, and worked sequences to fit the subject rather than forcing a rigid template.

## Editorial craft & clean provenance

Write like a master textbook or explainer author — clear, vivid, tight, and pleasant to read — **not** like an internal compliance audit or extraction log.

- **Natural epistemic separation:** Keep three layers unmistakable wherever consequential:
  1. **Source presentation** (natural attribution such as *"The lecturer argues..."*, *"The slide prints..."*, with one source timestamp per coherent passage and precise anchors for key figures or corrections).
  2. **Direct corrections & design limits** (what slipped, contradicted the slide, or exceeded what the demo/derivation proves — stated crisply inline beside the claim).
  3. **Modern / primary-source updates** (current consensus, replications, or updated specs supported by **selective, decisive primary citations** — typically a handful of load-bearing papers/docs for a short clip rather than an exhaustive bibliography dump).
- **Methodological scrutiny, never disclaimer bloat:** Explaining *why* a demo lacks a control arm or *why* a mechanism doesn't generalize teaches the learner to think. Repeating generic CYA lines (*"this is not a diagnosis"*, *"not a universal rule"*, *"not a prescription"*) degrades the lesson — cut them.
- **Zero pipeline leakage:** Keep script names, local workspace/file paths (other than clean deliverable figure links), clip-relative or stream offsets, media hashes, ffmpeg receipts, coverage ledgers, and frame/tile inspection counts strictly out of learner-facing prose. Emit only original human-readable source timestamps.
- **Honest gap & fallback provenance:** In fallback mode (without direct video+audio watching), tuck one plain-language sentence at the end naming the source channels used (e.g., captions/transcription, companion slides, sampled stills) and any affected unrecovered source intervals — without tooling jargon, script names, local paths, or frame counts — and bridge gaps transparently through slides and primary sources marked as external context.

## Transfer-oriented retrieval & application

Include concise self-checks calibrated to the scope (2–3 sharp questions for a short clip; deeper synthesis for a full lecture) testing **transfer and discrimination** on fresh scenarios rather than repeating the source's own example or trivia. Use collapsible `<details><summary>Check your answer</summary>...</details>` blocks in standalone Markdown/HTML.

## Coverage ledger template (internal only — never paste into the lesson)

| Source time | Topic / visual state | Load-bearing substance (claims, values, examples, Q&A) | Slips / contradictions / design limits / updates | Destination |
|---|---|---|---|---|
| `01:40:15–01:41:40` | ... | exact conditions, counts, analogy | missing control arm + original study + scope | Section 2 |

## Editorial gate (single pre-delivery pass)

Read the finished lesson without opening the video:
1. **Standalone completeness:** Would watching the recording add any distinct concept, number, example, Q&A nuance, or visual relationship that the lesson missed?
2. **Factual & inferential rigor:** Were live slips, slide-vs-speech mismatches, embedded-clip errors, unjustified causal/design leaps, and outdated domain claims caught and resolved with selective primary citations?
3. **Proportional density & non-duplication:** Does length fit the source's density, with each point taught once (no redundant recap tables, bibliography padding, or generic boilerplate disclaimers)?
4. **Zero pipeline leakage:** Are all timestamps original source timestamps, with no script names, local paths, clip offsets, or frame-count logs anywhere in the lesson?
