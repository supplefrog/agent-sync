---
name: learn-from-video
description: Learn deeply from any video, lecture recording, or mixed learning collection by building complete standalone lessons that replace watching the source and surpass it with audiovisual fidelity, error corrections, contrasting cases, and primary-source context. Do not use for quick gist summaries, single-timestamp lookups, or pure metadata/link extraction.
license: MIT
compatibility: "Multi-capability: native video+audio models watch bounded sliced clips (or native audio + settled scene keyframes on static-slide chapters); audio-native models pair native audio with settled keyframes/slides; text+vision models use cleaned JSON3/VTT/ASR + settled stills + slides. Local media tools (ffmpeg/ffprobe/Python) and optional local VideoSeek are authorization-bound."
metadata:
  author: supplefrog
  version: "2.3.0"
  hermes:
    tags: [video, lectures, learning, research, transcripts]
---

# Learn From Video and Learning Sources

Use for deep, source-based learning from YouTube, hosted videos, local recordings, lectures with slides, technical walkthroughs, or mixed learning collections. Skip this skill for quick gist summaries, single-quote pulls, or pure link/metadata extraction.

- **Multiple sources or deciding what to study:** read [references/source-triage.md](references/source-triage.md) first.
- **Specialized workflow reconstruction (AI LABS channel):** read [references/ai-labs-workflow-extraction.md](references/ai-labs-workflow-extraction.md) when reconstructing an operational workflow from public material rather than writing a teaching lesson.

## Quality bar: replace the video and surpass it

Produce a standalone lesson so clear, accurate, and complete that the learner never needs to open the recording — and finishes with stronger, more transferable mastery than watching it alone.

- **Preserve the teaching soul at proportional density:** Retain every distinct teaching point, mechanism, exact value, chart reading, table count, worked example, vivid analogy, speaker caveat, audience Q&A insight, and embedded-clip demonstration needed for the scope — naming a topic is not teaching it. Cut *redundancy* (duplicate recap tables, filler, bibliography padding), never distinct claims, caveats, or key corrections: teach each point **once** in its strongest format (prose, table, or figure).
- **Verify claims, audit inferences, and bridge gaps:** Actively check consequential domain claims, suspected errors, and material updates against current primary sources (`primary-source-research` / web search when available):
  1. Catch and fix **live spoken slips, reversed definitions, and slide-vs-speech contradictions**.
  2. Correct **factual errors or misleading simplifications** inside embedded clips or analogies while keeping whatever real insight the speaker built on them.
  3. **Audit what the evidence licenses:** check demo/poll/experiment controls, grouping, baselines, and confounds; derivation assumptions; and figure units, scales, and axis directions.
  4. **Surpass the source where understanding breaks down:** upgrade outdated or non-replicated claims with selective primary consensus, and when the speaker skips a causal step or shows only one happy-path example, add a brief, clearly labeled **missing link or contrasting boundary case** showing where the rule breaks.
- **Clean provenance, zero boilerplate or plumbing:** Keep *source presentation*, *direct corrections / design limits*, and *modern updates* distinct in natural prose (or quiet callout quotes). State genuine inferential or safety boundaries sharply **once** where they change understanding (no generic CYA disclaimers). Use only original human-readable source timestamps; keep script names, local paths, clip offsets, and inspection counts out of learner prose.

## Capability routing: pick your highest-fidelity path

Choose the row matching your runtime's real perception capabilities — never claim to have seen motion or heard audio you could not directly perceive. Read [references/source-fidelity.md](references/source-fidelity.md) for extraction, VideoSeek acceleration, and figure details, and [references/portable-tools.md](references/portable-tools.md) for CLI recipes, the lint gate, and the offline scholarly HTML reader.

