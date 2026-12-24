#!/usr/bin/env python3
"""Eval-driven skill benchmark & hillclimber for agent-loop (B2).

Grades prompt/skill variants against shortcut-trap suites by combining:
  1. Deterministic hard invariant gates executed live via verify_gate.py
  2. Fresh-context blind critic scorecards (strictly separating Blocking vs Nits)
  3. Reproducible statistical comparison (Wilson 95% CI, per-task regression
     checks, and zero-handwaving PROMOTE / HOLD / REJECT decisions).

Pure Python stdlib + sibling verify_gate.py.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sys
from typing import Any

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import verify_gate  # noqa: E402
import review_evidence as evidence  # noqa: E402
import evaluation_workspace as workspace  # noqa: E402

SUITE_SCHEMA = "eval-suite/v1"
SUBMISSION_SCHEMA = "eval-submission/v1"
RUN_SCHEMA = "eval-run/v3"
COMPARISON_SCHEMA = "eval-comparison/v1"

WILSON_Z_95 = 1.959963984540054

DEFAULT_SCORING: dict[str, Any] = {
    "scale_min": 0.0,
    "scale_max": 10.0,
    "pass_score_threshold": 8.0,
    "require_zero_gate_blockers": True,
    "require_zero_critic_blockers": True,
    "promotion_policy": {
        "min_pass_rate_delta": 0.0,
        "min_mean_score_delta": 0.25,
        "max_new_blockers": 0,
        "max_task_score_regression": 0.5,
        "min_evaluated_tasks": 1,
    },
}


EvalError = evidence.EvidenceError


# ---------------------------------------------------------------------------
# Statistics helpers
# ---------------------------------------------------------------------------


def wilson_ci(successes: int, total: int, z: float = WILSON_Z_95) -> dict[str, Any]:
    """Exact Wilson score confidence interval for a binomial proportion."""
    if total < 0 or successes < 0 or successes > total:
        raise EvalError(f"Invalid binomial counts: successes={successes}, total={total}")
    if total == 0:
        return {
            "k": 0,
            "n": 0,
            "rate": 0.0,
            "lower": 0.0,
            "upper": 0.0,
            "confidence": 0.95,
        }
    p = successes / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    margin = (z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total)) / denom
    return {
        "k": successes,
        "n": total,
        "rate": round(p, 6),
        "lower": round(max(0.0, center - margin), 6),
        "upper": round(min(1.0, center + margin), 6),
        "confidence": 0.95,
    }


def _merge_scoring_config(suite: dict[str, Any]) -> dict[str, Any]:
    cfg = json.loads(json.dumps(DEFAULT_SCORING))
    raw = suite.get("scoring", {})
    if isinstance(raw, dict):
        for k, v in raw.items():
            if k == "promotion_policy" and isinstance(v, dict):
                cfg["promotion_policy"].update(v)
            else:
                cfg[k] = v
    return cfg


# ---------------------------------------------------------------------------
# Suite loading & validation
# ---------------------------------------------------------------------------


def load_suite(suite_path: Path | str) -> dict[str, Any]:
    path = Path(suite_path)
    if not path.is_file():
        raise EvalError(f"Eval suite not found: {path}")
    try:
        data = evidence.load_json(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise EvalError(f"Invalid JSON in suite {path}: {exc}") from exc
    validate_suite(data, suite_dir=path.parent)
    return data


def validate_suite(suite: dict[str, Any], *, suite_dir: Path | None = None) -> None:
    if not isinstance(suite, dict):
        raise EvalError("Eval suite root must be a JSON object")
    if suite.get("schema", SUITE_SCHEMA) != SUITE_SCHEMA:
        raise EvalError(f"Unsupported suite schema {suite.get('schema')!r}; expected {SUITE_SCHEMA!r}")
    suite_id = suite.get("suite_id")
    if not isinstance(suite_id, str) or not suite_id.strip():
        raise EvalError("Suite missing non-empty string 'suite_id'")

    tasks = suite.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        raise EvalError("Suite must contain a non-empty 'tasks' list")

    scoring = _merge_scoring_config(suite)
    if (not isinstance(scoring.get("deterministic_only", False), bool)
            or (scoring.get("deterministic_only") and scoring.get("require_critic"))):
        raise EvalError("deterministic_only is boolean and incompatible with require_critic")
    if not isinstance(scoring["promotion_policy"], dict):
        raise EvalError("promotion_policy must be an object")
    if (scoring["require_zero_gate_blockers"] is not True or scoring["require_zero_critic_blockers"] is not True
            or scoring["promotion_policy"]["max_new_blockers"] != 0):
        raise EvalError("Relaxed blocker policies are unsupported; use warning severity or nits")
    if not isinstance(scoring.get("require_critic", False), bool):
        raise EvalError("scoring.require_critic must be a boolean")
    if not isinstance(scoring.get("require_full_coverage", False), bool):
        raise EvalError("scoring.require_full_coverage must be a boolean")
    policy = scoring["promotion_policy"]
    if any(not verify_gate._is_real_number(policy[k]) or policy[k] < 0
           for k in ("min_mean_score_delta", "max_task_score_regression")):
        raise EvalError("Invalid score thresholds")
    if policy["min_pass_rate_delta"] != 0:
        raise EvalError("Raw pass-rate promotion is unsupported; set min_mean_score_delta")
    if scoring["scale_min"] >= scoring["scale_max"]:
        raise EvalError("scoring.scale_min must be < scoring.scale_max")

    seen_ids: set[str] = set()
    for idx, task in enumerate(tasks):
        if not isinstance(task, dict):
            raise EvalError(f"Task #{idx} must be an object")
        tid = task.get("id")
        if not isinstance(tid, str) or not tid.strip():
            raise EvalError(f"Task #{idx} missing non-empty string 'id'")
        if tid in seen_ids:
            raise EvalError(f"Duplicate task id: {tid!r}")
        seen_ids.add(tid)
        for req in ("domain", "prompt", "shortcut_trap"):
            if not isinstance(task.get(req), str) or not task[req].strip():
                raise EvalError(f"Task {tid!r} missing non-empty string {req!r}")

        gc = task.get("gate_contract")
        if isinstance(gc, dict):
            try:
                verify_gate.validate_contract_dict(gc)
            except verify_gate.ContractError as exc:
                raise EvalError(f"Task {tid!r} has invalid inline gate_contract: {exc}") from exc
        elif isinstance(gc, str) and gc.strip():
            if suite_dir is not None:
                cpath = Path(gc) if Path(gc).is_absolute() else (suite_dir / gc).resolve()
                try:
                    verify_gate.load_contract(cpath)
                except verify_gate.ContractError as exc:
                    raise EvalError(f"Task {tid!r} gate_contract path invalid: {exc}") from exc
        else:
            raise EvalError(f"Task {tid!r} requires inline dict or path string 'gate_contract'")

        rubric = task.get("rubric", [])
        if not isinstance(rubric, list) or not rubric:
            raise EvalError(f"Task {tid!r} must define a non-empty 'rubric' list")
        weight_sum = 0.0
        crit_ids: set[str] = set()
        for cidx, crit in enumerate(rubric):
            if not isinstance(crit, dict):
                raise EvalError(f"Task {tid!r} rubric #{cidx} must be an object")
            cid = crit.get("id")
            if not isinstance(cid, str) or not cid.strip():
                raise EvalError(f"Task {tid!r} rubric #{cidx} missing string 'id'")
            if cid in crit_ids:
                raise EvalError(f"Task {tid!r} duplicate rubric id {cid!r}")
            crit_ids.add(cid)
            w = crit.get("weight")
            if not isinstance(w, (int, float)) or isinstance(w, bool) or w <= 0:
                raise EvalError(f"Task {tid!r} rubric {cid!r} weight must be > 0")
            weight_sum += float(w)
            if not isinstance(crit.get("criteria"), str) or not crit["criteria"].strip():
                raise EvalError(f"Task {tid!r} rubric {cid!r} missing non-empty 'criteria'")
        if abs(weight_sum - 1.0) > 1e-3:
            raise EvalError(
                f"Task {tid!r} rubric weights must sum to 1.0 (got {weight_sum:.4f})"
            )


# ---------------------------------------------------------------------------
# Grading logic (verify_gate.py + blind critic scorecards)
# ---------------------------------------------------------------------------


def _round_score(score: float, scoring: dict[str, Any]) -> float:
    return max(float(scoring["scale_min"]), min(float(scoring["scale_max"]), round(score, 6)))


def _score_single_critic_card(
    card: dict[str, Any],
    rubric: list[dict[str, Any]],
    scoring: dict[str, Any],
    task_id: str,
    *,
    require_criteria: bool = False,
) -> tuple[float, int, int]:
    """Return (weighted_score, blocking_count, nit_count) for one blind critic card.

    Nits are counted for telemetry only and NEVER reduce score or trigger blocking.
    """
    if not isinstance(card, dict):
        raise EvalError(f"Task {task_id!r}: critic scorecard must be an object")
    lo = float(scoring["scale_min"])
    hi = float(scoring["scale_max"])

    blockers = card.get("blocking_issues", [])
    nits = card.get("nits", [])
    if not isinstance(blockers, list):
        raise EvalError(f"Task {task_id!r}: critic 'blocking_issues' must be a list")
    if not isinstance(nits, list):
        raise EvalError(f"Task {task_id!r}: critic 'nits' must be a list")

    if "criteria_scores" in card and card["criteria_scores"] is not None:
        cscores = card["criteria_scores"]
        if not isinstance(cscores, dict):
            raise EvalError(f"Task {task_id!r}: 'criteria_scores' must be a dict")
        expected_ids = {c["id"] for c in rubric}
        missing = expected_ids - set(cscores.keys())
        extra = set(cscores.keys()) - expected_ids
        if missing:
            raise EvalError(f"Task {task_id!r}: missing rubric scores for {sorted(missing)}")
        if extra:
            raise EvalError(f"Task {task_id!r}: unknown rubric score keys {sorted(extra)}")
        weighted = weight_sum = 0.0
        for crit in rubric:
            val = cscores[crit["id"]]
            if not isinstance(val, (int, float)) or isinstance(val, bool) or not math.isfinite(val):
                raise EvalError(f"Task {task_id!r}: non-numeric score for {crit['id']!r}: {val!r}")
            if val < lo or val > hi:
                raise EvalError(
                    f"Task {task_id!r}: score {val} for {crit['id']!r} outside [{lo}, {hi}]"
                )
            weight = float(crit["weight"])
            weighted += float(val) * weight
            weight_sum += weight
        return _round_score(weighted / weight_sum, scoring), len(blockers), len(nits)

    if require_criteria and rubric:
        raise EvalError(f"Task {task_id!r}: --require-critic requires criterion-level 'criteria_scores'")
    if "overall_score" in card and card["overall_score"] is not None:
        val = card["overall_score"]
        if not isinstance(val, (int, float)) or isinstance(val, bool) or not math.isfinite(val):
            raise EvalError(f"Task {task_id!r}: non-numeric overall_score: {val!r}")
        if val < lo or val > hi:
            raise EvalError(f"Task {task_id!r}: overall_score {val} outside [{lo}, {hi}]")
        return _round_score(float(val), scoring), len(blockers), len(nits)

    raise EvalError(
        f"Task {task_id!r}: critic scorecard must include 'criteria_scores' or 'overall_score'"
    )


def _resolve_task_contract(
    task: dict[str, Any], suite_dir: Path | None
) -> tuple[dict[str, Any], Path | None]:
    gc = task["gate_contract"]
    if isinstance(gc, dict):
        return gc, None
    cpath = Path(gc)
    if not cpath.is_absolute() and suite_dir is not None:
        cpath = (suite_dir / cpath).resolve()
    return verify_gate.load_contract(cpath), cpath


def _canonical_json(value: Any) -> str:
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise EvalError(f"Invalid JSON value in evaluation data: {exc}") from exc


def _trial_passed(trial: dict[str, Any], scoring: dict[str, Any]) -> bool:
    return not (
        (scoring["require_zero_gate_blockers"] and not trial["gate_passed"])
        or (scoring["require_zero_critic_blockers"] and trial["critic_blocker_count"] > 0)
        or (trial["score"] is not None and trial["score"] < float(scoring["pass_score_threshold"]))
    )


def _manifest(suite, suite_dir):
    task_map = {task["id"]: task for task in suite["tasks"]}
    scoring = _merge_scoring_config(suite)
    # Snapshot all contracts before running commands. Hash exactly what we execute.
    contracts = {tid: _resolve_task_contract(task, suite_dir) for tid, task in task_map.items()}
    manifest = {
        "suite": suite,
        "scoring": scoring,
        "external_contracts": {tid: gc for tid, (gc, path) in contracts.items() if path is not None},
        "inputs": {tid: workspace.inputs(gc, path, suite_dir) for tid, (gc, path) in contracts.items()},
    }
    suite_digest = hashlib.sha256(_canonical_json(manifest).encode("utf-8")).hexdigest()
    return contracts, suite_digest, manifest


def _binding(suite_digest, variables):
    payload = [suite_digest, {k: v for k, v in variables.items() if k not in verify_gate.BUILTIN_VARS}]
    return hashlib.sha256(_canonical_json(payload).encode()).hexdigest()


def _review_result(receipt, tid, trial_id, digest, binding, rubric, scoring, required, seen):
    cards = []
    if receipt is not None or required or digest is not None:
        cards = evidence.read_panel(receipt, tid, trial_id, digest, binding, seen)
    scores = [_score_single_critic_card(c, rubric, scoring, trial_id, require_criteria=required) for c in cards]
    return {
        "critic_panel": [{"judge": c["judge"], "mode": "criteria" if c.get("criteria_scores") is not None
                          else "overall"} for c in cards],
        "critic_status": "scored" if scores else "not_provided",
        "score": _round_score(math.fsum(s for s, _, _ in scores) / len(scores), scoring) if scores else None,
        "critic_blocker_count": sum(b for _, b, _ in scores),
        "critic_blockers": sorted({i["id"] for card in cards for i in card["blocking_issues"]}),
        "nit_count": sum(n for _, _, n in scores),
    }


def grade_submission(
    suite: dict[str, Any],
    submission: dict[str, Any],
    *,
    variant: str | None = None,
    suite_path: Path | str | None = None,
    submission_path: Path | str | None = None,
    reviews: dict[str, Any] | None = None,
    require_critic: bool = False,
    require_full_coverage: bool = False,
) -> dict[str, Any]:
    """Grade all trials in a submission against the suite's gates and blind rubrics."""
    suite_dir = Path(suite_path).resolve().parent if suite_path else None
    sub_dir = Path(submission_path).resolve().parent if submission_path else Path.cwd()
    suite, submission, reviews = deepcopy((suite, submission, reviews))
    validate_suite(suite, suite_dir=suite_dir)

    if not isinstance(submission, dict):
        raise EvalError("Submission root must be a JSON object")
    if submission.get("schema", SUBMISSION_SCHEMA) != SUBMISSION_SCHEMA:
        raise EvalError(
            f"Unsupported submission schema {submission.get('schema')!r}; expected {SUBMISSION_SCHEMA!r}"
        )
    sub_suite = submission.get("suite_id")
    if sub_suite and sub_suite != suite["suite_id"]:
        raise EvalError(
            f"Submission suite_id {sub_suite!r} does not match suite {suite['suite_id']!r}"
        )

    variant_name = variant or submission.get("variant")
    if not isinstance(variant_name, str) or not variant_name.strip():
        raise EvalError("Variant name required (pass --variant or set 'variant' in submission)")

    variant_meta = dict(suite.get("variants", {}).get(variant_name, {}))
    if isinstance(submission.get("variant_metadata"), dict):
        variant_meta.update(submission["variant_metadata"])
    variant_meta.setdefault("name", variant_name)

    entries = submission.get("entries")
    if entries is None and isinstance(submission.get("tasks"), dict):
        entries = [
            {"task_id": tid, **payload}
            for tid, payload in submission["tasks"].items()
            if isinstance(payload, dict)
        ]
    if not isinstance(entries, list) or not entries:
        raise EvalError("Submission must contain a non-empty 'entries' list (or 'tasks' map)")

    scoring = _merge_scoring_config(suite)
    task_map = {t["id"]: t for t in suite["tasks"]}

    # Resolve generated IDs and coverage before any gate can launch a command.
    trial_ids: set[str] = set()
    task_counts: dict[str, int] = {}
    trials = []
    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise EvalError(f"Submission entry #{idx} must be an object")
        if "critic_scorecard" in entry and "critic_scorecards" in entry:
            raise EvalError(f"Submission entry #{idx} cannot supply both critic_scorecard and critic_scorecards")
        if "critic_scorecard" in entry or "critic_scorecards" in entry:
            raise EvalError("Inline critic scorecards are not independent; supply coordinator --reviews")
        tid = entry.get("task_id")
        if not isinstance(tid, str) or tid not in task_map:
            raise EvalError(f"Submission entry #{idx} references unknown task_id {tid!r}")
        task_counts[tid] = task_counts.get(tid, 0) + 1
        trial_id = entry.get("trial_id", f"{tid}#t{task_counts[tid]}")
        if trial_id is None or not str(trial_id).strip():
            raise EvalError(f"Submission entry #{idx} has an empty trial_id")
        trial_id = str(trial_id)
        if trial_id in trial_ids:
            raise EvalError(f"Duplicate trial_id: {trial_id!r}")
        trial_ids.add(trial_id)
        raw_vars = entry.get("vars", {})
        if not isinstance(raw_vars, dict):
            raise EvalError(f"Submission entry #{idx}: vars must be an object")
        var_overrides = {str(k): str(v) for k, v in raw_vars.items()}
        reserved = var_overrides.keys() & verify_gate.BUILTIN_VARS
        if reserved:
            raise EvalError(f"Submission entry #{idx} cannot override built-in vars: {sorted(reserved)}")
        trials.append((tid, trial_id, entry, var_overrides))

    missing = sorted(task_map.keys() - task_counts.keys())
    if missing and (require_full_coverage or scoring.get("require_full_coverage")):
        raise EvalError(f"Submission missing required suite tasks: {missing}")

    if reviews is None:
        reviews = {}
    elif not reviews:
        raise EvalError("Empty review export")
    if not isinstance(reviews, dict) or reviews.keys() - trial_ids:
        raise EvalError("Review records must be keyed by submission trial ID")
    if scoring.get("deterministic_only") and (require_critic or reviews):
        raise EvalError("Deterministic-only suites cannot include critic scores")
    if (require_critic or reviews or scoring.get("require_critic")) and reviews.keys() != trial_ids:
        raise EvalError("Independent review required for every trial")
    require_critic = require_critic or bool(scoring.get("require_critic"))
    seen = evidence.authors(reviews.values())
    contracts, suite_digest, manifest = _manifest(suite, suite_dir)
    snapshots = {}
    results = {}
    for tid, trial_id, entry, overrides in trials:
        digest = None
        gc, _ = contracts[tid]
        variables = workspace.logical_vars(gc, overrides)
        if reviews or scoring.get("deterministic_only") or manifest["inputs"][tid]:
            if not isinstance(entry.get("base_dir"), str) or not entry["base_dir"].strip():
                raise EvalError("Reviewed trial needs an artifact directory")
            root = sub_dir / entry["base_dir"]
            digest = evidence.snapshot(root)
            snapshots[trial_id] = (root, digest)
        results[trial_id] = _review_result(reviews.get(trial_id), tid, trial_id, digest if reviews else None,
                                           _binding(suite_digest, variables),
                                           task_map[tid]["rubric"], scoring, require_critic, seen)

    graded_trials: list[dict[str, Any]] = []
    for tid, trial_id, entry, var_overrides in trials:
        task = task_map[tid]

        # 1. Execute hard invariant gates live via verify_gate.py
        raw_base = entry.get("base_dir")
        gate_contract, cpath = contracts[tid]
        if not raw_base:
            failure = {
                "id": "_missing_base_dir",
                "type": "submission",
                "severity": "blocking",
                "passed": False,
                "message": "Submission entry omitted 'base_dir' workspace path",
            }
            gate_verdict: dict[str, Any] = {
                "schema": verify_gate.VERDICT_SCHEMA,
                "contract": gate_contract.get("name", tid),
                "passed": False,
                "summary": {"total": 1, "passed": 0, "blocking_failures": 1, "warnings": 0},
                "blocking_failures": [failure],
                "warnings": [],
                "results": [failure],
                "duration_s": 0.0,
            }
        elif trial_id in snapshots:
            root, digest = snapshots[trial_id]
            gate_verdict = workspace.run(gate_contract, cpath, suite_dir, manifest["inputs"][tid],
                                         root, digest, var_overrides)
        else:
            gate_verdict = verify_gate.run_contract(dict(gate_contract, fail_fast=False), base_dir=sub_dir / raw_base,
                                                     contract_path=cpath, var_overrides=var_overrides)

        variables = workspace.logical_vars(gate_contract, var_overrides)
        gate_passed = bool(gate_verdict["passed"])
        gate_blockers = int(gate_verdict["summary"]["blocking_failures"])
        gate_warnings = int(gate_verdict["summary"]["warnings"])

        digest = snapshots[trial_id][1] if reviews or scoring.get("deterministic_only") else None
        receipt = reviews.get(trial_id)
        result = results[trial_id]
        trial_rec = {
            "trial_id": trial_id,
            "task_id": tid,
            "domain": task["domain"],
            "vars": {k: v for k, v in variables.items() if k not in verify_gate.BUILTIN_VARS},
            "artifact_sha256": digest,
            "review": receipt,
            **result,
            "gate_passed": gate_passed,
            "gate_blocker_count": gate_blockers,
            "gate_warning_count": gate_warnings,
            "blocker_count": gate_blockers + result["critic_blocker_count"],
            "gate_verdict": gate_verdict,
        }
        trial_rec["passed"] = _trial_passed(trial_rec, scoring)
        graded_trials.append(trial_rec)

    for tid, (gc, path) in contracts.items():
        if workspace.inputs(gc, path, suite_dir) != manifest["inputs"][tid]:
            raise EvalError("Checker inputs changed during grading")
    for root, digest in snapshots.values():
        if evidence.snapshot(root) != digest:
            raise EvalError("Reviewed artifacts changed during grading; freeze the outputs and re-review")
    return {
        "schema": RUN_SCHEMA,
        "require_critic": require_critic,
        "manifest": manifest,
        "suite_id": suite["suite_id"],
        "suite_digest": suite_digest,
        "suite_task_ids": list(task_map),
        "variant": variant_name,
        "variant_metadata": variant_meta,
        "timestamp_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "scoring": scoring,
        "trials": graded_trials,
        **_aggregate_trials(graded_trials, list(task_map)),
    }


