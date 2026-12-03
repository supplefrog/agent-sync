# Audiovisual evidence, dual-mode extraction, and source figures

Use when a lesson depends on video recordings, live slides, charts, embedded clips, demonstrations, or imperfect transcripts.

## Dual-mode extraction playbook

### Path A — Native-video & native-audio watching (Multimodal models)

Direct media ingestion beats transcript + keyframe heuristics because it preserves vocal tone, emphasis, Hinglish/code-switched dialogue, spoken slips, cursor-guided charts, live animations, and embedded videos (often blank in companion PDFs). On multi-hour recordings, allocate video tokens strategically rather than decoding static slides at full video cost.

1. **Automated timeline mapping (`scripts/map_timeline.py`) & scouting (`scripts/scout_video.py`):** On recordings longer than 10 minutes, run `scripts/map_timeline.py` to combine `silencedetect` and scene-change detection into a structured chapter/packet manifest with **10–15 second overlaps** across boundaries (so sentences, transitions, and slide reveals are never clipped in half). Pair this with a timestamped `scripts/scout_video.py` contact sheet, companion PDF slides, and available transcripts to locate slide transitions, live screen shares, embedded video/audio players, breaks, and Q&A blocks. *(Optional: if local **VideoSeek** is already installed on a huge local video archive, it can accelerate semantic visual search across hours of footage, though it is never a required dependency.)*
2. **Three-tier coupling strategy & batch slicing (`scripts/slice_clip.py`):**
   - **Short/medium clips (<=20 min):** Watch supplied <=5 min clips directly; for 5–20 min recordings, cut 2–5 min `.mp4` packets (default 720p, CRF 28, AAC 64k, faststart — ~3–10 MB per 3 min).
   - **High-coupling windows on multi-hour sources (Full `.mp4` packets):** Reserve full video packets (`--fps 2 --crf 30 --mono --audio-bitrate 48k` at ~1 MB/min for slide walkthroughs; higher `--fps` for rapid UI/motion demos) for embedded third-party clips, cursor-guided charts, live tables/polls, dynamic code/UI demos, or passages where speech and visuals diverge.
   - **Low-coupling chapters on multi-hour sources (Middle tier — Native Audio + Scene-Deduped Keyframes + Companion PDF):** For static-slide monologues, talking-head explanations, and audience Q&As, pair bounded native audio (`slice_clip.py --audio-only`) with scene-deduped keyframes (`capture_frames.py --scene-threshold`) and the matching companion PDF slice. This uses **~6–7× fewer video tokens** than 1 fps `.mp4` while preserving **100% of tone, emphasis, Hinglish/code-switching, and live spoken slips**.
   - **Batch slicing:** Feed the `map_timeline.py` manifest directly into `scripts/slice_clip.py --batch-manifest` to slice all active spans cleanly while recording exact `source_origin_seconds` internally (never expose clip-relative offsets in learner prose).
3. **Active cross-channel audit while reviewing:**
   - **Speech vs. Slide / Chart:** Read on-screen bullets, table cells, axis directions, units, scales, and legends *while listening*. Speakers frequently misread their own slides, invert definitions aloud, or misstate plotted slopes/axes.
   - **Demo, derivation, or data design vs. claimed conclusion:** When a speaker runs a live demo, poll, chart, benchmark, derivation, or experiment, note what the setup actually controls for versus what the speaker claims it proves (missing control arms, non-random grouping, baseline priors, confounds, unstated assumptions) so the lesson can state the exact inferential limit concisely.
   - **Embedded third-party clips & live interactions:** Watch embedded explainers/animations with full audio to capture both their core example and any pop-science errors, plus the host's reaction, audience Q&As, and impromptu analogies.

### Path B — Non-native-video fallback (Text + image models, full multi-hour parity)

When your runtime cannot read video+audio files directly, combine every accessible channel honestly and scale cleanly to multi-hour sources:

