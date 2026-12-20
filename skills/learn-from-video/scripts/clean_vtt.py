#!/usr/bin/env python3
"""Normalize WebVTT or YouTube JSON3 captions into timestamped text."""

from __future__ import annotations

import argparse
import html
import json
import math
import re
import sys
from pathlib import Path

# Accept single- or multi-digit hours (e.g. 0:01:02.000, 01:02:03.000, or 02:03.000).
TIME = r"(?:\d{1,2}:)?\d{2}:\d{2}[.,]\d{3}"
TIMING_RE = re.compile(rf"^({TIME})[ \t]+-->[ \t]+({TIME})(?:[ \t]|$)")
TAG_RE = re.compile(r"<[^>]+>")
# Only inline WebVTT word-timing tags (<00:01.500>) signal progressive rolling captions.
# Standard styling classes such as <c.important> must NOT trigger rolling-caption deduplication.
INLINE_CUE_TIME_RE = re.compile(r"<\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3}>")
VOICE_RE = re.compile(r"</v\s*>|<v(?:\.[^\s>]+)*\s+([^>]+)>", re.IGNORECASE)
ROLLING_WINDOW = 2.5


def stamp(total_seconds: float) -> str:
    seconds = int(total_seconds)
    return f"{seconds // 3600:02d}:{(seconds % 3600) // 60:02d}:{seconds % 60:02d}"


def clean(text: str) -> str:
    text = TAG_RE.sub("", text)
    return " ".join(html.unescape(text).replace("\u200b", "").split())


def overlap_trim(previous_words: list[str], words: list[str]) -> list[str]:
    maximum = min(40, len(previous_words), len(words))
    for size in range(maximum, 0, -1):
        if previous_words[-size:] == words[:size]:
            return words[size:]
    return words


def cue_seconds(timestamp_text: str) -> float:
    *hours, minutes, seconds = timestamp_text.replace(",", ".").split(":")
    return int(hours[0] if hours else 0) * 3600 + int(minutes) * 60 + float(seconds)


def voice_fragments(payload: str):
    speaker = None
    cursor = 0
    for tag in VOICE_RE.finditer(payload):
        yield speaker, clean(payload[cursor:tag.start()])
        speaker = clean(tag[1]) if tag[1] is not None else None
        cursor = tag.end()
    yield speaker, clean(payload[cursor:])


def vtt_cues(text: str):
    blocks = re.split(r"\n[ \t]*\n", text)
    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not lines or re.match(r"^(?:WEBVTT|NOTE|STYLE|REGION)(?:\s|$)", lines[0]):
            continue
        for index, line in enumerate(lines[:2]):
            match = TIMING_RE.match(line)
            if match:
                start, end = map(cue_seconds, match.groups())
                raw_payload = " ".join(lines[index + 1:])
                has_inline_time = bool(INLINE_CUE_TIME_RE.search(raw_payload))
                for speaker, content in voice_fragments(raw_payload):
                    yield start, end, speaker, content, has_inline_time
                break


def json3_cues(text: str):
    data = json.loads(text)
    for event in data.get("events", []):
        raw_start = event.get("tStartMs")
        if not isinstance(raw_start, (int, float)) or not math.isfinite(raw_start):
            continue
        content = "".join(str(seg.get("utf8", "")) for seg in event.get("segs", []))
        content = " ".join(html.unescape(content).replace("\u200b", "").split())
        if content:
            start = raw_start / 1000
            raw_dur = event.get("dDurationMs", 0)
            dur = (raw_dur / 1000) if isinstance(raw_dur, (int, float)) and math.isfinite(raw_dur) else 0.0
            yield start, start + max(0.0, dur), None, content, False


