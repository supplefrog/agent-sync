# Portable tools and fresh-workspace operation

Resolve `SKILL_DIR` to the loaded skill directory; none of these scripts depends on a prior project. Keep temporary slices, contact sheets, and scratch renders outside checked-out project repos (e.g., a temp/scratch directory) and clean them up after delivery.

## Prerequisites

- **Timeline mapping, scouting, slicing, readiness, linting, and frame capture:** Python 3, `ffmpeg`, `ffprobe`, and `Pillow` (for `scout_video.py`).
- **Optional offline HTML reader:** `markdown`, `beautifulsoup4`, and `Pillow`; browser checks additionally use `websockets` + an installed Chromium browser. Never silently install missing packages without authorization.

## 1. Automated timeline mapping & visual scouting

Map a long recording using `silencedetect` + scene-change detection into a structured manifest with **10–15s boundary overlaps** (for both Path A and Path B multi-hour runs):

```text
python SKILL_DIR/scripts/map_timeline.py SOURCE.mp4 --output WORK/timeline.json --overlap 12
```

Pair with a fast timestamped contact sheet without decoding the whole file:

```text
python SKILL_DIR/scripts/scout_video.py SOURCE.mp4 --output WORK/scout.jpg --count 20 --cols 5 --manifest WORK/scout.json
```

`scout_video.py` supports `--start`, `--end`, `--interval` (seconds), `--tile-width` (default 320), and `--source-origin`. Both tools reject playlists/reference demuxers, never modify source media, and refuse to overwrite existing files. *(Optional: if a local **VideoSeek** index is already installed on a huge local archive, it can accelerate semantic visual search, though it is never required.)*

## 2. Bounded clip, middle-tier audio, & batch slicing

Slice a single compact `.mp4` packet (<=10 min), extract audio for the **Native Audio + Scene-Deduped Keyframes** middle tier or fallback ASR (`--audio-only`), or batch-slice an entire manifest from `map_timeline.py`:

```text
# Native-video watchable clip (720p, CRF 28, AAC 64k, faststart)
python SKILL_DIR/scripts/slice_clip.py SOURCE.ts --start 3400 --duration 180 --output WORK/clip-01.mp4 --receipt WORK/clip-01.json

# High-coupling multi-hour slide packet (8–10 min, 2 fps, CRF 30, mono 48k AAC -> ~1 MB/min)
python SKILL_DIR/scripts/slice_clip.py SOURCE.ts --start 3400 --duration 480 --fps 2 --crf 30 --mono --audio-bitrate 48k --output WORK/ch01-p1.mp4 --receipt WORK/ch01-p1.json

# Middle-tier native audio or Path B fallback ASR audio
python SKILL_DIR/scripts/slice_clip.py SOURCE.ts --start 3400 --duration 480 --audio-only --output WORK/ch01-p1.wav --receipt WORK/ch01-p1-audio.json

# Batch-slice windows from map_timeline.py manifest
python SKILL_DIR/scripts/slice_clip.py SOURCE.ts --batch-manifest WORK/timeline.json --output-dir WORK/packets
```

Records exact `source_origin_seconds`, `actual_duration_seconds`, `sha256`, and `clip -> source` timestamp mapping. Enforces size budget (`--max-bytes`, default 50 MB) and read-only source invariance.

## 3. Source readiness gate (before worker delegation)

Validate a bounded video or audio packet (<=10 min) with full stream decode before dispatching a worker:

```text
# Video packet readiness
python SKILL_DIR/scripts/source_ready.py WORK/clip-01.mp4 --duration 180 --min-height 480 --require-audio --receipt WORK/source-ready.json

# Audio-only readiness (middle-tier native audio & Path B fallback)
python SKILL_DIR/scripts/source_ready.py WORK/ch01-p1.wav --audio-only --duration 480 --receipt WORK/ch01-ready.json
```

Exit 0 confirms decodable media covering the expected interval; it does not certify semantic fidelity. Failed checks atomically invalidate any stale receipt.

## 4. Captions (JSON3/VTT) & scene-deduped frame capture

