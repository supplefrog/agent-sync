"""Unit tests for tools/sync_harness_defaults.py."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
import sys
import tempfile
import tomllib
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import sync_harness_defaults as shd


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == "nt", "setup uses Windows junctions")
class SetupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / "fake home"
        self.repo = Path(temp.name) / "agent-sync"
        self.repo.mkdir()
        for name in ("setup-links.ps1", "AGENTS.md", "mcps.json", "harness-defaults.json", "models.json"):
            shutil.copyfile(ROOT / name, self.repo / name)
        for name in ("overrides", "tools"):
            shutil.copytree(ROOT / name, self.repo / name, ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("skills", "skills-codex", "skills-antigravity"):
            (self.repo / name).mkdir()
        for name in (".pi/agent", ".claude", ".codex", ".t3/userdata"):
            (self.home / name).mkdir(parents=True)
        self.codex = self.home / ".codex/config.toml"
        self.codex.write_text('model = "old"\n', encoding="utf-8")

    def setup_links(self, *args, success=True):
        result = subprocess.run(["pwsh", "-NoProfile", "-File", str(self.repo / "setup-links.ps1"),
                                 "-HomeDir", str(self.home), *args], cwd=self.repo, capture_output=True,
                                env={**os.environ, "HOME": str(self.home), "USERPROFILE": str(self.home)},
                                text=True, encoding="utf-8", errors="replace")
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def destinations(self):
        # pwsh itself initializes an AppData cache in the fake user profile.
        return [p for p in self.home.rglob("*") if p.relative_to(self.home).parts[0].startswith(".")]

    def test_lint_precedes_all_writes(self):
        (self.repo / "README.md").write_text("```\nclaude-sonnet-5-5\n```\n")
        before = sorted(self.destinations())
        self.assertIn("model-routing", self.setup_links(success=False))
        self.assertEqual(sorted(self.destinations()), before)
        self.assertEqual(self.codex.read_text(), 'model = "old"\n')

    def test_sync_models_hardlinks_pins_and_idempotence(self):
        base = self.repo / "AGENTS.md"
        original = base.read_bytes()
        rules = [self.home / p for p in (".pi/agent/AGENTS.md", ".claude/CLAUDE.md",
                 ".codex/AGENTS.md", ".gemini/config/AGENTS.md",
                 ".t3/userdata/providers/antigravity/test/config/AGENTS.md")]
        rules[-1].parent.mkdir(parents=True)
        for path in rules[:2]:
            path.hardlink_to(base)
        manifest = self.repo / "models.json"
        data = json.loads(manifest.read_bytes())
        old = data["harness"]["pi"]["model"]
        new = "gpt-9.8-test"
        manifest.write_text(manifest.read_text().replace(old, new))
        t3 = self.home / ".t3/userdata/settings.json"
        keep = {"mcpServers": {"a": {"enabled": True}}, "fontSize": 11,
                "providerInstances": {"extra": {"config": {"customModels": ["keep"]}}},
                "providerModelPreferences": {"pi": {"hiddenModels": ["keep"]}},
                "projectSettingsOverrides": {"pinned": {"defaultModelSelection": {"model": "keep"}}}}
        t3.write_text(json.dumps({**keep, "defaultModelSelection": {"options": ["stale"]},
            "textGenerationModelSelection": {"model": "claude-sonnet-5-5", "stale": True}}))
        self.assertIn("Pinned project (unchanged): pinned", self.setup_links())
        self.assertEqual(base.read_bytes(), original)
        for path in rules:
            self.assertFalse(path.samefile(base))
            text = path.read_text(encoding="utf-8")
            self.assertIn("## Live models", text)
            self.assertIn(f"- {new}: ", text)
            self.assertNotIn("Previous builder", text)
            self.assertIn(new, text)
            self.assertNotIn(old, text)
        self.assertEqual(json.loads((self.home / ".pi/agent/settings.json").read_bytes())["defaultModel"], new)
        self.assertEqual(tomllib.loads(self.codex.read_text())["model"], new)
        updated = json.loads(manifest.read_bytes())
        expected_new_thread = shd.model_routes.selections(updated)["defaultModelSelection"]
        self.assertEqual(json.loads(t3.read_bytes()), {**keep,
            "defaultModelSelection": expected_new_thread,
            "textGenerationModelSelection": {"instanceId": "claudeAgent", "model": data["roles"]["titles"]["model"],
                                             "options": [{"id": "effort", "value": "low"}]}})
        stats = shd.lint_repo(self.repo)["stats"]
        self.assertEqual(stats["always_loaded_bytes"], max(len(p.read_bytes()) for p in rules))
        def snapshot():
            return {p: p.read_bytes() for p in self.destinations() if p.is_file()}
        before = snapshot()
        self.setup_links()
        self.assertEqual(snapshot(), before)

    def test_title_effort_follows_provider(self):
        data = shd.model_routes.load_models(self.repo)
        for provider, option in (("pi", "thinking"), ("codex", "reasoningEffort"),
                                 ("antigravity", "thought_level"), ("claudeAgent", "effort"),
                                 ("other", None)):
            with self.subTest(provider=provider):
                data["roles"]["titles"].update(provider=provider, effort="medium")
                title = shd.model_routes.selections(data)["textGenerationModelSelection"]
                if option:
                    self.assertEqual(title["options"], [{"id": option, "value": "medium"}])
                else:
                    self.assertNotIn("options", title)

    def test_standalone_defaults_independent_of_new_thread(self):
        manifest = self.repo / "models.json"
        data = json.loads(manifest.read_bytes())
        data["newThread"] = "partner"
        manifest.write_text(json.dumps(data))
        self.setup_links()
        pi = json.loads((self.home / ".pi/agent/settings.json").read_bytes())
        self.assertEqual(pi["defaultModel"], data["harness"]["pi"]["model"])
        t3 = json.loads((self.home / ".t3/userdata/settings.json").read_bytes())
        self.assertEqual(t3["defaultModelSelection"]["model"], data["roles"]["partner"]["model"])

    def test_guard_identity_merge_and_preservation(self):
        pi = self.home / ".pi/agent/settings.json"
        pi.write_text(json.dumps({"extensions": ["other.js"]}))
        claude = self.home / ".claude/settings.json"
        other = {"type": "command", "command": "other"}
        old = {"type": "command", "command": 'node "old/destructive_guard.js"'}
        keep = {"matcher": "^Write$", "hooks": [other]}
        claude.write_text(json.dumps({"hooks": {"Stop": [keep], "PreToolUse": [
            keep, {"matcher": "Bash", "hooks": [old, other]}, {"hooks": [old]}]}}))
        self.codex.write_text("""
