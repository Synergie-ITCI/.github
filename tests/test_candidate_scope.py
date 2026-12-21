"""Independent candidates ship exactly the approved work, nothing more, nothing less."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from candidate_scope import declared_scope, verify_candidate_scope  # noqa: E402

R = "repos/Synergie-ITCI/programme-management-platform/"
SRC, BASE = "a" * 40, "b" * 40
C1, C2 = "1" * 40, "2" * 40


class World:
    def __init__(self, body="Candidate-Scope: #1318", commits=(C1,), owners=None, approved=(1318,), qa=True, head=SRC):
        self.body, self.commits, self.approved, self.qa, self.head = body, commits, approved, qa, head
        self.owners = owners or {C1: [{"number": 1318, "merged_at": "t"}], C2: [{"number": 1322, "merged_at": "t"}]}

    def __call__(self, path):
        path = path.removeprefix(R)
        if path == "pulls/1400":
            return {"head": {"sha": self.head, "repo": {"full_name": "Synergie-ITCI/programme-management-platform"}},
                    "base": {"ref": "main"}, "body": self.body}
        if path.startswith("compare/"):
            return {"status": "ahead", "behind_by": 0, "total_commits": len(self.commits),
                    "commits": [{"sha": c} for c in self.commits]}
        if path.startswith("commits/") and path.endswith("/pulls"):
            return self.owners.get(path.split("/")[1], [])
        if path.endswith("/reviews?per_page=100"):
            n = int(path.split("/")[1])
            if n in self.approved:
                return [{"user": {"login": "SaurabhVermaIN", "id": 52234089}, "state": "APPROVED", "commit_id": f"{n:040x}"}]
            return []
        if path.startswith("commits/") and "check-runs" in path:
            return {"check_runs": [{"name": "PR QA / quality", "conclusion": "success" if self.qa else "failure"}]}
        if path.startswith("pulls/"):
            n = int(path.split("/")[1])
            return {"merged_at": "t", "head": {"sha": f"{n:040x}", "repo": {"full_name": "Synergie-ITCI/programme-management-platform"}}}
        raise AssertionError(path)


def manifest():
    return {"promotion_pr": 1400, "application": {"source_sha": SRC}, "base_sha": BASE}


class CandidateScopeTests(unittest.TestCase):
    def test_independent_fix_ships_without_unrelated_staging_work(self):
        # #1322 is on staging but not in base..source, so it neither blocks nor rides along.
        self.assertEqual(verify_candidate_scope(manifest(), api=World()), [1318])

    def test_unrelated_feature_inside_the_candidate_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "differ from the scope"):
            verify_candidate_scope(manifest(), api=World(commits=(C1, C2)))

    def test_declared_but_absent_work_is_rejected(self):
        with self.assertRaises(ValueError):
            verify_candidate_scope(manifest(), api=World(body="Candidate-Scope: #1318, #1322"))

    def test_unexplained_commit_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "not explained"):
            verify_candidate_scope(manifest(), api=World(owners={C1: []}))

    def test_unapproved_member_or_failed_qa_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "exact-head approval"):
            verify_candidate_scope(manifest(), api=World(approved=()))
        with self.assertRaisesRegex(ValueError, "QA"):
            verify_candidate_scope(manifest(), api=World(qa=False))

    def test_changed_candidate_is_not_the_reviewed_pr_head(self):
        with self.assertRaisesRegex(ValueError, "exact candidate"):
            verify_candidate_scope(manifest(), api=World(head="c" * 40))

    def test_scope_declaration_must_be_single_and_unambiguous(self):
        for body in (None, "", "Candidate-Scope: #1\nCandidate-Scope: #2", "Candidate-Scope: #1, #1", "scope #1"):
            with self.subTest(body=body), self.assertRaises(ValueError):
                declared_scope(body)
        self.assertEqual(declared_scope("x\nCandidate-Scope: #3, #1\ny"), [1, 3])


if __name__ == "__main__":
    unittest.main()
