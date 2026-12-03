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

TIME = r"(?:\d{2,}:)?\d{2}:\d{2}[.,]\d{3}"
TIMING_RE = re.compile(rf"^({TIME})[ \t]+-->[ \t]+({TIME})(?:[ \t]|$)")
TAG_RE = re.compile(r"<[^>]+>")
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


def cue_seconds(stamp: str) -> float:
    *hours, minutes, seconds = stamp.replace(",", ".").split(":")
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
                for speaker, content in voice_fragments(" ".join(lines[index + 1:])):
                    yield start, end, speaker, content
                break


def json3_cues(text: str):
    for event in json.loads(text)["events"]:
        content = "".join(seg.get("utf8", "") for seg in event.get("segs", []))
        content = " ".join(content.replace("\u200b", "").split())
        if content:
            start = event["tStartMs"] / 1000
            yield start, start + event.get("dDurationMs", 0) / 1000, None, content


def parse_vtt(path: Path, *, start=0.0, end=None, source_origin=0.0) -> list[dict[str, object]]:
    """Read either caption format, with chapter bounds in the caption file's clock."""
    if any(not math.isfinite(value) or value < 0 for value in (start, source_origin)):
        raise ValueError("Start and source origin must be finite and nonnegative")
    if end is not None and (not math.isfinite(end) or end <= start):
        raise ValueError("End must be finite and later than start")
    text = path.read_text(encoding="utf-8-sig")
    cues = json3_cues(text) if text.lstrip().startswith("{") else vtt_cues(text)
    segments = []
    previous = {}
    for cue_start, cue_end, speaker, content in sorted(cues, key=lambda cue: cue[0]):
        if not content or (cue_start < start and cue_end <= start):
            continue
        if end is not None and cue_start >= end:
            break
        words = content.split()
        prior = previous.get(speaker)
        rolling = prior is not None and cue_start - prior[0] <= ROLLING_WINDOW
        new_words = overlap_trim(prior[1], words) if rolling else words
        previous[speaker] = (cue_end, words)
        if not new_words:
            continue
        seconds = round(max(start, cue_start) + source_origin, 6)
        content = " ".join(new_words)
        segment = {"seconds": seconds, "timestamp": stamp(seconds), "text": content}
        if speaker:
            segment["speaker"] = speaker
            segment["text"] = f"{speaker}: {content}"
        segments.append(segment)
    return segments


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vtt", type=Path)
    parser.add_argument("--format", choices=("markdown", "text", "json"), default="markdown")
    parser.add_argument("--start", type=float, default=0.0, help="Inclusive start in caption-local seconds")
    parser.add_argument("--end", type=float, help="Exclusive end in caption-local seconds")
    parser.add_argument("--source-origin", type=float, default=0.0, help="Offset added to emitted timestamps")
    args = parser.parse_args()
    try:
        segments = parse_vtt(args.vtt, start=args.start, end=args.end, source_origin=args.source_origin)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    sys.stdout.reconfigure(encoding="utf-8")
    if args.format == "json":
        print(json.dumps(segments, ensure_ascii=False, indent=2))
    elif args.format == "text":
        print(" ".join(str(segment["text"]) for segment in segments))
    else:
        for segment in segments:
            print(f"[{segment['timestamp']}] {segment['text']}")


if __name__ == "__main__":
    main()
