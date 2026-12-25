import contextlib
import io
import tempfile
import unittest
from unittest import mock
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import check_agent_context as agents_lint

GOOD = "# x\nShared standard `docs/engineering-operating-standard.md`. This file grants no\napproval.\nSee `docs/guide.md`.\n" + agents_lint.CANONICAL.read_text()


def make(agents, claude="@AGENTS.md\n", files=()):
    d = Path(tempfile.mkdtemp())
    (d / "AGENTS.md").write_text(agents)
    if claude is not None:
        (d / "CLAUDE.md").write_text(claude)
    for f in files:
        (d / f).parent.mkdir(parents=True, exist_ok=True)
        (d / f).write_text("x")
    return d


class AgentsLint(unittest.TestCase):
    def test_good(self):
        self.assertEqual(agents_lint.check(make(GOOD, files=["docs/guide.md"])), [])

    def test_missing_referenced_path(self):
        self.assertTrue(any("docs/guide.md" in p for p in agents_lint.check(make(GOOD))))

    def test_claude_must_import(self):
        self.assertTrue(any("CLAUDE.md" in p for p in agents_lint.check(make(GOOD, claude="hello\n", files=["docs/guide.md"]))))

    def test_requires_standard_and_no_approval(self):
        out = agents_lint.check(make("# x\n", files=[]))
        self.assertTrue(any("operating standard" in p for p in out) and any("no approval" in p for p in out))

    def test_too_long(self):
        self.assertTrue(any("lines" in p for p in agents_lint.check(make(GOOD + "a\n" * 70, files=["docs/guide.md"]))))

    def test_block_missing_or_stale(self):
        self.assertEqual(agents_lint.block_state("# x\n"), "missing")
        block = agents_lint.CANONICAL.read_text()
        self.assertEqual(agents_lint.block_state(block), "current")
        self.assertEqual(agents_lint.block_state(block.replace("fetch and read", "skip")), "stale")

    def branch(self, **files):
        with mock.patch.object(agents_lint, "file_text", lambda org, name, path, ref: files.get(path)):
            return agents_lint.branch_state("org", "repo", "main")

    def test_branch_agents_without_claude_md_is_not_claude_coverage(self):
        state = self.branch(**{"AGENTS.md": GOOD})
        self.assertEqual(state, {"codex": "current", "claude": "claude-md-missing"})

    def test_branch_separates_codex_and_claude_states(self):
        ok = {"AGENTS.md": GOOD, "CLAUDE.md": "@AGENTS.md\n"}
        self.assertEqual(self.branch(**ok), {"codex": "current", "claude": "current"})
        self.assertEqual(self.branch(), {"codex": "agents-missing", "claude": "claude-md-missing+agents-missing"})
        self.assertEqual(self.branch(**{**ok, "CLAUDE.md": "Import `@AGENTS.md` here.\n"})["claude"], "no-import")
        self.assertEqual(self.branch(**{**ok, "AGENTS.override.md": "local\n"}),
                         {"codex": "override", "claude": "current"})
        self.assertEqual(self.branch(**{**ok, "AGENTS.md": "# x\n"}),
                         {"codex": "block-missing", "claude": "block-missing"})
        self.assertEqual(self.branch(**{**ok, "AGENTS.md": GOOD + "a" * agents_lint.CODEX_LIMIT}),
                         {"codex": "over-limit", "claude": "current"})

    def test_coverage_counts_agents_only_branch_as_uncovered(self):
        def api(path, paginate=False):
            if path.startswith("orgs/"):
                return [{"name": "repo", "default_branch": "main", "archived": False}]
            return [{"name": "main"}]

        out = io.StringIO()
        with mock.patch.object(agents_lint, "gh_api", api), contextlib.redirect_stdout(out), \
                mock.patch.object(agents_lint, "file_text", lambda o, n, path, r: {"AGENTS.md": GOOD}.get(path)):
            self.assertEqual(agents_lint.coverage("org"), 1)
        self.assertIn("default branch not current: 1 (codex 0, claude 1)", out.getvalue())


if __name__ == "__main__":
    unittest.main()
