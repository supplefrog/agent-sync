"""Codex-only cloud environment, ChatGPT project, and private file export MCP server.

Bridges the remaining cloud gaps not covered natively by codex_app tools:
durable cloud environment lifecycle, ChatGPT project creation, durable cloud
threads, and private cloud container file export.
"""
from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid


MAX_FILE = 256 * 1024 * 1024


class ToolError(Exception):
    """Sanitized error returned to the MCP client without sensitive details."""


def digest(value: bytes) -> str:
    """Return the lowercase SHA-256 hex digest of raw bytes."""
    return hashlib.sha256(value).hexdigest()


def schema(properties: dict, required: tuple[str, ...] = ()) -> dict:
    """Build a strict JSON Schema object definition."""
    return {
        "type": "object",
        "properties": properties,
        "required": list(required),
        "additionalProperties": False,
    }


STR = {"type": "string", "minLength": 1}
OP = {
    "type": "string",
    "format": "uuid",
    "description": (
        "Fresh UUID for this action. Retain it across retries; an uncertain "
        "submitted action is never automatically replayed."
    ),
}
CONFIGURATION = schema(
    {
        "name": STR,
        "repositories": {
            "type": "array",
            "items": schema(
                {
                    "repository_id": STR,
                    "ref": STR,
                    "depth": {"type": "integer", "minimum": 1, "maximum": 2147483647},
                },
                ("repository_id", "ref"),
            ),
        },
        "install_script": {"type": "string"},
        "cwd": STR,
        "start_skill": {"type": "string"},
        "network_policy": {
            "oneOf": [
                schema({"type": {"const": "disabled"}}, ("type",)),
                schema({"type": {"const": "unrestricted"}}, ("type",)),
                schema(
                    {
                        "type": {"const": "restricted"},
                        "presets": {"type": "array", "items": {"const": "package_managers"}},
                        "egress_rules": {"type": "array", "items": schema({"host": STR}, ("host",))},
                    },
                    ("type", "egress_rules"),
                ),
            ]
        },
        "share_settings": {"enum": ["private", "workspace"]},
    },
    ("name", "repositories", "network_policy", "share_settings"),
)

