<!-- AUTO-GENERATED from capabilities-ledger.json via scripts/capability_probe.py render-md. DO NOT HAND-EDIT. -->

# Empirical Capabilities Ledger (`agent-loop`)

Single source of truth for measured 2026 tool, renderer, pipeline, and model routing decisions.
Update via `python -B skills/agent-loop/scripts/capability_probe.py record ... --render-md` and verify freshness via `stale-check`.

## Routing Cheat Sheet (Active Empirical Probes)

| Domain | Probe ID | Measured | TTL | Winning Arm | Actionable Routing Rule |
| --- | --- | --- | --- | --- | --- |
| 3d-asset-synthesis | `probe_2026_12_3d_multiview_pbr_synth` | 2026-12-18 | 90d | ChatGPT Images / GPT Images 2.5 | Default to ChatGPT Images / GPT Images 2.5 (via signed-in T3 side browser) for 3D multi-view references and gritty orthographic PBR plates; fall back to Nano Banana 3 only when user-approved or ChatGPT is unavailable/gated. |
| 3d-gaussian-splatting | `probe_2026_12_3dgs_mesh_hybrid_and_multiview` | 2026-12-18 | 60d | @sparkjsdev/spark 2.4.0 + .spz Mesh+3DGS Hybrid | Use @sparkjsdev/spark (>=2.4.0) with .spz compression for Three.js Mesh+3DGS hybrids (ideal for distant skylines/backdrops with PBR foreground meshes); set HF_TOKEN before calling zero-a10g Spaces (HunyuanWorld-Mirror, Depth-Anything-3, VGGT-Omega, FLUX.2-klein-relight-brush, LBM_relighting), or use apple/ml-sharp and IC-Light v1 locally on 6 GB VRAM. |
| web-3d-rendering | `probe_2026_12_browser_3d_webgl2_architecture` | 2026-12-18 | 90d | v3 Tiling UV0 2K PBR + UV2 Cycles GI + Planar HDR | Export complex architectural/industrial WebGL2 scenes using tiling 2K UV0 PBR + 8x anisotropy + baked UV2 Cycles GI lightmaps + half-res HDR planar wet reflections; never collapse multi-meter architecture into unique 128-512 px Smart-UV bakes. |
| 3d-craft-workflow | `probe_2026_12_champion_fusion_v6_frequency_split_crispness` | 2026-12-19 | 90d | Clean-Slate v6 (Champion PBR Transplant + Frequency-Split NormalMap + Broad Low-Pass EEVEE) | Never rewrite verified champion PBR stacks from scratch on layout rebuilds; append proven hero PBR datablocks, frequency-split tiling tangent NormalMaps onto BSDF.Normal alongside macro 16-bit displacement, keep EEVEE non-pool damp roughness >=0.58 with broad low-pass wet masks (avoiding 0.50 SSR veins), and gate sky-excluded full-res crispness against both ref and all-time champion. |
| 3d-lighting-lookdev | `probe_2026_12_cinematography_lightgroup_relight` | 2026-12-18 | 90d | lever8 Physical Dusk Key-to-Fill + 6 Cycles Lightgroups | Eliminate broad studio fill area lights in outdoor scenes; drive shadows from sky dome + tight-angle sun (<=1 deg) + inverse-square practicals assigned to Cycles Lightgroups so 50+ lighting balances evaluate in <0.4s with zero re-renders. |
| color-grading-optics | `probe_2026_12_color_grade_restraint` | 2026-12-18 | 90d | final_v7 Neutral --no-warm-shift + GPT-2.5 PBR | Fix material albedos and scene lighting ratio first, then finish with neutral --no-warm-shift tone/optics (calibration.split = 0); never mask pale or mismatched assets with global shadow warm-split band-aids. |
| 3d-craft-workflow | `probe_2026_12_council_forge_v4_porous_wet_craft_gate` | 2026-12-19 | 90d | Clean-Slate v4 (Response-Based Craft Gate + Dual Cycles/EEVEE Porous Wet Shader + Lesson Compiler) | Use blender_wet_surface.py (16-bit depression-fill hydrology + Blender 5.3 native Adaptive Subdivision + dual target='CYCLES'/'EEVEE' Toksvig AA outputs) and gate every slice with blender_craft_audit.py --strict --render <cycles> --eevee-render <eevee> + blender_scale_audit.py --strict; compile every escaped blind-judge blocker back into priors.json/gates before re-forging. |
| multi-agent-orchestration | `probe_2026_12_model_role_split_architecture` | 2026-12-18 | 90d | GPT-6.3 Astra (Craft) + Blind Claude Opus 5.5 (xhigh Audit) + Expert Inversion | Route 2D/3D craft to GPT-6.3 Astra (pi), audit actual anonymized outputs via fresh-context blind Claude Opus 5.5 (claudeAgent, xhigh) with Blocking vs Nits split, and steer via Coordinator Expert Inversion; never let a builder self-certify consequential work. |
| 3d-procedural-dressing | `probe_2026_12_procedural_content_density_story_dress` | 2026-12-18 | 90d | blender_story_dress.py (Unified BVH Wind-Trap Clutter + Snapped Cables + Overhang Runoff) | Run blender_story_dress.py (--passes corner-clutter,cables,runoff --camera-frustum) after base kitbash/physics to auto-populate concave wind-trap micro-clutter, surface-snapped cables with wall clips, and overhang-raycast rain/rust streaks in <20s instead of manual hand-placing. |
| 3d-environment-architecture | `probe_2026_12_stage0_scale_gate_and_lut_distill` | 2026-12-18 | 90d | Clean-Slate v2 (Stage-0 Scale Gate + Focal Crane LOD + Neutral .cube LUT) | ALWAYS pass blender_scale_audit.py --strict --clay-proof (width/depth/clear lane/facade/crane span/sky breathing with 1.75 m mannequins) in bare clay BEFORE starting texturing or lighting, concentrate hero LOD on the top focal silhouettes, and distill target grading into native engine lamp multipliers + a 33^3 neutral .cube LUT instead of a heavy runtime neural filter. |
| 3d-video-rendering | `probe_2026_12_video_temporal_stability_rtx3060` | 2026-12-18 | 90d | Vulkan EEVEE Next (32-48 spp + Raytracing) | Use Vulkan EEVEE Next (32-48 spp, 512 MiB shadow pool, raytracing on) for animated shots and fast inner-loop lookdev checks on 6 GB GPUs; reserve Cycles OIDN (64+ spp) for hero stills and UV2 GI lightmap baking; never ship low-sample (16 spp) Cycles OptiX video. |
| web-3d-rendering | `probe_2026_12_webgpu_tsl_vs_webgl2` | 2026-12-18 | 90d | WebGPURenderer + TSL (SSR + GTAO + Bloom + GPU Atmo + HRTF Audio) | Target Three.js WebGPURenderer + TSL (with automatic WebGL2 fallback) when full-scene SSR, GTAO, GPU particles, and fast WGSL cold-start matter; keep WebGL2 planar reflection viewer when maximum universal browser compatibility is required. |

## Detailed Empirical Benchmarks

### 3D Multi-View & Gritty PBR Synthesis: GPT Images 2.5 vs Nano Banana 3 (`probe_2026_12_3d_multiview_pbr_synth`)

