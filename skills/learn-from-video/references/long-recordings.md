# Long recordings (full-coverage lessons >20 min or >24 MiB)

Use this workflow for complete lessons or coursebooks when a recording exceeds ~20 minutes or exceeds your harness attachment cap (e.g., `24 MiB` on Antigravity). For a narrow single-topic question on a long recording, skip this full pipeline: locate the passage via [portable-tools.md](portable-tools.md) and inspect only that window. Replace `S` with this skill’s `scripts` directory and `W` with fresh scratch space outside checked-out repos; delete `W` after delivery.

## 1. Map full `[0, duration]` without dropping quiet Q&As

Partition the entire recording into packets plus explicit `skipped_spans` in a single video decode pass:

```text
python S/map_timeline.py SOURCE.mp4 --output W/timeline.json --overlap 12
python S/map_timeline.py SOURCE.mp4 --output W/timeline.json --overlap 12 --captions W/captions.vtt
```

- `--silence-db` defaults to `-48` dB so quiet off-mic audience questions on a static slide are preserved instead of exiled to `skipped_spans`. Pass `--captions` whenever captions exist so captioned speech is never marked silent.
- Scene detection scans at `1 fps` and motion windows require `>=3.5s` of non-frozen activity; `--skip-scene` leaves silent visuals unexamined. Always inspect any `skipped_span >= 60s` (especially near chapter or recording tails) before treating it as non-instructional.

## 2. Byte-capped batch slicing

Slice the manifest in one command while respecting `24 MiB` attachment ceilings (default packet cap `23_000_000` bytes / ~21.9 MiB):

```text
python S/slice_clip.py SOURCE.mp4 --batch-manifest W/timeline.json --output-dir W/packets --with-keyframes --audio-ext .m4a --max-bytes 23000000 --receipt W/batch.json
```

- `slice_clip.py` defaults to `--audio-ext .m4a` (~4–5x smaller than `.wav`) and `--max-bytes 23000000` (~21.9 MiB). If a high-motion `.mp4` packet is marked `blocked` for exceeding the byte cap, re-slice **only that blocked packet** into shorter halves (or lower `--height` / raise `--crf`) instead of re-mapping the entire recording.
- **Native-video static-slide cost avoidance:** Use the middle tier (`audio_plus_keyframes`: compressed `.m4a` audio + settled keyframes) on static-slide chapters. For talking-head or Q&A packets where lecturer movement defeated `freezedetect`, set `"mode": "audio_plus_keyframes"` on those packet entries in `W/timeline.json` before running `--batch-manifest --with-keyframes` (do **not** pass `--audio-only` in a mixed batch, which drops video from every packet). If keeping video on low-motion slides, encode compactly (`--fps 2 --crf 30 --mono --audio-bitrate 48k`). Keep full frame rate only for live coding, UI/cursor demos, animations, and embedded clips.
- **Deduplicate pictures, never the corresponding speech:** `capture_frames.py` / `--with-keyframes` reuses repeated slides in `slide_timeline` without dropping audio coverage. Check `truncated` in keyframe receipts before assuming visual completeness.

## 3. Coordinate chapters by time window (no manual coverage ledgers)

Never cram hours of raw media into one context window, and never partition chapters by slide ranges: slide anchoring silently drops no-slide verbal explanations and post-slide Q&As.

1. **Assign continuous `[start, end]` time windows** (`~15–30 min` each) to parallel chapter workers (or process sequentially in fresh contexts) so every second (including opening/closing tails, digressions, and Q&As) has an explicit owner.
2. **Issue a brief Pre-Map Concept-Ownership & Style Contract** before dispatch: owned concepts per chapter, shared notation/terminology, `[N]` citation convention, and epistemic callout format (`> **Correction:**` / `> [!CORRECTION]`).
3. **Skip manual prose coverage ledgers:** They burn tokens and fail when the model audits itself. Instead, require workers to return clean chapter prose with dense inline source ranges (`<=10 min` per coherent passage) and explicitly teach Q&As and no-slide explanations.
4. **Non-native workers on high-motion or uncaptioned spans:** Delegate only those bounded packets to a video-native model for timed transcript + timed observations, then synthesize in the chapter writer.

## 4. Global Reduce & deterministic coverage verification

Merge chapters in the parent (pure text + embedded figures, zero raw-video context bloat), remove cross-chapter repetition without cutting distinct examples/caveats/Q&As, harmonize `[N]` citations under `## Sources` or `## References`, and run the deterministic coverage gate:

```text
python S/lint_lesson.py W/lesson.md --coverage W/timeline.json --strict
python S/lint_lesson.py W/ch01.md W/ch02.md --coverage "Day 1=W/day1.json" --coverage "Day 2=W/day2.json" --strict
```

- `lint_lesson.py --coverage` merges cited source ranges per recording (crediting only endpoints of overbroad `>10 min` umbrella spans, padding standalone point stamps by default `±30s`, and flagging gaps `>=120s`), subtracts verified silent-and-frozen `skipped_spans`, and reports the longest uncovered head, interior, and tail gaps with neighboring manuscript lines. Timestamp coverage verifies temporal distribution, not semantic completeness.
- Re-open only the flagged `coverage_gap` windows: either teach the missing content or record verified non-instructional skips (breaks, dead air, hold music) in an external JSON file passed via `--allow-gaps W/gaps.json` (`[{"start": "00:45:00", "end": "00:52:00", "reason": "coffee break with hold music", "audio_verified": true}]`; include `"source": "Day 1"` when using multiple `--coverage` specs, and set `"audio_verified": true` when a verified break overlaps non-silent audio like music or room chatter so `--strict` passes). Keep gap-disposition files out of learner prose.