TOOLS = [
    {
        "name": "read_cloud_environment",
        "description": (
            "Read a verified cloud configuration ID, including publication status "
            "and safe draft revision metadata. Excludes scripts, secrets and runtime values."
        ),
        "inputSchema": schema({"configuration_id": STR}, ("configuration_id",)),
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "create_cloud_environment",
        "description": (
            "Create a real durable Codex cloud configuration, only when requested. "
            "Supply verified native repository IDs and refs. Onboarding is disabled for "
            "this write; creation alone does not establish a published ready environment. "
            "Complete setup/publication in the native UI, including any secrets, before "
            "launching work."
        ),
        "inputSchema": schema(
            {"operation_id": OP, "configuration": CONFIGURATION},
            ("operation_id", "configuration"),
        ),
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    {
        "name": "publish_cloud_environment",
        "description": (
            "Begin explicitly requested cloud configuration publication using the exact "
            "revision just read. Returns a backend operation ID; does not claim readiness "
            "or start a task. Read the operation and complete publication after SUCCEEDED. "
            "Retain the caller UUID across retries."
        ),
        "inputSchema": schema(
            {
                "operation_id": OP,
                "configuration_id": STR,
                "draft_id": STR,
                "expected_revision": {"type": "integer", "minimum": 0},
            },
            ("operation_id", "configuration_id", "expected_revision"),
        ),
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    {
        "name": "read_cloud_environment_operation",
        "description": (
            "Read a verified cloud publication operation's state and failure code "
            "without retrying it or returning private diagnostics."
        ),
        "inputSchema": schema({"backend_operation_id": STR}, ("backend_operation_id",)),
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "complete_cloud_environment_publication",
        "description": (
            "Finalize previously authorized cloud publication after its backend "
            "operation succeeds. Verifies the operation belongs to this configuration/draft "
            "before the write. Returns current status; readiness requires a ready version. "
            "Does not launch a task."
        ),
        "inputSchema": schema(
            {
                "operation_id": OP,
                "configuration_id": STR,
                "draft_id": STR,
                "backend_operation_id": STR,
            },
            ("operation_id", "configuration_id", "backend_operation_id"),
        ),
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    {
        "name": "create_chatgpt_project",
        "description": (
            "Create a requested ChatGPT project (not a local/remote Codex project; use "
            "native codex_app create_project for Codex projects). Does not assign threads "
            "or change their execution host."
        ),
        "inputSchema": schema(
            {
                "operation_id": OP,
                "name": {"type": "string", "minLength": 1, "maxLength": 50},
            },
            ("operation_id", "name"),
        ),
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    {
        "name": "create_cloud_thread",
        "description": (
            "Create a requested persistent Codex task on host durable from an existing "
            "saved cloud configuration. Optional prompt starts its first turn; omit it to "
            "create an idle task. Model/effort overrides require the user's selection. "
            "Does not attach the task to a ChatGPT project. Do not use to create "
            "subagents in a side conversation."
        ),
        "inputSchema": schema(
            {
                "operation_id": OP,
                "environment_config_id": STR,
                "cwd": STR,
                "prompt": STR,
                "title": STR,
                "model": STR,
                "reasoning_effort": {
                    "enum": ["low", "medium", "high", "xhigh", "max", "ultra"]
                },
            },
            ("operation_id", "environment_config_id", "cwd"),
        ),
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    {
        "name": "read_cloud_thread_environment",
        "description": (
            "Read one durable Codex task's stored environment IDs and working "
            "directories, without loading history or resuming the task. Use exact "
            "returned environment IDs for private file export. An empty selection is "
            "inconclusive; do not invent a container ID."
        ),
        "inputSchema": schema({"thread_id": STR}, ("thread_id",)),
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "export_cloud_file",
        "description": (
            "Privately copy an explicitly selected cloud recording, still, patch or "
            "other file to the configured local export root. Requires an exact cloud "
            "environment ID and absolute POSIX path. Returns only the local path, bytes "
            "and SHA256. No public hosting, cloud writes, or local overwrites. File "
            "size ceiling is 256 MiB."
        ),
        "inputSchema": schema(
            {
                "environment_id": STR,
                "path": STR,
                "relative_destination": STR,
                "expected_sha256": {"type": "string", "pattern": "^[0-9a-fA-F]{64}$"},
                "max_bytes": {"type": "integer", "minimum": 1, "maximum": MAX_FILE},
            },
            ("environment_id", "path", "relative_destination"),
        ),
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
]


def _exact_match(left: object, right: object) -> bool:
    """Compare values without conflating Python bools with ints."""
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    return left == right


def validate_schema(value: object, schema_def: dict, path: str = "$") -> None:
    """Validate arguments strictly against the supported JSON Schema subset."""
    if "const" in schema_def and not _exact_match(value, schema_def["const"]):
        raise ToolError(f"Invalid argument at {path}: expected constant {schema_def['const']!r}.")

    if "enum" in schema_def:
        if not any(_exact_match(value, option) for option in schema_def["enum"]):
            raise ToolError(f"Invalid argument at {path}: value is not one of the allowed options.")

    if "oneOf" in schema_def:
        matches = 0
        errors: list[str] = []
        for candidate in schema_def["oneOf"]:
            try:
                validate_schema(value, candidate, path)
                matches += 1
            except ToolError as exc:
                errors.append(str(exc))
        if matches == 0:
            raise ToolError(f"Invalid argument at {path}: did not match any allowed schema ({'; '.join(errors)}).")
        if matches > 1:
            raise ToolError(f"Invalid argument at {path}: matched multiple mutually exclusive schemas.")

    expected_type = schema_def.get("type")
    if expected_type == "object":
        if not isinstance(value, dict):
            raise ToolError(f"Invalid argument at {path}: expected object.")
        for req in schema_def.get("required", ()):
            if req not in value:
                raise ToolError(f"Invalid argument at {path}: missing required property '{req}'.")
        props = schema_def.get("properties", {})
        if schema_def.get("additionalProperties") is False:
            for key in value:
                if key not in props:
                    raise ToolError(f"Invalid argument at {path}: unexpected property '{key}'.")
        for key, item in value.items():
            if key in props:
                validate_schema(item, props[key], f"{path}.{key}")
    elif expected_type == "string":
        if not isinstance(value, str):
            raise ToolError(f"Invalid argument at {path}: expected string.")
        if "minLength" in schema_def and len(value) < schema_def["minLength"]:
            raise ToolError(f"Invalid argument at {path}: string shorter than minimum length {schema_def['minLength']}.")
        if "maxLength" in schema_def and len(value) > schema_def["maxLength"]:
            raise ToolError(f"Invalid argument at {path}: string longer than maximum length {schema_def['maxLength']}.")
        if "pattern" in schema_def:
            pattern = schema_def["pattern"]
            if pattern.startswith("^"):
                pattern = r"\A" + pattern[1:]
            if pattern.endswith("$") and not pattern.endswith(r"\$"):
                pattern = pattern[:-1] + r"\Z"
            if re.search(pattern, value) is None:
                raise ToolError(f"Invalid argument at {path}: string does not match required pattern.")
        if schema_def.get("format") == "uuid":
            try:
                parsed = uuid.UUID(value)
            except ValueError as exc:
                raise ToolError(f"Invalid argument at {path}: expected canonical UUID.") from exc
            if str(parsed) != value.lower():
                raise ToolError(f"Invalid argument at {path}: expected canonical UUID.")
    elif expected_type == "integer":
        if not isinstance(value, int) or isinstance(value, bool):
            raise ToolError(f"Invalid argument at {path}: expected integer.")
        if "minimum" in schema_def and value < schema_def["minimum"]:
            raise ToolError(f"Invalid argument at {path}: integer below minimum {schema_def['minimum']}.")
        if "maximum" in schema_def and value > schema_def["maximum"]:
            raise ToolError(f"Invalid argument at {path}: integer above maximum {schema_def['maximum']}.")
    elif expected_type == "array":
        if not isinstance(value, list):
            raise ToolError(f"Invalid argument at {path}: expected array.")
        items_schema = schema_def.get("items")
        if items_schema is not None:
            for idx, item in enumerate(value):
                validate_schema(item, items_schema, f"{path}[{idx}]")


def resolve_codex_exe(explicit: Path | None = None) -> Path:
    """Resolve the installed codex.exe binary across Codex updates."""
    if explicit is not None:
        if not explicit.is_file():
            raise ToolError(f"Configured Codex CLI executable does not exist: {explicit}")
        return explicit

    env_path = os.environ.get("CODEX_CLI_PATH", "").strip()
    if env_path:
        candidate = Path(env_path)
        if candidate.is_file():
            return candidate

    local_appdata = os.environ.get("LOCALAPPDATA", "").strip()
    if local_appdata:
        bin_root = Path(local_appdata) / "OpenAI" / "Codex" / "bin"
        if bin_root.is_dir():
            matches = [p for p in bin_root.glob("*/codex.exe") if p.is_file()]
            if matches:
                return max(matches, key=lambda p: p.stat().st_mtime)

    windows_apps = Path("C:/Program Files/WindowsApps")
    if windows_apps.is_dir():
        try:
            matches = [p for p in windows_apps.glob("OpenAI.Codex_*/app/resources/codex.exe") if p.is_file()]
            if matches:
                return max(matches, key=lambda p: p.stat().st_mtime)
        except OSError:
            pass

    which_path = shutil.which("codex")
    if which_path:
        candidate = Path(which_path)
        if candidate.is_file():
            return candidate

    raise ToolError("Codex CLI executable not found.")


class RPC:
    """Minimal JSON-RPC stdio client for local codex app-server."""

    def __init__(self, executable: Path):
        self.process = subprocess.Popen(
            [str(executable), "app-server", "--listen", "stdio://"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
        )
        self.responses: queue.Queue[dict | None] = queue.Queue()
        self.sequence = 0
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self) -> None:
        try:
            assert self.process.stdout is not None
            for line in self.process.stdout:
                self.responses.put(json.loads(line))
        except (ValueError, OSError):
            pass
        finally:
            self.responses.put(None)

    def notify(self, method: str, params: dict | None = None) -> None:
        value: dict = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            value["params"] = params
        assert self.process.stdin is not None
        self.process.stdin.write(json.dumps(value) + "\n")
        self.process.stdin.flush()

    def call(self, method: str, params: dict) -> dict:
        self.sequence += 1
        assert self.process.stdin is not None
        self.process.stdin.write(
            json.dumps({"jsonrpc": "2.0", "id": self.sequence, "method": method, "params": params}) + "\n"
        )
        self.process.stdin.flush()
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            try:
                reply = self.responses.get(timeout=max(0.01, deadline - time.monotonic()))
            except queue.Empty as exc:
                raise ToolError(f"{method} timed out; no automatic retry.") from exc
            if reply is None:
                raise ToolError(f"{method} connection closed; no automatic retry.")
            if reply.get("id") != self.sequence:
                continue  # Never answer notifications or server requests automatically.
            if "error" in reply:
                raise ToolError(f"{method} refused by native app-server; no automatic retry.")
            return reply["result"]
        raise ToolError(f"{method} timed out; no automatic retry.")

    def close(self) -> None:
        if self.process.stdin is not None:
            self.process.stdin.close()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            self.process.wait(timeout=5)
        self.reader.join(timeout=1)
        if self.process.stdout is not None:
            self.process.stdout.close()


@contextmanager
def connected(executable: Path):
    """Open and initialize a short-lived local codex app-server session."""
    client = RPC(executable)
    try:
        client.call(
            "initialize",
            {
                "clientInfo": {"name": "codex-workspace-mcp", "version": "0.2.0"},
                "capabilities": {"experimentalApi": True},
            },
        )
        client.notify("initialized")
        yield client
    finally:
        client.close()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Backend:
    """Authenticated HTTP and WebSocket transport to ChatGPT/Codex Cloud."""

    def __init__(self, native: RPC, token: str):
        self.native, self.token = native, token
        claims = json.loads(base64.urlsafe_b64decode(token.split(".")[1] + "==="))
        account = claims.get("https://api.openai.com/auth", {}).get("chatgpt_account_id")
        if not account:
            raise ToolError("A signed-in ChatGPT account is required.")
        self.account_hash = digest(account.encode())
        self.headers = {
            "Authorization": "Bearer " + token,
            "ChatGPT-Account-Id": account,
            "User-Agent": "codex_desktop",
            "originator": "codex_desktop",
            "X-OpenAI-Product-Sku": "codex",
            "Content-Type": "application/json",
        }

    def http(self, method: str, path: str, body: dict | None = None) -> dict:
        if not path.startswith(("/v1/environment-configs", "/v1/environment-operations/", "/projects")):
            raise ToolError("Unsupported backend path.")
        origin = (
            "https://codex-cloud-backend.chatgpt.com"
            if path.startswith("/v1/")
            else "https://chatgpt.com/backend-api"
        )
        request = urllib.request.Request(
            origin + path,
            data=None if body is None else json.dumps(body).encode(),
            headers=self.headers,
            method=method,
        )
        try:
            with urllib.request.build_opener(NoRedirect).open(request, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            # Never include headers, tokens, request bodies, or raw remote responses.
            raise ToolError(f"Backend returned HTTP {exc.code}; no automatic retry.") from None

    @contextmanager
    def cloud(self):
        import websocket

        ws = websocket.create_connection(
            "wss://codex-cloud-backend.chatgpt.com/",
            timeout=30,
            subprotocols=[
                "codex-app-server",
                "codex-client.desktop",
                "openai-bearer." + self.token,
            ],
            header={
                "X-OpenAI-Product-Sku": "codex",
                "ChatGPT-Account-Id": self.headers["ChatGPT-Account-Id"],
                "X-OpenAI-Allow-Environmentless-Fallback": "true",
            },
        )
        sequence = 0

        def call(method: str, params: dict) -> dict:
            nonlocal sequence
            sequence += 1
            ws.send(json.dumps({"id": sequence, "method": method, "params": params}))
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                ws.settimeout(max(0.1, deadline - time.monotonic()))
                response = json.loads(ws.recv())
                if response.get("id") != sequence:
                    continue  # Never answer approvals, server requests, or notifications.
                if "error" in response:
                    raise ToolError(
                        f"Cloud {method} returned error {response['error'].get('code')}; no automatic retry."
                    )
                return response["result"]
            raise ToolError(f"Cloud {method} timed out; inspect before retrying.")

        try:
            call(
                "initialize",
                {
                    "clientInfo": {"name": "codex-workspace-mcp", "version": "0.2.0"},
                    "capabilities": {"experimentalApi": True},
                },
            )
            ws.send(json.dumps({"method": "initialized"}))
            yield call
        finally:
            ws.close()


def summary(environment: dict) -> dict:
    keys = (
        "id",
        "name",
        "repositories",
        "share_settings",
        "version_id",
        "version_revision",
        "latest_ready_version_id",
        "status",
        "environment_id",
        "thread_id",
        "cwd",
    )
    return {k: environment[k] for k in keys if k in environment}


def config_path(args: dict) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_~-]+", args["configuration_id"]) or (
        "draft_id" in args and not re.fullmatch(r"[A-Za-z0-9_~-]+", args["draft_id"])
    ):
        raise ToolError("Use an exact native configuration/draft identifier.")
    return "/v1/environment-configs/" + urllib.parse.quote(args["configuration_id"], safe="")


def draft_path(args: dict) -> str:
    suffix = (
        "/drafts/" + urllib.parse.quote(args["draft_id"], safe="")
        if "draft_id" in args
        else "/draft"
    )
    return config_path(args) + suffix


def operation_summary(operation: dict) -> dict:
    result = {k: operation[k] for k in ("id", "kind", "environment_id", "state") if k in operation}
    if operation.get("failure"):
        result["failureCode"] = operation["failure"].get("code")
    return result


def absolute_cloud_path(value: str) -> str:
    path = PurePosixPath(value)
    if (
        not value.startswith("/")
        or value.startswith("//")
        or ".." in path.parts
        or "\x00" in value
        or "\\" in value
    ):
        raise ToolError("Cloud paths must be absolute POSIX paths without traversal.")
    return str(path)


def save_export(
    root: Path,
    relative: str,
    data: bytes,
    expected: str | None = None,
    max_bytes: int = MAX_FILE,
) -> dict:
    """Atomically write exported bytes under root without overwriting distinct files."""
    if len(data) > max_bytes:
        raise ToolError("File exceeds the selected byte limit.")
    sha = digest(data)
    if expected is not None and sha != expected.lower():
        raise ToolError("Source SHA256 mismatch; no file written.")
    root = root.resolve()
    destination = (root / relative).resolve()
    if Path(relative).is_absolute() or not destination.is_relative_to(root) or destination == root:
        raise ToolError("Destination must stay inside the configured export root.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if not destination.is_file() or digest(destination.read_bytes()) != sha:
            raise ToolError("Destination exists with different bytes; no overwrite.")
        return {"path": str(destination), "bytes": len(data), "sha256": sha, "reused": True}
    temporary = destination.parent / (".codex-export-" + str(uuid.uuid4()))
    try:
        with temporary.open("xb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.link(temporary, destination)  # Atomic exclusive publication; never replace another file.
    finally:
        temporary.unlink(missing_ok=True)
    return {"path": str(destination), "bytes": len(data), "sha256": sha, "reused": False}


class Service:
    """Idempotent execution layer for codex-workspace MCP tools."""

    def __init__(self, state_root: Path, export_root: Path):
        self.state_root, self.export_root = Path(state_root), Path(export_root)

    def creation(self, tool: str, args: dict, backend: Backend, perform) -> dict:
        operation = str(uuid.UUID(args["operation_id"]))
        fingerprint = digest(
            json.dumps(
                {"tool": tool, "args": args, "account": backend.account_hash},
                sort_keys=True,
            ).encode()
        )
        self.state_root.mkdir(parents=True, exist_ok=True)
        record = self.state_root / (operation + ".json")
        # Exclusive reservation also prevents simultaneous creators/processes.
        try:
            with record.open("x", encoding="utf8") as output:
                json.dump({"fingerprint": fingerprint, "status": "submitted"}, output)
                output.flush()
                os.fsync(output.fileno())
        except FileExistsError:
            prior = json.loads(record.read_text(encoding="utf8"))
            if prior["fingerprint"] != fingerprint:
                raise ToolError("Operation ID belongs to a different request or account.")
            if prior["status"] != "complete":
                raise ToolError(
                    "This operation may already have executed. Reconcile remote state; do not replay it."
                )
            return prior["result"]
        result = perform()
        temporary = record.with_suffix(".complete")
        with temporary.open("x", encoding="utf8") as output:
            json.dump(
                {
                    "fingerprint": fingerprint,
                    "account": backend.account_hash,
                    "status": "complete",
                    "result": result,
                },
                output,
            )
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, record)
        return result

    def execute(self, name: str, args: dict, backend: Backend) -> dict:
        if name == "read_cloud_environment":
            result = backend.http("GET", config_path(args))
            if result["id"] != args["configuration_id"]:
                raise ToolError("Configuration identity did not match the request.")
            value = summary(result)
            if result.get("draft"):
                value["draft"] = {
                    k: result["draft"][k]
                    for k in ("id", "revision", "base_version_id")
                    if k in result["draft"]
                }
            return value

        if name == "read_cloud_environment_operation":
            result = backend.http(
                "GET",
                "/v1/environment-operations/" + urllib.parse.quote(args["backend_operation_id"], safe=""),
            )
            if result["id"] != args["backend_operation_id"]:
                raise ToolError("Operation identity did not match the request.")
            return operation_summary(result)

        if name == "publish_cloud_environment":
            def begin():
                result = backend.http(
                    "POST",
                    draft_path(args) + "/approve/begin",
                    {
                        "expected_revision": args["expected_revision"],
                        "idempotency_key": args["operation_id"],
                    },
                )
                if not result.get("id") or result.get("kind") != "APPROVE_ENVIRONMENT_CONFIG_DRAFT":
                    raise ToolError("Publication submission was not confirmed; reconcile before retrying.")
                return {
                    **operation_summary(result),
                    "configurationId": args["configuration_id"],
                    "draftId": args.get("draft_id"),
                }

            return self.creation(name, args, backend, begin)

        if name == "complete_cloud_environment_publication":
            matches = []
            if self.state_root.is_dir():
                for record in self.state_root.glob("*.json"):
                    prior = json.loads(record.read_text(encoding="utf8"))
                    value = prior.get("result", {})
                    if (
                        prior.get("status") == "complete"
                        and value.get("id") == args["backend_operation_id"]
                        and value.get("configurationId") == args["configuration_id"]
                        and value.get("draftId") == args.get("draft_id")
                        and prior.get("account") == backend.account_hash
                    ):
                        matches.append(value)
            if len(matches) != 1:
                raise ToolError("An exact publication receipt for this account/configuration/draft is required.")
            op_result = self.execute(
                "read_cloud_environment_operation",
                {"backend_operation_id": args["backend_operation_id"]},
                backend,
            )
            if (
                op_result.get("kind") != "APPROVE_ENVIRONMENT_CONFIG_DRAFT"
                or op_result.get("state") != "SUCCEEDED"
                or op_result.get("environment_id") != matches[0].get("environment_id")
            ):
                raise ToolError("Publication operation has not succeeded for the selected environment.")

            def complete():
                result = backend.http(
                    "POST",
                    draft_path(args) + "/approve/complete",
                    {"operation_id": args["backend_operation_id"]},
                )
                if result.get("id") != args["configuration_id"]:
                    raise ToolError("Publication completion was not confirmed; reconcile before retrying.")
                return summary(result)

            return self.creation(name, args, backend, complete)

        if name == "read_cloud_thread_environment":
            with backend.cloud() as call:
                thread = call("thread/read", {"threadId": args["thread_id"], "includeTurns": False})["thread"]
            if thread["id"] != args["thread_id"]:
                raise ToolError("Cloud thread identity did not match the request.")
            return {
                "threadId": thread["id"],
                "hostId": "durable",
                "environments": [
                    {k: e[k] for k in ("environmentId", "cwd", "environmentConfigId") if k in e}
                    for e in (thread.get("environments") or [])
                ],
            }

        if name == "create_cloud_environment":
            config = args["configuration"]
            if "cwd" in config:
                absolute_cloud_path(config["cwd"])

            def create():
                result = backend.http("POST", "/v1/environment-configs", {**config, "start_onboarding": False})
                if not result.get("id"):
                    raise ToolError("Environment creation was not confirmed; reconcile before retrying.")
                return summary(result)

            return self.creation(name, args, backend, create)

        if name == "create_chatgpt_project":
            stripped = args["name"].strip()
            if not 1 <= len(stripped) <= 50:
                raise ToolError("ChatGPT project names must contain 1 to 50 non-whitespace characters.")

            def create():
                response = backend.http(
                    "POST",
                    "/projects",
                    {
                        "name": stripped,
                        "creation_request_id": args["operation_id"],
                        "instructions": "",
                        "emoji": None,
                        "theme": None,
                        "memory_scope": "unset",
                    },
                )
                project_id = response.get("resource", {}).get("gizmo", {}).get("id")
                if not project_id or response.get("error") is not None:
                    raise ToolError("Project creation was not confirmed; reconcile before retrying.")
                return {"projectId": project_id, "url": f"https://chatgpt.com/g/{project_id}/project"}

            return self.creation(name, args, backend, create)

        if name == "create_cloud_thread":
            cwd = absolute_cloud_path(args["cwd"])

            def create():
                with backend.cloud() as call:
                    params: dict = {
                        "ephemeral": False,
                        "threadSource": "user",
                        "deferredEnvironment": True,
                        "environments": [
                            {
                                "environmentConfigId": args["environment_config_id"],
                                "cwd": cwd,
                            }
                        ],
                    }
                    if "model" in args:
                        params["model"] = args["model"]
                    if "reasoning_effort" in args:
                        params["config"] = {"model_reasoning_effort": args["reasoning_effort"]}
                    response = call("thread/start", params)
                    thread_id = response["thread"]["id"]
                    result = {"threadId": thread_id, "hostId": "durable", "firstTurnStarted": False}
                    # Persist durable thread identity before optional follow-up mutations.
                    self.state_root.joinpath(str(uuid.UUID(args["operation_id"])) + ".thread.json").write_text(
                        json.dumps(result),
                        encoding="utf8",
                    )
                    try:
                        if "title" in args:
                            call("thread/name/set", {"threadId": thread_id, "name": args["title"]})
                        if "prompt" in args:
                            turn = call(
                                "turn/start",
                                {
                                    "threadId": thread_id,
                                    "input": [{"type": "text", "text": args["prompt"]}],
                                },
                            )
                            result.update(firstTurnStarted=True, turnId=turn.get("turn", {}).get("id"))
                    except Exception:
                        result["followupUnconfirmed"] = True
                    return result

            return self.creation(name, args, backend, create)

        if name == "export_cloud_file":
            path = absolute_cloud_path(args["path"])
            with backend.cloud() as call:
                response = call("fs/readFile", {"environmentId": args["environment_id"], "path": path})
            encoded = response["dataBase64"]
            limit = args.get("max_bytes", MAX_FILE)
            if len(encoded) > ((limit + 2) // 3) * 4:
                raise ToolError("File exceeds the selected byte limit.")
            data = base64.b64decode(encoded, validate=True)
            return save_export(
                self.export_root,
                args["relative_destination"],
                data,
                args.get("expected_sha256"),
                limit,
            )

        raise ToolError("Unknown tool.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex-exe", type=Path, default=None)
    parser.add_argument("--deps", type=Path, default=None)
    parser.add_argument("--state-root", type=Path, required=True)
    parser.add_argument("--export-root", type=Path, required=True)
    options = parser.parse_args()
    if options.deps is not None:
        sys.path.insert(0, str(options.deps))

    service = Service(options.state_root, options.export_root)
    by_name = {tool["name"]: tool for tool in TOOLS}

    for line in sys.stdin:
        try:
            request = json.loads(line)
            if not isinstance(request, dict):
                raise ValueError()
        except ValueError:
            print(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": "Invalid JSON-RPC request."},
                    }
                ),
                flush=True,
            )
            continue
        if "id" not in request:
            continue
        response: dict = {"jsonrpc": "2.0", "id": request["id"]}
        try:
            method = request.get("method")
            if method == "initialize":
                req_params = request.get("params")
                proto_version = (
                    req_params.get("protocolVersion", "2025-06-18")
                    if isinstance(req_params, dict)
                    else "2025-06-18"
                )
                response["result"] = {
                    "protocolVersion": proto_version,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "codex-workspace", "version": "0.2.0"},
                }
            elif method == "ping":
                response["result"] = {}
            elif method == "tools/list":
                response["result"] = {"tools": TOOLS}
            elif method == "tools/call":
                params = request.get("params")
                if not isinstance(params, dict) or not isinstance(params.get("name"), str):
                    raise ToolError("Invalid tools/call parameters.")
                tool = by_name.get(params["name"])
                if tool is None:
                    raise ToolError("Unknown tool.")
                raw_args = params.get("arguments")
                args = {} if raw_args is None else raw_args
                validate_schema(args, tool["inputSchema"])
                codex_exe = resolve_codex_exe(options.codex_exe)
                with connected(codex_exe) as native:
                    auth = native.call("getAuthStatus", {"includeToken": True, "refreshToken": False})
                    if auth.get("authMethod") != "chatgpt" or not auth.get("authToken"):
                        raise ToolError("Sign in to ChatGPT in Codex first.")
                    result = service.execute(params["name"], args, Backend(native, auth["authToken"]))
                response["result"] = {
                    "content": [{"type": "text", "text": json.dumps(result)}],
                    "structuredContent": result,
                }
            else:
                response["error"] = {"code": -32601, "message": "Unsupported MCP method."}
        except Exception as exc:
            message = (
                str(exc)
                if isinstance(exc, ToolError)
                else "Request failed (" + type(exc).__name__ + "); no automatic retry."
            )
            response["result"] = {"isError": True, "content": [{"type": "text", "text": message}]}
        print(json.dumps(response), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
