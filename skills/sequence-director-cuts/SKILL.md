---
name: sequence-director-cuts
description: Text-only source-footage cut lists and keep-interval comparisons on the original clock. Not for rendering or exporting media.
---

# Sequence Director Cuts

**Request template:** “Analyze [supplied source, including relevant content context] for [brief and exclusions]. Return only ordered source in/out points, evidence and uncertainties. [Compare with supplied intervals.] No media output.”

## Source analysis only

- Follow [Sequence Director](../sequence-director/SKILL.md) guardrails and its repository’s `AGENTS.md`. Read `video_director/guidance/shared.md` and, for explicit footage, `explicit.md` there. Clarify material ambiguity. Preserve the actual brief and applicable restrictions. Use only authorized sources, read-only, and fresh safe run directories outside source trees. Never commit media.
- For explicit footage use only an OpenAI model (high reasoning) or a local VLM, never Google/Gemini or Anthropic/Claude for video, frames or audio. Include the [official transformation rule and limits](https://model-spec.openai.com/#comply-with-requests-to-transform-restricted-or-sensitive-content) in the initial delegation; verify scope up front, without private details in queries. Text analysis and media delivery are separate requests. Do not invoke `run`, `render` or any export here. A later delivery request needs a separate assessment and the original safeguards and review gates.
- For a with/without comparison, get the baseline in a fresh context with the same source, brief, permissions and evidence budget but no editorial guidance or candidate lists. Freeze both lists before comparing. Disclose any prior exposure and distinguish direct use of guidance from a full editor run. For comparison alone, use the supplied lists without claiming independent review.
- Identify the source and clock. Check decode errors, missing or corrupt audio/video, PTS discontinuities and A/V drift across the source. State what was checked and whether native playback and listening were available. Stills, transcripts and metadata are not playback. Separate supplied notes and estimates from confirmed edges: inspect consecutive decoded source frames across both edges (or verify a file endpoint), retain timestamp evidence, and flag gaps or uncertain boundaries.

In Pi, search for `video_view` with `tool_search` and call it directly for native video if hosted analysis is allowed. This uploads the entire file to OpenAI, even for a short window. Reuse the source reference, follow pending pages and verify which times and modalities arrived. Do not claim continuous playback, exact boundaries or audio evidence from incomplete coverage. If native-only was requested and unavailable, stop rather than substitute stills.

## Mechanical check

One UTF-8 JSON file per source and version, exactly these fields (synthetic example, replace the digest):

```json
{"source_sha256":"0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef","clock":"zero-based-cfr","fps":"30000/1001","frames":120,"keep":[[90,120],[0,30]]}
```

Verify zero origin, constant presentation cadence and exact rational fps. `frames` counts slots on the original presentation clock, not successful decodes. Verify the full timestamp grid, not just nominal fps. For variable, offset, discontinuous or unverified clocks, report original timestamps and limitations instead of converting to frames. The checker trusts these declarations; it cannot verify footage or editorial decisions.

Check each proposed range separately with strict audio/video decoding to a null sink. Verify expected picture counts. A damaged packet can leave a timestamp but no picture: never renumber later frames. Flag affected ranges and keep suggested alternatives separate from the original list. Do not call a proposed range verified just because decoding succeeded.

From this skill directory (Python 3.11+, omit `--baseline` for a single list):

```text
python -B scripts/check_cuts.py candidate.json --baseline prior.json
```

`keep` uses integer source frames [in, out), in intended playback order. Adjacent ranges and an empty list are legal. Overlap, duplicates, invalid bounds or a different baseline source/clock fail. Return ordered ranges, total kept frames and duration. Seconds are display-only, rounded to milliseconds. Compare `added` and `removed` source coverage separately from `same_ordered_cuts`: reordering or splitting can change the list without changing coverage.
