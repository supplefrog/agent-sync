# Motion, Sign Cards & Continuous Contact Physics

## Inspect a take before changing it

Name the beat, what the viewer should notice, and what must stay still. Watch the whole shot once at speed without overlays. If your reader can't play video, say so and inspect timed frames instead. With Python, NumPy, Pillow, FFmpeg and ffprobe:

```powershell
# Fast path: just an existing clip. First use decodes a small RGB proxy; later visits reuse it.
python "$BP" motion-proof --video shot.mp4 --first 40 --out review/take
# Need to separate camera drift, deformation and a contact? One Blender open, all frames.
python "$BP" motion-scan --blend stage.blend --range 40-111 --object Wall --vertex Cloth 42 --bone Rig Wrist --overlap Cloth Rail --video shot.mp4 --out review/trace.json
python "$BP" motion-proof --video shot.mp4 --first 40 --scan review/trace.json --blend stage.blend --out review/take --at 85 --crop 60,120,220,160 --stabilize 1
```

- Open **strip.png**. Five consecutive frames show the whole shot plus the optional 1:1 crop (x,y,width,height from top left at the selected frame). Check the intended beat, not just the automatic pick. Revisit with `--at` around the onset, extrema, contact and settle. Each call replaces the strip and **motion.json**. Keep a separate output directory per take. A full-shot activity dip followed by a spike suggests a duplicate/catch-up, **not** proof. Intentional holds, cuts, noise and local motion can fool it.
- **trace.json** stores per-frame world and pixel positions. Mesh mean, stable evaluated vertex index, pose bone tail, or other object origin; use exact names. Follow a meaningful point near the action, not just the centroid. Per step we project both world positions through the new camera. This isolates subject motion; the residual is camera drift at that depth. Spans are ranges of the integrated paths, in **scene** pixels, not additive. `--stabilize` uses the printed 1-based track index to translate the detail crop by that local drift only. It cannot undo rotation, parallax, lens distortion or post effects.
- **Use one matched shot**: 5–600 contiguous constant-rate frames, one mono perspective/ortho camera, no retiming, borders or reframing. Bind the actual preview with `--video` at scan time and state its first scene frame explicitly. Hash checks detect later changes, not a bad initial pairing. Verify the render manifest, build and external inputs yourself. Re-scan after any asset, simulation, scene or preview change. A scan alone also works without video, including in the read-only phase of `batch`.
- **Diagnostics, not clearance**: viewport evaluation, before compositing. Bake simulations first; targeted unbaked cloth/soft body is rejected. Check dependency bakes, modifier parity, vertex order and camera framing. Projections do not test occlusion; `hide_render` changes are not visibility verdicts. Triangle overlaps are candidate surface crossings, not distances or continuous penetration tests; containment and between-frame motion can escape them. Use project checks and inspect the actual render.

## Audition camera paths without rendering

When several lenses or camera moves compete, cache the relevant world points once with `motion-scan`. Include landmarks for context, moving extremities and negative-space boundaries. Use [CameraScout](../scripts/blender_camera_scout.py) in the design script with the skill's `scripts/` on Python's import path:

```python
import json, numpy as np
from pathlib import Path
from blender_camera_scout import CameraScout

scout = CameraScout(json.loads(Path("review/trace.json").read_bytes()))
for lens in (24, 35, 50):
    xy = scout.project(location=scout.locations + [0.1, 0, 0], lens_mm=lens)
    # First track, frames where the point leaves a 5% safe area (including depth clipping).
    uv = xy[:, 0] / (scout.size)
    safe = ((uv >= .05) & (uv <= .95)).all(axis=1)
    print(lens, np.array(scout.frames)[~safe].tolist())
```

Use absolute **world** `location` triples, `rotation_xyz` Blender XYZ Euler triples in radians and/or `lens_mm` for perspective. Each can be constant or one value per scene frame. Omit unchanged channels. Returns frame × track × (x,y), depth-clipped points as NaN. Film gate, shift and pixel aspect come from Blender. Reuse the same path function when setting camera keys. This is a geometric rehearsal **only**: points are held fixed to their recorded world trajectories. Camera-dependent rigs, billboards, culling, visibility, focus, image-space effects, collisions and blur require a new Blender check. Reopen and compare actual previews of the finalists.

