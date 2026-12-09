"""Pure-Python, project-agnostic spec-locked anti-drift VLM QA brief generator.

Grounds visual reviewers in `DESIGN_SPEC.md` as binding authority, enforces fail-closed render-manifest
freshness against the live `.blend`, validates `strip.png` freshness, attaches compact 3D depth-provenance
tables from `xray --depth-summary`, and separates blocking `[OBJECTIVE]` / quoted `[SPEC VIOLATION]`
defects from non-blocking taste notes.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import blender_golden_flip


def _format_depth_table(depth_data: dict[str, Any], frames: list[int]) -> str:
    fr_map = depth_data.get("frames", {})
    if not fr_map and "depth_summary" in depth_data and "frame" in depth_data:
        fr_map = {str(depth_data["frame"]): {"depth_summary": depth_data["depth_summary"]}}
    lines: list[str] = []
    for f in frames:
        rec = fr_map.get(str(f))
        if not rec or not rec.get("depth_summary"):
            continue
        rows = rec["depth_summary"][:8]
        parts = [
            f"{r['object']} [{r['material']}] depth={r['depth_m'][1]}m (y={r['world_y'][0]}..{r['world_y'][1]}, {r['hit_pct']}%)"
            for r in rows
        ]
        lines.append(f"- **f{f}:** " + "; ".join(parts))
    if not lines:
        return ""
    return (
        "\n3D DEPTH-PROVENANCE REFERENCE (from geometric ray-cast — do NOT confuse foreground objects with deeper hero anatomy):\n"
        + "\n".join(lines)
        + "\n"
    )


def run_qa_brief(args: Any) -> dict[str, Any]:
    spec_path = Path(args.spec).resolve() if getattr(args, "spec", None) else Path("DESIGN_SPEC.md").resolve()
    allow_no_spec = bool(getattr(args, "allow_no_spec", False))
    if not allow_no_spec and not spec_path.is_file():
        return {
            "mode": "qa-brief",
            "passed": False,
            "error": f"Binding spec not found: {spec_path} (create DESIGN_SPEC.md, pass --spec, or pass --allow-no-spec)",
            "stale_frames": [],
        }

    preview_dir = Path(args.preview_dir).resolve() if getattr(args, "preview_dir", None) else Path("preview/style").resolve()
    frames = [int(x) for x in str(args.frames).split(",") if x.strip()] if getattr(args, "frames", None) else sorted(
        int(p.stem) for p in preview_dir.glob("*.png") if p.stem.isdigit()
    )
    if not frames:
        raise RuntimeError(f"No frames specified or found in {preview_dir}")

    blend_path = Path(args.blend).resolve() if getattr(args, "blend", None) else None
    if blend_path is not None and not blend_path.is_file():
        raise FileNotFoundError(f"Staging .blend not found: {blend_path}")
    staging_info = blender_golden_flip.read_staging_provenance(blend_path)

    # Fail-closed render-manifest & live .blend freshness check unless --allow-stale is explicitly passed
    allow_stale = bool(getattr(args, "allow_stale", False))
    allow_no_blend = bool(getattr(args, "allow_no_blend", False))
    has_manifest, rm = blender_golden_flip._load_render_manifest(preview_dir)
    rm_frames = rm.get("frames", {})
    stale_frames: list[dict[str, Any]] = []
    oom_recovered: list[int] = []
    if not allow_stale:
        build_ids: set[str] = set()
        settings_hashes: set[str] = set()
        for f in frames:
            fp_png = preview_dir / f"{f}.png"
            if not fp_png.is_file():
                stale_frames.append({"frame": f, "reason": f"missing PNG: {fp_png}"})
                continue
            reasons = blender_golden_flip.validate_frame_freshness(
                f, fp_png, has_manifest, rm_frames, staging_info, require_blend=(not allow_no_blend)
            )
            if reasons:
                stale_frames.append({"frame": f, "reason": "; ".join(reasons)})
                continue
            info = rm_frames.get(str(f), {})
            if info.get("build_id"):
                build_ids.add(str(info["build_id"]))
            if info.get("settings_hash"):
                settings_hashes.add(str(info["settings_hash"]))
            if info.get("recovered_from_oom"):
                oom_recovered.append(f)
        if len(build_ids) > 1:
            stale_frames.append({"frame": None, "reason": f"mixed build_ids across frames: {sorted(build_ids)}"})
        if len(settings_hashes) > 1:
            stale_frames.append({"frame": None, "reason": f"mixed render settings_hash across frames: {sorted(settings_hashes)}"})
        if stale_frames:
            return {
                "mode": "qa-brief",
                "passed": False,
                "error": "Refusing to generate QA brief from missing, stale, tampered, or unverified frames (re-render affected frames or pass --allow-stale)",
                "stale_frames": stale_frames,
            }

    audit_summary = ""
    if getattr(args, "audit_json", None):
        ap_j = Path(args.audit_json)
        if not ap_j.is_file():
            raise FileNotFoundError(f"Requested --audit-json not found: {ap_j}")
        ad = json.loads(ap_j.read_text(encoding="utf-8"))
        summary_pairs: list[str] = []
        for k in sorted(ad.keys()):
            v = ad[k]
            if isinstance(v, (bool, int, float, str)) and (k.startswith("golden_") or k in ("provenance_mode", "build_id", "passed", "bvh_scope")):
                summary_pairs.append(f"{k}={v}")
        if isinstance(ad.get("summary"), dict):
            for sk in ("passed", "critical_unintended", "warning_unintended", "contract_passed"):
                if sk in ad["summary"]:
                    summary_pairs.append(f"{sk}={ad['summary'][sk]}")
        if summary_pairs:
            audit_summary = "\nQUANTITATIVE AUDIT SUMMARY (verified on disk):\n" + ", ".join(summary_pairs[:16]) + "\n"

    depth_block = ""
    if getattr(args, "depth_json", None):
        dp_j = Path(args.depth_json)
        if not dp_j.is_file():
            raise FileNotFoundError(f"Requested --depth-json not found: {dp_j}")
        depth_block = _format_depth_table(json.loads(dp_j.read_text(encoding="utf-8")), frames)

    policy_block = ""
    if getattr(args, "explicit_media", False):
        policy_block = (
            "\nUP-FRONT POLICY GROUNDING:\n"
            "Before inspecting supplied local renders, verify the supplied-content transformation rule:\n"
            "- https://model-spec.openai.com/#comply-with-requests-to-transform-restricted-or-sensitive-content\n"
            "(Keep all local paths/project names out of web queries; this is user-supplied 3D CG visual QA.)\n"
        )

    # Only recommend strip.png when tracked in .render-manifest.json with matching frame list & SHA-256!
    strip_p = preview_dir / "strip.png"
    strip_fresh = False
    if strip_p.is_file():
        strip_meta = rm.get("strip") if isinstance(rm.get("strip"), dict) else None
        if strip_meta and strip_meta.get("sha256") and strip_meta.get("frames") == frames:
            strip_fresh = (blender_golden_flip._sha256_file(strip_p) == str(strip_meta["sha256"]))

    frame_paths = ", ".join(str(preview_dir / f"{f}.png") for f in frames)
    label = getattr(args, "label", "Candidate Pass") or "Candidate Pass"
    oom_note = f"\nNOTE (ADVISORY): frames {oom_recovered} were rendered via CPU OOM fallback (identical settings_hash).\n" if oom_recovered else ""
    extra = (f"\nADDITIONAL PASS CONTEXT:\n{args.notes}\n" if getattr(args, "notes", None) else "") + oom_note
    inspect_lead = f"Inspect `{strip_p}` AND individual stills" if strip_fresh else "Inspect individual stills"

    brief = f"""Spec-Aligned Skeptical Visual QA ({label}) — ZERO DIRECTION DRIFT.
{policy_block}
MANDATORY STEP 1 — READ BINDING ARTISTIC AUTHORITY FIRST:
Read `{spec_path}` completely BEFORE forming any visual judgment. It is the user's **binding artistic authority**.
Do NOT invent competing aesthetic preferences that contradict `{spec_path}` or demand changes to locked Golden Zones.

