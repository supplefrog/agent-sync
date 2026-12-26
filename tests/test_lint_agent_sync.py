"""Unit & negative-control tests for tools/lint_agent_sync.py."""
from __future__ import annotations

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

    def test_example_json_leaks_block_but_historical_ledger_does_not(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_clean_repo(root)
            refs = root / "skills" / "demo-skill" / "references"
            (refs / "capabilities-ledger.json").write_text('{"probe": "bay04"}', encoding="utf-8")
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

    def test_expired_probe_warns_but_invalid_ledger_still_blocks(self) -> None:
        import json
        import shutil

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_clean_repo(root)
            skill = Path("skills/agent-loop")
            script = skill / "scripts/capability_probe.py"
            (root / script).parent.mkdir(parents=True)
            shutil.copyfile(REPO_ROOT / script, root / script)
            (root / skill / "SKILL.md").write_text(
                "---\nname: agent-loop\ndescription: Test capability probes.\n---\n", encoding="utf-8"
            )
            ledger = skill / "references/capabilities-ledger.json"
            (root / ledger).parent.mkdir()
            probe = json.loads((REPO_ROOT / ledger).read_text(encoding="utf-8"))["probes"][0]
            probe.update(status="active", measured_date="2000-01-01", ttl_days=1)
            (root / ledger).write_text(json.dumps({"probes": [probe]}), encoding="utf-8")
            rep = las.lint_repo(root)
            self.assertTrue(rep["passed"], rep["blockers"])
            self.assertTrue(any(w["check"] == "ledger-stale" and probe["probe_id"] in w["message"] for w in rep["warnings"]))
            (root / ledger).write_text('{"probes": [{}]}', encoding="utf-8")
            self.assertIn("ledger-invalid", {b["check"] for b in las.lint_repo(root)["blockers"]})

    def test_title_model_must_be_visible_to_its_own_provider(self) -> None:
        import json

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_clean_repo(root)
            selection = {"instanceId": "titles", "model": "vendor/retired"}
            settings = {
                "textGenerationModelSelection": selection,
                "providerModelPreferences": {
                    "titles": {"hiddenModels": ["retired"]},
                    "other": {"hiddenModels": ["current"]},
                },
            }
            defaults = root / "harness-defaults.json"
            defaults.write_text(json.dumps({"t3": {"settings": settings}}), encoding="utf-8")
            blockers = las.lint_repo(root)["blockers"]
            self.assertEqual([b["check"] for b in blockers], ["model-drift"])
            self.assertIn("textGenerationModelSelection.model", blockers[0]["message"])
            selection["model"] = "current"
            defaults.write_text(json.dumps({"t3": {"settings": settings}}), encoding="utf-8")
            self.assertTrue(las.lint_repo(root)["passed"])

    def test_catches_stale_model_defaults_and_hidden_slug_drift(self) -> None:
        import json

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_clean_repo(root)
            (root / "AGENTS.md").write_text(
                "# Shared Agent Rules\n\nAstra via `openai-codex/gpt-6.3-astra`.\n",
                encoding="utf-8",
            )
            (root / "harness-defaults.json").write_text(
                json.dumps(
                    {
                        "pi": {"defaultProvider": "openai-codex", "defaultModel": "gpt-6.2-sol"},
                        "codex": {"model": "gpt-6.2-astra"},
                        "t3": {
                            "settings": {
                                "defaultModelSelection": {"instanceId": "antigravity", "model": "gemini-4-carbon"},
                                "providerModelPreferences": {
                                    "antigravity": {"hiddenModels": ["gemini-4-carbon"]},
                                    "pi": {"hiddenModels": ["openai-codex/gpt-6.2-astra"]},
                                    "codex": {"hiddenModels": ["gpt-6.1-sol"]},
                                },
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            (root / "skills" / "demo-skill" / "references" / "guide.md").write_text(
                "# Guide\n\nUse gpt-6.2-astra for reviews.\n",
                encoding="utf-8",
            )
            rep = las.lint_repo(root)
            self.assertFalse(rep["passed"])
            drift = [b for b in rep["blockers"] if b["check"] == "model-drift"]
            msgs = " | ".join(b["message"] for b in drift)
            self.assertIn("pi.defaultModel", msgs)
            self.assertIn("codex.model", msgs)
            self.assertIn("defaultModelSelection.model", msgs)
            self.assertTrue(any(b["path"].startswith("skills/demo-skill/references/guide.md:") for b in drift))

    def test_catches_model_routing_inside_skills_without_false_positives(self) -> None:
        import json

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_clean_repo(root)
            (root / "AGENTS.md").write_text(
                "# Shared Agent Rules\n\nAstra via `openai-codex/gpt-6.3-astra` and Neon (`gemini-4-neon`).\n",
                encoding="utf-8",
            )
            (root / "harness-defaults.json").write_text(
                json.dumps(
                    {
                        "pi": {"defaultProvider": "openai-codex", "defaultModel": "gpt-6.3-astra"},
                        "codex": {"model": "gpt-6.3-astra"},
                        "t3": {
                            "settings": {
                                "defaultModelSelection": {"instanceId": "antigravity", "model": "gemini-4-neon"},
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            # Clean skill with legitimate non-routing uses: `.opus` audio codec, lowercase `neon` lights,
            # `np.pi`, Codex CLI mention, fenced PR example table, and explicit escape-hatch comment.
            (root / "skills" / "demo-skill" / "references" / "guide.md").write_text(
                "# Guide\n\n"
                "Encode audio to `.ogg`/`.opus` with `2*np.pi*f` and neon sign bounce light.\n"
                "Works with Codex Desktop and Antigravity.\n"
                "```markdown\n| GPT-6.3 Astra | 9/10 |\n| Gemini Neon | 9/10 |\n| Claude Opus | 9/10 |\n```\n"
                "Explicit exception for Astra <!-- lint-allow: model-routing -->\n"
                "<!-- lint-allow: model-routing -->\n"
                "Next-line exception for Claude Opus.\n",
                encoding="utf-8",
            )
            rep_ok = las.lint_repo(root)
            self.assertTrue(rep_ok["passed"], f"Unexpected false positive: {rep_ok['blockers']}")

            # Negative control: unescaped model slug + model codenames inside skills must block.
            (root / "skills" / "demo-skill" / "SKILL.md").write_text(
                "---\nname: demo-skill\ndescription: Demo skill.\n---\n\n"
                "# Demo\n\nSee [guide](references/guide.md).\n"
                "Prefer `openai-codex/gpt-6.3-astra` for builds.\n"
                "Hand off to Neon or Opus for reviews.\n",
                encoding="utf-8",
            )
            rep_bad = las.lint_repo(root)
            self.assertFalse(rep_bad["passed"])
            routing_blockers = [b for b in rep_bad["blockers"] if b["check"] == "skill-model-routing"]
            self.assertEqual(len(routing_blockers), 2, f"Expected 2 skill-model-routing blockers, got: {routing_blockers}")
            self.assertTrue(all(b["path"].startswith("skills/demo-skill/SKILL.md:") for b in routing_blockers))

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

    def test_em_dash_guard_skips_only_generated_docs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._make_em_dash_repo(root)
            # Same filename outside agent-loop/references is authored, so it stays guarded
            for rel in (
                "skills/agent-loop/references/ROUTING.md",
                "skills/demo-skill/references/ROUTING.md",
            ):
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text("Generated \u2014 text\n", encoding="utf-8")
            (root / "skills/agent-loop/SKILL.md").write_text(
                "---\nname: agent-loop\ndescription: Demo loop skill.\n---\n\nSee ROUTING.md.\n", encoding="utf-8"
            )
            found = [b["path"] for b in las.lint_repo(root)["blockers"] if b["check"] == "em-dash"]
            self.assertEqual(found, ["skills/demo-skill/references/ROUTING.md:1"])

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


if __name__ == "__main__":
    unittest.main()
