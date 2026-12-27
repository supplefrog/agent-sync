"""Validate source-frame keep lists. Reads JSON only, never media."""
import argparse
from fractions import Fraction
import json
from pathlib import Path
import re


def unique_fields(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("duplicate JSON field")
    return data


def load_plan(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_fields)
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


def report(plan, baseline):
    source, keep = load_plan(plan)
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
        other, before = load_plan(baseline)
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