## Transfer timing from measured motion

Check actual frame timestamps, not just the container rate. Track a specific point against a stable reference at comparable depth and inspect the track through blur and occlusion. Mark events such as impacts and extreme reaches. Don't infer 3D forces from a projected path. For a simple movement, try a keyed or periodic control first. Compare the timing of departures and settling, not only key poses.

[blender_beat_fit.py](../scripts/blender_beat_fit.py) fits independent incoming and outgoing Bézier handles to measured per-frame values at shared beat times. It does **not** track pixels. With the skill's scripts on the Python path:

```python
from blender_beat_fit import fit, set_curve
# rows: one per contiguous frame 10–30; columns: simultaneous scalar channels
recipe = fit(rows, beats=[10, 16, 24, 30], first=10)
print(recipe["fitted_rms"], recipe["ease_rms"], recipe["worst_frame"])
# Inside Blender only, using an empty channel on a staged action:
set_curve(fcurve, recipe, channel=0, scale=units_per_pixel)
```

- Keep both endpoints and at least two interior samples between beats. Specify `separation=gap` only for **ordered, common-axis** positions in the same units. This keeps control points apart; the nonnegative cubic weights preserve separation between keys if the channels share time, scale and offset. It isn't a collision test for shapes, different transforms or changing perspective.
- Handles can overshoot; inspect subframes and tangents at peaks. When a contact needs an abrupt speed change, free handles can preserve it where standard ease-in/ease-out stops. Compare against an actual control, withhold interior samples when validating and verify evaluated Blender coordinates. Refit if changing beat times. Only transfer authorized motion; record source, license and modifications.

## Secondary motion on bound hair

Start with an artist-approved rest groom. Keep a rigid-follow control; verify the driven first frame against the original, including specular breakup. For a restrained tabletop tress, use [blender_guide_modes.py](../scripts/blender_guide_modes.py) for reduced **planar** motion. Not a scalp, gravity, wind or collision solver.

1. At uniform substeps measure lateral acceleration in the moving attachment frame. Use `oscillator(acceleration, 2*np.pi*frequency_hz, damping, gain, dt)` on frame-by-guide arrays. Share a guide between nearby hairs; use different natural frequencies for different free lengths. Calibrate stiffness on reversals, not stills. Excessive damping or coarse steps lose the accent.
2. For one sample, map the guide angle to each original segment with a smooth spatial envelope. Set it to zero through roots and the entire binder. `turn_segments(local_xyz, radians_per_edge)` rotates XY vectors and accumulates from each root. Keep rigid motion separate. Bake controls, not an independent solve per fiber.
3. Reopen the take and check rest, both turns and release. Measure reversal delay, settling, root/cuff slip, individual segment lengths and clearance along **edges** between points, including subframes. Confirm a second camera. A visually plausible lag is not a guarantee of contact.

## Retarget a facial beat

Match the source rig's local axes, neutral pose, units and left/right signs. An eye control is not necessarily world-space gaze. Compare the head turn and eye darts at their actual frame offsets. Preserve intentional asymmetry and document authored accents separately from transferred channels.

Applying a fixed bind-pose blink over an independently posed squint can drive lids through one another. A widened eye can stay open. For paired boundaries, [blender_aperture.py](../scripts/blender_aperture.py) computes `aperture(rest, offset, seal)` as the clamped **posed** gap times the unsealed fraction (normalized units). Distribute that opening over the actual upper/lower profiles. Check `seam_errors(signed_gaps, sealed, tolerance)` on evaluated corresponding edge samples in a common space. A negative gap indicates crossing, a positive gap during commanded closure indicates a leak. Check the lip press and jaw together as well. This does not solve corner correspondence, eyeball clearance or full skin contact.

## Preserve a planted foot after retargeting

