---
name: blender-iterative-render
description: >-
  Blender scene craft, CC0/scanned asset kitbashing, 1:1 radiometric visual
  inspection, blind council hillclimbing, diagnostics, and production gates.
  Load when building, lookdev'ing, animating, troubleshooting, auditing, or
  rendering photoreal Blender (.blend) scenes or when production gates apply.
---

# Blender Scene Craft, Diagnostics & Production Gates

Use the project's Blender version. Pick only the tools that answer your current question—these are independent CLI utilities, not a rigid sequence:

```text
BP="<skill-dir>/scripts/blender_preview.py"
python "$BP" <command> --help
```

## 1. Photoreal Scene Craft & Lookdev

Set the intended first read or action, camera, and approved invariants. Let the artist choose the method. Test big choices cheaply before detailing; spend effort where the delivery view exposes it. For a stalled result or competing takes, see [shot direction and blind comparison](references/shot-direction.md).

1. **Anchor on closest real references (or a 2D concept plate) first:**
   - For real-world or specific art-direction targets, inspect authentic visual references before modeling to lock layout, silhouette, lighting hierarchy, shadow color temperature, saturation ceiling, and real-world density—never rely on verbal stereotypes. Choose references by the physical decision each settles, not by count: cover unseen angles, reflections, joinery close-ups, and gravity/load-bearing contact states that delivery cameras can reveal (such as back, crown, profile, and plan views), noting what to apply and what site-specific traits to reject; stop when another image would not change a consequential decision.
   - For original hero concepts with no real photo reference, generating one concept plate at the delivery aspect ratio when it helps resolve composition or lighting anchors framing, optical DOF, and radiometry cleanly; build full 3D geometry rather than projecting the plate as a 2D card.