- **Domain:** `3d-asset-synthesis` | **Measured:** `2026-12-18` | **TTL:** `90` days
- **Environment:** Bay 04 lookdev benchmark (2026-12-18); signed-in ChatGPT Images (GPT Images 2.5) via T3 side browser vs Antigravity image-generator (Nano Banana 3), converted to 5-map PBR stacks via blender_img2pbr.py and integrated into lever7_master.blend.
- **Question:** Which image synthesis model produces superior 3D multi-view consistency and weathered, orthographic PBR texture plates for photoreal industrial lookdev?
- **Routing Rule:** Default to ChatGPT Images / GPT Images 2.5 (via signed-in T3 side browser) for 3D multi-view references and gritty orthographic PBR plates; fall back to Nano Banana 3 only when user-approved or ChatGPT is unavailable/gated.
- **Measured Verdict:** GPT Images 2.5 delivered higher-resolution seamless 2K weathered plates (3.5-4.1 MB tiles; 20 full-res PBR maps across drum, brick, crane, asphalt) and drove final_v7 to a +0.5 blind Opus sweep over final_v6 (floor_hf_detail_ratio 0.6961 -> 0.8297, global hf_detail_ratio 0.8763 -> 0.9204, 0 blockers).

| Arm | Role | Key Measured Metrics | Summary |
| --- | --- | --- | --- |
| ChatGPT Images / GPT Images 2.5 | **winner** | `pbr_maps_shipped=20`, `tile_png_mb_min=3.51`, `tile_png_mb_max=4.07`, `plate_kb_mean=838.3`, `downstream_hf_detail_ratio=0.9204`, `downstream_floor_hf_detail_ratio=0.8297`, `downstream_blind_delta_vs_v6=0.5`, `downstream_blockers=0` | Crisp flaking paint, limewashed mortar, riveted steel, and wet aggregate microdetail with strong multi-angle structural coherence. |
| Nano Banana 3 (image-generator) | fallback | `pbr_maps_shipped=20`, `plate_kb_mean=506.3`, `downstream_blockers=0` | Fast direct tool invocation without browser login, but softer fine grit and weaker 3D multi-view consistency on weathered industrial surfaces. |

**Failure Boundaries:**
- **ChatGPT Images / GPT Images 2.5:** Requires active signed-in ChatGPT browser session (preview_*); not directly callable via headless API without user session.
- **ChatGPT Images / GPT Images 2.5:** Prompts must explicitly specify flat diffused overcast orthogonal capture to prevent baked directional shadows in albedo.
- **Nano Banana 3 (image-generator):** Lower fine-grain surface detail density (~40% smaller plate payloads than GPT-2.5) and softer micro-roughness separation on corroded metal/asphalt.
- **Nano Banana 3 (image-generator):** Use only as explicit fallback when ChatGPT session is unavailable/gated or user explicitly requests Nano Banana 3.

**Verified Artifacts:**
- `slice-lab/step-lab/track1_img_bench/gpt25/gpt25_alt_angle.png`
- `slice-lab/step-lab/track1_img_bench/gpt25/gpt25_pbr_sheet.png`
- `slice-lab/step-lab/track1_img_bench/gpt25/tiles/`
- `slice-lab/step-lab/final_v7/final_v7_cycles.png`
- `slice-lab/step-lab/final_v7/diff_report_final_v7.json`
- `slice-lab/step-lab/track1_img_bench/nanobanana3/plates/`
- `slice-lab/step-lab/track1_img_bench/nanobanana3/pbr/`

### Mesh + 3DGS Hybrid (@sparkjsdev/spark 2.4.0 + .spz) & Dec 2026 Multi-View/Neural Relight Endpoints (`probe_2026_12_3dgs_mesh_hybrid_and_multiview`)

- **Domain:** `3d-gaussian-splatting` | **Measured:** `2026-12-18` | **TTL:** `60` days
- **Environment:** Three.js 0.187.0 + @sparkjsdev/spark 2.4.0 + spz-js 1.2.5 in Chrome 1280x720 (RTX 3060 6 GB) + live HuggingFace Spaces API probe via gradio_client 2.7.2.
- **Question:** Which Three.js 3DGS stack delivers true Z-buffer mesh interpenetration and compression, and which 2026 multi-view/neural-relight Spaces actually run live?
- **Routing Rule:** Use @sparkjsdev/spark (>=2.4.0) with .spz compression for Three.js Mesh+3DGS hybrids (ideal for distant skylines/backdrops with PBR foreground meshes); set HF_TOKEN before calling zero-a10g Spaces (HunyuanWorld-Mirror, Depth-Anything-3, VGGT-Omega, FLUX.2-klein-relight-brush, LBM_relighting), or use apple/ml-sharp and IC-Light v1 locally on 6 GB VRAM.
- **Measured Verdict:** Spark 2.4.0 ran 399,741 .spz splats (4.96x smaller than .ply) in 1 draw call at 144 FPS; hybrid mode swapped 2.03M Far_* skyline tris for 0.16 MB .spz (-59.8% PBR tris, 196->170 calls, 113->144 FPS) with verified bi-directional hardware Z-buffer occlusion.

| Arm | Role | Key Measured Metrics | Summary |
| --- | --- | --- | --- |
| @sparkjsdev/spark 2.4.0 + .spz Mesh+3DGS Hybrid | **winner** | `hybrid_hero_fps=144`, `hybrid_alt_fps=144`, `splat_only_fps=144`, `splat_only_draw_calls=1`, `pbr_tris_reduction_pct=59.8`, `spz_compression_ratio=4.96`, `console_errors=0` | Offline single ESM bundle with inlined WASM sort worker, native Z-depth occlusion against PBR meshes, and 5-6x .spz payload reduction. |
| @mkkellogg/gaussian-splats-3d 0.4.7 / Pure PBR Skyline | baseline | `mesh_only_fps=113`, `mesh_only_draw_calls=196`, `mesh_only_tris=3395608` | Pure PBR skyline costs 2.03M extra triangles (113 vs 144 FPS); mkkellogg renderer is ~23 months unmaintained. |

**Failure Boundaries:**
- **@sparkjsdev/spark 2.4.0 + .spz Mesh+3DGS Hybrid:** 2-view depth-unprojected splats shine for distant/hazed skyline backdrops, but close-up hero props still need clean PBR meshes or full multi-view optimization; mask spark.visible=false during planar reflection sub-passes and set spark.renderOrder=10.
- **@sparkjsdev/spark 2.4.0 + .spz Mesh+3DGS Hybrid:** All live HF zero-a10g Spaces (HunyuanWorld-Mirror, Depth-Anything-3, FLUX.2-klein-relight-brush, LBM_relighting) enforce 0s anonymous quota without HF_TOKEN; NVIDIA DiffusionRenderer (24-80 GB) and RGB2X (PAUSED) are unavailable on 6 GB local.
- **@mkkellogg/gaussian-splats-3d 0.4.7 / Pure PBR Skyline:** Poly-heavy far skylines burn millions of triangles and draw calls; mkkellogg package lacks .spz and Three.js 0.187 support.

