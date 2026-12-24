from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "classify-docs-only-push.sh"


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class ClassifyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)
        git(self.d, "init", "-q")
        git(self.d, "config", "user.email", "t@example.org")
        git(self.d, "config", "user.name", "t")
        self.write("docs/a.md", "1"); self.write("app/x.php", "1"); self.write("AGENTS.md", "1")
        self.base = self.commit("base")

    def write(self, rel, text):
        p = self.d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def commit(self, msg):
        git(self.d, "add", "-A")
        git(self.d, "commit", "-qm", msg)
        return git(self.d, "rev-parse", "HEAD")

    def run_script(self, before, after, event="push"):
        out = subprocess.run(["bash", str(SCRIPT)], cwd=self.d, text=True, capture_output=True,
                             env={"PATH": "/usr/bin:/bin:/opt/homebrew/bin", "BEFORE_SHA": before,
                                  "AFTER_SHA": after, "EVENT_NAME": event}).stdout.strip()
        return out

    def test_docs_and_agents_only_skip(self):
        self.write("docs/a.md", "2"); self.write("AGENTS.md", "2")
        self.assertEqual(self.run_script(self.base, self.commit("d")), "deploy=false")

    def test_delete_and_rename_inside_docs_skip(self):
        git(self.d, "mv", "docs/a.md", "docs/b.md")
        self.assertEqual(self.run_script(self.base, self.commit("r")), "deploy=false")

    def test_mixed_code_workflow_and_lookalikes_deploy(self):
        for rel in ("app/x.php", ".github/workflows/w.yml", "docsx.md", "AGENTS.md.bak"):
            self.write(rel, "2")
            head = self.commit(rel)
            self.assertEqual(self.run_script(self.base, head), "deploy=true", rel)

    def test_rename_code_into_docs_deploys(self):
        git(self.d, "mv", "app/x.php", "docs/x.md")
        self.assertEqual(self.run_script(self.base, self.commit("r")), "deploy=true")

    def test_any_doubt_deploys(self):
        self.write("docs/a.md", "2")
        head = self.commit("d")
        for before in ("", "0" * 40, "deadbeef" * 5):
            self.assertEqual(self.run_script(before, head), "deploy=true", before)
        self.assertEqual(self.run_script(self.base, head, "workflow_dispatch"), "deploy=true")
        self.assertEqual(self.run_script(head, head), "deploy=true")

    def test_large_push_with_one_code_file_deploys(self):
        for i in range(400):
            self.write(f"docs/f{i}.md", str(i))
        self.write("app/z.php", "1")
        self.assertEqual(self.run_script(self.base, self.commit("big")), "deploy=true")


if __name__ == "__main__":
    unittest.main()
