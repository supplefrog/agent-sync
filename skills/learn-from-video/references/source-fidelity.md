# Audiovisual evidence, extraction execution, and source figures

Use alongside the capability routing table in `SKILL.md` when a lesson depends on video recordings, live slides, charts, embedded clips, demonstrations, or imperfect transcripts.

## Extraction execution playbook

### 1. Full-coverage timeline mapping (`map_timeline.py`) & scouting (`scout_video.py`)

For recordings longer than 10 minutes, run `scripts/map_timeline.py` with **10–15 second overlaps** across packet boundaries so sentences, derivations, and slide reveals are never clipped in half:

- **Full `[0, duration]` accounting:** `map_timeline.py` combines `silencedetect`, `freezedetect`, and `scenedetect` to partition every second into either `packets` or explicit `skipped_spans` (`silence_and_frozen_visuals` / `silence_no_video`). Silent visual demos, typing/cursor/scrolling walkthroughs (low scene score, non-frozen frames), isolated silent slide changes, and video-only files are preserved as `native_video` rather than dropped.
- **Visual orientation:** Pair the manifest with a timestamped `scripts/scout_video.py` contact sheet (note that scout tiles are orientation samples, not exhaustive coverage), companion PDF slides, and available transcripts to spot embedded players, live polls/tables, and chapter boundaries.
- **Optional local VideoSeek acceleration (targeted archive lookup):** When working across a large local video library or multi-lecture archive to locate where a specific concept, whiteboard diagram, chart, or companion slide appears, an already-running local **VideoSeek** loopback service (`http://127.0.0.1:8765/api/v1` or `18765`, supporting `text_search` and `image_search`) can retrieve ranked candidate timestamps in seconds before bounded slicing. Treat VideoSeek strictly as an optional locator — it ranks visual appearance and does not replace full-coverage `map_timeline.py` mapping when the goal is replacing an entire recording.

### 2. Tiered slicing & one-command middle tier (`slice_clip.py` + `capture_frames.py`)

Match packet encoding to what the video actually shows:

- **High-coupling windows (full `.mp4` packets):** Use full video for embedded third-party clips, live coding/UI/cursor walkthroughs, live tables/polls, animations, or speech-vs-slide divergence. Keep higher/native FPS when smooth motion or rapid cursor steps matter; reserve `--fps 2 --crf 30 --mono --audio-bitrate 48k` strictly for low-motion slide walkthroughs.
- **Low-coupling chapters (middle tier — native audio + settled keyframes + companion PDF):** `map_timeline.py` automatically routes static-slide windows (including small picture-in-picture corners) to `audio_plus_keyframes`; for full-frame talking-head or Q&A chapters where speaker movement triggers `freezedetect`, pass `--audio-only --with-keyframes` (or map with `--skip-scene`) to force the middle tier:
  ```text
  python SKILL_DIR/scripts/slice_clip.py SOURCE.mp4 --batch-manifest WORK/timeline.json --output-dir WORK/packets --with-keyframes --audio-ext .m4a
  ```
  This slices `native_video` windows as `.mp4`, extracts compressed mono `.m4a` (or `.opus` / `.wav`) for `audio_plus_keyframes` windows, and reuses the manifest's `scene_changes` to capture settled, perceptually deduplicated keyframes into `packet-NNN-frames/` without rescanning full-fps video.
- **Keyframe receipt checks:** Always inspect `capture.json` / the packet receipt's `truncated`, `scanned_until_seconds`, and `slide_timeline` fields:
  - Opening visual states at `start` are seeded automatically so single-slide or opening slides are never lost.
  - Slide returns reuse the original PNG without wasting tokens while recording the return interval in `slide_timeline` (`is_return: true`) so audio workers know exactly which slide was visible at every timestamp.
  - If `truncated: true`, raise `--max-frames` or split the window before assuming visual coverage.