**Verified Artifacts:**
- `slice-lab/frontiers/a1_3dgs_world/frontier_a1_a3_a5_radar.md`
- `slice-lab/frontiers/a1_3dgs_world/radar.json`
- `slice-lab/frontiers/a1_3dgs_world/hybrid_capture_metrics.json`
- `slice-lab/frontiers/a1_3dgs_world/hybrid_hero.png`
- `slice-lab/frontiers/a1_3dgs_world/hybrid_splat_only.png`
- `slice-lab/frontiers/a1_3dgs_world/hybrid_alt.png`
- `slice-lab/frontiers/a1_3dgs_world/hybrid_mesh_only.png`

### Browser 3D Fidelity & Throughput: Tiling UV0 PBR + UV2 GI + Planar HDR (v3) vs Unique Smart-UV Baking (v2) (`probe_2026_12_browser_3d_webgl2_architecture`)

- **Domain:** `web-3d-rendering` | **Measured:** `2026-12-18` | **TTL:** `90` days
- **Environment:** Chrome live WebGL2 / Three.js at 1280x720 on Bay 04 (lever6_master.blend), RTX 3060 6 GB GPU, captured via CDP headless/live probes.
- **Question:** What WebGL2 export architecture preserves photoreal Cycles lookdev at high frame rates in the browser?
- **Routing Rule:** Export complex architectural/industrial WebGL2 scenes using tiling 2K UV0 PBR + 8x anisotropy + baked UV2 Cycles GI lightmaps + half-res HDR planar wet reflections; never collapse multi-meter architecture into unique 128-512 px Smart-UV bakes.
- **Measured Verdict:** v3 sustained 120 FPS Hero / 104 FPS Alt in 196 draw calls with razor-sharp 2K tiling materials, 32 Cycles GI lightmaps, intact alpha chainlink/decals, and live planar puddle reflections, completely eliminating v2's mushy low-texel-density baking artifacts.

| Arm | Role | Key Measured Metrics | Summary |
| --- | --- | --- | --- |
| v3 Tiling UV0 2K PBR + UV2 Cycles GI + Planar HDR | **winner** | `hero_fps=120`, `alt_fps=104`, `draw_calls=196`, `tiling_pbr_materials=75`, `anisotropy=8`, `uv2_gi_lightmaps=32`, `glb_size_mb=42.88` | Crisp close-up surface detail, baked multi-bounce Cycles indirect lighting, intact alpha cutouts, and real-time HDR wet puddle reflections at 104-120 FPS. |
| v2 Unique Smart-UV 128-512px Baking | baseline | `uv2_gi_lightmaps=0`, `glb_size_mb=8.26` | Smaller single-GLB payload, but severe texel-density collapse across large walls/asphalt, blurred decals/fences, and flat wet surfaces lacking planar reflections. |

**Failure Boundaries:**
- **v3 Tiling UV0 2K PBR + UV2 Cycles GI + Planar HDR:** Requires clean non-overlapping UV2 lightmap layout and explicit alpha-cutout shader preservation during glTF export.
- **v3 Tiling UV0 2K PBR + UV2 Cycles GI + Planar HDR:** Raw uncompressed payload (~42.9 MB GLB + 32 PNG lightmaps) should be KTX2/Draco compressed before public internet deployment.
- **v2 Unique Smart-UV 128-512px Baking:** Unique Smart-UV baking at 128-512 px breaks down immediately on any surface larger than ~1 m^2 or viewed closer than wide establishing distance.
- **v2 Unique Smart-UV 128-512px Baking:** Do not use for hero environments; viable only for distant background LOD props.

**Verified Artifacts:**
- `slice-lab/step-lab/lever7_web_export/bay04_web_v3/scene.glb`
- `slice-lab/step-lab/lever7_web_export/bay04_web_v3/scene_meta.json`
- `slice-lab/step-lab/lever7_web_export/bay04_web_v3_webgl2.png`
- `slice-lab/step-lab/lever7_web_export/bay04_web_v3_alt_webgl2.png`
- `slice-lab/step-lab/lever7_web_export/bay04_web_v2/scene.glb`
- `slice-lab/step-lab/lever7_web_export/bay04_web_v2_webgl2.png`
- `slice-lab/step-lab/lever7_web_export/bay04_web_v2_alt_webgl2.png`

### Champion-Preserving Fusion + Frequency-Split Micro-Normal + Broad-Wet EEVEE (v6) vs Clean-Slate Rewrite (v4) & Cramped Legacy Champion (v8) (`probe_2026_12_champion_fusion_v6_frequency_split_crispness`)

- **Domain:** `3d-craft-workflow` | **Measured:** `2026-12-19` | **TTL:** `90` days
- **Environment:** Blender 5.3.0 (Cycles OptiX + EEVEE Next OpenGL), RTX 3060 6 GB, GPT-6.3 Astra (pi xhigh) builder, Claude Opus 5.5 (claudeAgent xhigh) fresh blind judge across Rounds 11-14.
- **Question:** Can transplanting verified champion PBR datablocks + frequency-split tiling tangent NormalMaps (1-5mm grain) alongside macro 16-bit displacement + broad low-pass EEVEE wetness (above 0.50 SSR cutoff) fuse wide breathable scale with 1:1 photographic crispness in both Cycles and EEVEE?
- **Routing Rule:** Never rewrite verified champion PBR stacks from scratch on layout rebuilds; append proven hero PBR datablocks, frequency-split tiling tangent NormalMaps onto BSDF.Normal alongside macro 16-bit displacement, keep EEVEE non-pool damp roughness >=0.58 with broad low-pass wet masks (avoiding 0.50 SSR veins), and gate sky-excluded full-res crispness against both ref and all-time champion.
- **Measured Verdict:** Clean-Slate v6 beat all-time crispness champion v8 across 4/5 pillars in fresh Blind Round 14 (0 blocking defects, READY TO SHIP, 7.0/6.5 UE5 realism), hitting 95% of v8 sky-excluded sharpness (shutter +38% sharper), 0 EEVEE puddle-rim veins, 94.7% EEVEE sharpness retention, and dead-neutral shadows (R-B -0.02/-0.07) on a 12-14m breathable rooftop with full semi-gantry crane.

| Arm | Role | Key Measured Metrics | Summary |
| --- | --- | --- | --- |
| Clean-Slate v6 (Champion PBR Transplant + Frequency-Split NormalMap + Broad Low-Pass EEVEE) | **winner** | `blind_r14_pillars_won=4`, `blind_r14_blocking_defects=0`, `blind_r14_cycles_ue5_score=7`, `blind_r14_eevee_ue5_score=6.5`, `sky_excluded_sobel_ratio_vs_v8=0.95`, `eevee_sharpness_retention_pct=94.7`, `eevee_subbox_vein_lines=0`, `shadow_r_minus_b_cycles=-0.02`, `shadow_r_minus_b_eevee=-0.07`, `cycles_eevee_whole_mae=13.6`, `cycles_eevee_deck_mae=14.7`, `ocio_lut_max_err=0` | Unites expansive breathable rooftop scale, complete engineered semi-gantry crane + flush wall pilasters, backlit cloth, and 1:1 photographic crispness across both Cycles and real-time EEVEE. |
| Legacy Final v8 (Cramped 5-6m Corridor Champion) | baseline | `blind_r14_pillars_won=1`, `blind_r14_cycles_ue5_score=7.5`, `blind_r14_eevee_ue5_score=7`, `eevee_subbox_vein_lines=2`, `deck_glints_cycles=26.8`, `deck_glints_eevee=36.4` | Marginally crisper close-up surfaces (+5% sky-excluded Sobel), but failed spatial openness (narrow corridor), crane engineering (brackets bolted on brick, no cab/lattice/bogies), missing fence cloth, and Cycles/EEVEE glint artifacts. |

