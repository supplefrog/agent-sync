"""Unit & negative-control tests for tools/lint_agent_sync.py."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import lint_agent_sync as las  # noqa: E402


def _make_clean_repo(root: Path) -> None:
    (root / "models.json").write_bytes((REPO_ROOT / "models.json").read_bytes())
    (root / "AGENTS.md").write_text("# Shared Agent Rules\n\nKeep it lean.\n", encoding="utf-8")
    (root / "overrides").mkdir()
    (root / "overrides" / "codex.md").write_text("# Codex\n\nVerify builds.\n", encoding="utf-8")
    sk = root / "skills" / "demo-skill"
    (sk / "references").mkdir(parents=True)
    (sk / "SKILL.md").write_text(
        "---\nname: demo-skill\ndescription: Concise demo skill description.\n---\n\n"
        "# Demo Skill\n\nSee [guide](references/guide.md).\n",
        encoding="utf-8",
    )
    (sk / "references" / "guide.md").write_text("# Guide\n\nClean reusable reference.\n", encoding="utf-8")
    (root / "tools").mkdir()
    (root / "tools" / "ok.py").write_text("x = 1 + 1\n", encoding="utf-8")


class LintAgentSyncTests(unittest.TestCase):
    def test_live_agent_sync_repo_passes_cleanly(self) -> None:
        rep = las.lint_repo(REPO_ROOT)
        self.assertTrue(rep["passed"], f"Live agent-sync lint failed: {rep['blockers']}")
        self.assertEqual(rep["blocking_count"], 0)

    def test_catches_context_budget_bloat_and_verbose_description(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_clean_repo(root)
            (root / "AGENTS.md").write_text("# Rules\n" + ("word " * 2600), encoding="utf-8")
            (root / "skills" / "demo-skill" / "SKILL.md").write_text(
                "---\nname: demo-skill\ndescription: " + ("verbose " * 80) + "\n---\n# Demo\n",
                encoding="utf-8",
            )
            rep = las.lint_repo(root)
            self.assertFalse(rep["passed"])
            checks = {(b["check"], b["path"]) for b in rep["blockers"]}
            self.assertIn(("budget", "AGENTS.md"), checks)
            self.assertIn(("budget", "skills/demo-skill/SKILL.md"), checks)

    def test_catches_playbook_accumulation_orphans_dumps_and_broken_links(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_clean_repo(root)
            ref_dir = root / "skills" / "demo-skill" / "references"
            (ref_dir / "lessons_v3.md").write_text("# Dump\n", encoding="utf-8")
            (root / "skills" / "demo-skill" / "SKILL.md").write_text(
                "---\nname: demo-skill\ndescription: Demo.\n---\n\n"
                "See [guide](references/guide.md) and [missing](references/nope.md).\n",
                encoding="utf-8",
            )
            rep = las.lint_repo(root)
            self.assertFalse(rep["passed"])
            kinds = {b["check"] for b in rep["blockers"]}
            self.assertIn("playbook-bloat", kinds)
            self.assertIn("orphan-doc", kinds)
            self.assertIn("links", kinds)

    def test_catches_project_leaks_junk_files_and_broken_python_syntax(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_clean_repo(root)
            (root / "skills" / "demo-skill" / "references" / "guide.md").write_text(
                "# Guide\nUse C:\\Users\\E\\.t3\\scratch\\bay 04\\final_v8.\n",
                encoding="utf-8",
            )
            (root / "skills" / "demo-skill" / "notes.bak").write_text("junk", encoding="utf-8")
            (root / "tools" / "broken.py").write_text("def oops(:\n    pass\n", encoding="utf-8")
            rep = las.lint_repo(root)
            self.assertFalse(rep["passed"])
            kinds = {b["check"] for b in rep["blockers"]}
            self.assertIn("project-leak", kinds)
            self.assertIn("junk-file", kinds)
            self.assertIn("py-syntax", kinds)

    def test_example_json_leaks_block(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_clean_repo(root)
            refs = root / "skills" / "demo-skill" / "references"
            example = refs / "gate-contract.example.json"
            example.write_text('{"name": "preview-export"}', encoding="utf-8")
            self.assertTrue(las.lint_repo(root)["passed"])
            example.write_text(
                '{\n"name": "bay04-export",\n"path": "final_v7_preview.png",\n'
                '"source": "lever6_master.blend",\n"dir": ".t3\\\\scratch"\n}',
                encoding="utf-8",
            )
            rep = las.lint_repo(root)
            self.assertFalse(rep["passed"])
            self.assertEqual(
                [b["path"] for b in rep["blockers"] if b["check"] == "project-leak"],
                [f"skills/demo-skill/references/gate-contract.example.json:{i}" for i in range(2, 6)],
            )

    def test_example_json_decodes_nested_keys_and_values(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_clean_repo(root)
            example = root / "skills/demo-skill/references/nested.example.json"
            example.write_text(r'{"ok": ["escaped \"quote\"", "safe\/path"]}', encoding="utf-8")
            self.assertTrue(las.lint_repo(root)["passed"])
            example.write_text(
                r'{"items":[{"\u002et3\/scratch":["AppData\/Local\/Temp",{"k":"lever6_master\u002eblend"}]}]}',
                encoding="utf-8",
            )
            leaks = [b for b in las.lint_repo(root)["blockers"] if b["check"] == "project-leak"]
            self.assertEqual(len(leaks), 3)
            self.assertTrue(all(b["path"].endswith("nested.example.json:1") for b in leaks))

    def test_every_skill_root_is_checked_uniformly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_clean_repo(root)
            skills = [f"{name}/vendor-skill" for name in ("skills", "skills-codex", "skills-antigravity")]
            nested = [f"{folder}/data" for folder in skills]
            for folder in skills + nested + ["tools/extra", "tests/extra"]:
                (root / folder).mkdir(parents=True)
                (root / folder / "bad.py").write_text("def broken(:", encoding="utf-8")
                (root / folder / "demo.example.json").write_text('{"key":"bay04"}', encoding="utf-8")
                (root / folder / "demo.md").write_text("bay04", encoding="utf-8")
            found: dict[str, set[str]] = {}
            for b in las.lint_repo(root)["blockers"]:
                found.setdefault(b["check"], set()).add(b["path"])
            self.assertEqual(found["skill-schema"], set(skills))
            self.assertEqual(
                found["project-leak"],
                {f"{folder}/{name}:1" for folder in skills + nested for name in ("demo.example.json", "demo.md")},
            )
            self.assertEqual(
                found["py-syntax"],
                {f"{folder}/bad.py:1" for folder in skills + nested + ["tools/extra", "tests/extra"]},
            )

    def test_invalid_json_example_is_blocking(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_clean_repo(root)
            example = root / "skills/demo-skill/references/bad.example.json"
            for data in (b'{"a":}', b'{"a":NaN}', b'"\xff"'):
                with self.subTest(data=data):
                    example.write_bytes(data)
                    report = las.lint_repo(root)
                    self.assertFalse(report["passed"])
                    self.assertIn("invalid-json", {b["check"] for b in report["blockers"]})

    def test_fenced_code_example_links_do_not_false_positive(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_clean_repo(root)
            (root / "skills" / "demo-skill" / "references" / "guide.md").write_text(
                "# Guide\n\n```markdown\n![example](figures/nonexistent.png)\n```\n",
                encoding="utf-8",
            )
            rep = las.lint_repo(root)
            self.assertTrue(rep["passed"], f"Unexpected blocker on fenced example: {rep['blockers']}")

    def test_catches_total_always_loaded_system_prompt_budget(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_clean_repo(root)
            # Each file stays within its individual cap, but combined always-loaded total exceeds 16 KB.
            (root / "AGENTS.md").write_text("# Rules\n" + ("a" * 6_500) + "\n", encoding="utf-8")
            (root / "overrides" / "codex.md").write_text("# Codex\n" + ("b" * 1_800) + "\n", encoding="utf-8")
            for idx in range(25):
                sk = root / "skills" / f"skill-{idx:02d}"
                sk.mkdir(parents=True)
                desc = f"Skill {idx:02d} " + ("x" * 380)
                (sk / "SKILL.md").write_text(
                    f"---\nname: skill-{idx:02d}\ndescription: {desc}\n---\n# Skill {idx:02d}\n",
                    encoding="utf-8",
                )
            rep = las.lint_repo(root)
            self.assertFalse(rep["passed"])
            kinds = {b["check"] for b in rep["blockers"]}
            self.assertEqual(kinds, {"always-loaded-budget"})
            self.assertGreater(rep["stats"]["always_loaded_bytes"], las.BUDGETS["always_loaded_max_bytes"])

    def test_always_loaded_budget_dedupes_skill_overlays_and_parses_yaml_accurately(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_clean_repo(root)
            # Replace demo-skill with a 400-byte shared description + same-name antigravity overlay (400 bytes):
            # overlay replaces shared skill (must NOT double-count to 800 bytes).
            shared_desc = "Shared " + ("s" * 393)
            overlay_desc = "Overlay " + ("o" * 392)
            (root / "skills" / "demo-skill" / "SKILL.md").write_text(
                f"---\nname: demo-skill\ndescription: {shared_desc}\n---\n# Demo\nSee [guide](references/guide.md).\n",
                encoding="utf-8",
            )
            ov_sk = root / "skills-antigravity" / "demo-skill"
            ov_sk.mkdir(parents=True)
            (ov_sk / "SKILL.md").write_text(
                f"---\nname: demo-skill\ndescription: {overlay_desc}\n---\n# Demo Overlay\n",
                encoding="utf-8",
            )
            # Also add a skill with trailing single quote AND a skill with an inline YAML comment.
            q_sk = root / "skills" / "quoted-tail"
            q_sk.mkdir(parents=True)
            (q_sk / "SKILL.md").write_text(
                "---\nname: quoted-tail\ndescription: Trigger on 'invert'\n---\n# Q\n",
                encoding="utf-8",
            )
            c_sk = root / "skills" / "commented"
            c_sk.mkdir(parents=True)
            (c_sk / "SKILL.md").write_text(
                "---\nname: commented\ndescription: >- # folding comment ignored\n  Clean desc # not comment\n---\n# C\n",
                encoding="utf-8",
            )
            c2_sk = root / "skills" / "inline-comment"
            c2_sk.mkdir(parents=True)
            (c2_sk / "SKILL.md").write_text(
                "---\nname: inline-comment\ndescription: Short desc # inline comment must be stripped\n---\n# C2\n",
                encoding="utf-8",
            )
            # Check exact frontmatter parsing directly
            fm_q, _ = las._parse_frontmatter((q_sk / "SKILL.md").read_text(encoding="utf-8"))
            self.assertEqual(fm_q["description"], "Trigger on 'invert'")
            fm_c, _ = las._parse_frontmatter((c_sk / "SKILL.md").read_text(encoding="utf-8"))
            self.assertEqual(fm_c["description"], "Clean desc # not comment")
            fm_c2, _ = las._parse_frontmatter((c2_sk / "SKILL.md").read_text(encoding="utf-8"))
            self.assertEqual(fm_c2["description"], "Short desc")

            rep = las.lint_repo(root)
            self.assertTrue(rep["passed"], f"Unexpected blockers: {rep['blockers']}")
            expected_desc_bytes = (
                len(overlay_desc.encode("utf-8"))
                + len("Trigger on 'invert'".encode("utf-8"))
                + len("Clean desc # not comment".encode("utf-8"))
                + len("Short desc".encode("utf-8"))
            )
            self.assertEqual(rep["stats"]["skill_desc_total_bytes"], expected_desc_bytes)

    def test_frontmatter_rejects_comment_only_desc_and_preserves_hash_in_multiline_quoted_desc(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_clean_repo(root)
            # Case 1: comment-only description (`description: # placeholder`) must fail as missing description.
            empty_sk = root / "skills" / "comment-only"
            empty_sk.mkdir(parents=True)
            (empty_sk / "SKILL.md").write_text(
                "---\nname: comment-only\ndescription: # placeholder\n---\n# Empty\n",
                encoding="utf-8",
            )
            # Case 2: indented multiline quoted scalar containing ` # ` > 500 chars must not be truncated before cap check.
            long_sk = root / "skills" / "long-quoted"
            long_sk.mkdir(parents=True)
            (long_sk / "SKILL.md").write_text(
                '---\nname: long-quoted\ndescription:\n  "Lead # ' + ("x" * 505) + '" # trailing comment\n---\n# Long\n',
                encoding="utf-8",
            )
            fm_empty, _ = las._parse_frontmatter((empty_sk / "SKILL.md").read_text(encoding="utf-8"))
            self.assertEqual(fm_empty["description"], "")
            fm_long, _ = las._parse_frontmatter((long_sk / "SKILL.md").read_text(encoding="utf-8"))
            self.assertGreater(len(fm_long["description"]), 500)
            self.assertIn(" # ", fm_long["description"])
            self.assertNotIn("trailing comment", fm_long["description"])

            rep = las.lint_repo(root)
            self.assertFalse(rep["passed"])
            checks = {(b["check"], b["path"]) for b in rep["blockers"]}
            self.assertIn(("skill-schema", "skills/comment-only/SKILL.md"), checks)
            self.assertIn(("budget", "skills/long-quoted/SKILL.md"), checks)

    def test_always_loaded_budget_warns_in_warn_band_without_blocking(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_clean_repo(root)
            (root / "AGENTS.md").write_text("# Rules\n" + ("a" * 6_500) + "\n", encoding="utf-8")
            (root / "overrides" / "codex.md").write_text("# Codex\n" + ("b" * 1_500) + "\n", encoding="utf-8")
            # Add skills summing to ~6,500 B -> total ~14,500 B (between 14,000 warn and 16,000 block)
            for idx in range(17):
                sk = root / "skills" / f"wskill-{idx:02d}"
                sk.mkdir(parents=True)
                desc = f"W {idx:02d} " + ("z" * 375)
                (sk / "SKILL.md").write_text(
                    f"---\nname: wskill-{idx:02d}\ndescription: {desc}\n---\n# W\n",
                    encoding="utf-8",
                )
            rep = las.lint_repo(root)
            self.assertTrue(rep["passed"], f"Warn band must not block: {rep['blockers']}")
            self.assertGreater(rep["stats"]["always_loaded_bytes"], las.BUDGETS["always_loaded_warn_bytes"])
            self.assertLessEqual(rep["stats"]["always_loaded_bytes"], las.BUDGETS["always_loaded_max_bytes"])
            warn_kinds = {w["check"] for w in rep["warnings"]}
            self.assertIn("always-loaded-budget", warn_kinds)

    def test_warns_non_blocking_on_skill_sprawl(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_clean_repo(root)
            sk = root / "skills" / "sprawl-skill"
            scripts = sk / "scripts"
            scripts.mkdir(parents=True)
            (sk / "SKILL.md").write_text(
                "---\nname: sprawl-skill\ndescription: Sprawl test skill.\n---\n# Sprawl\n",
                encoding="utf-8",
            )
            for idx in range(22):
                (scripts / f"helper_{idx:02d}.py").write_text(f"VAL = {idx}\n", encoding="utf-8")
            rep = las.lint_repo(root)
            self.assertTrue(rep["passed"], f"Sprawl warning must be non-blocking: {rep['blockers']}")
            warn_checks = {(w["check"], w["path"]) for w in rep["warnings"]}
            self.assertIn(("skill-sprawl", "skills/sprawl-skill"), warn_checks)

    def test_skill_creator_obeys_standard_skill_budget(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_clean_repo(root)
            sk = root / "skills" / "skill-creator"
            sk.mkdir(parents=True)
            (sk / "SKILL.md").write_text(
                "---\nname: skill-creator\ndescription: Lean creator.\n---\n# Creator\n" + ("line\n" * 120),
                encoding="utf-8",
            )
            rep = las.lint_repo(root)
            self.assertFalse(rep["passed"])
            checks = {(b["check"], b["path"]) for b in rep["blockers"]}
            self.assertIn(("budget", "skills/skill-creator/SKILL.md"), checks)

    def test_meta_cap_includes_scripts_and_evolve_protocol(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_clean_repo(root)
            for name in ("agent-loop", "skill-creator", "council", "invert"):
                skill = root / "skills" / name
                skill.mkdir()
                (skill / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Test\n---\n")
                (skill / "tool.js").write_bytes(b" " * 7000)
                for legal in ("LICENSE.txt", "NOTICE.md"):
                    (skill / legal).write_bytes(b" " * 5000)
            protocol = root / "evolve/README.md"
            protocol.parent.mkdir()
            protocol.write_bytes(b"x" * (30_000 - las.lint_repo(root)["stats"]["meta_bytes"]))
            self.assertEqual(las.lint_repo(root)["blockers"], [])
            protocol.write_bytes(protocol.read_bytes() + b"x")
            self.assertEqual([b["check"] for b in las.lint_repo(root)["blockers"]], ["meta-budget"])

    def test_model_manifest_limits_and_references(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_clean_repo(root)
            path = root / "models.json"
            data = json.loads(path.read_bytes())
            data["seen"]["new-id"] = "x" * 120
            path.write_text(json.dumps(data))
            self.assertEqual(las.lint_repo(root)["blockers"], [])
            for change in (
                {"seen": {**data["seen"], "new-id": "x" * 121}},
                {"seen": {**data["seen"], "new-id": "line\nnext"}},
                {"seen": {**data["seen"], "new-id": "bad\u2014note"}},
                {"seen": {}}, {"newThread": "missing"}, {"newThread": "images"},
                {"council": ["lead", "lead_dense", "partner"]},
                {"council": ["lead", "partner", "partner"]},
                {"council": ["partner", "lead", "unknown"]},
                {"roles": {}}, {"harness": {}}, {"padding": "x" * 3000},
            ):
                with self.subTest(change=change.keys()):
                    path.write_text(json.dumps({**data, **change}))
                    self.assertIn("models", {b["check"] for b in las.lint_repo(root)["blockers"]})

    def test_critic_family_ignores_provider_and_variant(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_clean_repo(root)
            path = root / "models.json"
            data = json.loads(path.read_bytes())
            for name, allowed in (("lead", True), ("builder", False)):
                family = data["roles"][name]["model"].split("/")[-1].split("-")[0]
                slug = family + "-alternative"
                data["seen"][slug] = "Independent review"
                data["roles"]["critic"] = {"provider": "pi", "model": "other/" + slug}
                path.write_text(json.dumps(data))
                errors = {b["check"] for b in las.lint_repo(root)["blockers"]}
                self.assertEqual(errors, set() if allowed else {"models"})

    def test_model_ids_block_in_fences_and_source_but_not_evals(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_clean_repo(root)
            for name in ("tests", "evals"):
                (root / name).mkdir()
                (root / name / "fixture.md").write_text("gpt-5.5")
            (root / "README.md").write_text("neon lights, AAC/Opus, .opus, Opus 128 kbps, Opus 64kbit/s")
            self.assertEqual(las.lint_repo(root)["blockers"], [])
            for rel, slug in (("AGENTS.md", "GPT-6.3 Astra"), ("README.md", "Opus 128 kbps, Opus 5.6"),
                              ("README.md", "claude-opus-5-6"),
                              ("overrides/codex.md", "gemini-pro-orchestrator-neon"),
                              ("skills/demo-skill/SKILL.md", "claude-sonnet-5-5"),
                              ("skills/demo-skill/helper.js", "ChatGPT Images 2.6")):
                with (root / rel).open("a") as out:
                    out.write(f"\n```text\n{slug}\n```\n")
            (root / "harness-defaults.json").write_text('{"pi":{},"codex":{},"test":"gpt-5.5"}')
            self.assertEqual([b["check"] for b in las.lint_repo(root)["blockers"]], ["model-routing"] * 7)

    def test_footer_counts_toward_limit(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_clean_repo(root)
            stats = las.lint_repo(root)["stats"]
            self.assertGreater(stats["live_models_bytes"], 0)
            limit = stats["always_loaded_bytes"]
            from unittest.mock import patch
            with patch.dict(las.BUDGETS, always_loaded_max_bytes=limit - 1):
                self.assertIn("always-loaded-budget", {b["check"] for b in las.lint_repo(root)["blockers"]})

    def _make_em_dash_repo(self, root: Path) -> None:
        _make_clean_repo(root)
        for rel in ("skills/humanizer", "skills-codex/codex-only", "skills-antigravity/neon-only"):
            name = Path(rel).name
            refs = root / rel / "references"
            refs.mkdir(parents=True)
            (refs.parent / "SKILL.md").write_text(
                f"---\nname: {name}\ndescription: Demo writing skill.\n---\n\n"
                "# Writing\n\nSee [guide](references/guide.md).\n",
                encoding="utf-8",
            )
            (refs / "guide.md").write_text("# Guide\n\nPlain prose.\n", encoding="utf-8")

    def test_blocks_em_dash_in_each_guarded_location(self) -> None:
        demo = "skills/demo-skill/SKILL.md"
        guide = "skills/demo-skill/references/guide.md"
        human = "skills/humanizer/SKILL.md"
        # (file, text to replace, replacement, expected blocker path)
        cases = [
            ("AGENTS.md", "Keep it lean.", "Keep it \u2014 lean.", "AGENTS.md:3"),
            ("overrides/codex.md", "Verify builds.", "Verify\u2014builds.", "overrides/codex.md:3"),
            (demo, "Concise demo", "Concise \u2014 demo", f"{demo}:3"),
            (demo, "description: Concise demo", "description: >-\n  Concise\n  \u2014 demo", f"{demo}:5"),
            (demo, "# Demo Skill", "# Demo \u2014 Skill", f"{demo}:6"),
            (guide, "Clean", "Clean \u2014", f"{guide}:3"),
            (human, "Demo writing", "Demo \u2014 writing", f"{human}:3"),
            ("skills-codex/codex-only/SKILL.md", "# Writing", "# Writing \u2014 well", "skills-codex/codex-only/SKILL.md:6"),
            (
                "skills-antigravity/neon-only/references/guide.md",
                "Plain",
                "Plain \u2014",
                "skills-antigravity/neon-only/references/guide.md:3",
            ),
            # A code span or closed fence must not excuse an em dash in the prose around it
            ("AGENTS.md", "Keep it lean.", "Keep `a` \u2014 `b` lean.", "AGENTS.md:3"),
            ("AGENTS.md", "Keep it lean.", "```\nx\n```\nKeep \u2014 lean.", "AGENTS.md:6"),
            (guide, "Clean", "```not a fence```\nClean \u2014", f"{guide}:4"),
            (guide, "Clean", "````\n```json\nx\n```\n````\nClean \u2014", f"{guide}:8"),
        ]
        for rel, old, new, expected in cases:
            with self.subTest(file=rel, new=new), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                self._make_em_dash_repo(root)
                self.assertEqual(las.lint_repo(root)["blockers"], [])
                target = root / rel
                before = target.read_text(encoding="utf-8")
                self.assertIn(old, before)
                target.write_text(before.replace(old, new), encoding="utf-8")
                rep = las.lint_repo(root)
                self.assertFalse(rep["passed"])
                self.assertEqual([(b["check"], b["path"]) for b in rep["blockers"]], [("em-dash", expected)])

    def test_unclosed_fence_cannot_hide_em_dash(self) -> None:
        # (replacement for the guide's prose, line of the fence that is missing its closer)
        cases = [
            ("```\nx\n\nClean \u2014 prose", 3),
            ("~~~text\nx\n```\nClean \u2014 prose", 3),
            ("````\nx\n```\nClean \u2014 prose", 3),
            ("```\nx\nClean \u2014 prose\n```text\ny\n```", 3),
            ("```\nx\nClean \u2014 prose\n```\ny\n```", 8),
        ]
        for new, line in cases:
            with self.subTest(new=new), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                self._make_em_dash_repo(root)
                target = root / "skills/demo-skill/references/guide.md"
                target.write_text(f"# Guide\n\n{new}\n", encoding="utf-8")
                rep = las.lint_repo(root)
                self.assertFalse(rep["passed"])
                self.assertEqual(
                    [(b["check"], b["path"]) for b in rep["blockers"]],
                    [("code-fence", f"skills/demo-skill/references/guide.md:{line}")],
                )

    def test_accepts_plain_punctuation_and_em_dash_inside_code(self) -> None:
        valid = (
            "\nPlain: commas, periods (parentheses), hyphen-ated, 1\u20132 ranges.\n"
            "Ban `\u2014` and ``a ` \u2014 b`` in prose.\n\n"
            "```text\nbefore \u2014 after\n```\n\n~~~\nquoted \u2014 text\n~~~\n\n"
            "````markdown\nouter \u2014 a\n```json\n{}\n```\nouter \u2014 b\n````\n"
        )
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._make_em_dash_repo(root)
            for rel in (
                "AGENTS.md",
                "overrides/codex.md",
                "skills/humanizer/SKILL.md",
                "skills/humanizer/references/guide.md",
                "skills/demo-skill/references/guide.md",
                "skills-codex/codex-only/SKILL.md",
                "skills-antigravity/neon-only/references/guide.md",
            ):
                with (root / rel).open("a", encoding="utf-8") as fh:
                    fh.write(valid)
            demo = root / "skills" / "demo-skill" / "SKILL.md"
            demo.write_text(
                demo.read_text(encoding="utf-8").replace("Concise demo", "Strips `\u2014`, concise: demo"),
                encoding="utf-8",
            )
            self.assertEqual(las.lint_repo(root)["blockers"], [])


    def test_catches_specialist_leaks_in_agents_md_but_allows_them_in_skills(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_clean_repo(root)
            # General engineering wording in AGENTS.md and specialist mechanics in skills must both pass.
            (root / "AGENTS.md").write_text(
                "# Shared Agent Rules\n\nDefault for UI, 2D/3D/audio craft, screenshots, and html_preview.\n",
                encoding="utf-8",
            )
            (root / "skills" / "demo-skill" / "references" / "guide.md").write_text(
                "# Specialist\nUse Blender Cycles, kit_manifest.json, orthographic PBR texture plates, RGB/luma curves, and retime beats.\n",
                encoding="utf-8",
            )
            rep_ok = las.lint_repo(root)
            self.assertTrue(rep_ok["passed"], f"Valid general AGENTS.md + specialist skill failed: {rep_ok['blockers']}")

            # Specialist mechanics leaked into global AGENTS.md must block per line.
            (root / "AGENTS.md").write_text(
                "# Shared Agent Rules\n"
                "With kit_manifest.json, never patch rig loops.\n"
                "Default for Blender shaders and foley.\n"
                "Use orthographic PBR texture plates.\n"
                "Use RGB/luma curves only for color/tone grading.\n"
                "In animation, make beats believable first; retime freely.\n",
                encoding="utf-8",
            )
            rep_bad = las.lint_repo(root)
            self.assertFalse(rep_bad["passed"])
            self.assertEqual(
                [(b["check"], b["path"]) for b in rep_bad["blockers"] if b["check"] == "specialist-leak"],
                [("specialist-leak", f"AGENTS.md:{i}") for i in range(2, 7)],
            )


if __name__ == "__main__":
    unittest.main()
