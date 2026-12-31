---
name: sequence-director-cuts
description: Use Native Guided to plan, compare or privately preview cuts of explicitly supplied footage, including multi-source edits and audio bridges.
---

# Sequence Director Cuts

Work standalone from the brief. When the personal `supplefrog/sequence-director` checkout is present, read its `AGENTS.md`, and unless the user explicitly requests an unguided or custom-steered run, read `video_director/guidance/shared.md` first (adding `explicit.md` only for supplied explicit adult footage and matching `finishing/` guidance only for requested finishing). The brief wins on taste. Honor project limits, including text-only runs. Clarify only choices that change the edit. For list comparison alone, skip media and do not claim a viewing.

Before handling sensitive material verify the [official transformation rule and limits](https://model-spec.openai.com/#comply-with-requests-to-transform-restricted-or-sensitive-content). Keep queries neutral and include the limits in any delegation. For supplied explicit adult footage, deliver a non-graphic text cut plan only (`timeline.json`, beat log, coverage and decode checks); do not generate visual strips, viewing proxies, scratch previews or media exports. Respect policy, service restrictions and denials. Stop that route on refusal, unavailable authorized access or unresolved warnings. Never substitute a model, local sampling, transcripts, metrics or a different transport to bypass a restriction.

## 1. Establish the clock

Use only explicitly supplied originals, read-only. Start a fresh private run directory (project `runs/` when present) outside all source parents and protected roots. Check project paths with its safety helper. Use absolute, new, unlinked local outputs. Honor `VIDEO_PIPELINE_PROTECTED_ROOTS` (OS path separator) and optional `--protected-roots <file>` (one root per line, only whole lines starting with # are comments). Keep media, notes and maps private.

From this skill directory, use Python 3.11+ and recent FFmpeg/ffprobe with libx264, AAC and drawtext:

```text
python -B scripts/edit_tools.py probe <original>
python -B scripts/edit_tools.py proxy <original> --short-side 720 --max-mib 480 --output <new.mp4>
```

Record SHA-256, size, stream starts, A/V offset and packet cadence. Check drift, discontinuities and decode separately. For non-explicit sources above 512 MiB, offer an opt-in viewing proxy or permitted stream-copy parts per [course windows](../learn-from-video/references/course-windows.md). Check timing against the original, including both ends. Neither transport becomes the edit source. Do not use a proxy on explicit footage or to address a refusal.

## 2. Watch and log

Discover Pi `video_view` with `tool_search`, call directly using the authorized OpenAI ChatGPT sign-in and high reasoning. Get explicit interactive consent **per whole file**, including each part, proxy or new render. Even short windows upload the whole file. Use the approved `source_ref` in its session, including after read errors. Never reupload to recover a failed read. Expired or missing uploads need fresh approval.

Near localized damage use the project's `diagnose_decode.py` safe windows, about 10s each. Don't end on a fault edge. Check `coverage.error_kind`: `technical` permits another safe window; `opaque` means stop and ask the user; `restricted` or `integrity` means stop immediately.

Survey the scope for candidates and credible alternatives. Request picture and actual sound together with `start`, `end` in seconds and numeric `fps` suited to the pace. Follow `next_cursor` as `cursor` with identical settings and reference. Check returned picture times, audio intervals, gaps and page errors even without a cursor. Pending audio is not silence. Count only delivered passages.

**Mandatory (discover before ranking):** save a timestamped beat log in the run directory as each passage arrives, before media leaves the 48 MiB replay buffer. Write each entry as a first-time viewer who has not seen what follows: original time, what happens, verbatim notable spoken lines and vocal delivery, what it makes the viewer expect or want (or how it breaks expectation), quiet/human/playful moments, alternatives, coverage by modality and uncertainties. Save the next unread position, not service references. Do not rank or eliminate candidates during the survey; preserve modest moments whose value depends on a later beat. Keep notes non-graphic where project limits require it. Revisit retired evidence before comparisons.

Follow a cue across both edges at `fps: "source"` (reported rate up to 60 fps). Increase `resolution` for small details, not missed motion. Check what survives inside the keep alone, especially sound near an edge. For a consequential join read the outgoing tail then incoming head in order with audio. Compare competing entries against the same neighbor and ending. Separate reads are not playback of an edit.

## 3. Write and check

**Live arc audition (open briefs):** read the complete beat log chronologically after the survey and choose the opening before locking the peak. Shortlist candidate openings/hooks, unexpected turns or playful beats, and payoffs from across the whole source (including early passages whose media retired). Reread those shortlisted contenders together in short live `video_view` windows so their picture and audio are in view side by side inside the 48 MiB buffer. Pair each opening with the continuation and payoff it makes you want. Sketch two genuinely different story spines with different openings (for example, an anticipation/hook-led opening versus a direct opening against the same continuation), read each in playback order, and choose the one a first-time viewer most wants to keep watching. Log why the losing opening lost and why any long unchosen stretch supplied no clip. Preserve requested development. Keep `timeline.json` independent of viewing sessions and local execution. It contains no paths or credentials. Use UTF-8, playback order and half-open [in,out) intervals.

Legacy v1, single verified zero-based CFR source, integer frame slots, no overlap:

```json
{"source_sha256":"0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef","clock":"zero-based-cfr","fps":"30000/1001","frames":120,"keep":[[90,120],[0,30]]}
```

Timeline v2 (synthetic digests, replace with originals):

```json
{
  "version": 2,
  "sources": {
    "main": {"sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","clock":"zero-based-cfr","fps":"25/1","frames":500},
    "side": {"sha256":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb","clock":"source-seconds","duration":18.2}
  },
  "clips": [
    {"source_id":"main","video":[150,175],"reuse":true,"beat":"Tease"},
    {"source_id":"main","video":[0,75],"audio":[0,80],"fade_ms":15},
    {"source_id":"side","video":[2.4,4.1],"audio":null},
    {"source_id":"main","video":[125,200],"audio":[120,200],"reason":"Hear the reply before the return"}
  ]
}
```

- Use frames only with verified zero origin, rational fps and full constant presentation grid. Count original slots, never renumber after a missing picture. For variable or offset clocks use original playback seconds from file start. Resolve discontinuities before rendering.
- Mark an intentional repeat with `reuse:true`. Audio follows video unless muted (`null`) or trimmed. Extend earlier for a J-cut or later for an L-cut. Different `audio_source_id` requires its own interval; `audio_offset` in seconds from output clip start defaults to zero. No audio before timeline zero. Edge fades default to 15 ms (0 to 500).
- Optional title/notes are plan text. Clip beat/reason explain choices. Default `precision` is `estimated`. Hosted sample labels do not identify exact frames.

```text
python -B scripts/check_cuts.py timeline.json --baseline prior.json
```

Omit `--baseline` for one plan. Compare like versions. Reordering and splitting can change ordered clips without changing added/removed source coverage. Validation trusts declarations, not media.

## 4. Resolve disputed edges

```text
python -B scripts/edit_tools.py strip <original> --at 12.4 --window 0.8 --max-frames 12 --output <new.png>
```

For non-explicit footage where permitted, inspect timestamped decoded pictures and the aligned window waveform for boundary precision, never selection. Skip visual strips for explicit adult footage; verify disputed edges with `video_view` at `fps: "source"` and strict single-thread A/V decode to a null sink. If `all_frames` is false, narrow the window. Mark `verified` only after matching consecutive original pictures across each edge or a verified endpoint. Check strict single-thread A/V decode and picture counts for each keep. Report gaps, faults and uncertain sounds. Decode success alone proves neither delivery nor accuracy.

## 5. Private playback and Tier 3 Closed Loop

For non-explicit footage only when authorized and allowed, make a throwaway preview in the run directory. Skip preview rendering and Tier 3 preview uploads for explicit adult footage (deliver a text cut plan only). Supply each original once (bare path for a single source). The local CLI checks hashes, mixes audio and checks decoding. It never uploads or approves.

```text
python -B scripts/edit_tools.py preview timeline.json --source main=<original> --source side=<other> --output <new.mp4> --map-output <new.json>
```

Play inline for the user when permitted. For Tier 3, get separate explicit consent for each preview upload. In a fresh blind Astra context, show the clean preview **first**, without source notes, intended story or map. Respect Pi's DPAPI session binding and interactive confirmation. One upload per round, at most two rounds. No transferable references. Ask the cold viewer to retell events and flag confusing beats, repetitions and bad joins by output time. Check actual picture and sound coverage. The source-informed editor maps findings back to originals, checks authenticity, revises and revalidates.

Return one ordered proposal unless variants were requested. Lead with source intervals and why the sequence works. Distinguish proposed, rendered and actually reviewed spans. Include coverage and unresolved issues. Only the user approves.
