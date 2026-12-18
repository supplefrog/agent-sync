#!/usr/bin/env python3
"""Executable invariant gate runner for agent-loop (B1).

Validates a declarative JSON or YAML-subset contract of machine-checked gates
before an agent may declare a slice complete. Exits 0 only when zero blocking
failures occur; exits 1 on blocking failure; exits 2 on invalid contract/CLI.

Pure Python stdlib core; uses PIL/numpy optionally for image_sanity pixel stats
and PyYAML optionally (with built-in YAML-subset fallback) for YAML contracts.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import fnmatch
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shlex
import struct
import subprocess
import sys
import time
from typing import Any

CONTRACT_SCHEMA = "gate-contract/v1"
VERDICT_SCHEMA = "gate-verdict/v1"

DEFAULT_EXCLUDE_DIRS = frozenset(
    {".git", "__pycache__", ".venv", "venv", "node_modules", ".pytest_cache"}
)

SUPPORTED_GATE_TYPES = frozenset(
    {
        "file_exists",
        "file_nonempty",
        "sha256_unchanged",
        "json_metric",
        "regex_present",
        "regex_absent",
        "command_pass",
        "image_sanity",
    }
)

_VAR_TOKEN_RE = re.compile(r"(\$\$|\$\{([A-Za-z_][A-Za-z0-9_.-]*)\})")
_PATH_SEG_RE = re.compile(
    r"""
    (?:\[\s*(?:"([^"]*)"|'([^']*)'|(-?\d+))\s*\])
    |
    (?:([^.\[\]]+))
    """,
    re.VERBOSE,
)


class ContractError(ValueError):
    """Raised when a gate contract or CLI invocation is malformed."""


# ---------------------------------------------------------------------------
# Minimal zero-dependency YAML-subset parser (fallback when PyYAML is absent)
# ---------------------------------------------------------------------------


def _strip_yaml_comment(line: str) -> str:
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or line[idx - 1].isspace():
                return line[:idx].rstrip()
    return line.rstrip()


def _split_inline_items(inner: str) -> list[str]:
    items: list[str] = []
    cur: list[str] = []
    depth = 0
    in_single = False
    in_double = False
    escaped = False
    for ch in inner:
        if escaped:
            cur.append(ch)
            escaped = False
            continue
        if ch == "\\" and in_double:
            cur.append(ch)
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            cur.append(ch)
        elif ch == '"' and not in_single:
            in_double = not in_double
            cur.append(ch)
        elif not in_single and not in_double:
            if ch in "[{":
                depth += 1
                cur.append(ch)
            elif ch in "]}":
                depth -= 1
                cur.append(ch)
            elif ch == "," and depth == 0:
                items.append("".join(cur).strip())
                cur = []
            else:
                cur.append(ch)
        else:
            cur.append(ch)
    tail = "".join(cur).strip()
    if tail:
        items.append(tail)
    return items


def _parse_yaml_scalar(raw: str) -> Any:
    s = raw.strip()
    if not s or s in ("null", "Null", "NULL", "~"):
        return None
    if s in ("true", "True", "TRUE"):
        return True
    if s in ("false", "False", "FALSE"):
        return False
    if (s.startswith('"') and s.endswith('"')) or (
        s.startswith("'") and s.endswith("'")
    ):
        if s.startswith('"'):
            return json.loads(s)
        return s[1:-1].replace("''", "'")
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        if not inner:
            return []
        return [_parse_yaml_scalar(tok) for tok in _split_inline_items(inner)]
    if s.startswith("{") and s.endswith("}"):
        inner = s[1:-1].strip()
        if not inner:
            return {}
        out: dict[str, Any] = {}
        for tok in _split_inline_items(inner):
            k, sep, v = tok.partition(":")
            if not sep:
                raise ContractError(f"Invalid inline YAML mapping entry: {tok!r}")
            out[str(_parse_yaml_scalar(k))] = _parse_yaml_scalar(v)
        return out
    if re.fullmatch(r"[+-]?\d+", s):
        return int(s)
    if re.fullmatch(r"[+-]?(?:\d+\.\d*|\.\d+)(?:[eE][+-]?\d+)?|[+-]?\d+[eE][+-]?\d+", s):
        return float(s)
    return s


def _split_yaml_kv(text: str) -> tuple[str, str] | None:
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(text):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == ":" and not in_single and not in_double:
            if idx + 1 == len(text) or text[idx + 1].isspace():
                return text[:idx].strip(), text[idx + 1 :].strip()
    return None


def parse_yaml_subset(text: str) -> Any:
    """Parse a clean YAML subset (mappings, sequences, scalars, inline collections)."""
    lines: list[tuple[int, str]] = []
    for raw_line in text.splitlines():
        cleaned = _strip_yaml_comment(raw_line)
        if not cleaned.strip():
            continue
        indent = len(cleaned) - len(cleaned.lstrip(" "))
        if "\t" in cleaned[:indent]:
            raise ContractError("Tabs are not allowed for YAML indentation")
        lines.append((indent, cleaned.lstrip(" ")))

    if not lines:
        return {}

    def parse_block(idx: int, min_indent: int) -> tuple[Any, int]:
        indent, content = lines[idx]
        if content == "-" or content.startswith("- "):
            return parse_seq(idx, indent)
        return parse_map(idx, indent)

    def parse_seq(idx: int, seq_indent: int) -> tuple[list[Any], int]:
        out: list[Any] = []
        while idx < len(lines):
            indent, content = lines[idx]
            if indent < seq_indent:
                break
            if indent != seq_indent or not (content == "-" or content.startswith("- ")):
                break
            rest = content[1:].lstrip(" ")
            idx += 1
            if not rest:
                if idx < len(lines) and lines[idx][0] > seq_indent:
                    val, idx = parse_block(idx, lines[idx][0])
                    out.append(val)
                else:
                    out.append(None)
                continue
            kv = _split_yaml_kv(rest)
            if kv is not None:
                key_raw, val_raw = kv
                item_indent = seq_indent + 2
                item: dict[str, Any] = {}
                key = str(_parse_yaml_scalar(key_raw))
                if val_raw:
                    item[key] = _parse_yaml_scalar(val_raw)
                elif idx < len(lines) and lines[idx][0] > item_indent:
                    item[key], idx = parse_block(idx, lines[idx][0])
                else:
                    item[key] = None
                if idx < len(lines) and lines[idx][0] >= item_indent:
                    extra, idx = parse_map(idx, lines[idx][0])
                    if not isinstance(extra, dict):
                        raise ContractError("Expected YAML mapping continuation in list item")
                    item.update(extra)
                out.append(item)
            else:
                out.append(_parse_yaml_scalar(rest))
        return out, idx

    def parse_map(idx: int, map_indent: int) -> tuple[dict[str, Any], int]:
        out: dict[str, Any] = {}
        while idx < len(lines):
            indent, content = lines[idx]
            if indent < map_indent:
                break
            if indent != map_indent:
                raise ContractError(f"Unexpected indentation at line: {content!r}")
            if content == "-" or content.startswith("- "):
                break
            kv = _split_yaml_kv(content)
            if kv is None:
                raise ContractError(f"Expected key: value in YAML mapping, got: {content!r}")
            key_raw, val_raw = kv
            key = str(_parse_yaml_scalar(key_raw))
            idx += 1
            if val_raw:
                out[key] = _parse_yaml_scalar(val_raw)
            elif idx < len(lines) and lines[idx][0] > map_indent:
                val, idx = parse_block(idx, lines[idx][0])
                out[key] = val
            elif idx < len(lines) and lines[idx][0] == map_indent and (
                lines[idx][1] == "-" or lines[idx][1].startswith("- ")
            ):
                val, idx = parse_seq(idx, map_indent)
                out[key] = val
            else:
                out[key] = None
        return out, idx

    result, end_idx = parse_block(0, lines[0][0])
    if end_idx != len(lines):
        raise ContractError(f"Trailing unparsed YAML line: {lines[end_idx][1]!r}")
    return result


def load_structured_text(
    text: str, suffix: str = ".json", *, force_subset_yaml: bool = False
) -> Any:
    """Load JSON or YAML text with pure-stdlib fallback."""
    ext = suffix.lower()
    if ext == ".json" and not force_subset_yaml:
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise ContractError(f"Invalid JSON contract: {exc}") from exc

    if not force_subset_yaml:
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass
        try:
            import yaml  # type: ignore

            data = yaml.safe_load(text)
            return {} if data is None else data
        except ImportError:
            pass
        except Exception as exc:
            raise ContractError(f"Invalid YAML contract: {exc}") from exc

    return parse_yaml_subset(text)


def load_contract(
    contract_path: Path | str, *, force_subset_yaml: bool = False
) -> dict[str, Any]:
    path = Path(contract_path)
    if not path.is_file():
        raise ContractError(f"Contract file not found: {path}")
    text = path.read_text(encoding="utf-8")
    data = load_structured_text(
        text, suffix=path.suffix, force_subset_yaml=force_subset_yaml
    )
    if not isinstance(data, dict):
        raise ContractError("Gate contract root must be a JSON/YAML object")
    validate_contract_dict(data)
    return data


def validate_contract_dict(contract: dict[str, Any]) -> None:
    if not isinstance(contract, dict):
        raise ContractError("Contract must be a mapping")
    schema = contract.get("schema", CONTRACT_SCHEMA)
    if schema != CONTRACT_SCHEMA:
        raise ContractError(f"Unsupported contract schema {schema!r}; expected {CONTRACT_SCHEMA!r}")
    gates = contract.get("gates")
    if not isinstance(gates, list) or not gates:
        raise ContractError("Contract must contain a non-empty 'gates' list")
    seen_ids: set[str] = set()
    for idx, gate in enumerate(gates):
        if not isinstance(gate, dict):
            raise ContractError(f"Gate #{idx} must be an object")
        gid = gate.get("id")
        if not isinstance(gid, str) or not gid.strip():
            raise ContractError(f"Gate #{idx} missing non-empty string 'id'")
        if gid in seen_ids:
            raise ContractError(f"Duplicate gate id: {gid!r}")
        seen_ids.add(gid)
        gtype = gate.get("type")
        if gtype not in SUPPORTED_GATE_TYPES:
            raise ContractError(
                f"Gate {gid!r} has unsupported type {gtype!r}; supported: {sorted(SUPPORTED_GATE_TYPES)}"
            )
        sev = gate.get("severity", "blocking")
        if sev not in ("blocking", "warning"):
            raise ContractError(
                f"Gate {gid!r} has invalid severity {sev!r}; expected 'blocking' or 'warning'"
            )


# ---------------------------------------------------------------------------
# Variable interpolation & path helpers
# ---------------------------------------------------------------------------


def _interpolate_str(value: str, variables: dict[str, str]) -> str:
    def _replace(match: re.Match[str]) -> str:
        token = match.group(1)
        if token == "$$":
            return "$"
        name = match.group(2)
        if name not in variables:
            raise ContractError(
                f"Undefined contract variable ${{{name}}} (known: {sorted(variables)})"
            )
        return variables[name]

    return _VAR_TOKEN_RE.sub(_replace, value)


def _interpolate_obj(obj: Any, variables: dict[str, str]) -> Any:
    if isinstance(obj, str):
        return _interpolate_str(obj, variables)
    if isinstance(obj, list):
        return [_interpolate_obj(item, variables) for item in obj]
    if isinstance(obj, dict):
        return {k: _interpolate_obj(v, variables) for k, v in obj.items()}
    return obj


def _resolve_path(raw: str, base_dir: Path) -> Path:
    p = Path(raw)
    if p.is_absolute():
        return p
    return (base_dir / p).resolve()


def _compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# JSON dot-path resolution & metric comparison
# ---------------------------------------------------------------------------


def _tokenize_dot_path(dot_path: str) -> list[str | int]:
    if not isinstance(dot_path, str) or not dot_path.strip():
        raise ContractError("json_metric requires a non-empty 'metric' / 'dot_path'")
    tokens: list[str | int] = []
    pos = 0
    n = len(dot_path)
    while pos < n:
        if dot_path[pos] == ".":
            pos += 1
            continue
        m = _PATH_SEG_RE.match(dot_path, pos)
        if not m:
            raise ContractError(f"Invalid json_metric path syntax at pos {pos}: {dot_path!r}")
        dq, sq, idx_str, bare = m.groups()
        if dq is not None:
            tokens.append(dq)
        elif sq is not None:
            tokens.append(sq)
        elif idx_str is not None:
            tokens.append(int(idx_str))
        else:
            tokens.append(bare)
        pos = m.end()
    return tokens


def resolve_json_path(data: Any, dot_path: str) -> tuple[bool, Any, str]:
    """Resolve dot/bracket path against parsed JSON data.

    Supports dict keys containing dots via quoted brackets (`a["99.9"]`) AND
    backtracking dotted-key fallback (`a.99.9`), plus list indexing (`a.0`, `a[0]`).
    """
    tokens = _tokenize_dot_path(dot_path)

    def _walk(cur: Any, idx: int) -> tuple[bool, Any, str]:
        if idx == len(tokens):
            return True, cur, "ok"
        tok = tokens[idx]
        if isinstance(cur, dict):
            key = str(tok)
            first_err = f"Key {key!r} not found while resolving {dot_path!r}"
            if key in cur:
                ok, val, err = _walk(cur[key], idx + 1)
                if ok:
                    return True, val, "ok"
                first_err = err
            # Backtracking dotted-key fallback (handles sibling keys like "99" and "99.9")
            for end in range(len(tokens), idx + 1, -1):
                joined = ".".join(str(t) for t in tokens[idx:end])
                if joined in cur:
                    ok, val, _ = _walk(cur[joined], end)
                    if ok:
                        return True, val, "ok"
            return False, None, first_err
        if isinstance(cur, list):
            if isinstance(tok, int):
                lidx = tok
            elif isinstance(tok, str) and re.fullmatch(r"-?\d+", tok):
                lidx = int(tok)
            else:
                return False, None, f"List index expected, got {tok!r} in {dot_path!r}"
            if lidx < -len(cur) or lidx >= len(cur):
                return False, None, f"List index {lidx} out of range (len={len(cur)}) in {dot_path!r}"
            return _walk(cur[lidx], idx + 1)
        return (
            False,
            None,
            f"Cannot descend into {type(cur).__name__} at {tok!r} in {dot_path!r}",
        )

    return _walk(data, 0)


def _is_real_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def _compare_metric(actual: Any, op: str, expected: Any, gate: dict[str, Any]) -> tuple[bool, str]:
    if op == "==":
        ok = actual == expected and (type(actual) is bool) == (type(expected) is bool)
        return ok, f"actual={actual!r} == {expected!r}"
    if op == "!=":
        ok = not (actual == expected and (type(actual) is bool) == (type(expected) is bool))
        return ok, f"actual={actual!r} != {expected!r}"
    if op in ("<=", ">=", "<", ">"):
        if not _is_real_number(actual) or not _is_real_number(expected):
            return (
                False,
                f"Numeric comparison {op!r} requires finite numbers (actual={actual!r}, expected={expected!r})",
            )
        if op == "<=":
            ok = actual <= expected
        elif op == ">=":
            ok = actual >= expected
        elif op == "<":
            ok = actual < expected
        else:
            ok = actual > expected
        return ok, f"actual={actual} {op} {expected}"
    if op in ("in_range", "not_in_range"):
        if "min" in gate and "max" in gate:
            lo, hi = gate["min"], gate["max"]
        elif isinstance(expected, (list, tuple)) and len(expected) == 2:
            lo, hi = expected[0], expected[1]
        else:
            raise ContractError(
                f"Gate {gate['id']!r}: {op} requires 'value: [min, max]' or 'min'/'max'"
            )
        if not (_is_real_number(actual) and _is_real_number(lo) and _is_real_number(hi)):
            return False, f"Range check requires finite numbers (actual={actual!r}, range=[{lo!r}, {hi!r}])"
        inside = lo <= actual <= hi
        ok = inside if op == "in_range" else not inside
        return ok, f"actual={actual} {op} [{lo}, {hi}]"
    if op in ("len_eq", "len_le", "len_ge"):
        if not isinstance(actual, (list, dict, str)):
            return False, f"{op} requires list/dict/str, got {type(actual).__name__}"
        if not _is_real_number(expected):
            raise ContractError(f"Gate {gate['id']!r}: {op} requires numeric expected length")
        n = len(actual)
        if op == "len_eq":
            ok = n == expected
        elif op == "len_le":
            ok = n <= expected
        else:
            ok = n >= expected
        return ok, f"len={n} ({op} {expected})"
    if op in ("contains", "not_contains"):
        if not isinstance(actual, (list, dict, str)):
            return False, f"{op} requires list/dict/str, got {type(actual).__name__}"
        found = expected in actual
        ok = found if op == "contains" else not found
        return ok, f"actual {op} {expected!r}"
    raise ContractError(f"Gate {gate['id']!r}: unsupported json_metric op {op!r}")


# ---------------------------------------------------------------------------
# Image header fallback & sanity telemetry
# ---------------------------------------------------------------------------


def _read_image_dims_stdlib(path: Path) -> tuple[int, int] | None:
    """Pure-stdlib width/height reader for PNG and JPEG headers."""
    data = path.read_bytes()
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
        w, h = struct.unpack(">II", data[16:24])
        return int(w), int(h)
    if len(data) >= 4 and data[:2] == b"\xff\xd8":
        idx = 2
        while idx + 4 <= len(data):
            if data[idx] != 0xFF:
                break
            while idx < len(data) and data[idx] == 0xFF:
                idx += 1
            if idx >= len(data):
                break
            marker = data[idx]
            idx += 1
            if marker in (0xD8, 0xD9) or (0xD0 <= marker <= 0xD7):
                continue
            if idx + 2 > len(data):
                break
            seg_len = struct.unpack(">H", data[idx : idx + 2])[0]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3) and idx + 7 <= len(data):
                h, w = struct.unpack(">HH", data[idx + 3 : idx + 7])
                return int(w), int(h)
            idx += seg_len
    return None


def _analyze_image(
    path: Path, *, white_threshold: int, black_threshold: int, need_pixels: bool
) -> tuple[dict[str, Any] | None, str | None]:
    try:
        from PIL import Image  # type: ignore
    except ImportError:
        dims = _read_image_dims_stdlib(path)
        if dims is None:
            return None, "PIL not installed and image format not recognized by stdlib header reader"
        if need_pixels:
            return (
                {"width": dims[0], "height": dims[1]},
                "PIL not installed; cannot compute pixel variance/blowout telemetry",
            )
        return {"width": dims[0], "height": dims[1], "mode": "header_only"}, None

    try:
        with Image.open(path) as im:
            width, height = im.size
            orig_mode = im.mode
            metrics: dict[str, Any] = {
                "width": int(width),
                "height": int(height),
                "mode": orig_mode,
            }
            rgb = im.convert("RGB")
            try:
                import numpy as np  # type: ignore

                arr = np.asarray(rgb, dtype=np.float32)
                luma = 0.2126 * arr[:, :, 0] + 0.7152 * arr[:, :, 1] + 0.0722 * arr[:, :, 2]
                white_frac = float(np.mean(np.all(arr >= white_threshold, axis=-1)))
                black_frac = float(np.mean(np.all(arr <= black_threshold, axis=-1)))
                luma_u8 = np.clip(np.rint(luma), 0, 255).astype(np.uint8)
                unique_luma = int(np.count_nonzero(np.bincount(luma_u8.ravel(), minlength=256)))
                metrics.update(
                    {
                        "luma_mean": round(float(luma.mean()), 4),
                        "luma_std": round(float(luma.std()), 4),
                        "white_frac": round(white_frac, 6),
                        "black_frac": round(black_frac, 6),
                        "unique_luma": unique_luma,
                    }
                )
            except ImportError:
                # Pure-PIL fallback (no numpy)
                pixels = list(rgb.getdata())
                total = max(1, len(pixels))
                white_cnt = 0
                black_cnt = 0
                sum_y = 0.0
                sum_y2 = 0.0
                seen: set[int] = set()
                for r, g, b in pixels:
                    if r >= white_threshold and g >= white_threshold and b >= white_threshold:
                        white_cnt += 1
                    if r <= black_threshold and g <= black_threshold and b <= black_threshold:
                        black_cnt += 1
                    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
                    sum_y += y
                    sum_y2 += y * y
                    seen.add(min(255, max(0, int(round(y)))))
                mean_y = sum_y / total
                var_y = max(0.0, (sum_y2 / total) - mean_y * mean_y)
                metrics.update(
                    {
                        "luma_mean": round(mean_y, 4),
                        "luma_std": round(math.sqrt(var_y), 4),
                        "white_frac": round(white_cnt / total, 6),
                        "black_frac": round(black_cnt / total, 6),
                        "unique_luma": len(seen),
                    }
                )
            return metrics, None
    except Exception as exc:
        return None, f"Failed to decode image {path}: {exc}"


# ---------------------------------------------------------------------------
# Gate evaluators
# ---------------------------------------------------------------------------


def _eval_file_exists(gate: dict[str, Any], base_dir: Path) -> tuple[bool, str, dict[str, Any]]:
    kind = gate.get("kind", "any")
    if kind not in ("any", "file", "dir"):
        raise ContractError(f"Gate {gate['id']!r}: invalid kind {kind!r}")
    raw_paths = gate.get("paths")
    if raw_paths is None:
        if "path" not in gate:
            raise ContractError(f"Gate {gate['id']!r}: file_exists requires 'path' or 'paths'")
        raw_paths = [gate["path"]]
    elif isinstance(raw_paths, str):
        raw_paths = [raw_paths]

    missing: list[str] = []
    matched: list[str] = []
    min_matches = int(gate.get("min_matches", 1))
    for item in raw_paths:
        is_glob = bool(gate.get("glob")) or any(ch in item for ch in "*?[]")
        if is_glob:
            hits = sorted(base_dir.glob(item))
            if kind == "file":
                hits = [h for h in hits if h.is_file()]
            elif kind == "dir":
                hits = [h for h in hits if h.is_dir()]
            if len(hits) < min_matches:
                missing.append(f"{item} (matched {len(hits)} < {min_matches})")
            else:
                matched.extend(str(h) for h in hits)
        else:
            p = _resolve_path(item, base_dir)
            ok = p.exists()
            if ok and kind == "file":
                ok = p.is_file()
            elif ok and kind == "dir":
                ok = p.is_dir()
            if not ok:
                missing.append(str(p))
            else:
                matched.append(str(p))

    if missing:
        return False, f"Missing required path(s): {', '.join(missing)}", {"missing": missing, "matched_count": len(matched)}
    return True, f"Verified {len(matched)} path(s) exist", {"matched_count": len(matched)}


def _eval_file_nonempty(gate: dict[str, Any], base_dir: Path) -> tuple[bool, str, dict[str, Any]]:
    raw_paths = gate.get("paths")
    if raw_paths is None:
        if "path" not in gate:
            raise ContractError(f"Gate {gate['id']!r}: file_nonempty requires 'path' or 'paths'")
        raw_paths = [gate["path"]]
    elif isinstance(raw_paths, str):
        raw_paths = [raw_paths]

    min_bytes = int(gate.get("min_bytes", 1))
    max_bytes = gate.get("max_bytes")
    failures: list[str] = []
    sizes: dict[str, int] = {}
    for item in raw_paths:
        p = _resolve_path(item, base_dir)
        if not p.is_file():
            failures.append(f"{p} (not a file)")
            continue
        sz = p.stat().st_size
        sizes[item] = sz
        if sz < min_bytes:
            failures.append(f"{item} ({sz} B < min {min_bytes} B)")
        if max_bytes is not None and sz > int(max_bytes):
            failures.append(f"{item} ({sz} B > max {int(max_bytes)} B)")

    if failures:
        return False, "; ".join(failures), {"sizes_bytes": sizes}
    return True, f"Verified {len(sizes)} non-empty file(s) (>= {min_bytes} B)", {"sizes_bytes": sizes}


def _eval_sha256_unchanged(gate: dict[str, Any], base_dir: Path) -> tuple[bool, str, dict[str, Any]]:
    if "path" not in gate:
        raise ContractError(f"Gate {gate['id']!r}: sha256_unchanged requires 'path'")
    target = _resolve_path(gate["path"], base_dir)
    if not target.is_file():
        return False, f"Target file not found: {target}", {}

    expected: str | None = None
    if "expected_sha256" in gate:
        expected = str(gate["expected_sha256"]).strip().lower()
    elif "baseline_file" in gate:
        bf = _resolve_path(gate["baseline_file"], base_dir)
        if not bf.is_file():
            return False, f"Baseline hash file not found: {bf}", {}
        tokens = bf.read_text(encoding="utf-8").strip().split()
        if not tokens:
            return False, f"Baseline hash file is empty: {bf}", {}
        expected = tokens[0].lower()
    elif "expected_from_json" in gate:
        ref = gate["expected_from_json"]
        if not isinstance(ref, dict) or "path" not in ref:
            raise ContractError(f"Gate {gate['id']!r}: invalid expected_from_json")
        jp = _resolve_path(ref["path"], base_dir)
        if not jp.is_file():
            return False, f"Expected-hash JSON file not found: {jp}", {}
        jdata = json.loads(jp.read_text(encoding="utf-8"))
        metric = ref.get("metric") or ref.get("dot_path")
        ok, val, msg = resolve_json_path(jdata, str(metric))
        if not ok or not isinstance(val, str):
            return False, f"Could not resolve expected sha256 from JSON: {msg}", {}
        expected = val.strip().lower()
    else:
        raise ContractError(
            f"Gate {gate['id']!r}: sha256_unchanged requires 'expected_sha256', 'baseline_file', or 'expected_from_json'"
        )

    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise ContractError(f"Gate {gate['id']!r}: expected SHA-256 is not 64 hex chars: {expected!r}")

    actual = _compute_sha256(target)
    metrics = {"expected_sha256": expected, "actual_sha256": actual, "size_bytes": target.stat().st_size}
    if actual != expected:
        return False, f"SHA-256 mismatch for {gate['path']}: got {actual[:12]}..., expected {expected[:12]}...", metrics
    return True, f"SHA-256 verified unchanged ({actual[:12]}...)", metrics


def _eval_json_metric(gate: dict[str, Any], base_dir: Path) -> tuple[bool, str, dict[str, Any]]:
    if "path" not in gate:
        raise ContractError(f"Gate {gate['id']!r}: json_metric requires 'path'")
    dot_path = gate.get("metric") or gate.get("dot_path")
    if not dot_path:
        raise ContractError(f"Gate {gate['id']!r}: json_metric requires 'metric' or 'dot_path'")
    op = gate.get("op")
    if not op:
        raise ContractError(f"Gate {gate['id']!r}: json_metric requires 'op'")

    p = _resolve_path(gate["path"], base_dir)
    if not p.is_file():
        return False, f"JSON file not found: {p}", {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return False, f"Invalid JSON in {p}: {exc}", {}

    ok, actual, msg = resolve_json_path(data, str(dot_path))
    if not ok:
        return False, msg, {"metric": dot_path}

    passed, cmp_msg = _compare_metric(actual, str(op), gate.get("value"), gate)
    return passed, f"{dot_path}: {cmp_msg}", {"metric": dot_path, "actual": actual, "op": op}


def _collect_scan_files(
    gate: dict[str, Any], base_dir: Path
) -> tuple[list[Path], list[str]]:
    missing: list[str] = []
    files: list[Path] = []
    seen: set[Path] = set()
    include_hidden = bool(gate.get("include_hidden", False))
    exclude_globs = list(gate.get("exclude_globs", []))

    def _is_excluded(path: Path) -> bool:
        try:
            rel = path.relative_to(base_dir)
            parts = rel.parts
            rel_posix = rel.as_posix()
        except ValueError:
            parts = path.parts
            rel_posix = path.as_posix()
        if not include_hidden:
            for part in parts[:-1]:
                if part in DEFAULT_EXCLUDE_DIRS:
                    return True
        for pat in exclude_globs:
            if fnmatch.fnmatch(rel_posix, pat) or fnmatch.fnmatch(path.name, pat):
                return True
        return False

    raw_paths = gate.get("paths")
    if raw_paths is None and "path" in gate:
        raw_paths = [gate["path"]]
    elif isinstance(raw_paths, str):
        raw_paths = [raw_paths]

    if raw_paths:
        for item in raw_paths:
            p = _resolve_path(item, base_dir)
            if not p.exists():
                missing.append(str(p))
            elif p.is_file():
                if p not in seen and not _is_excluded(p):
                    seen.add(p)
                    files.append(p)
            elif p.is_dir():
                for child in sorted(p.rglob("*")):
                    if child.is_file() and child not in seen and not _is_excluded(child):
                        seen.add(child)
                        files.append(child)

    raw_globs = gate.get("globs")
    if raw_globs is None and "glob" in gate:
        raw_globs = [gate["glob"]]
    elif isinstance(raw_globs, str):
        raw_globs = [raw_globs]

    if raw_globs:
        for pat in raw_globs:
            for hit in sorted(base_dir.glob(pat)):
                if hit.is_file() and hit not in seen and not _is_excluded(hit):
                    seen.add(hit)
                    files.append(hit)

    if not raw_paths and not raw_globs:
        raise ContractError(
            f"Gate {gate['id']!r}: regex gate requires 'path', 'paths', 'glob', or 'globs'"
        )

    return files, missing


def _compile_regexes(gate: dict[str, Any]) -> list[re.Pattern[str]]:
    raw_patterns = gate.get("patterns")
    if raw_patterns is None:
        if "pattern" not in gate:
            raise ContractError(f"Gate {gate['id']!r}: regex gate requires 'pattern' or 'patterns'")
        raw_patterns = [gate["pattern"]]
    elif isinstance(raw_patterns, str):
        raw_patterns = [raw_patterns]

    flags_str = str(gate.get("flags", ""))
    flags = 0
    if "i" in flags_str:
        flags |= re.IGNORECASE
    if "m" in flags_str:
        flags |= re.MULTILINE
    if "s" in flags_str:
        flags |= re.DOTALL

    compiled: list[re.Pattern[str]] = []
    for pat in raw_patterns:
        try:
            compiled.append(re.compile(str(pat), flags))
        except re.error as exc:
            raise ContractError(f"Gate {gate['id']!r}: invalid regex {pat!r}: {exc}") from exc
    return compiled


def _eval_regex(
    gate: dict[str, Any], base_dir: Path, *, expect_present: bool
) -> tuple[bool, str, dict[str, Any]]:
    target = gate.get("target", "content")
    if target not in ("content", "filename", "both"):
        raise ContractError(f"Gate {gate['id']!r}: invalid regex target {target!r}")
    compiled = _compile_regexes(gate)
    files, missing = _collect_scan_files(gate, base_dir)
    if missing:
        return False, f"Target path(s) not found: {', '.join(missing)}", {"missing": missing}

    allow_empty_glob = bool(gate.get("allow_empty_glob", target == "filename"))
    if not files and not allow_empty_glob:
        return False, "No files matched scan scope (set allow_empty_glob=true if intentional)", {"files_scanned": 0}

    matches: list[dict[str, Any]] = []
    total_matches = 0
    skipped_binary = 0
    max_evidence = 20

    for fpath in files:
        try:
            rel = fpath.relative_to(base_dir).as_posix()
        except ValueError:
            rel = str(fpath)

        if target in ("filename", "both"):
            for rx in compiled:
                if rx.search(rel) or rx.search(fpath.name):
                    total_matches += 1
                    if len(matches) < max_evidence:
                        matches.append({"file": rel, "line": 0, "pattern": rx.pattern, "kind": "filename"})

        if target in ("content", "both"):
            with fpath.open("rb") as fh:
                head = fh.read(8192)
            if b"\x00" in head:
                skipped_binary += 1
                continue
            text = fpath.read_text(encoding="utf-8", errors="replace")
            for rx in compiled:
                for m in rx.finditer(text):
                    total_matches += 1
                    if len(matches) < max_evidence:
                        line_no = text.count("\n", 0, m.start()) + 1
                        line_start = text.rfind("\n", 0, m.start()) + 1
                        line_end = text.find("\n", m.end())
                        if line_end == -1:
                            line_end = len(text)
                        snippet = text[line_start:line_end].strip()[:160]
                        matches.append(
                            {
                                "file": rel,
                                "line": line_no,
                                "pattern": rx.pattern,
                                "snippet": snippet,
                                "kind": "content",
                            }
                        )

    metrics = {
        "files_scanned": len(files),
        "skipped_binary_files": skipped_binary,
        "match_count": total_matches,
        "matches": matches,
    }
    if expect_present:
        min_matches = int(gate.get("min_matches", 1))
        ok = total_matches >= min_matches
        msg = (
            f"Found {total_matches} required regex match(es) (min={min_matches})"
            if ok
            else f"Expected >= {min_matches} regex match(es), found {total_matches}"
        )
        return ok, msg, metrics

    max_matches = int(gate.get("max_matches", 0))
    ok = total_matches <= max_matches
    msg = (
        f"Verified forbidden regex absent ({total_matches} <= {max_matches}) across {len(files)} file(s)"
        if ok
        else f"Found {total_matches} forbidden regex match(es) (max={max_matches}); first: {matches[0]}"
    )
    return ok, msg, metrics


def _eval_command_pass(gate: dict[str, Any], base_dir: Path) -> tuple[bool, str, dict[str, Any]]:
    cmd = gate.get("command")
    if not cmd:
        raise ContractError(f"Gate {gate['id']!r}: command_pass requires 'command'")
    use_shell = bool(gate.get("shell", False))
    if isinstance(cmd, str):
        run_cmd: Any = cmd if use_shell else shlex.split(cmd, posix=(os.name != "nt"))
    elif isinstance(cmd, list) and all(isinstance(x, str) for x in cmd):
        run_cmd = cmd
    else:
        raise ContractError(f"Gate {gate['id']!r}: 'command' must be a string or list of strings")

    cwd = _resolve_path(gate["cwd"], base_dir) if "cwd" in gate else base_dir
    timeout_s = float(gate.get("timeout_s", 60.0))
    expected_rc = int(gate.get("expected_exit_code", 0))
    env = os.environ.copy()
    if isinstance(gate.get("env"), dict):
        for k, v in gate["env"].items():
            env[str(k)] = str(v)

    try:
        proc = subprocess.run(
            run_cmd,
            cwd=str(cwd),
            shell=use_shell,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return False, f"Command timed out after {timeout_s}s", {"timeout_s": timeout_s}
    except OSError as exc:
        return False, f"Failed to launch command: {exc}", {}

    stdout = proc.stdout or ""
    stderr = proc.stderr or ""
    metrics = {
        "exit_code": proc.returncode,
        "expected_exit_code": expected_rc,
        "stdout_tail": stdout[-2000:],
        "stderr_tail": stderr[-2000:],
    }

    failures: list[str] = []
    if proc.returncode != expected_rc:
        failures.append(f"exit_code={proc.returncode} != expected {expected_rc}")
    if "stdout_regex" in gate and not re.search(str(gate["stdout_regex"]), stdout, re.MULTILINE):
        failures.append(f"stdout did not match /{gate['stdout_regex']}/")
    if "stderr_regex" in gate and not re.search(str(gate["stderr_regex"]), stderr, re.MULTILINE):
        failures.append(f"stderr did not match /{gate['stderr_regex']}/")
    if "stdout_absent_regex" in gate and re.search(str(gate["stdout_absent_regex"]), stdout, re.MULTILINE):
        failures.append(f"stdout matched forbidden /{gate['stdout_absent_regex']}/")
    if "stderr_absent_regex" in gate and re.search(str(gate["stderr_absent_regex"]), stderr, re.MULTILINE):
        failures.append(f"stderr matched forbidden /{gate['stderr_absent_regex']}/")

    if failures:
        return False, "; ".join(failures), metrics
    return True, f"Command passed (exit_code={proc.returncode})", metrics


def _eval_image_sanity(gate: dict[str, Any], base_dir: Path) -> tuple[bool, str, dict[str, Any]]:
    if "path" not in gate:
        raise ContractError(f"Gate {gate['id']!r}: image_sanity requires 'path'")
    p = _resolve_path(gate["path"], base_dir)
    if not p.is_file():
        return False, f"Image file not found: {p}", {}
    if p.stat().st_size == 0:
        return False, f"Image file is empty: {p}", {}

    pixel_keys = (
        "min_luma_std",
        "min_std",
        "max_luma_std",
        "min_mean_luma",
        "max_mean_luma",
        "max_white_frac",
        "max_black_frac",
        "min_unique_luma",
    )
    need_pixels = any(k in gate for k in pixel_keys)
    white_thr = int(gate.get("white_threshold", 254))
    black_thr = int(gate.get("black_threshold", 1))
    metrics, err = _analyze_image(
        p, white_threshold=white_thr, black_threshold=black_thr, need_pixels=need_pixels
    )
    if err is not None:
        return False, err, metrics or {}
    assert metrics is not None

    failures: list[str] = []
    w, h = metrics["width"], metrics["height"]
    if "exact_resolution" in gate:
        ew, eh = gate["exact_resolution"]
        if (w, h) != (int(ew), int(eh)):
            failures.append(f"resolution {w}x{h} != expected {int(ew)}x{int(eh)}")
    if "min_width" in gate and w < int(gate["min_width"]):
        failures.append(f"width {w} < min_width {int(gate['min_width'])}")
    if "max_width" in gate and w > int(gate["max_width"]):
        failures.append(f"width {w} > max_width {int(gate['max_width'])}")
    if "min_height" in gate and h < int(gate["min_height"]):
        failures.append(f"height {h} < min_height {int(gate['min_height'])}")
    if "max_height" in gate and h > int(gate["max_height"]):
        failures.append(f"height {h} > max_height {int(gate['max_height'])}")

    min_std = gate.get("min_luma_std", gate.get("min_std"))
    if min_std is not None and metrics["luma_std"] < float(min_std):
        failures.append(f"luma_std {metrics['luma_std']} < min {float(min_std)} (blank/flat image)")
    if "max_luma_std" in gate and metrics["luma_std"] > float(gate["max_luma_std"]):
        failures.append(f"luma_std {metrics['luma_std']} > max {float(gate['max_luma_std'])}")
    if "min_mean_luma" in gate and metrics["luma_mean"] < float(gate["min_mean_luma"]):
        failures.append(f"luma_mean {metrics['luma_mean']} < min {float(gate['min_mean_luma'])}")
    if "max_mean_luma" in gate and metrics["luma_mean"] > float(gate["max_mean_luma"]):
        failures.append(f"luma_mean {metrics['luma_mean']} > max {float(gate['max_mean_luma'])}")
    if "max_white_frac" in gate and metrics["white_frac"] > float(gate["max_white_frac"]):
        failures.append(
            f"white_frac {metrics['white_frac']} > max {float(gate['max_white_frac'])} (white blowout)"
        )
    if "max_black_frac" in gate and metrics["black_frac"] > float(gate["max_black_frac"]):
        failures.append(
            f"black_frac {metrics['black_frac']} > max {float(gate['max_black_frac'])} (black crush)"
        )
    if "min_unique_luma" in gate and metrics["unique_luma"] < int(gate["min_unique_luma"]):
        failures.append(f"unique_luma {metrics['unique_luma']} < min {int(gate['min_unique_luma'])}")

    if failures:
        return False, "; ".join(failures), metrics
    return (
        True,
        f"Image {w}x{h} passed sanity (std={metrics.get('luma_std')}, white={metrics.get('white_frac')}, black={metrics.get('black_frac')})",
        metrics,
    )


def evaluate_gate(gate: dict[str, Any], base_dir: Path) -> dict[str, Any]:
    t0 = time.perf_counter()
    gtype = gate["type"]
    severity = gate.get("severity", "blocking")
    if gtype == "file_exists":
        passed, message, metrics = _eval_file_exists(gate, base_dir)
    elif gtype == "file_nonempty":
        passed, message, metrics = _eval_file_nonempty(gate, base_dir)
    elif gtype == "sha256_unchanged":
        passed, message, metrics = _eval_sha256_unchanged(gate, base_dir)
    elif gtype == "json_metric":
        passed, message, metrics = _eval_json_metric(gate, base_dir)
    elif gtype == "regex_present":
        passed, message, metrics = _eval_regex(gate, base_dir, expect_present=True)
    elif gtype == "regex_absent":
        passed, message, metrics = _eval_regex(gate, base_dir, expect_present=False)
    elif gtype == "command_pass":
        passed, message, metrics = _eval_command_pass(gate, base_dir)
    elif gtype == "image_sanity":
        passed, message, metrics = _eval_image_sanity(gate, base_dir)
    else:
        raise ContractError(f"Unsupported gate type: {gtype!r}")

    return {
        "id": gate["id"],
        "type": gtype,
        "severity": severity,
        "description": gate.get("description", ""),
        "passed": bool(passed),
        "message": message,
        "metrics": metrics,
        "duration_s": round(time.perf_counter() - t0, 4),
    }


def run_contract(
    contract: dict[str, Any],
    *,
    base_dir: Path | str | None = None,
    contract_path: Path | str | None = None,
    var_overrides: dict[str, str] | None = None,
    strict_warnings: bool = False,
) -> dict[str, Any]:
    """Execute all gates in a contract and return a structured verdict dict."""
    t0 = time.perf_counter()
    validate_contract_dict(contract)

    if base_dir is not None:
        resolved_base = Path(base_dir).resolve()
    elif "base_dir" in contract:
        anchor = Path(contract_path).resolve().parent if contract_path else Path.cwd()
        raw_base = Path(str(contract["base_dir"]))
        resolved_base = raw_base.resolve() if raw_base.is_absolute() else (anchor / raw_base).resolve()
    elif contract_path is not None:
        resolved_base = Path(contract_path).resolve().parent
    else:
        resolved_base = Path.cwd().resolve()

    variables: dict[str, str] = {
        "base_dir": str(resolved_base),
        "python": sys.executable,
    }
    raw_vars = contract.get("vars", {})
    if not isinstance(raw_vars, dict):
        raise ContractError("Contract 'vars' must be an object")
    for k, v in raw_vars.items():
        variables[str(k)] = str(v)
    if var_overrides:
        for k, v in var_overrides.items():
            variables[str(k)] = str(v)

    # Allow variables to reference earlier/builtin vars cleanly (one pass)
    for k in list(variables.keys()):
        if "${" in variables[k]:
            variables[k] = _interpolate_str(variables[k], variables)

    gates_interp = _interpolate_obj(contract["gates"], variables)
    fail_fast = bool(contract.get("fail_fast", False))

    results: list[dict[str, Any]] = []
    blocking_failures: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    for gate in gates_interp:
        res = evaluate_gate(gate, resolved_base)
        results.append(res)
        if not res["passed"]:
            if res["severity"] == "warning" and not strict_warnings:
                warnings.append(res)
            else:
                blocking_failures.append(res)
                if fail_fast:
                    break

    passed = len(blocking_failures) == 0
    return {
        "schema": VERDICT_SCHEMA,
        "contract": contract.get("name", "unnamed-contract"),
        "contract_path": str(Path(contract_path).resolve()) if contract_path else None,
        "base_dir": str(resolved_base),
        "timestamp_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "passed": passed,
        "summary": {
            "total": len(results),
            "passed": sum(1 for r in results if r["passed"]),
            "blocking_failures": len(blocking_failures),
            "warnings": len(warnings),
        },
        "blocking_failures": blocking_failures,
        "warnings": warnings,
        "results": results,
        "duration_s": round(time.perf_counter() - t0, 4),
    }


def _parse_var_args(raw_vars: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in raw_vars:
        k, sep, v = item.partition("=")
        if not sep or not k.strip():
            raise ContractError(f"Invalid --var {item!r}; expected KEY=VALUE")
        out[k.strip()] = v
    return out


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Execute declarative machine-checked invariant gates before declaring a slice done."
    )
    parser.add_argument("contract", help="Path to gate contract (.json, .yaml, or .yml)")
    parser.add_argument(
        "--base-dir",
        help="Override base directory for relative paths inside the contract",
    )
    parser.add_argument(
        "--var",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="Override or inject a ${KEY} variable (repeatable)",
    )
    parser.add_argument(
        "--out",
        help="Optional output path to write the JSON verdict",
    )
    parser.add_argument(
        "--strict-warnings",
        action="store_true",
        help="Treat warning-severity failures as blocking failures",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress printing full JSON verdict to stdout (still writes --out if given)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    try:
        contract = load_contract(args.contract)
        overrides = _parse_var_args(args.var)
        verdict = run_contract(
            contract,
            base_dir=args.base_dir,
            contract_path=args.contract,
            var_overrides=overrides,
            strict_warnings=args.strict_warnings,
        )
    except ContractError as exc:
        err_payload = {
            "schema": VERDICT_SCHEMA,
            "passed": False,
            "error": str(exc),
        }
        print(json.dumps(err_payload, indent=2), file=sys.stderr)
        return 2

    rendered = json.dumps(verdict, indent=2) + "\n"
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
    if not args.quiet:
        sys.stdout.write(rendered)
    return 0 if verdict["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
