---
name: blender-iterative-render
description: >-
  Blender scene craft, CC0 asset kitbashing, 1:1 radiometric visual inspection,
  diagnostics, and production gates. Load when building, lookdev'ing,
  troubleshooting, auditing, or rendering photoreal Blender (.blend) scenes or
  when project production gates apply.
---

# Blender Scene Craft, Diagnostics & Production Gates

Use the project's Blender version. Pick only the tools that answer your current question—these are independent CLI utilities, not a rigid sequence:

```text
BP="<skill-dir>/scripts/blender_preview.py"
python "$BP" <command> --help
```

## 1. Photoreal Scene Craft & Lookdev (Lean High-Leverage Loop)

1. **Anchor on closest real references first:** Inspect supplied frames (or 2–4 real public references when allowed) before modeling to lock lighting hierarchy, shadow color temperature, saturation ceiling, and real-world density—never rely on verbal stereotypes.
2. **Asset-first kitbashing + full-channel PBR (don't hand-code polygonal foliage or diffuse-only shaders):**
   ```powershell
   python "$BP" assets search --source polyhaven --type model|hdri|texture --query "<terms>" --limit 8
   python "$BP" assets fetch  --source polyhaven --id <id> --format auto|pbr --res 1k --out assets
   python "$BP" assets search --source ambientcg --query "<terms>" --limit 8
   python "$BP" assets fetch  --source ambientcg --id <id> --res 1K --out assets
   ```
   - Reuse CC0 3D models (foliage/trees, debris, props), HDRIs, and full PBR packs (`--format pbr` / `ambientcg` auto-extracts `color`, `roughness`, `normal_gl`, `ao`, `displacement`, `metalness`). Keep `1k`–`2k` for fast downloads and VRAM safety; pack with `bpy.ops.file.pack_all()` before saving.
   - Wire actual **Normal (`Non-Color`), Roughness breakup, AO, and Displacement** rather than diffuse-only scalar roughness; layer bespoke PIL/NumPy painted decals/wear masks where hero storytelling demands it. Keep procedural geometry for unique architecture/layout; never leave polygonal placeholders in camera-prominent areas (foliage, silhouettes, ground seams).
   - For complex sculpted organic/creature forms, avoid single uniform procedural satin shaders—separate dry/chitin/mucus/subsurface roughness zones and verify physical contact seams.
3. **1:1 `crop-check` + radiometric pixel metering loop:**
   ```powershell
   python "$BP" crop-check --proof render.png [--ref ref.jpg] [--crops "x0,y0,x1,y1;..."] [--regions "name:x0,y0,x1,y1;..."] --out check.png
   ```
   - Render fast early previews (`16–24 spp` Cycles OptiX denoised, AgX), run `<0.3 s` `crop-check`, and **open `check.png`**.
   - Check both **1:1 native crops** (CG tells: low-poly trees, clean razor edges, uniform scatter, denoiser smear) and **radiometric readings**: shadow-vs-key `B/R` color temperature separation, readable bounce light in shade, distance-only atmospheric haze (never wash foreground blacks in grey fog). Protect diffuse surfaces from clipping, while letting practical light emitters and pinpoint wet speculars clip and bloom naturally.
   - Fix the 1–2 biggest tells at their root and stop once deltas are marginal (Pareto stop).
4. **Hero-still peak unlock (breaking author blindness):** For flagship photoreal stills where self-review plateaus, run **one blind, pixel-only VFX critic** (Claude Opus `xhigh` via `claudeAgent`, zero access to code, viewing only `proof.png` + `crop-check` + refs) for ranked CG tells with exact sRGB/stop/`B/R` targets plus a "DO NOT BREAK" list, then run one surgical `xhigh` pass.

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
