# Modular Blender Pipeline Architecture & Patch Parity

Treat multi-pass Blender pipelines like clean production codebases: never let a single build script grow into an unmaintainable monolith.

## 1. Single-Owner-Per-Property Rule
- Split scene construction into small single-responsibility modules (e.g., `work/modules/{bl_utils,wall,rig,lighting_shader,fluids,debris,environment,export_audit}.py`) under a thin CLI orchestrator (`work/build.py`, ~150–200 lines).
- **Exactly one module owns each shader socket, mesh attribute, light curve, and object visibility flag.** Never let Module B silently overwrite Roughness, Coat, or light energy set earlier by Module A, because that guarantees `-FullBuild` vs `-Patch` divergence.
- Extract shared curves and helper routines (e.g. `eval_light_and_exposure_curves()`, `configure_deep_fill()`) into a single source of truth called by BOTH full build and fast patch paths.

## 2. Five Patch-Parity Rules + Automated Parity Test
Whenever a project offers a fast `--patch <subsystem>` mode:
1. **Validate patch names** against an explicit allowlist and fail non-zero on typos. Declare module dependencies (e.g., `mirror` includes `periphery`) and deduplicate so combined patches run once in canonical full-build order.
2. **Run the exact same stage function** as full build; never copy-paste F-curve tables or shader tweaks into a separate `if "patch"` block.
3. **Key shared geometry caches to per-stage hashes (never one monolithic file hash):** Hash ONLY the functions/params that actually feed a stage (e.g., hash wall-kernel source separately from motion/exit/debris helpers so tweaking exit motion never invalidates a 600 MB wall cache). Store multi-frame cached geometry as keyframe-only raw float32 `.npy` (loaded via `np.load(..., mmap_mode="r")` in ~2 ms) plus `.meta.json` (`key_frames`, `build_id`, `stage_hash`, `bvh_scope`). Write caches **only after** staging `.blend` saves cleanly, and assert `cache.build_id == provenance.build_id` in patch mode.
4. **Dirty-frame motion patching (`--patch motion`):** Cache evaluated motion trajectories (`work/.cache/motion.npz`), diff new vs cached to isolate dirty frame range `D` (widened ±2 frames), rewrite rig/transform F-curves, and run collision/BVH checks ONLY on `D` (frames outside `D` remain bit-identical to the verified full cache). Full clean-from-`ORIG` build + full-range BVH remains required only for final milestone promotion.
5. **Purge orphans before re-appending external assets** (`bpy.ops.outliner.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)`) so `.001` collisions never hijack material lookups.
6. **Prove parity automatically & gate promotion:**
   - Stamp `<staging>.provenance.json` (`mode`, `build_id`, `bvh_scope`, source SHA-256s) and **refuse milestone promotion unless `mode == "full"` and `bvh_scope == "full"`** (delete stale provenance before every build!).
   - Verify full-vs-patch parity automatically after refactoring or adding a patch target:
     ```powershell
     python "<skill>/scripts/blender_preview.py" diff-audit --working full.blend --parity patched.blend --tol 1e-4 --out preview/parity.json
     ```
     Uses exact equality on names, topology, modifier stacks, shader links, ray-vis flags, light linking, and F-curve interpolation modes, with `--tol 1e-4` float tolerance for float32/float64 round-trips.

## 3. Concise `SCENE_ARCHITECTURE.md` Ownership Map Template

Keep one living map at `<project>/SCENE_ARCHITECTURE.md`:

```markdown
# <Project> — Scene Architecture & Golden-Zone Lock Map

## 1. Fast Workflow Commands
- Pure-Python math kernel pre-check (< 3 s): `python work/kernels.py`
- Fast subsystem patch + lint + affected frames: `.\scripts\iterate.ps1 -Patch <mod> -Frames <csv>`
- Single-session audit + FLIP golden check: `.\scripts\iterate.ps1 -Audit -GoldenCheck -ExcludeZones <zone>`
- Full-vs-patch parity verification: `.\scripts\iterate.ps1 -PatchParity look`
- Milestone clean-from-ORIG build + audit + bless: `.\scripts\iterate.ps1 -FullBuild -FullStrip -Audit -BlessZones all`

## 2. Subsystem Ownership Map
| Subsystem | Single-Responsibility Module & Entrypoint | `-Patch` Target | Protected By (Golden-Zone Locks) |
|---|---|---|---|
| Immutable Baseline (`ORIG`) | `scene/orig.blend` (NEVER EDIT) | — | `source_lock` SHA-256 |
| Geometry / Solver | `work/kernels.py`, `work/modules/hero.py` | `-FullBuild` | `invariants.json` hard rules |
| Lookdev / Lighting | `work/modules/lighting_shader.py` | `look` | `golden_lighting_symmetry`, FLIP |
| Secondary FX / Props | `work/modules/fx.py` | `fx` | `color_id_coverage`, zero-clip |
```