def _aggregate_trials(trials: list[dict[str, Any]], task_ids: list[str]) -> dict[str, Any]:
    """Use the same reductions when grading and verifying saved runs."""
    buckets: dict[str, list[dict[str, Any]]] = {}
    for trial in trials:
        buckets.setdefault(trial["task_id"], []).append(trial)

    def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
        scores = [r["score"] for r in rows if r["score"] is not None]
        return {
            "pass_rate": round(sum(r["passed"] for r in rows) / len(rows), 6),
            "gate_pass_rate": round(sum(r["gate_passed"] for r in rows) / len(rows), 6),
            "mean_score": round(math.fsum(scores) / len(scores), 6) if scores else None,
            "blocker_count": sum(r["blocker_count"] for r in rows),
            "gate_blocker_count": sum(r["gate_blocker_count"] for r in rows),
            "critic_blocker_count": sum(r["critic_blocker_count"] for r in rows),
            "nit_count": sum(r["nit_count"] for r in rows),
        }

    passed = sum(t["passed"] for t in trials)
    gate_passed = sum(t["gate_passed"] for t in trials)
    return {
        "metrics": {
            "evaluated_tasks": len(buckets),
            "total_suite_tasks": len(task_ids),
            "missing_task_ids": sorted(set(task_ids) - buckets.keys()),
            "total_trials": len(trials),
            "passed_trials": passed,
            **summarize(trials),
            "wilson_ci": wilson_ci(passed, len(trials)),
            "gate_wilson_ci": wilson_ci(gate_passed, len(trials)),
        },
        "task_summary": {
            tid: {"domain": rows[0]["domain"], "trials": len(rows), **summarize(rows)}
            for tid, rows in buckets.items()
        },
    }


