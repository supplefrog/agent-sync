---
name: agent-loop
description: >-
  Cross-domain meta-agent architecture for high-leverage builds, research, UI,
  3D, and systems work: domain + harness Expert Inversion, atomic verifiable
  slices, executable invariant gates, empirical capability probing, fresh blind
  adversarial critic separation, eval-driven skill hillclimbing, and explicit
  diminishing-returns stop conditions. Load when tackling complex or
  quality-critical work where standard one-shot prompting settles too early.
---

# Meta-Agent Loop (Expert Inversion + Executable Gates + Blind Gauntlet)

Use this workflow when quality, architecture, or visual/behavioral fidelity actually matters—not for trivial one-step edits.

## 1. Expert Inversion, Two-Authority Split & Live Capability Grounding
- **Throw out the naive "how":** Keep the user's end outcome, constraints, and invariants, then ask: *how would the #1 domain specialist + #1 AI systems architect solve this from first principles?*
- **Two-Authority Rule:** Concept plates/references own **mood, composition, lighting ratio, and palette**; **Engineering & Physics** own **structural load paths, mechanisms, tolerances, and real-world metric scale**—never let a painterly concept plate override physical feasibility.
- **Load lean `references/ROUTING.md` by default (never stale training memory or bloated logs):** Check `references/ROUTING.md` first (`<=35` lines auto-rendered from `references/capabilities-ledger.json`), and query full archival metrics in `CAPABILITIES.md` only when needed:
  ```bash
  python -B skills/agent-loop/scripts/capability_probe.py stale-check --fail-on-stale
  python -B skills/agent-loop/scripts/capability_probe.py compare --domain <domain> --format text
  python -B skills/agent-loop/scripts/capability_probe.py record --entry <probe.json> --render-md skills/agent-loop/references/CAPABILITIES.md --render-routing skills/agent-loop/references/ROUTING.md
  ```
- **Keep it lean (anti-bloat rule):** Only add subagents or loops where they unlock a real step-function jump. If one tight loop beats five workers, use one.

## 2. Decompose into Smallest Independently Judgeable Slices
- Break large goals into atomic slices that can be built, tested, and verified independently (one shader/prop/subsystem, one API boundary, one core interaction).
- Delegate via **Expert Inversion**: hand specialists the end outcome, concrete bar, locked invariants, and house rules—explicitly authorizing them to invert weak technical recipes from first principles.

## 3. Concrete Bar + Response-Over-Implementation Gates (`verify_gate.py`)
- **Real bar, never adjectives:** Anchor every slice on an inspectable artifact—reference photo/frame, real UX bar, quantitative latency/accuracy/FPS target, or adversarial test suite—never *"make it polished"*.
- **Response-Over-Implementation Gate Rule:** Test **observable physical/rendered/runtime responses** (transmittance, glint fragmentation, BVH load path, latency, output parity)—never proxy implementation checkboxes like vertex counts or asset-ID presence—and prove every gate catches **real negative-control mutations**.
- **Anti-Overfit Gate Rule:** Express visual and spatial gates as **reference-relative ratios** (e.g., depth-rank correlation, horizon delta, scene-agnostic 3×3 non-sky crispness ratio vs reference/champion) or **universal physics invariants** (grounding, UV stretch, albedo/roughness bounds, SHA-256 immutability)—never hardcoded scene-specific room presets or fixed pixel-crop coordinates that fail on new scenes or fight the reference.
- **Fast check sensors during iteration:** Keep inner-loop checks cheap (minimum feasible resolution/samples, fast real-time/EEVEE or isolated unit/DOM probes) so you iterate 10× faster. Reserve slow full-res passes for final verification.
- **Physically enforce invariants before declaring "done":** Run a declarative JSON/YAML contract through `scripts/verify_gate.py` (`file_exists`, `file_nonempty`, `sha256_unchanged`, `json_metric`, `regex_present`, `regex_absent`, `command_pass`, `image_sanity`). Non-zero exit blocks completion:
  ```bash
  python -B skills/agent-loop/scripts/verify_gate.py <contract.json> --base-dir <slice_dir>
  ```
  See `references/gate-contract.example.json` for a full production contract template.

## 4. Fresh-Context Blind Adversarial Critic + Saturation Stop
- **Never let a builder grade its own consequential work:** Spawn a **fresh-context adversarial critic** (`xhigh` reasoning) with zero builder history—only the binding spec, concrete bar, `verify_gate.py` verdict, and actual anonymized outputs. Follow `references/adversarial-critic.md` for copy-ready prompts and domain playbooks (Code/Systems, Frontend/UI, 3D/Visual, Research/Claims).
- **Split Blocking vs. Non-Blocking Nits:** Only objective bugs, regressions, or quoted spec violations trigger another build pass; nits never block approval.
- **Stop at saturation:** Once `verify_gate.py` passes, `blocking_issues == 0`, and the next pass would yield `< +0.2–0.3` gain, stop and ship.

## 5. Lesson Compiler & Eval-Driven Skill Hillclimbing (`skill_eval_runner.py`)
- **Lesson Compiler Rule:** Every blocking failure must compile into a **structured prior (`priors.json`), executable gate check, eval shortcut trap, or targeted critic question**—NEVER free-form prose bloat appended to `SKILL.md`.
- **Champion-Preservation & All-Time Benchmark Rule:** When executing a clean-slate layout/architecture rewrite, explicitly transplant verified champion PBR/asset stacks rather than rewriting softer replacements from scratch, and always gate/blind-judge against BOTH the design reference AND the **all-time surface/quality champion** (not only the immediately preceding fork).
- Prove prompt/skill/routing changes beat baseline on concrete shortcut traps (`references/shortcut-traps.suite.json`) instead of guessing:
  ```bash
  python -B skills/agent-loop/scripts/skill_eval_runner.py grade <suite.json> --variant <name> --submission <sub.json> --out <run.json>
  python -B skills/agent-loop/scripts/skill_eval_runner.py compare <baseline_run.json> <candidate_run.json> --fail-on-reject
  ```
  Ship only on `PROMOTE` (zero new blockers, zero task regressions, meaningful pass-rate or score gain); keep current version on `HOLD` (saturation band) or `REJECT`.
