# Local media tools

Use just the needed command. Replace `S` with this skill’s scripts directory and `W` with fresh scratch space. Clean up after delivery. Captions need Python only. Media needs FFmpeg and ffprobe. Sheets also need Pillow.

## Find the passage

For a long recording, search a timed transcript locally. Try distinctive terms or variants. The first command shows up to 12 matching cue starts spread over all matches. Then read the surrounding passage. For a full lesson, read each chapter in turn. Search hits alone omit quiet demos and other topics.

```text
python S/clean_vtt.py captions.json3 --find "pressure drop" "pressure loss"
python S/clean_vtt.py captions.vtt --start 1800 --end 2160 --format compact
python S/scout_video.py SOURCE.mp4 --output W/map.jpg --count 12 --cols 4
```

VTT and JSON3 both work. Compact mode keeps all cleaned words under the first cue time of each group (up to 30 seconds). Omit it for precise cue starts. Use chapters, an existing VideoSeek index or a sparse scout when terms fail. Scout times are approximate. For unclear boundaries, `python S/map_timeline.py SOURCE.mp4 --output W/map.json --overlap 12` maps scenes, freezes and silence. Verify proposed skips, including silent motion. With `--skip-scene` silent visuals are unexamined.

## Read the missing detail

For a known state use one sharp still. For a changing passage open one small sheet. Find the relevant area on a whole frame and crop it in source pixels (left, top, width, height). Use PNG for tiny type. Review the result before spending more.

```text
python S/capture_frames.py SOURCE.mp4 --output W/still --times 82.1 --reason "Locate the panel"
python S/frame_sheet.py SOURCE.mp4 --start 78 --end 92 --tiles 8 --output W/overview.jpg
python S/frame_sheet.py SOURCE.mp4 --start 82.1 --end 82.4 --crop 80 120 400 240 --every-frame --tiles 24 --size 360 --output W/action.png
```

For distant controls, add `--pair X Y W H` alongside `--crop`. The first crop appears on the left and the second on the right, both from the same frame. Check their original spatial relationship on the overview.

Each sheet covers up to 180 seconds, with a 4-megapixel ceiling. Use short windows. Default mode ranks changes among roughly 240 or fewer samples plus a brief tail. It can miss a flash, a gradual build or an unchanged-looking label. **For order, counts or timing**, narrow to the transition and use `--every-frame`. It fails if the frames exceed the budget. Split into adjacent [start, end) intervals or reduce tile size. Check continuity using the printed frame times. A hidden gesture remains uncertain even with every frame.

For slides, use `capture_frames.py` with `--scene-threshold 0.25 --start 1800 --end 1890 --settle-seconds 0.5` instead of `--times`. Reuse known `--scene-times` when available. Check `slide_timeline` for returns and `truncated`, `scanned_until_seconds` and omitted candidates for gaps. Recheck short overlays separately.

## Recover speech or handle input limits

When picture works but audio is inaccessible, prefer available timed captions or separate audio. Listen for uncertain numbers, code-switching or sound cues if possible. Check a shared event near each end for drift. Caption gaps do not establish silence.

```text
python S/slice_clip.py SOURCE.mp4 --start 1800 --duration 90 --audio-only --output W/audio.m4a --receipt W/audio.json
python S/slice_clip.py SOURCE.mp4 --start 1800 --duration 90 --output W/clip.mp4 --receipt W/clip.json
```

Keep full frame rate for motion. Reduce static slides first if constrained. Check cumulative upload size before opening files. Clip receipts include the start in `source_origin_seconds`. For clip-local sheets or captions, pass it as `--source-origin` once. Bounds are local to each input. Full-length captions already use source time.

With `video_view`, use the uploaded `sediment://` pointer or reuse `source_ref` from `get_metadata` on permitted uploads. Request windows in seconds. Follow `next_cursor` as `cursor` with other arguments unchanged until exhausted. Audio and video can end on different pages.

For a necessary batch use `slice_clip.py SOURCE.mp4 --batch-manifest W/map.json --output-dir W/packets --with-keyframes --receipt W/batch.json`. Check `packets` and `skipped_spans`. Before handoff, validate timing and decoding via `source_ready.py W/clip.mp4 --duration 90 --require-audio --receipt W/ready.json` when sound is expected. Pass source offsets, evidence and unresolved gaps forward.
