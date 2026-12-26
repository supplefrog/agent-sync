# Long recordings

For complete lessons or coursebooks that one viewing cannot cover reliably, or that your runtime cannot open whole. Length and size are separate questions:

- **Coverage:** past about 20 minutes, plan on partitioning. This is a planning heuristic, not a limit.
- **Runtime:** use your harness's real attachment cap (24 MiB on Antigravity). A large file your reader can open does not need slicing: a 150 MiB, 8-minute clip is watched directly.

A narrow question needs only the relevant window: find it with [local tools](portable-tools.md) and skip this pipeline. `S` is this skill’s `scripts` directory. `W` is fresh scratch space outside checked-out repos; delete it after delivery.

## 1. Map full `[0, duration]` without dropping quiet Q&As

Partition the entire recording into packets plus explicit `skipped_spans` in a single video decode pass:

```text
python S/map_timeline.py SOURCE.mp4 --output W/timeline.json --overlap 12
python S/map_timeline.py SOURCE.mp4 --output W/timeline.json --overlap 12 --captions W/captions.vtt
```

- `--silence-db` defaults to `-48` dB so quiet off-mic audience questions on a static slide are preserved instead of exiled to `skipped_spans`. Pass `--captions` whenever captions exist so captioned speech is never marked silent.
- Scene detection scans at `1 fps` and motion windows require `>=3.5s` of non-frozen activity; `--skip-scene` leaves silent visuals unexamined. Always inspect any `skipped_span >= 60s` (especially near chapter or recording tails) before treating it as non-instructional.

## 2. Slice in one batch

The default 23,000,000 byte cap (~21.9 MiB) fits a 24 MiB attachment limit. Set `--max-bytes` to match your runtime:

```text
python S/slice_clip.py SOURCE.mp4 --batch-manifest W/timeline.json --output-dir W/packets --with-keyframes --receipt W/batch.json
python S/slice_clip.py SOURCE.mp4 --batch-manifest W/timeline.json --output-dir W/video --force-video --receipt W/video.json
```

- If a high-motion `.mp4` packet is marked `blocked` for exceeding the byte cap, re-slice **only that blocked packet** into shorter halves (or lower `--height` / raise `--crf`) instead of re-mapping the entire recording.
- **Keep picture and sound together unless the slides are truly static.** `audio_plus_keyframes` (`.m4a`, ~4–5x smaller than `.wav`, plus settled keyframes) suits fixed instructional slides. The mapper assigns it from measured motion, so a small cursor, annotation, build or quiet demo can be mislabeled. Spot-check those packets.
- **Override the mapper when it is wrong.** Set `"mode": "native_video"` on single packets in `W/timeline.json`, or pass `--force-video` to keep video in every packet. Set `"mode": "audio_plus_keyframes"` only where the moving picture is just a lecturer beside a static slide. Do not pass `--audio-only` in a mixed batch: it drops video from every packet.
- Keep full frame rate for live coding, UI and cursor work, annotations, builds, animations and embedded clips. Only for other low-motion video, encode compactly (`--fps 2 --crf 30 --mono --audio-bitrate 48k`).
- **Deduplicate pictures, never the corresponding speech:** `capture_frames.py` / `--with-keyframes` reuses repeated slides in `slide_timeline` without dropping audio coverage. Check `truncated` in keyframe receipts before assuming visual completeness.

## 3. Coordinate chapters by time window (no manual coverage ledgers)

Never cram hours of raw media into one context window, and never partition chapters by slide ranges: slide anchoring silently drops no-slide verbal explanations and post-slide Q&As.

1. **Assign continuous `[start, end]` time windows** (`~15–30 min` each) to parallel chapter workers (or process sequentially in fresh contexts) so every second (including opening/closing tails, digressions, and Q&As) has an explicit owner.
2. **Issue a brief Pre-Map Concept-Ownership & Style Contract** before dispatch: owned concepts per chapter, shared notation/terminology, `[N]` citation convention, and epistemic callout format (`> **Correction:**` / `> [!CORRECTION]`).
3. **Skip manual prose coverage ledgers:** They burn tokens and fail when the model audits itself. Instead, require workers to return clean chapter prose with dense inline source ranges (`<=10 min` per coherent passage) and explicitly teach Q&As and no-slide explanations.
4. **Non-native workers on high-motion or uncaptioned spans:** Delegate only those bounded packets to a video-native model for timed transcript + timed observations, then synthesize in the chapter writer.

## 4. Merge and check coverage

Merge chapters in the parent (pure text + embedded figures, zero raw-video context bloat), remove cross-chapter repetition without cutting distinct examples/caveats/Q&As, harmonize `[N]` citations under `## Sources` or `## References`, and run the coverage check. It is a mechanical backstop for the inspection above, not a substitute for it:

```text
python S/lint_lesson.py W/lesson.md --coverage W/timeline.json --strict
python S/lint_lesson.py W/ch01.md W/ch02.md --coverage "Day 1=W/day1.json" --coverage "Day 2=W/day2.json" --strict
```

- `lint_lesson.py --coverage` merges cited source ranges per recording (crediting only endpoints of overbroad `>10 min` umbrella spans, padding standalone point stamps by default `±30s`, and flagging gaps `>=120s`), subtracts verified silent-and-frozen `skipped_spans`, and reports the longest uncovered head, interior, and tail gaps with neighboring manuscript lines. It sees where timestamps fall, not whether the passage was watched or taught well. Gaps shorter than `--min-gap` (default 120s) pass, so lower it for short recordings.
- Re-open only the flagged `coverage_gap` windows: either teach the missing content or record verified non-instructional skips (breaks, dead air, hold music) in an external JSON file passed via `--allow-gaps W/gaps.json` (`[{"start": "00:45:00", "end": "00:52:00", "reason": "coffee break with hold music", "audio_verified": true}]`; include `"source": "Day 1"` when using multiple `--coverage` specs, and set `"audio_verified": true` when a verified break overlaps non-silent audio like music or room chatter so `--strict` passes). Keep gap-disposition files out of learner prose.