[[hooks.PreToolUse]]
matcher = "^Bash$"
[[hooks.PreToolUse.hooks]]
type = "command"
command = "other"
[[hooks.PreToolUse.hooks]]
type = "command"
command = '& "py.exe" -3 "C:/old/windows_destructive_commands.py"'
timeout = 13
statusMessage = "Keep this"
[hooks.state.keep]
trusted_hash = "unchanged"
""")
        for _ in range(2):
            self.setup_links()
            self.assertEqual(json.loads(pi.read_text())["extensions"], [
                "other.js", (self.repo / "tools/hooks/pi_destructive_guard.js").as_posix(),
                (self.repo / "tools/pi/video/index.js").as_posix()])
            defaults = json.loads(pi.read_text())["defaultTools"]
            self.assertIn("tool_search", defaults)
            self.assertNotIn("video_view", defaults)
            cmd = f'"{shd.NODE}" "{(self.repo / "tools/hooks/destructive_guard.js").as_posix()}"'
            hooks = json.loads(claude.read_text())["hooks"]
            self.assertEqual(hooks["Stop"], [keep])
            self.assertEqual(hooks["PreToolUse"], [keep, {"matcher": "Bash", "hooks": [other]},
                {"matcher": "Bash|PowerShell", "hooks": [{"type": "command", "command": cmd}]}])
            hooks = tomllib.loads(self.codex.read_text())["hooks"]
            self.assertEqual(hooks["state"], {"keep": {"trusted_hash": "unchanged"}})
            self.assertEqual(hooks["PreToolUse"], [{"matcher": "^Bash$", "hooks": [other, {
                "type": "command", "command": "& " + cmd, "timeout": 13, "statusMessage": "Keep this"}]}])
            self.assertFalse((self.home / ".codex/hooks.json").exists())

    def test_antigravity_named_guard_in_all_configs(self):
        providers = self.home / ".t3/userdata/providers/antigravity"
        paths = [self.home / ".gemini/config/hooks.json",
                 providers / "one/config/hooks.json", providers / "two/config/hooks.json"]
        other = {"audit": {"PreToolUse": [{"matcher": "run_command", "hooks": []}]}}
        for path in paths:
            path.parent.mkdir(parents=True)
            if path != paths[-1]:
                path.write_text(json.dumps({**other, "destructive-guard": {"stale": True}}))
        cmd = f'"{shd.NODE}" "{(self.repo / "tools/hooks/destructive_guard.js").as_posix()}"'
        guard = {"destructive-guard": {"PreToolUse": [{"matcher": "run_command",
                 "hooks": [{"type": "command", "command": cmd, "timeout": 5}]}]}}
        self.setup_links()
        for path in paths:
            expected = guard if path == paths[-1] else {**other, **guard}
            self.assertEqual(json.loads(path.read_bytes()), expected)
        before = [(p.read_bytes(), p.stat().st_mtime_ns) for p in paths]
        self.setup_links()
        self.assertEqual([(p.read_bytes(), p.stat().st_mtime_ns) for p in paths], before)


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
            self.assertNotIn("providerModelPreferences", exported["settings"])
            self.assertNotIn("defaultModelSelection", exported["settings"])
            exported["settings"].update(providerModelPreferences={"pi": {"hiddenModels": ["stale"]}},
                                         defaultModelSelection={"model": "stale"})
            defaults_path.write_text(json.dumps({"t3": exported}))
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
            self.assertNotIn("defaultModelSelection", restored)
            self.assertNotIn("providerModelPreferences", restored)


if __name__ == "__main__":
    unittest.main()
