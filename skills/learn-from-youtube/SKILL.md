---
name: learn-from-youtube
description: Learn from any video, lecture recording, or mixed learning collection. Build complete standalone lessons that replace watching the video and surpass it with audiovisual fidelity, error corrections, and up-to-date primary-source context.
license: MIT
compatibility: Dual-mode: native video+audio models watch bounded sliced clips directly; non-video models fall back to transcript/ASR + contact sheets + targeted stills. Local media tools (ffmpeg/ffprobe/Python) are optional and authorization-bound.
metadata:
  author: supplefrog
  version: "2.1.0"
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

- **Preserve the teaching soul at proportional density:** Retain every distinct teaching point, mechanism, exact value, chart reading, table count, worked example, vivid analogy, speaker caveat, audience Q&A insight, and embedded-clip demonstration needed to understand or reproduce the scope — naming a topic is not teaching it. Cut *redundancy* (duplicate recap tables, filler, bibliography padding), never distinct source claims, caveats, or key corrections: teach each point **once** in its strongest format (prose, table, or figure).
- **Verify claims and inferences where they matter:** Actively check consequential domain claims, suspected errors, and material updates against current primary sources (`primary-source-research` / web search when available):
  1. Catch and fix **live spoken slips, reversed definitions, and slide-vs-speech contradictions**.
  2. Correct **factual errors or misleading simplifications** inside embedded clips or analogies while keeping whatever real insight the speaker built on them.
  3. **Audit what the evidence licenses:** for a demo, poll, or experiment, check whether the design supports the claimed effect (controls, grouping, baselines, confounds); for a derivation or argument, check the decisive step and its assumptions; for a figure, check units, scale, axis direction, and the comparison behind the claimed trend.
  4. Upgrade **outdated, superseded, or non-replicated findings** with selective, decisive primary-source consensus.
- **Clean provenance, zero boilerplate or plumbing:** Keep *what the source presented*, *direct corrections / design limits*, and *modern updates* clearly distinct in natural prose. State a genuine inferential or safety boundary sharply **once** where it changes understanding (never pad paragraphs with generic CYA disclaimers). Use only original human-readable source timestamps in the lesson; keep internal scripts, local paths, clip offsets, and inspection counts out of learner prose.

## Dual-mode extraction: pick your highest-fidelity path

Choose the path matching your runtime's real capabilities. Read [references/source-fidelity.md](references/source-fidelity.md) for extraction and figure details, and [references/portable-tools.md](references/portable-tools.md) for CLI recipes and optional offline HTML rendering.

### Path A — Native-video mode (Preferred for video+audio-capable models)

When your runtime can read video+audio files directly (e.g., `read_file` on `.mp4`), **watch bounded clips directly rather than relying on transcripts and sparse stills**. Direct watching catches what ASR and keyframes routinely miss: multilingual/code-switched speech, cursor-guided charts, slide-vs-speech contradictions, embedded videos (blank boxes in companion PDFs), live tables/polls, tone, and spoken slips.

1. **Scout long recordings (>10 min):** Run `scripts/scout_video.py` for a fast timestamped contact sheet and inspect companion slides/PDFs natively to map topics, embedded clips, demos, and breaks.
2. **Slice and watch bounded packets:** For recordings >5 min, cut 2–5 min `.mp4` packets with `scripts/slice_clip.py` (default 720p, CRF 28, AAC 64k, faststart) and watch every in-scope packet directly. (Watch a supplied <=5 min clip directly.)
3. **Cross-check channels simultaneously:** Compare spoken words, slide text, cursor-pointed values, live tables, embedded clips, and demo designs as you watch.

### Path B — Non-native-video fallback mode (Text + image models)

When your runtime cannot ingest video+audio directly, never claim to have watched motion or heard audio you could not perceive:

