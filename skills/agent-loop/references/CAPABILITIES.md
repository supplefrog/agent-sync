<!-- AUTO-GENERATED from capabilities-ledger.json via scripts/capability_probe.py render-md. DO NOT HAND-EDIT. -->

# Empirical Capabilities Ledger (`agent-loop`)

Single source of truth for measured 2026 tool, renderer, pipeline, and model routing decisions.
Update via `python -B skills/agent-loop/scripts/capability_probe.py record ... --render-md` and verify freshness via `stale-check`.

## Routing Cheat Sheet (Active Empirical Probes)

| Domain | Probe ID | Measured | TTL | Winning Arm | Actionable Routing Rule |
| --- | --- | --- | --- | --- | --- |
| 3d-asset-synthesis | `probe_2026_12_3d_multiview_pbr_synth` | 2026-12-18 | 90d | ChatGPT Images / GPT Images 2.5 | Use ChatGPT Images 2.6 in the signed-in T3 side browser for multi-view references and PBR plates. Use Nano Banana 3 only with user approval or when ChatGPT is unavailable or gated. |
| 3d-gaussian-splatting | `probe_2026_12_3dgs_mesh_hybrid_and_multiview` | 2026-12-18 | 60d | @sparkjsdev/spark 2.4.0 + .spz Mesh+3DGS Hybrid | Use @sparkjsdev/spark (>=2.4.0) with .spz compression for Three.js Mesh+3DGS hybrids (ideal for distant skylines/backdrops with PBR foreground meshes); set HF_TOKEN before calling zero-a10g Spaces (HunyuanWorld-Mirror, Depth-Anything-3, VGGT-Omega, FLUX.2-klein-relight-brush, LBM_relighting), or use apple/ml-sharp and IC-Light v1 locally on 6 GB VRAM. |
| audio-sound-design | `probe_2026_12_audio_craft_zero_install_hybrid` | 2026-12-20 | 90d | audio-craft Hybrid (NumPy WOLA + FFmpeg Rubberband + Adaptive Phrase Pool + Blind WAV Audit) | Use audio-craft (audio_engine.py + audio_audit.py --strict + fresh blind WAV listening): pure DSP for continuous WOLA occlusion, room/cavity IRs, synths, and dry rigid/hollow impacts (7.0-7.5/10), and manifest-verified dry/CC0 recordings + DSP for biological heartbeat (8.5/10), wet/mushy foley (8.5/10), GI borborygmi, and human vocals/breath (7.5-8.5/10). |
| web-3d-rendering | `probe_2026_12_browser_3d_webgl2_architecture` | 2026-12-18 | 90d | v3 Tiling UV0 2K PBR + UV2 Cycles GI + Planar HDR | Export complex architectural/industrial WebGL2 scenes using tiling 2K UV0 PBR + 8x anisotropy + baked UV2 Cycles GI lightmaps + half-res HDR planar wet reflections; never collapse multi-meter architecture into unique 128-512 px Smart-UV bakes. |
| color-grading-optics | `probe_2026_12_color_grade_restraint` | 2026-12-18 | 90d | final_v7 Neutral --no-warm-shift + GPT-2.5 PBR | Fix material albedos and scene lighting ratio first, then finish with neutral --no-warm-shift tone/optics (calibration.split = 0); never mask pale or mismatched assets with global shadow warm-split band-aids. |
| frontend-ui | `probe_2026_12_frontend_v11_two_basin_gpu_probe` | 2026-12-20 | 90d | v11/v12 Two-Basin Exile + Engine-As-Tool + 7-Panel GPU Probe | Route Mode A apps/showcases via frontend-ui-engineering (skip engineering-craft.md, exile Basin 1 static printmaker + Basin 2 mystic/ocean voids, tie WebGL2/physics to product work), gate with scripts/ui_live_probe.cjs --strict --require-interactive, and iterate via fresh-context xhigh blind critique (council for multi-concept/milestones). |
| multi-agent-orchestration | `probe_2026_12_model_role_split_architecture` | 2026-12-18 | 90d | GPT-6.3 Astra (Craft) + Blind Claude Opus 5.5 (xhigh Audit) + Expert Inversion | Route 2D/3D craft to GPT-6.3 Astra (pi), audit actual anonymized outputs via fresh-context blind Claude Opus 5.5 (claudeAgent, xhigh) with Blocking vs Nits split, and steer via Coordinator Expert Inversion; never let a builder self-certify consequential work. |
| 3d-environment-architecture | `probe_2026_12_ref_calibrated_choreography_lock` | 2026-12-19 | 90d | Anchor-Calibrated ref2layout + choreography_check (Candidate B) | Lock Stage-0 clay space directly from the reference plate via ref2layout.py --anchor + choreography_check.py --strict + blender_scale_audit.py --from-ref instead of hardcoded room presets; separate fixed world geometry from camera focal/dolly choreography. |
| 3d-craft-workflow | `probe_2026_12_v7_lean_realscan_pbr_and_hazy_lighting` | 2026-12-19 | 90d | v7 Lean Real-Scan PBR + Adaptive Disp + Weather-Matched HDRI (64 spp) | Use lean 10-25 node real-scanned 2K-4K PBR shaders (frequency-split Cycles adaptive 16-bit displacement + mipmapped tangent NormalMap on lightweight base meshes), match SUN.angle to atmospheric haze (4-12 deg hazy/cloudy vs 0.53 deg clear) with real HDRI/Nishita sky (zero pasted sun discs), and gate via craft_audit (shading,lighting,crispness,signage) + ref_diff radiometry. |
| 3d-video-rendering | `probe_2026_12_video_temporal_stability_rtx3060` | 2026-12-18 | 90d | Vulkan EEVEE Next (32-48 spp + Raytracing) | Use Vulkan EEVEE Next (32-48 spp, 512 MiB shadow pool, raytracing on) for animated shots and fast inner-loop lookdev checks on 6 GB GPUs; reserve Cycles OIDN (64+ spp) for hero stills and UV2 GI lightmap baking; never ship low-sample (16 spp) Cycles OptiX video. |
| web-3d-rendering | `probe_2026_12_webgpu_tsl_vs_webgl2` | 2026-12-18 | 90d | WebGPURenderer + TSL (SSR + GTAO + Bloom + GPU Atmo + HRTF Audio) | Target Three.js WebGPURenderer + TSL (with automatic WebGL2 fallback) when full-scene SSR, GTAO, GPU particles, and fast WGSL cold-start matter; keep WebGL2 planar reflection viewer when maximum universal browser compatibility is required. |

