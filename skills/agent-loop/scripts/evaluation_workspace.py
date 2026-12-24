"""Freeze declared checker inputs; run trusted gates on disposable copies, not a sandbox."""
from __future__ import annotations

import hashlib
from pathlib import Path, PureWindowsPath
import shutil
import tempfile

from review_evidence import EvidenceError, snapshot
import verify_gate


def _relative(name):
    if (not isinstance(name, str) or not name or PureWindowsPath(name).anchor
            or ".." in PureWindowsPath(name).parts):
        raise EvidenceError(f"External path not allowed: {name!r}")
    return name


def inputs(contract, path, suite_dir):
    """Inputs are relative to the external gate file or, for inline gates, the suite."""
    root = path.resolve().parent if path else suite_dir
    names = contract.get("inputs", [])
    if not isinstance(names, list) or (names and not root):
        raise EvidenceError("Gate inputs require a list of files and a suite or contract path")
    files = {}
    for name in names:
        source = root / _relative(name)
        if not source.is_file() or not source.resolve().is_relative_to(root.resolve()):
            raise EvidenceError(f"Missing or external gate input: {name}")
        with source.open("rb") as stream:
            files[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    return files


def logical_vars(contract, overrides):
    if verify_gate.BUILTIN_VARS.intersection(contract.get("vars", {})):
        raise EvidenceError("Cannot override built-in paths")
    variables = verify_gate.resolve_variables(contract, "", None, overrides, logical=True)
    declared = set(contract.get("inputs", []))

    def check(value, reference=False):
        if not isinstance(value, str):
            return
        path = value.replace("\\", "/")
        if path.startswith("${contract_dir}/"):
            if path.split("/", 1)[1] not in declared:
                raise EvidenceError(f"Undeclared gate input: {value}")
        elif reference:
            raise EvidenceError("Reference files must use ${contract_dir} and declared inputs")
        elif "${contract_dir}" in path:
            raise EvidenceError("Use a separate argument for each declared gate input")
        elif path != "${python}":
            _relative(path)

    for gate in verify_gate._interpolate_obj(contract["gates"], variables):
        for key in ("path", "cwd", "glob"):
            check(gate.get(key))
        for key in ("paths", "globs"):
            for item in gate.get(key, []):
                check(item)
        check(gate.get("baseline_file"), True)
        check(gate.get("expected_from_json", {}).get("path"), True)
        if gate["type"] == "command_pass":
            args = gate["command"]
            if not isinstance(args, list) or gate.get("shell"):
                raise EvidenceError("Use an argv list without a shell for benchmark commands")
            for arg in args:
                check(arg.partition("=")[2] if arg.startswith("-") and "=" in arg else arg)
    return {k: v for k, v in variables.items() if k not in verify_gate.BUILTIN_VARS}


def run(contract, path, suite_dir, files, root, digest, overrides):
    with tempfile.TemporaryDirectory(prefix="eval-") as tmp:
        work = Path(tmp) / "artifact"
        tools = Path(tmp) / "checks"
        tools.mkdir()
        shutil.copytree(root, work, symlinks=True)
        if snapshot(work) != digest:
            raise EvidenceError("Copy differs from reviewed output")
        for name in files:
            target = tools / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2((path.resolve().parent if path else suite_dir) / name, target)
        if inputs(contract, None, tools) != files:
            raise EvidenceError("Checker inputs changed before grading")
        # A failed early check must not conceal a different regression later in the suite.
        verdict = verify_gate.run_contract(dict(contract, fail_fast=False), base_dir=work,
                                           contract_path=tools / "contract.json", var_overrides=overrides)
        if inputs(contract, None, tools) != files:
            raise EvidenceError("Gate modified a checker input")
        verdict.update(base_dir=str(root.resolve()), contract_path=str(path) if path else None)
        return verdict
