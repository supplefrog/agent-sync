"""Exercise the inspection loop with planted faults between nominal review frames."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

import numpy as np
from PIL import Image

import blender_blind_pair as pair
from blender_camera_scout import CameraScout
import blender_motion_proof as proof
import blender_preview as bp


def _encode(video, rgb):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                    "-s", f"{rgb.shape[2]}x{rgb.shape[1]}", "-r", "24", "-i", "-", "-c:v", "libx264", "-crf", "17",
                    "-pix_fmt", "yuv420p", str(video)], input=rgb.tobytes(), check=True)


def _reject(fn, fragment):
    try:
        fn()
    except ValueError as exc:
        assert fragment in str(exc), exc
    else:
        raise AssertionError(f"Expected rejection: {fragment}")


def test_preview():
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        video = folder / "preview.mp4"
        noise = np.random.default_rng(7).integers(0, 4, size=(24, 72, 128, 3), dtype=np.uint8)
        for i, frame in enumerate(noise):
            frame[16:60, 2*i:2*i+42] += 218
        _encode(video, noise)
        args = bp.build_parser().parse_args(["motion-proof", "--video", str(video), "--out", tmp, "--first", "40"])
        call = lambda: proof.run(args, bp._sha256_path)
        clean = call()
        with Image.open(folder / "strip.jpg") as im:
            assert im.format == "JPEG" and im.size == (128 * 5 + 8, 72 + 24)
        assert not clean["cache_hit"] and not clean["activity"]["quiet_steps"]
        with patch.object(proof, "preview", side_effect=AssertionError("Re-decoded hot clip")):
            args.at = 62
            hot = call()
            assert hot["cache_hit"] and hot["strip_frames"] == [59,60,61,62,63]
        noise[9] = noise[8]
        _encode(video, noise)
        args.at, args.crop = None, "10,12,37,29"
        held = call()
        assert not held["cache_hit"] and held["activity"]["quiet_steps"] == [49], held
        assert held["at"] == 49 and held["activity"]["largest_relative_step"] == 50
        with Image.open(folder / "strip.png") as im:
            assert im.size == (128 * 5 + 8, 72 + 29 + 48)
        args.crop = "3,0,128,40"
        _reject(call, "Crop")
        args.crop = None
        args.blend = folder / "test.blend"
        args.blend.write_bytes(b"test")
        args.scan = folder / "trace.json"
        trace = dict(mode="motion-scan", first=40, last=63, fps=24, size=[256,144], tracks=[],
                     overlaps=[], warnings=[], blend_sha256=bp._sha256_path(args.blend),
                     video_sha256=held["video_sha256"])
        args.scan.write_text(json.dumps(trace))
        assert call()["at"] == 49
        rows = [dict(frame=40+i, px=[2*i, 10], subject_dpx=[0, 0] if i else None, hide_render=False)
                for i in range(24)]
        track = dict(rows=rows, object="Static")
        args.scan.write_text(json.dumps({**trace, "tracks": [track]}))
        args.stabilize, args.crop = 1, "4,4,20,16"
        stable = call()
        assert stable["camera_offsets_px"] == [[d, 0] for d in (-2, -1, 0, 1, 2)]
        assert stable["tracks"][0]["camera_span_px"] == [46., 0.]
        args.crop = "0,4,20,16"
        _reject(call, "leaves frame")
        rows[0]["px"] = None  # first point clipped, reprojected in view on next frame
        args.stabilize, args.crop = None, None
        args.scan.write_text(json.dumps({**trace, "tracks": [track]}))
        assert call()["tracks"][0]["projection_gap"]
        for field, replacement, match in [("first", 39, "same frames"), ("fps", 25, "same rate"),
                                          ("size", [128,128], "aspect"), ("video_sha256", "wrong", "exact preview"),
                                          ("blend_sha256", "wrong", "scene revision")]:
            args.scan.write_text(json.dumps({**trace, field: replacement}))
            _reject(call, match)
        with np.load(folder/"preview.npz", allow_pickle=False) as z:
            packed = dict(z)
        packed["rgb"][0, 0, 0, 0] ^= 1
        np.savez(folder/"preview.npz", **packed)
        _reject(call, "damaged")
        print("[PASS] motion-proof: hold, catch-up, hot reuse, re-encode, crop, provenance, cache integrity")


def test_blind_pair():
    from PIL.PngImagePlugin import PngInfo
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        a, b = root/"source.png", root/"edit.png"
        meta = PngInfo()
        meta.add_text("File", "not for reviewers")
        Image.new("RGBA", (64, 32), "white").save(a, pnginfo=meta)
        Image.new("RGB", (64, 32), "black").save(b, pnginfo=meta)
        args = bp.build_parser().parse_args(["blind-pair", str(a), str(b), "--out", str(root/"pair")])
        call = lambda: pair.run(args, bp._sha256_path)
        assert call()["size"] == (64, 32)
        key = json.loads((root/"pair/key.json").read_text())
        assert key["order"]["one"]["A"] == key["order"]["two"]["B"]
        with Image.open(root/"pair/one/A.png") as left, Image.open(root/"pair/two/B.png") as right:
            assert not left.info and left.tobytes() == right.tobytes()
        _reject(call, "new directory")

        a, b = root/"a.mp4", root/"b.mp4"
        args.inputs, args.out = [a,b], root/"video"
        rgb = np.zeros((13, 192, 384, 3), dtype=np.uint8)
        _encode(a, rgb)
        _encode(b, 255-rgb[:12])
        _reject(call, "frame count")
        _encode(b, 255-rgb)
        call()
        key = json.loads((root/"video/key.json").read_text())
        for order in ("one", "two"):
            folder = root/"video"/order
            assert sorted(p.name for p in folder.iterdir()) == ["frames-001.jpg", "frames-013.jpg", "pair.mp4"]
            view, size, fps = proof.preview(folder/"pair.mp4")
            assert size == [768, 192] and fps == 24 and len(view) == len(rgb)
            with Image.open(folder / "frames-001.jpg") as sheet:
                assert sheet.size == (2 * (2 * 384 + 16), 6 * (192 + 26))
            dark_left = key["order"][order]["A"]["source"] == str(a)
            assert bool(view[0, 30, 25].mean() < 10) == dark_left
            assert bool(view[0, 30, 210].mean() < 10) != dark_left
        print("[PASS] blind-pair: stripped stills, order keys, timing, all frames, no overwrite")


# Evaluated object, pose, camera travel and surface overlap with Blender's actual dependency graph.
_FIXTURE = """
import bpy, sys
from pathlib import Path
from math import radians
folder = Path(sys.argv[-1])
scene = bpy.context.scene
scene.render.resolution_x, scene.render.resolution_y = 640, 360
scene.frame_start, scene.frame_end = 1, 12
cam = scene.camera
cam.location = (0,-10,0)
cam.rotation_euler = (radians(90),0,0)
box = scene.objects["Cube"]
box.location = (0,0,0)
bpy.ops.mesh.primitive_plane_add(size=10)
plane = bpy.context.object
plane.name = "Floor"
bpy.ops.object.armature_add(location=(0,0,1))
rig = bpy.context.object
rig.name = "Rig"
for f in range(1,13):
    cam.location.x = .04*f
    cam.keyframe_insert("location", frame=f)
    box.location.z = .95 if f in (6,7) else 1.1
    box.keyframe_insert("location", frame=f)
    box.hide_render = f == 11
    box.keyframe_insert("hide_render", frame=f)
    rig.location.x = .3 if f == 3 else 0.
    rig.keyframe_insert("location", frame=f)
