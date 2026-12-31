---
name: sequence-director-cuts
description: Use Native Guided to plan, compare or privately preview cuts of explicitly supplied footage, including multi-source edits and audio bridges.
---

# Sequence Director Cuts

Work standalone from brief. If `supplefrog/sequence-director` exists, read `AGENTS.md` and (unless unguided/custom-steered) `video_director/guidance/shared.md` (`explicit.md` only for supplied explicit adult footage; matching `finishing/` if asked). Brief wins on taste. Honor project limits (including text-only runs). Clarify only edit-changing choices. For list comparison alone, skip media and never claim viewing.

Before sensitive material, verify the [official transformation rule and limits](https://model-spec.openai.com/#comply-with-requests-to-transform-restricted-or-sensitive-content); keep queries neutral and pass limits to delegates. On explicit adult footage, deliver a non-graphic text plan only (`timeline.json`, beat/partition ledger, coverage, decode checks): no strips, rough-cut renders, previews or exports (only a user-approved scratch repaired viewing copy for damaged sources, removed afterward). Stop on refusal, unavailable access, restriction or unresolved warnings; never substitute models, local sampling, transcripts, metrics or another transport.

## 1. Establish the clock

Originals are read-only. Create a fresh private run dir (`runs/` if present) outside source parents and protected roots; guard outputs via the safety helper. Write only absolute, new, unlinked local files. Honor `VIDEO_PIPELINE_PROTECTED_ROOTS` (OS separator) and `--protected-roots <file>` (1 root/line; `#` comments). Keep media, notes and maps private.

From this skill dir (Python 3.11+, FFmpeg/ffprobe with libx264, AAC, drawtext):

```text
python -B scripts/edit_tools.py probe <original>
python -B scripts/edit_tools.py proxy <original> --short-side 720 --max-mib 480 --output <new.mp4>
```

Record SHA-256, size, stream starts, A/V offset, cadence, drift, discontinuities and decode separately. For non-explicit sources >512 MiB, offer a proxy or stream-copy parts per [course windows](../learn-from-video/references/course-windows.md); check both ends vs original. Never edit from them, or use them on explicit footage or after refusal.

## 2. Watch and log

Discover Pi `video_view` via `tool_search`; call directly with OpenAI ChatGPT sign-in and high reasoning. Get interactive consent **per whole file** (source, part, proxy, render) unless `video.autoApproveUploads` or CLI preapproval is set (short reads still upload the whole file or reuse a DPAPI cache for same account + SHA-256). Reuse `source_ref` in-session even after read errors; never reupload on failed reads. Expired uploads fall back once if auto-approved, else need consent.

Near damage, survey only `diagnose_decode.py` `safe_windows` (~10s). Never enter `unresolved`, end on a fault edge, narrow survey margins or narrow a post-fault start edge. Only if a shortlisted clip's speech/beat crosses a trailing end edge: rerun `--window --seconds 0.25 --margin 1` (OUT only; never `<1s` from `unresolved`), watch at `fps: "source"`, and `--cut --require-audio` verify the keep. On a verified viewing copy (`strict_decode_ok` + `video_alignment: verified`), read whole seconds spanning >=3s (start earlier near EOF). `error_kind`: `technical` permits another safe window; `opaque` stops and asks user (exception: on a verified copy, if a `<3s` window returned `opaque` with no page, widen once to whole-second `>=3s`; second `opaque` or any original `opaque` stops); `restricted`/`integrity` stops immediately.

Survey scope with picture+sound (`start`, `end` seconds; numeric `fps`). Low rates only locate activity; shorten windows before thinning motion. Follow `next_cursor` as `cursor` with identical settings/ref. Check picture times, audio intervals, gaps and errors even without cursor; pending audio != silence. Count only delivered passages.

**Discover before ranking:** log each passage in the run dir before media leaves the 48 MiB replay buffer. Give each complete thought or action phase its own entry (never bundle clean beats with weak/damaged neighbors). Log as a first-time viewer on two tracks: (a) **Visual/physical:** action, scale vs peak, active tactile/hands-on or pattern-breaking motion, framing and internal dead stretches (setup, resets, holds, tails); (b) **Audio/verbal:** verbatim notable lines (non-graphic summary if required), delivery, reactions and distinct sounds. Note pull, fps, coverage, uncertainties and **seam flags** where motion/speech crosses a window or `safe_windows` edge (stitch adjacent entries). Sound-only entries are unfinished: reread picture. Save next unread position, not service refs. No survey eliminations.

Before shortlisting, reread sparse (<4 fps), sound-led, near-peak, tactile/motion and seam spans at >=4 fps (or `fps: "source"` on short spans), each action whole in one window even if quiet; sparse samples never prove absence. Trace cues across both edges at `fps: "source"` (<=60 fps); raise `resolution` for fine detail, not missed motion. Check what survives inside the keep alone, especially edge sound.

**Speech gate:** for retained speech, listen >=4s past audio OUT (until speech stops or damage blocks it, using the trailing `--margin 1` refinement if needed). Log last kept words, pause and first dropped words/sound (neutral gist if required). If the same speaker resumes after a breath/handling pause with connected elaboration, qualification or reply, treat it as **one thought**: keep to closure or exit before it starts. Separate remarks ONLY if the follow-up finished AND you log audible closure plus a new independent intent. Never retreat to an earlier pause because continuation is damaged. If damage truncates a thought, never call it complete: pick a clean alternative, exit before the broken setup, or keep a self-contained clause ONLY while logging `truncated by source damage` under unresolved issues. Audition complete payoffs apart from adjacent damaged follow-ups.

## 3. Write and check

**Signal-first sculpting & live audition (open briefs):** signal admits, the arc only orders, and every second earns its place. Read the full log chronologically, stitching seams and splitting adjacent beats into **atomic units**.

1. **Admit independently:** shortlist strong units on their own pull, keeping rare moments and combinations special to *this* media while dropping common filler (distinct near-peaks, compound peak+play, visible changes, creative verbal/sound payoffs). Jobs are lenses, never 1-per-category ceilings. Reread retired early contenders live in short batches in the 48 MiB buffer.
2. **Squeeze inside clips:** audit each shortlisted clip internally (especially multi-beat/long clips). Log active cores vs valleys (pre-roll, setup, resets, holds, tails). Trim ends tightly and compare intact vs splitting multi-second valleys; never cut a headline reveal's contrast transition, live thought or active buildup. Keep a lull only if removing it costs anticipation, continuity, rhythm or force (log why).
3. **Order, open & close:** reread >=2 openings live against a next beat (keep contrast transition on headline reveals) AND audition >=2 standout closers so the ending earns the final slot instead of defaulting to a weak late clip. Place the rest join by join via live tail-then-head audio reads (48 MiB bounds one comparison, not length). Show main changes; reorder before dropping.
4. **True-duplicate cuts & challenge:** reread any pair before dropping. Drop ONLY if it adds no fresh scale, action, play, angle, words, sound or reaction beyond a **named kept clip**, or harms momentum. Shared kind != duplicate. Reread the best omitted visual/tactile peak, standalone verbal payoff and long unused stretch in place; then test whole-clip deletion. Log each shortlisted unit's placement or named duplicate, trims/splits and unused-stretch reasons.

Check every join (including splits) live tail-then-head with retained sound; separate reads != playback. Preserve requested development. Keep `timeline.json` session-independent (no paths/credentials), UTF-8, playback order, half-open `[in,out)`.

Legacy v1 (zero-based CFR, integer slots, no overlap):

```json
{"source_sha256":"0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef","clock":"zero-based-cfr","fps":"30000/1001","frames":120,"keep":[[90,120],[0,30]]}
```

Timeline v2 (synthetic digests; replace with originals):

```json
{"version":2,"sources":{"main":{"sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","clock":"zero-based-cfr","fps":"25/1","frames":500},"side":{"sha256":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb","clock":"source-seconds","duration":18.2}},"clips":[{"source_id":"main","video":[150,175],"reuse":true,"beat":"Tease"},{"source_id":"main","video":[0,75],"audio":[0,80],"fade_ms":15},{"source_id":"side","video":[2.4,4.1],"audio":null},{"source_id":"main","video":[125,200],"audio":[120,200],"reason":"Hear reply before return"}]}
```

- Frames require verified zero origin, rational fps and constant grid (count original slots; never renumber past missing frames); else use original seconds from start and resolve discontinuities before render.
- Intentional repeats: `reuse:true`. Audio follows video unless `null` or trimmed (earlier=J-cut, later=L-cut). Different `audio_source_id` needs its own interval; `audio_offset` (s from clip start) defaults to 0. No audio before 0. `fade_ms`: default 15 (0-500).
- Title/notes/beat/reason are optional text. Default `precision` is `estimated`; hosted labels never certify frames.

```text
python -B scripts/check_cuts.py timeline.json --baseline prior.json
```

Omit `--baseline` for one plan; compare like versions. When revising, shortlist prior keeps and justify removals unless a cold run was requested. Validation trusts declarations, not media.

## 4. Resolve disputed edges

```text
python -B scripts/edit_tools.py strip <original> --at 12.4 --window 0.8 --max-frames 12 --output <new.png>
```

For permitted non-explicit footage, inspect strips + waveform for boundary precision only, never selection. Skip strips on explicit footage; check disputed edges via `video_view` (`fps: "source"`). Narrow window if `all_frames` is false. Mark `verified` only after matching consecutive original frames across each edge (or endpoint). Run strict single-thread null-sink A/V decode and frame-count checks per keep; report gaps, faults and uncertain sounds. Decode pass proves neither delivery nor accuracy.

## 5. Cold read, playback and Tier 3 Closed Loop

**Cold read (no render):** under the same consent, a fresh blind Astra with only brief and ordered intervals watches kept source windows in order (no render/proxy/export), flags drops/repeats and listens >=4s past speech OUT. Revise confirmed issues (1 round); report if unavailable.

For authorized non-explicit footage only, render a scratch preview in the run dir (skip renders/Tier 3 uploads on explicit footage: text plan only). Pass each original once (bare path if single). Local CLI checks hashes, audio mix and decode; never uploads.

```text
python -B scripts/edit_tools.py preview timeline.json --source main=<original> --source side=<other> --output <new.mp4> --map-output <new.json>
```

Play inline when permitted. For Tier 3, get separate consent per preview upload. Fresh blind Astra sees clean preview **first** (no notes/intent/map), honoring DPAPI binding and consent (1 upload/round, <=2 rounds, no transferable refs). Ask for a retelling and confusing beats, repeats or bad joins by output time; check A/V coverage. Map to originals, verify, revise and revalidate.

Return one ordered proposal unless variants were asked. Lead with intervals and why the cut works; distinguish proposed, rendered and reviewed spans; include coverage and unresolved issues (including fault-truncated speech). Only the user approves.
