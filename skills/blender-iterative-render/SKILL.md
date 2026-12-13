---
name: blender-iterative-render
description: >-
  Opt-in Blender diagnostics. Load only when the user requests this skill or
  its blender_preview.py tools, or the project requires its production gates.
  Not for ordinary Blender creation, editing, lookdev or rendering.
---

# Blender diagnostics and production gates

Use the project's Blender version. Choose the check that answers the question;
these are independent tools, not a sequence. From plain Python:

```text
python "<skill-dir>/scripts/blender_preview.py" <command> --help
```

| Question | Command and limits |
|---|---|
| What's in camera? | `scene-index` for names and screen axes; `track` for trajectories. [Motion](references/motion-and-contact.md) |
| Do two objects touch? | Check evaluated surfaces over the interaction. `track --dist-to` samples vertex pairs; even touching faces can report a gap. |
| What's responsible for a pixel or crease? | `xray`, `ab-crop`, `surface-profile`. [Diagnostics and regression gates](references/diagnostics-and-gates.md) |
| What changed? | Compare a fresh `style-preview` or `ab-clip` with the approved baseline. Supply cached videos already aligned. Cycles A/B uses fast settings and permits CPU fallback even at 100% scale. |
| Can this build ship? | `lint --strict`, `diff-audit`, `golden-flip`; verify source SHA-256, build ID, freshness and project collision checks. Inspect the output as well. |

[CLI](scripts/blender_preview.py) · [Blender 5.x and GPU troubleshooting](references/blender-5x-api.md) · [Patch parity](references/architecture-template.md) · [Audio](references/audio-foley.md) · [Film production](references/production-phases.md)

## Production safeguards

- Preserve the immutable source and approved work. Stage edits with `save_version = 0`; keep environments and GPU caches outside the repo. Patch the owner, not unrelated caches. Preserve the feature being fixed unless removal is approved.
- Follow project locks, stage gates, named timeline and spec. For multi-stage films keep beats in `timeline.json`, approved outcomes separate from open notes in `DESIGN_SPEC.md`, and camera axes and exact names in `SCENE_ARCHITECTURE.md`.
- Full-resolution, full-timeline Cycles requires explicit user approval. Restore final settings, render resumable PNGs in `renders/final/<short-sha>/`, verify count, FPS and audio with `ffprobe`, and deliver `outputs/<name> - editable.blend`. Review `clean --root <project> --check` before applying cleanup; remove only owned scratch.
