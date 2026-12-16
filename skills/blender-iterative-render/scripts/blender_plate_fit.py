"""Estimate a Blender pinhole camera from known landmarks or a matched scene render."""
from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

import numpy as np


def _cv():
    try:
        import cv2
    except ImportError as exc:
        raise RuntimeError("Install opencv-python-headless in the host Python environment, not Blender") from exc
    return cv2


def _features(image):
    cv = _cv()
    gray = image if isinstance(image, np.ndarray) else cv.imdecode(
        np.fromfile(image, dtype=np.uint8), cv.IMREAD_GRAYSCALE | cv.IMREAD_IGNORE_ORIENTATION)
    if gray is None:
        raise ValueError("Cannot decode plate")
    points, desc = cv.SIFT_create(nfeatures=8000, contrastThreshold=.018).detectAndCompute(gray, None)
    if len(points) < 16:
        raise ValueError("Too few textured features; use measured landmarks instead")
    # OpenCV's first pixel centre is 0,0. Blender's frame starts at the outer corner.
    return np.array([p.pt for p in points]) + .5, desc, gray.shape[::-1]


def index_master(args, bp):
    """Build an explicit, reusable 3D feature index. No scripts or render jobs in the blend."""
    dest = Path(args.out).resolve()
    if dest.suffix.lower() != ".npz" or dest.exists():
        raise ValueError("Use a new .npz index path")
    blend, image = Path(args.blend).resolve(), Path(args.master).resolve()
    def signature():
        return dict(blend=bp._sha256_path(blend), master=bp._sha256_path(image))

    hashes = signature()
    xy, desc, size = _features(image)
    with tempfile.TemporaryDirectory() as tmp:
        req, result = Path(tmp)/"request.json", Path(tmp)/"hits.json"
        req.write_text(json.dumps(dict(size=size, frame=args.frame, xy=xy.tolist(), exclude=args.exclude)), encoding="utf8")
        cmd = [bp.find_blender_executable(args.blender), "--factory-startup", "--disable-autoexec",
               "-b", str(blend), "--python-exit-code", "7", "-P", str(Path(__file__).with_name("blender_plate_rays.py")),
               "--", str(req), str(result)]
        subprocess.run(cmd, check=True, timeout=240, stdout=subprocess.DEVNULL)
        hits = np.array(json.loads(result.read_bytes()))
    if len(hits) < 16 or signature() != hashes:
        raise ValueError("Too few surface hits or master changed")
    ids = hits[:, 0].astype(int)
    meta = dict(**hashes, frame=args.frame, exclude=args.exclude, size=size, count=len(ids),
                cv=_cv().__version__, schema=1)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("xb") as f:
        np.savez(f, meta=json.dumps(meta), xyz=hits[:, 1:], desc=desc[ids], xy=xy[ids])
    return meta


def read_index(index):
    with np.load(index, allow_pickle=False) as data:
        meta = json.loads(str(data["meta"]))
        if meta["schema"] != 1:
            raise ValueError("Regenerate plate index")
        return meta, data["desc"], data["xy"], data["xyz"]


def match(index, reference):
    """One match per patch and master point. Holdout splitting happens *after* deduplication."""
    meta, descriptors, ref, world = index
    xy, desc, (w, _) = _features(reference)
    candidates = _cv().BFMatcher().knnMatch(desc, descriptors, k=2)
    best = sorted((a for a, b in candidates if a.distance < .77*b.distance), key=lambda a: a.distance)
    rows, used, cells = [], set(), set()
    for m in best:
        p = xy[m.queryIdx]
        cell = tuple(np.floor(p / max(w/40, 6)))
        key = tuple(np.floor(ref[m.trainIdx] / 3))
        if key not in used and cell not in cells:
            rows.append([*world[m.trainIdx], *p])
            used.add(key)
            cells.add(cell)
    return rows, meta


