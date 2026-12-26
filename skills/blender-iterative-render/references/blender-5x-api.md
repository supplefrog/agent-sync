# Blender 5.x API & Cycles GPU Reference

Verified against Blender 5.3.0 (November 2026 release) and official Blender 5.x docs.

## 1. Blender 5.0–5.3 Python API Breaking Changes & Traps
- **CLI exit codes & clean startup:** Always pass `--factory-startup --python-exit-code 1` on custom build/audit scripts. Without `--python-exit-code 1`, Blender exits `0` even when Python raises an `AssertionError` or unhandled exception. Under `--factory-startup`, non-simple scripted drivers (`drv.is_simple_expression == False`) are silently blocked unless rewritten as simple expressions (`lint` flags these as blocking).
- **Slotted Actions (5.0+):** `action.fcurves` was removed. Read/write F-curves via `bpy_extras.anim_utils.action_get_channelbag_for_slot(action, slot)` and `action_ensure_channelbag_for_slot(action, slot)`.
- **Compositor Effects Stack (5.3+):** `scene.node_tree` was removed in 5.0; `scene.use_nodes` is a deprecated no-op; `scene.compositing_node_group` is deprecated (scheduled for removal in 6.0). Use `scene.compositor_effects[*].node_group` on 5.3+ (with `compositing_node_group` fallback for 5.0–5.2).
- **Multi-Layer OpenEXR & `media_type` (5.0+):**
  - Single-layer images (`PNG`, `OPEN_EXR`, `JPEG`): set `image_settings.media_type = "IMAGE"` **before** `file_format = "PNG"` / `"OPEN_EXR"`.
  - Multi-layer EXR (Cycles Light Groups + `Noisy Image` + AOVs): set `image_settings.media_type = "MULTI_LAYER_IMAGE"` **before** `file_format = "OPEN_EXR_MULTILAYER"` (setting `OPEN_EXR` under `MULTI_LAYER_IMAGE` or `OPEN_EXR_MULTILAYER` under `IMAGE` raises `TypeError`!).
  - File Output nodes (`CompositorNodeOutputFile`): use `fo.directory`, `fo.file_name` (defaults to `{blend_name}` in 5.3), and `fo.file_output_items.new("RGBA", label)` instead of removed `fo.file_slots`.
  - Built-in `OpenEXR` (3.4+) and `OpenImageIO` (3.1+) ship inside Blender 5.3 Python: read multi-layer EXRs via `OpenEXR.File(path).parts` directly without loading N separate files through `bpy.data.images.load`.
- **Cycles Light Groups:** Create with `vl.lightgroups.add(name="LG_Name")`. Both `LIGHT` objects, emissive `MESH` objects (`obj.lightgroup = "LG_Emissive"`), and `scene.world.lightgroup = "LG_World"` support light groups. If using a compositor `CompositorNodeRLayers`, create a **fresh** node *after* adding light groups so `Combined_<group>` sockets populate. Better yet, render `MULTI_LAYER_IMAGE` + `OPEN_EXR_MULTILAYER` with `use_compositing = False` and `vl.cycles.denoising_store_passes = True` to read `ViewLayer.Noisy Image` and all `ViewLayer.Combined_<LG>` passes directly.
- **Geometry Nodes Modifier Inputs (5.3+):** Access `mod.properties.inputs.<Socket_ID>.value` (IDProperty `mod["Socket_2"]` access was removed; `inspect --deep` prints exact access paths for the active Blender version).
- **Zero `.blend1` backups:** Always set `bpy.context.preferences.filepaths.save_version = 0` before saving.
- **Fast image pixel reads:** Always use `buf = np.empty(w * h * 4, dtype=np.float32); img.pixels.foreach_get(buf)`, never `np.array(img.pixels[:])`, which allocates millions of Python floats.
- **EEVEE engine identifier:** `"BLENDER_EEVEE"` on Blender 5.x (`"BLENDER_EEVEE_NEXT"` was 4.x).

On a 6 GB GPU, start animated shots and lookdev with Vulkan EEVEE Next, raytracing and 32-48 spp. Bound shadow memory with `shadow_pool_size='512'` (MiB) and `shadow_resolution_scale=0.4`; check for shadow-buffer warnings and lost contact detail. Use Cycles OIDN at 64+ spp for hero stills and GI lightmaps. If animation requires Cycles, check consecutive frames for boil before batching. Never ship 16-spp Cycles OptiX video: a clean single frame can swim in motion.

## 2. Cycles 5.3 GPU Stability (6–8 GB VRAM, Zero CUDA 700 Crashes)
- On shape-keyed meshes or shadowless/single-sided surfaces, prefer `--device cuda` with:
  - `scene.cycles.debug_bvh_type = "STATIC_BVH"`
  - `scene.cycles.debug_use_spatial_splits = False`
  - `scene.cycles.use_auto_tile = False`
  - `scene.render.use_persistent_data = False` (enabling `use_persistent_data` on dynamic/animated scenes leaks/fragments VRAM across frames in headless batches)
  - **`Subsurface Weight = 0.0`** (including inside nested Shader Node Groups!) on shadowless (`visible_shadow = False`) meshes: use `Translucent BSDF` instead of Random Walk SSS.
- For long animated Cycles clips, recycle fresh worker subprocesses via `clip --batch-frames 48` (or `16` on tight 6 GB scenes) so the OS reclaims GPU allocations cleanly.

## 3. Cycles Ray Visibility & Light/Shadow Linking Gotchas
- **Indirect bounce shadows ignore `light_linking.blocker_collection`:** Per Cycles' Light & Shadow Linking design (`developer.blender.org/docs/features/cycles/light_linking/`), `blocker_collection` filters direct NEE shadow rays and dedicated MIS shadow rays, NOT secondary indirect light bounces. An exterior helper mesh with `visible_camera = False, visible_shadow = True` can still cast dark indirect bounce patches onto interior walls even when excluded from interior lights' `blocker_collection`; keyframe `visible_shadow = False` (with `CONSTANT` interpolation) during interior frames.
- **Transmission rays ignore `visible_camera = False`:** A camera-invisible exterior object (e.g., hair/props) with `visible_transmission = True` leaks visibly behind refractive glass, liquid, or thin transmissive films. Disable `visible_transmission` on camera-invisible helpers unless intentionally refracted.
- **Vertex attributes feeding `Bump.Height`:** Driving a `Bump` node's `Height` socket from a smooth per-vertex scalar `ShaderNodeAttribute` (e.g., a ring fade) creates visible faceted triangle-gradient terrace rings. Mask `Bump.Strength` instead (or use `Vector` coordinate attributes driving procedural noise).
- **Fast C++ BVH without BMesh overhead:** Never call `bmesh.new(); bm.from_mesh(); bm.transform(); BVHTree.FromBMesh(bm)` inside a per-frame loop (~4–5× slower than `BVHTree.FromObject`). Use `blender_diagnostics.WorldBVHProxy` (reused topology-checked proxy `Mesh` + NumPy `matrix_world` transform + `BVHTree.FromObject` + exact AABB pre-cull) and isolate unrelated objects via a temporary `ViewLayer` (`isolate_objects_view_layer`) rather than mutating animated `hide_viewport` F-curves.
