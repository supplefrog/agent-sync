#!/usr/bin/env python3
"""Anti-bloat, coherence, and hygiene linter for agent-sync (pure Python stdlib).

Prevents lazy agent accumulation over time:
  1. Always-loaded context budgets (AGENTS.md, overrides/*.md, and total system-prompt footprint)
  2. Skill frontmatter validity, description cap, SKILL.md size budget, and non-blocking sprawl warnings
  3. Anti-playbook-accumulation (reference count/size caps, zero orphans, zero broken links, no versioned dump docs)
  4. Anti-project-leak guard (no scratch paths or project-specific overfits in reusable skills/rules)
  5. Capabilities ledger freshness & auto-generated ROUTING.md / CAPABILITIES.md parity
  6. Zero tracked junk (.bak/.tmp/.pyc/oversized blobs) and valid Python syntax across all scripts
  7. Model-default parity (AGENTS.md <-> harness-defaults.json) & model-agnostic skills guard (no hardcoded model routing/slugs in skills)
  8. No em dashes in authored prose (AGENTS.md, overrides, every authored skill doc) and no unclosed code fences that could hide them

Usage:
    python -B tools/lint_agent_sync.py [--repo <path>] [--strict] [--install-hook]
"""
from __future__ import annotations

import argparse
import ast
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

# Hard budgets (tunable single source of truth; kept lean to stop silent context bloat)
BUDGETS: dict[str, int] = {
    "agents_md_max_bytes": 8_000,
    "agents_md_max_lines": 60,
    "override_max_bytes": 2_500,
    "override_max_lines": 30,
    "always_loaded_max_bytes": 16_000,
    "always_loaded_warn_bytes": 14_000,
    "skill_desc_max_chars": 500,
    "skill_desc_warn_chars": 440,
    "skill_md_max_bytes": 12_000,
    "skill_md_max_lines": 100,
    "skill_max_ref_files": 10,
    "ref_md_max_bytes": 18_000,
    "skill_sprawl_warn_files": 20,
    "skill_sprawl_warn_bytes": 400_000,
    "max_tracked_file_bytes": 250_000,
}

# Project-specific overfit / private scratch leak patterns (never allowed in reusable skills or AGENTS.md)
LEAK_PATTERN = re.compile(
    r"(\.t3[/\\]scratch|slice-lab|AppData[/\\]Local[/\\]Temp|C:\\Users\\[^\\]+\\Desktop|"
    r"(?<![a-z0-9])(?:bay\s*04|final_v[678]|lever6_master\.blend)(?![a-z0-9])|"
    r"\bhighveld\b|\bclean_v6_master\b|\broof_finisheddeck\b|\bcargo_lot19\b)",
    re.IGNORECASE,
)

# Versioned playbook dump filenames that signal lazy accumulation instead of editing the canonical doc
DUMP_FILENAME_PATTERN = re.compile(
    r"(^|[_\-])(v\d+|old|backup|bak|draft|scratch|notes|lessons_r\d+|round\d+)\.md$",
    re.IGNORECASE,
)

JUNK_FILE_PATTERN = re.compile(r"(\.(bak|tmp|orig|pyc|pyo|swp)$|(^|/)__pycache__(/|$))", re.IGNORECASE)
LINK_PATTERN = re.compile(r"(?<!!)\[[^\]]+\]\(([^)#\s]+)\)")
IMG_LINK_PATTERN = re.compile(r"!\[[^\]]*\]\(([^)#\s]+)\)")

# Single-source-of-truth guard: model slugs & routing codenames belong in AGENTS.md / overrides / harness-defaults.json, not skills
SKILL_MODEL_ALLOW_TOKEN = "lint-allow: model-routing"
SKILL_MODEL_SLUG_PATTERN = re.compile(
    r"(?<![A-Za-z0-9._/-])("
    r"openai-codex/[a-z0-9._-]+"
    r"|gpt-[0-9]+(?:\.[0-9]+)?(?:-[a-z0-9.-]+)?"
    r"|gemini-[0-9]+(?:\.[0-9]+)?(?:-[a-z0-9.-]+)?"
    r"|gemini-pro-[a-z0-9.-]+"
    r"|claude-(?:opus|sonnet|haiku|fable)(?:-[0-9.a-z-]+)?"
    r")(?![A-Za-z0-9._-])",
    re.IGNORECASE,
)
# Case-sensitive so lowercase domain words (e.g. `.opus` audio codec, `neon` sign lighting) never false-positive
SKILL_MODEL_NAME_PATTERN = re.compile(
    r"(?<![./\w])("
    r"Claude\s+(?:Opus|Sonnet|Haiku|Fable)"
    r"|Gemini\s+(?:Neon|Carbon|Argon|Hydrogen|Pro|Flash)"
    r"|Astra|Neon|Opus|Sonnet|Haiku|Fable"
    r")\b"
)