def solve(rows, size, lens_mm=None):
    """Rows are world XYZ and target xy. Output uses a 36 mm horizontal gate."""
    cv = _cv()
    w, h = size
    pairs = np.asarray(rows, dtype=float)
    if (len(pairs) < 16 or pairs.shape != (len(pairs), 5) or not np.isfinite(pairs).all()
            or np.any(pairs[:, 3:] < 0) or np.any(pairs[:, 3:] >= size)):
        raise ValueError("Supply at least 16 distinct finite [X,Y,Z,x,y] rows within the plate")
    if len(np.unique(pairs[:, :3], axis=0)) != len(pairs) or len(np.unique(pairs[:, 3:], axis=0)) != len(pairs):
        raise ValueError("Duplicate correspondences")
    if lens_mm is not None and not 1 <= lens_mm <= 5000:
        raise ValueError("Expected a positive, finite lens in mm")
    # Never optimize using the reserved fifth, including during focal selection.
    order = np.random.default_rng(47).permutation(len(pairs))
    test, train = np.split(order, [max(4, len(order)//5)])
    xyz, uv = pairs[:, :3].copy(), pairs[:, 3:].copy()
    tol = max(2., .005 * max(size))
    best = None
    for mm in ([lens_mm] if lens_mm is not None else np.geomspace(12, 120, 26)):
        f = w * mm / 36
        K = np.array([[f, 0, w/2], [0, f, h/2], [0, 0, 1.]])
        ok, r, t, keep = cv.solvePnPRansac(xyz[train], uv[train], K, None, iterationsCount=400,
                                         reprojectionError=tol * 1.5, flags=cv.SOLVEPNP_EPNP)
        if not ok or len(keep) < 8:
            continue
        ids = train[keep.ravel()]
        r, t = cv.solvePnPRefineLM(xyz[ids], uv[ids], K, None, r, t)
        delta = cv.projectPoints(xyz[train], r, t, K, None)[0][:, 0] - uv[train]
        cost = np.minimum((delta**2).sum(axis=1), (1.5*tol)**2).mean()
        if np.isfinite(cost) and (best is None or cost < best[0]):
            best = cost, K, r, t
    if best is None:
        raise ValueError("No consistent camera; check blockout and feature overlap")
    _, K, r, t = best
    flags = (cv.CALIB_USE_INTRINSIC_GUESS | cv.CALIB_FIX_ASPECT_RATIO | cv.CALIB_FIX_PRINCIPAL_POINT
             | cv.CALIB_ZERO_TANGENT_DIST | cv.CALIB_FIX_K1 | cv.CALIB_FIX_K2 | cv.CALIB_FIX_K3)
    for scale in (1.5, 1., .8):
        delta = cv.projectPoints(xyz[train], r, t, K, None)[0][:, 0] - uv[train]
        ids = train[np.linalg.norm(delta, axis=1) <= tol*scale]
        if len(ids) < max(9, .35*len(train)):
            raise ValueError("Insufficient training consensus")
        spread = np.linalg.svd(xyz[ids] - xyz[ids].mean(axis=0), compute_uv=False)
        if spread[-1] < .002 * spread[0] or np.any(np.ptp(uv[ids], axis=0) < np.array(size)*.2):
            raise ValueError("Use well-spaced non-coplanar anchors from multiple depths")
        if lens_mm is None:
            _, K, _, rotations, translations = cv.calibrateCamera(
                [xyz[ids].astype("f")], [uv[ids].astype("f")], (w, h), K, None, flags=flags)
            r, t = rotations[0], translations[0]
        else:
            r, t = cv.solvePnPRefineLM(xyz[ids], uv[ids], K, None, r, t)
    fitted_mm = float(36*K[0, 0]/w)
    if lens_mm is None and not 12 <= fitted_mm <= 120:
        raise ValueError("Unreliable focal estimate; supply a known lens")
    rot = cv.Rodrigues(r)[0]
    world = np.eye(4)
    world[:3, :3] = rot.T @ np.diag([1., -1., -1.])
    world[:3, 3] = (-rot.T @ t).ravel()
    pred = cv.projectPoints(xyz, r, t, K, None)[0][:, 0]
    error = np.linalg.norm(pred-uv, axis=1)
    in_front = (xyz @ rot[2] + t[2, 0]) > 0
    good = (error <= tol) & in_front
    if not np.isfinite(error).all() or not in_front[ids].all() or good[test].mean() < .6:
        raise ValueError("Held-out landmarks disagree or points behind lens; no usable camera")
    return dict(size=size, sensor_fit="HORIZONTAL", sensor_width_mm=36, lens_mm=fitted_mm,
                matrix_world=world.tolist(), matches=len(pairs), train_used=len(ids), threshold_px=tol,
                holdout=dict(total=len(test), within=int(good[test].sum()), median_px=float(np.median(error[test]))),
                checks=[dict(xy=uv[i].tolist(), projected=pred[i].tolist(), ok=bool(good[i])) for i in test])


def fit(args, bp):
    from PIL import Image, ImageDraw

    out, image = Path(args.out), Path(args.reference)
    if out.exists():
        raise ValueError("Use a new output directory for each fit")
    raw = image.read_bytes()
    with Image.open(image) as im:
        if im.getexif().get(274, 1) != 1:
            raise ValueError("Bake EXIF orientation before fitting")
        sheet = im.convert("RGB")
    input_path = Path(args.index or args.marks)
    input_sha = bp._sha256_path(input_path)
    if args.index:
        rows, source = match(read_index(args.index), image)
    else:
        rows, source = json.loads(Path(args.marks).read_bytes()), {}
    result = solve(rows, sheet.size, args.lens_mm)
    result.update(source=source, reference_sha256=hashlib.sha256(raw).hexdigest(),
                  input_sha256=input_sha)
    if result["reference_sha256"] != bp._sha256_path(image) or input_sha != bp._sha256_path(input_path):
        raise ValueError("Plate fit inputs changed")
    draw = ImageDraw.Draw(sheet)
    for check in result["checks"]:
        x, y = check["xy"]
        color = "#50f6b0" if check["ok"] else "#ff714f"
        draw.ellipse((x-4, y-4, x+4, y+4), outline=color, width=2)
        draw.line([x, y, *check["projected"]], fill=color, width=2)
    out.mkdir(parents=True)
    sheet.save(out/"check.png")
    (out/"camera.json").write_text(json.dumps(result, allow_nan=False, indent=2), encoding="utf8")
    return {k: result[k] for k in ("lens_mm", "matches", "train_used", "holdout")}
