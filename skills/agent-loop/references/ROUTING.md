<!-- AUTO-GENERATED from capabilities-ledger.json via scripts/capability_probe.py --render-routing. DO NOT HAND-EDIT. -->

# Live Capability Routing Table (`agent-loop`)

Default lean routing table. Full benchmarks live in `CAPABILITIES.md` (`capability_probe.py compare --domain <domain> --format text`).

| Domain | Winner | 1-Line Rule | #1 Trap |
| --- | --- | --- | --- |
| `3d-asset-synthesis` | ChatGPT Images / GPT Images 2.5 | Prefer built-in image generation on GPT and signed-in ChatGPT Images otherwise, per AGENTS.md. | The benchmark compared image models and did not test built-in vs browser delivery. |
| `3d-gaussian-splatting` | @sparkjsdev/spark 2.4.0 + .spz Mesh+3DGS… | Use @sparkjsdev/spark (>=2.4.0) with .spz compression for Three.js Mesh+3DGS hybrids (ideal for distant… | 2-view depth-unprojected splats shine for distant/hazed skyline backdrops, but close-up hero… |
| `web-3d-rendering` | v3 Tiling UV0 2K PBR + UV2 Cycles GI +… | Export complex architectural/industrial WebGL2 scenes using tiling 2K UV0 PBR + 8x anisotropy + baked UV2 Cycles… | Requires clean non-overlapping UV2 lightmap layout and explicit alpha-cutout shader… |
| `3d-craft-workflow` | Clean-Slate v6 (Champion PBR Transplant +… | Never rewrite verified champion PBR stacks from scratch on layout rebuilds | Whole-deck 2048px 16-bit displacement (~14 mm/texel) looks waxy unless paired with a distinct… |
| `3d-lighting-lookdev` | lever8 Physical Dusk Key-to-Fill + 6 Cycles… | Eliminate broad studio fill area lights in outdoor scenes | Cycles only denoises Combined by default |
| `color-grading-optics` | final_v7 Neutral --no-warm-shift + GPT-2.5 PBR | Fix material albedos and scene lighting ratio first, then finish with neutral --no-warm-shift tone/optics… | Neutral finishing exposes under-detailed or mis-colored textures directly |
| `3d-craft-workflow` | Clean-Slate v4 (Response-Based Craft Gate +… | Use blender_wet_surface.py (16-bit depression-fill hydrology + Blender 5.3 native Adaptive Subdivision + dual… | EEVEE lacks Cycles adaptive subpixel dicing |
| `multi-agent-orchestration` | GPT-6.3 Astra (Craft) + Blind Claude Opus… | Route 2D/3D craft to GPT-6.3 Astra (pi), audit actual anonymized outputs via fresh-context blind Claude Opus 5.5… | Blind critic loses value if builder chat history, model names, or version labels leak into… |
| `3d-procedural-dressing` | blender_story_dress.py (Unified BVH… | Run blender_story_dress.py (--passes corner-clutter,cables,runoff --camera-frustum) after base kitbash/physics to… | Always inspect native 1:1 ROIs on first pass: coarse cable endpoints may need exact mesh-port… |
| `3d-environment-architecture` | Clean-Slate v2 (Stage-0 Scale Gate + Focal… | ALWAYS pass blender_scale_audit.py --strict --clay-proof (width/depth/clear lane/facade/crane span/sky breathing… | First-pass clean-slate builds still need high-LOD 1:1 surface assets (chipped barriers… |
| `3d-video-rendering` | Vulkan EEVEE Next (32-48 spp + Raytracing) | Use Vulkan EEVEE Next (32-48 spp, 512 MiB shadow pool, raytracing on) for animated shots and fast inner-loop… | Requires shadow_pool_size='512' and shadow_resolution_scale=0.4 on 6 GB VRAM to prevent… |
| `web-3d-rendering` | WebGPURenderer + TSL (SSR + GTAO + Bloom +… | Target Three.js WebGPURenderer + TSL (with automatic WebGL2 fallback) when full-scene SSR, GTAO, GPU particles… | In headless Chrome CDP, set Emulation.setDeviceMetricsOverride before Page.navigate or… |
