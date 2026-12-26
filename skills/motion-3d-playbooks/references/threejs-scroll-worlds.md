# Three.js and WebGL2 scroll worlds

## Build the hero objects separately

List the hero objects and lock their real-world relative proportions in a shared unit system before modeling.
Record each object's dimensions, origin, contact points, and assembled orientation so parts line up on import.
Author and test each object in isolation. Use parallel subagents where helpful for clearly independent objects and give each the same dimensions and lighting constraints.
Assemble the objects in a standalone scene to check contact, clearance, and scale.

## Pass the six-angle GPU review before building the page

Create `review.html` before starting the page HTML or CSS.
For each hero object, capture real GPU-rendered Chrome screenshots from the **front, back, left, right, top, and hero angle**.
Use consistent framing, exposure, and materials across the captures. Check the assembled scene from the same views where parts meet or obscure each other.
Put the actual screenshots, reference images, and a live orbit preview together in `review.html`.
Inspect the silhouettes, seams, normals, and contact points at full size. Fix defects and recapture the affected views before wiring the page.

## Choose the scene backend

- Keep hero props as PBR meshes. For distant, hazy skylines, mix in compressed `.spz` Gaussian splats with `@sparkjsdev/spark >=2.4.0`. Set `spark.renderOrder = 10`, verify depth occlusion in both directions and hide Spark during planar reflection passes (restore visibility afterward). Check parallax at both scroll extremes.
- On native WebGPU use `WebGPURenderer` with TSL SSR, GTAO, sky-masked bloom and GPU particles. In headless CDP call `Emulation.setDeviceMetricsOverride` before `Page.navigate` to avoid racing swapchain resize during init.
- For broad WebGL2 support preserve close detail with tiling 2K UV0 PBR, 8x anisotropy, baked UV2 Cycles GI lightmaps and half-res planar HDR reflections. Small unique Smart-UV color bakes smear detail across large structures.

## Light and assemble the scene

Use a coherent world HDRI and align the primary key light to its brightest lobe, from the side and slightly behind the subject.
Use soft shadows and either `THREE.NeutralToneMapping` or `THREE.ACESFilmicToneMapping`. Check exposure on both the hero finish and the darkest material.
Derive liquid and liner geometry from the container's inner wall profile with slight inward clearance so curves agree without drawing coincident z-fighting faces.
Give glass a dark rim with the lighting or surrounding surfaces so its silhouette separates from the backdrop.
Ask **"What looks computer-made?"** in a dedicated realism pass. Inspect repetitive roughness, uniform bevels, floating contact shadows, implausible reflections, and seams that disappear from only one view.

## Treat scroll as a video edit playhead

Storyboard three to five full-screen beats and write one unified scroll progress table.
For each range, record the camera, object transforms, backdrop, visible copy and label anchors, and easing.
Derive the scene from the current scroll progress so reversal follows the same poses and smooth interpolation.
Give reading poses hard pauses of at least half a viewport height of scroll (`>= 0.5` screen). Hold the camera and object motion across those ranges and preserve their minimum distance after resize.

Update 3D-to-2D connectors every render frame while the stage is active.

- Project each world-space anchor with the current camera into the stage's CSS pixel coordinates.
- Hide a label and its connector when its anchor falls outside the camera's near/far clip planes or outside the stage bounds, or when its label would collide. Resolve collisions in a consistent priority order.

Transition the backdrops cleanly and match the last stage view to the first regular document-flow section. Check the handoff in both scroll directions.

## Verify the world at rest and in motion

Use [frontend-ui-engineering physical craft](../../frontend-ui-engineering/references/physical-craft.md) as the rendering and compositing baseline.
For projected directional or spot shadow maps, enforce the `[0, 1]^3` frustum guard after perspective divide and conversion to texture coordinates (point-light cube maps use a light-to-fragment direction and separate depth test). Also verify worst-case plate overscan with edge dissolve, radial or horizon fade, and a `20 fps` multi-angle sweep for seams, clipping, and unstable shadows.
On weak GPUs, use deterministic offline sub-frame accumulation for film renders or pre-rendered fallbacks. Advance scene time explicitly, pair stochastic jitter with a fixed deterministic seed, sample a fixed set of times within each output frame, and accumulate in linear light before tone mapping.
Check the interactive stage on the target GPU and verify that the reduced-motion state preserves reading order and the handoff into the rest of the page.
