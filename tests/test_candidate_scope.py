"""Independent candidates ship exactly the approved work, nothing more, nothing less."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from candidate_scope import declared_scope, verify_candidate_scope  # noqa: E402

R = "repos/Synergie-ITCI/programme-management-platform/"
REPO = "Synergie-ITCI/programme-management-platform"
BASE = "b" * 40
APPROVER = {"login": "SaurabhVermaIN", "id": 52234089}


def sha(n):
    return f"{n:040x}"


class Hub:
    """A fake GitHub holding merged feature PRs and release candidates built from them."""

    def __init__(self):
        self.prs, self.releases = {}, {}

    def feature(self, number, files, approved=True, qa=True, commits=1):
        shas = [sha(number * 100 + i) for i in range(commits)]
        self.prs[number] = dict(files=files, shas=shas, head=sha(number), approved=approved, qa=qa)
        return self

    def release(self, number, scope, members, base=BASE, body=None, extra_commits=(), extra_files=(), reviewed_head=None):
        shas = [s for m in members for s in self.prs[m]["shas"]] + list(extra_commits)
        files = sorted({f for m in members for f in self.prs[m]["files"]} | set(extra_files))
        head = sha(90000 + number)
        text = body if body is not None else f"Candidate-Scope: {', '.join('#%d' % n for n in scope)}"
        self.releases[number] = dict(head=head, shas=shas, files=files, base=base, body=text,
                                     reviewed=reviewed_head or head)
        return head

    def manifest(self, number, base=BASE):
        return {"promotion_pr": number, "application": {"source_sha": self.releases[number]["head"]}, "base_sha": base}

    def __call__(self, path):
        path = path.removeprefix(R)
        p, _, q = path.partition("?")
        parts = p.split("/")
        if parts[0] == "pulls":
            n = int(parts[1])
            if n in self.releases:
                r = self.releases[n]
                if len(parts) == 2:
                    return {"head": {"sha": r["head"], "repo": {"full_name": REPO}}, "base": {"ref": "main"}}
                if parts[2] == "reviews":
                    return [{"user": APPROVER, "state": "APPROVED", "commit_id": r["reviewed"], "body": r["body"]}]
            f = self.prs[n]
            if len(parts) == 2:
                return {"merged_at": "t", "merge_commit_sha": f["shas"][-1],
                        "head": {"sha": f["head"], "repo": {"full_name": REPO}}}
            if parts[2] == "reviews":
                return [{"user": APPROVER, "state": "APPROVED", "commit_id": f["head"], "body": ""}] if f["approved"] else []
            if parts[2] == "commits":
                return [{"sha": s} for s in f["shas"]]
            if parts[2] == "files":
                return [{"filename": x} for x in f["files"]]
        if parts[0] == "compare":
            number = next(n for n, r in self.releases.items() if parts[1].endswith(r["head"]))
            r = self.releases[number]
            return {"status": "ahead", "behind_by": 0, "total_commits": len(r["shas"]),
                    "commits": [{"sha": s} for s in r["shas"]], "files": [{"filename": x} for x in r["files"]]}
        if parts[0] == "commits" and parts[2] == "pulls":
            return [{"number": n, "merged_at": "t"} for n, f in self.prs.items() if parts[1] in f["shas"]]
        if parts[0] == "commits" and parts[2] == "check-runs":
            n = next(n for n, f in self.prs.items() if f["head"] == parts[1])
            return {"check_runs": [{"name": "pr-qa / Pull Request Quality Assurance",
                                    "conclusion": "success" if self.prs[n]["qa"] else "failure",
                                    "app": {"slug": "github-actions"}}]}
        raise AssertionError(path)


def hub():
    return Hub().feature(1318, ["apps/web/status.ts"]).feature(1322, ["apps/api/devices.py"], commits=2)


class CandidateScopeTests(unittest.TestCase):
    def test_two_independent_candidates_ship_without_bundling(self):
        h = hub()
        h.release(2001, [1318], [1318])
        h.release(2002, [1322], [1322])
        self.assertEqual(verify_candidate_scope(h.manifest(2001), api=h), [1318])
        self.assertEqual(verify_candidate_scope(h.manifest(2002), api=h), [1322])

    def test_second_candidate_after_first_merged_rebases_on_new_base(self):
        h = hub()
        h.release(2001, [1318], [1318])
        new_base = sha(777)  # main after candidate 1 merged
        h.release(2002, [1322], [1322], base=new_base)
        self.assertEqual(verify_candidate_scope(h.manifest(2002, new_base), api=h), [1322])

    def test_unrelated_feature_inside_the_candidate_is_rejected(self):
        h = hub()
        h.release(2001, [1318], [1318, 1322])
        with self.assertRaisesRegex(ValueError, "differ from the scope"):
            verify_candidate_scope(h.manifest(2001), api=h)

    def test_declared_but_absent_work_is_rejected(self):
        h = hub()
        h.release(2001, [1318, 1322], [1318])
        with self.assertRaises(ValueError):
            verify_candidate_scope(h.manifest(2001), api=h)

    def test_revert_or_unexplained_commit_is_rejected(self):
        h = hub()
        h.release(2001, [1318], [1318], extra_commits=[sha(5)])  # e.g. revert of someone's work
        with self.assertRaisesRegex(ValueError, "not explained"):
            verify_candidate_scope(h.manifest(2001), api=h)

    def test_file_not_changed_by_any_member_is_rejected(self):
        h = hub()
        h.release(2001, [1318], [1318], extra_files=["apps/api/devices.py"])  # reverts/edits another feature's file
        with self.assertRaisesRegex(ValueError, "no approved member"):
            verify_candidate_scope(h.manifest(2001), api=h)

    def test_unapproved_member_or_failed_qa_is_rejected(self):
        h = Hub().feature(1318, ["a"], approved=False)
        h.release(2001, [1318], [1318])
        with self.assertRaisesRegex(ValueError, "exact-head approval"):
            verify_candidate_scope(h.manifest(2001), api=h)
        h = Hub().feature(1318, ["a"], qa=False)
        h.release(2001, [1318], [1318])
        with self.assertRaisesRegex(ValueError, "QA"):
            verify_candidate_scope(h.manifest(2001), api=h)

    def test_scope_comes_from_the_approvers_review_not_the_pr_description(self):
        h = hub()
        h.release(2001, [1318], [1318], body="no scope here")
        with self.assertRaises(ValueError):
            verify_candidate_scope(h.manifest(2001), api=h)

    def test_approval_of_an_older_head_does_not_cover_a_changed_candidate(self):
        h = hub()
        h.release(2001, [1318], [1318], reviewed_head=sha(1))
        with self.assertRaisesRegex(ValueError, "exact-head approval"):
            verify_candidate_scope(h.manifest(2001), api=h)

    def test_commit_that_is_not_the_members_own_is_rejected(self):
        h = hub()
        h.release(2001, [1318], [1318])
        h.prs[1318]["shas"] = [sha(131800)]
        orig = h.__call__
        # the commit association says #1318, but #1318's real commit list differs
        h.releases[2001]["shas"] = [sha(131800), sha(424242)]
        h.prs[1318]["shas"] = [sha(131800)]

        def api(path):
            if "commits/" + sha(424242) in path and path.endswith("/pulls"):
                return [{"number": 1318, "merged_at": "t"}]
            return orig(path)

        with self.assertRaisesRegex(ValueError, "actual commit"):
            verify_candidate_scope(h.manifest(2001), api=api)

    def test_scope_declaration_must_be_single_and_unambiguous(self):
        for body in (None, "", "Candidate-Scope: #1\nCandidate-Scope: #2", "Candidate-Scope: #1, #1", "scope #1"):
            with self.subTest(body=body), self.assertRaises(ValueError):
                declared_scope(body)
        self.assertEqual(declared_scope("x\nCandidate-Scope: #3, #1\ny"), [1, 3])


if __name__ == "__main__":
    unittest.main()
