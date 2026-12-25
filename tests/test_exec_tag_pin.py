"""Executor tag verification: invariant-based, fails closed on any weakening, survives non-weakening edits."""

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))
import exec_tag_pin as ex  # noqa: E402

TAG, COMMIT, ANNOT = "fieldzilla-exec-v1", "a" * 40, "b" * 40
RULESET = {"id": 25061784, "target": "tag", "enforcement": "active", "bypass_actors": [],
           "conditions": {"ref_name": {"include": ["refs/tags/pr-qa-v1-rc*", ex.NAMESPACE], "exclude": []},
                          "repository_name": {"include": [".github"], "exclude": [], "protected": False}},
           "rules": [{"type": "update"}, {"type": "deletion"}]}


def world(ruleset=RULESET, annotated_commit=COMMIT, ref_type="tag", name=TAG):
    def lookup(path):
        if path == f"git/ref/tags/{TAG}":
            return {"ref": f"refs/tags/{TAG}", "object": {"type": ref_type, "sha": ANNOT}}
        if path == f"git/tags/{ANNOT}":
            return {"tag": name, "object": {"type": "commit", "sha": annotated_commit}}
        if path == "rulesets/25061784":
            return ruleset
        if path == f"compare/{COMMIT}...main":
            return {"status": "ahead"}
        if path.startswith("commits/") and path.endswith("/check-runs"):
            return {"check_runs": [{"name": n, "status": "completed", "conclusion": "success"}
                                   for n in ("Architecture Governance", "pr-qa / Pull Request Quality Assurance")]}
        raise AssertionError(path)

    def listing(path):
        return [{"merged_at": "2026-12-24T00:00:00Z", "merge_commit_sha": COMMIT,
                 "base": {"ref": "main", "repo": {"full_name": "Synergie-ITCI/.github"}}, "head": {"sha": COMMIT}}]
    return lookup, listing


def mutated(**changes):
    r = copy.deepcopy(RULESET)
    for key, value in changes.items():
        r[key] = value
    return r


class ExecTagTests(unittest.TestCase):
    def test_a_governed_protected_tag_verifies(self):
        ex.verify_exec_tag(TAG, COMMIT, *world())

    def test_a_non_weakening_ruleset_edit_does_not_invalidate_the_executor(self):
        r = mutated(updated_at="2027-01-01T00:00:00Z")
        r["conditions"]["ref_name"]["include"].append("refs/tags/roadsense-gate-d-v*")
        r["rules"].append({"type": "non_fast_forward"})
        ex.verify_exec_tag(TAG, COMMIT, *world(r))

    def test_every_weakening_fails_closed(self):
        weak = {
            "bypass actor": mutated(bypass_actors=[{"actor_id": 1}]),
            "not active": mutated(enforcement="evaluate"),
            "branch ruleset": mutated(target="branch"),
            "wrong ruleset": mutated(id=1),
            "no update": mutated(rules=[{"type": "deletion"}]),
            "no deletion": mutated(rules=[{"type": "update"}]),
            "namespace dropped": mutated(conditions={"ref_name": {"include": ["refs/tags/pr-qa-v1-rc*"], "exclude": []},
                                                     "repository_name": RULESET["conditions"]["repository_name"]}),
            "tag excluded": mutated(conditions={"ref_name": {"include": [ex.NAMESPACE], "exclude": [ex.NAMESPACE]},
                                                "repository_name": RULESET["conditions"]["repository_name"]}),
            "scope widened": mutated(conditions={"ref_name": RULESET["conditions"]["ref_name"],
                                                 "repository_name": {"include": ["~ALL"], "exclude": [], "protected": False}}),
        }
        for name, ruleset in weak.items():
            with self.subTest(case=name), self.assertRaises(ValueError):
                ex.verify_exec_tag(TAG, COMMIT, *world(ruleset))

    def test_tag_identity_failures(self):
        with self.assertRaisesRegex(ValueError, "annotated"):
            ex.verify_exec_tag(TAG, COMMIT, *world(ref_type="commit"))
        with self.assertRaisesRegex(ValueError, "does not resolve"):
            ex.verify_exec_tag(TAG, COMMIT, *world(annotated_commit="c" * 40))
        with self.assertRaisesRegex(ValueError, "does not resolve"):
            ex.verify_exec_tag(TAG, COMMIT, *world(name="fieldzilla-exec-v2"))

    def test_names_and_commits_are_exact(self):
        for bad in ("pr-qa-v1-rc598", "fieldzilla-exec-v0", "fieldzilla-exec-v1x", "fieldzilla-exec-v", "x/fieldzilla-exec-v1"):
            with self.subTest(tag=bad), self.assertRaises(ValueError):
                ex.verify_exec_tag(bad, COMMIT, *world())
        with self.assertRaises(ValueError):
            ex.verify_exec_tag(TAG, "main", *world())

    def test_a_commit_not_on_governed_main_is_refused(self):
        lookup, listing = world()
        with self.assertRaises(ValueError):
            ex.verify_exec_tag(TAG, COMMIT, lookup, lambda path: [])
        def diverged(path):
            return {"status": "diverged"} if path.startswith("compare/") else lookup(path)
        with self.assertRaises(ValueError):
            ex.verify_exec_tag(TAG, COMMIT, diverged, listing)

    def test_the_binder_workflow_uses_this_verifier_and_namespace_only(self):
        wf = (ROOT / ".github/workflows/fieldzilla-production-release-binder.yml").read_text()
        self.assertIn("fieldzilla-exec-v[1-9][0-9]*", wf)
        self.assertIn("exec_tag_pin.py --verify-bound", wf)
        self.assertNotIn("pr-qa-v1-rc", wf)


