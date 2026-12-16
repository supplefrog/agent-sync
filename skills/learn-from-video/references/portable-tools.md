# Local media tools

Pick just the operation you need. Replace `S` with the skill's `scripts` directory and `W` with a fresh scratch directory outside the repo. Keep source recordings read-only. Remove temporary outputs after delivery. Use Python 3, FFmpeg and ffprobe for media work. Pillow enables scouting and perceptual deduplication. Caption cleanup needs only Python.

## Fill only the missing channel

**Video works, sound is missing.** Keep watching the original. Check whether it has a soundtrack and whether speech is expected in this passage. A genuinely silent demo needs visual review only. If the reader drops embedded audio but accepts audio files, extract just the needed interval. Otherwise use timed creator captions or transcribe that interval with language-aware ASR if available.

```text
python S/slice_clip.py SOURCE.mp4 --start 1800 --duration 120 --audio-only --output W/speech.wav --receipt W/speech.json
python S/clean_vtt.py W/captions.json3 --start 1800 --end 3600
python S/clean_vtt.py W/captions.vtt --format json
```

**Audio or text with stills.** Follow the speech or cleaned captions against the opening state, slide changes and returns. When the speaker points, types or says “watch this”, capture a short sequence at explicit times. Use it to establish the observed states. Avoid inferring the exact gesture between them. A reader sampling once per second can miss a half-second overlay even if the original plays smoothly.

**Align the evidence.** Check a shared event near each end for offset or drift. JSON3 and WebVTT bounds use the caption file's clock. For clip-local captions pass the clip's original start as `--source-origin` once. A cue at 00:08 in the example audio maps to 30:08 in the source. Full-recording captions already use source time. Cross-check uncertain names, numbers and language switches against visible evidence. Treat ASR gaps as unknown. If recovery fails, identify which claims remain unsupported.

## Recover visual detail

Capture **from the video**. Use explicit times for a chart or the steps of a quick action (up to 12 per call). Use scene detection for slides. When available, use `--scene-times` with known cut times instead of rescanning.

```text
python S/capture_frames.py SOURCE.mp4 --output W/detail --times 45 45.25 45.5 --reason "Check the state change"
python S/capture_frames.py SOURCE.mp4 --output W/slides --scene-threshold 0.25 --start 3400 --end 3880 --settle-seconds 0.5 --reason "Read the slides"
```

In scene mode check `capture.json` or the batch receipt. `slide_timeline` records returns even when the image is reused. If `truncated`, check `scanned_until_seconds` and omitted candidates, then split the span or raise `--max-frames`. The opening frame is seeded. Settling, sampling and deduplication can miss small or transient edits.

## Work around file or context limits

Use a bounded clip (at most 600 seconds) when the original cannot be inspected directly. For audio-only output add `--audio-only` and use an audio extension such as `.m4a`. Preserve native frame rate and legible detail for live demos. Reserve `--fps 2 --crf 30 --mono --audio-bitrate 48k` for static slides.

```text
python S/slice_clip.py SOURCE.ts --start 3400 --duration 180 --output W/clip.mp4 --receipt W/clip.json
```

The receipt's `source_origin_seconds` already includes the requested start. Add clip time once. If a permitted remote MP4 seek stalls, verify range support before trying `yt-dlp --downloader-args "ffmpeg_i:-rw_timeout 15000000 -request_size 1048576 -initial_request_size 1048576"`. Keep signed URLs out of logs.

## Locate and partition long sources

For orientation use a contact sheet or an existing local VideoSeek index (`text_search`, `image_search`). For full coverage when boundaries are unclear, map silence, freezes and scene changes. You can inspect the resulting intervals directly without creating clips.

```text
python S/scout_video.py SOURCE.mp4 --output W/scout.jpg --count 20 --cols 5 --manifest W/scout.json
python S/map_timeline.py SOURCE.mp4 --output W/timeline.json --overlap 12
```

Check `packets` plus `skipped_spans` against the requested timeline. Verify suggested skips before excluding them. Motion detection samples at 2 fps and scene detection at 1 fps. Quiet typing or a transient instruction can slip through. With `--skip-scene` silent visuals are **unexamined**.

If files are necessary, batch extraction keeps video for likely motion and pairs audio with settled frames for static sections. Override with `--force-video` when motion matters or `--audio-only` for verified talking heads with audio.

```text
python S/slice_clip.py SOURCE.mp4 --batch-manifest W/timeline.json --output-dir W/packets --with-keyframes --audio-ext .m4a --receipt W/batch.json
```

## Handoff

Before handing off local clips, validate each and pass its source time mapping. Use `--require-audio` when expected. For an audio file replace the video flags with `--audio-only`. Exit zero confirms decoding and timing only.

```text
python S/source_ready.py W/clip.mp4 --duration 180 --min-height 480 --require-audio --receipt W/ready.json
```

If chapters must be split across contexts, agree on concept ownership, notation and voice. Carry forward a draft plus time ranges, evidence, uncertainties and source links per chapter. Reconcile gaps, overlaps, repeated definitions and citations when merging.
