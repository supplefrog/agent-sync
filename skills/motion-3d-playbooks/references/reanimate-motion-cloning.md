# Reanimate motion reconstruction

## Measure a recording

Use fixed-FPS recordings for timing. Isolated screenshots hide overshoot, settling, and the choreography between moving elements.
Record each reference with consistent viewport, scale, and timebase. Keep the original recording for frame-exact review.
Extract a 10 fps overview, then inspect transitions and cuts at the source frame cadence.

```sh
ffmpeg -i reference.mp4 -vf fps=10 overview-%05d.png
ffmpeg -ss START -to END -i reference.mp4 -fps_mode passthrough detail-%05d.png
```

Choose `START` and `END` from the source frame timestamps. Decode the window and verify its first and last frames against the original.
When a cut falls between rounded timestamps, use frame-index trimming to pin the included frames. Use the overview to find events and the detailed windows to measure them.

## Write the motion breakdown in `MOTION.md`

Give each beat or element a row with the start and end frames, timestamp, duration, stagger offset, easing or spring parameters, and trajectory.
Describe how position, scale, rotation, opacity, and camera movement change over the beat where applicable.
Mark the peaks, overshoot, settling frames, and relationships between overlapping movements. Record measured values and label any fitted easing or physics parameters.
Use the same timeline for CSS, WAAPI, Canvas, and WebGL so implementation layers agree on the same start, overlap, and end frames.

## Rebuild and compare

Rebuild the timing and physics in a test scene. Record it at the same FPS and align candidate and reference on the same event.
Compare frame numbers for starts, peaks, overshoot, arrivals, and settles. Adjust the easing, spring response, path, and stagger until the measured frames align.
For scroll-driven work, replay the same progress trace in both directions and check mid-beat reversals.

Map bespoke, style-matched assets onto equivalent story beats after the timing pass.
Synthesize timing and choreography from multiple references into an original sequence. Avoid one-to-one copying and keep third-party reference clip names out of shipped files.
Capture the final sequence again to catch timing changes introduced by the production assets.

## Choose the playback stack

- **Interactive scroll** Prefer GSAP ScrollTrigger for bidirectional scrubbing tied to scroll position.
- **Product films** Prefer HyperFrames or deterministic frame-driven headless Chrome with FFmpeg capture. Set the scene clock from the frame index and encode at the delivery FPS.
