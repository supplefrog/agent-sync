#!/usr/bin/env python3
"""Empirical capability probe framework & live ledger manager for agent-loop (B3).

Breaks stale model training cutoffs by recording 5-minute empirical A/B probes
in a structured JSON ledger (single source of truth), computing quantitative
arm deltas, detecting stale benchmarks, and deterministically rendering
references/ROUTING.md.

Pure Python stdlib.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
import json
import math
from pathlib import Path
import sys
from typing import Any

LEDGER_SCHEMA = "capabilities-ledger/v1"
DEFAULT_TTL_DAYS = 90
UPCOMING_WARNING_DAYS = 14

_SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_LEDGER_PATH = (_SCRIPT_DIR.parent / "references" / "capabilities-ledger.json").resolve()
DEFAULT_MD_PATH = (_SCRIPT_DIR.parent / "references" / "CAPABILITIES.md").resolve()
DEFAULT_ROUTING_PATH = (_SCRIPT_DIR.parent / "references" / "ROUTING.md").resolve()


class LedgerError(ValueError):
    """Raised on malformed capability ledger or probe payloads."""


# ---------------------------------------------------------------------------
# Validation & I/O
# ---------------------------------------------------------------------------


def _parse_iso_date(raw: str, field_name: str = "measured_date") -> date:
    if not isinstance(raw, str):
        raise LedgerError(f"{field_name} must be an ISO YYYY-MM-DD string, got {raw!r}")
    try:
        return date.fromisoformat(raw.strip())
    except ValueError as exc:
        raise LedgerError(f"Invalid {field_name} {raw!r}; expected YYYY-MM-DD") from exc


def validate_probe(probe: dict[str, Any]) -> None:
    if not isinstance(probe, dict):
        raise LedgerError("Probe entry must be a JSON object")
    for req in ("probe_id", "title", "domain", "measured_date", "environment", "question", "winner", "routing_rule"):
        val = probe.get(req)
        if not isinstance(val, str) or not val.strip():
            raise LedgerError(f"Probe missing non-empty string {req!r}")
    _parse_iso_date(probe["measured_date"], "measured_date")

    status = probe.get("status", "active")
    if status not in ("active", "archived"):
        raise LedgerError(f"Probe {probe['probe_id']!r}: status must be 'active' or 'archived'")

    if "ttl_days" in probe:
        ttl = probe["ttl_days"]
        if not isinstance(ttl, int) or isinstance(ttl, bool) or ttl <= 0:
            raise LedgerError(f"Probe {probe['probe_id']!r}: ttl_days must be a positive integer")

    arms = probe.get("arms")
    if not isinstance(arms, list) or len(arms) < 2:
        raise LedgerError(f"Probe {probe['probe_id']!r}: 'arms' must contain at least 2 compared arms")

    arm_ids: set[str] = set()
    for idx, arm in enumerate(arms):
        if not isinstance(arm, dict):
            raise LedgerError(f"Probe {probe['probe_id']!r} arm #{idx} must be an object")
        aid = arm.get("arm_id")
        if not isinstance(aid, str) or not aid.strip():
            raise LedgerError(f"Probe {probe['probe_id']!r} arm #{idx} missing 'arm_id'")
        if aid in arm_ids:
            raise LedgerError(f"Probe {probe['probe_id']!r} duplicate arm_id {aid!r}")
        arm_ids.add(aid)
        if not isinstance(arm.get("label"), str) or not arm["label"].strip():
            raise LedgerError(f"Probe {probe['probe_id']!r} arm {aid!r} missing 'label'")
        if not isinstance(arm.get("metrics"), dict) or not arm["metrics"]:
            raise LedgerError(f"Probe {probe['probe_id']!r} arm {aid!r} requires non-empty 'metrics' dict")
        if not isinstance(arm.get("failure_boundaries", []), list):
            raise LedgerError(f"Probe {probe['probe_id']!r} arm {aid!r} 'failure_boundaries' must be a list")
        if not isinstance(arm.get("artifacts", []), list):
            raise LedgerError(f"Probe {probe['probe_id']!r} arm {aid!r} 'artifacts' must be a list")

    if probe["winner"] not in arm_ids:
        raise LedgerError(
            f"Probe {probe['probe_id']!r}: winner {probe['winner']!r} not in arm_ids {sorted(arm_ids)}"
        )


def validate_ledger(ledger: dict[str, Any]) -> None:
    if not isinstance(ledger, dict):
        raise LedgerError("Ledger root must be a JSON object")
    if ledger.get("schema", LEDGER_SCHEMA) != LEDGER_SCHEMA:
        raise LedgerError(f"Unsupported ledger schema {ledger.get('schema')!r}; expected {LEDGER_SCHEMA!r}")
    probes = ledger.get("probes")
    if not isinstance(probes, list):
        raise LedgerError("Ledger 'probes' must be a list")
    seen: set[str] = set()
    for probe in probes:
        validate_probe(probe)
        pid = probe["probe_id"]
        if pid in seen:
            raise LedgerError(f"Duplicate probe_id in ledger: {pid!r}")
        seen.add(pid)


def load_ledger(ledger_path: Path | str) -> dict[str, Any]:
    path = Path(ledger_path)
    if not path.is_file():
        raise LedgerError(f"Capabilities ledger not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise LedgerError(f"Invalid JSON in ledger {path}: {exc}") from exc
    validate_ledger(data)
    return data


def save_ledger(ledger: dict[str, Any], ledger_path: Path | str) -> None:
    validate_ledger(ledger)
    path = Path(ledger_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(ledger, indent=2) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Record, Compare, Stale-Check, Render-MD
# ---------------------------------------------------------------------------


def record_probe(
    ledger: dict[str, Any], probe: dict[str, Any]
) -> tuple[dict[str, Any], str]:
    """Insert or update a probe in-memory and return (updated_ledger, action)."""
    validate_ledger(ledger)
    validate_probe(probe)
    out = json.loads(json.dumps(ledger))
    probe_copy = json.loads(json.dumps(probe))
    probe_copy.setdefault("status", "active")
    probe_copy.setdefault("ttl_days", int(out.get("default_ttl_days", DEFAULT_TTL_DAYS)))

    probes: list[dict[str, Any]] = out["probes"]
    action = "inserted"
    for idx, existing in enumerate(probes):
        if existing["probe_id"] == probe_copy["probe_id"]:
            probes[idx] = probe_copy
            action = "updated"
            break
    if action == "inserted":
        probes.append(probe_copy)
    probes.sort(key=lambda p: p["probe_id"])
    return out, action


def _is_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def compare_probe(probe: dict[str, Any]) -> dict[str, Any]:
    """Compute structured arm-vs-winner metric deltas for one probe."""
    arms_by_id = {a["arm_id"]: a for a in probe["arms"]}
    winner = arms_by_id[probe["winner"]]
    w_metrics = winner["metrics"]

    comparisons: list[dict[str, Any]] = []
    for arm in probe["arms"]:
        if arm["arm_id"] == winner["arm_id"]:
            continue
        deltas: dict[str, Any] = {}
        for key, w_val in w_metrics.items():
            if key in arm["metrics"]:
                o_val = arm["metrics"][key]
                if _is_num(w_val) and _is_num(o_val):
                    diff = round(float(w_val) - float(o_val), 6)
                    ratio = round(float(w_val) / float(o_val), 4) if float(o_val) != 0.0 else None
                    deltas[key] = {
                        "winner": w_val,
                        "other": o_val,
                        "delta_winner_minus_other": diff,
                        "ratio_winner_over_other": ratio,
                    }
        comparisons.append(
            {
                "other_arm_id": arm["arm_id"],
                "other_label": arm["label"],
                "other_role": arm.get("role", "baseline"),
                "shared_numeric_deltas": deltas,
                "other_failure_boundaries": arm.get("failure_boundaries", []),
            }
        )

    return {
        "probe_id": probe["probe_id"],
        "title": probe["title"],
        "domain": probe["domain"],
        "measured_date": probe["measured_date"],
        "winner_arm_id": winner["arm_id"],
        "winner_label": winner["label"],
        "winner_metrics": w_metrics,
        "winner_failure_boundaries": winner.get("failure_boundaries", []),
        "routing_rule": probe["routing_rule"],
        "comparison_summary": probe.get("comparison_summary", ""),
        "vs_other_arms": comparisons,
    }


def compare_ledger(
    ledger: dict[str, Any],
    *,
    probe_id: str | None = None,
    domain: str | None = None,
    tag: str | None = None,
) -> list[dict[str, Any]]:
    validate_ledger(ledger)
    selected: list[dict[str, Any]] = []
    for probe in ledger["probes"]:
        if probe_id and probe["probe_id"] != probe_id:
            continue
        if domain and probe["domain"].lower() != domain.lower():
            continue
        if tag and tag.lower() not in [str(t).lower() for t in probe.get("tags", [])]:
            continue
        selected.append(compare_probe(probe))
    if probe_id and not selected:
        raise LedgerError(f"Probe not found: {probe_id!r}")
    return selected


def check_staleness(
    ledger: dict[str, Any],
    *,
    as_of: date | None = None,
    max_age_days: int | None = None,
) -> dict[str, Any]:
    validate_ledger(ledger)
    ref_date = as_of or datetime.now(timezone.utc).date()
    default_ttl = int(ledger.get("default_ttl_days", DEFAULT_TTL_DAYS))

    fresh: list[dict[str, Any]] = []
    stale: list[dict[str, Any]] = []
    upcoming: list[dict[str, Any]] = []
    archived: list[dict[str, Any]] = []

    for probe in ledger["probes"]:
        status = probe.get("status", "active")
        measured = _parse_iso_date(probe["measured_date"])
        age_days = (ref_date - measured).days
        probe_ttl = int(probe.get("ttl_days", default_ttl))
        effective_ttl = min(probe_ttl, max_age_days) if max_age_days is not None else probe_ttl
        remaining = effective_ttl - age_days
        rec = {
            "probe_id": probe["probe_id"],
            "title": probe["title"],
            "domain": probe["domain"],
            "measured_date": probe["measured_date"],
            "age_days": age_days,
            "ttl_days": effective_ttl,
            "days_remaining": remaining,
        }
        if status == "archived":
            archived.append(rec)
        elif age_days > effective_ttl:
            stale.append(rec)
        else:
            fresh.append(rec)
            if 0 <= remaining <= UPCOMING_WARNING_DAYS:
                upcoming.append(rec)

    return {
        "as_of": ref_date.isoformat(),
        "total_active": len(fresh) + len(stale),
        "fresh_count": len(fresh),
        "stale_count": len(stale),
        "upcoming_expiry_count": len(upcoming),
        "archived_count": len(archived),
        "all_fresh": len(stale) == 0,
        "stale": stale,
        "upcoming_expiry": upcoming,
        "fresh": fresh,
        "archived": archived,
    }


def _fmt_metric_val(val: Any) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, float):
        return f"{val:g}"
    if isinstance(val, (list, dict)):
        return json.dumps(val, ensure_ascii=False)
    return str(val)


def _escape_md_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()


def render_markdown(ledger: dict[str, Any]) -> str:
    """Deterministically render CAPABILITIES.md from capabilities-ledger.json."""
    validate_ledger(ledger)
    default_ttl = int(ledger.get("default_ttl_days", DEFAULT_TTL_DAYS))
    active_probes = [p for p in ledger["probes"] if p.get("status", "active") == "active"]
    archived_probes = [p for p in ledger["probes"] if p.get("status") == "archived"]

    lines: list[str] = [
        "<!-- AUTO-GENERATED from capabilities-ledger.json via scripts/capability_probe.py render-md. DO NOT HAND-EDIT. -->",
        "",
        "# Empirical Capabilities Ledger (`agent-loop`)",
        "",
        "Single source of truth for measured 2026 tool, renderer, pipeline, and model routing decisions.",
        "Update via `python -B skills/agent-loop/scripts/capability_probe.py record ... --render-md` and verify freshness via `stale-check`.",
        "",
        "## Routing Cheat Sheet (Active Empirical Probes)",
        "",
        "| Domain | Probe ID | Measured | TTL | Winning Arm | Actionable Routing Rule |",
        "| --- | --- | --- | --- | --- | --- |",
    ]

    for probe in active_probes:
        arms_by_id = {a["arm_id"]: a for a in probe["arms"]}
        w_label = arms_by_id[probe["winner"]]["label"]
        ttl = int(probe.get("ttl_days", default_ttl))
        lines.append(
            "| "
            + " | ".join(
                [
                    _escape_md_cell(probe["domain"]),
                    f"`{probe['probe_id']}`",
                    probe["measured_date"],
                    f"{ttl}d",
                    _escape_md_cell(w_label),
                    _escape_md_cell(probe["routing_rule"]),
                ]
            )
            + " |"
        )

    lines.extend(["", "## Detailed Empirical Benchmarks", ""])

    for probe in active_probes:
        ttl = int(probe.get("ttl_days", default_ttl))
        lines.append(f"### {probe['title']} (`{probe['probe_id']}`)")
        lines.append("")
        lines.append(f"- **Domain:** `{probe['domain']}` | **Measured:** `{probe['measured_date']}` | **TTL:** `{ttl}` days")
        lines.append(f"- **Environment:** {probe['environment']}")
        lines.append(f"- **Question:** {probe['question']}")
        lines.append(f"- **Routing Rule:** {probe['routing_rule']}")
        if probe.get("comparison_summary"):
            lines.append(f"- **Measured Verdict:** {probe['comparison_summary']}")
        lines.append("")
        lines.append("| Arm | Role | Key Measured Metrics | Summary |")
        lines.append("| --- | --- | --- | --- |")

        for arm in probe["arms"]:
            role = arm.get("role", "winner" if arm["arm_id"] == probe["winner"] else "baseline")
            metric_pairs = ", ".join(
                f"`{k}={_fmt_metric_val(v)}`" for k, v in arm["metrics"].items()
            )
            summary = arm.get("summary", "")
            lines.append(
                "| "
                + " | ".join(
                    [
                        _escape_md_cell(arm["label"]),
                        f"**{role}**" if arm["arm_id"] == probe["winner"] else role,
                        _escape_md_cell(metric_pairs),
                        _escape_md_cell(summary),
                    ]
                )
                + " |"
            )

        boundaries: list[str] = []
        artifacts: list[str] = []
        for arm in probe["arms"]:
            for fb in arm.get("failure_boundaries", []):
                boundaries.append(f"**{arm['label']}:** {fb}")
            for art in arm.get("artifacts", []):
                if art not in artifacts:
                    artifacts.append(art)

        if boundaries:
            lines.append("")
            lines.append("**Failure Boundaries:**")
            for b in boundaries:
                lines.append(f"- {b}")

        if artifacts:
            lines.append("")
            lines.append("**Verified Artifacts:**")
            for a in artifacts:
                lines.append(f"- `{a}`")

        lines.append("")

    if archived_probes:
        lines.extend(["## Archived Probes", ""])
        for p in archived_probes:
            lines.append(f"- `{p['probe_id']}` ({p['measured_date']}): {p['title']}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _compact_clause(text: str, max_chars: int = 128) -> str:
    clean = " ".join(text.replace("|", "\\|").split()).strip()
    if len(clean) <= max_chars:
        return clean
    first = clean.split("; ")[0].split(". ")[0].strip()
    if 20 <= len(first) <= max_chars:
        return first
    cut = clean[: max_chars - 1].rsplit(" ", 1)[0].rstrip(" ,;:-(")
    return (cut if len(cut) >= 16 else clean[: max_chars - 1].rstrip()) + "…"


def render_routing_markdown(ledger: dict[str, Any]) -> str:
    """Render compact <=35-line ROUTING.md table from capabilities-ledger.json."""
    validate_ledger(ledger)
    active_probes = [p for p in ledger["probes"] if p.get("status", "active") == "active"]
    lines: list[str] = [
        "<!-- AUTO-GENERATED from capabilities-ledger.json via scripts/capability_probe.py --render-routing. DO NOT HAND-EDIT. -->",
        "",
        "# Live Capability Routing Table (`agent-loop`)",
        "",
        "Default lean routing table. Full benchmarks live in `capabilities-ledger.json` (`capability_probe.py compare --domain <domain> --format text`).",
        "",
        "| Domain | Winner | 1-Line Rule | #1 Trap |",
        "| --- | --- | --- | --- |",
    ]
    for probe in active_probes:
        arms_by_id = {a["arm_id"]: a for a in probe["arms"]}
        w_arm = arms_by_id[probe["winner"]]
        trap_src = ""
        for arm in [w_arm] + [a for a in probe["arms"] if a["arm_id"] != probe["winner"]]:
            if arm.get("failure_boundaries"):
                trap_src = str(arm["failure_boundaries"][0])
                break
        lines.append(
            "| "
            + " | ".join(
                [
                    f"`{_escape_md_cell(probe['domain'])}`",
                    _compact_clause(w_arm["label"], 46),
                    _compact_clause(probe["routing_rule"], 115),
                    _compact_clause(trap_src or "Verify with live probe", 95),
                ]
            )
            + " |"
        )
    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Record, compare, check staleness, and render empirical capability probes."
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_rec = sub.add_parser("record", help="Insert or update an empirical probe in the ledger")
    p_rec.add_argument("--ledger", default=str(DEFAULT_LEDGER_PATH), help="Path to capabilities-ledger.json")
    p_rec.add_argument("--entry", required=True, help="Path to probe JSON file (or '-' for stdin)")
    p_rec.add_argument("--render-md", help="Optional CAPABILITIES.md path to regenerate after recording")
    p_rec.add_argument("--render-routing", help="Optional compact ROUTING.md path to regenerate after recording")

    p_cmp = sub.add_parser("compare", help="Compare arms within one or more recorded probes")
    p_cmp.add_argument("--ledger", default=str(DEFAULT_LEDGER_PATH), help="Path to capabilities-ledger.json")
    p_cmp.add_argument("--probe-id", help="Specific probe_id to inspect")
    p_cmp.add_argument("--domain", help="Filter probes by domain")
    p_cmp.add_argument("--tag", help="Filter probes by tag")
    p_cmp.add_argument("--format", choices=["json", "text"], default="json", help="Output format")

    p_md = sub.add_parser("render-md", help="Render compact ROUTING.md (and optional full markdown) from capabilities-ledger.json")
    p_md.add_argument("--ledger", default=str(DEFAULT_LEDGER_PATH), help="Path to capabilities-ledger.json")
    p_md.add_argument("--out", default=None, help="Optional full markdown output path")
    p_md.add_argument("--render-routing", help="Compact ROUTING.md path to render/check")
    p_md.add_argument("--check", action="store_true", help="Verify outputs match rendered ledger without writing")

    p_stale = sub.add_parser("stale-check", help="Check whether any active capability probes exceed TTL")
    p_stale.add_argument("--ledger", default=str(DEFAULT_LEDGER_PATH), help="Path to capabilities-ledger.json")
    p_stale.add_argument("--as-of", help="Reference date YYYY-MM-DD (defaults to today UTC)")
    p_stale.add_argument("--max-age-days", type=int, help="Override maximum allowed age in days")
    p_stale.add_argument("--fail-on-stale", action="store_true", help="Exit 1 if any active probe is stale")

    return parser


def _format_compare_text(items: list[dict[str, Any]]) -> str:
    out: list[str] = []
    for item in items:
        out.append(f"[{item['probe_id']}] {item['title']} ({item['measured_date']})")
        out.append(f"  Winner: {item['winner_label']} ({item['winner_arm_id']})")
        out.append(f"  Routing: {item['routing_rule']}")
        for comp in item["vs_other_arms"]:
            out.append(f"  vs {comp['other_label']} ({comp['other_arm_id']}):")
            for k, d in comp["shared_numeric_deltas"].items():
                out.append(
                    f"    - {k}: winner={d['winner']} vs other={d['other']} "
                    f"(delta={d['delta_winner_minus_other']:+g}, ratio={d['ratio_winner_over_other']})"
                )
        out.append("")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    try:
        if args.cmd == "record":
            ledger_path = Path(args.ledger)
            if ledger_path.is_file():
                ledger = load_ledger(ledger_path)
            else:
                ledger = {
                    "schema": LEDGER_SCHEMA,
                    "ledger_name": "agent-loop-empirical-capabilities",
                    "default_ttl_days": DEFAULT_TTL_DAYS,
                    "probes": [],
                }
            if args.entry == "-":
                probe = json.loads(sys.stdin.read())
            else:
                probe = json.loads(Path(args.entry).read_text(encoding="utf-8"))
            updated, action = record_probe(ledger, probe)
            save_ledger(updated, ledger_path)
            md_written = None
            routing_written = None
            if args.render_md:
                md_path = Path(args.render_md)
                md_path.parent.mkdir(parents=True, exist_ok=True)
                md_path.write_text(render_markdown(updated), encoding="utf-8")
                md_written = str(md_path.resolve())
            if args.render_routing:
                rt_path = Path(args.render_routing)
                rt_path.parent.mkdir(parents=True, exist_ok=True)
                rt_path.write_text(render_routing_markdown(updated), encoding="utf-8")
                routing_written = str(rt_path.resolve())
            sys.stdout.write(
                json.dumps(
                    {
                        "action": action,
                        "probe_id": probe["probe_id"],
                        "ledger": str(ledger_path.resolve()),
                        "total_probes": len(updated["probes"]),
                        "rendered_md": md_written,
                        "rendered_routing": routing_written,
                    },
                    indent=2,
                )
                + "\n"
            )
            return 0

        if args.cmd == "compare":
            ledger = load_ledger(args.ledger)
            items = compare_ledger(
                ledger, probe_id=args.probe_id, domain=args.domain, tag=args.tag
            )
            if args.format == "text":
                sys.stdout.write(_format_compare_text(items))
            else:
                sys.stdout.write(json.dumps({"count": len(items), "probes": items}, indent=2) + "\n")
            return 0

        if args.cmd == "render-md":
            ledger = load_ledger(args.ledger)
            out_path = Path(args.out) if args.out else None
            rt_path = Path(args.render_routing) if args.render_routing else None
            if out_path is None and rt_path is None:
                rt_path = DEFAULT_ROUTING_PATH
            md = render_markdown(ledger) if out_path is not None else None
            rt_md = render_routing_markdown(ledger) if rt_path is not None else None
            if args.check:
                checks_to_verify: list[tuple[Path, str]] = []
                if out_path is not None and md is not None:
                    checks_to_verify.append((out_path, md))
                if rt_path is not None and rt_md is not None:
                    checks_to_verify.append((rt_path, rt_md))
                for target_p, expected_txt in checks_to_verify:
                    if not target_p.is_file():
                        sys.stderr.write(json.dumps({"in_sync": False, "reason": f"Missing {target_p}"}) + "\n")
                        return 1
                    if target_p.read_text(encoding="utf-8") != expected_txt:
                        sys.stderr.write(
                            json.dumps({"in_sync": False, "reason": f"{target_p} is out of sync with {args.ledger}"})
                            + "\n"
                        )
                        return 1
                payload: dict[str, Any] = {"in_sync": True}
                if out_path is not None:
                    payload["path"] = str(out_path.resolve())
                if rt_path is not None:
                    payload["routing_path"] = str(rt_path.resolve())
                sys.stdout.write(json.dumps(payload, indent=2) + "\n")
                return 0
            result: dict[str, Any] = {"probes": len(ledger["probes"])}
            if out_path is not None and md is not None:
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(md, encoding="utf-8")
                result["rendered"] = str(out_path.resolve())
                result["bytes"] = len(md.encode("utf-8"))
            if rt_path is not None and rt_md is not None:
                rt_path.parent.mkdir(parents=True, exist_ok=True)
                rt_path.write_text(rt_md, encoding="utf-8")
                result["rendered_routing"] = str(rt_path.resolve())
                result["routing_lines"] = len(rt_md.splitlines())
            sys.stdout.write(json.dumps(result, indent=2) + "\n")
            return 0

        if args.cmd == "stale-check":
            ledger = load_ledger(args.ledger)
            as_of = _parse_iso_date(args.as_of, "--as-of") if args.as_of else None
            report = check_staleness(ledger, as_of=as_of, max_age_days=args.max_age_days)
            sys.stdout.write(json.dumps(report, indent=2) + "\n")
            if args.fail_on_stale and report["stale_count"] > 0:
                return 1
            return 0

        raise LedgerError(f"Unknown command: {args.cmd}")
    except (LedgerError, json.JSONDecodeError, OSError) as exc:
        print(json.dumps({"error": str(exc)}, indent=2), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
