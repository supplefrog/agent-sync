"""Sync portable harness defaults and Pi MCPs from agent-sync.

Single source of truth for:
- Antigravity named guard in Gemini and T3 provider hooks.json files
- Claude Code managed defaults (~/.claude/settings.json)
- Pi managed defaults (~/.pi/agent/settings.json) + codemode MCPs (~/.pi/agent/mcp.json from mcps.json)
- Codex managed lean toggles (~/.codex/config.toml, preserving all unrelated tables/comments)
- T3 Code sanitized backup/restore (--export-t3 / --restore-t3; never touches secrets or mcpServers)
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys
import tomllib
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sync_codex_mcps as scm
import model_routes
from lint_agent_sync import lint_repo


_SECRET_KEY_WORDS = ("token", "secret", "password", "apikey", "api_key", "cookie", "credential")
_T3_SETTINGS_KEYS = (
    "idleCompaction",
    "storageCleanup",
    "enableAgentDeviceAccess",
    "enableDeviceSupport",
    "sidebarAutoSettleAfterDays",
)
_T3_CLIENT_SKIP_KEYS = {
    "voiceMicrophones",
    "onboardingCompletedAt",
    "githubStarPromptDismissed",
    "favorites",
    "pullRequestMergeMethodOverrides",
    "sidebarProjectGroupingOverrides",
}


_T3_LOCAL = {"mcpServers", "providerModelPreferences", "hiddenModels", "projectSettingsOverrides",
             "defaultModelSelection", "textGenerationModelSelection", "customModels"}


class HarnessSyncError(RuntimeError):
    """Raised when config validation or sync fails."""


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{uuid.uuid4().hex}.tmp"
    try:
        tmp.write_text(text, encoding="utf-8", newline="\n")
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _deep_merge(base: dict, overlay: dict) -> dict:
    result = dict(base)
    for key, val in overlay.items():
        if isinstance(result.get(key), dict) and isinstance(val, dict):
            result[key] = _deep_merge(result[key], val)
        else:
            result[key] = val
    return result


TOOLS = Path(__file__).resolve().parent
HOOKS = TOOLS / "hooks"
PI_EXTENSIONS = (HOOKS / "pi_destructive_guard.js", TOOLS / "pi/video/index.js")
NODE = "C:/Users/E/AppData/Roaming/fnm/aliases/default/node.exe"
GUARD_COMMAND = f'"{NODE}" "{(HOOKS / "destructive_guard.js").as_posix()}"'


def _register_integrations(config: dict, host: str) -> None:
    if host == "pi":
        extensions = config.setdefault("extensions", [])
        if not isinstance(extensions, list):
            raise HarnessSyncError("Expected Pi extensions array")
        for path in PI_EXTENSIONS:
            if not any(isinstance(e, str) and Path(e) == path for e in extensions):
                extensions.append(path.as_posix())
    elif host == "antigravity":
        config["destructive-guard"] = {"PreToolUse": [{
            "matcher": "run_command",
            "hooks": [{"type": "command", "command": GUARD_COMMAND, "timeout": 5}],
        }]}
    elif host == "claude":
        hooks = config.setdefault("hooks", {})
        groups = hooks.setdefault("PreToolUse", [])
        kept = []
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
                raise HarnessSyncError("Expected Claude hook group")
            other = [h for h in group["hooks"] if not re.search(
                r"""(?:^|[/\\\s"'])destructive_guard\.js["']?\s*$""", h.get("command", ""), re.I)]
            if other or not group["hooks"]:
                kept.append({**group, "hooks": other})
        hooks["PreToolUse"] = kept + [{"matcher": "Bash|PowerShell",
                                       "hooks": [{"type": "command", "command": GUARD_COMMAND}]}]


def sync_json_file(target_path: Path, overlay: dict, *, host: str = "") -> str:
    """Deep-merge overlay into a JSON object file while preserving unrelated keys."""
    existing_text: str | None = None
    current: dict = {}
    if target_path.exists():
        existing_text = target_path.read_text(encoding="utf-8")
        if existing_text.strip():
            parsed = json.loads(existing_text)
            if not isinstance(parsed, dict):
                raise HarnessSyncError(f"Expected JSON object in {target_path}")
            current = parsed
    merged = _deep_merge(current, overlay)
    _register_integrations(merged, host)
    next_text = json.dumps(merged, indent=2) + "\n"
    if existing_text == next_text:
        return "unchanged"
    _atomic_write_text(target_path, next_text)
    return "updated"


def build_pi_mcp_entry(spec: dict, existing: dict | None = None) -> dict:
    """Convert an agent-sync mcps.json shared entry into a Pi codemode mcp.json entry."""
    entry: dict = {}
    if "enabled" in spec:
        entry["enabled"] = bool(spec["enabled"])
    if "url" in spec:
        entry["url"] = spec["url"]
        bearer_env = spec.get("bearer_token_env_var")
        if bearer_env:
            entry["headers"] = {"Authorization": f"Bearer ${{{bearer_env}}}"}
    else:
        entry["command"] = spec["command"]
        entry["args"] = list(spec.get("args", []))
        if spec.get("env"):
            entry["env"] = dict(spec["env"])
    entry["exposure"] = "codemode"
    if existing and isinstance(existing.get("description"), str) and existing["description"]:
        entry["description"] = existing["description"]
    elif isinstance(spec.get("description"), str) and spec["description"]:
        entry["description"] = spec["description"]
    return entry


def sync_pi_mcps(manifest_path: Path, pi_mcp_path: Path) -> str:
    """Sync mcps.json shared entries into ~/.pi/agent/mcp.json with codemode exposure."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    shared = manifest.get("shared")
    if not isinstance(shared, dict):
        raise HarnessSyncError(f"Missing 'shared' object in {manifest_path}")

    existing_text: str | None = None
    current: dict = {"$schema": "https://pi.dev/schemas/mcp.schema.json", "mcpServers": {}}
    if pi_mcp_path.exists():
        existing_text = pi_mcp_path.read_text(encoding="utf-8")
        if existing_text.strip():
            parsed = json.loads(existing_text)
            if not isinstance(parsed, dict):
                raise HarnessSyncError(f"Expected JSON object in {pi_mcp_path}")
            current = parsed
    current.setdefault("$schema", "https://pi.dev/schemas/mcp.schema.json")
    servers = current.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}
    new_servers = dict(servers)
    for name, spec in shared.items():
        if not isinstance(spec, dict):
            continue
        prev = servers.get(name) if isinstance(servers.get(name), dict) else None
        new_servers[name] = build_pi_mcp_entry(spec, prev)
    current["mcpServers"] = new_servers
    next_text = json.dumps(current, indent=2) + "\n"
    if existing_text == next_text:
        return "unchanged"
    _atomic_write_text(pi_mcp_path, next_text)
    return "updated"


def _set_or_append_key(lines: list[str], key: str, value_toml: str) -> list[str]:
    key_re = re.compile(rf"^(\s*){re.escape(key)}(\s*=\s*).*$")
    out: list[str] = []
    replaced = False
    for line in lines:
        m = key_re.match(line.rstrip("\n"))
        if m and not replaced:
            out.append(f"{m.group(1)}{key} = {value_toml}\n")
            replaced = True
        else:
            out.append(line)
    if not replaced:
        insert_at = len(out)
        while insert_at > 0 and out[insert_at - 1].strip() == "":
            insert_at -= 1
        if insert_at > 0 and not out[insert_at - 1].endswith("\n"):
            out[insert_at - 1] += "\n"
        out.insert(insert_at, f"{key} = {value_toml}\n")
    return out


def _ensure_section_key(
    sections: list[scm.Section],
    header_parts: list[str],
    header_text: str,
    key: str,
    value_toml: str,
) -> None:
    for sec in sections:
        if not sec.is_array_table and sec.header_parts == header_parts:
            body = _set_or_append_key(sec.lines[1:], key, value_toml)
            sec.lines = [sec.lines[0], *body]
            return
    if sections and sections[-1].lines:
        if not sections[-1].lines[-1].endswith("\n"):
            sections[-1].lines[-1] += "\n"
        if sections[-1].lines[-1].strip() != "":
            sections[-1].lines.append("\n")
    sections.append(
        scm.Section(
            header_parts=header_parts,
            is_array_table=False,
            lines=[f"{header_text}\n", f"{key} = {value_toml}\n", "\n"],
        )
    )


def _codex_guard(sections: list[scm.Section], config: dict) -> None:
    # Edit only the managed command in array-table syntax. Refuse ambiguous
    # layouts rather than rebuilding unrelated hooks, timeouts or trust data.
    groups = config.get("hooks", {}).get("PreToolUse", [])
    owned = [(i, j) for i, g in enumerate(groups) if g.get("matcher") == "^Bash$"
             for j, h in enumerate(g.get("hooks", [])) if h.get("type") == "command"
             and re.search(r"""(?:^|[/\\\s"'])(?:windows_destructive_commands\.py|destructive_guard\.js)["']?\s*$""",
                           h.get("command", ""), re.I)]
    command = "& " + GUARD_COMMAND
    if not owned:
        last = sections[-1].lines
        if last and not last[-1].endswith("\n"):
            last[-1] += "\n"
        if last and last[-1].strip():
            last.append("\n")
        sections.append(scm.Section(["hooks", "PreToolUse"], True, [
            '[[hooks.PreToolUse]]\nmatcher = "^Bash$"\n\n[[hooks.PreToolUse.hooks]]\n',
            f'type = "command"\ncommand = {json.dumps(command)}\ntimeout = 5\n']))
        return
    if len(owned) != 1:
        raise HarnessSyncError("Multiple Codex destructive guards")
    i = j = -1
    for sec in sections:
        if sec.header_parts == ["hooks", "PreToolUse"] and sec.is_array_table:
            i, j = i + 1, -1
        if sec.header_parts == ["hooks", "PreToolUse", "hooks"] and sec.is_array_table:
            j += 1
            if (i, j) == owned[0]:
                sec.lines = _set_or_append_key(sec.lines, "command", json.dumps(command))
                groups[i]["hooks"][j]["command"] = command
                if tomllib.loads("".join("".join(s.lines) for s in sections)) != config:
                    raise HarnessSyncError("Ambiguous Codex hook edit")
                return
    raise HarnessSyncError("Expected Codex guard in [[hooks.PreToolUse.hooks]]")


def sync_codex_defaults(codex_defaults: dict, config_path: Path) -> str:
    """Safely merge managed lean toggles into Codex config.toml preserving all other sections."""
    if not config_path.exists():
        raise HarnessSyncError(f"Missing Codex config: {config_path}")
    raw_bytes = config_path.read_bytes()
    has_crlf = b"\r\n" in raw_bytes
    original_lf = raw_bytes.decode("utf-8").replace("\r\n", "\n")
    try:
        config = tomllib.loads(original_lf)
    except tomllib.TOMLDecodeError as exc:
        raise HarnessSyncError(f"Existing {config_path} is not valid TOML: {exc}") from exc

    sections = scm._split_sections(original_lf)
    if not sections or sections[0].header_parts is not None:
        sections.insert(0, scm.Section(header_parts=None, is_array_table=False, lines=[]))

    _codex_guard(sections, config)
    root = sections[0]
    for scalar_key in ("model", "model_reasoning_effort"):
        if scalar_key in codex_defaults:
            root.lines = _set_or_append_key(
                root.lines, scalar_key, scm._format_toml_value(codex_defaults[scalar_key])
            )

    features = codex_defaults.get("features")
    if isinstance(features, dict):
        for fk, fv in features.items():
            _ensure_section_key(sections, ["features"], "[features]", fk, scm._format_toml_value(fv))

    if "skills_bundled_enabled" in codex_defaults:
        _ensure_section_key(
            sections,
            ["skills", "bundled"],
            "[skills.bundled]",
            "enabled",
            scm._format_toml_value(bool(codex_defaults["skills_bundled_enabled"])),
        )

    if "plugins_default_enabled" in codex_defaults:
        _ensure_section_key(
            sections,
            ["plugins", "_default"],
            "[plugins._default]",
            "enabled",
            scm._format_toml_value(bool(codex_defaults["plugins_default_enabled"])),
        )

    plugins = codex_defaults.get("plugins")
    if isinstance(plugins, dict):
        for pid, enabled in plugins.items():
            header = f"[plugins.{scm._format_key(pid)}]"
            _ensure_section_key(
                sections,
                ["plugins", pid],
                header,
                "enabled",
                scm._format_toml_value(bool(enabled)),
            )

    updated_lf = "".join("".join(sec.lines) for sec in sections)
    if original_lf.endswith("\n") and updated_lf and not updated_lf.endswith("\n"):
        updated_lf += "\n"
    if not original_lf.endswith("\n") and updated_lf.endswith("\n\n"):
        updated_lf = updated_lf[:-1]

    try:
        tomllib.loads(updated_lf)
    except tomllib.TOMLDecodeError as exc:
        raise HarnessSyncError(f"Generated invalid TOML for {config_path}: {exc}") from exc

    if updated_lf == original_lf:
        return "unchanged"
    out_bytes = (updated_lf.replace("\n", "\r\n") if has_crlf else updated_lf).encode("utf-8")
    tmp = config_path.parent / f".{config_path.name}.{uuid.uuid4().hex}.tmp"
    try:
        tmp.write_bytes(out_bytes)
        os.replace(tmp, config_path)
    finally:
        tmp.unlink(missing_ok=True)
    return "updated"


def compose_rules(repo: Path, home: Path, models: dict, skip_codex: bool) -> None:
    base = (repo / "AGENTS.md").read_text(encoding="utf-8")
    live = model_routes.footer(models)
    targets = {
        "antigravity": [home / ".gemini/config/AGENTS.md"],
        "pi": [home / ".pi/agent/AGENTS.md"],
        "claude": [home / ".claude/CLAUDE.md"],
    }
    if not skip_codex:
        targets["codex"] = [home / ".codex/AGENTS.md"]
    ag = home / ".t3/userdata/providers/antigravity"
    targets["antigravity"].extend(p / "AGENTS.md" for p in ag.glob("*/config") if p.is_dir())
    for host, paths in targets.items():
        override = repo / "overrides" / f"{host}.md"
        content = model_routes.rules(base, override.read_text(encoding="utf-8") if override.exists() else "", live)
        for path in paths:
            # os.replace swaps this directory entry, never truncating a linked AGENTS.md.
            if not path.exists() or path.read_bytes() != content.encode("utf-8"):
                _atomic_write_text(path, content)
                print(f"Composed: {path}")


def sync_t3_models(userdata: Path, models: dict) -> str:
    path = userdata / "settings.json"
    settings = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    desired = model_routes.selections(models)
    for project, prefs in settings.get("projectSettingsOverrides", {}).items():
        if isinstance(prefs, dict) and any(prefs.get(k) for k in desired):
            print(f"Pinned project (unchanged): {project}")
    if all(settings.get(k) == v for k, v in desired.items()):
        return "unchanged"
    settings.update(desired)  # Replace selections, including any obsolete options.
    _atomic_write_text(path, json.dumps(settings, indent=2) + "\n")
    return "updated"


def _portable(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in _T3_LOCAL or any(w in k.lower() for w in _SECRET_KEY_WORDS):
                continue
            out[k] = _portable(v)
        return out
    if isinstance(obj, list):
        return [_portable(x) for x in obj]
    return obj


def export_t3_snapshot(t3_userdata: Path, defaults_path: Path) -> str:
    """Export sanitized, secret-free portable T3 Code prefs into harness-defaults.json."""
    defaults = json.loads(defaults_path.read_text(encoding="utf-8"))
    t3_out: dict = {}

    settings_file = t3_userdata / "settings.json"
    if settings_file.exists():
        raw = json.loads(settings_file.read_text(encoding="utf-8"))
        snap: dict = {}
        for k in _T3_SETTINGS_KEYS:
            if k in raw:
                snap[k] = _portable(raw[k])
        if isinstance(raw.get("providerInstances"), dict):
            provs = {}
            for name, pval in raw["providerInstances"].items():
                if not isinstance(pval, dict):
                    continue
                cleaned = _portable(pval)
                if cleaned.get("enabled") is False:
                    cleaned = {"driver": cleaned.get("driver", name), "enabled": False}
                provs[name] = cleaned
            snap["providerInstances"] = provs
        t3_out["settings"] = snap

    client_file = t3_userdata / "client-settings.json"
    if client_file.exists():
        raw_client = json.loads(client_file.read_text(encoding="utf-8"))
        t3_out["client_settings"] = {k: v for k, v in _portable(raw_client).items()
                                     if k not in _T3_CLIENT_SKIP_KEYS}

    desktop_file = t3_userdata / "desktop-settings.json"
    if desktop_file.exists():
        raw_desk = json.loads(desktop_file.read_text(encoding="utf-8"))
        t3_out["desktop_settings"] = {
            k: raw_desk[k]
            for k in ("updateChannel", "updateChannelConfiguredByUser")
            if k in raw_desk
        }

    defaults["t3"] = t3_out
    next_text = json.dumps(defaults, indent=2) + "\n"
    if defaults_path.read_text(encoding="utf-8") == next_text:
        return "unchanged"
    _atomic_write_text(defaults_path, next_text)
    return "updated"


def restore_t3_snapshot(defaults_path: Path, t3_userdata: Path) -> list[str]:
    """Merge portable T3 Code prefs from harness-defaults.json into ~/.t3/userdata (skips mcpServers & secrets)."""
    defaults = json.loads(defaults_path.read_text(encoding="utf-8"))
    t3_cfg = defaults.get("t3")
    if not isinstance(t3_cfg, dict):
        return []
    results = []
    mapping = [
        ("settings", t3_userdata / "settings.json"),
        ("client_settings", t3_userdata / "client-settings.json"),
        ("desktop_settings", t3_userdata / "desktop-settings.json"),
    ]
    for section, path in mapping:
        overlay = t3_cfg.get(section)
        if not isinstance(overlay, dict):
            continue
        status = sync_json_file(path, _portable(overlay))
        results.append(f"t3/{path.name}={status}")
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync portable harness defaults from agent-sync.")
    parser.add_argument("--defaults", type=Path, required=True, help="Path to harness-defaults.json")
    parser.add_argument("--mcps", type=Path, help="Path to mcps.json (for Pi codemode MCP sync)")
    parser.add_argument("--antigravity-hooks", type=Path, action="append", default=[])
    parser.add_argument("--claude-settings", type=Path)
    parser.add_argument("--pi-settings", type=Path)
    parser.add_argument("--pi-mcp", type=Path)
    parser.add_argument("--codex-config", type=Path)
    parser.add_argument("--t3-userdata", type=Path)
    parser.add_argument("--rules-home", type=Path)
    parser.add_argument("--skip-codex", action="store_true")
    parser.add_argument("--export-t3", action="store_true")
    parser.add_argument("--restore-t3", action="store_true")
    args = parser.parse_args(argv)

    repo = args.defaults.resolve().parent
    report = lint_repo(repo)
    if not report["passed"]:
        parser.error(f"Refusing to sync: {report['blockers']}")
    models = model_routes.load_models(repo)
    if args.rules_home:
        compose_rules(repo, args.rules_home, models, args.skip_codex)
    defaults = json.loads(args.defaults.read_text(encoding="utf-8"))
    pi, codex = models["harness"]["pi"], models["harness"]["codex"]
    defaults["pi"].update(defaultProvider=pi["provider"], defaultModel=pi["model"], defaultThinkingLevel=pi["effort"])
    defaults["codex"].update(model=codex["model"], model_reasoning_effort=codex["effort"])
    statuses: list[str] = []

    for path in args.antigravity_hooks:
        st = sync_json_file(path, {}, host="antigravity")
        statuses.append(f"antigravity-hooks({path})={st}")

    if args.claude_settings and isinstance(defaults.get("claude"), dict):
        st = sync_json_file(args.claude_settings, defaults["claude"], host="claude")
        statuses.append(f"claude-settings={st}")

    if args.pi_settings and isinstance(defaults.get("pi"), dict):
        st = sync_json_file(args.pi_settings, defaults["pi"], host="pi")
        statuses.append(f"pi-settings={st}")

    if args.pi_mcp and args.mcps:
        st = sync_pi_mcps(args.mcps, args.pi_mcp)
        statuses.append(f"pi-mcp={st}")

    if args.codex_config and not args.skip_codex and isinstance(defaults.get("codex"), dict):
        st = sync_codex_defaults(defaults["codex"], args.codex_config)
        statuses.append(f"codex-defaults={st}")

    if args.export_t3 and args.t3_userdata:
        st = export_t3_snapshot(args.t3_userdata, args.defaults)
        statuses.append(f"t3-export={st}")

    if args.restore_t3 and args.t3_userdata:
        statuses.extend(restore_t3_snapshot(args.defaults, args.t3_userdata))

    if args.t3_userdata:
        statuses.append(f"t3-models={sync_t3_models(args.t3_userdata, models)}")

    print("Harness defaults sync: " + (", ".join(statuses) if statuses else "nothing to do"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