## Detailed Empirical Benchmarks

### 3D Multi-View & Gritty PBR Synthesis: GPT Images 2.5 vs Nano Banana 3 (`probe_2026_12_3d_multiview_pbr_synth`)

- **Domain:** `3d-asset-synthesis` | **Measured:** `2026-12-18` | **TTL:** `90` days
- **Environment:** Bay 04 lookdev benchmark (2026-12-18); signed-in ChatGPT Images (GPT Images 2.5) via T3 side browser vs Antigravity image-generator (Nano Banana 3), converted to 5-map PBR stacks via blender_img2pbr.py and integrated into lever7_master.blend.
- **Question:** Which image synthesis model produces superior 3D multi-view consistency and weathered, orthographic PBR texture plates for photoreal industrial lookdev?
- **Routing Rule:** Use ChatGPT Images 2.6 in the signed-in T3 side browser for multi-view references and PBR plates. Use Nano Banana 3 only with user approval or when ChatGPT is unavailable or gated.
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

### Zero-Install Audio Craft (NumPy WOLA Occlusion + FFmpeg Rubberband + Manifest CC0 Hybrid + Blind WAV Audit) vs Procedural-Only DSP (`probe_2026_12_audio_craft_zero_install_hybrid`)

- **Domain:** `audio-sound-design` | **Measured:** `2026-12-20` | **TTL:** `90` days
- **Environment:** Windows 11, Python 3.12, NumPy 2.4.3, system FFmpeg (built-in rubberband/afir/loudnorm), Playwright Chromium Web Audio, fresh-context blind WAV listeners (Antigravity Gemini Neon xhigh).
- **Question:** Where does zero-install procedural DSP succeed vs. hit a hard realism ceiling across biological, hardness-to-mushy, vocal, and continuous-occlusion sound design, and does a unified NumPy/FFmpeg hybrid toolkit + blind WAV audit deliver production-ready results under 1 second?
- **Routing Rule:** Use audio-craft (audio_engine.py + audio_audit.py --strict + fresh blind WAV listening): pure DSP for continuous WOLA occlusion, room/cavity IRs, synths, and dry rigid/hollow impacts (7.0-7.5/10), and manifest-verified dry/CC0 recordings + DSP for biological heartbeat (8.5/10), wet/mushy foley (8.5/10), GI borborygmi, and human vocals/breath (7.5-8.5/10).
- **Measured Verdict:** Continuous 75%-overlap Hann^2 WOLA occlusion cut sideband artifacts by 54-56 dB vs static switching and rendered in 376-971 ms per clip with 0 clips/cutoffs; hybrid CC0 + DSP lifted blind-listening scores from 5.5 -> 8.5 (heartbeat), 3.5 -> 8.5 (wet mushy), and 2.5 -> 7.5-8.5 (vocals + multi-take occlusion) while confirming procedural modal DSP holds 7.0-7.5/10 on rigid steel/wood.

