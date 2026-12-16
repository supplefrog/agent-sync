"""Generate a private, offline, order-balanced preference exercise from matched stills."""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
from pathlib import Path
import random

from PIL import Image


def build(pairs, directory, out, *, inspect=False):
    if not pairs:
        raise ValueError("Supply at least one comparison")
    if not inspect and len(pairs) < 3:
        raise ValueError("Use three or more independent pairs for a preference exercise")
    if out.exists():
        raise ValueError("Use a new output folder")
    images, key, questions = {}, {}, []
    rng = random.SystemRandom()
    for n, pair in enumerate(pairs, 1):
        codes = []
        size = None
        for filename in pair["files"]:
            with Image.open(directory/filename) as im:
                if size and im.size != size:
                    raise ValueError(f"Mismatched dimensions in pair {n}")
                if im.mode not in ("RGB", "RGBA") or (im.mode == "RGBA" and im.getextrema()[3] != (255,255)):
                    raise ValueError("Use opaque display RGB images")
                size = im.size
                pixels = im.convert("RGB")
                code = hashlib.sha256(str(size).encode()+pixels.tobytes()).hexdigest()[:12]
                buf = io.BytesIO()
                pixels.info.clear()
                pixels.save(buf, "WEBP", lossless=True)
                images[code] = "data:image/webp;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
                key[code] = str(filename)
                codes.append(code)
        if not 2 <= len(codes) <= (3 if inspect else 2) or len(set(codes)) != len(codes):
            raise ValueError("Use distinct pairs (inspection also supports trios)")
        if not inspect:
            rng.shuffle(codes)
        q = dict(id=n, prompt=pair["question"], codes=codes, size=size)
        if inspect and "labels" in pair:
            labels = pair["labels"]
            if (not isinstance(labels, list) or len(labels) != len(codes)
                    or not all(isinstance(s, str) and 0 < len(s) <= 18 for s in labels)):
                raise ValueError(f"Use one short label per take in comparison {n}")
            q["labels"] = labels
        if inspect and "detail" in pair:
            d = pair["detail"]
            if not (0 <= d["x"] < size[0] and 0 <= d["y"] < size[1]):
                raise ValueError(f"Detail point outside pair {n}")
            q["detail"] = dict(x=d["x"], y=d["y"], label=d.get("label", "Detail"))
        questions.append(q)
    if not inspect:
        rng.shuffle(questions)
        first = questions[0]
        questions.insert(len(questions)-1, dict(first, codes=first["codes"][::-1]))
    data = json.dumps(dict(images=images, questions=questions, inspect=inspect), ensure_ascii=True).replace("<", r"\u003c")
    template = Path(__file__).with_name("preference_review.html").read_text(encoding="utf8")
    out.mkdir(parents=True)
    (out/"review.html").write_text(template.replace("/*PACK*/null", data), encoding="utf8")
    (out/"key.json").write_text(json.dumps(key, indent=2), encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pairs", type=Path, help="JSON list of {question, files: [pathA, pathB]} relative to this file")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--inspect", action="store_true", help="Keep input order, allow trios and hide voting")
    args = parser.parse_args()
    build(json.loads(args.pairs.read_bytes()), args.pairs.parent, args.out, inspect=args.inspect)
