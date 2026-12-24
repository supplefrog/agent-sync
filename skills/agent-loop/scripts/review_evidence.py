"""Check orchestrator-supplied T3 completions, never builder-supplied grades.

The coordinator is the trust boundary: offline exports aren't authenticated.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
from urllib.parse import quote


class EvidenceError(ValueError):
    pass


def load_json(data):
    def unique(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise EvidenceError(f"Duplicate JSON key: {key}")
            obj[key] = value
        return obj
    return json.loads(data, object_pairs_hook=unique)


def snapshot(root: Path) -> str:
    """Hash a frozen deliverable directory, including relative names and file boundaries."""
    def fail(error):
        raise error

    def linked(path):
        return path.is_symlink() or getattr(path, "is_junction", lambda: False)()

    if not root.is_dir() or linked(root):
        raise EvidenceError(f"Expected a regular artifact directory: {root}")
    manifest = []
    for directory, folders, files in os.walk(root, onerror=fail):
        for name in folders + files:
            path = Path(directory) / name
            if linked(path):
                raise EvidenceError(f"Linked artifact: {path}")
        for name in files:
            path = Path(directory) / name
            if not path.is_file():
                raise EvidenceError(f"Not a regular artifact: {path}")
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
            manifest.append((path.relative_to(root).as_posix(), digest.hexdigest()))
    if not manifest:
        raise EvidenceError(f"Empty artifact directory: {root}")
    return hashlib.sha256(json.dumps(sorted(manifest), separators=(",", ":")).encode()).hexdigest()


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"(?:(?:thread|mcp):[!-~]+|[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})", value, re.I
    ):
        raise EvidenceError("Expected a thread ID, not a model, task or node ID")
    return value.casefold()


def _scorecard(summary, arm):
    if not isinstance(summary, str):
        raise EvidenceError("Missing scorecard")
    fenced = re.fullmatch(r"\s*```(?:json)?[ \t]*\r?\n(.*?)\r?\n```\s*", summary, re.S)
    card = load_json(fenced[1] if fenced else summary)
    if arm is not None:
        if (arm not in ("K", "L") or not isinstance(card, dict) or set(card) != {"K", "L"}
                or not all(isinstance(c, dict) for c in card.values())):
            raise EvidenceError("Expected exactly two blind scorecards K and L")
        card = card[arm]
    return card


def read_panel(receipt, task_id, trial_id, digest, contract, used):
    """One first-turn critic per seat. Judge labels identify panel roles, not people."""
    if not isinstance(receipt, dict) or not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
        raise EvidenceError("Missing review record or artifact SHA-256")
    authors, completions = receipt.get("authors"), receipt.get("completions")
    if not isinstance(authors, list) or not authors or not isinstance(completions, list) or not completions:
        raise EvidenceError("Review requires author thread IDs and completed reviewers")
    authors = {_id(author) for author in authors}
    cards = []
    for job in completions:
        if not isinstance(job, dict):
            raise EvidenceError("Expected a reviewer completion record")
        thread = job.get("childThreadId")
        key = _id(thread)
        if key in authors or key in used:
            raise EvidenceError("Reviewer authored the artifact or was reused")
        used.add(key)
        run = f"run:thread:{quote(thread, safe='')}:ordinal:1"
        if (not re.fullmatch(r"thread:delegated-task:.+", thread) or job.get("childRunId") != run
                or job.get("latestTerminalRunId") != run or job.get("status") != "completed"
                or job.get("latestTerminalStatus") != "completed" or job.get("hasPendingChildRuns") is not False):
            raise EvidenceError("Expected a settled first-turn delegated reviewer")
        try:
            card = _scorecard(job.get("summary"), receipt.get("arm"))
        except (TypeError, ValueError) as exc:
            raise EvidenceError("Reviewer must return a JSON scorecard") from exc
        if (not isinstance(card, dict) or card.get("trial_id") != trial_id or card.get("task_id") != task_id
                or card.get("artifact_sha256") != digest):
            raise EvidenceError("Review is for a different trial or artifact")
        if card.get("contract_sha256") != contract:
            raise EvidenceError("Review is for a different evaluation contract")
        if not isinstance(card.get("judge"), str) or not card["judge"].strip() or "blocking_issues" not in card:
            raise EvidenceError("Missing judge label or blocking verdict")
        issues = card["blocking_issues"]
        if not isinstance(issues, list) or any(
            not isinstance(issue, dict) or any(not isinstance(issue.get(k), str) or not issue[k].strip()
                                               for k in ("id", "spec_ref", "evidence")) for issue in issues
        ):
            raise EvidenceError("Blockers require id, spec_ref and evidence")
        if len({issue["id"] for issue in issues}) != len(issues):
            raise EvidenceError("Duplicate blocker ID")
        cards.append(card)
    return cards


def _panels(run):
    for trial in run["trials"]:
        receipt = trial.get("review") or {}
        for job in receipt.get("completions", []):
            yield _id(job["childThreadId"]), (trial["trial_id"], receipt.get("arm"), job["summary"],
                                              sorted(_id(a) for a in receipt["authors"]))


def authors(receipts):
    return {_id(author) for row in receipts if isinstance(row, dict) and isinstance(row.get("authors"), list)
            for author in row["authors"]}


def pairing_error(left, right):
    if left == right:
        return None
    a, b = dict(_panels(left)), dict(_panels(right))
    contributors = authors(t.get("review") for run in (left, right) for t in run["trials"])
    if contributors.intersection(a) or contributors.intersection(b):
        return "A reviewer contributed to a compared variant"
    for key in a.keys() | b.keys():
        tid, arm, summary, team = a.get(key, b.get(key))
        if arm is None:
            if key in a and key in b:
                return "Solo reviewer thread reused across variants"
            continue
        # Both arms must come from one exact completion for this trial and author union.
        if key not in a or b.get(key) != (tid, "L" if arm == "K" else "K", summary, team):
            return "Unmatched blind pair: require opposite arms, one completion and both author lists"
    return None