1. **Transcript & audio channel:** Reuse creator captions (`yt-dlp` JSON3/VTT -> `scripts/clean_vtt.py`) or extract bounded audio (`scripts/slice_clip.py --audio-only`) for authorized speech-to-text. Retry bounded ASR when a missing phrase, qualifier, negation, or code-switched passage could change meaning.
2. **Visual & slide channel:** Inspect companion PDFs/slides natively, scout timelines with `scripts/scout_video.py`, and capture readable stills via `scripts/capture_frames.py` around transitions, charts, tables, UI/code steps, and embedded clips — comparing consequential caption/ASR wording against the matching frame and slide at the same timestamp.
3. **Honest fallback provenance:** Tuck one plain-language sentence at the end noting which source channels were used (e.g., speech transcription, companion slides, and sampled stills) and any genuinely unrecovered moments — without leaking script names, local paths, or frame counts, or delaying the opening teaching hook. Attribute vocal emphasis only when audio was directly perceptible, and bridge gaps transparently via slides and primary sources marked as external context.

## Workflow

### 0. Parent-owned source readiness (when delegating)
Before dispatching a worker, acquire and validate its media in the parent via `scripts/source_ready.py` (with expected duration, `--min-height`, `--require-audio` when needed, and `--receipt`) so workers receive verified local paths and exact `clip -> source` timestamp mappings.

### 1. Build an internal coverage ledger
As you watch (Path A) or review channels (Path B), maintain a compact **internal** ledger (never pasted into the lesson unless requested): source timestamps, load-bearing substance (mechanisms, values, examples, Q&As, visuals), flagged slips/contradictions/design limits/outdated claims, and destination.

### 2. Verify, synthesize, and run the editorial gate
Verify flagged consequential claims and inferences against primary sources, then read [references/output-contract.md](references/output-contract.md) to write and audit the standalone lesson. Organize around the subject's mental model — not a chronological transcript dump — and finish with transfer-oriented retrieval checks and selective upstream citations.

## Very large & multi-hour videos (>20 min) — Adaptive Hybrid Map-Reduce

Never feed hours of raw video sequentially into a single context window (multimodal token bloat degrades attention on earlier segments), and do not treat native-only vs. non-native as a rigid dogma — combine both channels for maximum output reliability:

1. **Global Map first (cheap non-native pass):** Scout the entire recording upfront with `scripts/scout_video.py`, companion PDF/slide outlines, creator captions/transcripts (when available), and silence detection. Build a chapter map, skip silent intermissions/dead air, and classify each chapter by **audiovisual coupling**:
   - **High-coupling (Native video required):** Embedded third-party videos/audio players (often blank in slide PDFs), live UI/code/chart walkthroughs, live polls/tables/demos, heavy code-switching or noisy/missing captions, or any spot where speech and slides may diverge.
   - **Low-coupling (Hybrid or compact native):** Static-slide monologues or talking-head Q&As when verified captions/transcripts and crisp companion slides exist — either pair transcript + slides + targeted native spot-checks, or watch compact low-fps native packets.
2. **Slice compact chapter packets:** Cut active native-watch spans into **8–10 minute** packets (`scripts/slice_clip.py --fps 2 --crf 30 --mono --audio-bitrate 48k` for slide/talking-head lectures — ~1 MB/min, ~7× faster encode, crisp 720p text for 1 fps video ingestion; keep higher `--fps` for rapid-motion demos).
3. **Fan out parallel chapter workers (Map):** Assign each isolated worker **1 coherent chapter (~15–30 min / 2–3 native packets)** alongside its matching slide range and any clean transcript/baseline notes. Pairing native packets *with* companion PDFs and verified text beats either channel alone: native video catches slips, tone, code-switching, and live visuals while text/slides anchor exact names, numbers, and formulas.
4. **Global synthesis & audit (Reduce):** Merge chapter manuscripts in the parent (pure text + native figures, zero raw-video bloat), deduplicate cross-session recaps, harmonize citations, and run the editorial gate once globally. Never recursively summarize summaries without checking the ledger/source. Keep temporary slices outside checked-out project repos and clean them up afterward.
