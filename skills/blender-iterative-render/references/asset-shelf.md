# Find the reusable part, not just a mesh

Start with the approved project, then any local library. Search for actions, modifier setups, groom groups, materials, lights and cache dependencies. Don't append a whole large scene when one collection or a few groups will do. When generating bespoke 3D-consistent multi-view refs or scene-matched orthographic PBR texture plates, use the `images` route in the signed-in T3 side browser (`preview_*`).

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
- Local search also returns source filenames. To find setups by purpose, put an optional `inventory.notes.json` beside `inventory.json` (same stem + `.notes.json`). Key entries by the **indexed** file digest, e.g. `{"<sha256>":{"tags":"mocap toe walk","rights":"see credits","test":"toe slip on longer legs"}}`. Use the source title, likely search terms, evidence, limitations and a rights pointer. Notes are searchable as one source hit and attached to matching component hits. They survive rebuilding the index but stop applying if a file's indexed digest changes. **Search uses the index, not live files**: check current hashes and rights before use. On this machine try `foot slip`, `copper braid` or `camera shake` on the private shelf.
- Test the smallest decisive piece. Inspect in the delivery camera and a hard alternate angle. Test the extremes of the actual action under shot lighting, including contact and deformation. Regenerate evaluated copies after changing upstream controls. Compare with a simple custom baseline under matched budget and cameras. Count acquisition, license, adaptation, retarget/bake and revision cost, not just milliseconds of generation.

## Transfer a baked surface without the solver

Use a new folder, relative cache directory and explicit range for each bake. Verify a short take first. Record solver, version, frame rate, domain resolution, mesh scale, disk use and both source and staged hashes. Never let two workers write into one cache. For a changing-topology liquid, export only the evaluated surface to Alembic. Re-import into a clean scene with the same timebase and a **relative** path. Ship the cache beside the scene: packing images does not pack Alembic. Reopen from another folder and verify every frame against the bake.

```python
from blender_surface_track import record
# Collect separately on the staged bake and the relocated playback. Compare dicts directly.
receipt = record(bpy, mesh_obj, range(first, last + 1))
```

On baked, nonempty surfaces this records exact hashes of float32 world-space positions and ordered face corners per frame, including FPS. A mismatch can mean point reordering or rounding; inspect before rejecting the motion. Equality does not verify velocities, UVs, shading, motion blur, subdivisions at render time or subframes. A surface cache is not a resumable simulation.

## Is it a texture defect or a geometry defect?

Inspect a 1:1 crop with the actual sun, background and alpha paths. Look for disconnected parts in silhouette, open stems, clipping and stretched or missing masks. Compare diffuse, alpha and geometry where useful. Leaf clusters that float against a bright sky may be missing branches, not UVs. On camera-facing cards, check grazing views, alpha data color space, coverage after packing and transparent bounce depth.

For one mesh using a known UV map, inspect its evaluated pose in Blender:

```python
from blender_uv_audit import evaluated
report = evaluated(obj, bpy.context.evaluated_depsgraph_get(), (width_px, height_px), layer="UVMap")
```

This measures local texel elongation on **world-space** triangles, including object scale and image aspect. Compare area-weighted p95, fraction over the chosen ratio, degenerate faces, collapsed UVs and the worst location with the rest pose. Check thin rims separately. The evaluated face number is not a persistent source ID. Negative winding can be intentional. No assumption about visibility, overlap, shader mapping transforms or tile scale; split by map or supply effective dimensions for repeats. Procedural material coordinates require their own check. Don't reject a shot on a single ratio.

## Fit an existing drape before replacing it

For an open skirt, bell or sleeve that encloses **one Z-up elliptical cross section per height**, try [blender_loft_fit.py](../scripts/blender_loft_fit.py). It keeps height and vertex order; work in one coordinate frame in millimetres. Fit a copy of the cage, not a thickened render mesh.

```python
import blender_loft_fit as lf
# Nx3 NumPy rest and initial positions, Mx2 integer edge pairs. Add shear diagonals for relaxation.
form = lf.Loft([[0,240,195,0,0], [300,205,178,4,0], [550,150,129,0,0]])  # z, rx, ry, cx, cy
local = lf.fit(initial, edges, form, clearance=4.5)
relaxed = lf.relax(local, rest, edges_and_diagonals, form, clearance=4.5)
print(lf.report(relaxed, rest, edges, form))
```

Start with waist-scale and constant-clearance global-scale controls. Store the alternatives as mutually exclusive shape keys. Compare fit and edge-length changes separately. A radial vertex gap is not the shortest surface distance. Ignore samples outside the loft height. Check the evaluated subdivided shell against actual geometry, self-overlap, seam/hem continuity and the textile pattern. This geometric fit does not simulate cloth or cover limbs, concavities, axis crossings or moving contacts.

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