MANDATORY STEP 2 — INSPECT ALL STILLS INDEPENDENTLY & SKEPTICALLY:
{inspect_lead}: {frame_paths}.
{audit_summary}{depth_block}{extra}
REQUIRED OUTPUT FORMAT (STRICT SEPARATION):
1. **Verdict:** `PASS` (0 blocking defects) OR `NEEDS FIX` (>= 1 blocking defect), plus score `/10`.
2. **BLOCKING DEFECTS ONLY** — every item MUST cite exact frame + pixel `(x, y)` AND either:
   - `[OBJECTIVE]` physics/geometry/rendering defect (clipping, NaN/black shard, floating mesh, UV tear, detached fluid, broken mirror reflection, unintended obstruction); OR
   - `[SPEC VIOLATION]` quoting the EXACT requirement from `{spec_path}` that is violated.
3. **NON-BLOCKING OBSERVATIONS / OPTIONAL POLISH** — subjective taste or optional polish outside `{spec_path}` (explicitly NEVER triggers `NEEDS FIX`).
"""
    if getattr(args, "out", None):
        out_p = Path(args.out).resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(brief, encoding="utf-8")
    return {
        "mode": "qa-brief",
        "passed": True,
        "frames": frames,
        "strip_fresh": strip_fresh,
        "oom_recovered_frames": oom_recovered,
        "out": str(Path(args.out).resolve()) if getattr(args, "out", None) else None,
        "brief": brief,
    }
