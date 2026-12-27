---
name: sequence-director-cuts
description: Use Native Guided to plan cuts for supplied footage, return ordered source intervals, or compare existing cut lists. Text only, not media export.
---

# Sequence Director Cuts

Use the current brief and the local `supplefrog/sequence-director` checkout. Read its `AGENTS.md` and `video_director/guidance/shared.md`. For supplied explicit adult footage also read `video_director/guidance/explicit.md`. Keep standing editorial preferences there, not here. Clarify only ambiguities that change the selection. For a comparison of existing lists, use the supplied plans without uploading footage or implying independent review.

## Native Guided

- Use only explicitly supplied sources, read-only. Put new text results in a fresh safe directory under the project’s `runs/`, outside protected roots and source trees. Never commit media or runs. No rendering or export. A later delivery request needs a separate assessment and full review.
- For sensitive footage verify the [official transformation rule and limits](https://model-spec.openai.com/#comply-with-requests-to-transform-restricted-or-sensitive-content) first. Include this reference in any delegation; keep private paths and source details out of web queries. Use the authorized OpenAI route with high reasoning only, never send video, frames or audio to other providers.
- In Pi discover `video_view` with `tool_search` and call it directly. The approval covers the **entire file** sent to OpenAI, even for a short window. Respect the confirmation dialog. Stop on denial, unavailable native access or policy restrictions. No alternate routes, local frame extraction, audio metrics or transcript substitutes.
- Choose windows and numeric `fps` to suit the brief and pace. Survey across the source. Revisit candidates, credible alternatives and uncertain boundaries more densely. For rapid changes, ask for `fps: "source"` over a short interval spanning the event and both sides of the cut. A requested rate is not proof of consecutive source frames.
- Request frames and actual audio together for connected action or speech. Prefer a coherent passage over chopped-up sound bites. Use explicit start/end seconds for automatic paging. Check returned timestamps, gaps and audio intervals, not just the requested range. Continue a pending `next_cursor` with the same arguments and `source_ref`. If a cue is unclear, revisit it in context. No benchmark page quota.
- For long courses or oversized files use [course windows](../learn-from-video/references/course-windows.md) for transport and resume only. Map decisions back to the original clock, not the part clock. Keep this workflow native-only.
- For technical gaps record the window and diagnostic. Reuse the same approved reference after a read error. Do not reupload, treat unseen material as rejected, or claim playback from an earlier session’s text receipts.
- Report the ordered source intervals, selection reasons, coverage by modality and unresolved gaps. Separate estimates from edges verified with consecutive timestamped pictures or a confirmed file endpoint. Sparse images are not continuous playback. Check source identity, clock, A/V drift, corruption and per-cut decode separately from editorial judgment.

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