Clean YouTube **JSON3** or **WebVTT** captions into deduplicated timestamped Markdown/JSON, optionally sliced to one chapter window (`--start`/`--end`):

```text
python SKILL_DIR/scripts/clean_vtt.py WORK/captions.json3 --start 1800 --end 3600 --format markdown
python SKILL_DIR/scripts/clean_vtt.py WORK/captions.vtt --format markdown
```

Capture high-res PNG frames either at explicit timestamps (up to 12 per reviewed batch) or automatically deduplicated on scene changes (`--scene-threshold`) for the middle tier and Path B visual verification:

```text
# Targeted stills for figures or specific transitions
python SKILL_DIR/scripts/capture_frames.py WORK/clip-01.mp4 --output WORK/frames-01 --times 0 45 92.5 --source-origin 3400 --reason "Capture chart axes and live table"

# Scene-deduped keyframes (middle tier & Path B chapter sweeps)
python SKILL_DIR/scripts/capture_frames.py WORK/clip-01.mp4 --output WORK/frames-scene --scene-threshold 0.25 --source-origin 3400 --reason "Capture distinct slide and chart states"
```

## 5. Deterministic Reduce lint gate

Before delivery or HTML rendering, run `lint_lesson.py` on the merged Markdown lesson to catch pipeline leakage (script names, local paths, clip offsets, frame counts), broken citations/timestamps, heading issues, and boilerplate disclaimers:

```text
python SKILL_DIR/scripts/lint_lesson.py WORK/lesson.md
```

## 6. Universal Layered Scholarly Offline Reader

Write the lesson as standard Markdown and render a self-contained, zero-network single-file HTML reader:

```text
python SKILL_DIR/scripts/render_lesson.py WORK/lesson.md WORK/reader-v1.html
python SKILL_DIR/scripts/check_reader.py WORK/reader-v1.html --output WORK/render-check-01
```

**Supported authoring conventions & built-in reader features:**
- **Single `#` title, figures, and reveals:** Local image paths with descriptive alt text, italic-only paragraph immediately after an image for `<figcaption>`, and `<details markdown="1"><summary>Check your answer</summary>` for collapsible self-checks.
- **Quiet epistemic marginalia:** Blockquotes starting with `> **Correction:**`, `> **Design limit:**`, `> **Modern update:**`, or `> [!CORRECTION]` / `> [!LIMIT]` / `> [!UPDATE]` render as subtle left-rule `<aside class="epistemic-note ...">` marginalia with accessible WCAG AA eyebrows.
- **Automatic tabular timestamps:** Standalone inline-code timestamps or ranges (e.g., `` `01:40:15` ``, `` `01:40:15–01:41:40` ``, `` `14:22` ``) automatically render as muted tabular sans-serif `<span class="ts-badge">` badges (while regular inline code and fenced code blocks remain untouched).
- **Inline citation popovers:** Inline `[N]` citations matching `[N] https://... — Title` entries under `## Sources` or `## References` become interactive `.citation` links opening a floating source preview popover (title, external link, and "Jump to References") without losing scroll position — falling back to native `#source-N` anchors when JS is disabled.
- **Offline search (`/`), theme toggle, & accessibility:** Single-row reading bar combining Contents disclosure, instant offline `/` search modal (`#search-dialog`) with highlighted snippets across headings/passages/notes/tables/figures, and persisted Light/Dark theme toggle (`data-theme` + `color-scheme` with zero FOUC), plus pointer-vs-keyboard focus modality, print styles, and full no-JS legibility.
- **Security & mechanical verification:** `render_lesson.py` embeds local images byte-identically with content-detected MIME, sanitizes active HTML/SVG, never overwrites existing files, and bundles zero external assets. `check_reader.py` checks offline rendering at 320/768/1440px, figure zoom modal, Escape/focus restoration, and disclosures in a disposable browser profile.

## Maintenance tests

```text
python SKILL_DIR/scripts/test_source_ready.py
python SKILL_DIR/scripts/test_video_scouting.py
python SKILL_DIR/scripts/test_portable_tools.py
```

After changing tools, run `scripts/test_portability_smoke.py CLIP --duration SECONDS --output NEW_DIR` to verify isolated fresh-workspace execution.
