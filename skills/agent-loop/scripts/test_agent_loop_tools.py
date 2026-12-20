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
        self.assertEqual(contract["name"], "bay04-final-v7-production-gate")
        self.assertGreaterEqual(len(contract["gates"]), 15)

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
                            "blocking_issues": ["Swallowed exception"],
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

            base_run = ser.grade_submission(suite, base_sub)
            cand_run = ser.grade_submission(suite, cand_sub)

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
            cand_tiny_run = ser.grade_submission(suite, cand_tiny_sub)
            cmp_hold = ser.compare_runs(cand_run, cand_tiny_run)
            self.assertEqual(cmp_hold["decision"], "HOLD")

            # 3. REJECT: candidate vs regressed candidate with 1 new critic blocker
            cand_reg_sub = json.loads(json.dumps(cand_sub))
            cand_reg_sub["variant"] = "candidate_regressed"
            cand_reg_sub["entries"][0]["critic_scorecard"]["blocking_issues"] = ["New race condition"]
            cand_reg_run = ser.grade_submission(suite, cand_reg_sub)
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
            base_run = ser.grade_submission(suite, base_sub)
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
            hidden_reg_run = ser.grade_submission(suite, hidden_reg_sub)
            cmp_hidden = ser.compare_runs(base_run, hidden_reg_run)
            self.assertEqual(cmp_hidden["decision"], "REJECT")

            # Cherry-picking guard: candidate omits task_research
            cherry_sub = json.loads(json.dumps(base_sub))
            cherry_sub["variant"] = "cherry_picked"
            cherry_sub["entries"] = [cherry_sub["entries"][0]]
            cherry_run = ser.grade_submission(suite, cherry_sub)
            cmp_cherry = ser.compare_runs(base_run, cherry_run)
            self.assertEqual(cmp_cherry["decision"], "REJECT")


# ---------------------------------------------------------------------------
# B3: capability_probe.py tests
# ---------------------------------------------------------------------------


class CapabilityProbeTests(unittest.TestCase):
    def test_live_ledger_valid_and_capabilities_md_in_sync(self) -> None:
        ledger = cp.load_ledger(REFS_DIR / "capabilities-ledger.json")
        self.assertGreaterEqual(len(ledger["probes"]), 5)

        proc = _run_cli(
            "capability_probe.py",
            "render-md",
            "--ledger",
            str(REFS_DIR / "capabilities-ledger.json"),
            "--out",
            str(REFS_DIR / "CAPABILITIES.md"),
            "--render-routing",
            str(REFS_DIR / "ROUTING.md"),
            "--check",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertTrue(out["in_sync"])
        routing_lines = (REFS_DIR / "ROUTING.md").read_text(encoding="utf-8").splitlines()
        self.assertLessEqual(len(routing_lines), 35)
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