1. **Transcript & multilingual ASR hygiene:** Prefer creator captions via `scripts/clean_vtt.py` (handles both YouTube **JSON3** and **WebVTT**, and supports `--start`/`--end` chapter slicing so each chapter worker gets only its relevant transcript slice). When captions are missing or when a missing phrase, qualifier, negation, or multilingual/code-switched passage could change meaning, validate and extract bounded audio (`scripts/source_ready.py --audio-only`, `scripts/slice_clip.py --audio-only`) for authorized speech-to-text. On multilingual or Hinglish/code-switched recordings, use language-aware/multilingual ASR without forcing English-only decoding, cross-check proper nouns, technical terms, and numbers against slides/frames, and never mistake an ASR dropout for speaker silence.
2. **Synchronized scene-deduped visuals & slide verification:** Map multi-hour timelines with `scripts/map_timeline.py` and `scripts/scout_video.py`, inspect companion PDFs/slides natively, and capture readable stills via `scripts/capture_frames.py --scene-threshold` (or targeted `--times`) around transitions, graphs, tables, UI/code updates, and embedded-clip frames. Compare consequential caption or ASR wording against the matching frame and slide at the same source timestamp, checking plotted values and demos against the speaker's claims.
3. **Targeted Path A escalation & serial fresh-context fallback:** When a video-capable model is available in your environment, optionally delegate *only* high-coupling windows (embedded clips, rapid screen-shares, dense live demos) to a Path A worker rather than upgrading the entire recording. When parallel worker delegation is unavailable, process chapters **serially in fresh contexts** (writing each chapter draft + structured timecoded coverage ledger to disk before starting the next chapter, then running a clean Reduce pass) so long videos never bloat a single context.
4. **Fallback provenance without pipeline leakage:** Tuck one brief, plain-language reader note at the end stating which source channels backed the lesson (e.g., captions/speech transcription, companion slides, sampled stills) and any genuinely unrecovered moments, while keeping script names, local workspace/file paths, stream offsets, and frame/tile counts strictly in internal working records. Attribute vocal emphasis only when audio was directly perceptible. Never invent dialogue, motion, or embedded-clip narration; bridge concepts via slides and primary sources marked as external context.

## Acquisition readiness and bounded recovery

When delegating to worker agents, the parent owns media acquisition and validation before dispatch:
- Validate bounded local clips (<=10 min) with `python scripts/source_ready.py CLIP --duration SECONDS --min-height PIXELS --receipt RECEIPT.json` (add `--require-audio` when audio matters, or use `--audio-only` for middle-tier / Path B audio packets). Require exit 0 in the dispatch chain.
- Keep source recordings strictly read-only. Use wall-clock and storage bounds; never copy or transcode an entire multi-hour recording when bounded packets suffice.
- For hosted-video `ffmpeg` remote-MP4 seeks that stall draining an open-ended HTTP stream, test `-request_size 1048576 -initial_request_size 1048576` (via `yt-dlp --downloader-args 'ffmpeg_i:-rw_timeout 15000000 -request_size 1048576 -initial_request_size 1048576'`) after verifying range support; redact expiring signed URLs from durable diagnostics.

## Recovering and placing source figures

1. **Prefer native assets over blurry crops:** Extract crisp images/charts from companion PDFs when they match the recording; capture video frames (`scripts/capture_frames.py`) when the recording adds live annotations, cursor context, tables, or embedded video states not in the slides.
2. **Verify labels at reader size:** Check axis directions (e.g., reversed or non-linear axes), units, legends, and panel titles directly against the original image. Never normalize an unfamiliar label into a different construct.
3. **Place visuals beside their explanation:** Put load-bearing charts, tables, and before/after procedural states right where the learner needs them, with captions that explain *what to notice* rather than merely naming the figure.
4. **Preserve provenance on redraws:** Preserve original encoded bytes and credits on real source images; clearly label any newly drawn teaching schematic as an added diagram rather than recovered source data.