**Failure Boundaries:**
- **Clean-Slate v6 (Champion PBR Transplant + Frequency-Split NormalMap + Broad Low-Pass EEVEE):** Whole-deck 2048px 16-bit displacement (~14 mm/texel) looks waxy unless paired with a distinct tiling tangent NormalMap on BSDF.Normal.
- **Clean-Slate v6 (Champion PBR Transplant + Frequency-Split NormalMap + Broad Low-Pass EEVEE):** EEVEE Next screen-space raytracing has a ~0.50 roughness cutoff: narrow damp capillary streaks crossing 0.50 create bright tan puddle-rim veins unless EEVEE non-pool damp roughness stays >=0.58 and Coat uses a low-pass broad wetness mask.
- **Clean-Slate v6 (Champion PBR Transplant + Frequency-Split NormalMap + Broad Low-Pass EEVEE):** On 6 GB VRAM GPUs at 1080p with max_subdivisions>=10, enable use_auto_tile=True (tile_size=512) + dicing_rate=1.25 to prevent OptiX CUDA illegal-address OOMs.
- **Legacy Final v8 (Cramped 5-6m Corridor Champion):** Iterative patching on a flawed 6m layout cannot recover expansive scale without a Stage-0 gated rebuild; conversely, clean-slate rewrites lose crispness unless champion PBR stacks are explicitly transplanted.

**Verified Artifacts:**
- `slice-lab/clean-slate-v2/v6_delivery/final_clean_v6_cycles.png`
- `slice-lab/clean-slate-v2/v6_delivery/final_clean_v6_eevee.png`
- `slice-lab/clean-slate-v2/v6_delivery/final_clean_v6_alt.png`
- `slice-lab/clean-slate-v2/v6_delivery/final_clean_v6_crops.png`
- `slice-lab/clean-slate-v2/v6_delivery/roi_v6_eevee_vein_fix.png`
- `slice-lab/Compare.html`
- `slice-lab/step-lab/final_v8/final_v8_cycles.png`
- `slice-lab/step-lab/final_v8/final_v8_eevee.png`

### Cinematography Key-to-Fill Overhaul & Sub-Second Multi-Lightgroup Relighting (v8 vs v7) (`probe_2026_12_cinematography_lightgroup_relight`)

- **Domain:** `3d-lighting-lookdev` | **Measured:** `2026-12-18` | **TTL:** `90` days
- **Environment:** Blender 5.3 Cycles OptiX + EEVEE Next (RTX 3060 6 GB), 1920x1080 neutral --no-warm-shift optics, fresh blind Claude Opus 5.5 (xhigh) D/E audit, plus 1280x720 6-Lightgroup EXR relighting.
- **Question:** Does removing artificial fill softboxes in favor of real outdoor dusk key-to-fill ratios + Cycles Lightgroups drive a measurable blind realism win and sub-second mood exploration?
- **Routing Rule:** Eliminate broad studio fill area lights in outdoor scenes; drive shadows from sky dome + tight-angle sun (<=1 deg) + inverse-square practicals assigned to Cycles Lightgroups so 50+ lighting balances evaluate in <0.4s with zero re-renders.
- **Measured Verdict:** final_v8 swept final_v7 by +0.5 on both Cycles and EEVEE in blind Opus v7 review (0 blockers; stair contrast sigma 32.6->47.6, left puddle spill 63->96, EEVEE puddle clip 17%->0.09%, floor HF detail 0.830->0.973), while 50 Lightgroup variants ran in 0.361s on CUDA and 6 cinema moods rendered in 166-184 ms each.

| Arm | Role | Key Measured Metrics | Summary |
| --- | --- | --- | --- |
| lever8 Physical Dusk Key-to-Fill + 6 Cycles Lightgroups | **winner** | `blind_opus_delta_vs_v7=0.5`, `blockers=0`, `stair_contrast_sigma=47.6`, `left_puddle_spill_luma=96`, `eevee_puddle_clip_pct=0.09`, `floor_hf_detail_ratio=0.9727`, `relight_50v_cuda_s=0.3612`, `per_mood_ocio_ms=168` | Dramatic stormy sky, visible sunset disk, crisp raking sunlight, localized warm practical reflections, cool-neutral shadows (R-B +1.9/255), and 168 ms/mood zero-rerender relighting. |
| lever7 With 4 Overhead Fill Softboxes (8190/254/166/137 W) | baseline | `blind_opus_delta_vs_v7=0`, `stair_contrast_sigma=32.6`, `left_puddle_spill_luma=63`, `eevee_puddle_clip_pct=17`, `floor_hf_detail_ratio=0.8297` | Great GPT-2.5 materials and neutral grade, but broad fill softboxes flattened 3D relief and washed out the upper sky and sunset disk. |

**Failure Boundaries:**
- **lever8 Physical Dusk Key-to-Fill + 6 Cycles Lightgroups:** Cycles only denoises Combined by default; boosting an individual low-sample practical Lightgroup >3x (e.g., midnight noir) amplifies raw Monte Carlo noise unless each Lightgroup pass is OIDN-denoised with albedo/normal guides.
- **lever7 With 4 Overhead Fill Softboxes (8190/254/166/137 W):** Broad overhead fill area lights destroy grazing relief on displaced surfaces and force higher sun/practical wattage that clips EEVEE puddles.

**Verified Artifacts:**
- `slice-lab/step-lab/final_v8/final_v8_cycles.png`
- `slice-lab/step-lab/final_v8/final_v8_eevee.png`
- `slice-lab/step-lab/final_v8/final_v8_crops.png`
- `slice-lab/frontiers/a3_neural_relight/best_relight_50v.png`
- `slice-lab/frontiers/a3_neural_relight/lightgroup_6moods_sheet.png`
- `slice-lab/step-lab/final_v7/final_v7_cycles.png`

### Color / Grade Restraint: Neutral --no-warm-shift + GPT-2.5 PBR (final_v7) vs Global Shadow B/R Warm Split (final_v6) (`probe_2026_12_color_grade_restraint`)

- **Domain:** `color-grading-optics` | **Measured:** `2026-12-18` | **TTL:** `90` days
- **Environment:** Blender 5.3 linear Rec.709 / AgX Medium High Contrast 35mm optical finishing (1920x1080), audited by fresh-context blind Claude Opus 5.5 (xhigh) on anonymized K/L pairs.
- **Question:** Does fixing materials in-scene with neutral optical finishing outperform global shadow B/R color-split grading?
- **Routing Rule:** Fix material albedos and scene lighting ratio first, then finish with neutral --no-warm-shift tone/optics (calibration.split = 0); never mask pale or mismatched assets with global shadow warm-split band-aids.
- **Measured Verdict:** final_v7 won the blind Opus v6 sweep by +0.5 on both Cycles and EEVEE with 0 blockers, cutting mean_delta_e (21.735 -> 20.792), p90_delta_e (43.866 -> 41.627), and chroma error (11.015 -> 9.832) while keeping 0 clipped white and 0 crushed black pixels.

