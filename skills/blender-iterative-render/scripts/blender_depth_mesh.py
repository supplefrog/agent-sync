"""Turn rectified horizontal stereo photographs into an open Blender surface for viewpoint checks."""
from __future__ import annotations

import numpy as np


def disparity(left, right, count, *, normalize=False, tolerance=1.0):
    """8-bit single-channel plates. Return one-way and cross-checked disparities; NaN = unknown."""
    import cv2 as cv

    if (left.shape != right.shape or left.ndim != 2 or left.dtype != np.uint8 or right.dtype != np.uint8
            or not isinstance(count, int) or count % 16 or not 16 <= count < left.shape[1]-8
            or not np.isfinite(tolerance) or tolerance <= 0):
        raise ValueError("Use matching grayscale plates, a positive multiple of 16 below image width and positive tolerance")

    def prep(im):
        if not normalize:
            return im
        a = im.astype(np.float32)
        mean = cv.blur(a, (17, 17))
        var = cv.blur(a*a, (17, 17)) - mean*mean
        return np.clip(128 + 42*(a-mean)/np.sqrt(np.maximum(64, var)), 0, 255).astype(np.uint8)

    def match(a, b):
        matcher = cv.StereoSGBM_create(minDisparity=0, numDisparities=count, blockSize=5,
                                        P1=8*25, P2=32*25, preFilterCap=31, uniquenessRatio=8,
                                        speckleWindowSize=64, speckleRange=2, disp12MaxDiff=1,
                                        mode=cv.STEREO_SGBM_MODE_SGBM_3WAY)
        return matcher.compute(a, b).astype(np.float32)/16.

    a, b = prep(left), prep(right)
    raw = match(a, b)
    reverse = match(b[:, ::-1], a[:, ::-1])[:, ::-1]
    # Sample in the right frame, not at the source pixel.
    u = np.rint(np.arange(a.shape[1])-raw).astype(int)
    back = np.take_along_axis(reverse, np.clip(u, 0, a.shape[1]-1), axis=1)
    valid = (u >= 0) & (u < a.shape[1]) & (back >= 0) & (np.abs(raw-back) <= tolerance)
    raw[raw < 0] = np.nan
    return raw, np.where(valid, raw, np.nan)


def surface(disparity_px, *, fx, baseline, principal, offset=0., step=2, max_jump=.05):
    """Depth denominator = disparity + right_cx - left_cx. Don't span unknown or abrupt depth."""
    if (disparity_px.ndim != 2 or not isinstance(step, int) or not 1 <= step <= 16 or len(principal) != 2
            or not np.isfinite([fx, baseline, *principal, offset, max_jump]).all()
            or min(fx, baseline, max_jump) <= 0):
        raise ValueError("Check dimensions, sampling, positive focal length in px, spacing and depth jump")
    h, w = disparity_px.shape
    d = disparity_px[::step, ::step].astype(float) + offset
    usable = np.isfinite(d) & (d > 0)
    z = np.full(d.shape, np.nan)
    z[usable] = fx*baseline/d[usable]
    ids = np.arange(d.size, dtype=np.int32).reshape(d.shape)
    a, b = ids[:-1, :-1].ravel(), ids[:-1, 1:].ravel()
    c, e = ids[1:, :-1].ravel(), ids[1:, 1:].ravel()
    triangles = np.vstack((np.column_stack((a, c, b)), np.column_stack((b, c, e))))
    depths = z.ravel()[triangles]
    ok = np.ptp(depths, axis=1) <= max_jump*depths.min(axis=1)
    if step > 1 and len(a):
        # A coarse grid must not reconnect holes or hard transitions it skipped.
        block = np.lib.stride_tricks.sliding_window_view(
            disparity_px, (step+1, step+1))[::step, ::step]
        low = block.min(axis=(2, 3)).ravel() + offset
        high = block.max(axis=(2, 3)).ravel() + offset
        ok &= np.tile((low > 0) & (high <= low*(1+max_jump)), 2)
    if not ok.any():
        raise ValueError("No supported triangles")
    used, indices = np.unique(triangles[ok].ravel(), return_inverse=True)
    v, u = np.unravel_index(used, z.shape)
    distance = z.ravel()[used]
    px, py = u*step+.5, v*step+.5
    xyz = np.column_stack(((px-principal[0])*distance/fx, (principal[1]-py)*distance/fx, -distance))
    uv = np.column_stack((px/w, 1-py/h))
    return xyz.astype("f"), uv.astype("f"), indices.reshape(-1, 3).astype("i")


def make_mesh(bpy, xyz, uv, faces, *, plate=None):
    """Add one new open surface. Optional packed, unlit RGB plate, not a relightable texture."""
    mesh = bpy.data.meshes.new("Stereo • visible surface")
    mesh.from_pydata(xyz.tolist(), [], faces.tolist())
    mesh.update()
    layer = mesh.uv_layers.new(name="Left plate")
    layer.data.foreach_set("uv", uv[faces.ravel()].astype("f").ravel())
    obj = bpy.data.objects.new(mesh.name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    if plate is not None:
        im = bpy.data.images.load(str(plate), check_existing=False)
        im.pack()
        mat = bpy.data.materials.new("Left plate • baked illumination")
        mat.use_nodes = True
        nodes = mat.node_tree.nodes
        texture = nodes.new("ShaderNodeTexImage")
        texture.image = im
        emit = nodes.new("ShaderNodeEmission")
        mat.node_tree.links.new(texture.outputs["Color"], emit.inputs["Color"])
        mat.node_tree.links.new(emit.outputs[0], nodes.get("Material Output").inputs["Surface"])
        mesh.materials.append(mat)
    return obj
