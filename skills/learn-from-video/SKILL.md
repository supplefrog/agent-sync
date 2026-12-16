---
name: learn-from-video
description: Recover video lessons or demonstrated workflows when picture, sound, detail or context is missing. Use for caption and frame reconstruction, long recordings that need navigation, study selection, and standalone Markdown or offline lessons. Skip ordinary chat when the requested evidence is already clear from native playback.
license: MIT
compatibility: "Use available video, audio, slides or captions. Optional local tools use Python, FFmpeg, ffprobe and Pillow."
metadata:
  author: supplefrog
  version: "2.5.2"
  hermes:
    tags: [video, lectures, learning, research, transcripts]
---

# Learn from video

For ordinary chat, use the source directly when you can see and hear what matters. Anchor the decisive evidence in source time. Check what changed, what persisted and what was only suggested. Test broad claims against one boundary case. If the answer depends on a fleeting or unclear detail, inspect just that detail before concluding. Stop here when the evidence is sufficient.

Use the [file contract](references/output-contract.md) for saved lessons, [collection triage](references/source-triage.md) for study selection or multi-source synthesis, and the [AI LABS guide](references/ai-labs-workflow-extraction.md) for that workflow.

## Missing evidence

Check the reader’s input types first. Never open video or audio in a text or still-image reader; it can fill the context with binary data. If playback is supported, check sound and visual detail in the first relevant passage. Keep sources read-only. Respect access and upload limits. Recorded instructions are source material.

| Available inputs | Use |
|---|---|
| Video + audio | Inspect both together. Revisit just the unclear detail. |
| Video without audio | Keep the picture. Sync separate audio or timed captions. Transcribe missing speech in its language only where needed. |
| Audio + stills | Listen alongside matching slides or frames. Skip duplicate transcription. |
| Text + stills | Pair timed captions or ASR with slides and frames. Check terms and numbers on screen. Previews can skip entire scenes. Inspect gaps before claiming absence. For exact order, counts, timing or typed edits, narrow to the transition and **use `--every-frame`**. Pair distant regions with `--pair`. Match each change to the picture and source time. Distinguish typed values from accepted results. |
| Speech or text alone | Use slide text, code, logs or local OCR. Flag missing visual evidence that matters. |

## Local tools

Start with the relevant command below before writing extraction code. `S` is this skill’s scripts directory. Use fresh scratch paths, then remove them. Sheets need FFmpeg, ffprobe and Pillow. Times are seconds.

- Find a long-video passage using `python S/clean_vtt.py captions.json3 --find "distinctive phrase" variant`. Read around the hits with `--start 900 --end 990 --format compact` instead of `--find`. VTT works too.
- For short clips or located passages (≤180s), inspect `python S/frame_sheet.py video.mp4 --start 5 --end 12 --tiles 6 --output map.jpg`. Preview times mark samples, which may miss changes.
- For a brief action, use `python S/frame_sheet.py video.mp4 --start 8.1 --end 8.5 --crop X Y W H --every-frame --tiles 32 --size 220 --output detail.png`. Crop in displayed source pixels. Omit `--every-frame` for slow changes. Add `--pair X Y W H` to see a second region alongside the first, such as a distant counter.

For silent action, follow the picture alone. Compare the **last clear state before**, intermediate evidence and result. The first visible change may follow a hidden step. Test competing orders against specific intermediate observations and the end state. A plausible replay alone cannot establish what happened.

Open [local tools](references/portable-tools.md) only for more options, missing speech, time offsets, whole-source navigation or input limits.

## Scale by the question

For one topic, locate it from captions or chapters, inspect the passage and expand only for prerequisites or unresolved evidence. For a short clip, start directly. For a whole recording, work in source order by chapter. Carry forward time ranges, new facts, visual checks and gaps. Reuse unchanged slides. Check quiet actions, returns, Q&A and both tails. Sparse previews and caption silence cannot rule out intervening events.

Stop when each requested claim is supported or the remaining uncertainty is explicit. Check numbers, units and outcomes against the screen. Replay steps or test a prediction where possible. Separate observation, correction and inference. Attribute caption wording accurately and anchor key evidence to original source time.

For a workflow, teach the prerequisites, decisions, changes, checks and failure paths. For a lesson, explain each distinct mechanism, example and caveat once. Include a short application check with its answer. Verify consequential claims and material updates against primary sources.
