"""Validate source-frame keep lists. Reads JSON only, never media."""
import argparse
from fractions import Fraction
import json
import math
from pathlib import Path
import re


def unique_fields(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("duplicate JSON field")
    return data


def load_plan(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_fields)
    if isinstance(data, dict) and data.get("version") == 2:
        return timeline(data)
    fields = {"source_sha256", "clock", "fps", "frames", "keep"}
    if not isinstance(data, dict) or data.keys() != fields:
        raise ValueError("expected exactly: " + ", ".join(sorted(fields)))
    digest, rate, count = data["source_sha256"], data["fps"], data["frames"]
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
        raise ValueError("expected source_sha256 as 64 hex digits")
    if data["clock"] != "zero-based-cfr":
        raise ValueError("only confirmed zero-based-cfr is supported")
    if not isinstance(rate, str) or not re.fullmatch(r"[1-9][0-9]*/[1-9][0-9]*", rate):
        raise ValueError("expected exact fps as positive numerator/denominator")
    if type(count) is not int or count <= 0:
        raise ValueError("expected a positive integer frame count")
    keep = data["keep"]
    if not isinstance(keep, list):
        raise ValueError("expected a keep array")
    for i, pair in enumerate(keep):
        if not (isinstance(pair, list) and len(pair) == 2 and
                all(type(n) is int for n in pair) and 0 <= pair[0] < pair[1] <= count):
            raise ValueError(f"keep[{i}]: require integer frames 0 <= in < out <= {count}")
    end = 0
    for start, stop in sorted(keep):
        if start < end:
            raise ValueError(f"overlapping keeps at source frame {start}")
        end = stop
    return (digest.lower(), Fraction(rate), count), keep


def difference(left, right):
    """Source coverage in left but not right, regardless of playback order."""
    excluded = iter(sorted(right))
    cut = next(excluded, None)
    result = []
    for start, stop in sorted(left):
        while cut and cut[0] < stop:
            if start < cut[0]:
                result.append([start, cut[0]])
            start = max(start, cut[1])
            if start >= stop:
                break
            cut = next(excluded, None)
        if start < stop:
            result.append([start, stop])
    return result


def number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def schema(obj, required, optional=()):
    if not isinstance(obj, dict) or not set(required) <= obj.keys() <= set(required) | set(optional):
        raise ValueError(f"expected fields {required}, optional {optional}")


def timeline(data):
    schema(data, ("version", "sources", "clips"), ("title", "notes"))
    sources, clips = data["sources"], data["clips"]
    if (type(data["version"]) is not int or data["version"] != 2 or
            not isinstance(sources, dict) or not sources or not isinstance(clips, list) or
            not all(isinstance(data.get(k, ""), str) for k in ("title", "notes"))):
        raise ValueError("expected v2 with nonempty sources, clips array and optional text")
    units, limits = {}, {}
    for key, src in sources.items():
        schema(src, ("clock", "sha256"), ("fps", "frames", "duration"))
        if not key.strip() or not isinstance(src["sha256"], str) or not re.fullmatch("[a-fA-F0-9]{64}", src["sha256"]):
            raise ValueError("expected nonempty source ID and 64 hex digits for sha256")
        src["sha256"] = src["sha256"].lower()
        if src["clock"] == "zero-based-cfr":
            schema(src, ("clock", "sha256", "fps", "frames"))
            if (not isinstance(src["fps"], str) or not re.fullmatch("[1-9][0-9]*/[1-9][0-9]*", src["fps"])
                    or type(src["frames"]) is not int or src["frames"] <= 0):
                raise ValueError("expected positive rational fps and integer frames")
            rate = Fraction(src["fps"])
            src["fps"] = f"{rate.numerator}/{rate.denominator}"
            units[key], limits[key] = 1 / rate, src["frames"]
        elif src["clock"] == "source-seconds":
            schema(src, ("clock", "sha256", "duration"))
            if not number(src["duration"]) or src["duration"] <= 0:
                raise ValueError("expected finite positive duration")
            units[key], limits[key] = Fraction(1), src["duration"]
        else:
            raise ValueError("unsupported clock")

    def interval(key, pair):
        if not isinstance(key, str) or key not in sources:
            raise ValueError("unknown source ID")
        cfr = sources[key]["clock"] == "zero-based-cfr"
        if (not isinstance(pair, list) or len(pair) != 2 or
                not all(type(n) is int if cfr else number(n) for n in pair) or
                not 0 <= pair[0] < pair[1] <= limits[key]):
            raise ValueError(f"expected bounded [in,out) on {key}")
        return [Fraction(str(n)) * units[key] for n in pair]

    def seconds(*values):
        try:
            return [float(n) for n in values]
        except OverflowError:
            raise ValueError("seconds out of range") from None

    result, ordinary, t = [], {key: [] for key in sources}, Fraction(0)
    for clip in clips:
        schema(clip, ("source_id", "video"), ("audio", "audio_source_id", "audio_offset",
               "fade_ms", "reuse", "precision", "beat", "reason"))
        key, video = clip["source_id"], clip["video"]
        start, end = interval(key, video)
        aid, audio = clip.get("audio_source_id", key), clip.get("audio", video)
        fade, offset = clip.get("fade_ms", 15), clip.get("audio_offset", 0.0)
        reuse, precision = clip.get("reuse", False), clip.get("precision", "estimated")
        if (not number(fade) or not 0 <= fade <= 500 or not number(offset) or
                type(reuse) is not bool or precision not in ("estimated", "verified") or
                any(not isinstance(clip[k], str) or not clip[k].strip() for k in ("beat", "reason") if k in clip)):
            raise ValueError("invalid fade_ms, audio_offset, reuse, precision, beat or reason")
        if aid != key and ("audio" not in clip or audio is None):
            raise ValueError("cross-source audio requires an explicit interval")
        if aid == key and offset:
            raise ValueError("audio_offset requires cross-source audio")
        if not reuse:
            ordinary[key].append(video)
        source_audio = output_audio = None
        if audio is not None:
            a, b = interval(aid, audio)
            at = t + (a - start if key == aid else Fraction(str(offset)))
            if at < -Fraction(1, 1000000):
                raise ValueError("audio begins before output time zero")
            at = max(0, at)
            source_audio, output_audio = seconds(a, b), seconds(at, at + b - a)
        stop = t + end - start
        result.append(dict(clip, audio=audio, audio_source_id=aid, audio_offset=offset,
                           video_seconds=seconds(start, end), audio_seconds=source_audio,
                           output_video_seconds=seconds(t, stop), output_audio_seconds=output_audio,
                           reuse=reuse, fade_ms=fade, precision=precision))
        t = stop
    for key, pairs in ordinary.items():
        end = 0
        for start, stop in sorted(pairs):
            if start < end:
                raise ValueError(f"overlapping video on {key} without reuse")
            end = stop
    return dict(data, clips=result, total_seconds=seconds(t)[0], clip_count=len(result),
                joins_seconds=[c["output_video_seconds"][0] for c in result[1:]])


def compare(current, prior):
    def coverage(plan, key):
        merged = []
        for a, b in sorted(c["video"] for c in plan["clips"] if c["source_id"] == key):
            if merged and a <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        return merged

    def ordered(plan):
        return [tuple(c[k] for k in ("source_id", "video", "audio_source_id", "audio",
                                    "audio_offset", "fade_ms")) for c in plan["clips"]]

    changes = {}
    for key in sorted(current["sources"].keys() | prior["sources"].keys()):
        x, y = current["sources"].get(key), prior["sources"].get(key)
        if x and y and x != y:
            raise ValueError(f"baseline source hash or clock differs for {key}")
        after, before = coverage(current, key), coverage(prior, key)
        changes[key] = dict(added=difference(after, before), removed=difference(before, after))
    return dict(same_ordered_clips=ordered(current) == ordered(prior), sources=changes)


def report(plan, baseline=None):
    loaded = load_plan(plan)
    other_plan = load_plan(baseline) if baseline else None
    if baseline and isinstance(loaded, dict) != isinstance(other_plan, dict):
        raise ValueError("baseline version differs")
    if isinstance(loaded, dict):
        if baseline:
            loaded["comparison"] = compare(loaded, other_plan)
        return loaded
    source, keep = loaded
    fps = source[1]

    def seconds(frame):
        ms = round(1000 * frame / fps)
        return f"{ms // 1000}.{ms % 1000:03}"

    total = sum(stop - start for start, stop in keep)
    result = {
        "keep": keep,
        "source_seconds": [[seconds(a), seconds(b)] for a, b in keep],
        "kept_frames": total,
        "kept_seconds": seconds(total),
    }
    if baseline:
        other, before = other_plan
        if source != other:
            raise ValueError("baseline source hash, fps or frame count differs")
        result["comparison"] = {
            "baseline_keep": before,
            "same_ordered_cuts": keep == before,
            "added": difference(keep, before),
            "removed": difference(before, keep),
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("--baseline", type=Path, help="prior plan JSON for the same source")
    args = parser.parse_args()
    try:
        print(json.dumps(report(args.plan, args.baseline)))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
