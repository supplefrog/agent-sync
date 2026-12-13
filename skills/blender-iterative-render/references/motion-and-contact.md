# Motion, Sign Cards & Continuous Contact Physics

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
