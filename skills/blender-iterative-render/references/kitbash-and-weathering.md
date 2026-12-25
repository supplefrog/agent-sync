# Photoreal Kitbashing, Real-Scan PBR Simplicity & Weather-Matched Lighting

Distilled from controlled 1:1 native-crop evaluations (`Cycles OptiX` + `EEVEE Next`) comparing procedural node-soup shaders against real photographic PBR scans and physical atmospheric lighting.

## 1. Vertical-Slice First, Asset-First (Zero Procedural Box Worlds)

- **Prove realism on one hero sightline before scaling** to a full map or multi-room set.
- **Pair concept plates with real-world material photos (Two-Authority Rule):** AI concept plates nail mood and silhouette, not micro-surface physics. Pull 2–3 real close-up reference photos for hero materials (e.g., actual weathered painted steel, rain-damp cracked concrete, hazy sunset sky) so materials match photographic morphology rather than painterly smudges or CG noise.
- **Introspect modular `.blend` kits before placement:** Dump sub-object names, triangle counts, dimensions, and `-min_z` ground offsets in one headless pass; append only needed sub-objects, recenter origins, and snap ground assets flush to `Z = 0`.
- **Keep real structural depth:** Dress real recessed interiors behind open shutters/windows with practical bounce instead of faking depth with dark cards.

## 2. Real-Scan PBR Simplicity Over Procedural Node Soup ("No Swiss-Cheese Shaders")

Blind 1:1 native-crop reviews fail two opposite traps:
1. **Clean stock kitbash:** Unweathered scans dropped onto flat ground with zero contact grime or runoff.
2. **Procedural "Swiss-cheese" / node-soup shaders:** Stacking 50–250+ `Math`/`MapRange`/`Noise` nodes or hard-thresholded `Noise -> MapRange` paint cutouts onto yellow steel or roads. Sharp black-on-yellow noise holes exploit Sobel sharpness metrics while looking unmistakably synthetic at 1:1.

Keep hero shaders **clean, photographic, and lean (~10–25 nodes per material)**:
- **Real scanned PBR first:** Start from authentic 2K–4K weathered photo-scans (Poly Haven, ambientCG, or orthographic `img2pbr` plates) for concrete roads, painted rusted steel, masonry, and wood; never synthesize primary rust/concrete patterns from stacked isotropic `TEX_NOISE`.
- **Multi-stage physical oxidation, not binary holes:** Real weathered paint transitions continuously (sun-bleached chalky paint → warm brown oxide stain → textured rust → dark crevice grease) anchored under overhangs, weld seams, rivet lines, and vertical gravity streaks, never uniform dark cheese-holes punched across flat panels.
- **Break clones cleanly:** Offset world-space UVs per structural bay and vary wear/weathering across stacked props. Use subtle crevice AO/edge wear and gravity-anchored runoff decals strictly beneath lintels, sills, flanges, and brackets.
- **Zero invented text or stencils by default:** Do not paint bay numbers, caution headers, serial/lot codes, SWL markings, or logos onto walls, doors, crates, drums, or machines unless clearly visible in the reference or explicitly requested in the brief. If a CC0 stock asset ships with unrelated text/labels, strip or paint over them cleanly.
- **Keep contact debris grounded:** Bank gravel/grit strictly along barrier bases, curbs, and corners; never scatter uniform dark pebbles across open floors.

## 3. Low-Poly Frequency-Split Relief & Continuous Damp Surfaces (Cycles + EEVEE + WebGL2 Parity)

You do **not** need high polygon counts on simple slabs/roads to look photoreal:
- **Keep base road/wall meshes lightweight** (hundreds to ~2k quads; never bake millions of static polygons).
- **Frequency-split relief:**
  - **Macro silhouette relief (`> 5 mm` slab joints, deep fractures, ruts):** Cycles render-time **Adaptive Subdivision** (`SUBSURF.use_adaptive_subdivision = True`, `dicing_rate ~ 1.0–1.5 px`) + **16-bit/float `DISPLACEMENT`** tessellates strictly in camera screen space (fine up close, coarse at distance, zero permanent mesh bloat).
  - **Fine micro-grain (`0.5–5 mm` concrete aggregate, hairline cracks, grit):** Hardware-mipmapped **2K–4K Tangent `NormalMap` + real `Roughness` breakup** (**zero extra polygons**, fast GPU evaluation, identical crispness in Cycles, EEVEE Next, and WebGL2).
- **Continuous damp sheen beats mercury puddle blobs:** Real post-rain concrete/asphalt gets its look from **broad mid-roughness (`0.15–0.42`) damp micro-grain catching long broken reflections**, with only subtle recessed puddles feathered through capillary rims, never hard-edged mirror chrome blobs (`0.01` roughness) sitting on flat muddy grey. Treat `scripts/blender_wet_surface.py` strictly as an optional specialist tool, not a mandatory 200-node road stack.
- Never multiply `ShaderNodeAmbientOcclusion` (or baked AO) into `Base Color` in Cycles, and never double-wire the same height image into both `BOTH` displacement and `Principled.Normal`.

## 4. Weather-Matched Physical Lighting & Real-Time EEVEE Next Parity

- **Match `SUN.angle` to atmospheric haze (don't leave default `0.53°` desert sun in cloudy skies):**
  - Clear dry noon sky: `0.53°–1.0°` crisp shadows.
  - Low sunset through clouds, haze, or post-rain mist: Mie forward-scattering widens the effective solar source to **`4°–12°`** (soft broad penumbra shadows) with a **lower direct-sun-to-sky-dome ratio**.
- **Real HDRI / physical Nishita Sky, never a pasted constant sun ball:** Use a real high-DR Poly Haven HDRI or Blender's physical `Nishita` Sky (`TEX_SKY`) aligned to the key sun so glare and horizon glow roll off naturally. Never stamp high-value constant RGB circles (`> 15`) into a procedural World shader.
- **Unify shadow color temperature (`shadow B/R`):** Check `blender_ref_diff.py`'s `radiometry_audit` against `--ref`. Do not add contradictory cold-blue area fill cards during warm golden-hour shots (which push `shadow B/R -> 1.0` against warm `~0.65` atmospheric bounce).
- **Distance-matched aerial perspective & practical hierarchy:** Step distant horizons into view-depth aerial haze (never uniform flat fog washing foreground blacks) and let practical emitters (sconces, floodlights) register with authentic warm glow and subtle optical halation (`FOG_GLOW`).
- **EEVEE Next parity:** Set `scene.eevee.shadow_pool_size = '1024'`, use `DITHERED` alpha on decal planes (`visible_shadow = False`), keep mipmapped tangent `NormalMap`s instead of heavy procedural `Bump`, and verify EEVEE vs Cycles side-by-side.