| Arm | Role | Key Measured Metrics | Summary |
| --- | --- | --- | --- |
| final_v7 Neutral --no-warm-shift + GPT-2.5 PBR | **winner** | `blind_opus_delta=0.5`, `blockers=0`, `calibration_split_0=0`, `finished_shadow_b_over_r=0.9341`, `white_pixels=0`, `black_pixels=0`, `mean_delta_e=20.792`, `p90_delta_e=41.627`, `mean_delta_e_chroma=9.832`, `hf_detail_ratio=0.9204`, `floor_hf_detail_ratio=0.8297` | Natural cool-neutral shadow separation with warm practical accents preserved locally, zero clipping/crush, and decisive blind win across both Cycles and EEVEE. |
| final_v6 Global Shadow B/R Warm Split | baseline | `blind_opus_delta=-0.5`, `calibration_split_0=-0.32`, `finished_shadow_b_over_r=0.7013`, `white_pixels=0`, `black_pixels=0`, `mean_delta_e=21.735`, `p90_delta_e=43.866`, `mean_delta_e_chroma=11.015`, `hf_detail_ratio=0.8763`, `floor_hf_detail_ratio=0.6961` | Global shadow split (-0.32) pushed shadow B/R down to 0.701, muddying cool wet concrete/steel shadows into an artificial sepia/amber wash. |

**Failure Boundaries:**
- **final_v7 Neutral --no-warm-shift + GPT-2.5 PBR:** Neutral finishing exposes under-detailed or mis-colored textures directly; requires real scene-level albedo/roughness calibration upfront.
- **final_v6 Global Shadow B/R Warm Split:** Global shadow tinting contaminates neutral overcast asphalt, sky reflections, and galvanized steel simultaneously, degrading perceived photorealism.

**Verified Artifacts:**
- `slice-lab/step-lab/final_v7/final_v7_cycles.png`
- `slice-lab/step-lab/final_v7/final_v7_optics_metrics.json`
- `slice-lab/step-lab/final_v7/diff_report_final_v7.json`
- `slice-lab/step-lab/final_v6/final_v6_cycles.png`
- `slice-lab/step-lab/final_v6/final_v6_optics_metrics.json`
- `slice-lab/step-lab/final_v6/diff_report_final_v6.json`

### Response-Based Craft Gate + Dual-Output Porous Wet Adaptive Surface + Lesson Compiler (Clean-Slate v4) vs Unaudited Monolithic Stage-1 Build (v2) (`probe_2026_12_council_forge_v4_porous_wet_craft_gate`)

- **Domain:** `3d-craft-workflow` | **Measured:** `2026-12-19` | **TTL:** `90` days
- **Environment:** Blender 5.3.0 (Cycles OptiX + EEVEE Next OpenGL), RTX 3060 6 GB, GPT-6.3 Astra (pi xhigh) builder, Claude Opus 5.5 (claudeAgent xhigh) fresh blind judge across Rounds 9-10.
- **Question:** Does replacing monolithic prose checklists with response-based executable craft gates (blender_craft_audit.py), white-furnace calibrated dual-output Cycles/EEVEE porous wet shaders (blender_wet_surface.py), focused 2-slice builds, and Lesson-Compiler feedback eliminate Pass-1 shortcuts and lift blind realism?
- **Routing Rule:** Use blender_wet_surface.py (16-bit depression-fill hydrology + Blender 5.3 native Adaptive Subdivision + dual target='CYCLES'/'EEVEE' Toksvig AA outputs) and gate every slice with blender_craft_audit.py --strict --render <cycles> --eevee-render <eevee> + blender_scale_audit.py --strict; compile every escaped blind-judge blocker back into priors.json/gates before re-forging.
- **Measured Verdict:** Live negative control caught 29 real shortcuts in v2; Council Forge + Lesson Compiler lifted fresh blind Opus scores from 4.5/4.0 (v2) -> 6.5/5.0 (v3) -> 7.0/6.5 (v4, READY TO SHIP, 0 blockers), slashing EEVEE deck glitter 16.4x (44.3 -> 2.7/10k px), deck MAE 17.66 -> 10.74/255, and enforcing full 20.35m paired crane rails on 3 proud 0.00m-offset H-columns in 3.73 GB peak VRAM.

| Arm | Role | Key Measured Metrics | Summary |
| --- | --- | --- | --- |
| Clean-Slate v4 (Response-Based Craft Gate + Dual Cycles/EEVEE Porous Wet Shader + Lesson Compiler) | **winner** | `blind_opus_cycles_score=7`, `blind_opus_eevee_score=6.5`, `blind_opus_blocking_defects=0`, `craft_audit_blockers=0`, `eevee_strict_glitter_10k=2.7`, `cycles_strict_glitter_10k=5.9`, `cycles_eevee_deck_mae_255=10.74`, `cycles_eevee_whole_mae_255=10.59`, `shadow_r_minus_b_cycles=0.7`, `shadow_r_minus_b_eevee=0.6`, `runway_length_m=20.35`, `ground_rail_length_m=20.34`, `column_runway_offset_m=0`, `cloth_mass_kg=0.352`, `cloth_backlight_transmittance=0.1458`, `peak_vram_gb=3.732`, `render_1080p_cycles_s=16.15`, `ocio_lut_max_err=0` | Unanimous Round 10 blind sweep with zero blocking defects and READY TO SHIP verdict; proved Pass-1 builder obedience across Slice A, Slice B, and surgical v4 forge. |
| Clean-Slate v2 (Monolithic Stage-1 Prompt Without Response-Based Craft Gate) | baseline | `blind_opus_cycles_score=4.5`, `blind_opus_eevee_score=4`, `craft_audit_blockers=29`, `cycles_eevee_whole_mae_255=14.46`, `cloth_mass_kg=350`, `cloth_backlight_transmittance=0.0005` | Locked breathable 11.9m x 26.5m clay scale, but without response-based craft gates the builder cut corners on uint8 heightmaps, mirror pools, 350kg opaque cloth, masonry-bolted crane, 1.83x stretched barriers, floating genset, and bare skyline boxes. |

**Failure Boundaries:**
- **Clean-Slate v4 (Response-Based Craft Gate + Dual Cycles/EEVEE Porous Wet Shader + Lesson Compiler):** EEVEE lacks Cycles adaptive subpixel dicing; always use dual target='CYCLES'/'EEVEE' material outputs with grazing/distance Toksvig AA and temporary simplify_subdivision_render=2 during EEVEE renders.
- **Clean-Slate v4 (Response-Based Craft Gate + Dual Cycles/EEVEE Porous Wet Shader + Lesson Compiler):** EEVEE Next Vulkan backend can intermittently drop shadows under tight 6 GB VRAM; pass --gpu-backend opengl for deterministic EEVEE renders.
- **Clean-Slate v4 (Response-Based Craft Gate + Dual Cycles/EEVEE Porous Wet Shader + Lesson Compiler):** Blender 5.3 ClothSettings.mass is per-vertex (set sigma*area/N_verts, not total kg).
- **Clean-Slate v2 (Monolithic Stage-1 Prompt Without Response-Based Craft Gate):** Monolithic 12-goal briefs without response-based executable gates invite silent shortcuts on ungated secondary assets.

