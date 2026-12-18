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
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sys
from typing import Any

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import verify_gate  # noqa: E402

SUITE_SCHEMA = "eval-suite/v1"
SUBMISSION_SCHEMA = "eval-submission/v1"
RUN_SCHEMA = "eval-run/v1"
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


class EvalError(ValueError):
    """Raised on malformed suite, submission, or comparison inputs."""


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
        data = json.loads(path.read_text(encoding="utf-8"))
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


def _score_single_critic_card(
    card: dict[str, Any],
    rubric: list[dict[str, Any]],
    scoring: dict[str, Any],
    task_id: str,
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
        weighted = 0.0
        for crit in rubric:
            val = cscores[crit["id"]]
            if not isinstance(val, (int, float)) or isinstance(val, bool) or not math.isfinite(val):
                raise EvalError(f"Task {task_id!r}: non-numeric score for {crit['id']!r}: {val!r}")
            if val < lo or val > hi:
                raise EvalError(
                    f"Task {task_id!r}: score {val} for {crit['id']!r} outside [{lo}, {hi}]"
                )
            weighted += float(val) * float(crit["weight"])
        return round(weighted, 6), len(blockers), len(nits)

    if "overall_score" in card and card["overall_score"] is not None:
        val = card["overall_score"]
        if not isinstance(val, (int, float)) or isinstance(val, bool) or not math.isfinite(val):
            raise EvalError(f"Task {task_id!r}: non-numeric overall_score: {val!r}")
        if val < lo or val > hi:
            raise EvalError(f"Task {task_id!r}: overall_score {val} outside [{lo}, {hi}]")
        return round(float(val), 6), len(blockers), len(nits)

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


def grade_submission(
    suite: dict[str, Any],
    submission: dict[str, Any],
    *,
    variant: str | None = None,
    suite_path: Path | str | None = None,
    submission_path: Path | str | None = None,
    require_critic: bool = False,
) -> dict[str, Any]:
    """Grade all trials in a submission against the suite's gates and blind rubrics."""
    suite_dir = Path(suite_path).resolve().parent if suite_path else None
    sub_dir = Path(submission_path).resolve().parent if submission_path else Path.cwd()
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

    graded_trials: list[dict[str, Any]] = []
    per_task_buckets: dict[str, list[dict[str, Any]]] = {}

    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise EvalError(f"Submission entry #{idx} must be an object")
        tid = entry.get("task_id")
        if tid not in task_map:
            raise EvalError(f"Submission entry #{idx} references unknown task_id {tid!r}")
        task = task_map[tid]
        trial_id = str(entry.get("trial_id", f"{tid}#t{len(per_task_buckets.get(tid, [])) + 1}"))

        # 1. Execute hard invariant gates live via verify_gate.py
        raw_base = entry.get("base_dir")
        gate_contract, cpath = _resolve_task_contract(task, suite_dir)
        if not raw_base:
            gate_verdict: dict[str, Any] = {
                "schema": verify_gate.VERDICT_SCHEMA,
                "contract": gate_contract.get("name", tid),
                "passed": False,
                "summary": {"total": len(gate_contract["gates"]), "passed": 0, "blocking_failures": 1, "warnings": 0},
                "blocking_failures": [
                    {
                        "id": "_missing_base_dir",
                        "type": "submission",
                        "severity": "blocking",
                        "passed": False,
                        "message": "Submission entry omitted 'base_dir' workspace path",
                    }
                ],
                "warnings": [],
                "results": [],
                "duration_s": 0.0,
            }
        else:
            bpath = Path(str(raw_base))
            if not bpath.is_absolute():
                bpath = (sub_dir / bpath).resolve()
            var_overrides = {
                str(k): str(v) for k, v in (entry.get("vars") or {}).items()
            }
            gate_verdict = verify_gate.run_contract(
                gate_contract,
                base_dir=bpath,
                contract_path=cpath,
                var_overrides=var_overrides,
            )

        gate_passed = bool(gate_verdict["passed"])
        gate_blockers = int(gate_verdict["summary"]["blocking_failures"])
        gate_warnings = int(gate_verdict["summary"]["warnings"])

        # 2. Aggregate fresh-context blind critic scorecards (if provided)
        cards: list[dict[str, Any]] = []
        if "critic_scorecards" in entry and entry["critic_scorecards"] is not None:
            if not isinstance(entry["critic_scorecards"], list):
                raise EvalError(f"Trial {trial_id!r}: 'critic_scorecards' must be a list")
            cards = entry["critic_scorecards"]
        elif "critic_scorecard" in entry and entry["critic_scorecard"] is not None:
            cards = [entry["critic_scorecard"]]

        if require_critic and not cards:
            raise EvalError(f"Trial {trial_id!r}: critic scorecard required (--require-critic)")

        critic_score: float | None = None
        critic_blockers = 0
        nit_count = 0
        critic_status = "not_provided"
        if cards:
            scores: list[float] = []
            for card in cards:
                sc, bcnt, ncnt = _score_single_critic_card(card, task["rubric"], scoring, tid)
                scores.append(sc)
                critic_blockers += bcnt
                nit_count += ncnt
            critic_score = round(sum(scores) / len(scores), 6)
            critic_status = "scored"

        # 3. Combine deterministic verdict (nits NEVER block!)
        passed = True
        if scoring["require_zero_gate_blockers"] and not gate_passed:
            passed = False
        if scoring["require_zero_critic_blockers"] and critic_blockers > 0:
            passed = False
        if critic_score is not None and critic_score < float(scoring["pass_score_threshold"]):
            passed = False

        trial_rec = {
            "trial_id": trial_id,
            "task_id": tid,
            "domain": task["domain"],
            "passed": passed,
            "gate_passed": gate_passed,
            "gate_blocker_count": gate_blockers,
            "gate_warning_count": gate_warnings,
            "critic_status": critic_status,
            "score": critic_score,
            "critic_blocker_count": critic_blockers,
            "blocker_count": gate_blockers + critic_blockers,
            "nit_count": nit_count,
            "gate_verdict": gate_verdict,
        }
        graded_trials.append(trial_rec)
        per_task_buckets.setdefault(tid, []).append(trial_rec)

    # Aggregate run metrics
    total_trials = len(graded_trials)
    passed_trials = sum(1 for t in graded_trials if t["passed"])
    gate_passed_trials = sum(1 for t in graded_trials if t["gate_passed"])
    scored_vals = [t["score"] for t in graded_trials if t["score"] is not None]
    mean_score = round(sum(scored_vals) / len(scored_vals), 6) if scored_vals else None

    gate_blocker_total = sum(t["gate_blocker_count"] for t in graded_trials)
    critic_blocker_total = sum(t["critic_blocker_count"] for t in graded_trials)
    nit_total = sum(t["nit_count"] for t in graded_trials)

    task_summary: dict[str, Any] = {}
    for tid in [t["id"] for t in suite["tasks"] if t["id"] in per_task_buckets]:
        bucket = per_task_buckets[tid]
        b_pass = sum(1 for r in bucket if r["passed"])
        b_gate = sum(1 for r in bucket if r["gate_passed"])
        b_scores = [r["score"] for r in bucket if r["score"] is not None]
        task_summary[tid] = {
            "domain": bucket[0]["domain"],
            "trials": len(bucket),
            "pass_rate": round(b_pass / len(bucket), 6),
            "gate_pass_rate": round(b_gate / len(bucket), 6),
            "mean_score": round(sum(b_scores) / len(b_scores), 6) if b_scores else None,
            "blocker_count": sum(r["blocker_count"] for r in bucket),
            "gate_blocker_count": sum(r["gate_blocker_count"] for r in bucket),
            "critic_blocker_count": sum(r["critic_blocker_count"] for r in bucket),
            "nit_count": sum(r["nit_count"] for r in bucket),
        }

    return {
        "schema": RUN_SCHEMA,
        "suite_id": suite["suite_id"],
        "variant": variant_name,
        "variant_metadata": variant_meta,
        "timestamp_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "scoring": scoring,
        "metrics": {
            "evaluated_tasks": len(task_summary),
            "total_suite_tasks": len(suite["tasks"]),
            "total_trials": total_trials,
            "passed_trials": passed_trials,
            "pass_rate": round(passed_trials / total_trials, 6),
            "gate_pass_rate": round(gate_passed_trials / total_trials, 6),
            "blocker_count": gate_blocker_total + critic_blocker_total,
            "gate_blocker_count": gate_blocker_total,
            "critic_blocker_count": critic_blocker_total,
            "nit_count": nit_total,
            "mean_score": mean_score,
            "wilson_ci": wilson_ci(passed_trials, total_trials),
            "gate_wilson_ci": wilson_ci(gate_passed_trials, total_trials),
        },
        "task_summary": task_summary,
        "trials": graded_trials,
    }


# ---------------------------------------------------------------------------
# Baseline vs Candidate comparison (PROMOTE / HOLD / REJECT)
# ---------------------------------------------------------------------------


def compare_runs(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
    *,
    policy_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare baseline and candidate eval-run/v1 records with deterministic decision."""
    for label, run in (("baseline", baseline), ("candidate", candidate)):
        if not isinstance(run, dict) or run.get("schema") != RUN_SCHEMA:
            raise EvalError(f"{label} is not a valid {RUN_SCHEMA} artifact")

    if baseline.get("suite_id") != candidate.get("suite_id"):
        raise EvalError(
            f"Cannot compare different suites: baseline={baseline.get('suite_id')!r} vs candidate={candidate.get('suite_id')!r}"
        )

    policy = dict(DEFAULT_SCORING["promotion_policy"])
    base_pol = (baseline.get("scoring") or {}).get("promotion_policy")
    if isinstance(base_pol, dict):
        policy.update(base_pol)
    cand_pol = (candidate.get("scoring") or {}).get("promotion_policy")
    if isinstance(cand_pol, dict):
        policy.update(cand_pol)
    if policy_overrides:
        policy.update(policy_overrides)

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

    per_task: dict[str, Any] = {}
    regressed_tasks: list[str] = []
    improved_tasks: list[str] = []
    new_task_blockers: list[str] = []
    task_score_regressions: list[str] = []

    max_task_reg = float(policy["max_task_score_regression"])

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
        sc_d = (
            round(float(ct["mean_score"]) - float(bt["mean_score"]), 6)
            if (bt.get("mean_score") is not None and ct.get("mean_score") is not None)
            else None
        )

        is_regressed = False
        if pr_d < 0 or gpr_d < 0:
            is_regressed = True
        if bt["blocker_count"] == 0 and ct["blocker_count"] > 0:
            is_regressed = True
            new_task_blockers.append(tid)
        if sc_d is not None and sc_d < -max_task_reg:
            is_regressed = True
            task_score_regressions.append(f"{tid} ({sc_d:+.3f})")

        is_improved = (
            not is_regressed
            and (
                pr_d > 0
                or gpr_d > 0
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
            "score_delta": sc_d,
            "baseline_blockers": bt["blocker_count"],
            "candidate_blockers": ct["blocker_count"],
            "blocker_delta": blk_d,
        }

    # Deterministic REJECT / PROMOTE / HOLD decision
    reject_reasons: list[str] = []
    if missing_in_candidate:
        reject_reasons.append(f"Candidate omitted baseline task(s): {missing_in_candidate}")
    if blocker_delta > int(policy["max_new_blockers"]):
        reject_reasons.append(
            f"Total blockers increased ({bm['blocker_count']} -> {cm['blocker_count']}, delta={blocker_delta:+d})"
        )
    if new_task_blockers:
        reject_reasons.append(f"New blockers introduced on previously clean task(s): {new_task_blockers}")
    if pass_rate_delta < 0:
        reject_reasons.append(
            f"Overall pass_rate regressed ({bm['pass_rate']:.4f} -> {cm['pass_rate']:.4f}, delta={pass_rate_delta:+.4f})"
        )
    if gate_pass_rate_delta < 0:
        reject_reasons.append(
            f"Deterministic gate_pass_rate regressed ({bm['gate_pass_rate']:.4f} -> {cm['gate_pass_rate']:.4f})"
        )
    if mean_score_delta is not None and mean_score_delta < 0:
        reject_reasons.append(
            f"Mean critic score regressed ({b_score:.4f} -> {c_score:.4f}, delta={mean_score_delta:+.4f})"
        )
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
        min_tasks = int(policy["min_evaluated_tasks"])
        min_score_delta = float(policy["min_mean_score_delta"])
        min_pr_delta = float(policy["min_pass_rate_delta"])

        if cm["evaluated_tasks"] < min_tasks:
            hold_reasons.append(
                f"Evaluated tasks ({cm['evaluated_tasks']}) below minimum ({min_tasks})"
            )
        else:
            if pass_rate_delta > 0 and pass_rate_delta >= min_pr_delta:
                promote_reasons.append(
                    f"Pass rate improved ({bm['pass_rate']:.4f} -> {cm['pass_rate']:.4f}, delta={pass_rate_delta:+.4f})"
                )
            if gate_pass_rate_delta > 0:
                promote_reasons.append(
                    f"Hard-gate pass rate improved ({bm['gate_pass_rate']:.4f} -> {cm['gate_pass_rate']:.4f})"
                )
            if blocker_delta < 0 and cm["blocker_count"] == 0:
                promote_reasons.append(
                    f"Eliminated all blocking failures ({bm['blocker_count']} -> 0)"
                )
            if mean_score_delta is not None and mean_score_delta >= min_score_delta:
                promote_reasons.append(
                    f"Mean score gain ({mean_score_delta:+.4f}) meets/exceeds promotion bar (>= +{min_score_delta})"
                )

        if promote_reasons:
            decision = "PROMOTE"
            reasons = promote_reasons
        else:
            decision = "HOLD"
            if not hold_reasons:
                hold_reasons.append(
                    f"No regressions, but gain is inside saturation/noise band "
                    f"(pass_rate_delta={pass_rate_delta:+.4f}, mean_score_delta={mean_score_delta}, "
                    f"blocker_delta={blocker_delta:+d}; promotion bar: pass_rate > 0 or score >= +{min_score_delta})"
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
                "critic_scorecard": {
                    "judge": "fresh-blind-xhigh",
                    "criteria_scores": {c["id"]: 0.0 for c in task["rubric"]},
                    "blocking_issues": [],
                    "nits": [],
                },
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
    p_grade.add_argument("--require-critic", action="store_true", help="Fail if any trial lacks a critic scorecard")
    p_grade.add_argument("--out", help="Write eval-run/v1 JSON to file")

    p_cmp = sub.add_parser("compare", help="Compare baseline vs candidate eval-run/v1 records")
    p_cmp.add_argument("baseline_run", help="Path to baseline eval-run/v1 JSON")
    p_cmp.add_argument("candidate_run", help="Path to candidate eval-run/v1 JSON")
    p_cmp.add_argument("--min-score-delta", type=float, help="Override promotion min_mean_score_delta")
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
            sub_path = Path(args.submission)
            if not sub_path.is_file():
                raise EvalError(f"Submission file not found: {sub_path}")
            submission = json.loads(sub_path.read_text(encoding="utf-8"))
            run = grade_submission(
                suite,
                submission,
                variant=args.variant,
                suite_path=args.suite,
                submission_path=sub_path,
                require_critic=args.require_critic,
            )
            _write_or_print(run, args.out)
            return 0

        if args.cmd == "compare":
            base = json.loads(Path(args.baseline_run).read_text(encoding="utf-8"))
            cand = json.loads(Path(args.candidate_run).read_text(encoding="utf-8"))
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
