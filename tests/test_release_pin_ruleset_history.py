"""Approved ruleset history: older releases verify only while the CURRENT approved snapshot still protects them."""

import copy
import fnmatch
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pr-qa"))
from release_pin import approved_wildcard_policy, verify_live_release  # noqa: E402

MANIFEST = json.loads((ROOT / "policy/framework-releases.json").read_text())
APPROVED = MANIFEST["tag_protection_policies"]["wildcard_namespace"]["approved_rulesets"]
OLD = next(p for p in APPROVED if p["current"] is False)
CURRENT = next(p for p in APPROVED if p["current"] is True)
RELEASE, COMMIT = "pr-qa-v1-rc597", "9" * 40


def live(overrides=None):
    ruleset = {
        "id": CURRENT["ruleset_id"], "updated_at": CURRENT["ruleset_updated_at"], "target": "tag",
        "enforcement": "active", "bypass_actors": [],
        "conditions": {"ref_name": {"include": list(CURRENT["include"]), "exclude": []},
                       "repository_name": {"include": [".github"], "exclude": [], "protected": False}},
        "rules": [{"type": "update"}, {"type": "deletion"}],
    }
    ruleset.update(overrides or {})
    return ruleset


def run(entry_timestamp, ruleset, manifest=MANIFEST):
    entry = {"commit": COMMIT, "ruleset_id": CURRENT["ruleset_id"], "ruleset_updated_at": entry_timestamp,
             "bypass_actors": [], "protection_mode": "wildcard_namespace"}
    ref = {"ref": f"refs/tags/{RELEASE}", "object": {"type": "commit", "sha": COMMIT}}

    def lookup(path):
        if path == f"git/ref/tags/{RELEASE}":
            return ref
        if path == f"rulesets/{CURRENT['ruleset_id']}":
            return ruleset
        raise AssertionError(path)

    verify_live_release(RELEASE, entry, lookup, manifest)