**Verified Artifacts:**
- `slice-lab/clean-slate-v2/v4_delivery/final_clean_v4_cycles.png`
- `slice-lab/clean-slate-v2/v4_delivery/final_clean_v4_eevee.png`
- `slice-lab/clean-slate-v2/v4_delivery/final_clean_v4_alt.png`
- `slice-lab/clean-slate-v2/v4_delivery/final_clean_v4_crops.png`
- `slice-lab/clean-slate-v2/v4_delivery/craft_audit_1080p/craft_audit.json`
- `slice-lab/clean-slate-v2/wet_surface_proof/wet_ab_grazing.png`
- `slice-lab/clean-slate-v2/final_delivery/final_clean_v2_cycles.png`
- `slice-lab/clean-slate-v2/craft_audit_proof/clean_v2_neg_control/craft_audit.json`

### Model Role Split: Astra Craft + Fresh Blind Opus Audit + Coordinator Expert Inversion vs Single-Model Self-Graded Loop (`probe_2026_12_model_role_split_architecture`)

- **Domain:** `multi-agent-orchestration` | **Measured:** `2026-12-18` | **TTL:** `90` days
- **Environment:** Bay 04 multi-track production (Totality -> Arm A/B -> Unified v3 -> final_v6 -> final_v7): GPT-6.3 Astra via pi (high/xhigh), Claude Opus 5.5 via claudeAgent (xhigh blind), Antigravity Coordinator.
- **Question:** Does separating specialist craft, fresh-context blind auditing, and Expert Inversion orchestration beat a single self-graded model loop?
- **Routing Rule:** Route 2D/3D craft to GPT-6.3 Astra (pi), audit actual anonymized outputs via fresh-context blind Claude Opus 5.5 (claudeAgent, xhigh) with Blocking vs Nits split, and steer via Coordinator Expert Inversion; never let a builder self-certify consequential work.
- **Measured Verdict:** Role-split gauntlet caught four severe defects self-grading missed (v6 warm tint wash, WebGL v2 mushy Smart-UV bakes, Cycles 16-spp video boil, v1 cable anchor slip) and achieved clean saturation stop (+0.5 blind sweep, 0 blockers).

| Arm | Role | Key Measured Metrics | Summary |
| --- | --- | --- | --- |
| GPT-6.3 Astra (Craft) + Blind Claude Opus 5.5 (xhigh Audit) + Expert Inversion | **winner** | `major_defects_caught_by_blind_audit=4`, `final_blind_delta=0.5`, `final_blockers=0`, `saturation_stop_triggered=true` | Eliminates builder confirmation bias while preserving specialist first-principles architecture ownership and preventing infinite nit-polish churn. |
| Single-Model Self-Graded / Step-Recipe Delegation | baseline | `major_defects_caught_by_blind_audit=0`, `saturation_stop_triggered=false` | Builders systematically rationalize defects in artifacts they authored and lock into weak initial recipes (e.g., procedural BoxGeometry or Smart-UV baking). |

**Failure Boundaries:**
- **GPT-6.3 Astra (Craft) + Blind Claude Opus 5.5 (xhigh Audit) + Expert Inversion:** Blind critic loses value if builder chat history, model names, or version labels leak into the review packet.
- **GPT-6.3 Astra (Craft) + Blind Claude Opus 5.5 (xhigh Audit) + Expert Inversion:** If Blocking defects and non-blocking Nits are not strictly split, fresh critics can cause endless scope churn.
- **Single-Model Self-Graded / Step-Recipe Delegation:** High false-positive self-certification rate on visual, layout, and edge-case bugs; acceptable only for trivial one-step edits.

**Verified Artifacts:**
- `slice-lab/Compare.html`
- `slice-lab/step-lab/final_v7/blind_v6/`
- `slice-lab/step-lab/final_v7/_blind_v6_key.json`
- `Totality/lab/dusk-approach.png`

### Procedural Content-Density Dressing (BVH Wind Traps + Snapped Cables + Overhang Runoff) vs Manual Prop Dressing (`probe_2026_12_procedural_content_density_story_dress`)

- **Domain:** `3d-procedural-dressing` | **Measured:** `2026-12-18` | **TTL:** `90` days
- **Environment:** Blender 5.3 CPU BVH + OptiX 24 spp verification on Bay 04 lever8_master.blend (6,221 objects, RTX 3060 6 GB).
- **Question:** Can a reusable BVH/raycast CLI automatically close the content-density realism gap (corner clutter, snapped cables, overhang runoff) in seconds with zero floating confetti or mesh clipping?
- **Routing Rule:** Run blender_story_dress.py (--passes corner-clutter,cables,runoff --camera-frustum) after base kitbash/physics to auto-populate concave wind-trap micro-clutter, surface-snapped cables with wall clips, and overhang-raycast rain/rust streaks in <20s instead of manual hand-placing.
- **Measured Verdict:** Dressed a 6,221-object scene in 18.86s CPU: 260 low-chroma micro-clutter pieces in real concave dihedral wind traps (0.0005 mm max floor gap, 0 clips), 4 floor/wall-snapped cables + 8 3D wall saddle-clips (0.0 mm endpoint slip), 52,702 overhang-raycast runoff vertices from 25 real overhangs, 0 lint blockers, 4.30 GB peak VRAM, 8/8 unit tests passed.

| Arm | Role | Key Measured Metrics | Summary |
| --- | --- | --- | --- |
| blender_story_dress.py (Unified BVH Wind-Trap Clutter + Snapped Cables + Overhang Runoff) | **winner** | `cpu_dress_s_6221_objs=18.86`, `clutter_pieces=260`, `max_floor_gap_mm=0.0005`, `obstacle_clips=0`, `snapped_cables=4`, `wall_saddle_clips=8`, `cable_endpoint_slip_mm=0`, `overhang_runoff_verts=52702`, `peak_vram_gb=4.303`, `lint_blockers=0`, `unit_tests_passed=8` | Fast, non-destructive, scene-agnostic BVH storytelling pass grounded strictly on physical geometry with zero floating confetti. |
| Manual Hand-Placing / Uniform Noise Scatter | baseline | `reusability=0` | Manual dressing does not scale across scenes; uniform scatter puts confetti in open lanes and uniform grime on bare overhangs. |

**Failure Boundaries:**
- **blender_story_dress.py (Unified BVH Wind-Trap Clutter + Snapped Cables + Overhang Runoff):** Always inspect native 1:1 ROIs on first pass: coarse cable endpoints may need exact mesh-port coordinates, and smooth grit mounds read fake unless replaced by low-profile 5-11 mm angular crushed-stone aprons.
- **blender_story_dress.py (Unified BVH Wind-Trap Clutter + Snapped Cables + Overhang Runoff):** Automatically split shared facade mesh datablocks before painting story_runoff_mask so distant instanced skyline copies stay unaffected.
- **Manual Hand-Placing / Uniform Noise Scatter:** Uniform surface scatter fails blind realism audits immediately (confetti tell).