def parse_vtt(path: Path, *, start=0.0, end=None, source_origin=0.0) -> list[dict[str, object]]:
    """Read either caption format, with chapter bounds in the caption file's clock."""
    if any(not math.isfinite(value) or value < 0 for value in (start, source_origin)):
        raise ValueError("Start and source origin must be finite and nonnegative")
    if end is not None and (not math.isfinite(end) or end <= start):
        raise ValueError("End must be finite and later than start")
    text = path.read_text(encoding="utf-8-sig")
    is_json3 = text.lstrip().startswith("{")
    raw_cues = list(json3_cues(text) if is_json3 else vtt_cues(text))

    # YouTube JSON3 auto-caption events overlap in duration by design and never duplicate rolling lines;
    # trimming JSON3 would delete genuine repeated speech. Apply rolling overlap trimming only to WebVTT
    # cues that temporally overlap or follow an inline-timestamped rolling caption cue.
    segments = []
    previous = {}
    for cue_start, cue_end, speaker, content, has_inline_time in sorted(raw_cues, key=lambda cue: cue[0]):
        if not content or (cue_start < start and cue_end <= start):
            continue
        if end is not None and cue_start >= end:
            break
        words = content.split()
        prior = previous.get(speaker)
        if not is_json3 and prior is not None:
            prior_end, prior_words, prior_rolling = prior
            temporally_overlaps = cue_start < prior_end
            rolling_followup = (has_inline_time or prior_rolling) and (cue_start - prior_end <= ROLLING_WINDOW)
            should_trim = temporally_overlaps or rolling_followup
        else:
            should_trim = False
        new_words = overlap_trim(prior[1], words) if should_trim else words
        trimmed_any = len(new_words) < len(words)
        # Propagate rolling status only when this cue itself carries inline word timestamps
        # or actually trimmed rolling overlap from a prior rolling cue (never across unrelated cues).
        is_rolling_cue = (not is_json3) and (has_inline_time or (should_trim and trimmed_any))
        previous[speaker] = (cue_end, words, is_rolling_cue)
        if not new_words:
            continue
        seconds = round(max(start, cue_start) + source_origin, 6)
        raw_end = cue_end if cue_end > cue_start else cue_start
        if end is not None:
            raw_end = min(end, raw_end)
        end_seconds = round(max(max(start, cue_start), raw_end) + source_origin, 6)
        content = " ".join(new_words)
        segment = {"seconds": seconds, "end_seconds": end_seconds, "timestamp": stamp(seconds), "text": content}
        if speaker:
            segment["speaker"] = speaker
            segment["text"] = f"{speaker}: {content}"
        segments.append(segment)
    return segments


def caption_intervals(path: Path, *, start=0.0, end=None, source_origin=0.0) -> list[tuple[float, float]]:
    """Return merged (start, end) speech spans from raw VTT or JSON3 cues."""
    if any(not math.isfinite(value) or value < 0 for value in (start, source_origin)):
        raise ValueError("Start and source origin must be finite and nonnegative")
    if end is not None and (not math.isfinite(end) or end <= start):
        raise ValueError("End must be finite and later than start")
    text = path.read_text(encoding="utf-8-sig")
    raw_cues = list(json3_cues(text) if text.lstrip().startswith("{") else vtt_cues(text))
    spans = []
    for cue_start, cue_end, _speaker, content, _inline in sorted(raw_cues, key=lambda cue: cue[0]):
        if not content or (cue_start < start and cue_end <= start):
            continue
        if end is not None and cue_start >= end:
            break
        left = round(max(start, cue_start) + source_origin, 6)
        right_raw = cue_end if cue_end > cue_start else cue_start + 0.5
        if end is not None:
            right_raw = min(end, right_raw)
        right = round(max(left, right_raw + source_origin), 6)
        if right > left:
            if spans and left <= spans[-1][1]:
                spans[-1] = (spans[-1][0], max(spans[-1][1], right))
            else:
                spans.append((left, right))
    return spans


def _cue_end(cue) -> float:
    return max(float(cue["seconds"]), float(cue.get("end_seconds", cue.get("_end_seconds", cue["seconds"]))))


