---
name: motion-3d-playbooks
description: >-
  Use on demand when motion carries a product launch story (Take One), when
  building a modular Three.js or WebGL2 world directed by scroll, or when
  measuring and reconstructing reference motion from fixed-FPS footage
  (Reanimate). Covers storyboard pacing, GPU object review, and frame timing.
license: MIT
---

# Motion and 3D Playbooks

Load only the reference that matches the current task.

| Task | Reference |
| --- | --- |
| Motion-first "Carrying Idea" launch pages (Take One) | [Take One launch](references/take-one-launch.md) |
| Three.js / WebGL2 modular 3D scroll worlds | [Three.js scroll worlds](references/threejs-scroll-worlds.md) |
| Fixed-FPS reference motion reconstruction (Reanimate) | [Reanimate motion reconstruction](references/reanimate-motion-cloning.md) |

For public showcases or demo reels, clone [which-ai](https://github.com/SunkenInTime/which-ai) into a temporary folder and see `scripts/motion/framekit/cli.mjs`: deterministic 60fps web/WebGL capture calls `window.renderAt(t)` on a frozen clock and sends each frame to FFmpeg.
For side-by-side comparisons, use its `scripts/reel/render.mjs` (60fps, 2x supersampling).

## Shared boundaries

- Use [frontend-ui-engineering](../frontend-ui-engineering/SKILL.md) for accessibility and reduced-motion baselines and its [physical craft reference](../frontend-ui-engineering/references/physical-craft.md) for shared rendering, compositing, and anti-clipping invariants.
- Make beats believable first; retime freely unless the user or a real sync contract requires otherwise.
- Explain the visual direction and choices in plain language. Present a coherent direction together and keep any part-by-part selection optional.
- Inspect rendered work with T3 `preview_*` when browser work is requested there, or use Playwright or Chrome DevTools as appropriate to the host and inspection.