class HistoryTests(unittest.TestCase):
    def test_exactly_one_current_snapshot_and_history_is_ordered(self):
        self.assertEqual(sum(p["current"] for p in APPROVED), 1)
        self.assertEqual(OLD["include"], ["refs/tags/pr-qa-v1-rc*"])
        self.assertEqual(CURRENT["include"], ["refs/tags/pr-qa-v1-rc*", "refs/tags/fieldzilla-exec-v*"])

    def test_an_older_release_passes_while_the_current_snapshot_protects_its_tag(self):
        run(OLD["ruleset_updated_at"], live())

    def test_a_release_recorded_under_the_current_snapshot_passes(self):
        run(CURRENT["ruleset_updated_at"], live())

    def test_the_executor_namespace_is_covered_by_the_current_snapshot_only(self):
        ref = "refs/tags/fieldzilla-exec-v1"
        self.assertTrue(any(fnmatch.fnmatchcase(ref, p) for p in CURRENT["include"]))
        self.assertFalse(any(fnmatch.fnmatchcase(ref, p) for p in OLD["include"]))

    def test_a_timestamp_matching_no_approved_entry_fails(self):
        with self.assertRaisesRegex(ValueError, "not approved"):
            run("2026-11-01T00:00:00.000+00:00", live())

    def test_live_ruleset_must_equal_the_current_snapshot(self):
        cases = {
            "unapproved include": live({"conditions": {"ref_name": {"include": CURRENT["include"] + ["refs/tags/other*"], "exclude": []},
                                                       "repository_name": {"include": [".github"], "exclude": [], "protected": False}}}),
            "dropped namespace": live({"conditions": {"ref_name": {"include": OLD["include"], "exclude": []},
                                                      "repository_name": {"include": [".github"], "exclude": [], "protected": False}}}),
            "bypass actor": live({"bypass_actors": [{"actor_id": 1}]}),
            "missing deletion": live({"rules": [{"type": "update"}]}),
            "missing update": live({"rules": [{"type": "deletion"}]}),
            "not active": live({"enforcement": "evaluate"}),
            "later edit": live({"updated_at": "2026-12-25T00:00:00.000+00:00"}),
        }
        for name, ruleset in cases.items():
            for stamp in (OLD["ruleset_updated_at"], CURRENT["ruleset_updated_at"]):
                with self.subTest(case=name, recorded=stamp), self.assertRaises(ValueError):
                    run(stamp, ruleset)

    def test_policy_without_exactly_one_current_fails_closed(self):
        for mutate in (lambda a: [dict(p, current=False) for p in a],
                       lambda a: [dict(p, current=True) for p in a]):
            manifest = copy.deepcopy(MANIFEST)
            manifest["tag_protection_policies"]["wildcard_namespace"]["approved_rulesets"] = mutate(APPROVED)
            with self.assertRaisesRegex(ValueError, "exactly one current"):
                run(CURRENT["ruleset_updated_at"], live(), manifest)

    def test_an_unreviewed_historical_snapshot_is_refused(self):
        manifest = copy.deepcopy(MANIFEST)
        manifest["tag_protection_policies"]["wildcard_namespace"]["approved_rulesets"][0]["include"] = ["refs/tags/*"]
        with self.assertRaises(ValueError):
            run(OLD["ruleset_updated_at"], live(), manifest)

    def test_duplicate_equivalent_timestamps_fail(self):
        manifest = copy.deepcopy(MANIFEST)
        rows = manifest["tag_protection_policies"]["wildcard_namespace"]["approved_rulesets"]
        twin = dict(rows[0], current=False, ruleset_updated_at="2026-10-14T07:49:05.354+00:00")
        rows.append(twin)
        with self.assertRaisesRegex(ValueError, "not approved"):
            run(OLD["ruleset_updated_at"], live(), manifest)

    def test_a_historical_snapshot_that_no_longer_covers_the_tag_is_refused(self):
        manifest = copy.deepcopy(MANIFEST)
        rows = manifest["tag_protection_policies"]["wildcard_namespace"]["approved_rulesets"]
        rows[0]["include"] = ["refs/tags/fieldzilla-exec-v*"]
        rows[0]["config_fingerprint"] = __import__("release_pin").ruleset_config_fingerprint(
            __import__("release_pin").wildcard_policy_snapshot(rows[0]))
        # not in the approved include allow-list, so refused whatever its fingerprint says
        with self.assertRaises(ValueError):
            run(OLD["ruleset_updated_at"], live(), manifest)

    def test_a_recalculated_fingerprint_does_not_make_an_unapproved_include_pass(self):
        manifest = copy.deepcopy(MANIFEST)
        rows = manifest["tag_protection_policies"]["wildcard_namespace"]["approved_rulesets"]
        rows[0]["include"] = ["refs/tags/*"]
        rows[0]["config_fingerprint"] = __import__("release_pin").ruleset_config_fingerprint(
            __import__("release_pin").wildcard_policy_snapshot(rows[0]))
        with self.assertRaises(ValueError):
            run(OLD["ruleset_updated_at"], live(), manifest)

    def test_dropping_the_pr_qa_namespace_fails_for_every_release(self):
        only_exec = live({"conditions": {"ref_name": {"include": ["refs/tags/fieldzilla-exec-v*"], "exclude": []},
                                         "repository_name": {"include": [".github"], "exclude": [], "protected": False}}})
        for stamp in (OLD["ruleset_updated_at"], CURRENT["ruleset_updated_at"]):
            with self.subTest(recorded=stamp), self.assertRaises(ValueError):
                run(stamp, only_exec)

    def test_repository_scoped_view_still_fails_on_any_later_edit(self):
        repo_view = live()
        del repo_view["conditions"]["repository_name"]
        run(CURRENT["ruleset_updated_at"], repo_view)
        repo_view["updated_at"] = "2026-12-25T00:00:00.000+00:00"
        with self.assertRaises(ValueError):
            run(CURRENT["ruleset_updated_at"], repo_view)

    def test_publisher_style_lookup_without_a_timestamp_returns_the_current_snapshot(self):
        self.assertIs(approved_wildcard_policy(RELEASE, {"ruleset_id": CURRENT["ruleset_id"]}, MANIFEST)["current"], True)


if __name__ == "__main__":
    unittest.main()
