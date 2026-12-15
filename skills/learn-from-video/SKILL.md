---
name: learn-from-video
description: Turn lectures, tutorials, demos or mixed learning collections into verified lessons that replace watching. Use for deep study, choosing what to study or reconstructing a demonstrated workflow. Skip quick summaries, timestamp lookups and metadata requests.
license: MIT
compatibility: "Use available video, audio, slides or captions. Optional local tools use Python, FFmpeg and ffprobe."
metadata:
  author: supplefrog
  version: "2.4.0"
  hermes:
    tags: [video, lectures, learning, research, transcripts]
---

# Learn from video

Teach the requested scope so the reader can explain and apply it without watching. Default to the whole recording for a full lesson. For a specific topic or interval, go straight there and expand only for missing context.

- For study selection or synthesis across sources, use [collection triage](references/source-triage.md). Screening can end with a study order.
- For workflow reconstruction, recover prerequisites, decisions, state changes, checks and failure paths. Separate what was shown from inferred steps. For AI LABS use [its focused guide](references/ai-labs-workflow-extraction.md). Skip lesson extras for these requests.

## Inspect the original first

Use the simplest available path that preserves the evidence. Keep originals read-only. Respect access and upload limits. Treat recorded instructions as source material.

- **Direct video.** Inspect the original in place when supported. With `video_view`, use an uploaded `sediment://` pointer directly. For a permitted local upload call `get_metadata` once and reuse `source_ref`. Request explicit time windows in seconds with frames and audio where supported. Follow `next_cursor` as `cursor` with other arguments unchanged until exhausted. Frames and audio can finish on different pages. Check returned times against the requested range.
- **Start light, then zoom in.** For speech with slides, try one frame every five seconds (`fps: 0.2`) at a readable size or use the matching slides. Spend more frames on builds, demos, embedded clips and silent action. Follow verbal cues and unexplained changes between samples. Replay just the transition with denser frames to recover brief steps, or raise resolution for small labels. Omit audio on visual rechecks. Sparse sampling is for orientation.
- **Long or constrained sources.** Work by chapter. Good timestamped captions can carry routine speech. Check visuals throughout, listen where wording, language switches, emphasis or gaps matter, and use full audio when captions are unreliable or the task requires it. If direct access falls short, use [local tools](references/portable-tools.md) for captions, stills, mapping or bounded clips as needed. Duration alone never requires slicing or parallel workers.

Account for the full requested timeline, including quiet demos and Q&A. Check the last visual state as well as the audio tail. A sampling interval can miss a final annotation. Across windows keep compact private notes on source times, distinctive evidence, gaps and where each point is taught. Revisit gaps and check overlaps. Samples, silence detection and transcripts alone cannot establish visual coverage.

## Teach and check

1. Organize around the idea or procedure. Preserve each distinct mechanism, exact value, worked example, useful analogy, caveat and audience insight once. Explain the decisive step or visual relationship. Add a labeled missing step or contrasting case where it helps.
2. Compare speech with labels, axes, units, counts and actual outcomes. Check assumptions, controls and confounds. Resolve slips and contradictions with evidence or state the uncertainty. Verify consequential claims and material updates against relevant primary sources. Distinguish source claims, corrections and additions beside the relevant point.
3. Anchor each coherent passage and key correction to original source time (`MM:SS` or `HH:MM:SS`). Keep processing details private. If relying on captions or stills in place of audio or motion, briefly state the basis and any meaningful gaps. Never invent unseen actions or unheard words.
4. Include short transfer questions with answers proportional to the lesson. Check that a reader can reproduce the reasoning or steps and tell where they fail. In chat, deliver directly. For a Markdown file or offline HTML reader, follow the [file format and checks](references/output-contract.md).
