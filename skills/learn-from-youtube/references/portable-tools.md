# Portable tools and fresh-workspace operation

Resolve `SKILL_DIR` to the loaded skill directory; none of these scripts depends on a prior project. Keep temporary slices, contact sheets, and scratch renders outside checked-out project repos (e.g., a temp/scratch directory) and clean them up after delivery.

## Prerequisites

- **Video scouting, slicing, readiness, and frame capture:** Python 3, `ffmpeg`, `ffprobe`, and `Pillow` (for `scout_video.py`).
- **Optional offline HTML reader:** `markdown`, `beautifulsoup4`, and `Pillow`; browser checks additionally use `websockets` + an installed Chromium browser. Never silently install missing packages without authorization.

## 1. Timeline scouting (Native-Video & Fallback)

Map a long local recording into a timestamped contact sheet in seconds without decoding the whole file:

```text
python SKILL_DIR/scripts/scout_video.py SOURCE.mp4 --output WORK/scout.jpg --count 20 --cols 5 --manifest WORK/scout.json
```

Supports `--start`, `--end`, `--interval` (seconds), `--tile-width` (default 320), and `--source-origin` (offset in original recording seconds). Rejects playlists/reference demuxers, never modifies source, and refuses to overwrite existing files.

## 2. Bounded clip or audio slicing (Native-Video & Fallback)

Slice a compact, watchable `.mp4` packet (<=10 min) for direct native-video ingestion (`read_file`), or extract mono 16 kHz audio (`--audio-only`) for fallback ASR:

```text
# Native-video watchable clip (720p, CRF 28, AAC 64k, faststart)
python SKILL_DIR/scripts/slice_clip.py SOURCE.ts --start 3400 --duration 180 --output WORK/clip-01.mp4 --receipt WORK/clip-01.json

# Large/multi-hour slide lecture packet (8–10 min, 2 fps, CRF 30, mono 48k AAC -> ~1 MB/min, ~7x faster)
python SKILL_DIR/scripts/slice_clip.py SOURCE.ts --start 3400 --duration 480 --fps 2 --crf 30 --mono --audio-bitrate 48k --output WORK/ch01-p1.mp4 --receipt WORK/ch01-p1.json

# Fallback bounded audio extraction for ASR
python SKILL_DIR/scripts/slice_clip.py SOURCE.ts --start 3400 --duration 180 --audio-only --output WORK/clip-01.wav --receipt WORK/clip-01-audio.json
```

Records exact `source_origin_seconds`, `actual_duration_seconds`, `sha256`, and `clip -> source` timestamp mapping. Enforces size budget (`--max-bytes`, default 50 MB) and read-only source invariance.

## 3. Source readiness gate (before worker delegation)

Validate a bounded clip (<=10 min) with full stream decode before dispatching a worker:

```text
python SKILL_DIR/scripts/source_ready.py WORK/clip-01.mp4 --duration 180 --min-height 480 --require-audio --receipt WORK/source-ready.json
```

Exit 0 confirms decodable media covering the expected interval; it does not certify semantic fidelity. Failed checks atomically invalidate any stale receipt.

## 4. Captions & targeted still-frame capture

Clean WebVTT captions into timestamped Markdown/JSON without rolling duplicates:

```text
python SKILL_DIR/scripts/clean_vtt.py WORK/captions.vtt --format markdown
```

Capture up to 12 high-res PNG frames per reviewed batch (non-native fallback or selecting source figures for inclusion in a lesson):

```text
python SKILL_DIR/scripts/capture_frames.py WORK/clip-01.mp4 --output WORK/frames-01 --times 0 45 92.5 --source-origin 3400 --reason "Capture chart axes and live table"
```

## 5. Optional offline HTML reader

Write the lesson as standard Markdown (single `#` title, local image paths with descriptive alt text, italic-only paragraph after an image for `<figcaption>`, `<details markdown="1"><summary>Check your answer</summary>` for reveals), then render and check offline:

```text
python SKILL_DIR/scripts/render_lesson.py WORK/lesson.md WORK/reader-v1.html
python SKILL_DIR/scripts/check_reader.py WORK/reader-v1.html --output WORK/render-check-01
```

`render_lesson.py` embeds local images byte-identically with MIME detected from content, sanitizes active HTML/SVG, and never overwrites existing files. `check_reader.py` tests offline rendering at 320/768/1440px, zoom dialog, Escape/focus restoration, and disclosures in a disposable browser profile.

## Maintenance tests

```text
python SKILL_DIR/scripts/test_source_ready.py
python SKILL_DIR/scripts/test_video_scouting.py
python SKILL_DIR/scripts/test_portable_tools.py
```

After changing tools, run `scripts/test_portability_smoke.py CLIP --duration SECONDS --output NEW_DIR` to verify isolated fresh-workspace execution.