# Agents copy the punctuation they read, so no authored rule or skill doc may contain em dashes in prose
EM_DASH = "\u2014"
# Rendered from capabilities-ledger.json and parity-checked against it, so they are not authored prose
GENERATED_MDS = frozenset({
    "skills/agent-loop/references/CAPABILITIES.md",
    "skills/agent-loop/references/ROUTING.md",
})
# A backtick fence's info string cannot contain backticks (otherwise the line is an inline code span)
FENCE_PATTERN = re.compile(r"\s*(`{3,}(?=[^`]*$)|~{3,})(.*)$")
INLINE_CODE_PATTERN = re.compile(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)")


def _invalid_json_constant(token: str) -> None:
    raise ValueError(f"invalid JSON constant: {token}")


def _third_party_skill(path: Path, skills_root: Path) -> bool:
    parts = path.relative_to(skills_root).parts
    return len(parts) > 1 and parts[0].startswith("gsd-")


def _example_strings(text: str):
    """Validate first, then decode every key/value token at any depth with its source line."""
    decoder = json.JSONDecoder(parse_constant=_invalid_json_constant)
    decoder.decode(text)
    # A valid JSON string cannot span lines. Token scanning also preserves duplicate keys.
    for number, line in enumerate(text.split("\n"), 1):
        pos = 0
        while (start := line.find('"', pos)) != -1:
            value, pos = decoder.raw_decode(line, start)
            yield number, value


def _scan_fences(text: str) -> tuple[str, list[int]]:
    """Blank fenced code blocks (line numbers stay accurate) and list the opener lines of unclosed fences.

    As in CommonMark, a closer repeats the opener's character at least as many times and has no info string.
    A same-or-longer fence *with* an info string inside an open block means the outer closer is missing
    (or the outer fence needs more characters), so the outer opener is reported instead of guessing.
    """
    out: list[str] = []
    unclosed: list[int] = []
    fence = ""
    opened_at = 0
    for idx, line in enumerate(text.splitlines(), 1):
        m = FENCE_PATTERN.match(line)
        if not fence:
            if m:
                fence, opened_at = m.group(1), idx
            out.append("" if m else line)
            continue
        out.append("")
        if m and m.group(1).startswith(fence):
            if m.group(2).strip():
                unclosed.append(opened_at)
                fence, opened_at = m.group(1), idx
            else:
                fence = ""
    if fence:
        unclosed.append(opened_at)
    return "\n".join(out), unclosed


def _strip_fenced_code(text: str) -> str:
    return _scan_fences(text)[0]


def _strip_yaml_inline_comment(val: str) -> str:
    """Strip a YAML comment (# at start or preceded by whitespace) from an unquoted scalar line."""
    return re.sub(r"(?:^|\s+)#.*$", "", val).rstrip()


def _unquote_yaml_scalar(val: str) -> str:
    """Parse a YAML scalar: respect matching quotes, strip inline comments only outside quotes."""
    s = val.strip()
    if not s:
        return ""
    if s[0] == "'":
        m = re.match(r"^'((?:[^']|'')*)'(?:\s+#.*)?$", s)
        if m:
            return m.group(1).replace("''", "'")
    elif s[0] == '"':
        m = re.match(r'^"((?:[^"\\]|\\.)*)"(?:\s+#.*)?$', s)
        if m:
            return re.sub(r'\\(["\\])', r"\1", m.group(1))
    return _strip_yaml_inline_comment(s)


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """Parse minimal YAML frontmatter (name + single/folded/quoted description) without external YAML deps."""
    m = re.match(r"\A---\r?\n(.*?)\r?\n---\r?\n?(.*)\Z", text, re.DOTALL)
    if not m:
        return {}, text
    fm_raw, body = m.group(1), m.group(2)
    meta: dict[str, str] = {}
    cur_key: str | None = None
    cur_lines: list[str] = []
    cur_is_block = False
    cur_quote: str | None = None

    def _flush() -> None:
        nonlocal cur_key, cur_lines, cur_is_block, cur_quote
        if cur_key is not None:
            joined = " ".join(x.strip() for x in cur_lines if x.strip()).strip()
            meta[cur_key] = joined if cur_is_block else _unquote_yaml_scalar(joined)
        cur_key, cur_lines, cur_is_block, cur_quote = None, [], False, None

    for line in fm_raw.splitlines():
        if re.match(r"^[A-Za-z0-9_-]+\s*:", line):
            _flush()
            k, v = line.split(":", 1)
            cur_key = k.strip()
            vs = v.strip()
            if re.match(r"^[>|][+-]?(?:\s+#.*)?$", vs):
                cur_is_block = True
            elif vs.startswith(("'", '"')):
                cur_quote = vs[0]
                cur_lines.append(vs)
            else:
                cleaned = _strip_yaml_inline_comment(vs)
                if cleaned:
                    cur_lines.append(cleaned)
        elif cur_key is not None and (line.startswith(" ") or line.startswith("\t")):
            stripped = line.strip()
            if not stripped:
                continue
            if cur_is_block or cur_quote is not None:
                cur_lines.append(stripped)
            elif not cur_lines and stripped.startswith(("'", '"')):
                cur_quote = stripped[0]
                cur_lines.append(stripped)
            else:
                cleaned = _strip_yaml_inline_comment(stripped)
                if cleaned:
                    cur_lines.append(cleaned)
    _flush()
    return meta, body


