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


if __name__ == "__main__":
    unittest.main()