class PreflightAndCreatorTests(unittest.TestCase):
    def unused(self, **kw):
        lookup, listing = world(**kw)

        def absent(path):
            if path.startswith("git/ref/tags/"):
                raise ex.rp.NotFound("404")
            return lookup(path)
        return absent, listing

    def test_preflight_passes_for_an_unused_name_on_a_governed_commit(self):
        ex.preflight_exec_tag(TAG, COMMIT, *self.unused())

    def test_preflight_refuses_reuse_of_a_name_and_bad_inputs(self):
        with self.assertRaisesRegex(ValueError, "already in use"):
            ex.preflight_exec_tag(TAG, COMMIT, *world())
        with self.assertRaises(ValueError):
            ex.preflight_exec_tag("fieldzilla-exec-v0", COMMIT, *self.unused())
        with self.assertRaises(ValueError):
            ex.preflight_exec_tag(TAG, "main", *self.unused())

    def test_preflight_refuses_unprotected_namespace_or_ungoverned_commit(self):
        with self.assertRaises(ValueError):
            ex.preflight_exec_tag(TAG, COMMIT, *self.unused(ruleset=mutated(enforcement="disabled")))
        lookup, _ = self.unused()
        with self.assertRaises(ValueError):
            ex.preflight_exec_tag(TAG, COMMIT, lookup, lambda path: [])

    def test_a_service_error_is_not_proof_that_the_name_is_unused(self):
        lookup, listing = world()

        def failing(path):
            if path.startswith("git/ref/tags/"):
                raise ValueError("Live release verification unavailable (HTTP 503)")
            return lookup(path)
        with self.assertRaisesRegex(ValueError, "unavailable"):
            ex.preflight_exec_tag(TAG, COMMIT, failing, listing)

    def test_creator_must_be_the_owner_and_the_only_creation(self):
        def event(actor, ref=TAG):
            return {"type": "CreateEvent", "actor": {"login": actor}, "payload": {"ref_type": "tag", "ref": ref}}
        ex.verify_creator(TAG, [event("SaurabhVermaIN"), event("someone", "fieldzilla-exec-v2")])
        for events in ([], [event("someone-else")], [event("SaurabhVermaIN"), event("SaurabhVermaIN")]):
            with self.subTest(events=events), self.assertRaises(ValueError):
                ex.verify_creator(TAG, events)

    def test_release_workflow_accepts_exec_tags_only_through_the_preflight(self):
        wf = (ROOT / ".github/workflows/pr-qa-release.yml").read_text()
        self.assertIn("fieldzilla-exec-v[1-9][0-9]*", wf)
        self.assertIn("exec_tag_pin.py --preflight", wf)
        self.assertIn('test "${ACTOR}" = "SaurabhVermaIN"', wf)


if __name__ == "__main__":
    unittest.main()