def _add(bucket: list[dict[str, str]], check: str, path: str, msg: str, fix: str) -> None:
    bucket.append({"check": check, "path": path, "message": msg, "fix": fix})


def _check_markdown_links(
    md_path: Path,
    repo: Path,
    blockers: list[dict[str, str]],
) -> None:
    rel = md_path.relative_to(repo).as_posix()
    clean = _strip_fenced_code(md_path.read_text(encoding="utf-8", errors="ignore"))
    for idx, line in enumerate(clean.splitlines(), 1):
        # Skip inline code spans before matching links
        line_nc = re.sub(r"`[^`]*`", "", line)
        for pat in (LINK_PATTERN, IMG_LINK_PATTERN):
            for m in pat.finditer(line_nc):
                tgt = m.group(1).strip()
                if not tgt or tgt.startswith(("http://", "https://", "file://", "mailto:", "conversation://", "t3-thread://", "#")):
                    continue
                if any(ch in tgt for ch in ("<", ">", "*", "$")):
                    continue
                cand = (md_path.parent / tgt).resolve()
                if not cand.exists():
                    _add(
                        blockers,
                        "links",
                        f"{rel}:{idx}",
                        f"broken relative link -> {tgt}",
                        "fix target path or remove dead link",
                    )


def _check_em_dashes(text: str, rel: str, blockers: list[dict[str, str]]) -> None:
    """Block literal em dashes outside code, plus any unclosed fence that would exempt prose from the check."""
    clean, unclosed = _scan_fences(text)
    for idx in unclosed:
        _add(
            blockers,
            "code-fence",
            f"{rel}:{idx}",
            "unclosed code fence hides the text after it from prose checks",
            "close the fence, or give an outer fence more characters than the fences nested in it",
        )
    for idx, line in enumerate(clean.splitlines(), 1):
        if EM_DASH in INLINE_CODE_PATTERN.sub("", line):
            _add(
                blockers,
                "em-dash",
                f"{rel}:{idx}",
                "literal em dash (U+2014) in prose",
                "use a comma, period, parentheses, or colon (or put a required literal in a code span)",
            )


