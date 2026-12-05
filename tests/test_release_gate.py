import copy
import importlib.util
import unittest
from datetime import datetime, timezone
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "release_gate", Path(__file__).resolve().parents[1] / "tools" / "release_gate.py")
gate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gate)

NEW, OLD, TREE = "a" * 40, "b" * 40, "c" * 40
ART, PREV = "d" * 64, "e" * 64
NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
OWNER = {"login": "SaurabhVermaIN", "id": 52234089}


MIGRATION = {"name": "023_add_note", "sha256": "1" * 64}


def facts():
    return {
        "candidate": {"repository": "Synergie-ITCI/app", "sha": NEW, "tree": TREE,
                      "artifact_sha256": ART, "migrations": [dict(MIGRATION)]},
        "staging_branch_sha": NEW, "merged_main_tree": TREE,
        "staging": {"sha": NEW, "artifact_sha256": ART, "healthy": True,
                    "verified_at": "2026-12-05T10:00:00Z"},
        "required_checks": ["pr-qa"], "check_results": {"pr-qa": "success"},
        "approval": {"kind": "dispatch", "id": 7, "actor": dict(OWNER), "candidate_sha": NEW,
                     "candidate_artifact_sha256": ART, "run_attempt": 1, "ref": "refs/heads/main", "event": "workflow_dispatch",
                     "at": "2026-12-05T11:00:00Z"},
        "promotion_author": dict(OWNER), "consumed_approvals": [],
        "production": {"live_sha": OLD, "rollback_sha": OLD, "rollback_artifact_sha256": PREV},
        "database": {"pending": [dict(MIGRATION, risk=[], runnable=True)], "rehearsed": [dict(MIGRATION)],
                     "dependency_changes": False, "edited_applied": []},
    }


def review(f):
    f["promotion_author"] = {"login": "dev", "id": 1}
    f["approval"] = {"kind": "review", "id": 8, "actor": dict(OWNER), "state": "APPROVED",
                     "commit_id": NEW, "at": "2026-12-05T11:00:00Z"}


