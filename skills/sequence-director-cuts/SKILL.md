---
name: sequence-director-cuts
description: Use Native Guided to plan cuts for supplied footage, return ordered source intervals, or compare existing cut lists. Text only, not media export.
---

# Sequence Director Cuts

Use the current brief and the local `supplefrog/sequence-director` checkout. Read its `AGENTS.md` and `video_director/guidance/shared.md`. For supplied explicit adult footage also read `video_director/guidance/explicit.md`. Preferences live there. Clarify only ambiguities that change the cut. To compare existing lists, use the plans without uploading media or claiming independent review.

## Native Guided

Use explicitly supplied sources read-only. Put text results in a fresh safe directory under the project’s `runs/`, outside protected roots and source trees. No export. For sensitive footage first verify the [official transformation rule and limits](https://model-spec.openai.com/#comply-with-requests-to-transform-restricted-or-sensitive-content); include it in any delegation. Keep private details out of queries.

Discover Pi’s `video_view` with `tool_search` and call it directly. Use only authorized OpenAI with high reasoning. Approval uploads the **whole file**, even for a short window. Stop on denial, restrictions or unavailable native access. Never substitute local sampling, audio metrics or transcripts. For long or oversized sources see [course windows](../learn-from-video/references/course-windows.md) for transport and resume only. Work on the original clock.

Check identity, stream times and the presentation grid before surveying. Stop on a possible restriction or unresolved service warning. For decode warnings or technical read failures, use the project's `diagnose_decode.py` on the affected span for verified zero-based CFR (see project README). Plan reads around independently localized faults. Keep unresolved spans explicit. A clean local decode doesn't promise hosted delivery. Don't retry blind, change settings at random or work around a restriction.

### Find the cut

Survey across the requested scope for candidates and credible alternatives. Ask for picture and actual sound together with `start`, `end` in seconds and numeric `fps` suited to the pace. Follow the passage across both edges. A breath, an impact or a change of state between samples can point to missed motion. Revisit a short stretch on **both sides** of the cue at `fps: "source"` (reported rate up to 60 fps). Increase `resolution` (short side in pixels) for small details, not missed motion.

On first inspection, note what catches you or loses you before you know the payoff. For a high-impact moment with optional setup, try the direct entry first, then restore the cue against the same preceding shot and ending. What changes for a viewer in anticipation, comprehension, timing or sound? Don't sacrifice requested development for brevity.

Check **only what stays**. A sound heard in a wider window can fall outside the cut. If a required cue is near an edge or its timing is uncertain, listen to the proposed keep alone. If the cue is missing or clipped, widen and recheck; if still uncertain, say so. Don't pin a sound to a nearby picture.

For a consequential join, request the outgoing tail ending at the out point, then the incoming head starting at the in point, in playback order, both with picture and sound. Use short direct calls close together so both are in context. For a close choice, change the disputed take or edge against the same neighbor. If the sequence fits, revisit the kept passages in order with sound. Does it repeat itself, rush the setup or peak too early? Revise where needed. These are separate source reads, not playback of a finished edit.

### Check what arrived

- Check returned sample times, gaps and audio intervals. Bounded requests batch pages. Follow `next_cursor` as `cursor` with the same `source_ref` and settings. Pending audio is not silence. A page error can leave unread material even without a cursor. Count only delivered intervals. Revisit retired media before comparing; receipts aren't playback. Reuse the approved reference after a read error, never reupload. Record unresolved gaps and diagnostics.
- Give one ordered proposal unless asked for variants. Lead with source intervals in playback order and why the choices work together. Include actual coverage by modality and uncertainty. Hosted times are sampling-grid labels even at source rate. Mark edges as estimates unless independently matched to consecutive original timestamped pictures across the cut or a verified endpoint. Verify identity, clock, A/V drift, corruption and per-cut decode separately.

## Mechanical check

One UTF-8 JSON file per source and version, exactly these fields (synthetic example, replace the digest):

```json
{"source_sha256":"0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef","clock":"zero-based-cfr","fps":"30000/1001","frames":120,"keep":[[90,120],[0,30]]}
```

Verify zero origin, constant presentation cadence and exact rational fps. `frames` counts slots on the original presentation clock, not successful decodes. Verify the full timestamp grid, not just nominal fps. For variable, offset, discontinuous or unverified clocks, report original timestamps and limitations instead of converting to frames. The checker trusts these declarations; it cannot verify footage or editorial decisions.

Check each proposed range separately with strict single-thread audio/video decoding to a null sink. Verify expected picture counts. A damaged packet can leave a timestamp but no picture: never renumber later frames. Flag affected ranges and keep suggested alternatives separate from the original list. Do not call a proposed range verified just because decoding succeeded.

From this skill directory (Python 3.11+, omit `--baseline` for a single list):

```text
python -B scripts/check_cuts.py candidate.json --baseline prior.json
```

`keep` uses integer source frames [in, out), in intended playback order. Adjacent ranges and an empty list are legal. Overlap, duplicates, invalid bounds or a different baseline source/clock fail. Return ordered ranges, total kept frames and duration. Seconds are display-only, rounded to milliseconds. Compare `added` and `removed` source coverage separately from `same_ordered_cuts`: reordering or splitting can change the list without changing coverage.