def compact_lines(
    segments,
    *,
    gap_threshold: float | None = 30.0,
    duration: float | None = None,
    window_start: float | None = None,
    window_end: float | None = None,
):
    """Group nearby cues for reading, preserving words, speaker changes, and true silent gaps."""
    if gap_threshold is not None and (not math.isfinite(gap_threshold) or gap_threshold <= 0):
        raise ValueError("gap_threshold must be positive")
    if duration is not None and (not math.isfinite(duration) or duration <= 0):
        raise ValueError("duration must be positive")
    if window_start is not None and (not math.isfinite(window_start) or window_start < 0):
        raise ValueError("window_start must be finite and nonnegative")
    if window_end is not None and (not math.isfinite(window_end) or window_end <= 0):
        raise ValueError("window_end must be finite and positive")

    check_bounds = (window_start is not None) or (window_end is not None) or (duration is not None)
    eff_start = window_start if window_start is not None else 0.0
    eff_end = window_end if window_end is not None else duration
    if eff_end is not None and eff_end < eff_start:
        raise ValueError("window_end must be greater than or equal to window_start")

    if not segments:
        if eff_end is not None and gap_threshold is not None and (eff_end - eff_start) >= gap_threshold:
            yield f"[gap {stamp(eff_start)}–{stamp(eff_end)} ({int(round(eff_end - eff_start))}s no captions)]"
        return

    if check_bounds and gap_threshold is not None:
        lead = segments[0]["seconds"] - eff_start
        if lead >= gap_threshold:
            yield f"[gap {stamp(eff_start)}–{segments[0]['timestamp']} ({int(round(lead))}s no captions)]"

    group = []
    group_max_end = 0.0
    for cue in segments:
        if group:
            start_gap = cue["seconds"] - group[-1]["seconds"]
            silent_gap = max(0.0, cue["seconds"] - group_max_end)
            if (cue["seconds"] - group[0]["seconds"] >= 30
                    or start_gap > 8
                    or cue.get("speaker") != group[-1].get("speaker")):
                yield f"[{group[0]['timestamp']}] " + " ".join(item["text"] for item in group)
                prev_end = group_max_end
                group.clear()
                group_max_end = 0.0
                if gap_threshold is not None and silent_gap >= gap_threshold:
                    yield f"[gap {stamp(prev_end)}–{cue['timestamp']} ({int(round(silent_gap))}s no captions)]"
        group.append(cue)
        group_max_end = max(group_max_end, _cue_end(cue))

    if group:
        yield f"[{group[0]['timestamp']}] " + " ".join(item["text"] for item in group)
        if eff_end is not None and gap_threshold is not None:
            tail = eff_end - group_max_end
            if tail >= gap_threshold:
                yield f"[gap {stamp(group_max_end)}–{stamp(eff_end)} ({int(round(tail))}s no captions)]"


def expand_context_windows(all_segments, hit_segments, context_seconds: float):
    """Merge +/-context_seconds windows around hit cues into disjoint ordered cue lists."""
    if not math.isfinite(context_seconds) or context_seconds < 0:
        raise ValueError("Context seconds must be finite and nonnegative")
    if not hit_segments:
        return []
    raw_bounds = sorted((max(0.0, h["seconds"] - context_seconds), h["seconds"] + context_seconds) for h in hit_segments)
    merged = []
    for left, right in raw_bounds:
        if merged and left <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], right))
        else:
            merged.append((left, right))
    windows = []
    for left, right in merged:
        window = [seg for seg in all_segments if left <= seg["seconds"] <= right]
        if window:
            windows.append(window)
    return windows


