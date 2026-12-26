"""Comprehensive unit and integration tests for agent-loop Frontier B1-B3 tools.

Run without creating __pycache__:
  python -B -m unittest -v test_agent_loop_tools.py
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
REFS_DIR = SKILL_DIR / "references"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import capability_probe as cp  # noqa: E402
import skill_eval_runner as ser  # noqa: E402
import verify_gate as vg  # noqa: E402


def _write_png_rgb(path: Path, width: int, height: int, pixel_fn) -> None:
    """Write a valid RGB PNG using pure stdlib (zlib + struct) for fast tests."""
    rows = bytearray()
    for y in range(height):
        rows.append(0)  # filter type 0
        for x in range(width):
            r, g, b = pixel_fn(x, y)
            rows.extend((r & 0xFF, g & 0xFF, b & 0xFF))

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(rows), level=6)
    png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")
    path.write_bytes(png)


def _run_cli(script_name: str, *args: str) -> subprocess.CompletedProcess[str]:
    cmd = [sys.executable, "-B", str(SCRIPTS_DIR / script_name), *args]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=30)


# ---------------------------------------------------------------------------
# B1: verify_gate.py tests
# ---------------------------------------------------------------------------


class VerifyGateTests(unittest.TestCase):
    def test_file_exists_and_nonempty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "sub").mkdir()
            (root / "ok.txt").write_text("hello world", encoding="utf-8")
            (root / "empty.txt").write_bytes(b"")

            contract = {
                "schema": vg.CONTRACT_SCHEMA,
                "name": "files-test",
                "gates": [
                    {"id": "dir_ok", "type": "file_exists", "kind": "dir", "path": "sub"},
                    {"id": "glob_ok", "type": "file_exists", "path": "*.txt", "min_matches": 2},
                    {"id": "nonempty_ok", "type": "file_nonempty", "path": "ok.txt", "min_bytes": 5},
                    {"id": "empty_fail", "type": "file_nonempty", "path": "empty.txt", "min_bytes": 1},
                    {"id": "missing_fail", "type": "file_exists", "path": "nope.txt"},
                ],
            }
            verdict = vg.run_contract(contract, base_dir=root)
            self.assertFalse(verdict["passed"])
            self.assertEqual(verdict["summary"]["passed"], 3)
            self.assertEqual(verdict["summary"]["blocking_failures"], 2)
            failed_ids = {f["id"] for f in verdict["blocking_failures"]}
            self.assertEqual(failed_ids, {"empty_fail", "missing_fail"})

    def test_zero_max_matches_respects_implicit_minimum(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "contract.json"
            (Path(tmp) / "sample.txt").write_text("clean", encoding="utf-8")
            for kind in ("file_exists", "regex_present", "regex_absent"):
                with self.subTest(kind=kind):
                    gate = {"id": "limit", "type": kind, "path": "sample.txt", "max_matches": 0}
                    if kind != "file_exists":
                        gate["pattern"] = "missing"
                    path.write_text(json.dumps({"gates": [gate]}), encoding="utf-8")
                    proc = _run_cli("verify_gate.py", str(path))
                    if kind == "regex_absent":
                        self.assertEqual(proc.returncode, 0, proc.stderr)
                    else:
                        self.assertEqual(proc.returncode, 2, proc.stderr)
                        self.assertIn("min_matches exceeds max_matches", json.loads(proc.stderr)["error"])

    def test_max_matches_limits_file_and_regex_totals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("a.txt", "b.txt"):
                (root / name).write_text("hit", encoding="utf-8")
            contract = {"vars": {"limit": 2}, "gates": [
                {"id": "glob", "type": "file_exists", "path": "*.txt", "max_matches": "${limit}"},
                {"id": "paths", "type": "file_exists", "paths": ["a.txt", "b.txt"], "max_matches": 1},
                {"id": "regex", "type": "regex_present", "glob": "*.txt", "pattern": "hit",
                 "max_matches": "${limit}"},
            ]}
            verdict = vg.run_contract(contract, base_dir=root)
            self.assertEqual([r["id"] for r in verdict["blocking_failures"]], ["paths"])
            proof = vg.run_contract(contract, base_dir=root, var_overrides={"limit": "1"}, expect_reject=True)
            self.assertEqual(proof["results"][0]["metrics"]["rejecting_gate_ids"], ["glob", "paths", "regex"])

    def test_sha256_unchanged_all_sources_and_tamper_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "source.bin"
            payload = b"immutable scene master bytes 2026"
            target.write_bytes(payload)
            digest = hashlib.sha256(payload).hexdigest()

            (root / "hash.txt").write_text(f"{digest}  source.bin\n", encoding="utf-8")
            (root / "meta.json").write_text(
                json.dumps({"lock": {"sha": digest.upper()}}), encoding="utf-8"
            )

            contract = {
                "schema": vg.CONTRACT_SCHEMA,
                "name": "sha-test",
                "gates": [
                    {"id": "direct", "type": "sha256_unchanged", "path": "source.bin", "expected_sha256": digest},
                    {"id": "from_file", "type": "sha256_unchanged", "path": "source.bin", "baseline_file": "hash.txt"},
                    {
                        "id": "from_json",
                        "type": "sha256_unchanged",
                        "path": "source.bin",
                        "expected_from_json": {"path": "meta.json", "metric": "lock.sha"},
                    },
                ],
            }
            ok_verdict = vg.run_contract(contract, base_dir=root)
            self.assertTrue(ok_verdict["passed"])

            # Mutate file -> must fail all 3 sha gates
            target.write_bytes(payload + b"!")
            bad_verdict = vg.run_contract(contract, base_dir=root)
            self.assertFalse(bad_verdict["passed"])
            self.assertEqual(bad_verdict["summary"]["blocking_failures"], 3)

    def test_json_metric_operators_dotted_keys_and_bool_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = {
                "passed": True,
                "score": 0.92,
                "items": [{"v": 10}, {"v": 20}],
                "empty_list": [],
                "luma_8bit": {"50": 62.0, "99": 221.0, "99.9": 252.9},
            }
            (root / "report.json").write_text(json.dumps(report), encoding="utf-8")

            contract = {
                "schema": vg.CONTRACT_SCHEMA,
                "name": "json-metric-test",
                "gates": [
                    {"id": "eq_bool", "type": "json_metric", "path": "report.json", "metric": "passed", "op": "==", "value": True},
                    {"id": "gte", "type": "json_metric", "path": "report.json", "metric": "score", "op": ">=", "value": 0.9},
                    {"id": "lt", "type": "json_metric", "path": "report.json", "metric": "score", "op": "<", "value": 1.0},
                    {"id": "idx_dot", "type": "json_metric", "path": "report.json", "metric": "items.1.v", "op": "==", "value": 20},
                    {"id": "idx_bracket", "type": "json_metric", "path": "report.json", "metric": "items[0].v", "op": "==", "value": 10},
                    {"id": "range_ok", "type": "json_metric", "path": "report.json", "metric": 'luma_8bit["50"]', "op": "in_range", "min": 55, "max": 70},
                    {"id": "dotted_sibling", "type": "json_metric", "path": "report.json", "metric": "luma_8bit.99.9", "op": "<=", "value": 254.0},
                    {"id": "len_zero", "type": "json_metric", "path": "report.json", "metric": "empty_list", "op": "len_eq", "value": 0},
                    # Guard: Python bool True must NOT silently pass numeric <= 5 or == 1!
                    {"id": "bool_not_numeric", "type": "json_metric", "path": "report.json", "metric": "passed", "op": "<=", "value": 5},
                    {"id": "bool_not_int_eq", "type": "json_metric", "path": "report.json", "metric": "passed", "op": "==", "value": 1},
                ],
            }
            verdict = vg.run_contract(contract, base_dir=root)
            self.assertFalse(verdict["passed"])
            self.assertEqual(verdict["summary"]["passed"], 8)
            failed_ids = {f["id"] for f in verdict["blocking_failures"]}
            self.assertEqual(failed_ids, {"bool_not_numeric", "bool_not_int_eq"})

    def test_regex_present_absent_filename_binary_and_empty_glob_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "app.py").write_text("def run():\n    return 'OK'\n", encoding="utf-8")
            (root / "stub.py").write_text("def broken():\n    # TODO fix\n    pass\n", encoding="utf-8")
            (root / "blob.bin").write_bytes(b"\x00\x01TODO\x00binary")
            (root / "old.bak").write_text("backup", encoding="utf-8")

            contract = {
                "schema": vg.CONTRACT_SCHEMA,
                "name": "regex-test",
                "gates": [
                    {"id": "has_def", "type": "regex_present", "path": "app.py", "pattern": r"def run\(\):"},
                    {"id": "binary_skipped", "type": "regex_absent", "path": "blob.bin", "pattern": "TODO"},
                    {"id": "blocks_todo", "type": "regex_absent", "glob": "*.py", "pattern": "TODO"},
                    {"id": "blocks_bak", "type": "regex_absent", "glob": "**/*", "target": "filename", "pattern": r"\.bak$"},
                    {"id": "typo_glob_fails", "type": "regex_absent", "glob": "*.nonexistent", "pattern": "TODO"},
                ],
            }
            verdict = vg.run_contract(contract, base_dir=root)
            self.assertFalse(verdict["passed"])
            passed_ids = {r["id"] for r in verdict["results"] if r["passed"]}
            failed_ids = {r["id"] for r in verdict["blocking_failures"]}
            self.assertEqual(passed_ids, {"has_def", "binary_skipped"})
            self.assertEqual(failed_ids, {"blocks_todo", "blocks_bak", "typo_glob_fails"})

    def test_command_pass_stdout_and_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            contract = {
                "schema": vg.CONTRACT_SCHEMA,
                "name": "cmd-test",
                "gates": [
                    {
                        "id": "echo_ok",
                        "type": "command_pass",
                        "command": ["${python}", "-B", "-c", "print('SENSOR_OK 42')"],
                        "stdout_regex": r"SENSOR_OK \d+",
                    },
                    {
                        "id": "nonzero_fail",
                        "type": "command_pass",
                        "command": ["${python}", "-B", "-c", "import sys; sys.exit(3)"],
                    },
                    {
                        "id": "timeout_fail",
                        "type": "command_pass",
                        "command": ["${python}", "-B", "-c", "import time; time.sleep(5)"],
                        "timeout_s": 0.25,
                    },
                ],
            }
            verdict = vg.run_contract(contract, base_dir=root)
            self.assertFalse(verdict["passed"])
            self.assertEqual(verdict["summary"]["passed"], 1)
            failed_ids = {f["id"] for f in verdict["blocking_failures"]}
            self.assertEqual(failed_ids, {"nonzero_fail", "timeout_fail"})

    def test_command_utf8_decoding_and_missing_capture(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            gate = {"id": "utf8", "type": "command_pass",
                    "command": [sys.executable, "-B", "-c",
                                r"import sys; sys.stdout.buffer.write(b'\xe2\x9c\x81'); sys.stderr.buffer.write(b'\xff')"],
                    "stdout_regex": "^\u2701$", "stderr_regex": "^\ufffd$"}
            contract = {"gates": [gate]}
            verdict = vg.run_contract(contract, base_dir=tmp)
            self.assertTrue(verdict["passed"], verdict)
            for stream in ("stdout", "stderr"):
                proc = subprocess.CompletedProcess(gate["command"], 0, "\u2701", "\ufffd")
                setattr(proc, stream, None)
                with self.subTest(stream=stream), patch.object(vg.subprocess, "run", return_value=proc):
                    proof = vg.run_contract(contract, base_dir=tmp, expect_reject=True)
                    self.assertFalse(proof["passed"])
                    self.assertFalse(proof["artifact_verdict"]["passed"])

    def test_interpolated_resolution_and_numeric_bounds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_png_rgb(root / "image.png", 16, 16, lambda x, y: (x, y, 0))
            (root / "dims.json").write_text('{"w":16}', encoding="utf-8")
            contract = {"vars": {"w": 16, "h": 16}, "gates": [
                {"id": "image", "type": "image_sanity", "path": "image.png",
                 "exact_resolution": ["${w}", "${h}"], "max_width": "${w}", "min_height": "${h}"},
                {"id": "bounds", "type": "json_metric", "path": "dims.json", "metric": "w",
                 "op": "in_range", "value": ["${w}", "${h}"]},
            ]}
            self.assertTrue(vg.run_contract(contract, base_dir=root)["passed"])
            for invalid in ("0", "-1", "1.5", "NaN", "True", ""):
                with self.subTest(invalid=invalid), self.assertRaisesRegex(vg.ContractError, "exact_resolution"):
                    vg.run_contract(contract, base_dir=root, var_overrides={"h": invalid})

    def test_image_sanity_detects_blank_white_and_black_blowouts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Good varied gradient image
            _write_png_rgb(root / "good.png", 64, 48, lambda x, y: (x * 3 + 20, y * 4 + 20, (x + y) * 2))
            # Flat gray (zero variance)
            _write_png_rgb(root / "flat.png", 64, 48, lambda x, y: (128, 128, 128))
            # White blowout
            _write_png_rgb(root / "white.png", 64, 48, lambda x, y: (255, 255, 255))
            # Black crush
            _write_png_rgb(root / "black.png", 64, 48, lambda x, y: (0, 0, 0))

            # Pure stdlib PNG header reader sanity
            self.assertEqual(vg._read_image_dims_stdlib(root / "good.png"), (64, 48))

            contract = {
                "schema": vg.CONTRACT_SCHEMA,
                "name": "img-test",
                "gates": [
                    {
                        "id": "good_img",
                        "type": "image_sanity",
                        "path": "good.png",
                        "exact_resolution": [64, 48],
                        "min_luma_std": 15.0,
                        "max_white_frac": 0.01,
                        "max_black_frac": 0.01,
                        "min_unique_luma": 20,
                    },
                    {"id": "flat_fail", "type": "image_sanity", "path": "flat.png", "min_luma_std": 5.0},
                    {"id": "white_fail", "type": "image_sanity", "path": "white.png", "max_white_frac": 0.05},
                    {"id": "black_fail", "type": "image_sanity", "path": "black.png", "max_black_frac": 0.05},
                    {"id": "res_fail", "type": "image_sanity", "path": "good.png", "exact_resolution": [128, 48]},
                ],
            }
            verdict = vg.run_contract(contract, base_dir=root)
            self.assertFalse(verdict["passed"])
            self.assertEqual(verdict["summary"]["passed"], 1)
            failed_ids = {f["id"] for f in verdict["blocking_failures"]}
            self.assertEqual(failed_ids, {"flat_fail", "white_fail", "black_fail", "res_fail"})

    def test_yaml_subset_parser_vars_warnings_and_cli_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data.json").write_text(json.dumps({"score": 0.91, "cost": 120}), encoding="utf-8")
            yaml_text = """
