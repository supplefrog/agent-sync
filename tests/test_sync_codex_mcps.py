"""Unit tests for tools/sync_codex_mcps.py."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys
import tempfile
import tomllib
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from sync_codex_mcps import SyncError, apply_manifest, sync_file  # noqa: E402


SAMPLE_CONFIG = """model = "gpt-6.2-sol"

[desktop]
appearanceTheme = "system"
# Keep desktop comments untouched

[mcp_servers.parallel]
url = "https://search.parallel.ai/mcp"
bearer_token_env_var = "PARALLEL_API_KEY"

[mcp_servers.tavily]
url = "https://mcp.tavily.com/mcp"
bearer_token_env_var = "TAVILY_API_KEY"

[mcp_servers.node_repl]
command = 'C:\\node_repl.exe'

[mcp_servers.node_repl.env]
CODEX_HOME = 'C:\\Users\\E\\.codex'

[mcp_servers.codex-workspace]
command = "python.exe"
args = ["-B", "tools/codex_workspace_mcp.py"]

[mcp_servers.legacy_mcp]
command = "pwsh"
args = ["-NoLogo"]
enabled_tools = ["scrape"]

[mcp_servers.legacy_mcp.env]
EXTRA = "1"
"""

MANIFEST = {
    "shared": {
        "exa": {
            "url": "https://mcp.exa.ai/mcp?tools=web_search_exa,web_fetch_exa,get_code_context_exa"
        },
        "parallel": {
            "url": "https://mcp.parallel.ai/mcp?tools=web_search,web_fetch",
            "bearer_token_env_var": "PARALLEL_API_KEY",
        },
    },
    "remove_from_codex": ["tavily", "legacy_mcp"],
}


class SyncCodexMcpsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir()) / ("sync-codex-mcps-" + str(uuid.uuid4()))
        self.root.mkdir()

    def tearDown(self):
        shutil.rmtree(self.root)

    def test_sync_updates_adds_removes_and_preserves_unrelated_sections(self):
        updated, changes = apply_manifest(SAMPLE_CONFIG, MANIFEST)
        self.assertEqual(changes["added"], ["exa"])
        self.assertEqual(changes["updated"], ["parallel"])
        self.assertEqual(changes["removed"], ["tavily", "legacy_mcp"])

        parsed = tomllib.loads(updated)
        servers = parsed["mcp_servers"]
        self.assertNotIn("tavily", servers)
        self.assertNotIn("legacy_mcp", servers)
        self.assertEqual(
            servers["exa"],
            {"url": "https://mcp.exa.ai/mcp?tools=web_search_exa,web_fetch_exa,get_code_context_exa"},
        )
        self.assertEqual(
            servers["parallel"],
            {
                "url": "https://mcp.parallel.ai/mcp?tools=web_search,web_fetch",
                "bearer_token_env_var": "PARALLEL_API_KEY",
            },
        )
        self.assertEqual(servers["codex-workspace"]["command"], "python.exe")
        self.assertEqual(servers["node_repl"]["env"]["CODEX_HOME"], r"C:\Users\E\.codex")
        self.assertIn("# Keep desktop comments untouched", updated)
        self.assertIn("[mcp_servers.node_repl.env]\nCODEX_HOME = 'C:\\Users\\E\\.codex'\n", updated)

    def test_sync_is_idempotent_on_file_with_crlf(self):
        manifest_path = self.root / "mcps.json"
        config_path = self.root / "config.toml"
        manifest_path.write_text(json.dumps(MANIFEST), encoding="utf-8")
        config_path.write_bytes(SAMPLE_CONFIG.replace("\n", "\r\n").encode("utf-8"))

        first_changes = sync_file(manifest_path, config_path)
        self.assertEqual(first_changes["added"], ["exa"])
        first_bytes = config_path.read_bytes()
        self.assertIn(b"\r\n", first_bytes)

        second_changes = sync_file(manifest_path, config_path)
        self.assertEqual(second_changes["added"], [])
        self.assertEqual(second_changes["updated"], [])
        self.assertEqual(second_changes["removed"], [])
        self.assertEqual(set(second_changes["unchanged"]), {"exa", "parallel"})
        self.assertEqual(config_path.read_bytes(), first_bytes)

    def test_malformed_existing_toml_fails_without_modifying_file(self):
        manifest_path = self.root / "mcps.json"
        config_path = self.root / "config.toml"
        manifest_path.write_text(json.dumps(MANIFEST), encoding="utf-8")
        broken = '[mcp_servers.parallel\nurl = "unterminated'
        config_path.write_text(broken, encoding="utf-8")

        with self.assertRaisesRegex(SyncError, "Existing TOML is invalid"):
            sync_file(manifest_path, config_path)
        self.assertEqual(config_path.read_text(encoding="utf-8"), broken)


if __name__ == "__main__":
    unittest.main()