2. **Asset-first kitbashing + full-channel PBR (don't hand-code polygonal foliage, hero scans, or diffuse-only shaders):**
   ```powershell
   python "$BP" assets search --source polyhaven --type model|hdri|texture --query "<terms>" --limit 8
   python "$BP" assets fetch  --source polyhaven --id <id> --format auto|pbr --res 1k --out assets
   python "$BP" assets search --source ambientcg --query "<terms>" --limit 8
   python "$BP" assets fetch  --source ambientcg --id <id> --res 1K --out assets
   ```
   - Search the [local asset shelf and artist sources](references/asset-shelf.md) for grooms, drapes, simulation zones, rigs, actions, lighting and camera moves, not just finished meshes. Test the smallest useful part against a simple custom alternative when adaptation cost is unclear.
   - Start with the project’s best existing assets, then check artist-authored examples (including Blender’s [demo files](https://www.blender.org/download/demo-files/)) and libraries. Inspect the actual source and license, record credits and adaptation terms, then test the candidate on the target rig under shot lighting. For hair, compare an authored groom’s part, root coverage, silhouette and motion before writing new growth logic. Build only the missing pieces when reuse fits.
   - Reuse CC0 Poly Haven models/HDRIs/`--format pbr` and ambientCG PBR packs (and signed-in Sketchfab CC0/CC-BY `.glb` scans when hero mechanical or organic anatomy exceeds procedural `bmesh`). Keep `1k`–`2k` for fast downloads and VRAM safety; pack with `bpy.ops.file.pack_all()` before saving.
   - Wire actual **Normal (`Non-Color`), Roughness breakup, AO, and Displacement** rather than diffuse-only scalar roughness; layer bespoke PIL/NumPy painted decals/wear masks where storytelling demands it. Keep custom procedural geometry for unique architecture/layout; never leave polygonal placeholders in camera-prominent areas. For proven modular-kit introspection, directional weathering (no procedural leopard spots), wet-pavement continuum, and EEVEE Next parity, see [kitbashing and weathering](references/kitbash-and-weathering.md).
   - Avoid prescribing rigid modifier recipes when simpler geometry looks better; for bespoke organic forms, separate dry/wet/subsurface roughness zones and verify physical contact seams.
3. **1:1 `crop-check` + radiometric pixel metering loop:**
   ```powershell
   python "$BP" crop-check --proof render.png [--ref ref.jpg] [--crops "x0,y0,x1,y1;..."] [--regions "name:x0,y0,x1,y1;..."] --out check.png
   ```
   - Render fast early previews (`16–24 spp` Cycles OptiX denoised, AgX), run `<0.3 s` `crop-check`, and **open `check.png`**.
   - Inspect **1:1 native crops** (polygonal foliage, razor edges, uniform scatter, lens dust/coating, denoiser smear) and **radiometric readings**: shadow-vs-sun `B/R` color temperature, readable bounce in shade, distance-only aerial haze (never grey fog washing foreground blacks). Protect diffuse surfaces from clipping, **while letting bare light emitters and sunlit metallic/wet pinpoints clip naturally with subtle optical halation** (avoid specular-emitter inversion). Keep subtle film grain channel-independent (`corr(R,G) < 0.45`) and animated per frame on shots.
   - For short cinematic motion shots: pre-roll live `CLOTH` sims, verify silhouette/clearance in fast `workbench`/`eevee` before Cycles, enable physical motion blur, keep `persistent_data = False`, and verify final MP4 frame count/FPS with `ffprobe`.
4. **Flagship stills and shots: blind visual critique.**
   - Seek fresh eyes, not a self-score. Give **Opus** and **Neon** (`xhigh`) pixels, brief and references without implementation clues. Ask about believable construction, anatomy, lighting, optics and timing. Verify specific observations; judges can disagree or miscount. Send **Astra** (`xhigh`) the highest-impact issues and what to preserve for one targeted revision.
   - Compare matched takes with `blind-pair` in opposite orders. Allow a tie; don't promote a revision on small absolute score changes alone.

## 2. Existing-Scene Diagnostics & Production Gates

| Question | Command and limits |
|---|---|
| Can I reproduce the camera from a reference? | Single image: `scripts/ref2layout/ref2layout.py --image <ref> --out <dir> --blend` (metric depth + VP focal/horizon + Y-fwd/Z-up blocking scaffold). Two calibrated views: `blender_stereo_layout.py`. Rectified stereo: `blender_depth_mesh.py`. Known landmarks or same textured set: `plate-fit`, `plate-index`, `plate-track`. [Solve, check and import an editable camera](references/reference-cameras.md) |
| How do I prevent cramped alleys & toy-scale props BEFORE lookdev? | `scripts/blender_scale_audit.py --blend <clay.blend> --out <dir> --preset rooftop-courtyard --clay-proof --strict` (Stage-0 spatial calibration gate: drops `1.75 m` human mannequins + orthographic 1 m floorplan, measures corridor width, walkable clear lane & bottleneck, open floor/sky breathing room, facade height, and hero machine span/clearance; exits non-zero on blockers). |
| How do I build porous tarry wet surfaces & audit Pass-1 craft shortcuts? | Wetness/tessellation: `scripts/blender_wet_surface.py` (porous tarry hydrology, two-layer dielectric `Coat Weight` IOR `1.333`, 16-bit height + Blender 5.3 adaptive subdivision). Pass-1 craft gate: `scripts/blender_craft_audit.py --blend <scene.blend> --out <dir> [--render <img.png>] --strict` (read-only SHA-256-locked check against `references/priors.json` for `tessellation`, `wetness`, `cloth` + 128px CPU backlight probe, `mechanism` BVH load path/rails, `donors` stretch/grounding/UV pitch, and `skyline`). |
| Where does my render miss the reference, and how do I iterate fast? | `scripts/blender_ref_diff.py --render <ren> --ref <ref> --out <dir>` (4-panel Luma/CIELAB/Micro-Detail/Specular heatmaps + Top-5 gap boxes). Fast lookdev: `scripts/blender_fast_lookdev.py roi` (native 1:1 Cycles border crop) and `capture-lg` / `relight` (sub-second 50-variant Lightgroup EXR optimizer). |
| Can I build aligned PBR maps from a single photo plate? | `scripts/blender_img2pbr.py <plate> <outdir> [--metal --roughness --relief]` (zero-dep NumPy/Pillow albedo delighting, 16-bit DoG height, OpenGL normal, oxidation-aware roughness & metallic). |
| How do I apply physical 35mm optics, halation & reference color grade? | `scripts/camera_optics/camera_optics.py <linear.exr|display.png> -o <out.png> [--ref <ref.png>|--grade <metrics.json>] [--no-warm-shift]` (radial CA, MTF, cos⁴ falloff, 3-band spectral halation, Blender AgX OCIO, channel-decorrelated grain; `--no-warm-shift` fits tonal curve & saturation restraint without shadow/midtone warm shift; `optics_blender.build_group` exports a native Blender 5.3 compositor NodeGroup). |
| How do I distill a target look into native engine params & a `<0.1 ms` `.cube` LUT? | `scripts/distill_look_to_engine.py --render <exr|png> --ref <ref.png> [--lg-exr <lg.exr>] --out <dir> --no-warm-shift` (solves cool-shadow-guarded Lightgroup lamp multipliers, exposure/saturation bounds, and a monotonic `33³` Adobe `.cube` 3D LUT verified against OCIO `FileTransform` for Cycles/EEVEE/WebGPU with zero runtime neural filter overhead). |
| Can I turn a single prop photo into a ready-to-import 3D PBR mesh? | `scripts/img2mesh/img2mesh.py --image <prop.png> --out <dir> [--backend auto\|sf3d\|trellis2\|hunyuan21\|instantmesh] [--height-m 0.5] [--turntable]` (multi-backend ZeroGPU Image-to-3D with Blender real-world scaling, grounding, texture packing & 4-angle turntable proof). |
| How do I replace floating/confetti debris with physics-settled contact dressing? | `scripts/blender_contact_dress.py drop --blend <in.blend> --out <out.blend> --floor <obj> --colliders <names> --assets <spec.json> --zones <zones.json>` (Bullet rigid-body drop + BVH contact audit + world-space `Geometry Proximity` `contact_seam_mask` wet-seam attribute). |
| How do I add procedural corner clutter, snapped cables & overhang runoff automatically? | `scripts/blender_story_dress.py --blend <in.blend> --out <out.blend> --passes corner-clutter,cables,runoff` (BVH concave wind-trap micro-clutter with `0.0 mm` floor gap, surface-snapped catenary cables + wall saddle-clips, and upward-raycast overhang rain/rust drip masks). |
| Can I export a Cycles `.blend` master to a 60–144 FPS browser walkthrough? | `scripts/web_export/web_export.py --blend <in.blend> --out <dir> --tiling-pbr --bake-lightmap --bake-mode indirect --draco [--material-overrides <json>]` (high-frequency repeating 1K–2K `UV0` PBR + 8× anisotropy, separate `UV2` Cycles GI lightmaps + AO, intact alpha decals/chainlink, planar-dissolve architectural skyline LODs, real-time half-res HDR planar wet-road mirror reflections `R`, GLB sanitizer & offline Three.js WebGL2 viewer with `1` Hero / `2` Alt / `3` Walk / `W` Cycles wipe). |
| How do I turn a static `.blend` master into a temporally stable animated shot? | `scripts/motion_shot/video_motion_extract.py` (optical-flow handheld camera motion extractor / `1/f²` synth) + `scripts/motion_shot/motion_shot.py --preset check\|final [--fast-still] [--anchored-cables]` (fast check mode 960×540 16 spp EEVEE Next; zero-boil Vulkan EEVEE Next + overlapped optics streaming; pinned Geometry Nodes `4*t*(1-t)` double-ended cable belly sway with `0.0 mm` endpoint slip; damped pendulum sway; cloth wind; subtle wet-puddle ripples; 180° blur & `ffprobe`-verified H.264 MP4). |
| What's in camera? | `scene-index` for names and screen axes; `track` for trajectories. [Motion](references/motion-and-contact.md) |
| Does the action read? | `motion-proof` for consecutive frames; `motion-scan` for bones, intersections and camera vs subject; `CameraScout` for offline reframing; `blender_beat_fit.py` for measured timing; `blender_plant.py` for retargeted foot slip. [Examples and limits](references/motion-and-contact.md) |
| Do secondary motions hold up? | [Facial closure and planar hair response](references/motion-and-contact.md): `blender_aperture.py`, `blender_guide_modes.py`. Check the evaluated result. |
| Will the asset survive adaptation? | [Static loft fit, UV elongation and baked mesh transfer](references/asset-shelf.md): `blender_loft_fit.py`, `blender_uv_audit.py`, `blender_surface_track.py`. |
| Do two objects touch? | Check evaluated surfaces over the interaction. `track --dist-to` samples vertex pairs; even touching faces can report a gap. |
| What's responsible for a pixel or crease? | `xray`, `ab-crop`, `surface-profile`. [Diagnostics and regression gates](references/diagnostics-and-gates.md) |
| What changed? | Compare a fresh `style-preview` or `ab-clip` with the approved baseline. Supply cached videos already aligned. Cycles A/B uses fast settings and permits CPU fallback even at 100% scale. |
| Can this build ship? | `lint --strict`, `diff-audit`, `golden-flip`; verify source SHA-256, build ID, freshness and project collision checks. Inspect the output as well. |

[CLI](scripts/blender_preview.py) · [Blender 5.x and GPU troubleshooting](references/blender-5x-api.md) · [Patch parity](references/architecture-template.md) · [Audio](references/audio-foley.md) · [Film production](references/production-phases.md)

## 3. Production Safeguards

- Preserve the immutable source and approved work. Stage edits with `save_version = 0`; keep environments and GPU caches outside the repo. Patch the owner, not unrelated caches. Preserve the feature being fixed unless removal is approved. On clean-slate geometry/scale rebuilds, append/transplant proven hero PBR datablocks from the prior surface champion and gate sharpness/micro-contrast with `blender_craft_audit.py --ref <concept.png> --champion-render <champ.png> --strict` so layout gains never regress tactile crispness.
- Follow project locks, stage gates, named timeline and spec. For multi-stage films keep beats in `timeline.json`, approved outcomes separate from open notes in `DESIGN_SPEC.md`, and camera axes and exact names in `SCENE_ARCHITECTURE.md`.
- Full-resolution, full-timeline Cycles requires explicit user approval. Restore final settings, render resumable PNGs in `renders/final/<short-sha>/`, verify count, FPS and audio with `ffprobe`, and deliver `outputs/<name> - editable.blend`. Review `clean --root <project> --check` before applying cleanup; remove only owned scratch.
