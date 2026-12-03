# Audiovisual evidence, dual-mode extraction, and source figures

Use when a lesson depends on video recordings, live slides, charts, embedded clips, demonstrations, or imperfect transcripts.

## Dual-mode extraction playbook

### Path A — Native-video watching (Video+audio-capable models)

Direct video ingestion is strictly superior to transcript + keyframe heuristics because it preserves synchrony across speech, slides, mouse pointers, live animations, embedded videos, and multilingual/code-switched dialogue.

1. **Timeline scouting (`scripts/scout_video.py`):** On recordings longer than 10 minutes, generate a fast timestamped contact sheet (e.g., 20–30 tiles across the video, or denser within a chapter) using keyframe seeks. Read the sheet alongside any companion PDF slides and available transcripts to locate slide transitions, live screen shares, embedded video/audio players (which often export as blank black boxes in companion PDFs), breaks, and Q&A blocks.
2. **Bounded clip slicing (`scripts/slice_clip.py`) & adaptive hybrid scaling:** For short/medium clips, cut 2–5 min `.mp4` packets (default 720p, CRF 28, AAC 64k, faststart — ~3–10 MB per 3 min). For multi-hour recordings (>20 min), combine channels for maximum reliability instead of cramming hours into one context: scout and skip dead air, slice active spans into 8–10 min compact packets (`--fps 2 --crf 30 --mono --audio-bitrate 48k`, ~1 MB/min for slide lectures; higher `--fps` for fast motion), and fan out parallel chapter workers (~15–30 min each) pairing native video packets with companion slides and any clean transcript/captions (or using hybrid transcript+slides plus mandatory native packets on high-coupling windows like embedded clips, demos, charts, and code-switched speech). Record exact `source_origin_seconds` internally so every timestamp in the final lesson maps back to the original source clock (never expose clip-relative offsets in learner prose).
3. **Active cross-channel audit while watching:**
   - **Speech vs. Slide / Chart:** Read on-screen bullets, table cells, axis directions, units, scales, and legends *while listening*. Speakers frequently misread their own slides, invert definitions aloud, or misstate plotted slopes/axes.
   - **Demo, derivation, or data design vs. claimed conclusion:** When a speaker runs a live demo, poll, chart, benchmark, derivation, or experiment, note what the setup actually controls for versus what the speaker claims it proves (missing control arms, non-random grouping, baseline priors, confounds, unstated assumptions) so the lesson can state the exact inferential limit concisely.
   - **Embedded third-party clips & live interactions:** Watch embedded explainers/animations with full audio to capture both their core example and any pop-science errors, plus the host's reaction, audience Q&As, and impromptu analogies.

### Path B — Non-native-video fallback (Text + image models)

When your runtime cannot read video+audio files directly, combine every accessible channel honestly:

1. **Transcript / ASR hygiene:** Prefer creator captions (JSON3, then VTT via `scripts/clean_vtt.py`). When captions are missing or when a missing phrase, qualifier, negation, or code-switched passage could change meaning, run bounded audio extraction (`scripts/slice_clip.py --audio-only`) with an authorized speech-to-text tool — never mistake an ASR dropout for speaker silence.
2. **Synchronized visual & slide verification:** Use `scripts/scout_video.py` to map the timeline, inspect companion PDFs/slides natively, and call `scripts/capture_frames.py` densely around transitions, graphs, tables, UI/code updates, and embedded-clip frames. Compare consequential caption or ASR wording against a readable frame and matching slide at the same source timestamp, checking plotted values and demos against the speaker's claims. Before tightening prose, verify every recovered visual state, plotted point, and speaker caveat made it into the lesson.
3. **Fallback provenance without pipeline leakage:** Tuck one brief, plain-language reader note at the end stating which source channels backed the lesson (e.g., captions/speech transcription, companion slides, sampled stills) and any genuinely unrecovered moments, while keeping script names, local workspace/file paths, stream offsets, and frame/tile counts strictly in internal working records. Attribute vocal emphasis only when audio was directly perceptible. Never invent dialogue, motion, or embedded-clip narration; bridge concepts via slides and primary sources marked as external context.

## Acquisition readiness and bounded recovery

When delegating to worker agents, the parent owns media acquisition and validation before dispatch:
- Validate bounded local clips (<=10 min) with `python scripts/source_ready.py CLIP --duration SECONDS --min-height PIXELS --receipt RECEIPT.json` (add `--require-audio` when audio matters). Require exit 0 in the dispatch chain.
- Keep source recordings strictly read-only. Use wall-clock and storage bounds; never copy or transcode an entire multi-hour recording when bounded packets suffice.
- For hosted-video `ffmpeg` remote-MP4 seeks that stall draining an open-ended HTTP stream, test `-request_size 1048576 -initial_request_size 1048576` (via `yt-dlp --downloader-args 'ffmpeg_i:-rw_timeout 15000000 -request_size 1048576 -initial_request_size 1048576'`) after verifying range support; redact expiring signed URLs from durable diagnostics.

## Recovering and placing source figures

1. **Prefer native assets over blurry crops:** Extract crisp images/charts from companion PDFs when they match the recording; capture video frames (`scripts/capture_frames.py`) when the recording adds live annotations, cursor context, tables, or embedded video states not in the slides.
2. **Verify labels at reader size:** Check axis directions (e.g., reversed or non-linear axes), units, legends, and panel titles directly against the original image. Never normalize an unfamiliar label into a different construct.
3. **Place visuals beside their explanation:** Put load-bearing charts, tables, and before/after procedural states right where the learner needs them, with captions that explain *what to notice* rather than merely naming the figure.
4. **Preserve provenance on redraws:** Preserve original encoded bytes and credits on real source images; clearly label any newly drawn teaching schematic as an added diagram rather than recovered source data.