| Arm | Role | Key Measured Metrics | Summary |
| --- | --- | --- | --- |
| audio-craft Hybrid (NumPy WOLA + FFmpeg Rubberband + Adaptive Phrase Pool + Blind WAV Audit) | **winner** | `heartbeat_realism=8.5`, `heartbeat_occlusion=8.5`, `wet_mushy_realism=8.5`, `vocal_occlusion_cleanliness=8`, `vocal_realism_multitake=7.5`, `gi_occlusion_cleanliness=8`, `render_ms_max=971`, `abrupt_cutoffs=0`, `clipped_samples=0`, `sideband_reduction_db=55` | Zero-install pure-NumPy WOLA occlusion + FFmpeg rubberband formant-preserving resampling + adaptive room-floor phrase pools + audio_audit.py strict gate delivers 7.5-8.5/10 blind-verified biological, wet, and vocal occlusion clips in under 1 second each. |
| Pure Procedural DSP Baseline (No Recordings) | baseline | `heartbeat_realism=5.5`, `wet_mushy_realism=3.5`, `gi_realism=3.5`, `vocal_realism=2.5`, `rigid_steel_realism=7.5`, `hollow_wood_realism=7` | Strong for linear modal rigid/hollow impacts (7.0-7.5/10) and continuous occlusion math (8.5/10), but hits a hard physical realism ceiling on wet viscous cavitation (3.5/10), GI gurgles (3.5/10), and human vocal tracts (2.5/10). |

**Failure Boundaries:**
- **audio-craft Hybrid (NumPy WOLA + FFmpeg Rubberband + Adaptive Phrase Pool + Blind WAV Audit):** Do not over-filter generic exterior slime recordings to fake solo GI borborygmi (peaks ~6.0-6.5/10; use dedicated CC0 stomach-growl source recordings for 8.5+ solo GI).
- **audio-craft Hybrid (NumPy WOLA + FFmpeg Rubberband + Adaptive Phrase Pool + Blind WAV Audit):** Keep internal visceral diffusion tightly correlated (stereo_corr >= 0.94, stereoWidth <= 18%) so body cavities never read as wide underwater stereo, and match occlusion sweep band to source bandwidth (low_band for sub-350 Hz heartbeats).
- **Pure Procedural DSP Baseline (No Recordings):** Formant filter banks and swept noise/bubbles cannot match field-grade human vocals or wet organic cavitation.

**Verified Artifacts:**
- `skills/audio-craft/SKILL.md`
- `skills/audio-craft/scripts/audio_engine.py`
- `skills/audio-craft/scripts/audio_audit.py`
- `tests/test_audio_craft.py`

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

### Frontend UI Engineering: Two-Basin Exile + Functional Engine-As-Tool + 7-Panel Live GPU Probe (v11/v12) vs Compliance-Heavy Baseline (v10) (`probe_2026_12_frontend_v11_two_basin_gpu_probe`)

- **Domain:** `frontend-ui` | **Measured:** `2026-12-20` | **TTL:** `90` days
- **Environment:** Pi GPT-6.3 Astra (xhigh) on unseen flagship app & tactile instrument prompts; zero-Astra external blind jury (Opus 5.5 xhigh + fresh Neon xhigh) + hardware-GPU Chromium 7-panel live probe.
- **Question:** Does exiling both static-printmaker and decorative-void basins while enforcing functional WebGL2/physics craft and hardware-GPU 7-panel inspection + fresh blind critique outperform v10 compliance-heavy guidance?
- **Routing Rule:** Route Mode A apps/showcases via frontend-ui-engineering (skip engineering-craft.md, exile Basin 1 static printmaker + Basin 2 mystic/ocean voids, tie WebGL2/physics to product work), gate with scripts/ui_live_probe.cjs --strict --require-interactive, and iterate via fresh-context xhigh blind critique (council for multi-concept/milestones).