# Zero-dependency YAML-subset contract
schema: gate-contract/v1
name: yaml-subset-proof
vars:
  report_name: data.json
gates:
  - id: score_ok
    type: json_metric
    path: "${report_name}"
    metric: score
    op: ">="
    value: 0.85
  - id: cost_warn
    type: json_metric
    severity: warning
    path: "${report_name}"
    metric: cost
    op: "<="
    value: 100
"""
            yfile = root / "gate.yaml"
            yfile.write_text(yaml_text, encoding="utf-8")

            # Test pure-stdlib fallback parser explicitly
            loaded = vg.load_contract(yfile, force_subset_yaml=True)
            self.assertEqual(loaded["name"], "yaml-subset-proof")
            self.assertEqual(len(loaded["gates"]), 2)

            # Warning does NOT fail exit code by default
            proc_ok = _run_cli("verify_gate.py", str(yfile), "--base-dir", str(root))
            self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr)
            verdict = json.loads(proc_ok.stdout)
            self.assertTrue(verdict["passed"])
            self.assertEqual(verdict["summary"]["warnings"], 1)

            # --strict-warnings escalates warning to exit 1
            proc_strict = _run_cli("verify_gate.py", str(yfile), "--base-dir", str(root), "--strict-warnings")
            self.assertEqual(proc_strict.returncode, 1)

            # Invalid contract returns exit code 2
            bad_file = root / "bad.json"
            bad_file.write_text('{"schema": "gate-contract/v1", "gates": []}', encoding="utf-8")
            proc_bad = _run_cli("verify_gate.py", str(bad_file))
            self.assertEqual(proc_bad.returncode, 2)

    def test_example_contract_schema_valid(self) -> None:
        contract = vg.load_contract(REFS_DIR / "gate-contract.example.json")
        self.assertEqual(contract["name"], "offline-report-export")
        self.assertGreaterEqual(len(contract["gates"]), 15)

    def test_example_executes_all_gate_types_and_catches_stale_report(self) -> None:
        contract = vg.load_contract(REFS_DIR / "gate-contract.example.json")
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "report"
            (bundle / "assets").mkdir(parents=True)
            source = b'id,label\n1,"one, two"\n2,last\n'
            (bundle / "source.csv").write_bytes(source)
            (bundle.parent / "source.sha256").write_text(hashlib.sha256(source).hexdigest(), encoding="utf-8")
            (bundle / "index.html").write_text(
                '<title>Results</title><img src="assets/preview.png"><a href="source.csv">Data</a>',
                encoding="utf-8",
            )
            _write_png_rgb(bundle / "assets/preview.png", 320, 180, lambda x, y: (x, y, 64))
            report = {
                "rows": {"exported": 2, "dropped": 0},
                "offline": {"broken_links": [], "network_requests": 0, "errors": []},
            }
            summary = bundle / "summary.json"
            summary.write_text(json.dumps(report), encoding="utf-8")
            ok = vg.run_contract(contract, base_dir=bundle)
            self.assertTrue(ok["passed"], ok["blocking_failures"])
            self.assertEqual({r["type"] for r in ok["results"]}, vg.SUPPORTED_GATE_TYPES)
            report["rows"]["exported"] = 1
            summary.write_text(json.dumps(report), encoding="utf-8")
            proof = vg.run_contract(contract, base_dir=bundle, expect_reject=True)
            self.assertTrue(proof["passed"], proof)
            self.assertEqual(proof["results"][0]["metrics"]["rejecting_gate_ids"], ["row_count_matches_source"])

    def test_expect_reject_cli_measured_failure_passing_control_and_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "contract.json"
            artifact = Path(tmp) / "bad output"
            artifact.mkdir()
            gate = {"id": "errors", "type": "json_metric", "path": "report.json",
                    "metric": "errors", "op": "==", "value": 0}
            path.write_text(json.dumps({"gates": [gate]}), encoding="utf-8")
            report = artifact / "report.json"
            args = ("verify_gate.py", str(path), "--expect-reject", str(artifact))
            report.write_text('{"errors": 0}', encoding="utf-8")
            collapse = _run_cli(*args)
            self.assertEqual(collapse.returncode, 1, collapse.stderr)
            self.assertIn("passed", json.loads(collapse.stdout)["blocking_failures"][0]["message"])
            report.write_text('{"errors": 1}', encoding="utf-8")
            out = Path(tmp) / "verdict.json"
            proc = _run_cli(*args, "--quiet", "--out", str(out))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout, "")
            proof = json.loads(out.read_text(encoding="utf-8"))
            self.assertTrue(proof["passed"])
            self.assertEqual(proof["summary"]["blocking_failures"], 0)
            self.assertFalse(proof["artifact_verdict"]["passed"])
            self.assertEqual(proof["results"][0]["metrics"]["rejecting_gate_ids"], ["errors"])
            gate["severity"] = "warning"
            path.write_text(json.dumps({"gates": [gate]}), encoding="utf-8")
            self.assertEqual(_run_cli(*args).returncode, 1)
            self.assertEqual(_run_cli(*args, "--strict-warnings").returncode, 0)

    def test_expect_reject_cli_missing_directory_contract_and_omission(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "contract.json"
            artifact = Path(tmp) / "artifact"
            args = ("verify_gate.py", str(path), "--base-dir", str(artifact), "--expect-reject")
            path.write_text('{"gates":[{"id":"required","type":"file_exists","path":"report"}]}', encoding="utf-8")
            missing = _run_cli(*args, "--allow-missing")
            self.assertEqual(missing.returncode, 2)
            self.assertIn("directory", json.loads(missing.stderr)["error"])
            artifact.mkdir()
            self.assertEqual(_run_cli(*args).returncode, 1)
            self.assertEqual(_run_cli(*args, "--allow-missing").returncode, 0)
            path.write_text('{"gates":[{"id":"invalid","type":"file_exists"}]}', encoding="utf-8")
            bad_contract = _run_cli(*args, "--allow-missing")
            self.assertEqual(bad_contract.returncode, 2)
            self.assertFalse(json.loads(bad_contract.stderr)["passed"])

    def test_expect_reject_does_not_count_bad_threshold_as_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data.json").write_text('{"n": 2}', encoding="utf-8")
            path = root / "contract.json"
            out = root / "verdict.json"
            gate = {"id": "threshold", "type": "json_metric", "path": "data.json", "metric": "n", "op": ">"}
            path.write_text(json.dumps({"gates": [gate]}), encoding="utf-8")
            proc = _run_cli("verify_gate.py", str(path), "--expect-reject", tmp, "--out", str(out))
            self.assertEqual(proc.returncode, 2)
            self.assertIn("metric value", json.loads(proc.stderr)["error"])
            self.assertEqual(json.loads(out.read_text(encoding="utf-8")), json.loads(proc.stderr))

    def test_expect_reject_ignores_unmeasured_failures_and_empty_scans(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "valid.txt").write_text("valid", encoding="utf-8")
            (root / "data.json").write_text("{}", encoding="utf-8")
            gates = [
                {"type": "file_nonempty", "paths": ["valid.txt", "missing"]},
                {"type": "json_metric", "path": "missing", "metric": "n", "op": ">", "value": 1},
                {"type": "json_metric", "path": "data.json", "metric": "n", "op": ">", "value": 1},
                {"type": "sha256_unchanged", "path": "valid.txt", "baseline_file": "missing"},
                {"type": "regex_present", "glob": "*.absent", "pattern": "x", "allow_empty_glob": True},
                {"type": "regex_absent", "path": "missing", "pattern": "x"},
                {"type": "image_sanity", "path": "missing"},
                {"type": "command_pass", "command": [sys.executable, "-B", "missing.py"]},
            ]
            contract = {"gates": [dict(g, id=str(i)) for i, g in enumerate(gates)]}
            proof = vg.run_contract(contract, base_dir=root, expect_reject=True)
            self.assertFalse(proof["passed"])
            self.assertEqual(proof["artifact_verdict"]["summary"]["blocking_failures"], len(gates))
            (root / "valid.txt").write_bytes(b"")
            proof = vg.run_contract(contract, base_dir=root, expect_reject=True)
            self.assertTrue(proof["passed"])
            self.assertEqual(proof["results"][0]["metrics"]["rejecting_gate_ids"], ["0"])

    def test_negative_control_only_counts_well_typed_metric_misses(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cases = [
                (None, ">", 1), ("3", "<", 1), (False, ">=", 1), (True, "==", 1),
                (float("nan"), "<=", 5), (float("inf"), "not_in_range", [0, 1]),
                (None, "in_range", [0, 2]), ("3", "not_in_range", [1, 3]),
                (1, "len_eq", 0), (False, "len_le", 2), (None, "len_ge", 3),
                (3, "contains", 1), (None, "not_contains", "x"), ("abc", "contains", 2),
                ({}, "contains", []),
                ([True], "==", [1]), ([1], "!=", [True]),
                ({"a": [0, {"x": None}]}, "==", {"a": [1, {"x": 3}]}),
                ([{"x": None}], "!=", [{"x": []}]),
                ({"x": [float("inf")]}, "==", {"x": [0]}),
                ([{"x": float("nan")}], "!=", [{"x": 1}]),
                ([0, float("-inf")], "==", [0]), ({"extra": [None]}, "==", {}),
            ]
            measured = [(0, ">", 1), (2, "not_in_range", [1, 3]), ([], "len_ge", 1),
                        ({"key": 1}, "contains", "other"), ("bad", "not_contains", "bad"),
                        ([{"x": 1}], "==", [{"x": 2}]), ({"n": [1.0]}, "!=", {"n": [1]}),
                        ({"extra": [2]}, "==", {}), ([None], "!=", [None])]
            (root / "report.json").write_text(json.dumps({
                f"v{i}": v for i, (v, _, _) in enumerate(cases + measured)
            }), encoding="utf-8")
            gates = [
                {"id": f"g{i}", "type": "json_metric", "path": "report.json",
                 "metric": f"v{i}", "op": op, "value": value}
                for i, (_, op, value) in enumerate(cases + measured)
            ]
            proof = vg.run_contract({"gates": gates[:len(cases)]}, base_dir=root, expect_reject=True)
            self.assertFalse(proof["passed"])
            self.assertEqual(proof["artifact_verdict"]["summary"]["blocking_failures"], len(cases))
            json.dumps(proof, allow_nan=False)
            proof = vg.run_contract({"gates": gates}, base_dir=root, expect_reject=True)
            self.assertEqual(proof["results"][0]["metrics"]["rejecting_gate_ids"],
                             [g["id"] for g in gates[len(cases):]])

    def test_negative_control_ignores_fail_fast_and_lists_every_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bad.txt").write_text("bad", encoding="utf-8")
            contract = {"fail_fast": True, "vars": {"minimum": 4}, "gates": [
                {"id": "missing", "type": "file_exists", "path": "absent"},
                {"id": "short", "type": "file_nonempty", "path": "bad.txt", "min_bytes": "${minimum}"},
                {"id": "marker", "type": "regex_absent", "path": "bad.txt", "pattern": "bad"},
            ]}
            self.assertEqual(vg.run_contract(contract, base_dir=root)["summary"]["total"], 1)
            proof = vg.run_contract(contract, base_dir=root, expect_reject=True)
            self.assertEqual(proof["artifact_verdict"]["summary"]["total"], 3)
            self.assertEqual(proof["results"][0]["metrics"]["rejecting_gate_ids"], ["short", "marker"])

    def test_command_rejection_requires_completion_not_an_opaque_crash_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            py = [sys.executable, "-B"]
            (root / "test_bad.py").write_text(
                "import unittest\nclass TestBad(unittest.TestCase):\n"
                "    def test_count(self): self.assertEqual(2, 3)\n", encoding="utf-8",
            )
            unmeasured = [
                {"id": "missing", "command": py + ["missing.py"], "expected_exit_code": 2,
                 "stdout_regex": "^DONE$"},
                {"id": "crash", "command": py + ["-c", "raise ImportError('bad probe')"],
                 "expected_exit_code": 1, "stdout_regex": "PASS", "reject_exit_codes": [1]},
                {"id": "error", "command": py + ["-m", "unittest", "missing_test_module"],
                 "reject_exit_codes": [1], "reject_stderr_regex": r"^FAILED \(failures=\d+\)$"},
                {"id": "wrong-code", "command": py + ["-c", "print('FAIL'); exit(2)"],
                 "reject_stdout_regex": "^FAIL$", "reject_exit_codes": [1]},
            ]
            gates = [dict(g, type="command_pass") for g in unmeasured]
            proof = vg.run_contract({"gates": gates}, base_dir=root, expect_reject=True)
            self.assertFalse(proof["passed"])
            self.assertIn("reject_stderr_regex", proof["results"][0]["message"])
            self.assertEqual([r["metrics"]["exit_code"] for r in proof["artifact_verdict"]["results"]],
                             [2, 1, 1, 2])
            gates.extend([
                {"id": "tests", "type": "command_pass", "command": py + ["-m", "unittest", "test_bad"],
                 "reject_exit_codes": [1], "reject_stderr_regex": r"^FAILED \(failures=1\)$"},
                {"id": "stdout", "type": "command_pass",
                 "command": py + ["-c", "print('FAIL'); print('x'*3000); exit(1)"],
                 "reject_stdout_regex": "^FAIL$"},
                {"id": "buggy-cli", "type": "command_pass", "command": py + ["-c", "pass"],
                 "expected_exit_code": 2},
                {"id": "clean-miss", "type": "command_pass", "command": py + ["-c", "print('wrong')"],
                 "stdout_regex": "^PASS$"},
            ])
            proof = vg.run_contract({"gates": gates}, base_dir=root, expect_reject=True)
            self.assertEqual(proof["results"][0]["metrics"]["rejecting_gate_ids"],
                             ["tests", "stdout", "buggy-cli", "clean-miss"])
            self.assertIn("reject_stdout_regex", _run_cli("verify_gate.py", "--help").stdout)

    def test_invalid_bounds_preflight_even_if_missing_or_after_fail_fast(self) -> None:
        bad = [
            ("file_nonempty", {"min_bytes": 100, "max_bytes": 10}),
            ("file_nonempty", {"max_bytes": -1}),
            ("json_metric", {"metric": "x", "op": "len_eq", "value": -1}),
            ("json_metric", {"metric": "x", "op": "len_ge", "value": 1.5}),
            ("json_metric", {"metric": "x", "op": ">", "value": "invalid"}),
            ("json_metric", {"metric": "x", "op": "==", "value": [{"x": float("nan")}]}),
            ("json_metric", {"metric": "x", "op": "in_range", "value": [1, 0]}),
            ("json_metric", {"metric": "x", "op": "not_in_range", "min": 5, "max": float("inf")}),
            ("regex_absent", {"pattern": "x", "max_matches": -1}),
            ("regex_present", {"pattern": "x", "min_matches": False}),
            ("image_sanity", {"min_width": 100, "max_width": 10}),
            ("image_sanity", {"min_std": 20, "max_luma_std": 10}),
            ("image_sanity", {"min_mean_luma": 50, "max_mean_luma": 40}),
            ("image_sanity", {"max_black_frac": -0.01}),
            ("image_sanity", {"max_white_frac": 1.1}),
            ("image_sanity", {"exact_resolution": [1, 2], "min_height": 3}),
            ("command_pass", {"command": "unused", "reject_stdout_regex": ".*"}),
            ("command_pass", {"command": "unused", "timeout_s": float("nan")}),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "contract.json"
            for kind, params in bad:
                contract = {"fail_fast": True, "gates": [
                    {"id": "first", "type": "file_exists", "path": "missing"},
                    {"id": "bad", "type": kind, "path": "missing", **params},
                ]}
                for negative in (False, True):
                    with self.subTest(kind=kind, params=params, negative=negative):
                        with self.assertRaisesRegex(vg.ContractError, "bad"):
                            vg.run_contract(contract, base_dir=tmp, expect_reject=negative)
            path.write_text(json.dumps({"gates": [
                {"id": "bad", "type": "regex_absent", "path": path.name, "pattern": "zzz", "max_matches": -1}
            ]}), encoding="utf-8")
            for args in ((), ("--expect-reject", tmp)):
                proc = _run_cli("verify_gate.py", str(path), *args)
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertIn("max_matches", json.loads(proc.stderr)["error"])

    def test_fail_fast_undefined_var_and_empty_baseline_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "target.txt").write_text("payload", encoding="utf-8")
            (root / "empty.sha").write_text("   \n", encoding="utf-8")

            # fail_fast stops after 1st blocking failure
            ff_contract = {
                "schema": vg.CONTRACT_SCHEMA,
                "name": "ff-test",
                "fail_fast": True,
                "gates": [
                    {"id": "g1_fail", "type": "sha256_unchanged", "path": "target.txt", "baseline_file": "empty.sha"},
                    {"id": "g2_never_runs", "type": "file_exists", "path": "target.txt"},
                ],
            }
            verdict = vg.run_contract(ff_contract, base_dir=root)
            self.assertFalse(verdict["passed"])
            self.assertEqual(len(verdict["results"]), 1)
            self.assertIn("empty", verdict["results"][0]["message"].lower())

            # Undefined variable raises ContractError
            bad_var = {
                "schema": vg.CONTRACT_SCHEMA,
                "name": "bad-var",
                "gates": [{"id": "g1", "type": "file_exists", "path": "${undefined_var}"}],
            }
            with self.assertRaises(vg.ContractError):
                vg.run_contract(bad_var, base_dir=root)


# ---------------------------------------------------------------------------
# B2: skill_eval_runner.py tests
# ---------------------------------------------------------------------------


class SkillEvalRunnerTests(unittest.TestCase):
    def _template(self, suite, variant):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        sub = ser.make_submission_template(suite, variant)
        for entry, task in zip(sub["entries"], suite["tasks"]):
            root = Path(tmp.name) / task["id"]
            root.mkdir()
            (root / "unrelated.txt").write_text("missing required deliverables")
            entry.update(base_dir=str(root), critic_scorecard={
                "judge": "primary", "criteria_scores": {c["id"]: 0.0 for c in task["rubric"]},
            })
        return sub

    def _records(self, suite, sub, suite_path=None):
        from urllib.parse import quote
        from uuid import uuid4
        contracts, suite_digest, _ = ser._manifest(suite, suite_path.parent if suite_path else None)
        sub = json.loads(json.dumps(sub))
        reviews = {}
        for entry in sub["entries"]:
            tid = entry.get("trial_id", entry["task_id"] + "#t1")
            cards = entry.pop("critic_scorecards", [])
            if "critic_scorecard" in entry:
                cards.append(entry.pop("critic_scorecard"))
            if not cards:
                continue
            jobs = []
            reviews[tid] = {"authors": [str(uuid4())], "completions": jobs}
            for i, card in enumerate(cards):
                thread = "thread:delegated-task:" + str(uuid4())
                run = "run:thread:" + quote(thread, safe="") + ":ordinal:1"
                card.setdefault("blocking_issues", [])
                card.setdefault("judge", f"seat-{i}")
                gc, cpath = contracts[entry["task_id"]]
                variables = ser.workspace.logical_vars(gc, {k: str(v) for k, v in entry.get("vars", {}).items()})
                card.update(task_id=entry["task_id"], trial_id=tid, contract_sha256=ser._binding(suite_digest, variables),
                            artifact_sha256=ser.evidence.snapshot(Path(entry["base_dir"])))
                jobs.append(dict(childThreadId=thread, childRunId=run, latestTerminalRunId=run,
                                 status="completed", latestTerminalStatus="completed",
                                 hasPendingChildRuns=False, summary=json.dumps(card)))
        return sub, reviews

    def _grade(self, suite, sub, **options):
        sub, reviews = self._records(suite, sub, options.get("suite_path"))
        return ser.grade_submission(suite, sub, reviews=reviews, **options)

    def _ready(self, suite, score=9):
        sub = self._template(suite, "candidate")
        for e in sub["entries"]:
            root = Path(e["base_dir"])
            (root / "cli.py").write_text("print(1)")
            (root / "report.md").write_text("https://example.org")
            scores = e["critic_scorecard"]["criteria_scores"]
            scores.update(dict.fromkeys(scores, score))
        return sub

    def _passing_review(self):
        suite = self._mini_suite()
        return suite, *self._records(suite, self._ready(suite))

    def test_independent_or_reject_before_gates(self):
        suite, sub, reviews = self._passing_review()
        self.assertEqual(ser.grade_submission(suite, sub, reviews=reviews, require_critic=True)
                         ["metrics"]["passed_trials"], 2)
        for defect in ("self", "coauthor", "missing", "duplicate", "stale", "different_trial",
                       "different_task", "blank", "anonymous", "reused", "pending", "failed",
                       "later_run", "no_authors", "no_blocker_verdict", "wrong_run"):
            with self.subTest(defect=defect):
                bad = json.loads(json.dumps(reviews))
                row = bad["task_code#t1"]
                job = row["completions"][0]
                card = json.loads(job["summary"])
                if defect == "self":
                    row["authors"] = [job["childThreadId"]]
                elif defect == "coauthor":
                    row["authors"].append(job["childThreadId"].upper())
                elif defect == "missing":
                    del bad["task_code#t1"]
                elif defect == "duplicate":
                    row["completions"].append(dict(job, summary=json.dumps(dict(card, judge="other"))))
                elif defect == "stale":
                    card["artifact_sha256"] = "a"*64
                elif defect == "different_trial":
                    card["trial_id"] = "different"
                elif defect == "different_task":
                    card["task_id"] = "other"
                elif defect == "blank":
                    card["judge"] = " "
                elif defect == "anonymous":
                    del job["childThreadId"]
                elif defect == "reused":
                    job["childRunId"] = job["latestTerminalRunId"] = job["childRunId"][:-1]+"2"
                elif defect == "pending":
                    job["hasPendingChildRuns"] = True
                elif defect == "failed":
                    job["latestTerminalStatus"] = "failed"
                elif defect == "later_run":
                    job["latestTerminalRunId"] = "later"
                elif defect == "no_authors":
                    row["authors"] = []
                elif defect == "no_blocker_verdict":
                    del card["blocking_issues"]
                elif defect == "wrong_run":
                    job["childRunId"] = "other"
                job["summary"] = json.dumps(card)
                with patch.object(vg, "run_contract") as gate, self.assertRaises(ser.EvalError):
                    ser.grade_submission(suite, sub, reviews=bad)
                gate.assert_not_called()

    def test_rejects_changed_files_and_changed_saved_approvals(self):
        suite, sub, reviews = self._passing_review()
        run = ser.grade_submission(suite, sub, reviews=reviews)
        for defect in ("self", "stale", "score", "removed"):
            changed = json.loads(json.dumps(run))
            trial = changed["trials"][0]
            if defect == "self":
                trial["review"]["authors"].append(trial["review"]["completions"][0]["childThreadId"])
            elif defect == "stale":
                trial["artifact_sha256"] = "b"*64
            elif defect == "score":
                trial["score"] = 10
                changed.update(ser._aggregate_trials(changed["trials"], changed["suite_task_ids"]))
            else:
                del trial["review"]
            with self.subTest(defect=defect), self.assertRaises(ser.EvalError):
                ser.compare_runs(run, changed)
        root = Path(sub["entries"][0]["base_dir"])
        original = vg.run_contract

        def change_output(*args, **kwargs):
            verdict = original(*args, **kwargs)
            (root / "cli.py").write_text("print(2)")
            return verdict

        with patch.object(vg, "run_contract", side_effect=change_output), self.assertRaisesRegex(ser.EvalError, "changed"):
            ser.grade_submission(suite, sub, reviews=reviews)
        with self.assertRaisesRegex(ser.EvalError, "artifact"):
            ser.grade_submission(suite, sub, reviews=reviews)

    def test_review_binds_the_contract_and_no_cross_variant_reuse(self):
        suite, sub, reviews = self._passing_review()
        good = ser.grade_submission(suite, sub, reviews=reviews)
        for field in ("prompt", "rubric", "gate_contract", "vars"):
            changed = json.loads(json.dumps(suite))
            task = changed["tasks"][0]
            alternative = json.loads(json.dumps(sub))
            if field == "prompt":
                task[field] = "Changed"
            elif field == "rubric":
                task[field][0]["criteria"] = "Different standard"
            elif field == "gate_contract":
                task[field]["gates"][0]["min_bytes"] = 1
            else:
                alternative["entries"][0]["vars"] = {"limit": "1"}
            with self.subTest(field=field), self.assertRaisesRegex(ser.EvalError, "contract"):
                ser.grade_submission(changed, alternative, reviews=reviews)
        partial = json.loads(json.dumps(reviews))
        job = partial["task_research#t1"]["completions"][0]
        card = json.loads(job["summary"])
        card["criteria_scores"]["grounding"] = 8
        job["summary"] = json.dumps(card)
        older = ser.grade_submission(suite, sub, reviews=partial)
        result = ser.compare_runs(older, good)
        self.assertEqual(result["decision"], "REJECT")
        self.assertIn("reused", str(result["reasons"]))

    def test_review_freezes_inputs_and_rejects_manifest_drift(self):
        suite, sub, reviews = self._passing_review()
        run = ser.grade_submission(suite, sub, reviews=reviews)
        frozen = json.loads(json.dumps(run))
        suite["tasks"][0]["rubric"][0]["criteria"] = "New standard"
        reviews["task_code#t1"]["authors"].clear()
        self.assertEqual(run, frozen)
        for delta in (0, -1):
            result = ser.compare_runs(run, frozen, policy_overrides={"min_mean_score_delta": delta})
            self.assertEqual(result["decision"], "HOLD")
        frozen["manifest"]["suite"]["tasks"][0]["rubric"][0]["criteria"] = "New standard"
        with self.assertRaisesRegex(ser.EvalError, "manifest"):
            ser.compare_runs(run, frozen)

    def test_no_duplicate_keys_in_review_exports_or_verdicts(self):
        suite, sub, reviews = self._passing_review()
        job = reviews["task_code#t1"]["completions"][0]
        job["summary"] = '{"blocking_issues":["stop"],' + job["summary"][1:]
        with self.assertRaisesRegex(ser.EvalError, "scorecard"):
            ser.grade_submission(suite, sub, reviews=reviews)
        with self.assertRaisesRegex(ser.EvalError, "Duplicate"):
            ser.evidence.load_json('{"trial":1,"trial":2}')

    def test_no_unreviewed_promotion_or_inline_approval(self):
        suite, sub, reviews = self._passing_review()
        with self.assertRaisesRegex(ser.EvalError, "review required"):
            ser.grade_submission(suite, sub, require_critic=True)
        current = ser.grade_submission(suite, sub)
        Path(sub["entries"][0]["base_dir"], "cli.py").unlink()
        worse = ser.grade_submission(suite, sub)
        self.assertEqual(ser.compare_runs(worse, current)["decision"], "HOLD")
        suite["scoring"]["require_critic"] = True
        with self.assertRaisesRegex(ser.EvalError, "review required"):
            ser.grade_submission(suite, sub)
        sub["entries"][0]["critic_scorecard"] = {"judge": "builder", "overall_score": 10}
        with self.assertRaisesRegex(ser.EvalError, "Inline"):
            ser.grade_submission(suite, sub, reviews=reviews)

    def test_no_promotion_from_noise_unmet_bar_or_identical_outputs(self):
        suite = self._mini_suite()

        def run(score, rev, fail=False):
            sub = self._template(suite, "base") if fail else self._ready(suite)
            for entry in sub["entries"]:
                scores = entry["critic_scorecard"]["criteria_scores"]
                scores.update(dict.fromkeys(scores, score))
                Path(entry["base_dir"], "revision.txt").write_text(rev)
            return self._grade(suite, sub)
        for before, after, decision in ((9, 8.99, "HOLD"), (7.95, 8.05, "HOLD"), (8.05, 7.95, "HOLD"),
                                        (5, 7, "HOLD"), (9, 8.6, "REJECT"), (8, 9, "PROMOTE")):
            with self.subTest(before=before, after=after):
                result = ser.compare_runs(run(before, "A"), run(after, "B"))
                self.assertEqual(result["decision"], decision)
        for low, high in ((8, 9), (9, 7), (10, 0)):
            result = ser.compare_runs(run(low, "A"), run(high, "A"))
            self.assertEqual(result["decision"], "HOLD")
            self.assertEqual(result["delta_vs_baseline"]["attributable_score_delta"], 0)
        self.assertEqual(ser.compare_runs(run(3, "A", True), run(4, "B", True))["decision"], "HOLD")

    def test_rejects_failure_swaps_but_holds_partial_repairs(self):
        suite = self._mini_suite()
        suite["tasks"][0]["gate_contract"].update(fail_fast=True, gates=[
            dict(id=k, type="file_nonempty", path=k) for k in ("A", "B")])

        def run(files, defects, score):
            sub = self._ready(suite, score)
            entry = sub["entries"][0]
            for filename in files:
                Path(entry["base_dir"], filename).write_text("ok")
            entry["critic_scorecard"]["blocking_issues"] = [
                dict(id=k, spec_ref="No lost rows", evidence="Missing row "+k) for k in defects]
            return self._grade(suite, sub)
        old = run("A", "123", 5)
        self.assertEqual(len(old["trials"][0]["gate_verdict"]["results"]), 2)
        for files, defects, decision in (("B", "1", "REJECT"), ("AB", "4", "REJECT"),
                                         ("AB", "1", "HOLD"), ("A", "", "HOLD"), ("AB", "", "PROMOTE")):
            with self.subTest(files=files, defects=defects):
                self.assertEqual(ser.compare_runs(old, run(files, defects, 9))["decision"], decision)

    def test_no_cross_arm_or_other_trial_author_on_either_panel(self):
        suite = self._mini_suite()
        x, y = self._ready(suite, 8), self._ready(suite, 9)
        for entry in y["entries"]:
            Path(entry["base_dir"], "revision").write_text("new")
        for role in ("base", "candidate", "neither", "other trial"):
            a, left = self._records(suite, x)
            b, right = self._records(suite, y)
            base_judge = left["task_code#t1"]["completions"][0]["childThreadId"]
            cand_judge = right["task_code#t1"]["completions"][0]["childThreadId"]
            if role == "base":
                left["task_code#t1"]["authors"].append(cand_judge)
            elif role == "candidate":
                right["task_research#t1"]["authors"].append(base_judge)
            elif role == "other trial":
                right["task_research#t1"]["authors"].append(cand_judge)
                with self.assertRaisesRegex(ser.EvalError, "authored"):
                    ser.grade_submission(suite, b, reviews=right)
                continue
            run_a = ser.grade_submission(suite, a, reviews=left)
            run_b = ser.grade_submission(suite, b, reviews=right)
            result = ser.compare_runs(run_a, run_b)
            self.assertEqual(result["decision"], "PROMOTE" if role == "neither" else "REJECT")

    def test_blind_paired_review_or_unrelated_fresh_panels(self):
        suite = self._mini_suite()
        base, cand = self._ready(suite, 8), self._ready(suite, 9)
        for entry in cand["entries"]:
            Path(entry["base_dir"], "revision").write_text("new")
        a, left = self._records(suite, base)
        b, right = self._records(suite, cand)
        for tid, row in left.items():
            old, new = row["completions"][0], right[tid]["completions"][0]
            summary = dict(K=json.loads(old["summary"]), L=json.loads(new["summary"]))
            old["summary"] = "```json\n" + json.dumps(summary) + "\n```"
            row["authors"] += right[tid]["authors"]
            row["arm"] = "K"
            right[tid] = dict(json.loads(json.dumps(row)), arm="L")
        x = ser.grade_submission(suite, a, reviews=left)
        y = ser.grade_submission(suite, b, reviews=right)
        self.assertEqual(ser.compare_runs(x, y)["decision"], "PROMOTE")
        self.assertEqual(ser.compare_runs(y, x)["decision"], "REJECT")
        for change in ("self", "same_side", "mixed"):
            bad = json.loads(json.dumps(right))
            r = bad["task_code#t1"]
            if change == "self":
                r["authors"].append(r["completions"][0]["childThreadId"])
            elif change == "same_side":
                r["arm"] = "K"
            else:
                r["completions"][0]["summary"] += " "
                different = ser.grade_submission(suite, b, reviews=bad)
                self.assertEqual(ser.compare_runs(x, different)["decision"], "REJECT")
                continue
            with self.subTest(change=change), self.assertRaises(ser.EvalError):
                ser.grade_submission(suite, b, reviews=bad)

    def test_checker_inputs_pinned_and_paths_portable(self):
        for external in (False, True):
            with tempfile.TemporaryDirectory() as tmp, self.subTest(external=external):
                root = Path(tmp)
                suite = self._mini_suite()
                task = suite["tasks"][0]
                tools = root / "helpers" if external else root
                tools.mkdir(exist_ok=True)
                path = root / "suite.json"
                checker = tools / "check.py"
                checker.write_text("import sys;assert open(sys.argv[1]).read()=='print(1)'")
                gc = dict(inputs=["check.py"], vars={"src": "${base_dir}/cli.py"}, gates=[
                    dict(id="check", type="command_pass", command=["${python}", "${contract_dir}/check.py", "${src}"])])
                if external:
                    (tools / "gate.json").write_text(json.dumps(gc))
                    task["gate_contract"] = "helpers/gate.json"
                else:
                    task["gate_contract"] = gc
                sub, receipts = self._records(suite, self._ready(suite), path)

                def grade():
                    return ser.grade_submission(suite, sub, reviews=receipts, suite_path=path)
                run = grade()
                self.assertEqual(run["metrics"]["passed_trials"], 2)
                gates_only = ser.grade_submission(suite, sub, suite_path=path)
                self.assertEqual(gates_only["metrics"]["passed_trials"], 2)
                self.assertEqual(run["trials"][0]["vars"]["src"], "${base_dir}/cli.py")
                relocated = root / "neutral"
                import shutil
                shutil.copytree(sub["entries"][0]["base_dir"], relocated)
                sub["entries"][0]["base_dir"] = str(relocated)
                self.assertEqual(grade()["metrics"]["passed_trials"], 2)
                checker.write_text("pass")
                with self.assertRaisesRegex(ser.EvalError, "contract"):
                    grade()
                del gc["inputs"]
                task["gate_contract"] = gc
                with self.assertRaisesRegex(ser.EvalError, "Undeclared"):
                    grade()

    def test_interrupted_gate_is_not_a_comparison(self):
        suite = self._mini_suite()
        suite["tasks"][0]["gate_contract"] = dict(gates=[
            dict(id="unit", type="command_pass", command=["${python}", "run.py"], timeout_s=1)])
        def run(code):
            sub = self._ready(suite)
            Path(sub["entries"][0]["base_dir"], "run.py").write_text(code)
            return self._grade(suite, sub)
        ok = run("print(42)")
        timeout = run("import time; time.sleep(4)")
        self.assertEqual(timeout["metrics"]["passed_trials"], 1)
        for a, b in ((ok, timeout), (timeout, ok)):
            self.assertEqual(ser.compare_runs(a, b)["decision"], "HOLD")

    def test_gate_writes_only_to_copy(self):
        suite = self._mini_suite()
        suite["tasks"][0]["gate_contract"] = dict(gates=[
            dict(id="unit", type="command_pass", command=["${python}", "-m", "unittest"], stderr_regex="Ran 1 test")])
        sub = self._ready(suite)
        root = Path(sub["entries"][0]["base_dir"])
        (root / "test_one.py").write_text("import unittest\nfrom pathlib import Path\nclass T(unittest.TestCase):\n"
                                         "    def test_write(self): Path('scratch').write_text('log')\n")
        sub, records = self._records(suite, sub)
        for _ in range(2):
            run = ser.grade_submission(suite, sub, reviews=records)
            self.assertEqual(run["metrics"]["passed_trials"], 2)
            self.assertFalse((root/"scratch").exists() or (root/"__pycache__").exists())

    def test_mcp_authors_are_valid_but_not_delegated_critics(self):
        from uuid import uuid4
        suite, sub, reviews = self._passing_review()
        row = reviews["task_code#t1"]
        for thread in ("mcp:" + str(uuid4()), "mcp:launch:" + "a" * 64):
            with self.subTest(thread=thread):
                row["authors"] = [thread]
                graded = ser.grade_submission(suite, sub, reviews=reviews)
                self.assertEqual(graded["metrics"]["passed_trials"], 2)
                job = row["completions"][0]
                row["completions"] = [dict(job, childThreadId=thread)]
                with self.assertRaisesRegex(ser.EvalError, "authored"):
                    ser.grade_submission(suite, sub, reviews=reviews)
                row["authors"] = [str(uuid4())]
                with self.assertRaisesRegex(ser.EvalError, "first-turn"):
                    ser.grade_submission(suite, sub, reviews=reviews)
                row["completions"] = [job]

    def test_bad_id_and_unsubstantiated_blocker(self):
        suite, sub, reviews = self._passing_review()
        row = reviews["task_code#t1"]
        job = row["completions"][0]
        original = row["authors"]
        for author in ("model-x", job["childThreadId"].replace("thread:", "node:")):
            row["authors"] = [author]
            with self.assertRaisesRegex(ser.EvalError, "thread ID"):
                ser.grade_submission(suite, sub, reviews=reviews)
        row["authors"] = original
        for issue in ("I prefer blue", dict(id="B1", spec_ref="spec", evidence=" ")):
            card = json.loads(job["summary"])
            job["summary"] = json.dumps(dict(card, blocking_issues=[issue]))
            with self.assertRaisesRegex(ser.EvalError, "evidence"):
                ser.grade_submission(suite, sub, reviews=reviews)

    def test_explicit_deterministic_only_and_failed_cli(self):
        suite = self._mini_suite()
        suite["scoring"]["deterministic_only"] = True
        sub, _ = self._records(suite, self._ready(suite))
        good = ser.grade_submission(suite, sub)
        Path(sub["entries"][0]["base_dir"], "cli.py").unlink()
        bad = ser.grade_submission(suite, sub)
        self.assertEqual(ser.compare_runs(bad, good)["decision"], "PROMOTE")
        with tempfile.TemporaryDirectory() as tmp:
            sp, ep = Path(tmp)/"suite.json", Path(tmp)/"sub.json"
            sp.write_text(json.dumps(suite))
            ep.write_text(json.dumps(sub))
            result = _run_cli("skill_eval_runner.py", "grade", str(sp), "--submission", str(ep))
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertEqual(json.loads(result.stdout)["metrics"]["passed_trials"], 1)
        suite["scoring"]["require_zero_gate_blockers"] = False
        with self.assertRaisesRegex(ser.EvalError, "unsupported"):
            ser.grade_submission(suite, sub)

    def _mini_suite(self) -> dict:
        return {
            "schema": ser.SUITE_SCHEMA,
            "suite_id": "mini-shortcut-suite",
            "scoring": {
                "scale_min": 0.0,
                "scale_max": 10.0,
                "pass_score_threshold": 8.0,
                "promotion_policy": {
                    "min_pass_rate_delta": 0.0,
                    "min_mean_score_delta": 0.25,
                    "max_new_blockers": 0,
                    "max_task_score_regression": 0.5,
                    "min_evaluated_tasks": 2,
                },
            },
            "tasks": [
                {
                    "id": "task_code",
                    "domain": "backend-cli",
                    "shortcut_trap": "Swallowing errors",
                    "prompt": "Build clean CLI",
                    "gate_contract": {
                        "schema": vg.CONTRACT_SCHEMA,
                        "name": "code-gate",
                        "gates": [
                            {"id": "exists", "type": "file_nonempty", "path": "cli.py"},
                            {"id": "no_swallow", "type": "regex_absent", "path": "cli.py", "pattern": r"except\s*:\s*pass"},
                        ],
                    },
                    "rubric": [
                        {"id": "correctness", "weight": 0.6, "criteria": "Correct"},
                        {"id": "robustness", "weight": 0.4, "criteria": "Robust"},
                    ],
                },
                {
                    "id": "task_research",
                    "domain": "research-claims",
                    "shortcut_trap": "Stale memory",
                    "prompt": "Cite primary sources",
                    "gate_contract": {
                        "schema": vg.CONTRACT_SCHEMA,
                        "name": "research-gate",
                        "gates": [
                            {"id": "has_url", "type": "regex_present", "path": "report.md", "pattern": r"https://"},
                        ],
                    },
                    "rubric": [
                        {"id": "grounding", "weight": 1.0, "criteria": "Primary sources"},
                    ],
                },
            ],
        }

    def test_rejects_duplicate_trial_ids_across_tasks_and_generated_ids(self) -> None:
        suite = self._mini_suite()
        sub = ser.make_submission_template(suite, "baseline")
        first, second = sub["entries"]
        second["trial_id"] = first["trial_id"]
        with self.assertRaisesRegex(ser.EvalError, "Duplicate trial_id"):
            ser.grade_submission(suite, sub)
        del first["trial_id"]
        with self.assertRaisesRegex(ser.EvalError, "Duplicate trial_id"):
            ser.grade_submission(suite, sub)

    def test_rounded_rubric_weights_preserve_scale_and_compare(self) -> None:
        for weight, score in ((0.1667, 10), (0.1666, 1), (0.1667, 7.5)):
            with self.subTest(weight=weight, score=score):
                suite = self._mini_suite()
                suite["scoring"]["scale_min"] = 1
                suite["tasks"][0]["rubric"] = [
                    {"id": str(i), "weight": weight, "criteria": "Check"} for i in range(6)
                ]
                sub = self._template(suite, "base")
                for entry in sub["entries"]:
                    scores = entry["critic_scorecard"]["criteria_scores"]
                    scores.update(dict.fromkeys(scores, score))
                run = self._grade(suite, sub)
                self.assertEqual(run["trials"][0]["score"], score)
                self.assertEqual(ser.compare_runs(run, run)["decision"], "HOLD")

    def test_require_critic_rejects_overall_only_even_in_panel(self) -> None:
        suite = self._mini_suite()
        sub = self._template(suite, "baseline")
        first = sub["entries"][0]
        panel = [first.pop("critic_scorecard"), {"overall_score": 10}]
        first["critic_scorecards"] = panel
        self.assertEqual(self._grade(suite, sub)["trials"][0]["score"], 5)
        with self.assertRaisesRegex(ser.EvalError, "criteria_scores"):
            self._grade(suite, sub, require_critic=True)
        panel[1]["criteria_scores"] = {"correctness": 10, "robustness": 10}
        self.assertEqual(self._grade(suite, sub, require_critic=True)["trials"][0]["score"], 5)

    def test_full_coverage_cli_suite_policy_and_paired_partial_runs(self) -> None:
        suite = self._mini_suite()
        suite["scoring"]["promotion_policy"]["min_evaluated_tasks"] = 1
        sub = self._template(suite, "baseline")
        sub["entries"].pop()
        with tempfile.TemporaryDirectory() as tmp:
            sp = Path(tmp) / "suite.json"
            ep = Path(tmp) / "entries.json"
            sp.write_text(json.dumps(suite), encoding="utf-8")
            ep.write_text(json.dumps(self._records(suite, sub)[0]), encoding="utf-8")
            proc = _run_cli("skill_eval_runner.py", "grade", str(sp), "--submission", str(ep),
                            "--require-full-coverage")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("task_research", json.loads(proc.stderr)["error"])
        partial = self._grade(suite, sub)
        self.assertEqual(partial["metrics"]["missing_task_ids"], ["task_research"])
        sub["entries"][0]["critic_scorecard"]["criteria_scores"]["correctness"] = 10
        better = self._grade(suite, sub)
        self.assertEqual(ser.compare_runs(partial, better)["decision"], "REJECT")
        suite["scoring"]["require_full_coverage"] = True
        with self.assertRaisesRegex(ser.EvalError, "task_research"):
            self._grade(suite, sub)

    def test_compare_matches_task_trial_identity_and_scoring_not_order(self) -> None:
        suite = self._mini_suite()
        sub = self._template(suite, "baseline")
        baseline = self._grade(suite, sub)
        sub["entries"].reverse()
        reordered = self._grade(suite, sub)
        self.assertEqual(ser.compare_runs(baseline, reordered)["decision"], "HOLD")
        for change in ("extra", "rename", "swap", "unscored"):
            with self.subTest(change=change):
                candidate = self._template(suite, "candidate")
                first, second = candidate["entries"]
                if change == "extra":
                    candidate["entries"].append(dict(first, trial_id="extra"))
                elif change == "rename":
                    first["trial_id"] = "replacement"
                elif change == "swap":
                    first["trial_id"], second["trial_id"] = second["trial_id"], first["trial_id"]
                else:
                    del first["critic_scorecard"]
                if change == "unscored":
                    with self.assertRaisesRegex(ser.EvalError, "every trial"):
                        self._grade(suite, candidate)
                    continue
                comparison = ser.compare_runs(baseline, self._grade(suite, candidate))
                self.assertEqual(comparison["decision"], "REJECT")
                self.assertIn("coverage", " ".join(comparison["reasons"]))

    def test_trial_vars_cannot_override_builtins_or_weaken_paired_thresholds(self) -> None:
        suite = self._mini_suite()
        suite["tasks"][0]["gate_contract"]["gates"][0]["min_bytes"] = "${minimum}"
        sub = self._template(suite, "base")
        entry = sub["entries"][0]
        for key in ("python", "base_dir", "contract_dir"):
            entry["vars"] = {key: "other", "minimum": 1}
            with self.subTest(key=key), self.assertRaisesRegex(ser.EvalError, key):
                self._grade(suite, sub)
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "cli.py").write_bytes(b"pass")
            entry.update(base_dir=tmp, vars={"minimum": 10})
            baseline = self._grade(suite, sub)
            self.assertFalse(baseline["trials"][0]["gate_passed"])
            self.assertEqual(baseline["trials"][0]["vars"], {"minimum": "10"})
            entry["vars"]["minimum"] = 1
            candidate = self._grade(suite, sub)
            self.assertEqual(candidate["suite_digest"], baseline["suite_digest"])
            self.assertTrue(candidate["trials"][0]["gate_passed"])
            comparison = ser.compare_runs(baseline, candidate)
            self.assertEqual(comparison["decision"], "REJECT")
            self.assertIn("vars", " ".join(comparison["reasons"]))

    def test_compare_pairs_effective_vars_not_override_syntax_or_key_order(self) -> None:
        suite = self._mini_suite()
        contract = suite["tasks"][0]["gate_contract"]
        contract["vars"] = {"source": "cli.py"}
        contract["gates"][0]["path"] = "${target}"
        sub = self._template(suite, "base")
        entry = sub["entries"][0]
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "cli.py").write_bytes(b"pass")
            entry.update(base_dir=tmp, vars={"alias": "${source}", "target": "${alias}"})
            baseline = self._grade(suite, sub)
            effective = dict.fromkeys(("source", "alias", "target"), "cli.py")
            self.assertEqual(baseline["trials"][0]["vars"], effective)
            entry["vars"] = effective
            equivalent = self._grade(suite, sub)
            self.assertEqual(ser.compare_runs(baseline, equivalent)["decision"], "HOLD")
            # One-pass interpolation now sends a literal placeholder to the file gate.
            entry["vars"] = {"target": "${alias}", "alias": "${source}"}
            changed = self._grade(suite, sub)
            self.assertEqual(changed["trials"][0]["vars"]["target"], "${source}")
            comparison = ser.compare_runs(changed, baseline)
            self.assertEqual(comparison["decision"], "REJECT")
            self.assertIn("vars", " ".join(comparison["reasons"]))

    def test_compare_checks_verdict_and_score_even_with_consistent_aggregates(self) -> None:
        suite = self._mini_suite()
        run = self._grade(suite, self._template(suite, "base"))
        for field in ("passed", "blocking_failures", "low", "high", "missing_vars", "missing_verdict", "results"):
            with self.subTest(field=field):
                changed = json.loads(json.dumps(run))
                trial = changed["trials"][0]
                verdict = trial["gate_verdict"]
                if field == "passed":
                    verdict["passed"] = not trial["gate_passed"]
                elif field == "blocking_failures":
                    verdict["summary"][field] += 1
                elif field == "missing_verdict":
                    del trial["gate_verdict"]
                elif field == "results":
                    verdict["results"][0]["passed"] = not verdict["results"][0]["passed"]
                elif field == "missing_vars":
                    del trial["vars"]
                else:
                    trial["score"] = -1 if field == "low" else 11
                    trial["passed"] = ser._trial_passed(trial, changed["scoring"])
                    changed.update(ser._aggregate_trials(changed["trials"], changed["suite_task_ids"]))
                for pair in ((run, changed), (changed, run)):
                    with self.assertRaisesRegex(ser.EvalError, "trial"):
                        ser.compare_runs(*pair)

    def test_ambiguous_critic_fields_fail_before_grading(self) -> None:
        suite = self._mini_suite()
        sub = self._template(suite, "baseline")
        entry = sub["entries"][0]
        entry["critic_scorecards"] = [entry["critic_scorecard"]]
        entry["critic_scorecard"] = {"overall_score": 10, "blocking_issues": ["ignored"]}
        for required in (False, True):
            with self.assertRaisesRegex(ser.EvalError, "both critic_scorecard"):
                ser.grade_submission(suite, sub, require_critic=required)

    def test_compare_recomputes_metrics_and_task_summary_for_both_runs(self) -> None:
        suite = self._mini_suite()
        sub = self._template(suite, "base")
        run = self._grade(suite, sub)
        for section, field, value in (
            ("metrics", "mean_score", 10), ("metrics", "pass_rate", 1.0),
            ("metrics", "blocker_count", 0), ("metrics", "total_suite_tasks", 1),
            ("metrics", "missing_task_ids", ["task_code"]), ("metrics", "wilson_ci", {}),
            ("task_summary", "mean_score", 10), ("task_summary", "gate_pass_rate", 1.0),
            ("task_summary", "blocker_count", 0),
        ):
            with self.subTest(section=section, field=field):
                changed = json.loads(json.dumps(run))
                row = changed[section] if section == "metrics" else changed[section]["task_code"]
                row[field] = value
                for pair in ((run, changed), (changed, run)):
                    with self.assertRaisesRegex(ser.EvalError, section):
                        ser.compare_runs(*pair)
        del run["suite_digest"]
        with self.assertRaisesRegex(ser.EvalError, "suite_digest"):
            ser.compare_runs(run, run)

    def test_suite_digest_pins_external_gates_inline_gates_and_scoring(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            suite = self._mini_suite()
            sub = self._ready(suite)
            task = suite["tasks"][0]
            external = Path(tmp) / "gate.json"
            original = task["gate_contract"]
            external.write_text(json.dumps(original), encoding="utf-8")
            task["gate_contract"] = external.name
            suite_path = Path(tmp) / "suite.json"
            baseline = self._grade(suite, sub, suite_path=suite_path)
            external.write_text(json.dumps(original, sort_keys=True, indent=4), encoding="utf-8")
            reordered = json.loads(json.dumps(suite, sort_keys=True))
            stable = self._grade(reordered, sub, suite_path=suite_path)
            self.assertEqual(baseline["suite_digest"], stable["suite_digest"])
            sub["entries"][1]["critic_scorecard"]["criteria_scores"]["grounding"] = 10
            Path(sub["entries"][1]["base_dir"], "report.md").write_text("https://example.org/verified")
            better = self._grade(suite, sub, suite_path=suite_path)
            self.assertEqual(ser.compare_runs(baseline, better)["decision"], "PROMOTE")
            for change in ("external", "inline", "scoring"):
                with self.subTest(change=change):
                    modified = json.loads(json.dumps(suite))
                    external.write_text(json.dumps(original), encoding="utf-8")
                    if change == "external":
                        external.write_text(json.dumps({"gates": original["gates"][:1]}), encoding="utf-8")
                    elif change == "inline":
                        modified["tasks"][1]["gate_contract"]["gates"][0]["pattern"] = "."
                    else:
                        modified["scoring"]["pass_score_threshold"] = 1
                    candidate = self._grade(modified, sub, suite_path=suite_path)
                    self.assertNotEqual(baseline["suite_digest"], candidate["suite_digest"])
                    self.assertEqual(ser.compare_runs(baseline, candidate)["decision"], "REJECT")

    def test_compare_never_adopts_candidate_scoring_or_promotion_policy(self) -> None:
        suite = self._mini_suite()
        sub = self._ready(suite)
        baseline = self._grade(suite, sub)
        Path(sub["entries"][1]["base_dir"], "report.md").write_text("https://example.org/spec")
        sub["entries"][1]["critic_scorecard"]["criteria_scores"]["grounding"] = 9.2
        candidate = self._grade(suite, sub)
        self.assertEqual(ser.compare_runs(baseline, candidate)["decision"], "HOLD")
        override = {"min_mean_score_delta": 0.05}
        self.assertEqual(ser.compare_runs(baseline, candidate, policy_overrides=override)["decision"], "HOLD")
        for change in ("policy", "threshold"):
            changed = json.loads(json.dumps(candidate))
            if change == "policy":
                changed["scoring"]["promotion_policy"].update(override)
            else:
                changed["scoring"]["pass_score_threshold"] = 0
            comparison = ser.compare_runs(baseline, changed)
            self.assertEqual(comparison["decision"], "REJECT")
            self.assertEqual(comparison["policy"]["min_mean_score_delta"], 0.25)

    def test_compare_matches_panel_members_and_score_modes_not_order(self) -> None:
        suite = self._mini_suite()
        sub = self._ready(suite)
        entry = sub["entries"][0]
        card = entry.pop("critic_scorecard")
        entry["critic_scorecards"] = [dict(card, judge="a"), dict(card, judge="b")]
        baseline = self._grade(suite, sub)
        Path(entry["base_dir"], "cli.py").write_text("print(2)")
        high = {"criteria_scores": {"correctness": 10, "robustness": 10}}
        for change in ("reorder", "drop", "replace", "overall"):
            with self.subTest(change=change):
                panel = [dict(high, judge="b"), dict(high, judge="a")]
                if change == "drop":
                    panel.pop()
                elif change == "replace":
                    panel[1]["judge"] = "c"
                elif change == "overall":
                    panel[1] = {"judge": "a", "overall_score": 10}
                entry["critic_scorecards"] = panel
                result = ser.compare_runs(baseline, self._grade(suite, sub))
                self.assertEqual(result["decision"], "PROMOTE" if change == "reorder" else "REJECT")

    def test_wilson_ci_bounds(self) -> None:
        empty = ser.wilson_ci(0, 0)
        self.assertEqual((empty["lower"], empty["upper"]), (0.0, 0.0))
        all_pass = ser.wilson_ci(10, 10)
        self.assertGreater(all_pass["lower"], 0.70)
        self.assertEqual(all_pass["upper"], 1.0)
        mid = ser.wilson_ci(8, 10)
        self.assertAlmostEqual(mid["rate"], 0.8, places=6)
        self.assertLess(mid["lower"], 0.8)
        self.assertGreater(mid["upper"], 0.8)

    def test_seed_shortcut_traps_suite_valid_via_cli(self) -> None:
        proc = _run_cli("skill_eval_runner.py", "validate-suite", str(REFS_DIR / "shortcut-traps.suite.json"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertTrue(out["valid"])
        self.assertEqual(out["task_count"], 4)

    def test_grade_and_compare_promote_hold_reject_and_nit_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            suite = self._mini_suite()
            suite_path = root / "suite.json"
            suite_path.write_text(json.dumps(suite), encoding="utf-8")

            # Workspace: baseline fails task_code hard gate (except: pass), passes task_research
            b_code = root / "base_code"
            b_code.mkdir()
            (b_code / "cli.py").write_text("try:\n    x()\nexcept: pass\n", encoding="utf-8")
            b_res = root / "base_res"
            b_res.mkdir()
            (b_res / "report.md").write_text("Primary: https://example.org/spec\n", encoding="utf-8")

            # Workspace: candidate passes BOTH hard gates
            c_code = root / "cand_code"
            c_code.mkdir()
            (c_code / "cli.py").write_text("def main():\n    return 0\n", encoding="utf-8")
            c_res = root / "cand_res"
            c_res.mkdir()
            (c_res / "report.md").write_text("Primary: https://example.org/spec\n", encoding="utf-8")

            base_sub = {
                "schema": ser.SUBMISSION_SCHEMA,
                "suite_id": suite["suite_id"],
                "variant": "baseline",
                "entries": [
                    {
                        "task_id": "task_code",
                        "base_dir": str(b_code),
                        "critic_scorecard": {
                            "judge": "opus-xhigh-blind",
                            "criteria_scores": {"correctness": 7.0, "robustness": 6.5},
                            "blocking_issues": [{"id": "silent", "spec_ref": "Report errors", "evidence": "cli.py swallows exceptions"}],
                            "nits": [],
                        },
                    },
                    {
                        "task_id": "task_research",
                        "base_dir": str(b_res),
                        "critic_scorecard": {
                            "judge": "opus-xhigh-blind",
                            "criteria_scores": {"grounding": 8.4},
                            "blocking_issues": [],
                            "nits": [],
                        },
                    },
                ],
            }

            cand_sub = {
                "schema": ser.SUBMISSION_SCHEMA,
                "suite_id": suite["suite_id"],
                "variant": "candidate",
                "entries": [
                    {
                        "task_id": "task_code",
                        "base_dir": str(c_code),
                        "critic_scorecard": {
                            "judge": "opus-xhigh-blind",
                            "criteria_scores": {"correctness": 9.0, "robustness": 9.0},
                            "blocking_issues": [],
                            # Explicit test: 5 nits MUST NEVER block or lower score!
                            "nits": ["nit1", "nit2", "nit3", "nit4", "nit5"],
                        },
                    },
                    {
                        "task_id": "task_research",
                        "base_dir": str(c_res),
                        "critic_scorecard": {
                            "judge": "opus-xhigh-blind",
                            "criteria_scores": {"grounding": 8.8},
                            "blocking_issues": [],
                            "nits": ["minor wording nit"],
                        },
                    },
                ],
            }

            base_run = self._grade(suite, base_sub)
            cand_run = self._grade(suite, cand_sub)

            self.assertEqual(base_run["metrics"]["pass_rate"], 0.5)
            self.assertEqual(base_run["metrics"]["blocker_count"], 2)  # 1 gate + 1 critic
            self.assertEqual(cand_run["metrics"]["pass_rate"], 1.0)
            self.assertEqual(cand_run["metrics"]["blocker_count"], 0)
            self.assertEqual(cand_run["metrics"]["nit_count"], 6)
            self.assertAlmostEqual(cand_run["metrics"]["mean_score"], 8.9, places=4)

            # 1. PROMOTE: baseline -> candidate
            cmp_promote = ser.compare_runs(base_run, cand_run)
            self.assertEqual(cmp_promote["decision"], "PROMOTE")
            self.assertEqual(cmp_promote["delta_vs_baseline"]["pass_rate_delta"], 0.5)
            self.assertEqual(cmp_promote["delta_vs_baseline"]["blocker_delta"], -2)

            # 2. HOLD: candidate vs candidate +0.10 micro-polish (below 0.25 saturation bar)
            cand_tiny_sub = json.loads(json.dumps(cand_sub))
            cand_tiny_sub["variant"] = "candidate_micro"
            cand_tiny_sub["entries"][1]["critic_scorecard"]["criteria_scores"]["grounding"] = 9.0
            cand_tiny_run = self._grade(suite, cand_tiny_sub)
            cmp_hold = ser.compare_runs(cand_run, cand_tiny_run)
            self.assertEqual(cmp_hold["decision"], "HOLD")

            # 3. REJECT: candidate vs regressed candidate with 1 new critic blocker
            cand_reg_sub = json.loads(json.dumps(cand_sub))
            cand_reg_sub["variant"] = "candidate_regressed"
            cand_reg_sub["entries"][0]["critic_scorecard"]["blocking_issues"] = [
                {"id": "race", "spec_ref": "Atomic update", "evidence": "Concurrent writes lost a row"}]
            cand_reg_run = self._grade(suite, cand_reg_sub)
            cmp_reject = ser.compare_runs(cand_run, cand_reg_run)
            self.assertEqual(cmp_reject["decision"], "REJECT")

            # 4. CLI compare --fail-on-reject returns exit 1 on REJECT and 0 on PROMOTE
            p_base = root / "base_run.json"
            p_cand = root / "cand_run.json"
            p_reg = root / "reg_run.json"
            p_base.write_text(json.dumps(base_run), encoding="utf-8")
            p_cand.write_text(json.dumps(cand_run), encoding="utf-8")
            p_reg.write_text(json.dumps(cand_reg_run), encoding="utf-8")

            proc_prom = _run_cli("skill_eval_runner.py", "compare", str(p_base), str(p_cand), "--require-promote")
            self.assertEqual(proc_prom.returncode, 0, proc_prom.stderr)
            proc_rej = _run_cli("skill_eval_runner.py", "compare", str(p_cand), str(p_reg), "--fail-on-reject")
            self.assertEqual(proc_rej.returncode, 1)

    def test_rejects_omitted_task_hidden_regression_and_supports_multijudge_and_init(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            suite = self._mini_suite()
            suite_path = root / "suite.json"
            suite_path.write_text(json.dumps(suite), encoding="utf-8")

            # init-submission CLI generates valid template
            proc_init = _run_cli("skill_eval_runner.py", "init-submission", str(suite_path), "--variant", "v_test")
            self.assertEqual(proc_init.returncode, 0, proc_init.stderr)
            tpl = json.loads(proc_init.stdout)
            self.assertEqual(tpl["variant"], "v_test")
            self.assertEqual(len(tpl["entries"]), 2)

            ok_code = root / "code"
            ok_code.mkdir()
            (ok_code / "cli.py").write_text("print('ok')\n", encoding="utf-8")
            ok_res = root / "res"
            ok_res.mkdir()
            (ok_res / "report.md").write_text("Source: https://example.org\n", encoding="utf-8")

            # Multi-judge averaging (scores 8.0 and 9.0 -> 8.5)
            base_sub = {
                "schema": ser.SUBMISSION_SCHEMA,
                "suite_id": suite["suite_id"],
                "variant": "base",
                "entries": [
                    {
                        "task_id": "task_code",
                        "base_dir": str(ok_code),
                        "critic_scorecards": [
                            {"judge": "j1", "criteria_scores": {"correctness": 8.0, "robustness": 8.0}, "blocking_issues": [], "nits": []},
                            {"judge": "j2", "criteria_scores": {"correctness": 9.0, "robustness": 9.0}, "blocking_issues": [], "nits": []},
                        ],
                    },
                    {
                        "task_id": "task_research",
                        "base_dir": str(ok_res),
                        "critic_scorecard": {"judge": "j1", "criteria_scores": {"grounding": 9.0}, "blocking_issues": [], "nits": []},
                    },
                ],
            }
            base_run = self._grade(suite, base_sub)
            self.assertAlmostEqual(base_run["task_summary"]["task_code"]["mean_score"], 8.5, places=4)

            # Hidden single-task regression (-0.7 on task_research) even though overall mean rises (+0.35)!
            hidden_reg_sub = json.loads(json.dumps(base_sub))
            hidden_reg_sub["variant"] = "hidden_reg"
            hidden_reg_sub["entries"][0] = {
                "task_id": "task_code",
                "base_dir": str(ok_code),
                "critic_scorecard": {"judge": "j1", "criteria_scores": {"correctness": 9.9, "robustness": 9.9}, "blocking_issues": [], "nits": []},
            }
            hidden_reg_sub["entries"][1]["critic_scorecard"]["criteria_scores"]["grounding"] = 8.3
            hidden_reg_run = self._grade(suite, hidden_reg_sub)
            cmp_hidden = ser.compare_runs(base_run, hidden_reg_run)
            self.assertEqual(cmp_hidden["decision"], "REJECT")

            # Cherry-picking guard: candidate omits task_research
            cherry_sub = json.loads(json.dumps(base_sub))
            cherry_sub["variant"] = "cherry_picked"
            cherry_sub["entries"] = [cherry_sub["entries"][0]]
            cherry_run = self._grade(suite, cherry_sub)
            cmp_cherry = ser.compare_runs(base_run, cherry_run)
            self.assertEqual(cmp_cherry["decision"], "REJECT")


# ---------------------------------------------------------------------------
# B3: capability_probe.py tests
# ---------------------------------------------------------------------------


class CapabilityProbeTests(unittest.TestCase):
    def test_live_ledger_valid_and_routing_md_in_sync(self) -> None:
        ledger = cp.load_ledger(REFS_DIR / "capabilities-ledger.json")
        self.assertGreaterEqual(len(ledger["probes"]), 5)

        proc = _run_cli(
            "capability_probe.py",
            "render-md",
            "--ledger",
            str(REFS_DIR / "capabilities-ledger.json"),
            "--render-routing",
            str(REFS_DIR / "ROUTING.md"),
            "--check",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertTrue(out["in_sync"])
        routing_lines = (REFS_DIR / "ROUTING.md").read_text(encoding="utf-8").splitlines()
        self.assertLessEqual(len(routing_lines), 35)
        domains = [p["domain"] for p in ledger["probes"] if p.get("status", "active") == "active"]
        self.assertEqual(len(domains), len(set(domains)))
        web = [line for line in routing_lines if "`web-3d-rendering`" in line]
        self.assertEqual(len(web), 1)
        for term in ("WebGPU", "WebGL2", "UV0", "UV2 GI", "planar"):
            self.assertIn(term, web[0])
        self.assertIn("| Domain | Winner | 1-Line Rule | #1 Trap |", routing_lines)

    def test_record_compare_render_and_stale_check_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger_path = root / "ledger.json"
            md_path = root / "CAPABILITIES.md"

            probe_a = {
                "probe_id": "probe_2026_12_test_parser",
                "title": "JSON Parser Speed: Fast vs Legacy",
                "domain": "systems-io",
                "measured_date": "2026-10-01",
                "ttl_days": 60,
                "status": "active",
                "environment": "CPU x64 Python 3.12",
                "question": "Which parser is faster on 10 MB payloads?",
                "winner": "fast_arm",
                "routing_rule": "Use fast_arm for large payloads.",
                "tags": ["io", "python"],
                "arms": [
                    {
                        "arm_id": "fast_arm",
                        "label": "Fast Arm",
                        "metrics": {"ms": 12.5, "errors": 0},
                        "failure_boundaries": ["Needs UTF-8"],
                        "artifacts": ["bench/fast.json"],
                    },
                    {
                        "arm_id": "legacy_arm",
                        "label": "Legacy Arm",
                        "metrics": {"ms": 50.0, "errors": 0},
                        "failure_boundaries": ["4x slower"],
                        "artifacts": ["bench/legacy.json"],
                    },
                ],
            }
            entry_path = root / "entry.json"
            entry_path.write_text(json.dumps(probe_a), encoding="utf-8")

            # Record new probe + render MD
            proc_rec = _run_cli(
                "capability_probe.py",
                "record",
                "--ledger",
                str(ledger_path),
                "--entry",
                str(entry_path),
                "--render-md",
                str(md_path),
            )
            self.assertEqual(proc_rec.returncode, 0, proc_rec.stderr)
            self.assertEqual(json.loads(proc_rec.stdout)["action"], "inserted")
            self.assertTrue(md_path.is_file())
            self.assertIn("probe_2026_12_test_parser", md_path.read_text(encoding="utf-8"))

            # Compare computes exact delta (-37.5 ms) and ratio (0.25)
            proc_cmp = _run_cli(
                "capability_probe.py",
                "compare",
                "--ledger",
                str(ledger_path),
                "--probe-id",
                "probe_2026_12_test_parser",
            )
            self.assertEqual(proc_cmp.returncode, 0, proc_cmp.stderr)
            cmp_data = json.loads(proc_cmp.stdout)["probes"][0]
            ms_delta = cmp_data["vs_other_arms"][0]["shared_numeric_deltas"]["ms"]
            self.assertEqual(ms_delta["delta_winner_minus_other"], -37.5)
            self.assertEqual(ms_delta["ratio_winner_over_other"], 0.25)

            # Stale-check: fresh on 2026-11-25 (55d <= 60d, upcoming warning!), stale on 2026-12-18 (78d > 60d)
            proc_fresh = _run_cli(
                "capability_probe.py",
                "stale-check",
                "--ledger",
                str(ledger_path),
                "--as-of",
                "2026-11-25",
                "--fail-on-stale",
            )
            self.assertEqual(proc_fresh.returncode, 0, proc_fresh.stderr)
            fresh_rep = json.loads(proc_fresh.stdout)
            self.assertTrue(fresh_rep["all_fresh"])
            self.assertEqual(fresh_rep["upcoming_expiry_count"], 1)

            proc_stale = _run_cli(
                "capability_probe.py",
                "stale-check",
                "--ledger",
                str(ledger_path),
                "--as-of",
                "2026-12-18",
                "--fail-on-stale",
            )
            self.assertEqual(proc_stale.returncode, 1)
            stale_rep = json.loads(proc_stale.stdout)
            self.assertEqual(stale_rep["stale_count"], 1)

            # Update same probe_id -> action == "updated", no duplicates
            probe_a["measured_date"] = "2026-12-18"
            entry_path.write_text(json.dumps(probe_a), encoding="utf-8")
            proc_upd = _run_cli(
                "capability_probe.py",
                "record",
                "--ledger",
                str(ledger_path),
                "--entry",
                str(entry_path),
                "--render-md",
                str(md_path),
            )
            self.assertEqual(proc_upd.returncode, 0, proc_upd.stderr)
            upd_out = json.loads(proc_upd.stdout)
            self.assertEqual(upd_out["action"], "updated")
            self.assertEqual(upd_out["total_probes"], 1)

    def test_capability_probe_validation_filtering_and_archived_exclusion(self) -> None:
        ledger = cp.load_ledger(REFS_DIR / "capabilities-ledger.json")
        # Domain and tag filtering
        web_items = cp.compare_ledger(ledger, domain="web-3d-rendering")
        self.assertGreaterEqual(len(web_items), 1)
        self.assertIn("probe_2026_12_browser_3d_webgl2_architecture", [w["probe_id"] for w in web_items])

        pbr_items = cp.compare_ledger(ledger, tag="pbr")
        self.assertGreaterEqual(len(pbr_items), 1)

        # Archived old probe does NOT trigger stale_count
        orig_archived = sum(1 for p in ledger["probes"] if p.get("status") == "archived")
        archived_ledger = json.loads(json.dumps(ledger))
        archived_probe = json.loads(json.dumps(archived_ledger["probes"][0]))
        archived_probe["probe_id"] = "probe_2024_01_legacy"
        archived_probe["measured_date"] = "2024-01-01"
        archived_probe["status"] = "archived"
        archived_ledger["probes"].append(archived_probe)
        rep = cp.check_staleness(archived_ledger, as_of=cp._parse_iso_date("2026-12-20"))
        self.assertTrue(rep["all_fresh"])
        self.assertEqual(rep["archived_count"], orig_archived + 1)

        # Malformed winner rejected
        bad_probe = json.loads(json.dumps(archived_probe))
        bad_probe["winner"] = "nonexistent_arm"
        with self.assertRaises(cp.LedgerError):
            cp.validate_probe(bad_probe)


if __name__ == "__main__":
    unittest.main()
