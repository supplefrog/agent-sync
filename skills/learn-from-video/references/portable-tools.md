# Portable tools and fresh-workspace operation

Resolve `SKILL_DIR` to the loaded skill directory; none of these scripts depends on a prior project. Keep temporary slices, contact sheets, and scratch renders outside checked-out project repos (e.g., a temp/scratch directory) and clean them up after delivery.

## Prerequisites

- **Timeline mapping, scouting, slicing, readiness, linting, and frame capture:** Python 3, `ffmpeg`, `ffprobe`, and `Pillow` (required for `scout_video.py`, optional for perceptual slide dedup in `capture_frames.py`).
- **Optional offline HTML reader:** `markdown`, `beautifulsoup4`, and `Pillow`; browser checks additionally use `websockets` + an installed Chromium browser. Never silently install missing packages without authorization.

## 1. Automated full-coverage timeline mapping & visual scouting

Map a long recording using `silencedetect` + `freezedetect` + `scenedetect` into a full-coverage `[0, duration]` manifest (`packets` + explicit `skipped_spans`) with **10–15s boundary overlaps**:

```text
python SKILL_DIR/scripts/map_timeline.py SOURCE.mp4 --output WORK/timeline.json --overlap 12
```

Pair with a fast timestamped contact sheet for orientation (clamped safely to video stream duration):

```text
python SKILL_DIR/scripts/scout_video.py SOURCE.mp4 --output WORK/scout.jpg --count 20 --cols 5 --manifest WORK/scout.json
```

`map_timeline.py` supports `--silence-db`, `--min-silence`, `--scene-threshold`, `--packet-duration`, `--overlap`, `--freeze-noise`, `--freeze-duration`, `--timeout`, and `--skip-scene`. `scout_video.py` supports `--start`, `--end`, `--count`, `--interval` (capped at 60 tiles, flagged via `interval_capped`), `--tile-width` (default 320), and `--source-origin`. Both tools reject playlists/reference demuxers, handle non-ASCII metadata safely on Windows/POSIX, never modify source media, and atomically protect existing output files.

*(Optional local archive accelerator: if **VideoSeek** is installed and running on loopback `http://127.0.0.1:8765/api/v1` or `18765`, its `text_search` / `image_search` endpoints can locate specific topics or slides across multi-lecture archives before slicing, though it never replaces `map_timeline.py` for exhaustive single-recording coverage.)*

## 2. Bounded clip, middle-tier audio, & one-command batch slicing

Slice a single compact `.mp4` packet (`<=10 min`), extract mono audio (`--audio-only` supporting `.wav`, `.m4a`, `.opus`, `.mp3`, `.ogg`, `.flac`), or batch-slice an entire manifest — optionally extracting settled, perceptually deduped keyframes and slide-return timelines in the same command (`--with-keyframes`):

```text
# Native-video watchable clip (720p, CRF 28, AAC 64k, faststart)
python SKILL_DIR/scripts/slice_clip.py SOURCE.ts --start 3400 --duration 180 --output WORK/clip-01.mp4 --receipt WORK/clip-01.json

# Low-motion slide-only packet (8–10 min, 2 fps, CRF 30, mono 48k AAC; keep higher/native FPS for live motion/UI demos)
python SKILL_DIR/scripts/slice_clip.py SOURCE.ts --start 3400 --duration 480 --fps 2 --crf 30 --mono --audio-bitrate 48k --output WORK/ch01-p1.mp4 --receipt WORK/ch01-p1.json

# Single middle-tier / fallback audio packet (.m4a or .opus cuts upload size ~5x vs .wav)
python SKILL_DIR/scripts/slice_clip.py SOURCE.ts --start 3400 --duration 480 --audio-only --output WORK/ch01-p1.m4a --receipt WORK/ch01-p1-audio.json

# One-command adaptive batch slice: .mp4 for high-coupling windows + .m4a & settled keyframes for audio_plus_keyframes windows
python SKILL_DIR/scripts/slice_clip.py SOURCE.ts --batch-manifest WORK/timeline.json --output-dir WORK/packets --with-keyframes --audio-ext .m4a --receipt WORK/batch.json
```

