import tempfile
import unittest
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


if __name__ == "__main__":
    unittest.main()