| Runtime capability | Short / medium (`<=20 min`) | Long recordings (`>20 min`) — Adaptive Map-Reduce | Provenance & limits |
| :--- | :--- | :--- | :--- |
| **1. Video + Audio native** *(multimodal video models)* | Watch `<=5 min` clips directly; slice `5–20 min` into 2–5 min `.mp4` packets (`slice_clip.py`). | Map full `[0, duration]` (`map_timeline.py`: silence + freeze/motion + scenes). Use **full `.mp4`** on high-coupling chapters (embedded clips, live coding/UI/cursor demos, rapid cuts) and the **middle tier** (native audio + settled scene keyframes + companion PDF via `slice_clip.py --batch-manifest --with-keyframes --audio-ext .m4a`) on static-slide chapters (or force it on full-frame talking-head/Q&A chapters via `--audio-only --with-keyframes`). | Highest audiovisual fidelity. Middle-tier chapters cut visual token load substantially while preserving spoken tone, code-switching, and slips; note briefly if a middle-tier chapter had no motion review. |
| **2. Audio native + Vision/Stills** *(no native video ingestion)* | Listen to bounded mono audio (`slice_clip.py --audio-only`) paired with settled keyframes (`capture_frames.py --scene-threshold`) and companion slides. | Map full `[0, duration]` (`map_timeline.py`), slice audio + settled keyframes (`slice_clip.py --batch-manifest --audio-only --with-keyframes --audio-ext .m4a`), and optionally escalate only high-coupling motion/embedded-clip windows to a video-native worker if available. | Preserves vocal tone, Hinglish/code-switching, and spoken slips directly, but cannot perceive continuous cursor/UI motion between keyframes. State channels used and any motion blind spot in one plain-language closing note. |
| **3. Captions / ASR + Vision/Stills** *(text + image fallback)* | Clean creator JSON3/VTT (`clean_vtt.py`) or transcribe validated audio (`source_ready.py --audio-only` + language-aware ASR), cross-checked against settled keyframes (`capture_frames.py --scene-threshold`) and slides. | Map full `[0, duration]` (`map_timeline.py` + `scout_video.py`), slice chapters via `clean_vtt.py --start/--end` or bounded ASR + settled keyframes + slides; optionally escalate high-coupling windows to a video-native worker, or process chapters serially in fresh contexts. | Cannot perceive vocal tone or continuous motion directly. Cross-check uncertain ASR terms/numbers against frames, never mistake ASR dropouts for silence, and close with one plain-language provenance note naming channels used and any unrecovered intervals. |

**Encoding rule of thumb for full-video `.mp4` packets:** keep higher or native FPS for live coding, UI/cursor demos, animations, and embedded clips; use `--fps 2 --crf 30 --mono --audio-bitrate 48k` *only* for low-motion slide walkthroughs where smooth motion is absent.

## Workflow

1. **Parent-owned source readiness (when delegating):** Validate bounded local packets (`<=10 min`) via `scripts/source_ready.py` (`--audio-only` for audio packets; `--min-height` + `--require-audio` for video packets; `--receipt`) so workers receive verified local paths and explicit `clip -> source` timestamp mappings.
2. **Internal coverage ledger:** Track every source interval (including explicitly verified `skipped_spans` from `map_timeline.py`), load-bearing substance (mechanisms, values, examples, Q&As, visuals), flagged slips/contradictions/design limits/updates, and destination (never paste raw ledgers into learner prose).
3. **Verify, synthesize, and gate:** Verify flagged consequential claims against primary sources, read [references/output-contract.md](references/output-contract.md) to write the standalone lesson around the subject's mental model (using Unicode or Presentation `<math>` MathML rather than raw `$...$` LaTeX), and pass both the editorial gate and deterministic `scripts/lint_lesson.py` before delivery or rendering with `scripts/render_lesson.py`.

## Long recordings (>20 min) — Adaptive Hybrid Map-Reduce

Never cram hours of raw video into one context window:

1. **Map full `[0, duration]` & classify coupling:** Run `scripts/map_timeline.py` (which combines `silencedetect`, `freezedetect`, and `scenedetect` to partition every second into `packets` plus explicit `skipped_spans` — catching low-scene-score typing/cursor demos and silent slide transitions without dropping footage) alongside `scripts/scout_video.py`, companion slides, and captions. *(On huge local multi-lecture archives when targeting specific topics or slides, an optional local VideoSeek loopback index can locate candidate windows quickly; see [references/source-fidelity.md](references/source-fidelity.md).)*
2. **Batch-slice & issue Pre-Map Contract:** Run `scripts/slice_clip.py --batch-manifest WORK/timeline.json --output-dir WORK/packets --with-keyframes --audio-ext .m4a` to slice video packets and middle-tier audio + settled keyframes (with slide-return `slide_timeline` metadata) in one pass. Before dispatch, give every worker a **Pre-Map Concept-Ownership & Style Contract** (owned concepts per chapter, shared notation, epistemic callout syntax, `[N]` citation format) so chapters never duplicate definitions or drift in voice.
3. **Fan out Map workers (or serial fresh-context fallback):** Give each worker 1 coherent chapter (`~15–30 min`) with its packets/keyframes, slide range, and text baseline. Every Map worker returns its chapter draft **plus** a structured timecoded coverage ledger.
4. **Global Reduce & deterministic lint gate:** Merge chapters in the parent (pure text + native figures, zero raw-video bloat), check the Map ledgers + `skipped_spans` for complete coverage, deduplicate cross-session recaps, harmonize `[N]` citations under `## Sources` or `## References`, and pass `scripts/lint_lesson.py` (plus `scripts/render_lesson.py` + `scripts/check_reader.py` when delivering offline HTML). Clean up temporary slices outside checked-out repos afterward.
