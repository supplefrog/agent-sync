# Diagnostics, 3-Tier Lint, Batch Audits, FLIP & Relight

## 1. Diagnostic-First Playbook (Probe Before Rebuilding)

Never burn a multi-minute rebuild guessing why a pixel looks wrong. Run `< 10 s` probes first:

1. **`xray` (alias `ray-probe`, ~3 s): Geometric Multi-Hit Ray Probe:**
   - Uses shared `render_visible(obj, view_layer, ray_type=...)` (respecting `obj.hide_render`, parent collection `hide_render`, and Cycles `exclude`/`holdout`/`indirect_only` semantics), preserves hits on instanced geometry, supports both perspective & orthographic cameras + animated marker camera cuts, uses adaptive tiny ray nudge, `eval_mesh.materials` (captures GeoNodes `Set Material`), Blender-tessellated `loop_triangles` barycentric UVs, and `+0.5` pixel-center offset.
   - Coordinate space: defaults to native render resolution (`--coord-space native`); pass `--images-dir preview/style` OR `--coord-space scaled [--scale 60]` (defaults to `60` when `--scale` is omitted) to match `style-preview` / `ab-crop` coordinates identically.
   - Caveat: queries Blender's **viewport depsgraph** (`geometry_space: "viewport"`); hair, curves, volumes, and Cycles shader alpha/transmission are not traced.
   - Multi-frame & depth-provenance table for VLM briefs:
     ```powershell
     python "<skill>/scripts/blender_preview.py" xray --blend staging.blend --frames 75,734,1051 --depth-summary --out preview/depth.json
     ```
   - Inspect transmission/shadow candidates behind a pixel:
     ```powershell
     python "<skill>/scripts/blender_preview.py" xray --blend staging.blend --frame 1051 --at "195,225;232,223" --ray-type all --images-dir preview/style
     ```

