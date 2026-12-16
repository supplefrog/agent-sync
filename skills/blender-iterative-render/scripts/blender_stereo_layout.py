"""Sparse blocking from two calibrated views of a static set. Not a mesh reconstruction."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from blender_plate_fit import _cv, _features


def pairs(first, second):
    a, left = _features(first)[:2]
    b, right, (width, _) = _features(second)
    matches = _cv().BFMatcher().knnMatch(right, left, k=2)
    used, rows = set(), []
    for best, other in sorted(matches, key=lambda m: m[0].distance):
        if best.distance >= .77*other.distance:
            continue
        x, y = a[best.trainIdx], b[best.queryIdx]
        cell = tuple(y // max(6, width/40))
        if cell not in used:
            used.add(cell)
            rows.append([*x, *y])
    return np.asarray(rows)


def _refine(a, b, rot, t, tol):
    """Local five-DOF fit on consensus rays. Keep baseline length fixed."""
    if len(a) < 16:
        return rot, t
    cv = _cv()
    u, v = np.c_[a, np.ones(len(a))], np.c_[b, np.ones(len(b))]
    plane = np.linalg.svd(t.T, full_matrices=True)[2][1:]

    def pose(x):
        direction = t.ravel() + x[3:] @ plane
        return cv.Rodrigues(x[:3])[0] @ rot, (direction / np.linalg.norm(direction))[:, None]

    def residual(x):
        R, d = pose(x)
        E = np.cross(d.ravel(), R.T).T
        l, r = v @ E, u @ E.T
        denom = np.sqrt((l[:, :2]**2 + r[:, :2]**2).sum(axis=1))
        return (r*v).sum(axis=1)/np.maximum(denom, 1e-12)

    # Reweighted least squares on signed Sampson distances, with a bounded local search.
    x = np.zeros(5)
    scale = tol/3
    for _ in range(12):
        e = residual(x)
        jac = np.column_stack([(residual(x+dx)-e)/1e-7 for dx in np.eye(5)*1e-7])
        weight = 1/np.sqrt(1+(e/scale)**2)
        step, _, rank, _ = np.linalg.lstsq(jac*weight[:, None], -e*weight, rcond=None)
        if rank < 5 or np.linalg.norm(step) < 1e-9:
            break
        cost = np.log1p((e/scale)**2).sum()
        for factor in (1., .5, .25, .125):
            trial = x + factor*step
            if (np.linalg.norm(trial[:3]) < .05 and np.linalg.norm(trial[3:]) < .1 and
                    np.log1p((residual(trial)/scale)**2).sum() < cost):
                x = trial
                break
        else:
            break
    return pose(x)


def estimate(rows, sizes, lenses, baseline=1., *, principal=None, refine=False):
    """Camera 1 is the world origin; return Blender coordinates in baseline units."""
    cv = _cv()
    rows = np.asarray(rows, dtype=float)
    dims = np.asarray(sizes, dtype=float)
    if dims.shape != (2, 2) or not np.isfinite(dims).all() or dims.min() <= 0 or np.shape(lenses) != (2,):
        raise ValueError("Provide two image sizes and focal lengths")
    if (rows.ndim != 2 or rows.shape[1] != 4 or len(rows) < 24 or not np.isfinite(rows).all()
            or np.any(rows < 0) or np.any(rows >= dims.ravel())):
        raise ValueError("Supply at least 24 finite [x1, y1, x2, y2] matches within the plates")
    focal = dims[:, 0] * np.array(lenses)/36
    if not np.isfinite([*focal, baseline]).all() or min(*focal, baseline) <= 0:
        raise ValueError("Use two positive 36mm-equivalent lenses and a positive baseline")
    center = dims/2 if principal is None else np.asarray(principal, dtype=float)
    if center.shape != (2, 2) or not np.isfinite(center).all():
        raise ValueError("Use a finite principal point per image")
    a = (rows[:, :2]-center[0])/focal[0]
    b = (rows[:, 2:]-center[1])/focal[1]
    tol = 1.6/min(focal)
    _, flat = cv.findHomography(a, b, cv.RANSAC, tol*1.5)
    if flat is None or flat.mean() > .85:
        raise ValueError("Planar or rotating view pair; move sideways and include more depths")
    E, mask = cv.findEssentialMat(a, b, np.eye(3), method=cv.USAC_MAGSAC, threshold=tol, prob=.999)
    if E is None or mask is None or not mask.any():
        raise ValueError("No stable two-view geometry")
    if (flat[mask != 0] != 0).mean() > .85:
        raise ValueError("Inliers fit one plane or pure rotation; depth is ambiguous")
    _, rot, t, valid = cv.recoverPose(E, a, b, np.eye(3), mask=mask)
    if refine:
        keep = valid[:, 0] > 0
        rot, t = _refine(a[keep], b[keep], rot, t, tol)
    points = cv.triangulatePoints(np.eye(3, 4), np.c_[rot, t], a.T, b.T)
    with np.errstate(divide="ignore", invalid="ignore"):
        xyz = (points[:3]/points[3]).T
        right = xyz@rot.T + t.ravel()
        cosine = (xyz*(right@rot)).sum(axis=1) / (np.linalg.norm(xyz, axis=1)*np.linalg.norm(right, axis=1))
        angle = np.rad2deg(np.arccos(np.clip(cosine, -1., 1.)))
        error = np.maximum(np.linalg.norm(xyz[:, :2]/xyz[:, 2:]-a, axis=1),
                           np.linalg.norm(right[:, :2]/right[:, 2:]-b, axis=1)) * min(focal)
    ok = ((valid[:, 0] > 0) & (angle > 3) & (error < 1.8) & np.isfinite(xyz).all(axis=1)
          & (xyz[:, 2] > 0) & (right[:, 2] > 0))
    if ok.sum() < max(16, .15*len(rows)) or np.any(np.ptp(rows[ok], axis=0) < dims.reshape(-1)*.2):
        raise ValueError("Insufficient distributed matches with parallax; do not trust this reconstruction")
    axes = np.diag([1., -1., -1.])
    world = np.eye(4)
    world[:3, :3] = axes @ rot.T @ axes
    world[:3, 3] = -baseline * axes @ rot.T @ t.ravel()
    return dict(sizes=dims.astype(int).tolist(), lenses_mm=list(map(float, lenses)), baseline=float(baseline),
                principal=center.tolist(), refine=refine, camera_world=[np.eye(4).tolist(), world.tolist()],
                vertices=(baseline*xyz[ok] @ axes).tolist(), pairs=rows[ok].tolist(),
                parallax_deg=angle[ok].tolist(), matches=len(rows))


def make_layout(bpy, layout):
    """Create a loose-vertex mesh and two cameras. Never replace existing objects or save."""
    from mathutils import Matrix
    collection = bpy.data.collections.new("Two views • estimated")
    bpy.context.scene.collection.children.link(collection)
    mesh = bpy.data.meshes.new("Triangulated landmarks")
    mesh.from_pydata(layout["vertices"], [], [])
    mesh.update()
    points = bpy.data.objects.new(mesh.name, mesh)
    collection.objects.link(points)
    mesh.attributes.new("parallax_deg", "FLOAT", "POINT").data.foreach_set("value", layout["parallax_deg"])
    for i, mat in enumerate(layout["camera_world"]):
        data = bpy.data.cameras.new(f"View {i+1}")
        data.sensor_fit, data.sensor_width, data.lens = "HORIZONTAL", 36., layout["lenses_mm"][i]
        if "principal" in layout:
            w, h = layout["sizes"][i]
            cx, cy = layout["principal"][i]
            data.shift_x, data.shift_y = (w/2-cx)/w, (cy-h/2)/w
        camera = bpy.data.objects.new(data.name, data)
        collection.objects.link(camera)
        camera.matrix_world = Matrix(mat)
        camera["plate_size"] = layout["sizes"][i]
    return collection


def main():
    from PIL import Image, ImageDraw, ImageFont

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("views", type=Path, nargs=2)
    parser.add_argument("--lenses", type=float, nargs=2, required=True, help="36 mm horizontal gate equivalents")
    parser.add_argument("--baseline", type=float, default=1., help="Camera separation in scene units; default unit scale")
    parser.add_argument("--principal", type=float, nargs=4, metavar=("X1","Y1","X2","Y2"),
                        help="Principal points from top left, in pixels. Defaults to frame centers.")
    parser.add_argument("--refine", action="store_true", help="Try a robust local fit; compare with the raw pose")
    parser.add_argument("--out", type=Path, required=True, help="New output directory")
    args = parser.parse_args()
    if args.out.exists():
        raise ValueError("Choose a new output folder")
    def hashes():
        return [hashlib.sha256(p.read_bytes()).hexdigest() for p in args.views]
    before = hashes()
    images = []
    for path in args.views:
        with Image.open(path) as im:
            if im.getexif().get(274, 1) != 1:
                raise ValueError("Bake image orientation before matching")
            images.append(im.convert("RGB"))
    center = np.reshape(args.principal, (2, 2)) if args.principal else None
    result = estimate(pairs(*args.views), [im.size for im in images], args.lenses, args.baseline,
                      principal=center, refine=args.refine)
    if before != hashes():
        raise ValueError("Plate changed during measurement")
    result["sha256"] = before
    args.out.mkdir(parents=True)
    (args.out/"layout.json").write_text(json.dumps(result, allow_nan=False, indent=2), encoding="utf8")
    for i, im in enumerate(images):
        scale = min(4, max(1, round(1600/im.width)))
        if scale > 1:
            im = im.resize((im.width*scale, im.height*scale))
        draw = ImageDraw.Draw(im)
        font = ImageFont.load_default()
        for j, pair in enumerate(result["pairs"]):
            x, y = (v*scale for v in pair[2*i:2*i+2])
            draw.ellipse((x-3, y-3, x+3, y+3), outline="#ffe584", width=2)
            x = x+4 if x+34 < im.width else x-30
            draw.text((x, min(y, im.height-15)), str(j), font=font, fill="white", stroke_width=1, stroke_fill="black")
        im.save(args.out/f"view-{i+1}.png")
    print(f"{len(result['vertices'])}/{result['matches']} proposed landmarks; inspect both numbered plates")


if __name__ == "__main__":
    main()