| Arm | Role | Key Measured Metrics | Summary |
| --- | --- | --- | --- |
| v11/v12 Two-Basin Exile + Engine-As-Tool + 7-Panel GPU Probe | **winner** | `unseen_blind_mean=8.75`, `unseen_blocking_count=0`, `unseen_fps=145`, `webgl2_physics_adoption_pct=100`, `edge_p2_lift_max=2.6` | Unlocks 145 FPS real-time WebGL2/physics craft and daily-usable workspace density at standard xhigh without self-grading blind spots. |
| v10 Compliance-Heavy Baseline | baseline | `unseen_blind_mean=7.1`, `unseen_blocking_count=5`, `webgl2_physics_adoption_pct=0` | Loaded all 4 files upfront and collapsed back into Basin 1 cream printmaker or static FigJam ocean moodboard with 0 WebGL2/physics and 5 blocking interaction defects. |

**Failure Boundaries:**
- **v11/v12 Two-Basin Exile + Engine-As-Tool + 7-Panel GPU Probe:** Never self-certify Pass 1: builders self-rate +0.6 to +2.2 too high and miss dead drags, 1:1 shader aliasing, and invented filler.
- **v11/v12 Two-Basin Exile + Engine-As-Tool + 7-Panel GPU Probe:** Do not load engineering-craft.md on Mode A expressive/flagship builds; preserve incumbent styling strictly on Mode C repairs.
- **v10 Compliance-Heavy Baseline:** Upfront compliance boilerplate triggers template/printmaker regression and wastes context budget on Mode A builds.

**Verified Artifacts:**
- `evals/frontend-ui-engineering/results.md`
- `skills/frontend-ui-engineering/scripts/ui_live_probe.cjs`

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

### Reference-Calibrated 3D Space & Choreography Lock vs Hardcoded Scene Presets (`probe_2026_12_ref_calibrated_choreography_lock`)

- **Domain:** `3d-environment-architecture` | **Measured:** `2026-12-19` | **TTL:** `90` days
- **Environment:** Blender 5.3 + RTX 3060 6 GB + Depth-Anything-V2-Metric-Outdoor (CUDA) on Bay 04 rooftop reference plate (1672x941).
- **Question:** Does calibrating 3D metric space from the reference plate (ref2layout --anchor + choreography_check + scale_audit --from-ref) outperform hardcoded room-size presets?
- **Routing Rule:** Lock Stage-0 clay space directly from the reference plate via ref2layout.py --anchor + choreography_check.py --strict + blender_scale_audit.py --from-ref instead of hardcoded room presets; separate fixed world geometry from camera focal/dolly choreography.

| Arm | Role | Key Measured Metrics | Summary |
| --- | --- | --- | --- |
| Anchor-Calibrated ref2layout + choreography_check (Candidate B) | **winner** | `depth_rank_corr=0.942`, `inv_depth_mae=0.103`, `horizon_delta_norm=0.037`, `mean_landmark_error_pp=2.71`, `choreo_blockers=0` | Matches reference perspective, horizon, foreground wings, and distant skyline scale without cramping the walkable 10.05m x 32.40m deck. |
| Hardcoded rooftop-courtyard Preset (v6 Baseline) | baseline | `depth_rank_corr=0.833`, `inv_depth_mae=0.126`, `horizon_delta_norm=0.14`, `mean_landmark_error_pp=11.01`, `choreo_blockers=2` | Hardcoded width/sky preset blew out lateral framing, pitched the horizon down 14% of frame height, and lost reference choreography. |

**Failure Boundaries:**
- **Anchor-Calibrated ref2layout + choreography_check (Candidate B):** Uncalibrated monocular depth drifts 2-3x in absolute meters unless at least one known-height --anchor or --eye-height is supplied.
- **Anchor-Calibrated ref2layout + choreography_check (Candidate B):** AI concept plates often contain non-rigid local vanishing points; treat ref2layout as a calibrated metric anchor, not a rigid photogrammetry scan.
- **Hardcoded rooftop-courtyard Preset (v6 Baseline):** Hardcoded room presets overfit to one scene and actively fight references with different aspect/corridor ratios.

**Verified Artifacts:**
- `slice-lab/ref2layout_calibrated/plan_from_ref.png`
- `slice-lab/clean-slate-v2/v7_choreography_study/compare_hero_candidates.png`
- `slice-lab/clean-slate-v2/v6_delivery/final_clean_v6_cycles.png`

### Lean Real-Scan PBR + Adaptive Tessellation + Weather-Matched Lighting vs Procedural Node-Soup Shaders (`probe_2026_12_v7_lean_realscan_pbr_and_hazy_lighting`)

