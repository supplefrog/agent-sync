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


def build(pairs, directory, out):
    if len(pairs) < 3:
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
        if len(codes) != 2 or len(set(codes)) != 2:
            raise ValueError("Expected two distinct images per question")
        rng.shuffle(codes)
        questions.append(dict(id=n, prompt=pair["question"], codes=codes))
    rng.shuffle(questions)
    first = questions[0]
    questions.insert(len(questions)-1, dict(first, codes=first["codes"][::-1]))
    data = json.dumps(dict(images=images, questions=questions), ensure_ascii=True).replace("<", r"\u003c")
    template = Path(__file__).with_name("preference_review.html").read_text(encoding="utf8")
    out.mkdir(parents=True)
    (out/"review.html").write_text(template.replace("/*PACK*/null", data), encoding="utf8")
    (out/"key.json").write_text(json.dumps(key, indent=2), encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pairs", type=Path, help="JSON list of {question, files: [pathA, pathB]} relative to this file")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    build(json.loads(args.pairs.read_bytes()), args.pairs.parent, args.out)