**Verified Artifacts:**
- `slice-lab/frontiers/a4_content_density/proof_before_after.png`
- `slice-lab/frontiers/a4_content_density/roi_clutter_barriers.png`
- `slice-lab/frontiers/a4_content_density/roi_cables_gen_tripod.png`
- `slice-lab/frontiers/a4_content_density/roi_runoff_wall_ac.png`
- `slice-lab/frontiers/a4_content_density/audit.json`

### Stage-0 Spatial Scale Gate + Offline .cube LUT Distillation (Clean-Slate v2) vs Legacy Iterative Patching (v8) (`probe_2026_12_stage0_scale_gate_and_lut_distill`)

- **Domain:** `3d-environment-architecture` | **Measured:** `2026-12-18` | **TTL:** `90` days
- **Environment:** Blender 5.3 (RTX 3060 6 GB), blender_scale_audit.py --strict, distill_look_to_engine.py --no-warm-shift (33^3 Adobe .cube), fresh blind Claude Opus 5.5 (xhigh) Round 8 head-to-head (A vs B).
- **Question:** Does enforcing a Stage-0 executable clay scale/breathability gate + focal-LOD budgeting + offline .cube LUT distillation beat 8 rounds of lookdev patching on a cramped layout?
- **Routing Rule:** ALWAYS pass blender_scale_audit.py --strict --clay-proof (width/depth/clear lane/facade/crane span/sky breathing with 1.75 m mannequins) in bare clay BEFORE starting texturing or lighting, concentrate hero LOD on the top focal silhouettes, and distill target grading into native engine lamp multipliers + a 33^3 neutral .cube LUT instead of a heavy runtime neural filter.
- **Measured Verdict:** In 1 clean-slate pass, Stage-0 gated clean_v2 won Blind Opus v8 (0 blockers) over the 8-round legacy final_v8 on spatial scale (11.93m vs 6.30m width, 8.01m vs 3.92m lane, 6.25m vs 1.76m bottleneck, 20.3% vs 9.6% open sky), heavy-duty crane + cab + altitude feel, and cool-neutral lighting — while cutting 1080p Cycles render time 3.8x (16.0s vs 60.4s) and peak VRAM 38% (2.95 vs 4.78 GB), with 0.000000 OCIO .cube LUT error and ClipW 4699->0.

| Arm | Role | Key Measured Metrics | Summary |
| --- | --- | --- | --- |
| Clean-Slate v2 (Stage-0 Scale Gate + Focal Crane LOD + Neutral .cube LUT) | **winner** | `corridor_width_m=11.93`, `walkable_lane_median_m=8.01`, `walkable_bottleneck_m=6.25`, `crane_span_m=13.39`, `crane_clearance_m=6.64`, `open_sky_pct=20.29`, `hero_1080p_cycles_s=16.03`, `peak_vram_gb=2.945`, `lut_ocio_max_err=0`, `lut_neutral_rb_drift=0`, `blind_v8_blockers=0` | Unmistakable high-rise walkable rooftop feel, true heavy-duty 20-ton crane + glazed cab + cloth-sim fence rag, 3.8x faster renders, and 38% lower VRAM in a single Stage-1 pass. |
| Legacy final_v8 (8 Rounds Lookdev on Unvalidated 6.3 m Layout) | baseline | `corridor_width_m=6.305`, `walkable_lane_median_m=3.92`, `walkable_bottleneck_m=1.76`, `crane_span_m=7.75`, `crane_clearance_m=4.94`, `open_sky_pct=9.57`, `hero_1080p_cycles_s=60.35`, `peak_vram_gb=4.779` | Superior 1:1 brick/barrier/shutter micro-surfaces after 8 rounds, but failed Stage-0 scale gate (4 blockers) and could never escape its cramped alley feel. |

**Failure Boundaries:**
- **Clean-Slate v2 (Stage-0 Scale Gate + Focal Crane LOD + Neutral .cube LUT):** First-pass clean-slate builds still need high-LOD 1:1 surface assets (chipped barriers, proper brick scale, windowed mid-rise skyline donors) on Stage 2 to match multi-pass 1:1 micro-surface realism.
- **Clean-Slate v2 (Stage-0 Scale Gate + Focal Crane LOD + Neutral .cube LUT):** Always check cloth-sim fence rag opacity/sag at 1:1 so it does not read as stiff opaque leather.
- **Legacy final_v8 (8 Rounds Lookdev on Unvalidated 6.3 m Layout):** No amount of downstream shader or lighting iteration fixes a half-scale layout once baked in on Pass 1.

**Verified Artifacts:**
- `slice-lab/clean-slate-v2/stage0_clay/scale_audit/scale_proof_sheet.png`
- `slice-lab/clean-slate-v2/final_delivery/final_clean_v2_cycles.png`
- `slice-lab/clean-slate-v2/final_delivery/final_clean_v2_eevee.png`
- `slice-lab/clean-slate-v2/final_delivery/final_clean_v2_alt.png`
- `slice-lab/clean-slate-v2/final_delivery/distilled_lut/distilled_look.cube`
- `slice-lab/clean-slate-v2/final_delivery/distilled_lut/lut_preview_ab.png`
- `slice-lab/clean-slate-v2/scale_audit_proof/lever8_baseline/scale_proof_sheet.png`
- `slice-lab/step-lab/final_v8/final_v8_cycles.png`

### Video Temporal Stability & Speed (RTX 3060 6 GB): Vulkan EEVEE Next 32-48 spp vs Cycles OptiX 16 spp vs Cycles OIDN 64 spp (`probe_2026_12_video_temporal_stability_rtx3060`)

- **Domain:** `3d-video-rendering` | **Measured:** `2026-12-18` | **TTL:** `90` days
- **Environment:** NVIDIA RTX 3060 6 GB VRAM, Blender 5.3.0, 36 frames @ 1280x720 24 fps, lever6_master.blend (immutable SHA-256 a2f9b1e3...), overlapped linear 35mm optical finishing.
- **Question:** Which Blender 5.3 renderer delivers temporal stability and fast turnaround for motion shots on a 6 GB RTX 3060 without denoiser boil?
- **Routing Rule:** Use Vulkan EEVEE Next (32-48 spp, 512 MiB shadow pool, raytracing on) for animated shots and fast inner-loop lookdev checks on 6 GB GPUs; reserve Cycles OIDN (64+ spp) for hero stills and UV2 GI lightmap baking; never ship low-sample (16 spp) Cycles OptiX video.
- **Measured Verdict:** Vulkan EEVEE Next 32 spp cut 36-frame pipeline wall time 2.64x (255.2 s vs 674.8 s), reduced temporal boil ~2.9x (mean_compensated_mad=0.002456, min highpass corr 0.8723 vs 0.2686), kept 0 shadow-buffer warnings, and matched Cycles hero stills within 10.8/255 MAE.

