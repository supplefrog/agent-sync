"""Build two counterbalanced, pixels-only review packets. Keep the key with the producer."""
from __future__ import annotations

import json
import secrets
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

from blender_motion_proof import preview


def _stills(paths, dest):
    size = None
    for label, path in zip("AB", paths):
        with Image.open(path) as im:
            if im.format != "PNG" or im.is_animated or im.mode not in {"RGB", "RGBA"}:
                raise ValueError("Use flattened display RGB PNGs")
            if im.mode == "RGBA" and im.getextrema()[3] != (255, 255):
                raise ValueError("Use flattened display RGB PNGs")
            if size and im.size != size:
                raise ValueError("Match image dimensions before comparing")
            size = im.size
            clean = im.convert("RGB")
            clean.info.clear()
            clean.save(dest / f"{label}.png")
    return dict(size=size)


def _sheets(a, b, fps, dest):
    """No hand-picked highlights. Keep even a single dropped beat visible to still-only readers."""
    n, h, w, _ = a.shape
    cell_w, cell_h = 2*w + 16, h + 26
    for start in range(0, n, 12):
        count = min(n-start, 12)
        sheet = Image.new("RGB", (cell_w*2, cell_h*((count+1)//2)), "#16191c")
        draw = ImageDraw.Draw(sheet)
        for j in range(count):
            i = start+j
            x, y = (j%2)*cell_w, (j//2)*cell_h
            draw.text((x+4, y+4), f"A   {i+1}   {i/fps:.3f}s", fill="white")
            draw.text((x+w+8, y+4), f"B   {i+1}", fill="white")
            sheet.paste(Image.fromarray(a[i]), (x+4, y+22))
            sheet.paste(Image.fromarray(b[i]), (x+w+8, y+22))
        sheet.save(dest / f"frames-{start+1:03d}.png")


def _movie(paths, dest):
    # Restart both clocks at zero, with no audio, filenames, metadata or burned-in captions added.
    graph = ("[0:v:0]setpts=PTS-STARTPTS[left];[1:v:0]setpts=PTS-STARTPTS[right];"
             "[left][right]hstack=inputs=2[v]")
    subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-nostdin",
                    "-noautorotate", "-i", str(paths[0]), "-noautorotate", "-i", str(paths[1]),
                    "-filter_complex", graph, "-map", "[v]", "-an", "-map_metadata", "-1",
                    "-map_chapters", "-1", "-c:v", "libx264", "-crf", "14", "-pix_fmt", "yuv420p",
                    "-fps_mode", "passthrough", str(dest / "pair.mp4")], check=True)


def run(args, sha256):
    paths = [Path(p).resolve() for p in args.inputs]
    dest = Path(args.out).resolve()
    if dest.exists():
        raise ValueError("Use a new directory for each blind review")
    suffixes = {p.suffix.lower() for p in paths}
    if suffixes not in ({".mp4"}, {".png"}):
        raise ValueError("Use two PNGs or two MP4s")
    if secrets.randbelow(2):
        paths.reverse()
    hashes = [sha256(p) for p in paths]
    if hashes[0] == hashes[1]:
        raise ValueError("Identical inputs")
    clips = None
    if suffixes == {".mp4"}:
        (a, size, fps), (b, other_size, other_fps) = map(preview, paths)
        if size != other_size or len(a) != len(b) or abs(fps - other_fps) > .00001:
            raise ValueError("Match clip dimensions, frame count and frame rate before comparing")
        if any(v % 2 for v in size):
            raise ValueError("Use even video dimensions")
        clips = [a, b]
        info = dict(size=size, frames=len(a), fps=fps)

    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        root = Path(tmp) / "packets"
        key = {}
        for name in ("one", "two"):
            folder = root / name
            folder.mkdir(parents=True)
            if clips is None:
                info = _stills(paths, folder)
            else:
                _movie(paths, folder)
                _sheets(*clips, fps, folder)
                clips.reverse()
            key[name] = {label: dict(source=str(p), sha256=h) for label, p, h in zip("AB", paths, hashes)}
            paths.reverse()
            hashes.reverse()
        if hashes != [sha256(p) for p in paths]:
            raise ValueError("Inputs changed during review preparation")
        (root / "key.json").write_text(json.dumps(dict(order=key, **info), indent=2), encoding="utf-8")
        root.rename(dest)
    return info