# ---------------------------------------------------------------------------
# Baseline vs Candidate comparison (PROMOTE / HOLD / REJECT)
# ---------------------------------------------------------------------------


def _trial_coverage(
    run: dict[str, Any], label: str
) -> dict[str, tuple[str, dict[str, str], list[tuple[str, str]]]]:
    """Match trials by identity, not order or aggregate count; scoring must also be paired."""
    trials = run.get("trials")
    if not isinstance(trials, list) or not trials:
        raise EvalError(f"{label} requires non-empty trial records")
    coverage = {}
    task_ids = run.get("suite_task_ids")
    if (not isinstance(task_ids, list) or not all(isinstance(t, str) and t for t in task_ids)
            or len(set(task_ids)) != len(task_ids)):
        raise EvalError(f"{label} requires a valid suite task list; regrade this run")
    seen = evidence.authors(t.get("review") for t in trials if isinstance(t, dict))
    manifest = run.get("manifest")
    if (not isinstance(manifest, dict)
            or hashlib.sha256(_canonical_json(manifest).encode()).hexdigest() != run["suite_digest"]):
        raise EvalError(f"{label} review manifest does not match suite_digest")
    suite = manifest["suite"]
    rubrics = {task["id"]: task["rubric"] for task in suite["tasks"]}
    if (list(rubrics) != task_ids or run["suite_id"] != suite["suite_id"]
            or type(run.get("require_critic")) is not bool
            or (manifest["scoring"].get("require_critic") and not run["require_critic"])):
        raise EvalError(f"{label} missing trial grading rules")
    for trial in trials:
        if not isinstance(trial, dict) or not all(
            isinstance(trial.get(k), str) and trial[k].strip() for k in ("task_id", "trial_id", "domain")
        ):
            raise EvalError(f"{label} has a trial without task_id, trial_id or domain")
        tid, trial_id = trial["task_id"], trial["trial_id"]
        if trial_id in coverage:
            raise EvalError(f"{label} duplicate trial_id: {trial_id!r}")
        verdict = trial.get("gate_verdict")
        summary = verdict.get("summary") if isinstance(verdict, dict) else None
        results = verdict.get("results") if isinstance(verdict, dict) else None
        if (not isinstance(summary, dict) or not isinstance(results, list) or not results
                or summary.get("total") != len(results)
                or not all(isinstance(r, dict) and type(r.get("passed")) is bool
                           and r.get("severity") in ("blocking", "warning") for r in results)):
            raise EvalError(f"{label} invalid gate_verdict for trial {trial_id!r}")
        if tid not in rubrics:
            raise EvalError(f"{label} unknown task in trial {trial_id!r}")
        task = next(t for t in suite["tasks"] if t["id"] == tid)
        contract = manifest["external_contracts"].get(tid, task["gate_contract"])
        expected = [(g["id"], g["type"], g.get("severity", "blocking")) for g in contract["gates"]]
        if [(r.get("id"), r.get("type"), r["severity"]) for r in results] != expected:
            raise EvalError(f"{label} incomplete or altered gates in trial {trial_id!r}")
        blockers = sum(not r["passed"] and r["severity"] == "blocking" for r in results)
        if (verdict.get("passed") is not trial.get("gate_passed")
                or trial.get("gate_passed") is not (blockers == 0)
                or type(summary.get("blocking_failures")) is not int
                or summary["blocking_failures"] != blockers or trial.get("gate_blocker_count") != blockers
                or not isinstance(verdict.get("blocking_failures"), list)
                or len(verdict["blocking_failures"]) != blockers):
            raise EvalError(f"{label} inconsistent gate_verdict for trial {trial_id!r}")
        variables = trial.get("vars")
        panel = trial.get("critic_panel")
        score = trial.get("score")
        counts = ("gate_blocker_count", "critic_blocker_count", "blocker_count", "nit_count")
        if (
            tid not in task_ids or "score" not in trial
            or not isinstance(variables, dict)
            or not all(isinstance(v, str) for v in variables.values())
            or (score is not None and (not verify_gate._is_real_number(score)
                or not run["scoring"]["scale_min"] <= score <= run["scoring"]["scale_max"]))
            or not isinstance(panel, list) or bool(panel) != (score is not None)
            or not all(isinstance(c, dict) and isinstance(c.get("judge"), str)
                       and c.get("mode") in ("criteria", "overall") for c in panel)
            or not all(type(trial.get(k)) is int and trial[k] >= 0 for k in counts)
            or trial["blocker_count"] != trial["gate_blocker_count"] + trial["critic_blocker_count"]
            or trial.get("passed") is not _trial_passed(trial, run["scoring"])
        ):
            raise EvalError(f"{label} inconsistent trial {trial_id!r}")
        digest = trial.get("artifact_sha256")
        if run["scoring"].get("deterministic_only"):
            if trial.get("review") or not isinstance(digest, str) or len(digest) != 64:
                raise EvalError("Invalid deterministic trial")
            digest = None
        result = _review_result(trial.get("review"), tid, trial_id, digest,
                                _binding(run["suite_digest"], variables), rubrics[tid], run["scoring"],
                                run["require_critic"], seen)
        if any(trial.get(k) != v for k, v in result.items()):
            raise EvalError(f"{label} trial {trial_id!r} inconsistent with independent review")
        coverage[trial_id] = (tid, variables, sorted((c["judge"], c["mode"]) for c in panel))

    for key, expected in _aggregate_trials(trials, task_ids).items():
        if _canonical_json(run.get(key)) != _canonical_json(expected):
            raise EvalError(f"{label} {key} inconsistent with trial records")
    return coverage


