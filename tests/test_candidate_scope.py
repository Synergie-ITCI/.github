"""Independent candidates ship exactly the approved work, nothing more, nothing less."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from candidate_scope import verify_candidate_scope  # noqa: E402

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

    def feature(self, number, files, qa=True, commits=1):
        shas = [sha(number * 100 + i) for i in range(commits)]
        self.prs[number] = dict(files=files, shas=shas, head=sha(number), qa=qa)
        return self

    def release(self, number, scope, members, base=BASE, body=None, extra_commits=(), extra_files=(), reviewed_head=None,
                own_commits=(), own_files=()):
        shas = [s for m in members for s in self.prs[m]["shas"]] + list(extra_commits) + list(own_commits)
        files = sorted({f for m in members for f in self.prs[m]["files"]} | set(extra_files) | set(own_files))
        head = sha(90000 + number)
        text = body if body is not None else f"Candidate-Scope: {', '.join('#%d' % n for n in scope)}"
        self.releases[number] = dict(head=head, shas=shas, files=files, base=base, body=text,
                                     reviewed=reviewed_head or head, own=list(own_commits), own_files=list(own_files))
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
                if parts[2] == "commits":
                    return [{"sha": x} for x in r["own"]]
                if parts[2] == "files":
                    return [{"filename": x} for x in r["own_files"]]
            f = self.prs[n]
            if len(parts) == 2:
                return {"merged_at": "t", "merge_commit_sha": f["shas"][-1],
                        "head": {"sha": f["head"], "repo": {"full_name": REPO}}}
            if parts[2] == "commits":
                return [{"sha": s} for s in f["shas"]]
            if parts[2] == "files":
                return [{"filename": x} for x in f["files"]]
        if parts[0] == "compare":
            number = next(n for n, r in self.releases.items() if parts[1].endswith(r["head"]))
            r = self.releases[number]
            page = int(q.split("&page=")[1]) if "&page=" in q else 1
            part = r["shas"][(page - 1) * 100:page * 100]
            return {"status": "ahead", "behind_by": 0, "total_commits": len(r["shas"]),
                    "commits": [{"sha": s} for s in part], "files": [{"filename": x} for x in r["files"]]}
        if parts[0] == "commits" and parts[2] == "pulls":
            return [{"number": n, "merged_at": "t"} for n, f in self.prs.items() if parts[1] in f["shas"]]
        if parts[0] == "commits" and parts[2] == "check-runs":
            ok = next((f["qa"] for f in self.prs.values() if f["head"] == parts[1]), True)
            return {"check_runs": [{"name": name, "status": "completed", "completed_at": "2026-12-21T10:00:00Z", "id": 1, "conclusion": "success" if ok else "failure",
                                    "app": {"slug": "github-actions"}}
                                   for name in ("pr-qa / Pull Request Quality Assurance", "Architecture Governance")]}
        raise AssertionError(path)


def hub():
    return Hub().feature(1318, ["apps/web/status.ts"]).feature(1322, ["apps/api/devices.py"], commits=2)


class CandidateScopeTests(unittest.TestCase):
    def test_two_independent_candidates_ship_without_bundling(self):
        h = hub()
        h.release(2001, [1318], [1318])
        h.release(2002, [1322], [1322])
        a = verify_candidate_scope(h.manifest(2001), api=h)
        b = verify_candidate_scope(h.manifest(2002), api=h)
        self.assertEqual([m["pr"] for m in a["members"]], [1318])
        self.assertEqual([m["pr"] for m in b["members"]], [1322])
        self.assertFalse(set(a["files"]) & set(b["files"]))

    def test_direct_candidate_pr_to_main_is_covered_by_its_own_exact_head_approval(self):
        # the governed candidate_sha route: a feature branch PR straight to main, no merged members
        h = Hub()
        h.release(2001, [], [], own_commits=[sha(77)], own_files=["apps/api/x.py"])
        scope = verify_candidate_scope(h.manifest(2001), api=h)
        self.assertEqual(scope["members"], [])
        self.assertEqual(scope["own_commits"], [sha(77)])

    def test_direct_candidate_carrying_someone_elses_unmerged_commit_is_rejected(self):
        h = Hub()
        h.release(2001, [], [], own_commits=[sha(77)], extra_commits=[sha(88)])  # 88 belongs to no merged PR
        with self.assertRaisesRegex(ValueError, "not explained"):
            verify_candidate_scope(h.manifest(2001), api=h)

    def test_second_candidate_after_first_merged_rebases_on_new_base(self):
        h = hub()
        h.release(2001, [1318], [1318])
        new_base = sha(777)  # main after candidate 1 merged
        h.release(2002, [1322], [1322], base=new_base)
        self.assertEqual([m["pr"] for m in verify_candidate_scope(h.manifest(2002, new_base), api=h)["members"]], [1322])

    def test_bundled_approved_work_is_never_silent_it_is_part_of_the_derived_scope(self):
        h = hub()
        h.release(2001, [1318], [1318, 1322])
        scope = verify_candidate_scope(h.manifest(2001), api=h)
        self.assertEqual([m["pr"] for m in scope["members"]], [1318, 1322])  # shown to and bound by the approver

    def test_bundled_feature_whose_required_checks_failed_is_rejected(self):
        h = Hub().feature(1318, ["a"]).feature(1322, ["b"], qa=False)
        h.release(2001, [1318], [1318, 1322])
        with self.assertRaisesRegex(ValueError, "Required check"):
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

    def test_a_later_successful_rerun_supersedes_an_earlier_failure_and_the_reverse(self):
        from candidate_scope import required_checks_pass

        def runs(rows):
            return lambda _p: {"check_runs": [dict(name="pr-qa / Pull Request Quality Assurance", app={"slug": "github-actions"},
                                                 status="completed", **r) for r in rows]
                               + [dict(name="Architecture Governance", app={"slug": "github-actions"}, status="completed",
                                       completed_at="2026-12-21T09:00:00Z", id=9, conclusion="success")]}
        fail = dict(completed_at="2026-12-21T10:00:00Z", id=1, conclusion="failure")
        ok = dict(completed_at="2026-12-21T11:00:00Z", id=2, conclusion="success")
        required_checks_pass(runs([fail, ok]), "a" * 40)
        with self.assertRaisesRegex(ValueError, "Required check"):
            required_checks_pass(runs([ok, dict(fail, completed_at="2026-12-21T12:00:00Z", id=3)]), "a" * 40)

    def test_failed_required_check_on_a_member_is_rejected(self):
        h = Hub().feature(1318, ["a"], qa=False)
        h.release(2001, [1318], [1318])
        with self.assertRaisesRegex(ValueError, "Required check"):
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


if __name__ == "__main__":
    unittest.main()
