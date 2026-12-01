"""Unit tests for the trimmed Codex-only codex-workspace MCP adapter."""
from __future__ import annotations

import base64
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from codex_workspace_mcp import (  # noqa: E402
    TOOLS,
    Service,
    ToolError,
    absolute_cloud_path,
    resolve_codex_exe,
    save_export,
    validate_schema,
)


class FakeBackend:
    """In-memory backend double recording HTTP and WebSocket calls."""

    account_hash = "one-account"

    def __init__(self, *, fail_turn_start: bool = True):
        self.requests: list[tuple[str, object, object]] = []
        self.native = Mock()
        self.file = b"abc"
        self.fail_after_submission = False
        self.fail_turn_start = fail_turn_start
        self.publication_state = "RUNNING"

    def http(self, method: str, path: str, body: dict | None = None) -> dict:
        self.requests.append((method, path, body))
        if self.fail_after_submission:
            raise TimeoutError("response lost after the server accepted the action")
        if path.endswith("/approve/begin"):
            return {
                "id": "publication",
                "kind": "APPROVE_ENVIRONMENT_CONFIG_DRAFT",
                "environment_id": "environment",
                "state": "RUNNING",
            }
        if path.endswith("/approve/complete"):
            return {
                "id": "test-config",
                "status": "ready",
                "latest_ready_version_id": "ready-version",
            }
        if path.startswith("/v1/environment-operations/"):
            return {
                "id": "publication",
                "kind": "APPROVE_ENVIRONMENT_CONFIG_DRAFT",
                "environment_id": "environment",
                "state": self.publication_state,
                "failure": {"code": "example", "message": "private-diagnostic"},
            }
        if path == "/v1/environment-configs/test-config":
            return {
                "id": "test-config",
                "status": "pending",
                "secrets": "private",
                "draft": {"id": "draft", "revision": 2, "secrets": "private"},
            }
        if path == "/v1/environment-configs":
            return {"id": "test-config", "name": body["name"], "status": "pending"}
        return {"resource": {"gizmo": {"id": "g-p-verification"}}, "error": None}

    @contextmanager
    def cloud(self):
        def call(method: str, params: dict) -> dict:
            self.requests.append((method, params, None))
            if method == "fs/readFile":
                return {"dataBase64": base64.b64encode(self.file).decode()}
            if method == "thread/start":
                return {"thread": {"id": "test-thread"}}
            if method == "thread/read":
                return {
                    "thread": {
                        "id": params["threadId"],
                        "environments": [
                            {
                                "environmentId": "env-1",
                                "cwd": "/workspace/repo",
                                "environmentConfigId": "cfg-1",
                                "secret": "omit-me",
                            }
                        ],
                    }
                }
            if method == "turn/start" and self.fail_turn_start:
                raise TimeoutError("lost turn response")
            if method == "turn/start":
                return {"turn": {"id": "turn-1"}}
            return {}

        yield call


class WorkspaceToolsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir()) / ("codex-workspace-test-" + str(uuid.uuid4()))
        self.root.mkdir()
        self.service = Service(self.root / "state", self.root / "exports")
        self.backend = FakeBackend()

    def tearDown(self):
        shutil.rmtree(self.root)

    def test_trimmed_nine_tool_catalog(self):
        tools = {tool["name"]: tool for tool in TOOLS}
        expected = {
            "read_cloud_environment",
            "create_cloud_environment",
            "publish_cloud_environment",
            "read_cloud_environment_operation",
            "complete_cloud_environment_publication",
            "create_chatgpt_project",
            "create_cloud_thread",
            "read_cloud_thread_environment",
            "export_cloud_file",
        }
        self.assertEqual(set(tools), expected)
        self.assertNotIn("list_cloud_environments", tools)
        self.assertNotIn("create_project", tools)

    def test_validate_schema_accepts_valid_inputs_for_all_tools(self):
        op = str(uuid.uuid4())
        valid_cases = {
            "read_cloud_environment": {"configuration_id": "cfg_1"},
            "create_cloud_environment": {
                "operation_id": op,
                "configuration": {
                    "name": "Env",
                    "repositories": [{"repository_id": "repo-1", "ref": "main", "depth": 1}],
                    "network_policy": {
                        "type": "restricted",
                        "presets": ["package_managers"],
                        "egress_rules": [{"host": "pypi.org"}],
                    },
                    "share_settings": "private",
                },
            },
            "publish_cloud_environment": {
                "operation_id": op,
                "configuration_id": "cfg_1",
                "draft_id": "draft_1",
                "expected_revision": 0,
            },
            "read_cloud_environment_operation": {"backend_operation_id": "op_1"},
            "complete_cloud_environment_publication": {
                "operation_id": op,
                "configuration_id": "cfg_1",
                "backend_operation_id": "op_1",
            },
            "create_chatgpt_project": {"operation_id": op, "name": "Research Hub"},
            "create_cloud_thread": {
                "operation_id": op,
                "environment_config_id": "cfg_1",
                "cwd": "/workspace/repo",
                "reasoning_effort": "high",
            },
            "read_cloud_thread_environment": {"thread_id": "thread_1"},
            "export_cloud_file": {
                "environment_id": "env_1",
                "path": "/workspace/out.png",
                "relative_destination": "out.png",
                "expected_sha256": "a" * 64,
                "max_bytes": 1024,
            },
        }
        by_name = {tool["name"]: tool["inputSchema"] for tool in TOOLS}
        for name, args in valid_cases.items():
            validate_schema(args, by_name[name])

    def test_validate_schema_rejects_invalid_inputs(self):
        by_name = {tool["name"]: tool["inputSchema"] for tool in TOOLS}
        op = str(uuid.uuid4())

        # Extra property rejected
        with self.assertRaises(ToolError):
            validate_schema(
                {"configuration_id": "cfg_1", "extra": 1},
                by_name["read_cloud_environment"],
            )
        # Missing required property rejected
        with self.assertRaises(ToolError):
            validate_schema({"operation_id": op}, by_name["create_chatgpt_project"])
        # Bool must not pass integer check
        with self.assertRaises(ToolError):
            validate_schema(
                {"operation_id": op, "configuration_id": "cfg_1", "expected_revision": True},
                by_name["publish_cloud_environment"],
            )
        # Non-canonical or malformed UUID rejected
        for bad_uuid in ["not-a-uuid", uuid.uuid4().hex, "{" + op + "}"]:
            with self.assertRaises(ToolError):
                validate_schema(
                    {"operation_id": bad_uuid, "name": "Test"},
                    by_name["create_chatgpt_project"],
                )
        # Name > 50 chars rejected
        with self.assertRaises(ToolError):
            validate_schema(
                {"operation_id": op, "name": "x" * 51},
                by_name["create_chatgpt_project"],
            )
        # Invalid oneOf network_policy rejected
        with self.assertRaises(ToolError):
            validate_schema(
                {
                    "operation_id": op,
                    "configuration": {
                        "name": "Env",
                        "repositories": [],
                        "network_policy": {"type": "disabled", "egress_rules": []},
                        "share_settings": "private",
                    },
                },
                by_name["create_cloud_environment"],
            )
        # Bad expected_sha256 regex (including trailing newline) rejected
        for bad_sha in ["0" * 63, "z" * 64, ("a" * 64) + "\n"]:
            with self.assertRaises(ToolError):
                validate_schema(
                    {
                        "environment_id": "env_1",
                        "path": "/workspace/a.bin",
                        "relative_destination": "a.bin",
                        "expected_sha256": bad_sha,
                    },
                    by_name["export_cloud_file"],
                )

    def test_create_chatgpt_project_payload_and_whitespace_rejection(self):
        with self.assertRaisesRegex(ToolError, "non-whitespace"):
            self.service.execute(
                "create_chatgpt_project",
                {"operation_id": str(uuid.uuid4()), "name": "   \t  "},
                self.backend,
            )
        self.assertEqual(self.backend.requests, [])
        self.assertFalse((self.root / "state").exists())

        op = str(uuid.uuid4())
        result = self.service.execute(
            "create_chatgpt_project",
            {"operation_id": op, "name": "  Verification  "},
            self.backend,
        )
        self.assertEqual(
            self.backend.requests,
            [
                (
                    "POST",
                    "/projects",
                    {
                        "name": "Verification",
                        "creation_request_id": op,
                        "instructions": "",
                        "emoji": None,
                        "theme": None,
                        "memory_scope": "unset",
                    },
                )
            ],
        )
        self.assertEqual(
            result,
            {"projectId": "g-p-verification", "url": "https://chatgpt.com/g/g-p-verification/project"},
        )

    def test_duplicate_chatgpt_project_and_idempotency_guards(self):
        args = {"operation_id": str(uuid.uuid4()), "name": "Verification"}
        first = self.service.execute("create_chatgpt_project", args, self.backend)
        restarted = Service(self.root / "state", self.root / "exports")
        second = restarted.execute("create_chatgpt_project", args, self.backend)
        self.assertEqual(first, second)
        self.assertEqual(len(self.backend.requests), 1)

        with self.assertRaisesRegex(ToolError, "different request or account"):
            self.service.execute(
                "create_chatgpt_project",
                {"operation_id": args["operation_id"], "name": "Different"},
                self.backend,
            )

        self.backend.account_hash = "other-account"
        with self.assertRaisesRegex(ToolError, "different request or account"):
            self.service.execute("create_chatgpt_project", args, self.backend)

    def test_failed_submission_after_reservation_blocks_replay(self):
        args = {"operation_id": str(uuid.uuid4()), "name": "Verification"}
        self.backend.fail_after_submission = True
        with self.assertRaises(TimeoutError):
            self.service.execute("create_chatgpt_project", args, self.backend)
        self.backend.fail_after_submission = False
        restarted = Service(self.root / "state", self.root / "exports")
        with self.assertRaisesRegex(ToolError, "may already have executed"):
            restarted.execute("create_chatgpt_project", args, self.backend)
        self.assertEqual(len(self.backend.requests), 1)

    def test_environment_readback_creation_and_publication_sequence(self):
        readback = self.service.execute(
            "read_cloud_environment",
            {"configuration_id": "test-config"},
            self.backend,
        )
        self.assertEqual(
            readback,
            {"id": "test-config", "status": "pending", "draft": {"id": "draft", "revision": 2}},
        )
        with self.assertRaises(ToolError):
            self.service.execute(
                "read_cloud_environment",
                {"configuration_id": "../another-route"},
                self.backend,
            )

        self.backend.requests.clear()
        configuration = {
            "name": "Requested",
            "repositories": [],
            "network_policy": {"type": "disabled"},
            "share_settings": "private",
        }
        created = self.service.execute(
            "create_cloud_environment",
            {"operation_id": str(uuid.uuid4()), "configuration": configuration},
            self.backend,
        )
        self.assertEqual(
            self.backend.requests,
            [("POST", "/v1/environment-configs", dict(configuration, start_onboarding=False))],
        )
        self.assertEqual(created["status"], "pending")

        # Complete without begin receipt fails before any HTTP request
        self.backend.requests.clear()
        complete = {
            "operation_id": str(uuid.uuid4()),
            "configuration_id": "test-config",
            "backend_operation_id": "publication",
        }
        with self.assertRaisesRegex(ToolError, "exact publication receipt"):
            self.service.execute("complete_cloud_environment_publication", complete, self.backend)
        self.assertEqual(self.backend.requests, [])

        begin = {
            "operation_id": str(uuid.uuid4()),
            "configuration_id": "test-config",
            "expected_revision": 2,
        }
        begun = self.service.execute("publish_cloud_environment", begin, self.backend)
        self.assertEqual(begun["state"], "RUNNING")

        with self.assertRaisesRegex(ToolError, "has not succeeded"):
            self.service.execute("complete_cloud_environment_publication", complete, self.backend)
        self.assertFalse(any(r[1].endswith("/approve/complete") for r in self.backend.requests))

        self.backend.publication_state = "SUCCEEDED"
        op_read = self.service.execute(
            "read_cloud_environment_operation",
            {"backend_operation_id": "publication"},
            self.backend,
        )
        self.assertEqual(op_read["state"], "SUCCEEDED")
        self.assertEqual(op_read["failureCode"], "example")

        completed = self.service.execute("complete_cloud_environment_publication", complete, self.backend)
        self.assertEqual(completed["latest_ready_version_id"], "ready-version")

        self.backend.account_hash = "another-account"
        with self.assertRaisesRegex(ToolError, "exact publication receipt"):
            self.service.execute("complete_cloud_environment_publication", complete, self.backend)

    def test_create_cloud_thread_and_read_thread_environment(self):
        op1 = str(uuid.uuid4())
        args = {
            "operation_id": op1,
            "environment_config_id": "verified-saved-config",
            "cwd": "/workspace/repo",
            "prompt": "Requested task",
        }
        result = self.service.execute("create_cloud_thread", args, self.backend)
        self.assertEqual(
            self.backend.requests[0],
            (
                "thread/start",
                {
                    "ephemeral": False,
                    "threadSource": "user",
                    "deferredEnvironment": True,
                    "environments": [
                        {"environmentConfigId": "verified-saved-config", "cwd": "/workspace/repo"}
                    ],
                },
                None,
            ),
        )
        self.assertEqual(result["threadId"], "test-thread")
        self.assertTrue(result["followupUnconfirmed"])
        self.assertFalse(result["firstTurnStarted"])
        thread_receipt = self.root / "state" / (op1 + ".thread.json")
        self.assertTrue(thread_receipt.is_file())
        self.assertEqual(json.loads(thread_receipt.read_text(encoding="utf8"))["threadId"], "test-thread")

        before = len(self.backend.requests)
        self.service.execute("create_cloud_thread", args, self.backend)
        self.assertEqual(len(self.backend.requests), before)

        happy_backend = FakeBackend(fail_turn_start=False)
        op2 = str(uuid.uuid4())
        happy = self.service.execute(
            "create_cloud_thread",
            {
                "operation_id": op2,
                "environment_config_id": "verified-saved-config",
                "cwd": "/workspace/repo",
                "title": "My Task",
                "prompt": "Go",
            },
            happy_backend,
        )
        self.assertTrue(happy["firstTurnStarted"])
        self.assertEqual(happy["turnId"], "turn-1")
        self.assertNotIn("followupUnconfirmed", happy)

        env_info = self.service.execute(
            "read_cloud_thread_environment",
            {"thread_id": "test-thread"},
            happy_backend,
        )
        self.assertEqual(
            env_info,
            {
                "threadId": "test-thread",
                "hostId": "durable",
                "environments": [
                    {
                        "environmentId": "env-1",
                        "cwd": "/workspace/repo",
                        "environmentConfigId": "cfg-1",
                    }
                ],
            },
        )

    def test_export_cloud_file_and_save_export_boundaries(self):
        result = self.service.execute(
            "export_cloud_file",
            {
                "environment_id": "exact-environment",
                "path": "/workspace/still.png",
                "relative_destination": "lane/still.png",
            },
            self.backend,
        )
        self.assertEqual(Path(result["path"]).read_bytes(), b"abc")
        self.assertEqual(
            result["sha256"],
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
        )
        self.assertEqual(result["bytes"], 3)
        self.assertNotIn("dataBase64", result)
        self.assertEqual(
            self.backend.requests,
            [("fs/readFile", {"environmentId": "exact-environment", "path": "/workspace/still.png"}, None)],
        )

        for kwargs in [{"expected": "0" * 64}, {"max_bytes": 2}]:
            with self.assertRaises(ToolError):
                save_export(self.root / "exports", "blocked.png", b"abc", **kwargs)
        self.assertFalse((self.root / "exports" / "blocked.png").exists())

        with self.assertRaises(ToolError):
            save_export(self.root / "exports", "../escape.png", b"abc")

        first = save_export(self.root / "exports", "existing.png", b"abc")
        with self.assertRaises(ToolError):
            save_export(self.root / "exports", "existing.png", b"changed")
        self.assertEqual(Path(first["path"]).read_bytes(), b"abc")
        self.assertTrue(save_export(self.root / "exports", "existing.png", b"abc")["reused"])

        self.assertEqual(absolute_cloud_path("/workspace/a.mp4"), "/workspace/a.mp4")
        for bad_path in ["relative.mp4", "/workspace/../secret", "//host/file", "/workspace/\\x", "/x\x00"]:
            with self.assertRaises(ToolError):
                absolute_cloud_path(bad_path)

    def test_resolve_codex_exe(self):
        explicit_exe = self.root / "explicit-codex.exe"
        explicit_exe.write_bytes(b"mz")
        self.assertEqual(resolve_codex_exe(explicit_exe), explicit_exe)

        with self.assertRaisesRegex(ToolError, "does not exist"):
            resolve_codex_exe(self.root / "missing-codex.exe")

        env_exe = self.root / "env-codex.exe"
        env_exe.write_bytes(b"mz")
        with patch.dict(os.environ, {"CODEX_CLI_PATH": str(env_exe)}, clear=False):
            self.assertEqual(resolve_codex_exe(), env_exe)

        local_root = self.root / "localappdata"
        older = local_root / "OpenAI" / "Codex" / "bin" / "oldhash" / "codex.exe"
        newer = local_root / "OpenAI" / "Codex" / "bin" / "newhash" / "codex.exe"
        older.parent.mkdir(parents=True)
        newer.parent.mkdir(parents=True)
        older.write_bytes(b"old")
        newer.write_bytes(b"new")
        os.utime(older, (1000, 1000))
        os.utime(newer, (2000, 2000))

        with patch.dict(os.environ, {"CODEX_CLI_PATH": "", "LOCALAPPDATA": str(local_root)}, clear=False):
            self.assertEqual(resolve_codex_exe(), newer)


if __name__ == "__main__":
    unittest.main()