scene.frame_set(4)
cam.data.shift_x, cam.data.shift_y = .03, -.02
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(filepath=str(folder/"fixture.blend"))
# Independent check of a proposed path, including lens breathing and off-axis film gate.
from bpy_extras.object_utils import world_to_camera_view
import json
reference = []
for f in range(1,13):
    scene.frame_set(f)
    cam.location = (.1*f,-9,.5)
    cam.rotation_euler = (radians(86), radians(-3), radians(f))
    cam.data.lens = 25 + f
    bpy.context.view_layer.update()
    p = world_to_camera_view(scene, cam, box.matrix_world.translation)
    reference.append([p.x*640, (1-p.y)*360])
(folder/"camera.json").write_text(json.dumps(reference))
"""


def test_scene():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        binary = bp.find_blender_executable()
        fixture = root / "make.py"
        fixture.write_text(_FIXTURE, encoding="utf-8")
        subprocess.run([binary, "--factory-startup", "-b", "--python-exit-code", "7", "-P",
                        str(fixture), "--", tmp], check=True, stdout=subprocess.PIPE)
        source = root / "fixture.blend"
        digest = bp._sha256_path(source)
        target = root / "trace.json"
        cmd = [sys.executable, "-B", bp.__file__, "motion-scan", "--blend", str(source), "--blender", binary,
               "--out", str(target), "--object", "Cube", "--object", "Floor", "--bone", "Rig", "Bone",
               "--vertex", "Cube", "0", "--overlap", "Cube", "Floor", "--range", "1-12"]
        subprocess.run(cmd, check=True)
        data = json.loads(target.read_text(encoding="utf-8"))
        assert data["blend_sha256"] == digest == bp._sha256_path(source)
        assert data["overlaps"][0]["frames"] == [6, 7], data["overlaps"]
        box, floor, rig, vertex = proof.summarize(data)
        assert box["hide_changes"] == [11,12] and vertex["vertex"] == 0
        assert rig["strongest_turn"] == 3 and rig["bone"] == "Bone"
        assert floor["subject_span_px"] == [0.,0.] and floor["strongest_turn"] is None
        row = data["tracks"][1]["rows"]
        assert row[0]["px"][0] - row[-1]["px"][0] > 20, row
        print("[PASS] motion-scan: moving camera, bone snap f3, surface crossing f6-7, hide f11, unchanged source")
        scout = CameraScout(data)
        observed = np.array([[r["px"] for r in t["rows"]] for t in data["tracks"]])
        np.testing.assert_allclose(scout.project(), observed.transpose(1, 0, 2), atol=.001)
        prediction = scout.project(location=[[.1*f, -9, .5] for f in scout.frames],
                                   rotation_xyz=np.radians([[86, -3, f] for f in scout.frames]),
                                   lens_mm=[25+f for f in scout.frames])
        target_px = json.loads((root/"camera.json").read_text())
        np.testing.assert_allclose(prediction[:, 0], target_px, atol=.001)
        assert np.isnan(scout.project(location=(0, 9, 0))).all()
        _reject(lambda: scout.project(lens_mm=0), "millimeters")
        _reject(lambda: CameraScout({**data, "cameras": data["cameras"][:-1]}), "complete")
        print("[PASS] camera scout: 3-axis proposals, varying lens, shift, behind lens, incomplete trace")


if __name__ == "__main__":
    test_preview()
    test_blind_pair()
    test_scene()