`slice_clip.py` uses exclusive temp staging (never clobbering or deleting existing targets on error), validates manifest contiguity against `skipped_spans`, maps `-map 0:a:0` consistently with `map_timeline.py`, and records `requested_start_seconds`, `requested_end_seconds`, `source_origin_seconds` (`requested_start_plus_origin`), `actual_duration_seconds`, `sha256`, and `keyframes` receipts.

## 3. Source readiness gate (before worker delegation)

Validate a bounded video or audio packet (`<=10 min`) with full stream decode, stream start-offset check, and frame-rate-aware duration tolerance (passing valid `--fps 2` and `--fps 0.5` packets cleanly):

```text
# Video packet readiness
python SKILL_DIR/scripts/source_ready.py WORK/clip-01.mp4 --duration 180 --min-height 480 --require-audio --receipt WORK/source-ready.json

# Audio-only readiness (middle-tier native audio & fallback ASR)
python SKILL_DIR/scripts/source_ready.py WORK/ch01-p1.m4a --audio-only --duration 480 --receipt WORK/ch01-ready.json
```

Exit 0 confirms decodable media covering the expected interval; it does not certify semantic fidelity. Failed checks atomically invalidate any stale receipt.

## 4. Captions (JSON3/VTT) & settled scene-deduped frame capture

Clean YouTube **JSON3** or **WebVTT** captions into deduplicated timestamped Markdown/JSON (preserving genuine non-overlapping speech repetition while trimming rolling-caption overlap), optionally sliced to one chapter window (`--start`/`--end`):

```text
python SKILL_DIR/scripts/clean_vtt.py WORK/captions.json3 --start 1800 --end 3600 --format markdown
python SKILL_DIR/scripts/clean_vtt.py WORK/captions.vtt --format markdown
```

Capture high-res PNG frames from the **source video** (not audio-only packets) either at explicit timestamps (`--times`, up to 12 per batch), via scene detection (`--scene-threshold`), or reusing precomputed timestamps (`--scene-times`):

```text
# Targeted stills for figures or specific transitions
python SKILL_DIR/scripts/capture_frames.py SOURCE.mp4 --output WORK/frames-01 --times 0 45 92.5 --source-origin 3400 --reason "Capture chart axes and live table"

# Settled, perceptually deduped keyframes (seeds opening frame at --start, records slide returns in slide_timeline)
python SKILL_DIR/scripts/capture_frames.py SOURCE.mp4 --output WORK/frames-scene --scene-threshold 0.25 --start 3400 --end 3880 --settle-seconds 0.5 --sample-fps 1 --source-origin 0 --reason "Capture distinct slide and chart states"
```

Scene mode always captures the opening state at `--start` (disable with `--no-seed-start`), waits `--settle-seconds` (default `0.5s`) for crossfades/builds to settle, uses two-stage seeking on indexed containers and accurate post-input decoding on unindexed MPEG-TS, deduplicates repeats color-aware perceptually while recording every return in `slide_timeline`, reports `truncated`, `omitted_candidates`, and `scanned_until_seconds`, and exits non-zero if zero frames are captured.

## 5. Deterministic Reduce lint gate

Before delivery or HTML rendering, run `lint_lesson.py` on the merged Markdown lesson (or across multiple chapter files):

```text
python SKILL_DIR/scripts/lint_lesson.py WORK/lesson.md
python SKILL_DIR/scripts/lint_lesson.py WORK/lesson.md --strict --json
```

Sharing `scripts/lesson_grammar.py` with `render_lesson.py`, it enforces: single `#` H1 heading, unique heading slugs, valid `[N]` citations matching `## Sources` or `## References` (`###` supported too), prose-only leakage checks (Windows/Unix private paths, `packet-NNN.*`, prose `frame-NNN.png`, script names, clip offsets, frame-count logs — without breaking fenced code blocks or relative deliverable figure links), no raw `$...$`/`$$...$$` LaTeX in prose (allowing Unicode and `<math>` MathML), no inline `<svg>`, no accidental backticked formatting/control HTML (allowing code generics like `` `Vec<T>` `` and HTML tutorial tags like `` `<div>` ``), no literal `~~` strikethrough, valid timestamp ranges, blank lines before lists, and captioned images; plus warnings for boilerplate CYA disclaimers, noncontiguous source IDs, mixed style, and missing `<details>` retrieval checks.