def lint_repo(repo_root: Path | str) -> dict[str, Any]:
    repo = Path(repo_root).resolve()
    blockers: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    stats: dict[str, Any] = {"skills_checked": 0, "py_checked": 0, "md_checked": 0}

    # 1. Always-loaded global context budgets (AGENTS.md + overrides/*.md)
    agents_md = repo / "AGENTS.md"
    agents_bytes = 0
    if not agents_md.is_file():
        _add(blockers, "budget", "AGENTS.md", "missing AGENTS.md", "restore AGENTS.md at repo root")
    else:
        raw = agents_md.read_text(encoding="utf-8")
        b_len = len(raw.encode("utf-8"))
        n_lines = len(raw.splitlines())
        agents_bytes = b_len
        stats["agents_md_bytes"] = b_len
        stats["agents_md_lines"] = n_lines
        if b_len > BUDGETS["agents_md_max_bytes"] or n_lines > BUDGETS["agents_md_max_lines"]:
            _add(
                blockers,
                "budget",
                "AGENTS.md",
                f"exceeds always-loaded budget ({b_len} B / {n_lines} lines; max {BUDGETS['agents_md_max_bytes']} B / {BUDGETS['agents_md_max_lines']} lines)",
                "trim redundant prose or move domain-specific rules into a skill",
            )
        elif b_len > int(BUDGETS["agents_md_max_bytes"] * 0.90):
            _add(warnings, "budget", "AGENTS.md", f"approaching budget ({b_len}/{BUDGETS['agents_md_max_bytes']} B)", "keep AGENTS.md concise")
        _check_markdown_links(agents_md, repo, blockers)
        _check_em_dashes(raw, "AGENTS.md", blockers)

    ov_dir = repo / "overrides"
    override_bytes: dict[str, int] = {}
    if ov_dir.is_dir():
        for ov in sorted(ov_dir.glob("*.md")):
            rel = ov.relative_to(repo).as_posix()
            raw = ov.read_text(encoding="utf-8")
            b_len, n_lines = len(raw.encode("utf-8")), len(raw.splitlines())
            override_bytes[ov.stem] = b_len
            if b_len > BUDGETS["override_max_bytes"] or n_lines > BUDGETS["override_max_lines"]:
                _add(
                    blockers,
                    "budget",
                    rel,
                    f"override exceeds budget ({b_len} B / {n_lines} lines; max {BUDGETS['override_max_bytes']} B / {BUDGETS['override_max_lines']} lines)",
                    "trim harness override or move reusable logic into a skill",
                )
            _check_em_dashes(raw, rel, blockers)
    stats["max_override_bytes"] = max(override_bytes.values(), default=0)

    # 2 & 3. Skills frontmatter, size budgets, sprawl warnings, anti-playbook-accumulation, orphan refs, links
    desc_bytes_by_root: dict[str, dict[str, int]] = {"skills": {}, "skills-codex": {}, "skills-antigravity": {}}
    for skill_root_name in ("skills", "skills-codex", "skills-antigravity"):
        sroot = repo / skill_root_name
        if not sroot.is_dir():
            continue
        for sdir in sorted(p for p in sroot.iterdir() if p.is_dir() and not p.name.startswith(".")):
            # Skip gitignored local third-party skills like skills/gsd-*
            if sdir.name.startswith("gsd-"):
                continue
            stats["skills_checked"] += 1
            srel = sdir.relative_to(repo).as_posix()
            sk_md = sdir / "SKILL.md"
            if not sk_md.is_file():
                _add(blockers, "skill-schema", srel, "missing SKILL.md", "add SKILL.md with YAML frontmatter or remove empty skill folder")
                continue

            raw = sk_md.read_text(encoding="utf-8")
            fm, _body = _parse_frontmatter(raw)
            sk_name = fm.get("name", "")
            sk_desc = fm.get("description", "")
            desc_bytes_by_root[skill_root_name][sdir.name.lower()] = len(sk_desc.encode("utf-8"))
            if sk_name != sdir.name:
                _add(
                    blockers,
                    "skill-schema",
                    f"{srel}/SKILL.md",
                    f"frontmatter name {sk_name!r} != folder name {sdir.name!r}",
                    f"set 'name: {sdir.name}' in YAML frontmatter",
                )
            if not sk_desc:
                _add(blockers, "skill-schema", f"{srel}/SKILL.md", "missing frontmatter description", "add a concise 1-2 sentence description")
            elif len(sk_desc) > BUDGETS["skill_desc_max_chars"]:
                _add(
                    blockers,
                    "budget",
                    f"{srel}/SKILL.md",
                    f"frontmatter description too long ({len(sk_desc)} chars > {BUDGETS['skill_desc_max_chars']})",
                    "tighten frontmatter description (loaded on every turn)",
                )
            elif len(sk_desc) > BUDGETS["skill_desc_warn_chars"]:
                _add(warnings, "budget", f"{srel}/SKILL.md", f"frontmatter description is verbose ({len(sk_desc)} chars)", "consider tightening under 450 chars")

            b_len = len(raw.encode("utf-8"))
            n_lines = len(raw.splitlines())
            if b_len > BUDGETS["skill_md_max_bytes"] or n_lines > BUDGETS["skill_md_max_lines"]:
                _add(
                    blockers,
                    "budget",
                    f"{srel}/SKILL.md",
                    f"SKILL.md exceeds budget ({b_len} B / {n_lines} lines; max {BUDGETS['skill_md_max_bytes']} B / {BUDGETS['skill_md_max_lines']} lines)",
                    "trim prose bloat or split deep reference material into a linked reference file",
                )

            skill_files = [
                p
                for p in sdir.rglob("*")
                if p.is_file() and "__pycache__" not in p.parts and p.suffix.lower() not in (".pyc", ".pyo")
            ]
            skill_total_bytes = sum(p.stat().st_size for p in skill_files)
            if (
                len(skill_files) > BUDGETS["skill_sprawl_warn_files"]
                or skill_total_bytes > BUDGETS["skill_sprawl_warn_bytes"]
            ):
                _add(
                    warnings,
                    "skill-sprawl",
                    srel,
                    f"sprawl review candidate ({len(skill_files)} files / {skill_total_bytes:,} B; warn >{BUDGETS['skill_sprawl_warn_files']} files or >{BUDGETS['skill_sprawl_warn_bytes']:,} B)",
                    "periodically audit for dead scripts/references without breaking verified workflows",
                )

            all_md = [sk_md] + sorted(p for p in sdir.rglob("*.md") if p != sk_md)
            ref_dir = sdir / "references"
            if ref_dir.is_dir():
                ref_mds = sorted(ref_dir.glob("*.md"))
                authored_refs = [p for p in ref_mds if p.name not in ("CAPABILITIES.md", "ROUTING.md")]
                if len(authored_refs) > BUDGETS["skill_max_ref_files"]:
                    _add(
                        blockers,
                        "playbook-bloat",
                        f"{srel}/references",
                        f"{len(authored_refs)} reference docs (max {BUDGETS['skill_max_ref_files']})",
                        "consolidate overlapping playbooks instead of appending new reference files",
                    )
                for rf in ref_mds:
                    rrel = rf.relative_to(repo).as_posix()
                    if DUMP_FILENAME_PATTERN.search(rf.name):
                        _add(
                            blockers,
                            "playbook-bloat",
                            rrel,
                            f"versioned/dump playbook filename '{rf.name}'",
                            "merge lessons into the canonical reference doc instead of accumulating versioned files",
                        )
                    if rf.name not in ("CAPABILITIES.md", "ROUTING.md"):
                        rb = rf.stat().st_size
                        if rb > BUDGETS["ref_md_max_bytes"]:
                            _add(
                                blockers,
                                "budget",
                                rrel,
                                f"reference doc exceeds {BUDGETS['ref_md_max_bytes']} B ({rb} B)",
                                "trim redundant prose or move structured data into JSON/scripts",
                            )
                    # Orphan reference check: filename must appear in at least one other markdown file in this skill
                    others_txt = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in all_md if p != rf)
                    if rf.name not in others_txt:
                        _add(
                            blockers,
                            "orphan-doc",
                            rrel,
                            f"orphaned reference '{rf.name}' is never linked from {sdir.name}/SKILL.md or sibling docs",
                            "link it where needed or delete the dead reference file",
                        )

            for md in all_md:
                stats["md_checked"] += 1
                _check_markdown_links(md, repo, blockers)
                md_rel = md.relative_to(repo).as_posix()
                if md_rel not in GENERATED_MDS:
                    # The raw text includes SKILL.md frontmatter, so descriptions are covered too
                    _check_em_dashes(md.read_text(encoding="utf-8", errors="ignore"), md_rel, blockers)

    # Total always-loaded system-prompt footprint across harnesses (merge overlays by skill name to match setup-links.ps1)
    harness_desc_totals: dict[str, int] = {"base": sum(desc_bytes_by_root["skills"].values())}
    harness_totals: dict[str, int] = {"base": agents_bytes + harness_desc_totals["base"]}
    for harness in sorted(set(override_bytes) | {"codex", "antigravity"}):
        overlay = desc_bytes_by_root.get(f"skills-{harness}", {})
        if harness in override_bytes or overlay:
            merged_descs = dict(desc_bytes_by_root["skills"])
            merged_descs.update(overlay)
            h_desc_bytes = sum(merged_descs.values())
            harness_desc_totals[harness] = h_desc_bytes
            harness_totals[harness] = agents_bytes + override_bytes.get(harness, 0) + h_desc_bytes
    worst_harness, worst_always_loaded = max(harness_totals.items(), key=lambda kv: kv[1])
    stats["skill_desc_total_bytes"] = harness_desc_totals[worst_harness]
    stats["always_loaded_harness"] = worst_harness
    stats["always_loaded_bytes"] = worst_always_loaded
    always_loaded_label = (
        f"AGENTS.md+overrides/{worst_harness}.md+skills" if worst_harness in override_bytes else "AGENTS.md+skills"
    )
    if worst_always_loaded > BUDGETS["always_loaded_max_bytes"]:
        _add(
            blockers,
            "always-loaded-budget",
            always_loaded_label,
            f"total always-loaded prompt exceeds budget ({worst_always_loaded:,} B > {BUDGETS['always_loaded_max_bytes']:,} B; "
            f"AGENTS.md={agents_bytes:,} B, override={override_bytes.get(worst_harness, 0):,} B, "
            f"skill_descs={harness_desc_totals[worst_harness]:,} B)",
            "trim AGENTS.md, tighten skill descriptions, or consolidate overlapping skills",
        )
    elif worst_always_loaded > BUDGETS["always_loaded_warn_bytes"]:
        _add(
            warnings,
            "always-loaded-budget",
            always_loaded_label,
            f"total always-loaded prompt approaching budget ({worst_always_loaded:,}/{BUDGETS['always_loaded_max_bytes']:,} B)",
            "keep AGENTS.md and skill descriptions razor-thin",
        )

    # 4. Reusable docs and examples only, not historical probe ledgers.
    scan_examples: list[Path] = []
    scan_mds: list[Path] = []
    if agents_md.is_file():
        scan_mds.append(agents_md)
    if ov_dir.is_dir():
        scan_mds.extend(sorted(ov_dir.glob("*.md")))
    for sroot_name in ("skills", "skills-codex", "skills-antigravity"):
        sroot = repo / sroot_name
        if sroot.is_dir():
            scan_examples.extend(
                p for p in sorted(sroot.rglob("*.example.json"))
                if not _third_party_skill(p, sroot)
            )
            for md in sorted(sroot.rglob("*.md")):
                if md.name in ("CAPABILITIES.md", "ROUTING.md"):
                    continue
                if _third_party_skill(md, sroot):
                    continue
                scan_mds.append(md)

    for doc in scan_mds + scan_examples:
        rel = doc.relative_to(repo).as_posix()
        if doc.suffix.lower() == ".json":
            try:
                lines = list(_example_strings(doc.read_text(encoding="utf-8")))
            except (ValueError, RecursionError) as exc:
                _add(blockers, "invalid-json", rel, f"invalid JSON example: {exc}", "fix the example JSON")
                continue
        else:
            lines = enumerate(doc.read_text(encoding="utf-8", errors="ignore").splitlines(), 1)
        for idx, line in lines:
            m = LEAK_PATTERN.search(line)
            if m:
                _add(
                    blockers,
                    "project-leak",
                    f"{rel}:{idx}",
                    f"project-specific or scratch leak matched '{m.group(0)}'",
                    "generalize the rule to be scene/project-agnostic and remove private scratch paths",
                )

    # 5. Capabilities ledger freshness & deterministic ROUTING.md / CAPABILITIES.md parity
    cp_script = repo / "skills/agent-loop/scripts/capability_probe.py"
    ledger_p = repo / "skills/agent-loop/references/capabilities-ledger.json"
    cap_md = repo / "skills/agent-loop/references/CAPABILITIES.md"
    routing_md = repo / "skills/agent-loop/references/ROUTING.md"
    if cp_script.is_file() and ledger_p.is_file():
        sys_added = False
        sp = str(cp_script.parent)
        if sp not in sys.path:
            sys.path.insert(0, sp)
            sys_added = True
        try:
            import capability_probe as cp  # type: ignore

            ledger = cp.load_ledger(ledger_p)
            stale_rep = cp.check_staleness(ledger)
            stats["ledger_active_probes"] = stale_rep["total_active"]
            stats["ledger_archived_probes"] = stale_rep["archived_count"]
            if stale_rep["stale_count"] > 0:
                stale_ids = ", ".join(s["probe_id"] for s in stale_rep["stale"])
                _add(
                    blockers,
                    "ledger-stale",
                    "skills/agent-loop/references/capabilities-ledger.json",
                    f"{stale_rep['stale_count']} stale active probe(s): {stale_ids}",
                    "re-verify or archive stale probes via capability_probe.py and re-render ROUTING.md",
                )
            if cap_md.is_file():
                expected_cap = cp.render_markdown(ledger).replace("\r\n", "\n")
                actual_cap = cap_md.read_text(encoding="utf-8").replace("\r\n", "\n")
                if actual_cap != expected_cap:
                    _add(
                        blockers,
                        "ledger-drift",
                        "skills/agent-loop/references/CAPABILITIES.md",
                        "CAPABILITIES.md is out of sync with capabilities-ledger.json",
                        "run capability_probe.py render-md --render-routing to regenerate",
                    )
            if routing_md.is_file():
                expected_rt = cp.render_routing_markdown(ledger).replace("\r\n", "\n")
                actual_rt = routing_md.read_text(encoding="utf-8").replace("\r\n", "\n")
                if actual_rt != expected_rt:
                    _add(
                        blockers,
                        "ledger-drift",
                        "skills/agent-loop/references/ROUTING.md",
                        "ROUTING.md is out of sync with capabilities-ledger.json",
                        "run capability_probe.py render-md --render-routing to regenerate",
                    )
        except Exception as exc:
            _add(blockers, "ledger-invalid", "skills/agent-loop/references/capabilities-ledger.json", str(exc), "fix JSON/schema error")
        finally:
            if sys_added and sp in sys.path:
                sys.path.remove(sp)

    # 6. Tracked junk & oversized file guard (via git ls-files when inside a git repo, else walk)
    tracked_files: list[Path] = []
    if (repo / ".git").exists():
        proc = subprocess.run(["git", "-C", str(repo), "ls-files"], capture_output=True, text=True)
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                if not line.strip():
                    continue
                p = repo / line.strip()
                if p.is_file():
                    tracked_files.append(p)
    if not tracked_files:
        for p in repo.rglob("*"):
            if p.is_file() and ".git" not in p.parts and ".evals" not in p.parts:
                tracked_files.append(p)

    for p in tracked_files:
        rel = p.relative_to(repo).as_posix()
        if JUNK_FILE_PATTERN.search(rel):
            _add(blockers, "junk-file", rel, "tracked temporary/cache/backup file", "remove from git index and delete")
        sz = p.stat().st_size
        if sz > BUDGETS["max_tracked_file_bytes"]:
            _add(
                blockers,
                "oversized-file",
                rel,
                f"tracked file is {sz:,} B (max {BUDGETS['max_tracked_file_bytes']:,} B)",
                "keep binaries/datasets out of agent-sync or trim script bloat",
            )

    # 7. Python syntax check across tools/, tests/, and skills/
    py_roots = [repo / d for d in ("tools", "tests", "skills", "skills-codex", "skills-antigravity") if (repo / d).is_dir()]
    for root in py_roots:
        for pyf in sorted(root.rglob("*.py")):
            if "__pycache__" in pyf.parts or (
                root.name in ("skills", "skills-codex", "skills-antigravity") and _third_party_skill(pyf, root)
            ):
                continue
            stats["py_checked"] += 1
            try:
                ast.parse(pyf.read_text(encoding="utf-8-sig"), filename=str(pyf))
            except SyntaxError as exc:
                rel = pyf.relative_to(repo).as_posix()
                _add(blockers, "py-syntax", f"{rel}:{exc.lineno}", f"SyntaxError: {exc.msg}", "fix Python syntax error")

    # 8. Model defaults, stale-slug parity, and skill model-agnostic guard
    hd_path = repo / "harness-defaults.json"
    active_model_slugs: set[str] = set()
    if hd_path.is_file() and agents_md.is_file():
        try:
            hd = json.loads(hd_path.read_text(encoding="utf-8"))
        except Exception as exc:
            _add(blockers, "model-drift", "harness-defaults.json", f"invalid JSON: {exc}", "fix JSON syntax")
            hd = None
        if isinstance(hd, dict):
            agents_txt = agents_md.read_text(encoding="utf-8")
            m_astra = re.search(r"`openai-codex/([a-z0-9._-]+)`", agents_txt)
            canonical_astra = m_astra.group(1) if m_astra else None
            pi_cfg = hd.get("pi") if isinstance(hd.get("pi"), dict) else {}
            codex_cfg = hd.get("codex") if isinstance(hd.get("codex"), dict) else {}
            t3_settings = (hd.get("t3") or {}).get("settings") if isinstance(hd.get("t3"), dict) else {}
            prefs = t3_settings.get("providerModelPreferences") if isinstance(t3_settings, dict) else {}

            if canonical_astra:
                active_model_slugs.add(canonical_astra)
                active_model_slugs.add(f"openai-codex/{canonical_astra}")
                pi_model = str(pi_cfg.get("defaultModel", "")).split("/")[-1]
                if pi_model and pi_model != canonical_astra:
                    _add(
                        blockers,
                        "model-drift",
                        "harness-defaults.json",
                        f"pi.defaultModel {pi_cfg.get('defaultModel')!r} != canonical AGENTS.md model {canonical_astra!r}",
                        f"update pi.defaultModel to {canonical_astra!r} and re-run setup-links.ps1",
                    )
                codex_model = str(codex_cfg.get("model", "")).split("/")[-1]
                if codex_model and codex_model != canonical_astra:
                    _add(
                        blockers,
                        "model-drift",
                        "harness-defaults.json",
                        f"codex.model {codex_cfg.get('model')!r} != canonical AGENTS.md model {canonical_astra!r}",
                        f"update codex.model to {canonical_astra!r} and re-run setup-links.ps1",
                    )

            hidden_by_provider: dict[str, set[str]] = {}
            all_hidden_slugs: set[str] = set()
            if isinstance(prefs, dict):
                for prov, pval in prefs.items():
                    if isinstance(pval, dict) and isinstance(pval.get("hiddenModels"), list):
                        norm_set: set[str] = set()
                        for raw_slug in pval["hiddenModels"]:
                            if isinstance(raw_slug, str) and raw_slug.strip():
                                s = raw_slug.strip()
                                norm_set.add(s)
                                norm_set.add(s.split("/")[-1])
                                all_hidden_slugs.add(s)
                                all_hidden_slugs.add(s.split("/")[-1])
                        hidden_by_provider[prov] = norm_set

            active_defaults: list[tuple[str, str, str]] = []
            if isinstance(pi_cfg.get("defaultModel"), str) and pi_cfg["defaultModel"].strip():
                active_defaults.append(("pi", "pi.defaultModel", pi_cfg["defaultModel"].strip()))
            if isinstance(codex_cfg.get("model"), str) and codex_cfg["model"].strip():
                active_defaults.append(("codex", "codex.model", codex_cfg["model"].strip()))
            t3_def = t3_settings.get("defaultModelSelection") if isinstance(t3_settings, dict) else None
            if isinstance(t3_def, dict) and isinstance(t3_def.get("instanceId"), str) and isinstance(t3_def.get("model"), str):
                active_defaults.append((t3_def["instanceId"], "t3.settings.defaultModelSelection.model", t3_def["model"].strip()))

            for prov, field_name, slug in active_defaults:
                if len(slug) >= 5:
                    active_model_slugs.add(slug)
                    active_model_slugs.add(slug.split("/")[-1])
                hidden = hidden_by_provider.get(prov, set())
                if slug in hidden or slug.split("/")[-1] in hidden:
                    _add(
                        blockers,
                        "model-drift",
                        "harness-defaults.json",
                        f"{field_name} ({slug!r}) is listed in providerModelPreferences.{prov}.hiddenModels",
                        "bump the active default to the current flagship model or unhide it",
                    )

            # Ban hidden/deprecated model slugs from drifting into active rules/skills (non-ledger markdown)
            stale_slugs = sorted((s for s in all_hidden_slugs if len(s) >= 6), key=len, reverse=True)
            if stale_slugs:
                stale_pat = re.compile(r"(?<![A-Za-z0-9._/-])(" + "|".join(re.escape(s) for s in stale_slugs) + r")(?![A-Za-z0-9._-])")
                for md in scan_mds:
                    rel = md.relative_to(repo).as_posix()
                    clean = _strip_fenced_code(md.read_text(encoding="utf-8", errors="ignore"))
                    for idx, line in enumerate(clean.splitlines(), 1):
                        m = stale_pat.search(line)
                        if m:
                            _add(
                                blockers,
                                "model-drift",
                                f"{rel}:{idx}",
                                f"stale/hidden model slug {m.group(1)!r} referenced in active doc",
                                "update to current AGENTS.md canonical slug or defer to AGENTS.md",
                            )

    # 9. Keep skills model-agnostic: model slugs and routing codenames live in AGENTS.md / overrides / harness-defaults.json
    skill_mds = [
        md for md in scan_mds
        if md.relative_to(repo).parts and md.relative_to(repo).parts[0] in ("skills", "skills-codex", "skills-antigravity")
    ]
    dynamic_slug_pat = None
    dyn_slugs = sorted((s for s in active_model_slugs if len(s) >= 5), key=len, reverse=True)
    if dyn_slugs:
        dynamic_slug_pat = re.compile(
            r"(?<![A-Za-z0-9._/-])(" + "|".join(re.escape(s) for s in dyn_slugs) + r")(?![A-Za-z0-9._-])",
            re.IGNORECASE,
        )
    for md in skill_mds:
        rel = md.relative_to(repo).as_posix()
        clean_lines = _strip_fenced_code(md.read_text(encoding="utf-8", errors="ignore")).splitlines()
        for idx, line in enumerate(clean_lines, 1):
            prev_line = clean_lines[idx - 2] if idx >= 2 else ""
            if SKILL_MODEL_ALLOW_TOKEN in line or SKILL_MODEL_ALLOW_TOKEN in prev_line:
                continue
            hit: str | None = None
            for pat in (SKILL_MODEL_SLUG_PATTERN, dynamic_slug_pat, SKILL_MODEL_NAME_PATTERN):
                if pat is None:
                    continue
                m = pat.search(line)
                if m:
                    hit = m.group(1)
                    break
            if hit:
                _add(
                    blockers,
                    "skill-model-routing",
                    f"{rel}:{idx}",
                    f"model preference/slug {hit!r} hardcoded inside skill (model routing belongs in AGENTS.md)",
                    f"defer to AGENTS.md routing or describe the required capability/policy without naming a model (or add <!-- {SKILL_MODEL_ALLOW_TOKEN} --> for a rare exception)",
                )

    return {
        "schema": "agent-sync-lint/v1",
        "repo": str(repo),
        "passed": len(blockers) == 0,
        "blocking_count": len(blockers),
        "warning_count": len(warnings),
        "blockers": blockers,
        "warnings": warnings,
        "stats": stats,
    }


