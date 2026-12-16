"""Fixed-lens camera paths from overlapping plates. Blender import is always opt-in."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np


def smooth_path(poses, window):
    """Local quadratic least squares and nearest proper rotation; never change frame timing."""
    if window == 1:
        return poses.copy()
    if not 5 <= window <= len(poses) or window % 2 == 0:
        raise ValueError("Use 1 or an odd window of at least five frames within the shot")
    out = poses.copy()
    for i in range(len(poses)):
        lo = min(len(poses)-window, max(0, i-window//2))
        t = np.arange(lo, lo+window) - i
        weights = np.linalg.pinv(np.vander(t, 3, increasing=True))[0]
        out[i, :3] = np.einsum("i,ijk->jk", weights, poses[lo:lo+window, :3])
    u, singular, vt = np.linalg.svd(out[:, :3, :3])
    if singular.min() < .5 or np.any(np.linalg.det(u @ vt) < 0):
        raise ValueError("Discontinuous rotation; split the shot or reduce smoothing")
    out[:, :3, :3] = u @ vt
    return out


def track(args, bp):
    import blender_plate_fit as fit
    from blender_motion_proof import probe

    video, index, out = map(Path, (args.video, args.index, args.out))
    if out.suffix.lower() != ".json" or out.exists():
        raise ValueError("Choose a new .json path")
    video_sha, index_sha = bp._sha256_path(video), bp._sha256_path(index)
    w, h, n, fps = probe(video)
    features = fit.read_index(index)
    cv = fit._cv()
    cap = cv.VideoCapture(str(video))
    matches = []
    try:
        cap.set(cv.CAP_PROP_ORIENTATION_AUTO, 0)
        for i in range(n):
            ok, frame = cap.read()
            if not ok or frame.shape[:2] != (h, w):
                raise ValueError(f"Decode mismatch at frame {i+args.first}")
            matches.append(fit.match(features, cv.cvtColor(frame, cv.COLOR_BGR2GRAY))[0])
        if cap.read()[0]:
            raise ValueError("Extra frames in clip")
    finally:
        cap.release()
    samples = []
    lens = args.lens_mm
    if lens is None:
        for i in np.linspace(0, n-1, min(n, 6), dtype=int):
            samples.append(fit.solve(matches[i], (w, h))["lens_mm"])
        lens = float(np.median(samples))
        if np.ptp(samples) > .08*lens:
            raise ValueError("Inconsistent focal estimates. Use a continuous fixed-lens shot or provide calibration")
    fits = []
    for i, rows in enumerate(matches):
        try:
            fits.append(fit.solve(rows, (w, h), lens))
        except ValueError as exc:
            raise ValueError(f"Cannot recover frame {i+args.first}: {exc}") from exc
    raw = np.array([r["matrix_world"] for r in fits])
    cleaned = smooth_path(raw, args.smooth)
    if video_sha != bp._sha256_path(video) or index_sha != bp._sha256_path(index):
        raise ValueError("Inputs changed during track")
    result = dict(source=features[0], video_sha256=video_sha, index_sha256=index_sha,
                  lens_mm=lens, samples_mm=samples, size=[w, h], first=args.first, fps=fps, smooth=args.smooth,
                  raw_holdout=[r["holdout"] for r in fits], raw=raw.tolist(), poses=cleaned.tolist())
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("x", encoding="utf8") as f:
        json.dump(result, f, allow_nan=False)
    return dict(frames=n, lens_mm=lens, raw_median_px=float(np.median(
        [r["median_px"] for r in result["raw_holdout"]])), smooth=args.smooth)


def make_camera(bpy, result):
    """Create an independent camera in a staged scene. Don't switch active camera or save."""
    from mathutils import Matrix

    scene = bpy.context.scene
    r = scene.render
    w, h = result["size"]
    if r.pixel_aspect_x != r.pixel_aspect_y or abs(w*r.resolution_y/r.resolution_x-h) > 1:
        raise ValueError("Match output aspect to the reference first")
    if "fps" in result and abs(result["fps"]-r.fps/r.fps_base) > .001:
        raise ValueError("Match the staged scene frame rate to the reference")
    data = bpy.data.cameras.new("Plate fit")
    data.sensor_fit, data.sensor_width, data.lens = "HORIZONTAL", 36, result["lens_mm"]
    camera = bpy.data.objects.new("Plate fit", data)
    scene.collection.objects.link(camera)
    camera.rotation_mode = "QUATERNION"
    if "poses" not in result:
        camera.matrix_world = Matrix(result["matrix_world"])
        return camera
    previous = None
    for f, pose in enumerate(result["poses"], result["first"]):
        mat = Matrix(pose)
        q = mat.to_quaternion()
        if previous is not None and previous.dot(q) < 0:
            q.negate()
        camera.location = mat.translation
        camera.rotation_quaternion = q
        camera.keyframe_insert("location", frame=f)
        camera.keyframe_insert("rotation_quaternion", frame=f)
        previous = q
    scene.frame_set(scene.frame_current, subframe=scene.frame_subframe)
    return camera
