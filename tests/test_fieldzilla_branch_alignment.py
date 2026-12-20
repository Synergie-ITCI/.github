"""FieldZilla PRs #1287/#1288: the PR-bound alignment recogniser and its limits.

The recogniser is bound to exact PR numbers, refs, commits and trees. Every other PR, repository
or content change must get the same treatment as before (the function returns False).
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pr-qa"))
import pr_qa as qa  # noqa: E402
from adapters.base import PRContext  # noqa: E402

REPOSITORY = "Synergie-ITCI/programme-management-platform"
TEAM = "@Synergie-ITCI/saurabh-pr-review-bypass"
MAIN_OWNERS = "\n".join(f"{p} {TEAM}" for p in (".github/**", "alembic/**", "deploy/production/**", ".gitleaksignore")) + "\n"
BASE_OWNERS = "\n".join(f"{p} {TEAM}" for p in (".github/**", "alembic/**", ".gitleaksignore", "deploy/production/**")) + "\n"


def git(repo, *args, env=None):
    result = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.email=t@example.test", "-c", "user.name=t", *args],
        capture_output=True, text=True, check=True, env={**os.environ, **(env or {})},
    )
    return result.stdout.strip()


class FieldZillaBranchAlignment(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.origin, self.work = base / "origin.git", base / "work"
        git(base, "init", "-q", "--bare", str(self.origin))
        self.work.mkdir()
        git(self.work, "init", "-q", "-b", "development")
        git(self.work, "remote", "add", "origin", str(self.origin))
        (self.work / ".github").mkdir()
        (self.work / ".github/CODEOWNERS").write_text(BASE_OWNERS)
        (self.work / "old.txt").write_text("old\n")
        git(self.work, "add", "-A")
        git(self.work, "commit", "-q", "-m", "development base")
        self.base_sha = git(self.work, "rev-parse", "HEAD")
        git(self.work, "push", "-q", "origin", "development")
        # main: reviewed content, CODEOWNERS in a different order, a destructive downgrade.
        git(self.work, "checkout", "-q", "--orphan", "main")
        git(self.work, "rm", "-rq", "--cached", ".")
        (self.work / ".github/CODEOWNERS").write_text(MAIN_OWNERS)
        (self.work / "old.txt").unlink()
        (self.work / "migration.py").write_text("def upgrade():\n    pass\n\ndef downgrade():\n    DROP TABLE x\n")
        git(self.work, "add", "-A")
        git(self.work, "commit", "-q", "-m", "main")
        self.main_sha = git(self.work, "rev-parse", "HEAD")
        self.main_tree = git(self.work, "rev-parse", "HEAD^{tree}")
        git(self.work, "push", "-q", "origin", "main")
        # head: development + main's content, then the branch's own CODEOWNERS.
        git(self.work, "checkout", "-q", "development")
        git(self.work, "read-tree", "-u", "--reset", self.main_sha)
        git(self.work, "commit", "-q", "-m", "content")
        (self.work / ".github/CODEOWNERS").write_text(BASE_OWNERS)
        git(self.work, "add", "-A")
        git(self.work, "commit", "-q", "-m", "keep codeowners")
        self.head_sha = git(self.work, "rev-parse", "HEAD")
        self.head_tree = git(self.work, "rev-parse", "HEAD^{tree}")
        patches = {
            "FIELDZILLA_ALIGNMENT_MAIN_SHA": self.main_sha,
            "FIELDZILLA_ALIGNMENT_MAIN_TREE": self.main_tree,
            "FIELDZILLA_ALIGNMENT_HEAD_TREE": self.head_tree,
            "FIELDZILLA_ALIGNMENT_PRS": {
                1287: {"base_ref": "development", "head_ref": "align/development-content",
                       "base_sha": self.base_sha, "head_sha": self.head_sha},
            },
        }
        for name, value in patches.items():
            patcher = mock.patch.object(qa, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def ctx(self, number=1287, repository=REPOSITORY, repository_id=1315697868, head=None,
            base_ref="development", head_ref="align/development-content", base=None):
        head = head or self.head_sha
        event = {
            "repository": {"full_name": repository, "id": repository_id},
            "pull_request": {"number": number, "head": {"sha": head}, "base": {"sha": base or self.base_sha}},
        }
        return PRContext(repo=self.work, config={}, policy={}, changed_files=[], head_ref=head_ref,
                         base_ref=base_ref, event=event)

    def recognised(self, **kwargs):
        with mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": kwargs.get("repository", REPOSITORY)}):
            return qa.exact_fieldzilla_branch_alignment(self.ctx(**kwargs))

    def test_exact_pr_is_recognised(self):
        self.assertTrue(self.recognised())

    def test_other_pr_number_repository_or_refs_are_not(self):
        self.assertFalse(self.recognised(number=1289))
        self.assertFalse(self.recognised(number=1288))
        self.assertFalse(self.recognised(repository="Synergie-ITCI/other"))
        self.assertFalse(self.recognised(repository_id=1))
        self.assertFalse(self.recognised(base_ref="staging"))
        self.assertFalse(self.recognised(head_ref="align/other"))

    def test_moved_base_or_head_invalidates(self):
        self.assertFalse(self.recognised(base="0" * 40))
        self.assertFalse(self.recognised(head="0" * 40))
        (self.work / "extra.txt").write_text("x\n")
        git(self.work, "add", "-A")
        git(self.work, "commit", "-q", "-m", "one more commit")
        new_head = git(self.work, "rev-parse", "HEAD")
        self.assertFalse(self.recognised(head=new_head))

    def test_main_moving_invalidates(self):
        with mock.patch.object(qa, "FIELDZILLA_ALIGNMENT_MAIN_SHA", "1" * 40):
            self.assertFalse(self.recognised())

    def test_changed_ownership_invalidates(self):
        (self.work / ".github/CODEOWNERS").write_text(BASE_OWNERS.replace(TEAM, "@someone-else"))
        git(self.work, "add", "-A")
        git(self.work, "commit", "-q", "--amend", "-m", "keep codeowners")
        head = git(self.work, "rev-parse", "HEAD")
        with mock.patch.object(qa, "FIELDZILLA_ALIGNMENT_PRS", {1287: {
                "base_ref": "development", "head_ref": "align/development-content",
                "base_sha": self.base_sha, "head_sha": head}}), \
             mock.patch.object(qa, "FIELDZILLA_ALIGNMENT_HEAD_TREE", git(self.work, "rev-parse", "HEAD^{tree}")):
            self.assertFalse(self.recognised(head=head))

    def test_extra_file_or_changed_content_invalidates(self):
        (self.work / "migration.py").write_text("def upgrade():\n    DROP TABLE y\n")
        git(self.work, "add", "-A")
        git(self.work, "commit", "-q", "--amend", "-m", "keep codeowners")
        head = git(self.work, "rev-parse", "HEAD")
        with mock.patch.object(qa, "FIELDZILLA_ALIGNMENT_PRS", {1287: {
                "base_ref": "development", "head_ref": "align/development-content",
                "base_sha": self.base_sha, "head_sha": head}}), \
             mock.patch.object(qa, "FIELDZILLA_ALIGNMENT_HEAD_TREE", git(self.work, "rev-parse", "HEAD^{tree}")):
            self.assertFalse(self.recognised(head=head))

    def test_real_binding_table_names_only_the_two_prs(self):
        source = (ROOT / "pr-qa" / "pr_qa.py").read_text()
        table = source[source.index("FIELDZILLA_ALIGNMENT_PRS = {"):source.index("def codeowners_ownership")]
        self.assertEqual(sorted(re.findall(r"^    (\d+): \{", table, re.M)), ["1287", "1288"])
        self.assertIn('FIELDZILLA_ALIGNMENT_MAIN_SHA = "58895fc6d62242fe1f56edd4891f4ed6230f30b0"', source)
        self.assertEqual(source.count("exact_fieldzilla_branch_alignment(ctx)"), 2)


if __name__ == "__main__":
    unittest.main()