def install_pre_commit_hook(repo: Path) -> Path:
    hooks_dir = repo / ".git" / "hooks"
    if not hooks_dir.is_dir():
        raise RuntimeError(f"Git hooks directory not found: {hooks_dir}")
    hook_path = hooks_dir / "pre-commit"
    hook_body = (
        "#!/bin/sh\n"
        "# Installed by agent-sync/tools/lint_agent_sync.py\n"
        "REPO_ROOT=\"$(git rev-parse --show-toplevel)\"\n"
        "if command -v python >/dev/null 2>&1; then\n"
        "  PY=python\n"
        "elif command -v python3 >/dev/null 2>&1; then\n"
        "  PY=python3\n"
        "else\n"
        "  echo 'agent-sync pre-commit: python not found' >&2\n"
        "  exit 1\n"
        "fi\n"
        "\"$PY\" -B \"$REPO_ROOT/tools/lint_agent_sync.py\" --repo \"$REPO_ROOT\" --strict\n"
    )
    hook_path.write_text(hook_body, encoding="utf-8", newline="\n")
    try:
        os.chmod(hook_path, 0o755)
    except OSError:
        pass
    return hook_path


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Anti-bloat, coherence, and hygiene linter for agent-sync.")
    p.add_argument("--repo", default=str(Path(__file__).resolve().parent.parent), help="Path to agent-sync repository root.")
    p.add_argument("--strict", action="store_true", help="Exit 1 on any blocking violation.")
    p.add_argument("--json", action="store_true", help="Print full JSON report.")
    p.add_argument("--install-hook", action="store_true", help="Install/refresh .git/hooks/pre-commit running this linter.")
    args = p.parse_args(argv)

    repo = Path(args.repo).resolve()
    if args.install_hook:
        hp = install_pre_commit_hook(repo)
        if not args.json:
            print(f"Installed pre-commit hook: {hp}")

    report = lint_repo(repo)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for b in report["blockers"]:
            print(f"BLOCK [{b['check']}] {b['path']}: {b['message']} -> {b['fix']}")
        for w in report["warnings"]:
            print(f"WARN  [{w['check']}] {w['path']}: {w['message']}")
        st = report["stats"]
        status = "PASS" if report["passed"] else f"FAIL ({report['blocking_count']} blockers)"
        print(
            f"AGENT-SYNC LINT {status} "
            f"(skills={st['skills_checked']}, md={st['md_checked']}, py={st['py_checked']}, "
            f"always_loaded={st['always_loaded_bytes']}/{BUDGETS['always_loaded_max_bytes']}B, warnings={report['warning_count']})"
        )
    return 1 if (args.strict and not report["passed"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