2. **`ab-crop` (~6–10 s): Single-Launch Cycles Border-Crop A/B Isolator:**
   - Renders `base`, transmissive-safe `clay` (automatically skips transparent/alpha/transmissive films so they don't turn into opaque gray walls), plus any repeatable `--hide`, `--noshadow`, and `--nolight` toggles in **one** fixed-seed Cycles launch (`--compositor off` by default), muting matching F-curves cleanly during each variant.
   - Ranks variants by ROI mean/p95 RGB delta vs `base` and emits `top_suspect` + a labelled comparison strip:
     ```powershell
     python "<skill>/scripts/blender_preview.py" ab-crop --blend staging.blend --frame 120 --at 214,224 --pad 64 `
       --noshadow "*OuterShell*" --hide "*GlassFilm*" --nolight "Fill*" --strip preview/ab_f120.png
     ```

3. **`surface-profile` (~3 s): Axial Slope, Crease & Collapsed-Vertex Probe:**
   - Compares raw vs active evaluated world vertices (excluding zero-area collapsed polygons and optional `--max-radius` off-screen parked vertices) and computes axial `R(s)`, slope `atan2(-dR, dS)`, sharp creases/inflections, and optional `--harmonics`:
     ```powershell
     python "<skill>/scripts/blender_preview.py" surface-profile --blend staging.blend --object HeroWall --frame 1051 --axis Y --band -1.0,1.0 --harmonics
     ```

## 2. 3-Tier Static `lint` (`BLOCKING` / `ADVISORY` / `INFO`) + Baselines

- **`BLOCKING` (exit 2, crashes or silently wrong renders):** `PERSISTENT_DATA_ON`, `SSS_ON_SHADOWLESS_MESH`, `VERTEX_ATTR_IN_BUMP_HEIGHT`, `NON_CONSTANT_VIS_FCURVE`, `INVALID_DRIVER` (across 9 `bpy.data` ID-block collections: `objects`, `meshes`, `shape_keys`, `materials`, `lights`, `cameras`, `node_groups`, `scenes`, `worlds`), `NON_SIMPLE_SCRIPTED_DRIVER` (blocked under `--factory-startup`), `MISSING_EXTERNAL_ASSET`, `BROKEN_MODIFIER_TARGET`.
- **`ADVISORY` (exit 1 under `--strict`, suppressible via `--baseline` or `--waivers`):** Cycles 5.3 BVH/spatial-splits/auto-tile flags, `MATERIAL_001_COLLISION`, `VIS_KEY_MISMATCH` (`hide_render` vs `hide_viewport` key disagreement), `HIDDEN_CAM_TRANS_LEAK`, temporal-aware `SHADOW_LINK_INDIRECT_BOUNCE_RISK`.
- **`INFO` (report-only, never fails `--strict`):** `DEAD_SHADER_NODES`, `EMISSION_ON_TRANSMISSIVE_MATERIAL`, `VIEW_TRANSFORM_NON_AGX`.
- **Legacy `ORIG` baseline workflow:** Capture once from `ORIG` (`lint --blend scene/orig.blend --write-baseline preview/orig-lint-baseline.json`), then run `lint --blend staging.blend --strict --baseline preview/orig-lint-baseline.json`. Inherited `ORIG` advisories never fail `--strict`; every newly introduced advisory or blocking defect fails immediately. Use `--waivers scripts/lint-waivers.json` (`[{"code":"...","target":"Obj*","reason":"...","owner":"..."}]`) for documented exceptions (stale waivers that match nothing are flagged).

## 3. Ephemeral Single-Session `batch` Pipeline (1 Load, Zero State Contamination)

Replace 6+ separate cold `.blend` loads with one `batch --blend staging.blend --ops-file scripts/audit_ops.json`:
- **Phase 1 (Read-Only on untouched scene):** `lint`, `inspect`, `snapshot`, `xray`, `surface-profile`, custom read-only `python-op` (`{"op":"python-op","script":"scripts/my_audit.py","func":"run_in_blender"}`).
- **Phase 2 (Mutating / Workbench):** `playblast-audit` (non-destructive F-curve muting; `--delete-id-pngs` cleans up temporary ID frames), `ab-crop`.
- **Phase 3 (Pure-Python post-ops):** `diff-audit` (automatically consumes Phase 1's untouched snapshot JSON + Phase 2's `color_id_audit.json`), `golden-flip`, `qa-brief`.
- Runs all independent gates to completion (aborting early only on a blocking `lint` crash or `"stop_on_fail": true`) and emits ONE concise verdict so all defects get fixed in a single turn.

## 4. NVIDIA ꟻLIP Golden-Zone Gate (`golden-flip`) & Interactive OCIO-LUT Relight (`relight`)

- **`golden-flip`:**
  - Evaluates raw scalar NVIDIA ꟻLIP error (`applyMagma=False`, `0.0` on identical inputs) with PIL/OpenImageIO/`bpy` image I/O so it runs identically in plain Python and inside Blender `batch` Phase 3.
  - Bless approved zones (`golden-flip bless --blend staging.blend --zones-file scripts/zones.json --zones all`): fails closed on stale/unmanifested candidate PNGs (unless `--allow-stale`), records per-frame SHA-256 + `settings_hash` + `build_id`, and automatically clears stale `diffs/flip_*.png`.
  - Check unmodified zones (`golden-flip check --blend staging.blend --zones-file scripts/zones.json --exclude-zones edited_zone`): verifies golden SHA-256 integrity, refuses missing/stale manifests or mismatched `build_id`/`blend_mtime_ns`/`settings_hash`, fails on 0 comparisons or missing required baselines, and enforces separate NumPy-fallback thresholds.
  - `still` and static `choice-sheet` default to native JPEG q88. Use `--lossless` or `--format png` for PNG. Crops, transparent renders, fixed-seed comparisons and `style-preview` photometry frames stay PNG. Use `--strip review.jpg` for a review sheet, or `--strip review.png` for lossless evidence.
  - Use `--fixed-seed` on `style-preview` for repeatable low-spp golden comparisons (never on animated clips or final renders).
- **`relight`:**
  - Captures native `MULTI_LAYER_IMAGE` + `OPEN_EXR_MULTILAYER` (`use_compositing = False`, `denoising_store_passes = True`) read via Blender 5.3's built-in `OpenEXR`.
  - Assigns lights (from `--groups <json>` or auto-grouped; unlisted lights go to `LG_Unassigned`, never silently into `LG_World`), `LG_World`, and emissive meshes (`LG_Emissive`), computes exact linear residual against **undenoised `Noisy Image`** (`Noisy - sum(LG)`, failing loudly if `Noisy Image` is missing while denoising is active), packs unclipped IEEE-754 float16 buffers (reporting actual float16 reconstruction error), and bakes a C0-continuous **25³ OCIO 3D LUT** from Blender's active `view_settings` (reporting noise-free LUT error vs Blender's denoised beauty PNG). The offline interactive workbench uses a Fritsch-Carlson monotonic cubic spline (exact identity on default curves) with Solo/Mute, 4-channel curves, and Reconstructed vs Denoised Beauty split wipe.
- **`qa-brief`:** Pure-Python generator grounding VLM reviews in `DESIGN_SPEC.md`, enforcing fail-closed `.render-manifest.json` freshness against `--blend staging.blend` (and checking contact strip freshness), attaching `xray --depth-summary` tables, and separating `[OBJECTIVE]` / quoted `[SPEC VIOLATION]` blockers from non-blocking taste notes.