class AuthorizeTests(unittest.TestCase):
    def test_owner_dispatch_and_owner_review_pass(self):
        self.assertEqual(gate.authorize(facts(), NOW), [])
        f = facts()
        review(f)
        self.assertEqual(gate.authorize(f, NOW), [])

    def test_every_altered_fact_is_refused(self):
        cases = {
            "staging moved": ("staging_branch_sha", OLD),
            "main differs": ("merged_main_tree", "f" * 40),
            "other artifact on staging": ("staging.artifact_sha256", PREV),
            "other commit on staging": ("staging.sha", OLD),
            "unhealthy": ("staging.healthy", "yes"),
            "no checks": ("required_checks", []),
            "failed check": ("check_results", {"pr-qa": "failure"}),
            "skipped check": ("check_results", {"pr-qa": "skipped"}),
            "other actor": ("approval.actor", {"login": "dev", "id": 1}),
            "login without id": ("approval.actor", {"login": "SaurabhVermaIN", "id": 1}),
            "other candidate": ("approval.candidate_sha", OLD),
            "rerun": ("approval.run_attempt", 2),
            "branch dispatch": ("approval.ref", "refs/heads/feature"),
            "pushed not dispatched": ("approval.event", "push"),
            "unknown kind": ("approval.kind", "comment"),
            "before staging": ("approval.at", "2026-12-05T09:00:00Z"),
            "expired": ("staging.verified_at", "2026-12-01T00:00:00Z"),
            "no zone": ("approval.at", "2026-12-05T11:00:00"),
            "reused": ("consumed_approvals", [7]),
            "wrong rollback": ("production.rollback_sha", NEW),
            "no rollback artifact": ("production.rollback_artifact_sha256", ""),
            "other artifact approved": ("approval.candidate_artifact_sha256", PREV),
            "destructive, not accepted": ("database.pending", [dict(MIGRATION, risk=["DROP"], runnable=True)]),
            "unclassified migration": ("database.pending", [dict(MIGRATION, risk=None, runnable=True)]),
            "unrunnable migration": ("database.pending", [dict(MIGRATION, risk=[], runnable=False)]),
            "unrehearsed migration": ("database.rehearsed", []),
            "undisclosed migration": ("candidate.migrations", []),
            "migration changed after rehearsal": ("database.rehearsed",
                                                  [dict(MIGRATION, sha256="2" * 64)]),
            "edited applied migration": ("database.edited_applied", ["001_x"]),
            "dependencies changed": ("database.dependency_changes", True),
            "short sha": ("candidate.sha", "abc"),
            "no digest": ("candidate.artifact_sha256", ""),
        }
        for name, (path, value) in cases.items():
            with self.subTest(name):
                f = facts()
                if name == "expired":
                    f["approval"]["at"] = "2026-12-02T00:00:00Z"
                *parents, leaf = path.split(".")
                target = f
                for key in parents:
                    target = target[key]
                target[leaf] = value
                self.assertTrue(gate.authorize(f, NOW))

    def test_one_approval_covers_a_destructive_migration_it_accepts(self):
        f = facts()
        f["database"]["pending"][0]["risk"] = ["DROP TABLE t"]
        f["approval"]["accepts_destructive"] = True
        self.assertEqual(gate.authorize(f, NOW), [])
        review(f)
        self.assertIn("does not accept", gate.authorize(f, NOW)[0])

    def test_override_replaces_the_approval_within_its_scope_only(self):
        def override(**changes):
            f = facts()
            f["approval"] = dict({"kind": "override", "id": "override:abc", "candidate_sha": NEW,
                                  "candidate_artifact_sha256": ART, "uses": 1, "waive": []}, **changes)
            return f

        self.assertEqual(gate.authorize(override(), NOW), [])
        self.assertTrue(gate.authorize(override(candidate_sha=OLD), NOW))
        self.assertTrue(gate.authorize(override(candidate_artifact_sha256=PREV), NOW))
        spent = override()
        spent["consumed_approvals"] = ["override:abc"]
        self.assertIn("no uses left", gate.authorize(spent, NOW)[0])
        spent["approval"]["uses"] = 2
        self.assertEqual(gate.authorize(spent, NOW), [])
        for rule, change in (("required-checks", ("check_results", {"pr-qa": "failure"})),
                             ("staging", ("staging_branch_sha", OLD))):
            f = override()
            f[change[0]] = change[1]
            self.assertTrue(gate.authorize(f, NOW), rule)
            f["approval"]["waive"] = [rule]
            self.assertEqual(gate.authorize(f, NOW), [], rule)
        f = override(waive=["staging", "required-checks", "unrehearsed-migrations",
                            "destructive-migrations", "unrecorded-live", "retain-backup"])
        for key, value in (("merged_main_tree", "f" * 40), ("database", dict(f["database"], edited_applied=["x"]))):
            self.assertTrue(gate.authorize(dict(f, **{key: value}), NOW), key)

    def test_review_rules(self):
        for key, value in (("state", "COMMENTED"), ("commit_id", OLD)):
            f = facts()
            review(f)
            f["approval"][key] = value
            self.assertTrue(gate.authorize(f, NOW))

    def test_authorship_never_disqualifies_the_owner(self):
        for make in (lambda f: None, review):
            f = facts()
            make(f)
            f["promotion_author"] = dict(OWNER)
            self.assertEqual(gate.authorize(f, NOW), [])

    def test_any_missing_fact_is_refused(self):
        for key in facts():
            if key == "promotion_author":
                continue  # authorship does not affect authorization
            with self.subTest(key):
                f = facts()
                del f[key]
                self.assertTrue(gate.authorize(f, NOW))


class Host:
    def __init__(self, **fail):
        self.current, self.fail, self.calls = OLD, fail, []

    def live(self):
        return self.current

    def backup(self):
        self.calls.append("backup")
        return not self.fail.get("backup")

    def install(self, sha, digest):
        self.calls.append("install")
        self.current = sha
        if self.fail.get("install"):
            raise self.fail["install"]

    def healthy(self):
        return self.current not in self.fail.get("unhealthy", ())

    def restore(self, sha):
        self.calls.append("restore")
        if self.fail.get("restore"):
            raise RuntimeError("restore")
        self.current = sha


class DeployTests(unittest.TestCase):
    def run_deploy(self, host):
        return gate.deploy(facts()["candidate"], OLD, host)[0]

    def test_success_backs_up_before_installing(self):
        host = Host()
        self.assertEqual(self.run_deploy(host), "deployed")
        self.assertEqual(host.calls, ["backup", "install"])

    def test_nothing_changes_when_preflight_fails(self):
        for host in (Host(backup=True), Host()):
            if not host.fail:
                host.current = "9" * 40
            self.assertEqual(self.run_deploy(host), "refused")
            self.assertNotIn("install", host.calls)

    def test_failures_restore_the_previous_release(self):
        for fail in ({"unhealthy": (NEW,)}, {"install": RuntimeError("x")},
                     {"install": KeyboardInterrupt()}):
            host = Host(**fail)
            self.assertEqual(self.run_deploy(host), "rolled_back")
            self.assertEqual(host.current, OLD)

    def test_failed_rollback_is_reported_as_such(self):
        for fail in ({"unhealthy": (NEW, OLD)}, {"unhealthy": (NEW,), "restore": True}):
            self.assertEqual(self.run_deploy(Host(**fail)), "rollback_failed")


if __name__ == "__main__":
    unittest.main()
