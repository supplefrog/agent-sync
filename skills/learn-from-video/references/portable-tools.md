# Local media tools & non-native inspection

Use only the command you need. Replace `S` with this skill’s `scripts` directory and `W` with fresh scratch space outside checked-out repos; delete `W` after delivery. Captions need Python only; media tools need FFmpeg and ffprobe; contact sheets also need Pillow. Times are in seconds.

## Choose the right visual tool

| Need | Tool | Notes |
|---|---|---|
| Transcript search / low-token chapter reading | `clean_vtt.py` | `--find` + `--context` retrieves passages in one call; `--format compact` cuts tokens ~50% and flags `>=30s` caption gaps. |
| Fast visual inspection of a short window (`<=180s`) | `frame_sheet.py` | Single FFmpeg pass; prints displayed `source WxH` for immediate `--crop`/`--pair` coords; `--every-frame` gives exact decoded PTS. |
| Whole-recording visual orientation (`>180s`) | `scout_video.py` | Sparse timestamped contact sheet across long recordings (approximate seek times). |
| Clean archival figures or settled slide returns | `capture_frames.py` | Full-resolution PNGs without burned-in timestamps + `--scene-threshold` dedup (`slide_timeline`). **Always target the source video, never audio-only packets.** |
| Unspoken visual discovery across long archives | Local **VideoSeek** (optional) | Loopback `http://127.0.0.1:8765/api/v1` or `18765` (`text_search` / `image_search`, 1–2 fps FG-CLIP2). Visual locator only, never proof of coverage or sub-second timing. |

## 1. Search and read captions (`clean_vtt.py`)

Both WebVTT and YouTube JSON3 work. Locate distinctive phrases (with optional `--context SECONDS` to return merged surrounding passages in one call) or read chapters in compact mode:

```text
python S/clean_vtt.py captions.json3 --find "pressure drop" "pressure loss" --context 30 --format compact
python S/clean_vtt.py captions.vtt --start 1800 --end 2160 --format compact --duration 3600
```

- `--format compact` preserves all cleaned words and speaker changes under 30-second anchors and marks true silent gaps (`>=30s` between cue ends and starts), plus leading/trailing gaps within the selected `--start`/`--end` window when bounded or `--duration` is passed, so silent demos and off-mic Q&As stand out immediately. Omit `--format compact` when exact per-cue timestamps are needed.
- If a visual event is unspoken, query an already-running local **VideoSeek** index (`text_search` / `image_search` on `127.0.0.1:8765/api/v1` or `18765`; see the `sequence-director` skill for Windows launch flags) or run `scout_video.py`:

```text
python S/scout_video.py SOURCE.mp4 --output W/map.jpg --count 12 --cols 4
```

## 2. Inspect missing visual details (`frame_sheet.py` & `capture_frames.py`)

Start with a low-cost overview sheet (`<=180s`). `frame_sheet.py` prints the rotation-adjusted `source WxH` directly to stdout so you can compute `--crop X Y W H` (left, top, width, height in displayed source pixels) without an extra `ffprobe` call. Use `.png` for tiny text or numbers.

```text
python S/frame_sheet.py SOURCE.mp4 --start 78 --end 92 --tiles 8 --output W/overview.jpg
python S/frame_sheet.py SOURCE.mp4 --start 82.1 --end 82.4 --crop 80 120 400 240 --every-frame --tiles 24 --size 360 --output W/action.png
python S/frame_sheet.py SOURCE.mp4 --start 82.1 --end 82.4 --crop 80 120 400 240 --pair 1480 40 320 120 --every-frame --tiles 24 --size 360 --output W/paired.png
```

- `--pair X Y W H` places a second synchronized region from the exact same frame beside `--crop` (useful for pairing an edit control with a distant counter). Verify their original spatial relationship on the overview.
- Default `frame_sheet.py` mode ranks visual changes across up to ~240 samples and can skip brief flashes or gradual builds. **For exact order, counts, timing, or typed edits**, narrow to the transition and pass `--every-frame` (capped at 4 megapixels; if it exceeds budget, split into adjacent `[start, end)` intervals rather than accepting subsampling). Compare the last clear state before the change, test competing orders against intermediate frames and end states, and distinguish typed inputs from accepted results. Check printed PTS timestamps for continuity; occluded hand/cursor actions remain uncertain even at every frame.
- For clean archival figures or settled slide decks (always against the **original source video**):

```text
python S/capture_frames.py SOURCE.mp4 --output W/still --times 82.1 --reason "Capture chart axes"
python S/capture_frames.py SOURCE.mp4 --output W/slides --scene-threshold 0.25 --start 1800 --end 1890 --settle-seconds 0.5 --reason "Capture distinct slide states"
```

Check `slide_timeline` for slide returns and verify `truncated` / `scanned_until_seconds` before assuming visual coverage.

## 3. Bounded clips, missing speech & external-media validation

When delegating motion-heavy or uncaptioned spans to a video-native model, or slicing bounded audio/video packets under harness size limits (`--max-bytes` defaults to `23000000`, ~21.9 MiB):

```text
python S/slice_clip.py SOURCE.mp4 --start 1800 --duration 90 --audio-only --output W/audio.m4a --receipt W/audio.json
python S/slice_clip.py SOURCE.mp4 --start 1800 --duration 90 --output W/clip.mp4 --receipt W/clip.json
```

- Pass `source_origin_seconds` from clip receipts as `--source-origin` when running clip-local sheets or captions so timestamps stay in original source time.
- **External / untrusted media validation only:** `slice_clip.py` already encodes, probes, and hashes its own packets, so do not run a redundant `source_ready.py` pass on freshly sliced packets. Use `source_ready.py` for full output-decode validation on externally downloaded or untrusted bounded clips (`--require-audio` for video+audio; `--audio-only` for audio packets):

```text
python S/source_ready.py W/ext-clip.mp4 --duration 90 --min-height 480 --require-audio --receipt W/ready.json
python S/source_ready.py W/ext-audio.m4a --duration 90 --audio-only --receipt W/audio-ready.json
```

For multi-hour recordings, adaptive `.m4a` + keyframe batch slicing, and deterministic coverage verification, see [long-recordings.md](long-recordings.md).
