---
name: learn-from-youtube
description: Learn from any video, lecture recording, or mixed learning collection. Build complete standalone lessons that replace watching the video and surpass it with audiovisual fidelity, error corrections, and up-to-date primary-source context.
license: MIT
compatibility: "Dual-mode: native video+audio models watch bounded sliced clips or native audio+scene-deduped keyframes; non-video models use JSON3/VTT/ASR + scene-deduped stills + slides. Local media tools (ffmpeg/ffprobe/Python) are optional and authorization-bound."
metadata:
  author: supplefrog
  version: "2.2.0"
  hermes:
    tags: [youtube, video, learning, research, transcripts]
    related_skills: [youtube-content]
---

# Learn From Video and Learning Sources

Use for source-based learning from YouTube, hosted videos, local recordings, lectures with slides, technical walkthroughs, or mixed learning collections. The skill name is retained for compatibility; YouTube is not required. Use `youtube-content` for lightweight transcript extraction, brief summaries, chapters, or quote pulls.

For multiple sources or deciding what to study, read [references/source-triage.md](references/source-triage.md) first.
**AI LABS exception:** when the channel is AI LABS and the user wants a workflow, automation, prompt pattern, or paywalled resource reconstructed from public material, read [references/ai-labs-workflow-extraction.md](references/ai-labs-workflow-extraction.md) instead of the standard teaching workflow.

## Quality bar: replace the video and surpass it

Produce a standalone lesson so clear, accurate, and complete that the learner never needs to open the recording — and finishes with stronger, more up-to-date understanding than watching it alone.

- **Preserve the teaching soul at proportional density:** Retain every distinct teaching point, mechanism, exact value, chart reading, table count, worked example, vivid analogy, speaker caveat, audience Q&A insight, and embedded-clip demonstration needed for the scope — naming a topic is not teaching it. Cut *redundancy* (duplicate recap tables, filler, bibliography padding), never distinct claims, caveats, or key corrections: teach each point **once** in its strongest format (prose, table, or figure).
- **Verify claims and inferences where they matter:** Actively check consequential domain claims, suspected errors, and material updates against current primary sources (`primary-source-research` / web search when available):
  1. Catch and fix **live spoken slips, reversed definitions, and slide-vs-speech contradictions**.
  2. Correct **factual errors or misleading simplifications** inside embedded clips or analogies while keeping whatever real insight the speaker built on them.
  3. **Audit what the evidence licenses:** check demo/poll/experiment controls, grouping, baselines, and confounds; derivation assumptions; and figure units, scales, and axis directions.
  4. Upgrade **outdated, superseded, or non-replicated findings** with selective, decisive primary-source consensus.
- **Clean provenance, zero boilerplate or plumbing:** Keep *source presentation*, *direct corrections / design limits*, and *modern updates* distinct in natural prose (or quiet callout quotes). State genuine inferential or safety boundaries sharply **once** where they change understanding (no generic CYA disclaimers). Use only original human-readable source timestamps; keep script names, local paths, clip offsets, and inspection counts out of learner prose.

## Dual-mode extraction: pick your highest-fidelity path

Choose the path matching your runtime's real capabilities. Read [references/source-fidelity.md](references/source-fidelity.md) for extraction and figure details, and [references/portable-tools.md](references/portable-tools.md) for CLI recipes, lint gate, and the offline scholarly HTML reader.

### Path A — Native-video & native-audio mode (Preferred for multimodal models)

When your runtime ingests video+audio or audio directly, **listen/watch bounded packets directly rather than trusting ASR alone**. Direct media catches code-switched/Hinglish speech, tone, spoken slips, cursor-guided charts, slide-vs-speech contradictions, live tables, and embedded clips (blank in companion PDFs).

1. **Scout & map long recordings (>10 min):** Run `scripts/map_timeline.py` (`silencedetect` + scene-change manifest, 10–15s overlap) and `scripts/scout_video.py` alongside companion PDFs/slides to locate chapters, embedded clips, demos, and dead air. *(On huge local video archives, an already-installed local VideoSeek index can optionally accelerate semantic visual search, though it is never required.)*
2. **Match packet tier to audiovisual coupling:** For short clips (<=5 min), watch directly; for 5–20 min recordings, cut 2–5 min `.mp4` packets via `scripts/slice_clip.py`. On multi-hour sources, reserve full `.mp4` packets for **high-coupling windows** and use the **Native Audio + Scene-Deduped Keyframes + Companion PDF** middle tier (`slice_clip.py --audio-only` + `capture_frames.py --scene-threshold`) on low-coupling chapters (~6–7× fewer video tokens than 1 fps `.mp4` while preserving 100% of tone, Hinglish/code-switching, and slips).
3. **Cross-check channels simultaneously:** Compare spoken words, slide text, cursor-pointed values, live tables, embedded clips, and demo designs as you review.

