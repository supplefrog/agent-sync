---
name: blender-iterative-render
description: >-
  Blender scene craft, CC0/scanned asset kitbashing, 1:1 radiometric visual
  inspection, blind council hillclimbing, diagnostics, and production gates.
  Load when building, lookdev'ing, animating, troubleshooting, auditing, or
  rendering photoreal Blender (.blend) scenes or when production gates apply.
---

# Blender Scene Craft, Diagnostics & Production Gates

Use the project's Blender version. Pick only the tools that answer your current question—these are independent CLI utilities, not a rigid sequence:

```text
BP="<skill-dir>/scripts/blender_preview.py"
python "$BP" <command> --help
```

## 1. Photoreal Scene Craft & Lookdev (Empirically Validated Loop)

1. **Anchor on closest real references (or a 2D concept plate) first:**
   - For real-world or specific art-direction targets, inspect authentic visual references before modeling to lock layout, silhouette, lighting hierarchy, shadow color temperature, saturation ceiling, and real-world density—never rely on verbal stereotypes. Choose references by the physical decision each settles, not by count: cover unseen angles, reflections, joinery close-ups, and gravity/load-bearing contact states that delivery cameras can reveal (such as back, crown, profile, and plan views), noting what to apply and what site-specific traits to reject; stop when another image would not change a consequential decision.
   - For original hero concepts with no real photo reference, generating one concept plate at the delivery aspect ratio when it helps resolve composition or lighting anchors framing, optical DOF, and radiometry cleanly; build full 3D geometry rather than projecting the plate as a 2D card.
2. **Asset-first kitbashing + full-channel PBR (don't hand-code polygonal foliage, hero scans, or diffuse-only shaders):**
   ```powershell
   python "$BP" assets search --source polyhaven --type model|hdri|texture --query "<terms>" --limit 8
   python "$BP" assets fetch  --source polyhaven --id <id> --format auto|pbr --res 1k --out assets
   python "$BP" assets search --source ambientcg --query "<terms>" --limit 8
   python "$BP" assets fetch  --source ambientcg --id <id> --res 1K --out assets
   ```
   - Start with the project’s best existing assets, then check artist-authored examples (including Blender’s [demo files](https://www.blender.org/download/demo-files/)) and libraries. Inspect the actual source and license, record credits and adaptation terms, then test the candidate on the target rig under shot lighting. For hair, compare an authored groom’s part, root coverage, silhouette and motion before writing new growth logic. Build only the missing pieces when reuse fits.
   - Reuse CC0 Poly Haven models/HDRIs/`--format pbr` and ambientCG PBR packs (and signed-in Sketchfab CC0/CC-BY `.glb` scans when hero mechanical or organic anatomy exceeds procedural `bmesh`). Keep `1k`–`2k` for fast downloads and VRAM safety; pack with `bpy.ops.file.pack_all()` before saving.
   - Wire actual **Normal (`Non-Color`), Roughness breakup, AO, and Displacement** rather than diffuse-only scalar roughness; layer bespoke PIL/NumPy painted decals/wear masks where storytelling demands it. Keep custom procedural geometry for unique architecture/layout; never leave polygonal placeholders in camera-prominent areas.
   - Avoid prescribing rigid modifier recipes when simpler geometry looks better; for bespoke organic forms, separate dry/wet/subsurface roughness zones and verify physical contact seams.
3. **1:1 `crop-check` + radiometric pixel metering loop:**
   ```powershell
   python "$BP" crop-check --proof render.png [--ref ref.jpg] [--crops "x0,y0,x1,y1;..."] [--regions "name:x0,y0,x1,y1;..."] --out check.png
   ```
   - Render fast early previews (`16–24 spp` Cycles OptiX denoised, AgX), run `<0.3 s` `crop-check`, and **open `check.png`**.
   - Inspect **1:1 native crops** (polygonal foliage, razor edges, uniform scatter, lens dust/coating, denoiser smear) and **radiometric readings**: shadow-vs-sun `B/R` color temperature, readable bounce in shade, distance-only aerial haze (never grey fog washing foreground blacks). Protect diffuse surfaces from clipping, **while letting bare light emitters and sunlit metallic/wet pinpoints clip naturally with subtle optical halation** (avoid specular-emitter inversion). Keep subtle film grain channel-independent (`corr(R,G) < 0.45`) and animated per frame on shots.
   - For short cinematic motion shots: pre-roll live `CLOTH` sims, verify silhouette/clearance in fast `workbench`/`eevee` before Cycles, enable physical motion blur, keep `persistent_data = False`, and verify final MP4 frame count/FPS with `ffprobe`.
4. **Hero-still peak unlock (blind cross-family council hillclimbing):**
   - Never rely on the generator model alone to grade its own hero output (same-family inflation masks subtle CG tells).
   - For flagship stills, run a **blind pixel-only 2-family VFX council** (zero access to code, viewing only `proof.png` + `crop-check` + refs): **Claude Opus 5.5 (`xhigh`)** for uninflated realism calibration, cultural/anatomical credibility, and spectral detail, plus **Gemini 4 Neon (`xhigh`)** for forensic radiometrics (stop ratios, 2px halation cliffs, specular-emitter inversion, `lag1_x` noise/denoiser signatures, UV/seam mismatches). Feed their merged quantitative teardown + "DO NOT BREAK" list to **GPT-6.3 Astra (`xhigh`)** for one surgical pass.

## 2. Existing-Scene Diagnostics & Production Gates

| Question | Command and limits |
|---|---|
| What's in camera? | `scene-index` for names and screen axes; `track` for trajectories. [Motion](references/motion-and-contact.md) |
| Do two objects touch? | Check evaluated surfaces over the interaction. `track --dist-to` samples vertex pairs; even touching faces can report a gap. |
| What's responsible for a pixel or crease? | `xray`, `ab-crop`, `surface-profile`. [Diagnostics and regression gates](references/diagnostics-and-gates.md) |
| What changed? | Compare a fresh `style-preview` or `ab-clip` with the approved baseline. Supply cached videos already aligned. Cycles A/B uses fast settings and permits CPU fallback even at 100% scale. |
| Can this build ship? | `lint --strict`, `diff-audit`, `golden-flip`; verify source SHA-256, build ID, freshness and project collision checks. Inspect the output as well. |

[CLI](scripts/blender_preview.py) · [Blender 5.x and GPU troubleshooting](references/blender-5x-api.md) · [Patch parity](references/architecture-template.md) · [Audio](references/audio-foley.md) · [Film production](references/production-phases.md)

## 3. Production Safeguards

- Preserve the immutable source and approved work. Stage edits with `save_version = 0`; keep environments and GPU caches outside the repo. Patch the owner, not unrelated caches. Preserve the feature being fixed unless removal is approved.
- Follow project locks, stage gates, named timeline and spec. For multi-stage films keep beats in `timeline.json`, approved outcomes separate from open notes in `DESIGN_SPEC.md`, and camera axes and exact names in `SCENE_ARCHITECTURE.md`.
- Full-resolution, full-timeline Cycles requires explicit user approval. Restore final settings, render resumable PNGs in `renders/final/<short-sha>/`, verify count, FPS and audio with `ffprobe`, and deliver `outputs/<name> - editable.blend`. Review `clean --root <project> --check` before applying cleanup; remove only owned scratch.