## 6. Universal Layered Scholarly Offline Reader

Render any standard Markdown lesson into a self-contained, zero-network single-file HTML reader (supports `--lang` or frontmatter `lang:`):

```text
python SKILL_DIR/scripts/render_lesson.py WORK/lesson.md WORK/reader-v1.html --lang en
python SKILL_DIR/scripts/check_reader.py WORK/reader-v1.html --output WORK/render-check-01
```

**Supported authoring conventions & built-in reader features:**
- **Single `#` title, Unicode headings, figures, equations, and reveals:** Local images (including percent-encoded paths and static `.svg` files with local `url("#id")`) with alt text and italic `<figcaption>`, safe Presentation MathML (`<math>`) for offline STEM equations, preserved `language-*` classes on code blocks, safe table column alignment and row/col header `scope`, and `<details markdown="1"><summary>Check your answer</summary>` checks (expanded automatically on `beforeprint` and restored on `afterprint`).
- **Quiet epistemic marginalia:** Blockquotes starting with `> **Correction:**`, `> **Design limit:**`, `> **Modern update:**`, or `> [!CORRECTION]` / `> [!LIMIT]` / `> [!UPDATE]` render as accessible `<div class="epistemic-note ..." role="note">` marginalia.
- **Automatic tabular timestamps:** Standalone inline-code `HH:MM:SS` or two-digit `MM:SS` spans/ranges render as muted tabular `<span class="ts-badge">` badges while leaving short ratios (`` `1:10` ``) and code blocks untouched.
- **Inline citation popovers:** `[N]` markers matching `## Sources` or `## References` (lists, single paragraphs, or tight multi-line blocks with Markdown links and balanced-parenthesis URLs) open a scroll-aware, keyboard-managed floating source preview popover with Escape/Tab focus return and fallback `#source-N` links when JS is off.
- **Spoiler-free offline search (`Ctrl+K` & toggleable `/`), theme toggle, & accessibility:** Single-row reading bar combining Contents disclosure, instant offline search across headings, passages, notes, tables, figures, and `<dl>` terms (indexing `<details>` summaries only so hidden answers stay unspoiled, with a WCAG 2.1.4 opt-out toggle for `/`), Light/Dark theme toggle + CSS `prefers-color-scheme: dark` no-JS fallback, WCAG ≥3:1 input borders and ≥4.5:1 text contrast, forced-colors/reduced-motion/print polish, and clean no-JS degradation.
- **Security & mechanical verification:** `render_lesson.py` embeds local images byte-identically with content-detected MIME, rejects inline `<svg>` and active HTML/SVG, validates all IDs/anchors post-transform, never overwrites existing files, and bundles zero external assets. `check_reader.py` runs real headless Chromium/Edge checks across 320/768/1440px, Light & Dark contrast sweeps, figure lightbox, search + WCAG 2.1.4 opt-out, citation popover, disclosures + print hooks, pointer/keyboard modality, forced colors, no-JS mode, and zero runtime errors or network attempts.

## Maintenance tests

Run with `markdown`, `beautifulsoup4`, `Pillow`, and `PyYAML` available (e.g. via `uv run --with markdown --with beautifulsoup4 --with pillow --with pyyaml python ...`):

```text
python SKILL_DIR/scripts/test_source_ready.py
python SKILL_DIR/scripts/test_video_scouting.py
python SKILL_DIR/scripts/test_v22_tooling.py
python SKILL_DIR/scripts/test_portable_tools.py
```

After changing tools, run `scripts/test_portability_smoke.py CLIP --duration SECONDS --output NEW_DIR` (with `websockets` available) to verify isolated fresh-workspace execution end to end.