Use [blender_plant.py](../scripts/blender_plant.py) on **sampled XYZ tracks**, one meaningful contact at a time. Start from the stable part of the source heel, toe or paw pad, not the hip or an ankle that rolls. Express source and target in the same Z-up support space (subtract platform motion, or invert the platform transform for rotating supports). Confirm scale, sample alignment and clip trim.

```python
from blender_plant import candidates, pin
# Example only: metres, 60 Hz, flat floor. Intervals are [start, stop) row indices.
spans = candidates(source_toe, 60., max_z=.035, max_speed=.22, min_frames=8)
# Inspect and edit these candidates BEFORE correcting the retargeted take.
delta = pin(target_toe, spans, blend=5, contact_z=.020)
```

Apply the delta as a translation of the target's IK goal in that support space. Leave orientation unchanged. Use the marker's correct height above the surface, or omit `contact_z` to hold its median height. The tool does not retarget bones, solve IK, fix swing clearance or determine reach. If the rig cannot reach, reposition the pelvis or revise steps instead of stretching the leg. Never clamp a deliberate pivot or both heel and toe through a roll.

Re-evaluate the actual support point relative to the surface at keys **and subframes**. Check slip, ground clearance, knee pops, ramp edges and two-foot transitions; compare timing against the raw take. For rigid shoes, interpolating the ankle while rotating the foot can sink the toe between perfect keys. Key the load point instead, or use a contact constraint with the appropriate pivot.

## 1. Camera Coordinate Sign Card (Zero Sign Inversions)
Never guess whether `+X` is screen-left or screen-right, or whether `+rx` pitches a tip up or down.
- Run `blender_preview.py scene-index --blend <staging.blend> --frame F` once and copy the 4-line sign card (`screen_right`, `screen_up`, `look_forward`, plus rig pitch/yaw sign) to the top of `SCENE_ARCHITECTURE.md`.
- Before rendering any directional motion edit, run `blender_preview.py track --blend <staging.blend> --object "<glob>" --range A-B` (~2 s) and assert `net_screen_dir` and `u_range`/`v_range` match the requested screen direction.

## 2. Fulcrum-Pivot Cancellation Trap
When an elongated object pivots around an internal fulcrum (e.g., a joint or lever clamped near its tip) while also translating away:
- Adding a large rotation (`yaw`/`pitch` >= 15 deg) around the tip swings the body in the **opposite** direction of translation, pinning the centroid in place near screen center until `hide_render` pops it out of existence.
- Fix: translate the rig cleanly along the screen-exit vector (`+screen_right`, `-screen_up`) with minimal follow-through rotation (<= 5–8 deg), and keep `hide_render = False` until `track` confirms `vis_ray == 0/N` (fully occluded behind the framing edge or outside `u/v in [0,1]`).

## 3. Continuous Contact Physics (Zero Force Fields, Teleports, or Grid Snaps)
- **Strict surface contact:** Trigger displacement ONLY on true mesh-to-mesh surface gap (`dist <= contact_eps`). Name variables explicitly with units (`_r` radius vs `_d` diameter; touching distance of two spheres is `0.5 * (d1 + d2)`, never `1.2 * (d1 + d2)`).
- **Continuous sub-grid surface coordinates:** Never quantize sliding objects to integer surface grid cells (`int(round(u))` / `int(round(v))`) — interpolate bilinearly on float `(u_f, v_f)` and integrate damped sliding velocity (`v = v * damping + impulse`) with natural glancing tangential roll-aside so contact reads as smooth sliding/parting rather than abrupt stop-start ramming.
- **Zero-teleport stick/drop:** When attaching a soft piece onto a moving body, require a camera-facing contact normal (`dot(nrm, look_forward) < 0`) so it stays visibly on the front side instead of vanishing behind the body, and project its current world vertices into the attachment frame (`0.00 m` attach jump). Transfer back to a surface only when actually within contact brush range.
- **Pre-flight motion gate:** Use `track` for trajectories and a short `ab-clip --engine eevee` for timing. `--dist-to` samples vertex pairs (source origin for non-meshes). Even touching faces can report a positive distance. Verify contact and penetration on evaluated surfaces throughout the interaction before spending minutes on Cycles.
