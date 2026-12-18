<!-- AUTO-GENERATED from capabilities-ledger.json via scripts/capability_probe.py render-md. DO NOT HAND-EDIT. -->

# Empirical Capabilities Ledger (`agent-loop`)

Single source of truth for measured 2026 tool, renderer, pipeline, and model routing decisions.
Update via `python -B skills/agent-loop/scripts/capability_probe.py record ... --render-md` and verify freshness via `stale-check`.

## Routing Cheat Sheet (Active Empirical Probes)

| Domain | Probe ID | Measured | TTL | Winning Arm | Actionable Routing Rule |
| --- | --- | --- | --- | --- | --- |
| 3d-asset-synthesis | `probe_2026_12_3d_multiview_pbr_synth` | 2026-12-18 | 90d | ChatGPT Images / GPT Images 2.5 | Default to ChatGPT Images / GPT Images 2.5 (via signed-in T3 side browser) for 3D multi-view references and gritty orthographic PBR plates; fall back to Nano Banana 3 only when user-approved or ChatGPT is unavailable/gated. |
| web-3d-rendering | `probe_2026_12_browser_3d_webgl2_architecture` | 2026-12-18 | 90d | v3 Tiling UV0 2K PBR + UV2 Cycles GI + Planar HDR | Export complex architectural/industrial WebGL2 scenes using tiling 2K UV0 PBR + 8x anisotropy + baked UV2 Cycles GI lightmaps + half-res HDR planar wet reflections; never collapse multi-meter architecture into unique 128-512 px Smart-UV bakes. |
| color-grading-optics | `probe_2026_12_color_grade_restraint` | 2026-12-18 | 90d | final_v7 Neutral --no-warm-shift + GPT-2.5 PBR | Fix material albedos and scene lighting ratio first, then finish with neutral --no-warm-shift tone/optics (calibration.split = 0); never mask pale or mismatched assets with global shadow warm-split band-aids. |
| multi-agent-orchestration | `probe_2026_12_model_role_split_architecture` | 2026-12-18 | 90d | GPT-6.3 Astra (Craft) + Blind Claude Opus 5.5 (xhigh Audit) + Expert Inversion | Route 2D/3D craft to GPT-6.3 Astra (pi), audit actual anonymized outputs via fresh-context blind Claude Opus 5.5 (claudeAgent, xhigh) with Blocking vs Nits split, and steer via Coordinator Expert Inversion; never let a builder self-certify consequential work. |
| 3d-video-rendering | `probe_2026_12_video_temporal_stability_rtx3060` | 2026-12-18 | 90d | Vulkan EEVEE Next (32-48 spp + Raytracing) | Use Vulkan EEVEE Next (32-48 spp, 512 MiB shadow pool, raytracing on) for animated shots and fast inner-loop lookdev checks on 6 GB GPUs; reserve Cycles OIDN (64+ spp) for hero stills and UV2 GI lightmap baking; never ship low-sample (16 spp) Cycles OptiX video. |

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
