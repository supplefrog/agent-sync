# Find the reusable part, not just a mesh

Start with the approved project, then any local library. Search for actions, modifier setups, groom groups, materials, lights and cache dependencies. Don't append a whole large scene when one collection or a few groups will do.

```powershell
$lib = "$env:LOCALAPPDATA/agent-sync/blender-library"
# If present, this private shelf has its own README, per-file credits, hashes and source files.
python "$BP" assets search --source local --index "$lib/inventory.json" --query "braid hair"
# Make a separate project index from explicit trusted paths. Repeat with the FULL file list to update.
python "$BP" assets inventory --paths hero.blend movement.bvh actor.glb --out review/index.json
python "$BP" assets search --source local --index review/index.json --query "action walk"
```

- Inventory opens one factory/offline Blender per changed root file, with script auto-execution off and no render. It isn't a security sandbox. Inspect only trusted files. Use explicit isolated copies for unfamiliar dependencies. It does **not** license, validate, enable add-ons, retarget, bake or simulate anything. Reported actions and interfaces may depend on a specific Blender version. BVH units are not inferred (inspection scale .01).
- Results are component records, not a count of finished assets. Search terms combine within a record. Try `pressure`, `simulation`, `apic`, `curves`, `camera`, `rig`, `action`. Read the file entry's dependency hints and scene timing before opening. Reindex after moving files; use `--refresh` after changing external assets, linked libraries, importers or caches. SHA-256 checks are on the named root files only. Keep the index private; paths are local.
- Test the smallest decisive piece. Inspect in the delivery camera and a hard alternate angle. Test the extremes of the actual action under shot lighting, including contact and deformation. Regenerate evaluated copies after changing upstream controls. Compare with a simple custom baseline under matched budget and cameras. Count acquisition, license, adaptation, retarget/bake and revision cost, not just milliseconds of generation.

## Sources worth checking

These are leads, not blanket clearance. Use the [demo index](https://www.blender.org/download/demo-files/), embedded credits, archive licenses and [Studio remix policy](https://studio.blender.org/remixing/) for the exact version. Keep author, source URL, hash, grant, required credit and changes with each staged file. Check rights for rendered output **and** editable distribution separately. BY needs attribution and license details; BY-SA carries share-alike conditions on adaptations; don't use NC for commercial work. Unclear or gated means reference only until resolved.

| Need | What to inspect |
|---|---|
| Grooms | [Blender Essentials](https://projects.blender.org/blender/blender/src/tag/v5.3.0/assets/LICENSE), CC0 in 5.3. Inspect the installed `datafiles/assets/nodes/procedural_hair_node_assets.blend` before custom growth code. Look up interface sockets by name and direction, not hard-coded positions. [Animal fur swatches](https://download.blender.org/demo/geometry-nodes/hair_nodes-animal_fur_examples.blend) (Simon Thommes, CC0) give interpolation, profile, species breakup and surface dependencies. Rebind guide UVs; swatches aren't finished grooms. |
| Cloth | [Pressure pillow](https://download.blender.org/demo/cloth_internal_air_pressure.blend) (Alexander Mitzkus, embedded CC0) has a baked, closed pressure volume. For tearing inspect [Space Fabric](https://download.blender.org/demo/geometry-nodes/simulation/cloth_tear_space_fabric.blend) (Cartesian Caramel, BY; experimental XPBD). For real garment construction consider [GarmentCodeData](https://doi.org/10.3929/ethz-b-000673889) or [sewing patterns](https://zenodo.org/records/5267549); draped geometry isn't a live Blender cloth rig. |
| Fluid & FX | [APIC/FLIP](https://download.blender.org/demo/physics/fluid-simulation_flip_vs_apic_solver.blend) (Sebastián Barschkis, embedded CC0): one switchable domain. [Lava](https://download.blender.org/demo/physics/lava_fluid-viscosity-demo.blend) (Crazerep, BY) also has a camera action. Redirect **all** domain cache paths to separate scratch directories before baking. [2D smoke](https://download.blender.org/demo/geometry-nodes/simulation/2D_smoke_simulation.blend) (Simon Thommes, BY) is a curve simulation zone, not a volume. |
| Pose & motion | [100STYLE](https://www.ianxmason.com/100style/) ([BY 4.0](https://zenodo.org/records/8127870)) has per-style BVHs. Check unit scale, source timebase, trimming, retarget and foot locks. [Fox](https://github.com/KhronosGroup/glTF-Sample-Assets/tree/6927e3f720516e33929f0361d564a2c075f4b3d2/Models/Fox) has three actions, mixed CC0/BY 4.0 credits and a fractional loop endpoint. [Articulated X-ray arm](https://download.blender.org/demo/eevee/skeleton-arm-xray.blend) (Cartesian Caramel, CC0) is a rig/shader example, not anatomical ground truth. |
| Camera & light | [Camera Shakify](https://github.com/EatTheFuture/camera_shakify/tree/a59d9f91dd899dd5e8539dec1e7d5d2c69516920): CC0 data, separate GPL code. Use measured local offsets on a child camera after blocking. [Cube Diorama](https://download.blender.org/demo/bundles/bundles-3.0/asset-demo-bundle-3.0-cube-diorama.zip) (Blender Studio, CC0) has a compact light rig; [Cozy Kitchen](https://download.blender.org/demo/splash/blender-3.5-splash.blend) (Nicole Morena, BY-SA) has shared lights and two cameras. Match set scale, occlusion and bounce surfaces. |

Prefer reusable structure for difficult hero details and authored motion. A simple key, spring, primitive, unique silhouette or intentionally graphic element may be faster to author than disentangling a rig. If the best imported asset fights the brief, preserve the useful component and rebuild the rest.