def find_cues(segments, terms, limit):
    """Locate literal phrases, including across cues. Spread a capped result over all hits."""
    if limit < 1:
        raise ValueError("Match limit must be positive")
    phrases = {" ".join(term.casefold().split()) for term in terms}
    if "" in phrases:
        raise ValueError("Search terms cannot be empty")
    parts = [segment["text"].casefold() for segment in segments]
    joined = " ".join(parts)
    offset = 0
    hits = []
    for segment, part in zip(segments, parts):
        end = offset + len(part)
        # Include enough of the next cue(s) to match a phrase starting on this cue's final character.
        if any(joined.find(term, offset, end + len(term) - 1) >= 0 for term in phrases):
            hits.append(segment)
        offset = end + 1
    if len(hits) <= limit:
        return hits, len(hits)
    return [hits[round(i * (len(hits) - 1) / max(1, limit - 1))] for i in range(limit)], len(hits)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vtt", type=Path)
    parser.add_argument("--format", choices=("markdown", "text", "json", "compact"), default="markdown",
                        help="compact groups nearby cues under their first timestamp (up to 30s)")
    parser.add_argument("--start", type=float, default=0.0, help="Inclusive start in caption-local seconds")
    parser.add_argument("--end", type=float, help="Exclusive end in caption-local seconds")
    parser.add_argument("--source-origin", type=float, default=0.0, help="Offset added to emitted timestamps")
    parser.add_argument("--find", nargs="+", help="Locate any case-insensitive literal phrase")
    parser.add_argument("--limit", type=int, default=12, help="Maximum matching cues shown with --find")
    parser.add_argument("--context", type=float, default=0.0,
                        help="Seconds of surrounding context on each side of --find hits (returns merged windows)")
    parser.add_argument("--duration", type=float, default=None,
                        help="Optional recording duration in seconds to mark leading/trailing silent gaps in compact mode")
    args = parser.parse_args()
    try:
        if args.context and not args.find:
            parser.error("--context requires --find")
        if not math.isfinite(args.context) or args.context < 0:
            parser.error("--context must be finite and nonnegative")
        all_segments = parse_vtt(args.vtt, start=args.start, end=args.end, source_origin=args.source_origin)
        windows = None
        segments = all_segments
        if args.find:
            if args.context == 0 and args.format in {"text", "compact"}:
                parser.error("--find needs per-cue timestamps (or pass --context SECONDS). Use markdown or json.")
            hits, total = find_cues(all_segments, args.find, args.limit)
            print(f"Showing {len(hits)} of {total} matching cue starts. Check context in the source.",
                  file=sys.stderr)
            if args.context > 0:
                windows = expand_context_windows(all_segments, hits, args.context)
                segments = [seg for window in windows for seg in window]
            else:
                segments = hits
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        parser.error(str(exc))
    sys.stdout.reconfigure(encoding="utf-8")
    if args.format == "json":
        public = [{k: v for k, v in seg.items() if k != "end_seconds"} for seg in segments]
        print(json.dumps(public, ensure_ascii=False, indent=2))
    elif windows is not None:
        for idx, window in enumerate(windows):
            if idx:
                print("---")
            if args.format == "compact":
                for line in compact_lines(window):
                    print(line)
            elif args.format == "text":
                print(" ".join(str(segment["text"]) for segment in window))
            else:
                for segment in window:
                    print(f"[{segment['timestamp']}] {segment['text']}")
    elif args.format == "compact":
        local_end = (
            min(args.end, args.duration)
            if (args.end is not None and args.duration is not None)
            else (args.end if args.end is not None else args.duration)
        )
        if local_end is not None and local_end <= args.start:
            parser.error("Window end/duration must be later than --start")
        has_window = (args.start > 0) or (args.end is not None) or (args.duration is not None)
        w_start = (args.start + args.source_origin) if has_window else None
        w_end = (local_end + args.source_origin) if local_end is not None else None
        for line in compact_lines(segments, window_start=w_start, window_end=w_end):
            print(line)
    elif args.format == "text":
        print(" ".join(str(segment["text"]) for segment in segments))
    else:
        for segment in segments:
            print(f"[{segment['timestamp']}] {segment['text']}")


if __name__ == "__main__":
    main()
