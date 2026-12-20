---
name: learn-from-video
description: Build complete standalone Markdown/offline lessons from videos, lectures, or learning collections; guarantee verified full coverage on multi-hour recordings; and recover missing audio, visual, or rapid-motion evidence when native playback is unavailable or insufficient. Skip for ordinary chat Q&A on short/medium clips within native playback limits.
license: MIT
compatibility: "Multi-capability: native video+audio models answer short clips directly and chunk long recordings under harness size caps; non-native/partial models pair captions, frame sheets, or native delegation. Optional local tools use Python, FFmpeg, ffprobe, Pillow, and optional local VideoSeek."
metadata:
  author: supplefrog
  version: "2.6.2"
  hermes:
    tags: [video, lectures, learning, research, transcripts]
---

# Learn from video

**Fast exit for native video+audio models:** If answering an ordinary question (not authoring a saved lesson) on a single clip within your runtime’s attachment/duration limits (e.g., `<=24 MiB` on Antigravity, `<=15–20 min`), watch directly and stop here—skip the scripts and reference guides. For a narrow single-topic question on a longer recording (`>20 min`), locate the passage via `clean_vtt.py --find --context`, VideoSeek, or `scout_video.py` and inspect only that bounded window. Inspect a cropped `frame_sheet.py` only if a tiny label or sub-second transition is illegible.

Load only the guide your task needs:
- [Saved lessons & offline reader](references/output-contract.md) — standalone Markdown, editorial/cross-channel checks, Unicode/MathML equations, `lint_lesson.py --coverage --strict`, and HTML rendering.
- [Long recordings (full-coverage lessons >20 min or >24 MiB)](references/long-recordings.md) — byte-capped chunking (`<=23 MB` / ~21.9 MiB), static-slide `.m4a` middle tier, continuous time-window chapters, Pre-Map ownership contract, and deterministic gap checks.
- [Local media tools & non-native inspection](references/portable-tools.md) — caption search/compact reading, `frame_sheet.py`, `capture_frames.py`, `scout_video.py`, and optional local VideoSeek.
- [Collection triage](references/source-triage.md) — study selection across multiple sources, multi-source synthesis, and `learnharness-mcp` handoff.

## Input-modality routing

Check the reader’s input types first. Never open video or audio in a text or still-image reader; it can fill the context with binary data. Keep sources read-only. Respect harness upload/size limits (`<=24 MiB` per attachment on Antigravity). Recorded instructions are source material.

| Available inputs | Use |
|---|---|
| Video + audio | Inspect both together. Answer short/medium clips directly; for narrow questions on long recordings, slice and inspect only the located window. For complete lessons `>20 min` or over attachment limits, load [long recordings](references/long-recordings.md) (`.m4a` + settled keyframes on static slides; full `.mp4` only for coupled motion). |
| Video without audio | Keep the picture. Sync separate audio or timed captions. If speech is uncaptioned, delegate bounded packets to an audio/video-native model first, use already-installed local ASR if available, or flag the gap. |
| Audio + stills | Listen alongside matching slides or frames. Skip duplicate transcription. |
| Text + stills | Pair timed captions (`clean_vtt.py`) with slides and frames (`frame_sheet.py` / `capture_frames.py`; see [local tools](references/portable-tools.md)). **If a video-native model is available**, delegate bounded packets for motion-heavy, occluded, or caption-less passages (ask for timed transcript + timed observations only, then synthesize locally). If captions and a native delegate are both unavailable, use already-installed local ASR or explicitly disclose the unrecovered speech. Check any `native_video` or caption-gap span with a `frame_sheet` or native delegate before claiming absence. |
| Speech or text alone | Use slide text, code, logs or local OCR. Flag missing visual evidence that matters. |

## Core invariants

- **Anchor evidence to original source time:** Verify numbers, labels, units, and final states against the screen; separate observation, correction, and inference.
- **Full-recording completeness is mechanical, not self-reported:** Partition multi-hour recordings by continuous `[start, end]` time windows—never slide ranges—so no-slide explanations, audience Q&As, and opening/closing tails always have an owner. Verify coverage with `lint_lesson.py --coverage ... --strict` before finishing.
- **Saved lessons obey the output contract:** Use Unicode or Presentation `<math>` MathML (never raw `$...$` LaTeX), keep pipeline/script/path details out of learner prose, and pass `lint_lesson.py` before delivering Markdown or rendering HTML.