### Path B — Non-native-video fallback mode (Text + image models, full multi-hour parity)

When your runtime cannot ingest video+audio directly, never claim to have watched motion or heard audio you could not perceive:

1. **Transcript & audio channel:** Reuse creator captions via `scripts/clean_vtt.py` (supports JSON3 and VTT, plus `--start`/`--end` chapter slicing) or validate/extract bounded audio (`scripts/source_ready.py --audio-only`, `scripts/slice_clip.py --audio-only`) for authorized ASR. On multilingual/code-switched speech, prefer language-aware ASR and cross-check uncertain terms, qualifiers, and numbers against slides/stills.
2. **Visual & slide channel:** Map timelines with `scripts/map_timeline.py` + `scripts/scout_video.py`, inspect companion PDFs natively, and pull scene-deduped stills via `scripts/capture_frames.py --scene-threshold` around transitions, charts, tables, UI/code steps, and embedded clips — comparing consequential transcript wording against the matching frame at the same timestamp.
3. **Targeted escalation & honest provenance:** When a video-capable model is available, optionally delegate only high-coupling windows (embedded clips, rapid UI demos, unreadable charts) to Path A; when parallel delegation is unavailable, process chapters serially in fresh contexts. Tuck one plain-language sentence at the end naming the source channels used and any unrecovered intervals — zero tooling leakage.

## Workflow

1. **Parent-owned source readiness (when delegating):** Acquire and validate media via `scripts/source_ready.py` (use `--audio-only` for audio packets, `--min-height` + `--require-audio` for video packets, and `--receipt`) so workers receive verified local paths and exact `clip -> source` timestamp mappings.
2. **Internal coverage ledger:** Track source timestamps, load-bearing substance (mechanisms, values, examples, Q&As, visuals), flagged slips/contradictions/design limits/updates, and destination (never paste raw ledgers into learner prose).
3. **Verify, synthesize, and gate:** Verify flagged consequential claims against primary sources, read [references/output-contract.md](references/output-contract.md) to write the standalone lesson around the subject's mental model, and pass the editorial + deterministic `scripts/lint_lesson.py` gate before delivery.

## Multi-hour videos (>20 min) — Adaptive Hybrid Map-Reduce

Never cram hours of raw video into one context window. Combine channels cleanly:

1. **Map timeline & classify coupling:** Run `scripts/map_timeline.py` (`silencedetect` + scene changes, 10–15s overlap) with `scripts/scout_video.py`, companion slides, and captions. Skip dead air and tag each chapter:
   - **High-coupling (Full `.mp4` packets):** Embedded clips/audio players, live UI/code/chart walkthroughs, live polls/tables/demos, or heavy visual-verbal divergence.
   - **Low-coupling (Middle tier — Native Audio + Scene-Deduped Keyframes + Companion PDF):** Static-slide lectures or talking-head Q&As (~6–7× fewer video tokens than 1 fps `.mp4`, 100% vocal/code-switch/slip fidelity). In Path B, pair chapter-sliced `clean_vtt.py` / ASR + `capture_frames.py --scene-threshold` + slides.
2. **Batch-slice & issue Pre-Map Contract:** Batch-slice windows with `scripts/slice_clip.py --batch-manifest` (compact 8–10 min `--fps 2 --crf 30 --mono --audio-bitrate 48k` for slide `.mp4`s; higher `--fps` for fast motion; `--audio-only` for middle-tier/ASR). Before dispatch, send every worker a **Pre-Map Concept-Ownership & Style Contract** (owned concepts per chapter, shared notation, epistemic callout syntax, `[N]` citation format) so chapters never duplicate definitions or drift in voice.
3. **Fan out Map workers (or serial fresh-context fallback):** Give each worker 1 coherent chapter (~15–30 min) with its packets, slide range, and text baseline. Every Map worker returns its chapter draft **plus** a structured timecoded coverage ledger.
4. **Global Reduce & deterministic lint gate:** Merge chapters in the parent (pure text + native figures, zero raw-video bloat) using the Map ledgers to confirm complete coverage, deduplicate cross-session recaps, harmonize `[N]` citations, and pass both the editorial gate and `scripts/lint_lesson.py`. Clean up temporary slices outside checked-out repos afterward.
