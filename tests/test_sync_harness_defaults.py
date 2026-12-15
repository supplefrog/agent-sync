"""Unit tests for tools/sync_harness_defaults.py."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import tomllib
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import sync_harness_defaults as shd


class SyncHarnessDefaultsTests(unittest.TestCase):
    def test_sync_json_file_deep_merges_and_preserves_unrelated_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "settings.json"
            p.write_text(
                json.dumps({"theme": "auto", "env": {"KEEP_ME": "1"}}, indent=2) + "\n",
                encoding="utf-8",
            )
            overlay = {
                "syncClaudeAiPlugins": False,
                "env": {"ENABLE_CLAUDEAI_MCP_SERVERS": "false"},
            }
            self.assertEqual(shd.sync_json_file(p, overlay), "updated")
            self.assertEqual(shd.sync_json_file(p, overlay), "unchanged")
            data = json.loads(p.read_text(encoding="utf-8"))
            self.assertEqual(data["theme"], "auto")
            self.assertEqual(data["syncClaudeAiPlugins"], False)
            self.assertEqual(data["env"]["KEEP_ME"], "1")
            self.assertEqual(data["env"]["ENABLE_CLAUDEAI_MCP_SERVERS"], "false")

    def test_sync_pi_mcps_uses_codemode_and_preserves_pi_only_servers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "mcps.json"
            pi_mcp = Path(tmp) / "mcp.json"
            manifest.write_text(
                json.dumps(
                    {
                        "shared": {
                            "parallel": {
                                "url": "https://mcp.parallel.ai/mcp",
                                "bearer_token_env_var": "PARALLEL_API_KEY",
                            },
                            "learnharness": {
                                "enabled": False,
                                "command": "node",
                                "args": ["server.mjs"],
                            },
                        }
                    }
                ),
                encoding="utf-8",
            )
            pi_mcp.write_text(
                json.dumps(
                    {
                        "$schema": "https://pi.dev/schemas/mcp.schema.json",
                        "mcpServers": {
                            "parallel": {"description": "Keep desc"},
                            "custom-local": {"url": "http://localhost:9999", "exposure": "codemode"},
                        },
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(shd.sync_pi_mcps(manifest, pi_mcp), "updated")
            self.assertEqual(shd.sync_pi_mcps(manifest, pi_mcp), "unchanged")
            out = json.loads(pi_mcp.read_text(encoding="utf-8"))
            par = out["mcpServers"]["parallel"]
            self.assertEqual(par["exposure"], "codemode")
            self.assertEqual(par["headers"], {"Authorization": "Bearer ${PARALLEL_API_KEY}"})
            self.assertEqual(par["description"], "Keep desc")
            self.assertEqual(out["mcpServers"]["learnharness"]["enabled"], False)
            self.assertEqual(out["mcpServers"]["learnharness"]["exposure"], "codemode")
            self.assertIn("custom-local", out["mcpServers"])

    def test_sync_codex_defaults_preserves_unrelated_sections_and_crlf(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.toml"
            cfg.write_bytes(
                (
                    'model = "gpt-5.5"\r\n'
                    'model_reasoning_effort = "medium"\r\n'
                    'personality = "pragmatic"\r\n'
                    "\r\n"
                    "[features]\r\n"
                    "prevent_idle_sleep = true\r\n"
                    "memories = true\r\n"
                    "\r\n"
                    '[projects."C:\\\\repo"]\r\n'
                    'trust_level = "trusted"\r\n'
                ).encode("utf-8")
            )
            defaults = {
                "model": "gpt-6.2-astra",
                "model_reasoning_effort": "high",
                "features": {"memories": False},
                "skills_bundled_enabled": False,
                "plugins_default_enabled": False,
                "plugins": {
                    "visualize@openai-bundled": True,
                    "github@openai-curated": False,
                },
            }
            self.assertEqual(shd.sync_codex_defaults(defaults, cfg), "updated")
            self.assertEqual(shd.sync_codex_defaults(defaults, cfg), "unchanged")
            parsed = tomllib.loads(cfg.read_text(encoding="utf-8"))
            self.assertEqual(parsed["model"], "gpt-6.2-astra")
            self.assertEqual(parsed["personality"], "pragmatic")
            self.assertEqual(parsed["features"]["prevent_idle_sleep"], True)
            self.assertEqual(parsed["features"]["memories"], False)
            self.assertEqual(parsed["skills"]["bundled"]["enabled"], False)
            self.assertEqual(parsed["plugins"]["_default"]["enabled"], False)
            self.assertEqual(parsed["plugins"]["visualize@openai-bundled"]["enabled"], True)
            self.assertEqual(parsed["plugins"]["github@openai-curated"]["enabled"], False)
            self.assertEqual(parsed["projects"]["C:\\repo"]["trust_level"], "trusted")
            self.assertIn(b"\r\n", cfg.read_bytes())

    def test_t3_export_strips_secrets_and_restore_preserves_mcp_servers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t3_dir = Path(tmp) / "t3"
            t3_dir.mkdir()
            (t3_dir / "settings.json").write_text(
                json.dumps(
                    {
                        "defaultModelSelection": {"instanceId": "antigravity", "model": "gemini-4-neon"},
                        "projectSettingsOverrides": {"mcp:secret-uuid": {}},
                        "mcpServers": {"exa": {"enabled": True}},
                        "providerInstances": {
                            "pi": {"driver": "pi", "enabled": True},
                            "opencode": {"driver": "opencode", "enabled": False, "config": {"serverPassword": "pw"}},
                        },
                        "providerModelPreferences": {
                            "pi": {"hiddenModels": ["old"], "modelOrder": []},
                            "acpRegistry_oh_my_pi": {"hiddenModels": ["stale"]},
                        },
                    }
                ),
                encoding="utf-8",
            )
            (t3_dir / "client-settings.json").write_text(
                json.dumps({"fontSizeCode": 13, "voiceMicrophones": [{"deviceId": "hw-id"}]}),
                encoding="utf-8",
            )
            (t3_dir / "desktop-settings.json").write_text(
                json.dumps({"updateChannel": "nightly", "mainWindowBounds": {"x": 1}}),
                encoding="utf-8",
            )
            defaults_path = Path(tmp) / "harness-defaults.json"
            defaults_path.write_text(json.dumps({}), encoding="utf-8")

            self.assertEqual(shd.export_t3_snapshot(t3_dir, defaults_path), "updated")
            exported = json.loads(defaults_path.read_text(encoding="utf-8"))["t3"]
            self.assertNotIn("mcpServers", exported["settings"])
            self.assertNotIn("projectSettingsOverrides", exported["settings"])
            self.assertNotIn("acpRegistry_oh_my_pi", exported["settings"]["providerModelPreferences"])
            self.assertNotIn("serverPassword", json.dumps(exported))
            self.assertNotIn("voiceMicrophones", exported["client_settings"])
            self.assertEqual(exported["desktop_settings"], {"updateChannel": "nightly"})

            # Restore onto a target that already has mcpServers
            target_t3 = Path(tmp) / "t3_restored"
            target_t3.mkdir()
            (target_t3 / "settings.json").write_text(
                json.dumps({"mcpServers": {"keep": {"enabled": True}}}),
                encoding="utf-8",
            )
            shd.restore_t3_snapshot(defaults_path, target_t3)
            restored = json.loads((target_t3 / "settings.json").read_text(encoding="utf-8"))
            self.assertEqual(restored["mcpServers"], {"keep": {"enabled": True}})
            self.assertEqual(restored["defaultModelSelection"]["model"], "gemini-4-neon")


if __name__ == "__main__":
    unittest.main()