| Arm | Role | Key Measured Metrics | Summary |
| --- | --- | --- | --- |
| Vulkan EEVEE Next (32-48 spp + Raytracing) | **winner** | `samples=32`, `blender_render_s_36f=227.21`, `total_pipeline_s_36f=255.2`, `sec_per_frame=6.31`, `mean_frame_mad=0.009937`, `mean_compensated_mad=0.002456`, `max_compensated_mad=0.002968`, `smoothness_ratio=0.737`, `min_highpass_corr=0.8723`, `shadow_buffer_warnings=0`, `max_cable_end_slip_mm=0`, `still_mae_vs_cycles_255=10.8` | Zero-boil temporal stability, 2.64x faster than Cycles 16 spp, 0.00000 mm pinned cable anchor slip, and near-Cycles still parity (10.8/255 MAE). |
| Cycles OptiX (16 spp + Denoiser) | rejected_for_video | `samples=16`, `blender_render_s_36f=613.89`, `total_pipeline_s_36f=674.77`, `sec_per_frame=17.05`, `mean_frame_mad=0.020792`, `smoothness_ratio=1.315`, `min_highpass_corr=0.2686` | 2.64x slower than EEVEE Next while suffering severe per-frame OptiX denoiser swimming/boil (highpass consecutive correlation collapsing to 0.2686). |
| Cycles OIDN (64+ spp) | hero_still_reference | `samples=64`, `hero_still_white_pixels=0`, `hero_still_black_pixels=0`, `estimated_36f_minutes_rtx3060_6gb=41` | Gold-standard path-traced GI and contact shadows for hero 1080p stills and UV2 lightmap baking, but ~4x slower than 16-spp Cycles for multi-second sequences on 6 GB VRAM. |

**Failure Boundaries:**
- **Vulkan EEVEE Next (32-48 spp + Raytracing):** Requires shadow_pool_size='512' and shadow_resolution_scale=0.4 on 6 GB VRAM to prevent shadow-buffer exhaustion warnings.
- **Vulkan EEVEE Next (32-48 spp + Raytracing):** Slightly softer multi-bounce GI contact shadows than 64+ spp Cycles on hero stills (use Cycles OIDN for final stills and lightmaps).
- **Cycles OptiX (16 spp + Denoiser):** 16 spp is far below the temporal stability floor for OptiX denoising on dark wet/specular scenes; produces distracting shimmer in motion.
- **Cycles OIDN (64+ spp):** Impractical for rapid animated shot iteration on RTX 3060 6 GB (>40 min per 1.5 s shot); reserve for hero stills, off-axis proofs, and GI lightmaps.

**Verified Artifacts:**
- `slice-lab/step-lab/lever8_motion_physics/bay04_shot_v2/motion_audit.json`
- `slice-lab/step-lab/lever8_motion_physics/bay04_shot_v2/shot_v2.mp4`
- `slice-lab/step-lab/lever8_motion_physics/bay04_shot_v2/motion_strip.png`
- `slice-lab/step-lab/final_v7/final_v7_eevee.png`
- `slice-lab/step-lab/lever8_motion_physics/bay04_shot/motion_audit.json`
- `slice-lab/step-lab/lever8_motion_physics/bay04_shot/shot.mp4`
- `slice-lab/step-lab/final_v7/final_v7_cycles.png`
- `slice-lab/step-lab/final_v7/final_v7_optics_metrics.json`

### Browser 3D Next-Gen Backend: Native Chrome WebGPU + TSL (SSR/GTAO/Bloom/Particles) vs WebGL2 Planar (`probe_2026_12_webgpu_tsl_vs_webgl2`)

- **Domain:** `web-3d-rendering` | **Measured:** `2026-12-18` | **TTL:** `90` days
- **Environment:** Windows Chrome headless/CDP (--enable-unsafe-webgpu), NVIDIA RTX 3060 6 GB (AMPERE), Three.js 0.187.0 WebGPURenderer + TSL vs WebGLRenderer on Bay 04 (3.40M tris, 32 UV2 GI lightmaps).
- **Question:** Does Three.js 0.187.0 WebGPURenderer + TSL (SSR, GTAO, Bloom, GPU particles) beat WebGL2 in startup speed, visual scope, and frame rate on a desktop RTX GPU?
- **Routing Rule:** Target Three.js WebGPURenderer + TSL (with automatic WebGL2 fallback) when full-scene SSR, GTAO, GPU particles, and fast WGSL cold-start matter; keep WebGL2 planar reflection viewer when maximum universal browser compatibility is required.
- **Measured Verdict:** Native Chrome WebGPU hit 111-118 FPS uncontended (matching/beating WebGL2 Alt 104 FPS) while adding full-scene TSL SSR (7.67/255 puddle delta), edge-preserving GTAO, pinpoint bloom (sky-masked), 720-particle GPU atmosphere, 3D HRTF procedural Web Audio, and 3.4x faster cold load (18s vs 62s) with 0 console errors.

| Arm | Role | Key Measured Metrics | Summary |
| --- | --- | --- | --- |
| WebGPURenderer + TSL (SSR + GTAO + Bloom + GPU Atmo + HRTF Audio) | **winner** | `uncontended_alt_fps=111`, `uncontended_hero_ssr_off_fps=118`, `cold_load_s=18`, `draw_calls=217`, `ssr_puddle_mean_delta_255=7.674`, `gtao_mean_delta_255=1.233`, `console_errors=0`, `hrtf_dsp_passed=true` | True full-scene reflections across all wet/metallic surfaces, contact GTAO, 3.4x faster WGSL startup, and zero-asset 3D spatial audio. |
| WebGL2 v3 (Tiling UV0 + UV2 GI + Single Planar Mirror) | fallback | `hero_fps=120`, `alt_fps=104`, `cold_load_s=62`, `draw_calls=196`, `console_errors=0` | Rock-solid universal fallback with crisp planar ground reflections, but slower shader startup and single-plane reflection limit. |

**Failure Boundaries:**
- **WebGPURenderer + TSL (SSR + GTAO + Bloom + GPU Atmo + HRTF Audio):** In headless Chrome CDP, set Emulation.setDeviceMetricsOverride before Page.navigate or WebGPURenderer.init() can race swapchain resize.
- **WebGPURenderer + TSL (SSR + GTAO + Bloom + GPU Atmo + HRTF Audio):** Mask background depth out of TSL BloomNode so HDR horizon sky never washes foreground silhouettes.
- **WebGL2 v3 (Tiling UV0 + UV2 GI + Single Planar Mirror):** Planar reflection only mirrors a single flat floor plane (misses vertical wet walls/barrels/shutter slats) and lacks native GPU compute.

**Verified Artifacts:**
- `slice-lab/frontiers/a2_webgpu_audio/webgpu_audit.json`
- `slice-lab/frontiers/a2_webgpu_audio/bay04_webgpu_hero.png`
- `slice-lab/frontiers/a2_webgpu_audio/bay04_webgpu_alt.png`
- `slice-lab/frontiers/a2_webgpu_audio/viewer/index.html`
- `slice-lab/frontiers/a2_webgpu_audio/viewer/soundscape.js`
- `slice-lab/step-lab/lever7_web_export/bay04_web_v3_webgl2.png`