- **Domain:** `3d-craft-workflow` | **Measured:** `2026-12-19` | **TTL:** `90` days
- **Environment:** Blender 5.3 Cycles OptiX (RTX 3060 6 GB, 1280x720) on Bay 04 Candidate B (identical 2,378-quad deck mesh & camera).
- **Question:** Does replacing sprawling procedural node-soup shaders and desert-hard lighting with lean 14-19 node real-scanned PBR + adaptive displacement + weather-matched HDRI/sun improve realism while cutting render cost?
- **Routing Rule:** Use lean 10-25 node real-scanned 2K-4K PBR shaders (frequency-split Cycles adaptive 16-bit displacement + mipmapped tangent NormalMap on lightweight base meshes), match SUN.angle to atmospheric haze (4-12 deg hazy/cloudy vs 0.53 deg clear) with real HDRI/Nishita sky (zero pasted sun discs), and gate via craft_audit (shading,lighting,crispness,signage) + ref_diff radiometry.

| Arm | Role | Key Measured Metrics | Summary |
| --- | --- | --- | --- |
| v7 Lean Real-Scan PBR + Adaptive Disp + Weather-Matched HDRI (64 spp) | **winner** | `deck_base_quads=2378`, `deck_total_nodes=19`, `crane_total_nodes=14`, `shadow_br=0.6664`, `crispness_vs_ref=0.999`, `crispness_vs_v8=1.124`, `render_s_64spp=10.537`, `craft_blockers=0`, `radiometry_findings=0` | Eliminated Swiss-cheese crane cutouts, mercury puddle blobs, cold shadows, and pasted sun disc while delivering 4x sample throughput at lower file size (342 MB vs 409 MB). |
| Old Procedural Hydrology & Noise-Cutout Stack (B Before, 16 spp) | baseline | `deck_base_quads=2378`, `deck_total_nodes=261`, `crane_total_nodes=95`, `shadow_br=0.9904`, `crispness_vs_ref=0.88`, `crispness_vs_v8=0.99`, `render_s_16spp=10.773`, `craft_blockers=31`, `radiometry_findings=3` | 261-node procedural road + 95-node cheese crane + 0.89 deg desert sun + cold fills caused cartoon puddles, isotropic noise cutouts, and +50% cold shadows. |

**Failure Boundaries:**
- **v7 Lean Real-Scan PBR + Adaptive Disp + Weather-Matched HDRI (64 spp):** Keep unrequested text/stencils stripped from reused assets unless clearly present in the reference or brief.
- **v7 Lean Real-Scan PBR + Adaptive Disp + Weather-Matched HDRI (64 spp):** Avoid overly uniform damp roughness on foreground aprons when the reference mixes matte dry patches with localized puddles.
- **Old Procedural Hydrology & Noise-Cutout Stack (B Before, 16 spp):** Sharp procedural noise cutouts game Sobel sharpness metrics while looking synthetic at 1:1.
- **Old Procedural Hydrology & Noise-Cutout Stack (B Before, 16 spp):** Do not default to blender_wet_surface.py 200-node stacks or <=1 deg sun angles on hazy/cloudy scenes.

**Verified Artifacts:**
- `slice-lab/clean-slate-v2/v7_skill_proof/compare_before_after_ref.png`
- `slice-lab/clean-slate-v2/v7_skill_proof/compare_1to1_crops.png`
- `slice-lab/clean-slate-v2/v7_skill_proof/proof_metrics.json`
- `slice-lab/clean-slate-v2/v7_choreography_study/B_Hero.png`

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

## Archived Probes

- `probe_2026_12_champion_fusion_v6_frequency_split_crispness` (2026-12-19): Champion-Preserving Fusion + Frequency-Split Micro-Normal + Broad-Wet EEVEE (v6) vs Clean-Slate Rewrite (v4) & Cramped Legacy Champion (v8)
- `probe_2026_12_cinematography_lightgroup_relight` (2026-12-18): Cinematography Key-to-Fill Overhaul & Sub-Second Multi-Lightgroup Relighting (v8 vs v7)
- `probe_2026_12_council_forge_v4_porous_wet_craft_gate` (2026-12-19): Response-Based Craft Gate + Dual-Output Porous Wet Adaptive Surface + Lesson Compiler (Clean-Slate v4) vs Unaudited Monolithic Stage-1 Build (v2)
- `probe_2026_12_procedural_content_density_story_dress` (2026-12-18): Procedural Content-Density Dressing (BVH Wind Traps + Snapped Cables + Overhang Runoff) vs Manual Prop Dressing
- `probe_2026_12_stage0_scale_gate_and_lut_distill` (2026-12-18): Stage-0 Spatial Scale Gate + Offline .cube LUT Distillation (Clean-Slate v2) vs Legacy Iterative Patching (v8)