- **When slicing `.wav`/`.m4a` without `--with-keyframes`:** Always run `capture_frames.py` against the **original source video** (bounded with `--start` and `--end`), never against the audio-only packet.

### 3. Active cross-channel audit while reviewing

- **Speech vs. Slide / Chart:** Read on-screen bullets, table cells, axis directions, units, scales, and legends *while listening*. Speakers frequently misread their own slides, invert definitions aloud, or misstate plotted slopes/axes.
- **Demo, derivation, or data design vs. claimed conclusion:** Check what a live demo, poll, benchmark, derivation, or experiment actually controls for versus what the speaker claims it proves (missing control arms, non-random grouping, baseline priors, confounds, unstated assumptions) so the lesson can state the exact inferential limit concisely.
- **Embedded third-party clips & live interactions:** Inspect embedded explainers/animations with full audio to capture both their core example and any pop-science errors, plus host debriefs, audience Q&As, and impromptu analogies.

### 4. Captions, ASR hygiene, & honest provenance

- **Captions & ASR:** Prefer creator captions via `scripts/clean_vtt.py` (auto-detects YouTube JSON3 and WebVTT, preserves non-overlapping genuine repetition, and supports `--start`/`--end` chapter slicing). When captions are missing or uncertain on code-switched/multilingual speech (e.g., Hinglish), validate and extract bounded audio (`source_ready.py --audio-only`, `slice_clip.py --audio-only`) for language-aware ASR without forcing English-only decoding, and cross-check uncertain terms, qualifiers, and numbers against slides/frames.
- **Honest provenance for non-full-video chapters:** Whenever any chapter or lesson relied on **audio + stills** (middle tier or audio-native runtime) or **captions/ASR + stills** (fallback runtime), tuck one brief, plain-language sentence at the end naming the source channels used and any unrecovered motion or audio intervals — with zero script names, local paths, stream offsets, or frame counts. Attribute vocal emphasis only when audio was directly perceptible; never invent unseen motion or dialogue.

## Acquisition readiness and bounded recovery

When delegating to worker agents, the parent owns media acquisition and validation before dispatch:

- Validate bounded local clips (`<=10 min`) with `python scripts/source_ready.py CLIP --duration SECONDS --min-height PIXELS --receipt RECEIPT.json` (add `--require-audio` when audio matters, or `--audio-only` for middle-tier / fallback audio packets). `source_ready.py` checks stream start offsets, full stream decode, and frame-rate-aware duration tolerances (supporting `--fps 2` and `--fps 0.5` packets cleanly). Require exit 0 before dispatch.
- Keep source recordings strictly read-only. Never copy or transcode an entire multi-hour recording when bounded packets suffice.
- For hosted-video `ffmpeg` remote-MP4 seeks that stall draining an open-ended HTTP stream, test `-request_size 1048576 -initial_request_size 1048576` (via `yt-dlp --downloader-args 'ffmpeg_i:-rw_timeout 15000000 -request_size 1048576 -initial_request_size 1048576'`) after verifying range support; redact expiring signed URLs from durable diagnostics.

## Recovering and placing source figures

1. **Prefer native assets over blurry crops:** Extract crisp images/charts from companion PDFs when they match the recording; capture video frames (`scripts/capture_frames.py`) when the recording adds live annotations, cursor context, tables, or embedded video states not in the slides.
2. **Verify labels at reader size:** Check axis directions (e.g., reversed or non-linear axes), units, legends, and panel titles directly against the original image. Never normalize an unfamiliar label into a different construct.
3. **Place visuals beside their explanation:** Put load-bearing charts, tables, and before/after procedural states right where the learner needs them, with captions that explain *what to notice* rather than merely naming the figure.
4. **Preserve provenance on redraws:** Preserve original encoded bytes and credits on real source images; clearly label any newly drawn teaching schematic as an added diagram rather than recovered source data. Link diagrams as local `.svg` files (`![Alt](figures/diagram.svg)`) rather than pasting raw inline `<svg>`.