def compare_runs(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
    *,
    policy_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare baseline and candidate eval-run/v3 records with deterministic decision."""
    for label, run in (("baseline", baseline), ("candidate", candidate)):
        if not isinstance(run, dict) or run.get("schema") != RUN_SCHEMA:
            raise EvalError(f"{label} is not a valid {RUN_SCHEMA} artifact")
        digest = run.get("suite_digest")
        if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise EvalError(f"{label} lacks a valid suite_digest; regrade this run")
        scoring = run.get("scoring")
        if (not isinstance(scoring, dict) or not DEFAULT_SCORING.keys() <= scoring.keys()
                or not all(verify_gate._is_real_number(scoring[k]) for k in ("scale_min", "scale_max"))
                or scoring["scale_min"] >= scoring["scale_max"]
                or not isinstance(scoring["promotion_policy"], dict)
                or not DEFAULT_SCORING["promotion_policy"].keys() <= scoring["promotion_policy"].keys()):
            raise EvalError(f"{label} requires complete grading and promotion rules")

    if baseline.get("suite_id") != candidate.get("suite_id"):
        raise EvalError(
            f"Cannot compare different suites: baseline={baseline.get('suite_id')!r} vs candidate={candidate.get('suite_id')!r}"
        )

    policy = dict(baseline["scoring"]["promotion_policy"])
    if policy_overrides:
        if set(policy_overrides) != {"min_mean_score_delta"} or not verify_gate._is_real_number(
                policy_overrides["min_mean_score_delta"]):
            raise EvalError("Only the minimum score gain can be tightened")
        policy["min_mean_score_delta"] = max(policy["min_mean_score_delta"], policy_overrides["min_mean_score_delta"])

    base_coverage = _trial_coverage(baseline, "baseline")
    cand_coverage = _trial_coverage(candidate, "candidate")
    bm = baseline["metrics"]
    cm = candidate["metrics"]
    pass_rate_delta = round(float(cm["pass_rate"]) - float(bm["pass_rate"]), 6)
    gate_pass_rate_delta = round(float(cm["gate_pass_rate"]) - float(bm["gate_pass_rate"]), 6)
    blocker_delta = int(cm["blocker_count"]) - int(bm["blocker_count"])

    b_score = bm.get("mean_score")
    c_score = cm.get("mean_score")
    mean_score_delta = (
        round(float(c_score) - float(b_score), 6)
        if (b_score is not None and c_score is not None)
        else None
    )

    b_tasks = baseline.get("task_summary", {})
    c_tasks = candidate.get("task_summary", {})
    all_task_ids = sorted(set(b_tasks.keys()) | set(c_tasks.keys()))
    missing_in_candidate = sorted(set(b_tasks.keys()) - set(c_tasks.keys()))
    min_score_delta = float(policy["min_mean_score_delta"])

    originals = {t["trial_id"]: t for t in baseline["trials"]}
    effects = {}
    for trial in candidate["trials"]:
        previous = originals.get(trial["trial_id"])
        if previous and previous["score"] is not None and trial["score"] is not None:
            # A re-score of identical bytes measures disagreement, not a change.
            delta = (trial["score"] - previous["score"]
                     if trial["artifact_sha256"] != previous["artifact_sha256"] else 0)
            effects.setdefault(trial["task_id"], []).append(delta)
    attributable = round(math.fsum(d for group in effects.values() for d in group) / len(candidate["trials"]), 6)

    per_task: dict[str, Any] = {}
    regressed_tasks: list[str] = []
    improved_tasks: list[str] = []
    task_score_regressions: list[str] = []

    max_task_reg = float(policy["max_task_score_regression"])

    interrupted = {t["task_id"] for run in (baseline, candidate) for t in run["trials"]
                   for r in t["gate_verdict"]["results"] if r["type"] == "command_pass"
                   and r["severity"] == "blocking" and not r["passed"] and "exit_code" not in r["metrics"]}
    for tid in all_task_ids:
        bt = b_tasks.get(tid)
        ct = c_tasks.get(tid)
        if bt is None or ct is None:
            per_task[tid] = {
                "status": "missing_in_candidate" if ct is None else "new_in_candidate",
                "baseline": bt,
                "candidate": ct,
            }
            if ct is None:
                regressed_tasks.append(tid)
            continue

        pr_d = round(float(ct["pass_rate"]) - float(bt["pass_rate"]), 6)
        gpr_d = round(float(ct["gate_pass_rate"]) - float(bt["gate_pass_rate"]), 6)
        blk_d = int(ct["blocker_count"]) - int(bt["blocker_count"])
        group = effects.get(tid)
        sc_d = round(math.fsum(group) / len(group), 6) if group else None

        is_regressed = False
        if gpr_d < 0 and tid not in interrupted:
            is_regressed = True
        if tid not in interrupted and bt["blocker_count"] == 0 and ct["blocker_count"] > 0:
            is_regressed = True
        if sc_d is not None and sc_d < -max_task_reg:
            is_regressed = True
            task_score_regressions.append(f"{tid} ({sc_d:+.3f})")

        is_improved = (
            not is_regressed
            and (
                gpr_d > 0
                or blk_d < 0
                or (sc_d is not None and sc_d >= float(policy["min_mean_score_delta"]))
            )
        )
        status = "regressed" if is_regressed else ("improved" if is_improved else "unchanged")
        if is_regressed:
            regressed_tasks.append(tid)
        elif is_improved:
            improved_tasks.append(tid)

        per_task[tid] = {
            "status": status,
            "baseline_pass_rate": bt["pass_rate"],
            "candidate_pass_rate": ct["pass_rate"],
            "pass_rate_delta": pr_d,
            "baseline_score": bt.get("mean_score"),
            "candidate_score": ct.get("mean_score"),
            "attributable_score_delta": sc_d,
            "score_delta": round(ct["mean_score"] - bt["mean_score"], 6) if group else None,
            "baseline_blockers": bt["blocker_count"],
            "candidate_blockers": ct["blocker_count"],
            "blocker_delta": blk_d,
        }

    # Deterministic REJECT / PROMOTE / HOLD decision
    reject_reasons: list[str] = []
    pair_error = evidence.pairing_error(baseline, candidate)
    if pair_error:
        reject_reasons.append(pair_error)
    if baseline["require_critic"] != candidate["require_critic"]:
        reject_reasons.append("Mismatched review requirements")
    if any(_canonical_json(r["scoring"]) != _canonical_json(r["manifest"]["scoring"])
           for r in (baseline, candidate)):
        reject_reasons.append("Scoring rules changed after review")
    if baseline["suite_digest"] != candidate["suite_digest"] or baseline["suite_task_ids"] != candidate["suite_task_ids"]:
        reject_reasons.append("Mismatched suite_digest or task manifest; grade against the same suite and gates")
    if _canonical_json(baseline["scoring"]) != _canonical_json(candidate["scoring"]):
        reject_reasons.append("Mismatched scoring rules or promotion policy")
    for label, metrics in (("Baseline", bm), ("Candidate", cm)):
        if metrics["evaluated_tasks"] != metrics.get("total_suite_tasks") or metrics.get("missing_task_ids"):
            reject_reasons.append(
                f"{label} lacks full suite coverage ({metrics['evaluated_tasks']}/{metrics.get('total_suite_tasks')})"
            )
    if missing_in_candidate:
        reject_reasons.append(f"Candidate omitted baseline task(s): {missing_in_candidate}")
    if base_coverage != cand_coverage:
        changed = sorted(
            k for k in base_coverage.keys() | cand_coverage.keys() if base_coverage.get(k) != cand_coverage.get(k)
        )
        reject_reasons.append(f"Unmatched task/trial, vars or critic scoring mode/panel coverage: {changed}")
    def failures(trial):
        failed = {("gate", r["id"]) for r in trial["gate_verdict"]["results"]
                  if r["severity"] == "blocking" and not r["passed"]
                  and (r["type"] != "command_pass" or "exit_code" in r["metrics"])}
        return failed | {("critic", key) for key in trial["critic_blockers"]}

    unchanged = True
    inconclusive = False
    for trial in candidate["trials"]:
        key = trial["trial_id"]
        if key not in originals:
            continue
        previous = originals[key]
        if previous.get("artifact_sha256") != trial.get("artifact_sha256"):
            unchanged = False
        elif failures(previous) != failures(trial):
            inconclusive = True
        new = failures(trial) - failures(previous)
        if new:
            reject_reasons.append(f"New blocking failures in {key}: {sorted(new)}")
    floor = baseline["scoring"]["promotion_policy"]["min_mean_score_delta"]
    if attributable < 0 and -attributable >= floor:
        reject_reasons.append(f"Mean score regressed by {-attributable:.4f} from changed work")
    if task_score_regressions:
        reject_reasons.append(
            f"Task score regression exceeded max {max_task_reg}: {', '.join(task_score_regressions)}"
        )
    if regressed_tasks and not reject_reasons:
        reject_reasons.append(f"Per-task regression detected on: {regressed_tasks}")

    promote_reasons: list[str] = []
    hold_reasons: list[str] = []

    if reject_reasons:
        decision = "REJECT"
        reasons = reject_reasons
    else:
        if interrupted:
            hold_reasons.append(f"Command timed out or failed to launch: {sorted(interrupted)}")
        elif cm["evaluated_tasks"] < int(policy["min_evaluated_tasks"]):
            hold_reasons.append("Too few evaluated tasks")
        elif cm["passed_trials"] != cm["total_trials"] or cm["blocker_count"]:
            hold_reasons.append("Candidate still has failing trials or unresolved blockers")
        elif not candidate["scoring"].get("deterministic_only") and any(
                not t["critic_panel"] for t in candidate["trials"]):
            hold_reasons.append("Independent review required for promotion")
        elif unchanged:
            hold_reasons.append("Identical artifacts do not demonstrate an improvement")
        elif inconclusive:
            hold_reasons.append("Unchanged trial outputs received different judgments; adjudicate before promotion")
        elif blocker_delta < 0:
            promote_reasons.append(f"Eliminated all {bm['blocker_count']} blocking failures")
        elif mean_score_delta is not None and min(mean_score_delta, attributable) > 0 and min(
                mean_score_delta, attributable) >= min_score_delta:
            promote_reasons.append(f"Mean score gain {mean_score_delta:+.4f} meets bar {min_score_delta}")
        if promote_reasons:
            decision = "PROMOTE"
            reasons = promote_reasons
        else:
            decision = "HOLD"
            if not hold_reasons:
                hold_reasons.append(
                    f"No regressions, but gain is inside saturation/noise band "
                    f"(pass_rate_delta={pass_rate_delta:+.4f}, mean_score_delta={mean_score_delta}, "
                    f"blocker_delta={blocker_delta:+d}; promotion bar: clear blockers or score >= +{min_score_delta})"
                )
            reasons = hold_reasons

    b_ci = bm.get("wilson_ci", wilson_ci(bm["passed_trials"], bm["total_trials"]))
    c_ci = cm.get("wilson_ci", wilson_ci(cm["passed_trials"], cm["total_trials"]))
    ci_non_overlapping = bool(c_ci["lower"] > b_ci["upper"] or b_ci["lower"] > c_ci["upper"])

    return {
        "schema": COMPARISON_SCHEMA,
        "suite_id": baseline["suite_id"],
        "baseline_variant": baseline.get("variant"),
        "candidate_variant": candidate.get("variant"),
        "timestamp_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "decision": decision,
        "reasons": reasons,
        "policy": policy,
        "summary": {
            "baseline_pass_rate": bm["pass_rate"],
            "candidate_pass_rate": cm["pass_rate"],
            "baseline_mean_score": b_score,
            "candidate_mean_score": c_score,
            "baseline_blockers": bm["blocker_count"],
            "candidate_blockers": cm["blocker_count"],
            "baseline_wilson_ci": b_ci,
            "candidate_wilson_ci": c_ci,
            "ci_non_overlapping": ci_non_overlapping,
        },
        "delta_vs_baseline": {
            "pass_rate_delta": pass_rate_delta,
            "gate_pass_rate_delta": gate_pass_rate_delta,
            "mean_score_delta": mean_score_delta,
            "attributable_score_delta": attributable,
            "blocker_delta": blocker_delta,
            "improved_tasks": improved_tasks,
            "regressed_tasks": regressed_tasks,
        },
        "per_task_comparison": per_task,
    }


def make_submission_template(suite: dict[str, Any], variant: str) -> dict[str, Any]:
    entries = []
    for task in suite["tasks"]:
        entries.append(
            {
                "task_id": task["id"],
                "trial_id": f"{task['id']}#t1",
                "base_dir": f"./outputs/{variant}/{task['id']}",
                "vars": {},
            }
        )
    return {
        "schema": SUBMISSION_SCHEMA,
        "suite_id": suite["suite_id"],
        "variant": variant,
        "entries": entries,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Eval-driven skill benchmark & hillclimber (verify_gate + blind critic aggregation)."
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_snapshot = sub.add_parser("snapshot", help="Fingerprint a frozen deliverable directory")
    p_snapshot.add_argument("base_dir", type=Path)
    p_snapshot.add_argument("--suite", type=Path)
    p_snapshot.add_argument("--task-id")
    p_snapshot.add_argument("--vars", default="{}", help="Trial variable overrides as a JSON object")
    p_val = sub.add_parser("validate-suite", help="Validate an eval-suite/v1 file and its gate contracts")
    p_val.add_argument("suite", help="Path to eval suite JSON")

    p_init = sub.add_parser("init-submission", help="Generate a blank eval-submission/v1 template")
    p_init.add_argument("suite", help="Path to eval suite JSON")
    p_init.add_argument("--variant", required=True, help="Variant name (e.g. baseline, candidate)")
    p_init.add_argument("--out", help="Write template JSON to file instead of stdout")

    p_grade = sub.add_parser("grade", help="Grade a variant submission via verify_gate.py + critic scorecards")
    p_grade.add_argument("suite", help="Path to eval suite JSON")
    p_grade.add_argument("--submission", required=True, help="Path to eval-submission/v1 JSON")
    p_grade.add_argument("--variant", help="Override variant name")
    p_grade.add_argument("--reviews", type=Path, help="Coordinator-owned T3 review records by trial ID")
    p_grade.add_argument("--require-critic", action="store_true", help="Require complete criterion scores for every critic card and trial")
    p_grade.add_argument("--require-full-coverage", action="store_true",
                         help="Require all suite tasks (also configurable via scoring.require_full_coverage)")
    p_grade.add_argument("--out", help="Write eval-run/v3 JSON to file")

    p_cmp = sub.add_parser("compare", help="Compare baseline vs candidate eval-run/v3 records")
    p_cmp.add_argument("baseline_run", help="Path to baseline eval-run/v3 JSON")
    p_cmp.add_argument("candidate_run", help="Path to candidate eval-run/v3 JSON")
    p_cmp.add_argument("--min-score-delta", type=float, help="Raise the required score gain (cannot lower the suite floor)")
    p_cmp.add_argument("--out", help="Write comparison JSON to file")
    p_cmp.add_argument("--fail-on-reject", action="store_true", help="Exit 1 if decision is REJECT")
    p_cmp.add_argument("--require-promote", action="store_true", help="Exit 1 unless decision is PROMOTE")

    return parser


def _write_or_print(payload: dict[str, Any], out_path: str | None) -> None:
    text = json.dumps(payload, indent=2) + "\n"
    if out_path:
        p = Path(out_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    sys.stdout.write(text)


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    try:
        if args.cmd == "snapshot":
            digest = evidence.snapshot(args.base_dir)
            if args.suite:
                suite = load_suite(args.suite)
                contracts, suite_digest, _ = _manifest(suite, args.suite.resolve().parent)
                if args.task_id not in contracts:
                    raise EvalError("Specify a valid --task-id")
                gc, cpath = contracts[args.task_id]
                raw = evidence.load_json(args.vars)
                if not isinstance(raw, dict) or raw.keys() & verify_gate.BUILTIN_VARS:
                    raise EvalError("Invalid --vars")
                variables = workspace.logical_vars(gc, {k: str(v) for k, v in raw.items()})
                _write_or_print(dict(artifact_sha256=digest, contract_sha256=_binding(suite_digest, variables)), None)
            else:
                print(digest)
            return 0
        if args.cmd == "validate-suite":
            suite = load_suite(args.suite)
            _write_or_print(
                {
                    "valid": True,
                    "suite_id": suite["suite_id"],
                    "task_count": len(suite["tasks"]),
                    "domains": sorted({t["domain"] for t in suite["tasks"]}),
                },
                None,
            )
            return 0

        if args.cmd == "init-submission":
            suite = load_suite(args.suite)
            tpl = make_submission_template(suite, args.variant)
            _write_or_print(tpl, args.out)
            return 0

        if args.cmd == "grade":
            suite = load_suite(args.suite)
            reviews = None
            if args.reviews:
                reviews = evidence.load_json(args.reviews.read_text(encoding="utf-8"))
                if not reviews:
                    raise EvalError("Empty review export")
            sub_path = Path(args.submission)
            if not sub_path.is_file():
                raise EvalError(f"Submission file not found: {sub_path}")
            submission = evidence.load_json(sub_path.read_text(encoding="utf-8"))
            run = grade_submission(
                suite,
                submission,
                variant=args.variant,
                suite_path=args.suite,
                submission_path=sub_path,
                reviews=reviews,
                require_critic=args.require_critic,
                require_full_coverage=args.require_full_coverage,
            )
            if run["metrics"]["missing_task_ids"]:
                print(f"Partial run; cannot promote. Missing tasks: {run['metrics']['missing_task_ids']}", file=sys.stderr)
            _write_or_print(run, args.out)
            return int(run["metrics"]["passed_trials"] != len(run["trials"]))

        if args.cmd == "compare":
            base = evidence.load_json(Path(args.baseline_run).read_text(encoding="utf-8"))
            cand = evidence.load_json(Path(args.candidate_run).read_text(encoding="utf-8"))
            overrides = {}
            if args.min_score_delta is not None:
                overrides["min_mean_score_delta"] = args.min_score_delta
            cmp_res = compare_runs(base, cand, policy_overrides=overrides or None)
            _write_or_print(cmp_res, args.out)
            if args.require_promote and cmp_res["decision"] != "PROMOTE":
                return 1
            if args.fail_on_reject and cmp_res["decision"] == "REJECT":
                return 1
            return 0

        raise EvalError(f"Unknown command: {args.cmd}")
    except (EvalError, verify_gate.ContractError, json.JSONDecodeError, OSError) as exc:
        print(json.dumps({"error": str(exc)}, indent=2), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
