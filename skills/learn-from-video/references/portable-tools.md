# Local media tools & non-native inspection

Run only the command you need. `S` is this skill’s `scripts` directory. `W` is fresh scratch space outside checked-out repos; delete it after delivery. Captions need Python only, media tools add FFmpeg and ffprobe, and contact sheets add Pillow. Times are in seconds.

## Choose a tool

| Need | Tool | Notes |
|---|---|---|
| Search or read a transcript | `clean_vtt.py` | WebVTT or YouTube JSON3. |
| See a short window (`<=180s`) | `frame_sheet.py` | One decode, exact timestamps, optional crop. |
| Map a whole recording (`>180s`) | `scout_video.py` | Sparse contact sheet with approximate seek times. |
| Keep clean figures or settled slides | `capture_frames.py` | Full-resolution PNGs with no burned-in timestamps. **Use the source video, never an audio-only packet.** |
| Send a bounded clip to another model | `slice_clip.py` | Watchable `.mp4` or compact `.m4a` under attachment limits. |
| Check a downloaded or untrusted clip | `source_ready.py` | Full decode, duration, hash and receipt. |
| Find an unspoken visual in a large archive | Local **VideoSeek** (optional) | `text_search` / `image_search` on an already-running `http://127.0.0.1:8765/api/v1` or port `18765` (1–2 fps FG-CLIP2). A visual locator, never proof of coverage or sub-second timing. Windows launch flags are in the `sequence-director` skill. |

## 1. Find the passage

```text
python S/clean_vtt.py captions.json3 --find "pressure drop" "pressure loss" --context 30 --format compact
python S/clean_vtt.py captions.vtt --start 1800 --end 2160 --format compact --duration 3600
python S/scout_video.py SOURCE.mp4 --output W/map.jpg --count 12 --cols 4
```

- `--context SECONDS` returns merged passages around each match in one call.
- `--format compact` cuts tokens by about half. It keeps every cleaned word and speaker change under 30-second anchors and marks caption gaps of `>=30s`, so silent demos and off-mic Q&As stand out. Listen to and look at a gap before calling it empty. Gaps at the start and end of the window appear when it is bounded or `--duration` is passed. Omit it when you need per-cue timestamps.
- When a visual event is unspoken, use `scout_video.py` or VideoSeek.

## 2. Inspect what captions cannot show

First replay the passage natively, or cut a bounded clip (section 3) and play that, before sending it to another model. Use frames for two different problems:

- **Illegible:** a label, number or control is too small. Crop it.
- **Undersampled:** the picture is clear, but native playback can misorder rapid actions, exact counts, typed edits or brief states. Inspect every frame of a short window in the original.

Start with a low-cost overview. It prints the rotation-adjusted `source WxH`, so you can work out `--crop X Y W H` (left, top, width, height in displayed source pixels) without an extra probe. Use `.png` for tiny text or numbers.

```text
python S/frame_sheet.py SOURCE.mp4 --start 78 --end 92 --tiles 8 --output W/overview.jpg
python S/frame_sheet.py SOURCE.mp4 --start 82.1 --end 82.4 --crop 80 120 400 240 --every-frame --tiles 24 --size 360 --output W/action.png
python S/frame_sheet.py SOURCE.mp4 --start 82.1 --end 82.4 --crop 80 120 400 240 --pair 1480 40 320 120 --every-frame --tiles 24 --size 360 --output W/paired.png
```

- The default mode ranks visual changes across up to ~240 samples and can miss brief flashes or gradual builds. For exact order, counts, timing or typed edits, narrow to the transition and pass `--every-frame`. Sheets are capped at 4 megapixels; split a larger range into adjacent `[start, end)` intervals instead of accepting subsampling.
- Compare the last clear state before a change, test competing orders against intermediate and end states, and separate typed input from accepted results. Check printed timestamps for continuity. Occluded hand or cursor actions stay uncertain even at every frame.
- `--pair X Y W H` places a second region from the same frame beside `--crop`, such as an edit control and a distant counter. Confirm their real positions on the overview.

For figures and settled slides:

```text
python S/capture_frames.py SOURCE.mp4 --output W/still --times 82.1 --reason "Capture chart axes"
python S/capture_frames.py SOURCE.mp4 --output W/slides --scene-threshold 0.25 --start 1800 --end 1890 --settle-seconds 0.5 --reason "Capture distinct slide states"
```

Repeated slides share one image; `slide_timeline` records each return. Check `truncated` and `scanned_until_seconds` before assuming visual coverage.

## 3. Cut or validate a bounded clip

```text
python S/slice_clip.py SOURCE.mp4 --start 1800 --duration 90 --audio-only --output W/audio.m4a --receipt W/audio.json
python S/slice_clip.py SOURCE.mp4 --start 1800 --duration 90 --output W/clip.mp4 --receipt W/clip.json
python S/source_ready.py W/ext-clip.mp4 --duration 90 --min-height 480 --require-audio --receipt W/ready.json
python S/source_ready.py W/ext-audio.m4a --duration 90 --audio-only --receipt W/audio-ready.json
```

- Pass `source_origin_seconds` from a clip receipt as `--source-origin` when running sheets or captions on that clip, so timestamps stay in original source time.
- `slice_clip.py` already probes and hashes its own output. Run `source_ready.py` only on external media.

For multi-hour recordings, continue with [long recordings](long-recordings.md).
