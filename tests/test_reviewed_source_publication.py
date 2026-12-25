"""Executor v2: owner-dispatched, non-deploying image publication with no owner comment, and signed executor tags."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))
import exec_tag_pin as ex  # noqa: E402
import rehearsal_context as rc  # noqa: E402
from reviewed_source_receipt import ReviewedSourceReceipt  # noqa: E402

OWNER = "SaurabhVermaIN"
SRC, CALLER = "c" * 40, "d" * 40


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.rows, self.posts = [], 0

    def api(self, path, method="GET", payload=None):
        if "deployments?" in path:
            return self.rows
        if method == "POST" and path.endswith("/deployments"):
            self.posts += 1
            row = {"id": self.posts, **payload}
            self.rows.append(row)
            return row
        raise AssertionError(path)

    def make(self, **changes):
        args = dict(api=self.api, raw_manifest=b'{"m":1}', source_sha=SRC, caller_sha=CALLER, run_id="9",
                    run_attempt="1", actor=OWNER, triggering_actor=OWNER)
        args.update(changes)
        return ReviewedSourceReceipt(**args)

    def test_owner_dispatch_publishes_once_and_records_the_run(self):
        r = self.make()
        r.verify()
        identity = r.consume()
        self.assertEqual(identity, r.receipt.receipt_id)
        self.assertEqual(self.rows[0]["payload"]["authorization"], f"fieldzilla-image-publication:{SRC}")
        r.verify()

    def test_only_the_owner_may_dispatch_or_trigger(self):
        for key in ("actor", "triggering_actor"):
            with self.assertRaises(ValueError):
                self.make(**{key: "someone-else"})

    def test_retries_and_bad_identities_are_refused(self):
        for bad in ({"run_attempt": "2"}, {"run_id": "0"}, {"source_sha": "x"}, {"caller_sha": "y" * 40}):
            with self.assertRaises(ValueError):
                self.make(**bad)

    def test_a_published_head_cannot_be_published_again(self):
        self.make().consume()
        with self.assertRaises(ValueError):
            self.make(run_id="10").verify()
        with self.assertRaises(ValueError):
            self.make(run_id="10").consume()

    def test_a_different_manifest_or_run_cannot_claim_the_record(self):
        r = self.make()
        r.consume()
        self.rows[0]["payload"]["manifest_sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            r.verify()

    def test_double_consumption_is_refused(self):
        r = self.make()
        r.consume()
        with self.assertRaises(ValueError):
            r.consume()

    def test_ambiguous_outcome_is_not_retried(self):
        r = self.make(api=lambda p, m="GET", d=None: [] if "deployments?" in p else {})
        with self.assertRaises(ValueError):
            r.consume()


class SignedTagTests(unittest.TestCase):
    ANNOT = {"verification": {"verified": True, "reason": "valid"}, "tagger": {"email": "Owner@Example.org"}}
    COMMITS = [{"author": {"login": OWNER}, "commit": {"author": {"email": "owner@example.org"},
                                                         "verification": {"verified": True}}}]

    def check(self, annotated=None, commits=None, **kw):
        ex.verify_signed_creator("fieldzilla-exec-v2", annotated or self.ANNOT, lambda path: commits or self.COMMITS, **kw)

    def test_owner_signed_tag_passes(self):
        self.check()

    def test_unsigned_or_invalid_signature_fails(self):
        for verification in ({}, {"verified": False, "reason": "unsigned"}, {"verified": True, "reason": "unknown_key"}):
            with self.assertRaises(ValueError):
                self.check({**self.ANNOT, "verification": verification})

    def test_signature_by_another_identity_fails(self):
        with self.assertRaises(ValueError):
            self.check({**self.ANNOT, "tagger": {"email": "other@example.org"}})

    def test_unverified_owner_commits_do_not_establish_the_email(self):
        commits = [{"author": {"login": OWNER}, "commit": {"author": {"email": "owner@example.org"},
                                                             "verification": {"verified": False}}}]
        with self.assertRaises(ValueError):
            self.check(commits=commits)

    def test_v1_stays_a_recorded_residual_and_later_versions_require_a_signature(self):
        self.assertFalse(ex.requires_signature("fieldzilla-exec-v1"))
        self.assertTrue(ex.requires_signature("fieldzilla-exec-v2"))
        self.assertTrue(ex.requires_signature("fieldzilla-exec-v10"))


class ContextTests(unittest.TestCase):
    def test_accepted_workflow_takes_exec_tags_and_the_receipt_lane_keeps_rc_tags(self):
        self.assertIn("fieldzilla-production-images-accepted.yml", rc.EXEC_WORKFLOWS)
        self.assertNotIn("fieldzilla-production-images.yml", rc.EXEC_WORKFLOWS)
        import re
        self.assertTrue(re.fullmatch(rc.EXEC_TAG, "fieldzilla-exec-v2"))
        self.assertFalse(re.fullmatch(rc.EXEC_TAG, "pr-qa-v1-rc600"))
        self.assertFalse(re.fullmatch(rc.RC_TAG, "fieldzilla-exec-v2"))

    def test_the_receipt_lane_still_refuses_an_executor_tag(self):
        manifest = {"scope": "production-images", "operation": "prepare", "caller_sha": "a" * 40, "base_sha": "b" * 40,
                    "central_sha": "c" * 40, "central_tag": "fieldzilla-exec-v2", "promotion_pr": 1,
                    "application": {"source_sha": "e" * 40}}
        with self.assertRaises(ValueError):
            rc.verify_image_context(manifest=manifest, environment={}, api=lambda p: {}, central_checkout_sha="c" * 40)

    def test_the_accepted_lane_refuses_an_rc_tag(self):
        manifest = {"scope": "production-images", "operation": "prepare", "caller_sha": "a" * 40, "base_sha": "b" * 40,
                    "central_sha": "c" * 40, "central_tag": "pr-qa-v1-rc600", "promotion_pr": 1,
                    "application": {"source_sha": "e" * 40}}
        with self.assertRaises(ValueError):
            rc.verify_accepted_image_context(manifest=manifest, environment={}, api=lambda p: {}, central_checkout_sha="c" * 40)


if __name__ == "__main__":
    unittest.main()


class WorkflowShapeTests(unittest.TestCase):
    """The accepted image workflow must keep the receipt lane's isolation while dropping only the owner comment."""

    @classmethod
    def setUpClass(cls):
        cls.text = (ROOT / ".github/workflows/fieldzilla-production-images-accepted.yml").read_text()
        cls.legacy = (ROOT / ".github/workflows/fieldzilla-production-images.yml").read_text()

    def test_no_owner_comment_input_and_the_executor_tag_is_the_only_accepted_tag(self):
        for forbidden in ("approval-comment-id", "APPROVAL_COMMENT", "diagnostic-only", "pr-qa-v1-rc"):
            self.assertNotIn(forbidden, self.text)
        self.assertIn("fieldzilla-exec-v[1-9][0-9]*", self.text)
        self.assertIn("exec_tag_pin.py --verify-bound", self.text)

    def test_every_runner_call_uses_reviewed_source_authority(self):
        calls = self.text.count("image_runner.py")
        self.assertEqual(calls, 4)
        self.assertEqual(self.text.count("--authority reviewed-source"), calls)

    def test_build_has_no_aws_and_publish_is_the_only_job_with_the_ecr_only_role(self):
        build, publish = self.text.split("  publish:\n")
        self.assertNotIn("configure-aws-credentials", build)
        self.assertEqual(self.text.count("role-to-assume:"), 1)
        self.assertIn("role/SynergieFieldzillaProductionImagePublisher", publish)
        self.assertIn("environment: synergie-app-production", publish)

    def test_nothing_deploys_or_mutates_ecs_iam_or_the_database(self):
        for word in ("ecs ", "update-service", "register-task-definition", "put-role-policy", "rds ", "migrate"):
            self.assertNotIn(word, self.text.lower().replace("fieldzilla-production-hosting", ""))

    def test_concurrency_dispatch_and_identity_guards_match_the_receipt_lane(self):
        self.assertIn("group: fieldzilla-production-hosting", self.text)
        self.assertIn("cancel-in-progress: false", self.text)
        for guard in ("GITHUB_EVENT_NAME'] == 'workflow_dispatch'", "GITHUB_RUN_ATTEMPT'] == '1'",
                      "GITHUB_REF'] == 'refs/heads/main'"):
            self.assertIn(guard, self.text)
            self.assertIn(guard, self.legacy)
