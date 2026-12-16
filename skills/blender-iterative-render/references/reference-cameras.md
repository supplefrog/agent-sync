# Recover a camera, not an imaginary scene

Use the cheapest path that answers the visual question:

- **No matching set yet**: start from measured dimensions, a rough blockout or a licensed model of the subject. For architectural perspectives with known parallel edges and a scale anchor, [fSpy](https://fspy.io/basics) is a useful alternative. Check verticals, silhouette and depth against another view. Don't infer real dimensions from a generated plate.
- **Two calibrated views, no set**: try the sparse two-view layout below before building. You need translation and shared texture.
- **Blockout or scan with identifiable landmarks**: pair known world points with the same points in the plate. Use `plate-fit --marks`. Spread points throughout the frame and over different depths, not all on one face.
- **Same textured set in both views**: use `plate-index` on an existing full-frame render. This lifts SIFT features onto evaluated surfaces via Blender ray casts. Reuse the index for stills or one continuous, fixed-lens clip. Do not assume that unrelated artwork, a similar room or an approximate concept plate shares these features.

### Host setup

Use host Python with NumPy, Pillow and optional [OpenCV](https://docs.opencv.org/4.x/d5/d1f/calib3d_solvePnP.html); never install it inside Blender. Example with a disposable venv outside the repo:

```powershell
python -m venv "$env:LOCALAPPDATA/agent-sync/venvs/shot-lab"
$py = "$env:LOCALAPPDATA/agent-sync/venvs/shot-lab/Scripts/python.exe"
& $py -m pip install --only-binary=:all: numpy pillow opencv-python-headless
```

```powershell
# $BP = absolute path to scripts/blender_preview.py
& $py "$BP" plate-index --blend stage.blend --frame 68 --master master.png --exclude Cloth --out set.npz
& $py "$BP" plate-fit --index set.npz --reference still.png --out review/still
# Instead of the index: JSON array of 16+ distinct rows [worldX,worldY,worldZ,pixelX,pixelY].
& $py "$BP" plate-fit --marks anchors.json --reference photo.png --out review/marked
# Optional: FFmpeg/ffprobe on PATH, 5–600 constant-rate frames. Keep the raw path.
& $py "$BP" plate-track --index set.npz --video take.mp4 --first 40 --smooth 7 --out review/poses.json
```

**Inputs:** undistorted perspective, square pixels, principal point at image center for target, no orientation tags, coordinates from top left (first pixel center 0.5,0.5). Use the same aspect, frame and exact scene revision for the master. Prefer opaque static surfaces and a clean unwarped render; exclude moving objects by exact name. Avoid composited backgrounds, reflections, lens effects and depth boundaries. Check viewport/render modifier parity. The index records hashes but does not check external dependencies or monitor edits: rebuild it whenever those inputs change. Treat stored feature data as private.

**Check** `check.png`: circles are reserved observations, lines point to projections, green within tolerance, orange misses. A deterministic fifth (at least four) is reserved from fitting. Consensus and withheld-point checks reject weak solutions; correlated or repeated features can still agree on the wrong pose. Check a fresh render, a foreground edge, an independent landmark and silhouette. The fitter uses RANSAC and pinhole refinement; lens output is the equivalent on a **36 mm horizontal** gate, not EXIF truth. Supply `--lens-mm` if known; otherwise search 12–120 mm. No zooms, cuts or guesswork across missing frames. A failed fit means improve landmarks, split the shot, or use a different reference.

### Sparse layout without a model

```powershell
& $py "$(Split-Path $BP)/blender_stereo_layout.py" a.png b.png --lenses 28 35 --baseline 1.2 --out review/layout
```

Use **known** focal lengths on a 36 mm horizontal gate, square pixels and undistorted views of the same static scene. Centered principal points are the default. For shifted cameras or rectified/cropped photos, specify calibrated `--principal cx1 cy1 cx2 cy2` in each plate's pixel coordinates. Convert calibrated horizontal focal length in pixels with `36 * fx / width`. Do not reuse pre-crop intrinsics unchanged. Use physical camera-center distance as baseline in scene units; omit it for arbitrary unit scale. Camera one is at the Blender origin, looking down −Z. No prior world registration. Sideways motion with foreground and background is better than zooming, panning or moving straight ahead.

Optionally compare `--refine` in a second folder. It robustly fits relative rotation and translation direction on consensus matches. Refining a fit can **worsen** actual depth even when residuals fall. Use an independent dimension to choose between the two, never the inlier count alone.

Inspect both numbered overlays (possibly enlarged) for swapped features, movement and edge matches. In Blender with the scripts directory on the import path, run `from blender_stereo_layout import make_layout` then `make_layout(bpy, json.loads(Path(layout_json).read_bytes()))`. This adds two cameras and loose vertices in a new collection. In Edit Mode, vertex indices map to the overlays. Match each camera’s stored plate size when reviewing. Confirm the scale and depth against a dimension or third view **not** used to solve. A small reprojection error can coexist with wrong depth. The solver filters near-planar matches, narrow coverage and rays under 3° apart; this cannot guarantee correct correspondence. Treat it as blocking only, not surfaces, contact geometry or an automated scan.

### Dense blocking when the stereo pair is rectified

Use [blender_depth_mesh.py](../scripts/blender_depth_mesh.py) only when the images have already been undistorted and rectified, with equal size, common focal length, matching rows and nonnegative disparities. This is **not** the automatic next step after a sparse unrectified fit. Calibrate or rectify first. The OpenCV host computes geometry; Blender reads plain arrays:

```python
from blender_depth_mesh import disparity, surface
# a,b: left/right 8-bit grayscale arrays. Count must cover the search, in multiples of 16.
raw, checked = disparity(a, b, 128)
xyz, uv, faces = surface(checked, fx=fx_pixels, baseline=spacing, principal=(cx_left, cy),
                         offset=cx_right-cx_left, step=2)
np.savez("surface.npz", xyz=xyz, uv=uv, faces=faces)
# In a fresh Blender worker with the skill's scripts on the import path:
from blender_depth_mesh import make_mesh
with np.load("surface.npz") as model:
    obj = make_mesh(bpy, **model, plate=rectified_left_path)
```

The left camera is at the origin looking down −Z. Baseline controls scale. Recompute intrinsics after resizing. The optional packed texture uses baked light, not a relightable material. Unknowns remain open; never fill a missing foreground/background boundary by stretching polygons or UVs. Check against a **third** view. Measure both error on mutually covered pixels and coverage. Opposite-direction consistency drops false matches but also coverage. Try `normalize=True` for lighting changes only with a control. Other baselines can cover disocclusions: register each surface to the same world first. Overlapping sheets can still flicker, so check motion and rebuild hero geometry.

### Make editable keys in a staged Blender process

```python
import bpy, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(BP).parent))
from blender_plate_track import make_camera
fit = json.loads(Path(path_to_camera_or_poses_json).read_bytes())
candidate = make_camera(bpy, fit)  # separate object, never switches the active camera or saves
```

Check master SHA and caches before importing. For video, match FPS and frame numbers. Compare raw and optional local quadratic smoothing (`--smooth` odd window in frames, default 1 = off). The reported errors concern **raw** poses. Smoothing reduces jitter, not systematic offset, and can erase a quick accent. Compare contact and timing against the original clip, including between keys and shutter handles; transfer only the approved movement. Focus, aperture, blur, lens effects and lighting remain separate creative decisions.
