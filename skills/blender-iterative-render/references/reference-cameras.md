# Recover a camera, not an imaginary scene

Use the cheapest path that answers the visual question:

- **No matching set yet**: start from measured dimensions, a rough blockout or a licensed model of the subject. For architectural perspectives with known parallel edges and a scale anchor, [fSpy](https://fspy.io/basics) is a useful alternative. Check verticals, silhouette and depth against another view. Don't infer real dimensions from a generated plate.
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
