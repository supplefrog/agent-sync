"""Safely sync shared MCP entries from agent-sync/mcps.json into Codex config.toml.

Preserves all unrelated Codex config sections, comments, and formatting while
validating the full resulting TOML document with stdlib tomllib before writing.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import tomllib
import uuid


_BARE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")


class SyncError(RuntimeError):
    """Raised when manifest or TOML validation fails."""


@dataclass
class Section:
    header_parts: list[str] | None
    is_array_table: bool
    lines: list[str]


def _parse_dotted_header(text: str) -> list[str] | None:
    """Parse a TOML table header body into key segments, or None if invalid."""
    parts: list[str] = []
    idx = 0
    n = len(text)
    while idx < n:
        while idx < n and text[idx] in " \t":
            idx += 1
        if idx >= n:
            break
        ch = text[idx]
        if ch in ('"', "'"):
            quote = ch
            idx += 1
            buf: list[str] = []
            while idx < n and text[idx] != quote:
                if quote == '"' and text[idx] == "\\" and idx + 1 < n:
                    buf.append(text[idx + 1])
                    idx += 2
                else:
                    buf.append(text[idx])
                    idx += 1
            if idx >= n:
                return None
            idx += 1
            parts.append("".join(buf))
        else:
            start = idx
            while idx < n and text[idx] not in ". \t":
                idx += 1
            seg = text[start:idx]
            if not seg or not _BARE_KEY_RE.fullmatch(seg):
                return None
            parts.append(seg)
        while idx < n and text[idx] in " \t":
            idx += 1
        if idx < n:
            if text[idx] != ".":
                return None
            idx += 1
    return parts or None


def _parse_header_line(line: str) -> tuple[bool, list[str] | None] | None:
    """Return (is_array_table, parts) for a TOML table header line, else None."""
    stripped = line.lstrip(" \t")
    if not stripped.startswith("["):
        return None
    is_array = stripped.startswith("[[")
    idx = 2 if is_array else 1
    n = len(stripped)
    in_quote: str | None = None
    end_idx = -1
    while idx < n:
        ch = stripped[idx]
        if in_quote is not None:
            if in_quote == '"' and ch == "\\" and idx + 1 < n:
                idx += 2
                continue
            if ch == in_quote:
                in_quote = None
            idx += 1
            continue
        if ch in ('"', "'"):
            in_quote = ch
            idx += 1
            continue
        if ch == "]":
            if is_array:
                if idx + 1 < n and stripped[idx + 1] == "]":
                    end_idx = idx
                    after = stripped[idx + 2 :].strip()
                else:
                    return None
            else:
                end_idx = idx
                after = stripped[idx + 1 :].strip()
            if after and not after.startswith("#"):
                return None
            break
        idx += 1
    if end_idx == -1:
        return None
    body = stripped[2 if is_array else 1 : end_idx].strip()
    parts = _parse_dotted_header(body)
    if parts is None:
        return None
    return is_array, parts


def _split_sections(text: str) -> list[Section]:
    """Split a TOML document into preamble + header-delimited sections."""
    lines = text.splitlines(keepends=True)
    sections: list[Section] = []
    current = Section(header_parts=None, is_array_table=False, lines=[])
    for line in lines:
        parsed = _parse_header_line(line)
        if parsed is not None:
            if current.header_parts is not None or current.lines:
                sections.append(current)
            is_array, parts = parsed
            current = Section(header_parts=parts, is_array_table=is_array, lines=[line])
        else:
            current.lines.append(line)
    if current.header_parts is not None or current.lines:
        sections.append(current)
    return sections


def _format_key(key: str) -> str:
    return key if _BARE_KEY_RE.fullmatch(key) else json.dumps(key)


def _format_toml_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, list):
        return "[" + ", ".join(_format_toml_value(item) for item in value) + "]"
    raise SyncError(f"Unsupported TOML value type: {type(value).__name__}")


def _render_server_lines(name: str, cfg: dict, trailing_blank: bool = True) -> list[str]:
    if not isinstance(cfg, dict):
        raise SyncError(f"Server config for '{name}' must be an object.")
    if "url" not in cfg and "command" not in cfg:
        raise SyncError(f"Server '{name}' must define either 'url' or 'command'.")

    key_name = _format_key(name)
    lines = [f"[mcp_servers.{key_name}]\n"]
    preferred_order = (
        "url",
        "bearer_token_env_var",
        "command",
        "args",
        "enabled",
        "startup_timeout_sec",
        "tool_timeout_sec",
        "enabled_tools",
    )
    subtables: list[tuple[str, dict]] = []
    rendered_keys: set[str] = set()

    def add_field(k: str, v: object) -> None:
        if isinstance(v, dict):
            subtables.append((k, v))
        else:
            lines.append(f"{_format_key(k)} = {_format_toml_value(v)}\n")

    for key in preferred_order:
        if key in cfg:
            add_field(key, cfg[key])
            rendered_keys.add(key)
    for key, val in cfg.items():
        if key not in rendered_keys:
            add_field(key, val)

    for sub_name, sub_map in subtables:
        lines.append(f"\n[mcp_servers.{key_name}.{_format_key(sub_name)}]\n")
        for sub_k, sub_v in sub_map.items():
            lines.append(f"{_format_key(sub_k)} = {_format_toml_value(sub_v)}\n")

    if trailing_blank:
        lines.append("\n")
    return lines


def _is_mcp_server_section(section: Section, name: str | None = None) -> bool:
    if section.is_array_table or not section.header_parts:
        return False
    if len(section.header_parts) < 2 or section.header_parts[0] != "mcp_servers":
        return False
    if name is not None:
        return section.header_parts[1] == name
    return True


def apply_manifest(original_text: str, manifest: dict) -> tuple[str, dict[str, list[str]]]:
    """Return updated TOML text and change summary without modifying files."""
    if not isinstance(manifest, dict):
        raise SyncError("Manifest root must be a JSON object.")
    shared = manifest.get("shared", {})
    remove_list = manifest.get("remove_from_codex", [])
    if not isinstance(shared, dict) or not isinstance(remove_list, list):
        raise SyncError("Manifest requires object 'shared' and array 'remove_from_codex'.")

    try:
        tomllib.loads(original_text)
    except tomllib.TOMLDecodeError as exc:
        raise SyncError(f"Existing TOML is invalid: {exc}") from exc

    remove_set = {str(name) for name in remove_list}
    overlap = set(shared) & remove_set
    if overlap:
        raise SyncError(f"Servers listed in both shared and remove_from_codex: {sorted(overlap)}")

    sections = _split_sections(original_text)
    changes: dict[str, list[str]] = {"added": [], "updated": [], "removed": [], "unchanged": []}

    kept: list[Section] = []
    seen_removed: set[str] = set()
    replaced_targets: set[str] = set()

    for idx, sec in enumerate(sections):
        if _is_mcp_server_section(sec):
            srv_name = sec.header_parts[1]  # type: ignore[index]
            is_subtable = len(sec.header_parts) > 2  # type: ignore[arg-type]
            if srv_name in remove_set:
                if srv_name not in seen_removed:
                    changes["removed"].append(srv_name)
                    seen_removed.add(srv_name)
                continue
            if srv_name in shared:
                if is_subtable or srv_name in replaced_targets:
                    continue
                trailing = len(sec.lines) > 0 and sec.lines[-1].strip() == ""
                has_next = idx + 1 < len(sections)
                new_lines = _render_server_lines(srv_name, shared[srv_name], trailing_blank=(trailing or has_next))
                if sec.lines == new_lines:
                    changes["unchanged"].append(srv_name)
                else:
                    changes["updated"].append(srv_name)
                kept.append(
                    Section(header_parts=["mcp_servers", srv_name], is_array_table=False, lines=new_lines)
                )
                replaced_targets.add(srv_name)
                continue
        kept.append(sec)

    missing_shared = [name for name in shared if name not in replaced_targets]
    if missing_shared:
        insert_idx = next((i for i, sec in enumerate(kept) if _is_mcp_server_section(sec)), len(kept))
        if insert_idx == len(kept) and kept and kept[-1].lines and kept[-1].lines[-1].strip() != "":
            if not kept[-1].lines[-1].endswith("\n"):
                kept[-1].lines[-1] += "\n"
            kept[-1].lines.append("\n")
        new_sections: list[Section] = []
        for pos, name in enumerate(missing_shared):
            is_last_overall = insert_idx == len(kept) and pos == len(missing_shared) - 1
            new_sections.append(
                Section(
                    header_parts=["mcp_servers", name],
                    is_array_table=False,
                    lines=_render_server_lines(name, shared[name], trailing_blank=not is_last_overall),
                )
            )
            changes["added"].append(name)
        kept[insert_idx:insert_idx] = new_sections

    updated_text = "".join("".join(sec.lines) for sec in kept)
    if original_text.endswith("\n") and updated_text and not updated_text.endswith("\n"):
        updated_text += "\n"
    if not original_text.endswith("\n") and updated_text.endswith("\n\n"):
        updated_text = updated_text[:-1]

    try:
        parsed = tomllib.loads(updated_text)
    except tomllib.TOMLDecodeError as exc:
        raise SyncError(f"Generated TOML failed validation: {exc}") from exc

    mcp_servers = parsed.get("mcp_servers", {})
    if not isinstance(mcp_servers, dict):
        raise SyncError("Generated TOML has non-table mcp_servers.")
    for name in remove_set:
        if name in mcp_servers:
            raise SyncError(f"Validation failed: '{name}' still present in mcp_servers.")
    for name, expected_cfg in shared.items():
        actual_cfg = mcp_servers.get(name)
        if not isinstance(actual_cfg, dict):
            raise SyncError(f"Validation failed: '{name}' missing from mcp_servers.")
        for key, value in expected_cfg.items():
            if actual_cfg.get(key) != value:
                raise SyncError(f"Validation failed for mcp_servers.{name}.{key}.")

    return updated_text, changes


def sync_file(manifest_path: Path, config_path: Path) -> dict[str, list[str]]:
    """Read manifest and config.toml, validate, and atomically write if changed."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    raw_bytes = config_path.read_bytes()
    has_crlf = b"\r\n" in raw_bytes
    original_lf = raw_bytes.decode("utf-8").replace("\r\n", "\n")

    updated_lf, changes = apply_manifest(original_lf, manifest)
    if updated_lf != original_lf:
        out_text = updated_lf.replace("\n", "\r\n") if has_crlf else updated_lf
        tmp_path = config_path.parent / f".config-sync-{uuid.uuid4()}.tmp"
        try:
            with tmp_path.open("wb") as handle:
                handle.write(out_text.encode("utf-8"))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, config_path)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
    return changes


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    options = parser.parse_args()
    changes = sync_file(options.manifest, options.config)
    parts = [f"{kind}={','.join(names)}" for kind, names in changes.items() if names]
    print("Codex MCP sync: " + (", ".join(parts) if parts else "no changes"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
