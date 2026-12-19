# Photoreal Kitbashing, Weathering & Real-Time EEVEE Parity

Distilled from controlled small-slice A/B and blind 1:1 native-crop evaluations (`Cycles OptiX` + `EEVEE Next`) comparing pure procedural box worlds, pure asset kitbashing, bespoke storytelling overlays, and unified synthesis.

## 1. Vertical-Slice First, Asset-First (Zero Procedural Box Worlds)

- **Prove visual realism on one ~15 m × 15 m hero sightline before scaling** to a full map, multi-room set, or playable runtime. A large broken scene wastes orders of magnitude more tokens than two competing small-slice experiments.
- **Anchor on a locked art-direction plate + curated real 3D geometry:** Before modeling, search Poly Haven (`--type model|hdri|texture`) and ambientCG (including CC0 PBR **Decals**: leaks, road lines, manholes, grates) and inspect real-world photo references or a GPT Images concept plate.
- **Introspect modular `.blend` kits before placement:** Many CC0 modular packs (e.g., `modular_factory_facade`, `modular_fire_escape`, `modular_chainlink_fence`, `flood_lights`) store dozens of separate sub-pieces laid out side by side. Always dump exact sub-object names, triangle counts, world dimensions, and ground-contact Z offsets (`-min_z`) in one fast headless Blender pass first—append only the needed sub-objects, recenter local origins, and snap ground assets flush to `Z = 0`.
- **Keep real structural depth:** Never fake recessed openings (bays, windows, doorways) with dark cards. Dress a real interior behind open shutters/doors with practical lighting so warm bounce naturally spills onto the exterior deck.

## 2. Anti-Roblox Weathering (Beat Both "Clean Kitbash" and "Procedural Leopard Spots")

Blind 1:1 native-crop reviews consistently fail two extremes:
1. **Clean kitbash:** Stock scanned assets placed on clean surfaces with no local grime, water stains, or ground-contact rubble.
2. **Procedural noise blotches:** Isotropic mid-frequency noise painted over painted steel (e.g., yellow cranes) or brick-plaster blends—immediately reads as CG "leopard spots" and erases real mortar relief.

Use **directional, physically anchored weathering** instead:
- **Preserve source micro-relief & metallic anisotropy:** Keep real brick mortar depth, concrete aggregate, wood grain, and corrugated/louvered sheet-metal slat specular intact; layer grime multiplicatively along crevices and lower splash bands rather than smearing roughness/tint globally (global orange/brown oxidation washes make painted AC housings read like clay and turn metal shutters blotchy).
- **Break clone stamps across adjacent assets:** Never repeat the exact same stencil ID (e.g., identical crate markings) or identical mottling tile across neighboring structural bays/girders; offset world-space coordinates per bay and vary stencil plates across stacked props.
- **Reusable geometry-driven node stack:** Combine `ShaderNodeAmbientOcclusion` (local crevice/contact darkening), `Bevel` / `Pointiness` (edge wear), a `0–0.6 m` world-Z ground splash/damp band, and very low-frequency macro variation (`~0.4–0.6 / m`) to kill tiling without creating spots.
- **Gravity-anchored runoff streaks:** Place explicit vertical water, soot, and rust-runoff decals (`Leaking*` or custom alpha streaks) directly *beneath* roof gutters, lintels, window sills, AC brackets, and pipe clamps—never randomly on open walls.
- **Gravity-settled contact debris:** Bank gravel, concrete chips, and wind-trapped grit strictly along barrier bases, wall curbs, and tire/crate contact seams. Never scatter debris uniformly across open floors.
- **Integrated signage:** Stencil markings (`BAY 04`, clearance headers, hazard lines) must be weathered and value-calibrated into the underlying brick/concrete relief rather than glowing crisp white.

## 3. Porous Wet Surfaces & Adaptive Micro-Relief

- Never fake rain-wet asphalt with uniform plastic mirror basins or crushed base roughness (`< 0.25`)—use `scripts/blender_wet_surface.py` to compute porous tarry hydrology (3–18% recessed pooling, capillary darkening, broken aggregate glints via dielectric `Coat Weight` / IOR `1.333`) paired with 16-bit/float height maps and native Blender 5.3 adaptive subdivision (`SUBSURF.use_adaptive_subdivision = True`).
- Never multiply `ShaderNodeAmbientOcclusion` (or baked AO maps) into `Base Color` in Cycles, and never double-wire the same height image into both `BOTH` displacement and `Principled.Normal`.
- Enforce Pass-1 surface, wetness, cloth, mechanism, donor, and skyline fidelity automatically via `scripts/blender_craft_audit.py --blend <scene.blend> --out <dir> [--render <img.png>] --strict` against `references/priors.json`.

## 4. Lighting Alignment, Unseen Angles & Real-Time EEVEE Next Parity

- **0° sun alignment + optical halation:** Align the physical `SUN` key directly with the visible HDRI sunset/sun glow so every cast shadow agrees with the sky. Never leave an unbloomed hard white sun disc; use a high-threshold Compositor `Glare` (`FOG_GLOW`) so only bare light emitters, sunset glare, and wet specular pinpoints bloom softly.
- **Check structural joinery from an elevated off-axis `CAM_Alt`:** Loose-prop intersection checks miss structural clashes (e.g., crane legs intersecting stair landings) and depthless skyline cheats. Build distant horizons from real multi-story architectural facades + rooftop silhouettes stepped into **distance-matched aerial haze** (`View Z Depth` / bounded scatter), never untextured blocks or uniform flat-altitude fog.
- **Real-time EEVEE Next parity without heavy engines:** In Blender 5.3 EEVEE, raise `scene.eevee.shadow_pool_size = '1024'` (prevents `Shadow buffer full (2048)` overflow and cuts render time dramatically), use `DITHERED` alpha on decal planes (shadow rays disabled), keep fence wire gauge readable at 1:1, and verify EEVEE vs Cycles side-by-side (`mean pixel diff < 0.05`). Strong asset + weathering + lighting craft carries straight into real-time rasterization.
