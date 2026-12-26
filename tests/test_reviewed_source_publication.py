"""Executor v2: owner-dispatched, non-deploying image publication with no owner comment, and signed executor tags."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))
sys.path.insert(0, str(ROOT / "tests"))
import exec_tag_pin as ex  # noqa: E402
import rehearsal_context as rc  # noqa: E402
from image_publication import Publisher  # noqa: E402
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


def _keygen(folder, name):
    import subprocess
    key = Path(folder) / name
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
    return key, Path(str(key) + ".pub").read_text().strip().rsplit(" ", 1)[0]


_COUNTER = __import__('itertools').count()


def _signed_tag(folder, key, *, tag="fieldzilla-exec-v2", commit="a" * 40, namespace="git", obj=None):
    """Build a git tag object exactly as `git tag -s` with an SSH key does, plus the API view of it."""
    import hashlib
    import subprocess
    payload = (f"object {obj or commit}\ntype commit\ntag {tag}\ntagger Owner <o@example.org> 1766700000 +0000\n\n"
               "FieldZilla governed executor\n")
    import itertools
    payload_file = Path(folder) / f"{key.name}-{next(_COUNTER)}.payload"
    payload_file.write_text(payload)
    subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(key), "-n", namespace, str(payload_file)], check=True)
    signature = Path(str(payload_file) + ".sig").read_text()
    body = payload.encode() + signature.encode()
    sha = hashlib.sha1(b"tag %d\0" % len(body) + body).hexdigest()
    return sha, {"verification": {"verified": False, "reason": "no_user", "signature": signature, "payload": payload}}


def _policy(keys, principal="SaurabhVermaIN", schema=1):
    import base64
    import json
    content = base64.b64encode(json.dumps({"schema": schema, "principal": principal, "ssh_public_keys": keys}).encode()).decode()
    seen = []

    def lookup(path):
        seen.append(path)
        return {"encoding": "base64", "content": content}
    lookup.seen = seen
    return lookup


class ReceiptRaceTests(unittest.TestCase):
    """The list-then-create sequence is not atomic; the contract is that races and lag can only stop publication."""

    def make(self, api, **kw):
        args = dict(api=api, raw_manifest=b'{"m":1}', source_sha=SRC, caller_sha=CALLER, run_id="9", run_attempt="1",
                    actor=OWNER, triggering_actor=OWNER, sleep=lambda _s: None)
        args.update(kw)
        return ReviewedSourceReceipt(**args)

    def test_two_racers_that_both_pass_the_check_and_both_create_both_stop(self):
        rows = []
        rival_payload = {"authorization": f"fieldzilla-image-publication:{SRC}", "manifest_sha256": ReviewedSourceReceipt(
            api=lambda *a, **k: [], raw_manifest=b'{"m":1}', source_sha=SRC, caller_sha=CALLER, run_id="10",
            run_attempt="1", actor=OWNER, triggering_actor=OWNER).digest, "run_id": "10", "run_attempt": 1, "caller_sha": CALLER}

        def api(path, method="GET", payload=None):
            if "deployments?" in path:
                return list(rows)
            rows.append({"id": 1, **payload})
            rows.append({"id": 2, "payload": rival_payload})  # the rival's create lands in the same instant
            return rows[0]

        first = self.make(api)
        with self.assertRaises(ValueError) as stopped:
            first.consume()
        self.assertIn("contested", str(stopped.exception))
        rival = self.make(api, run_id="10")
        rival.receipt_id = 2
        with self.assertRaises(ValueError):
            rival._confirm()  # the rival sees two rows as well: neither publishes

    def test_a_row_created_between_check_and_create_makes_the_creator_stop(self):
        rows = []

        def api(path, method="GET", payload=None):
            if "deployments?" in path:
                return list(rows)
            rows.append({"id": 77, "payload": {"authorization": f"fieldzilla-image-publication:{SRC}",
                                               "manifest_sha256": "0" * 64, "run_id": "55", "run_attempt": 1,
                                               "caller_sha": CALLER}})
            rows.append({"id": 78, **payload})
            return rows[-1]

        with self.assertRaises(ValueError):
            self.make(api).consume()

    def test_delayed_visibility_is_tolerated_for_a_bounded_time_then_stops(self):
        rows, lag = [], {"left": 2}

        def api(path, method="GET", payload=None):
            if "deployments?" in path:
                if rows and lag["left"] > 0:
                    lag["left"] -= 1
                    return []
                return list(rows)
            row = {"id": 1, **payload}
            rows.append(row)
            return row

        sleeps = []
        receipt = self.make(api, sleep=sleeps.append)
        self.assertEqual(receipt.consume(), 1)
        self.assertEqual(len(sleeps), 2)
        rows.clear()
        lag["left"] = 10**6
        with self.assertRaises(ValueError) as stopped:
            self.make(api, sleep=sleeps.append).consume()
        self.assertIn("reviewed recovery", str(stopped.exception))

    def test_failure_after_creation_leaves_a_record_that_blocks_every_retry(self):
        rows = []

        def api(path, method="GET", payload=None):
            if "deployments?" in path:
                if rows:
                    raise TypeError("listing failed after the record was created")
                return []
            rows.append({"id": 1, **payload})
            return rows[-1]

        with self.assertRaises(TypeError):
            self.make(api).consume()
        self.assertEqual(len(rows), 1)
        fresh = lambda path, method="GET", payload=None: list(rows) if "deployments?" in path else self.fail("must not create")
        for attempt in ("11", "12"):
            with self.assertRaises(ValueError):
                self.make(fresh, run_id=attempt).consume()

    def test_every_central_production_workflow_that_can_mutate_shares_one_non_cancelling_lock(self):
        workflows = ROOT / ".github/workflows"
        for name in ("fieldzilla-production-images.yml", "fieldzilla-production-images-accepted.yml",
                     "fieldzilla-production-api-only.yml", "fieldzilla-production-release-binder.yml",
                     "fieldzilla-production-application.yml", "fieldzilla-production-hosting.yml"):
            text = (workflows / name).read_text()
            self.assertIn("group: fieldzilla-production-hosting\n", text, name)
            self.assertIn("cancel-in-progress: false", text, name)


class SignedTagTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.owner_key, self.owner_pub = _keygen(self.dir.name, "owner")
        self.other_key, self.other_pub = _keygen(self.dir.name, "other")

    def verify(self, sha, annotated, keys, tag="fieldzilla-exec-v2", commit="a" * 40):
        lookup = _policy(keys)
        ex.verify_signed_creator(tag, sha, annotated, lookup, commit=commit)
        return lookup

    def test_a_tag_signed_by_the_pinned_owner_key_passes_and_policy_is_read_from_main(self):
        sha, annotated = _signed_tag(self.dir.name, self.owner_key)
        lookup = self.verify(sha, annotated, [self.owner_pub])
        self.assertEqual(lookup.seen, ["contents/policy/executor-signers.json?ref=main"])

    def test_another_key_even_if_github_calls_it_verified_is_refused(self):
        sha, annotated = _signed_tag(self.dir.name, self.other_key)
        annotated["verification"].update(verified=True, reason="valid")
        with self.assertRaises(ValueError):
            self.verify(sha, annotated, [self.owner_pub])

    def test_no_pinned_key_means_no_v2_executor_can_verify(self):
        sha, annotated = _signed_tag(self.dir.name, self.owner_key)
        with self.assertRaises(ValueError):
            self.verify(sha, annotated, [])

    def test_unsigned_malformed_or_other_format_signatures_are_refused(self):
        sha, annotated = _signed_tag(self.dir.name, self.owner_key)
        for change in ({"signature": None}, {"payload": None}, {"signature": "-----BEGIN PGP SIGNATURE-----\nx"}):
            bad = {"verification": {**annotated["verification"], **change}}
            with self.assertRaises(ValueError):
                self.verify(sha, bad, [self.owner_pub])

    def test_a_tampered_payload_or_a_different_object_id_is_refused(self):
        sha, annotated = _signed_tag(self.dir.name, self.owner_key)
        tampered = {"verification": {**annotated["verification"],
                                     "payload": annotated["verification"]["payload"].replace("a" * 40, "b" * 40)}}
        with self.assertRaises(ValueError):
            self.verify(sha, tampered, [self.owner_pub])
        with self.assertRaises(ValueError):
            self.verify("0" * 40, annotated, [self.owner_pub])

    def test_the_signed_name_must_be_this_tag_and_the_namespace_must_be_git(self):
        sha, annotated = _signed_tag(self.dir.name, self.owner_key, tag="fieldzilla-exec-v3")
        with self.assertRaises(ValueError):
            self.verify(sha, annotated, [self.owner_pub], tag="fieldzilla-exec-v2")
        sha, annotated = _signed_tag(self.dir.name, self.owner_key, namespace="synergie-release-override")
        with self.assertRaises(ValueError):
            self.verify(sha, annotated, [self.owner_pub])

    def test_the_signed_object_must_be_exactly_the_requested_commit(self):
        sha, annotated = _signed_tag(self.dir.name, self.owner_key)
        self.verify(sha, annotated, [self.owner_pub], commit="a" * 40)
        for other in ("b" * 40, "A" * 40, "", "a" * 39):
            with self.assertRaises(ValueError):
                self.verify(sha, annotated, [self.owner_pub], commit=other)
        # a validly signed tag for another commit cannot be presented for this one
        sha2, annotated2 = _signed_tag(self.dir.name, self.owner_key, commit="c" * 40)
        with self.assertRaises(ValueError):
            self.verify(sha2, annotated2, [self.owner_pub], commit="a" * 40)

    def test_malformed_signer_policy_fails_closed(self):
        sha, annotated = _signed_tag(self.dir.name, self.owner_key)
        for keys, kw in (([self.owner_pub + "\nattacker"], {}), (["not a key"], {}), ([self.owner_pub], {"schema": 2}),
                         ([self.owner_pub], {"principal": "bad principal"})):
            lookup = _policy(keys, **kw)
            with self.assertRaises(ValueError):
                ex.verify_signed_creator("fieldzilla-exec-v2", sha, annotated, lookup, commit="a" * 40)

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
        self.assertTrue(re.fullmatch(rc.EXEC_TAG, "fieldzilla-exec-v12"))
        for refused in ("pr-qa-v1-rc600", "fieldzilla-exec-v1", "fieldzilla-exec-v0", "fieldzilla-exec-v01", "fieldzilla-exec-v1x"):
            self.assertFalse(re.fullmatch(rc.EXEC_TAG, refused), refused)
        self.assertFalse(re.fullmatch(rc.RC_TAG, "fieldzilla-exec-v2"))

    def test_the_receipt_lane_still_refuses_an_executor_tag(self):
        manifest = {"scope": "production-images", "operation": "prepare", "caller_sha": "a" * 40, "base_sha": "b" * 40,
                    "central_sha": "c" * 40, "central_tag": "fieldzilla-exec-v2", "promotion_pr": 1,
                    "application": {"source_sha": "e" * 40}}
        with self.assertRaises(ValueError):
            rc.verify_image_context(manifest=manifest, environment={}, api=lambda p: {}, central_checkout_sha="c" * 40)

    def test_the_accepted_lane_refuses_unsigned_v1_at_the_workflow_boundary(self):
        manifest = {"scope": "production-images", "operation": "prepare", "caller_sha": "a" * 40, "base_sha": "b" * 40,
                    "central_sha": "c" * 40, "central_tag": "fieldzilla-exec-v1", "promotion_pr": 1,
                    "application": {"source_sha": "e" * 40}}
        with self.assertRaises(ValueError):
            rc.verify_accepted_image_context(manifest=manifest, environment={}, api=lambda p: {}, central_checkout_sha="c" * 40)
        text = (ROOT / ".github/workflows/fieldzilla-production-images-accepted.yml").read_text()
        self.assertNotIn("fieldzilla-exec-v[1-9][0-9]*", text)
        self.assertEqual(text.count("fieldzilla-exec-v(?:[2-9]|[1-9][0-9]+)"), 3)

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
        self.assertIn("fieldzilla-exec-v(?:[2-9]|[1-9][0-9]+)", self.text)
        self.assertIn("exec_tag_pin.py --verify-bound", self.text)

    def test_every_runner_call_uses_reviewed_source_authority(self):
        calls = self.text.count("image_runner.py")
        self.assertEqual(calls, 5)  # prepare, validate, build, load, publish
        self.assertEqual(self.text.count("--authority reviewed-source"), calls)
        self.assertNotIn("approval-comment-id", self.text)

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


class EntryPointLockTests(unittest.TestCase):
    """Source proof that no installed entry point can use a production role outside the one non-cancelling lock."""

    def test_every_central_workflow_that_can_assume_a_role_in_the_production_environment_shares_the_lock(self):
        found = []
        for path in sorted((ROOT / ".github/workflows").glob("*.yml")):
            text = path.read_text()
            reaches_production = "synergie-app-production" in text and (
                "role-to-assume" in text or "role/SynergieFieldzillaProduction" in text)
            if reaches_production or "image_runner.py" in text:
                found.append(path.name)
                self.assertIn("group: fieldzilla-production-hosting\n", text, path.name)
                self.assertIn("cancel-in-progress: false", text, path.name)
        for required in ("fieldzilla-production-images.yml", "fieldzilla-production-images-accepted.yml",
                         "fieldzilla-production-candidate-images.yml", "fieldzilla-production-api-only.yml",
                         "fieldzilla-production-release-binder.yml", "fieldzilla-production-application.yml",
                         "fieldzilla-production-hosting.yml", "fieldzilla-production-admin-only.yml"):
            self.assertIn(required, found)

    def test_the_two_image_lanes_cannot_both_publish_one_head_because_tags_are_immutable_and_checked_first(self):
        # The lanes use different records, so the lock is the primary guard; immutability plus the existing-image
        # preflight is the backstop if the lock were ever bypassed.
        import image_publication as ip
        text = (ROOT / "scripts/fieldzilla-production/image_publication.py").read_text()
        self.assertIn("IMMUTABLE", text)
        self.assertTrue(hasattr(ip.Publisher, "preflight"))


class InterruptedPublicationRehearsal(unittest.TestCase):
    """Fake ECR and fake deployment history: interrupted publish, delayed visibility, then reviewed recovery."""

    def harness(self, source):
        import test_production_image_publication as tp
        case = tp.PublicationTests("test_registry_acknowledges_both_exact_images_without_deployment")
        case.setUp()
        case.source = source
        case.request["application"]["source_sha"] = source
        case.request["expires_at"] = "2026-12-26T00:00:00Z"
        return case

    def receipt(self, rows, source, run, lag=0, sleeps=None):
        state = {"lag": lag}

        def api(path, method="GET", payload=None):
            if "deployments?" in path:
                if rows and state["lag"] > 0:
                    state["lag"] -= 1
                    return []
                return list(rows)
            row = {"id": len(rows) + 1, **payload}
            rows.append(row)
            return row

        return ReviewedSourceReceipt(api=api, raw_manifest=b'{"m":1}', source_sha=source, caller_sha=CALLER, run_id=run,
                                     run_attempt="1", actor=OWNER, triggering_actor=OWNER,
                                     sleep=(sleeps.append if sleeps is not None else (lambda _s: None)))

    def test_interrupted_publish_blocks_a_rerun_and_recovery_is_a_new_reviewed_head(self):
        import tempfile
        rows, sleeps = [], []
        first = self.harness("a" * 40)
        pushes = {"n": 0}
        real_docker = first.docker

        def flaky(operation, *args):
            if operation == "push":
                pushes["n"] += 1
                if pushes["n"] == 2:
                    raise RuntimeError("interrupted before the second image")
            return real_docker(operation, *args)

        receipt = self.receipt(rows, "a" * 40, "9", lag=2, sleeps=sleeps)
        with tempfile.TemporaryDirectory() as folder:
            engine = Publisher(first.request, first.configs, aws=first.aws, docker=flaky, authorize=receipt.verify,
                               journal=Path(folder) / "journal")
            try:
                engine.preflight()
                with self.assertRaises(RuntimeError):
                    engine.publish(receipt.consume)
            finally:
                engine.close()
        self.assertEqual(len(rows), 1)                      # the record was created before any push
        self.assertEqual(len(sleeps), 2)                    # delayed visibility was tolerated, bounded
        self.assertIsNotNone(first.images["api"])           # partial state: one image only
        self.assertIsNone(first.images["admin-web"])
        for run in ("10", "11"):                            # reruns of the same head are refused, nothing pushed
            again = self.harness("a" * 40)
            again.images = dict(first.images)
            with self.assertRaises(ValueError):
                self.receipt(rows, "a" * 40, run).verify()
            self.assertEqual(again.calls.count(("docker", "push")), 0)
        # reviewed recovery: a new reviewed head has its own record and publishes both images; the old tag is untouched
        second = self.harness("b" * 40)
        receipt2 = self.receipt(rows, "b" * 40, "12")
        with tempfile.TemporaryDirectory() as folder:
            engine = Publisher(second.request, second.configs, aws=second.aws, docker=second.docker,
                               authorize=receipt2.verify, journal=Path(folder) / "journal")
            try:
                engine.preflight()
                engine.publish(receipt2.consume)
            finally:
                engine.close()
        self.assertEqual(set(engine.acknowledged), {"api", "admin-web"})
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["payload"]["authorization"], "fieldzilla-image-publication:" + "a" * 40)
        self.assertEqual(rows[1]["payload"]["authorization"], "fieldzilla-image-publication:" + "b" * 40)

class PublisherTrustTests(unittest.TestCase):
    def test_batch_e_adds_exactly_one_exact_workflow_and_changes_nothing_else(self):
        import image_publication as ip
        legacy = ip.publisher_trust("pr-qa-v1-rc597")
        target = ip.publisher_trust_with_accepted("pr-qa-v1-rc597", "fieldzilla-exec-v2")
        key = "token.actions.githubusercontent.com:job_workflow_ref"
        a, b = legacy["Statement"][0]["Condition"]["StringEquals"], target["Statement"][0]["Condition"]["StringEquals"]
        self.assertEqual([x for x in a if a[x] != b[x]], [key])
        self.assertEqual(b[key], [a[key], "Synergie-ITCI/.github/.github/workflows/fieldzilla-production-images-accepted.yml@refs/tags/fieldzilla-exec-v2"])
        self.assertEqual({k: v for k, v in target["Statement"][0].items() if k != "Condition"},
                         {k: v for k, v in legacy["Statement"][0].items() if k != "Condition"})
        self.assertEqual(list(target["Statement"][0]["Condition"]), ["StringEquals"])
        self.assertFalse(any("*" in v for v in b[key]))
        self.assertEqual(ip.publisher_trust("pr-qa-v1-rc597"), legacy)  # legacy builder untouched

    def test_only_an_executor_tag_is_accepted(self):
        import image_publication as ip
        for bad in ("pr-qa-v1-rc600", "fieldzilla-exec-v*", "fieldzilla-exec-v0", "main", ""):
            with self.assertRaises(ValueError):
                ip.publisher_trust_with_accepted("pr-qa-v1-rc597", bad)


class RunnerAuthorityTests(unittest.TestCase):
    """Runner-level negative cases with fake API; the context check is injected, so this proves wiring and refusals."""

    def args(self, **kw):
        import argparse
        base = dict(authority="reviewed-source", approval_comment_id=None, expires_at="2026-12-26T00:00:00Z",
                    central_sha="c" * 40)
        base.update(kw)
        return argparse.Namespace(**base)

    def manifest(self):
        return {"expires_at": "2026-12-26T00:00:00Z", "caller_sha": CALLER, "application": {"source_sha": SRC}}

    def setUp(self):
        import image_runner
        self.runner = image_runner
        self.env = {"GITHUB_RUN_ID": "9", "GITHUB_RUN_ATTEMPT": "1", "GITHUB_ACTOR": OWNER, "GITHUB_TRIGGERING_ACTOR": OWNER}
        self._orig = (image_runner.validate_request, image_runner.github_api)
        image_runner.validate_request = lambda m: None
        image_runner.github_api = lambda *a, **k: []

    def tearDown(self):
        self.runner.validate_request, self.runner.github_api = self._orig

    def test_an_approval_comment_is_refused_for_reviewed_source(self):
        with self.assertRaises(ValueError):
            self.runner.authority(b"{}", self.manifest(), self.args(approval_comment_id=5), self.env)

    def test_a_different_actor_or_trigger_or_retry_is_refused_before_any_context_check(self):
        for change in ({"GITHUB_ACTOR": "x"}, {"GITHUB_TRIGGERING_ACTOR": "x"}, {"GITHUB_RUN_ATTEMPT": "2"}):
            with self.assertRaises(ValueError):
                self.runner.authority(b"{}", self.manifest(), self.args(), {**self.env, **change})

    def test_stale_or_unreviewed_context_stops_the_run(self):
        def stale(**_):
            raise ValueError("Protected caller advanced; reprepare the exact request")
        original = self.runner.verify_accepted_image_context
        self.runner.verify_accepted_image_context = stale
        try:
            with self.assertRaises(ValueError):
                self.runner.authority(b"{}", self.manifest(), self.args(), self.env)
        finally:
            self.runner.verify_accepted_image_context = original

    def test_a_manifest_expiry_that_differs_from_the_run_is_refused(self):
        with self.assertRaises(ValueError):
            self.runner.authority(b"{}", self.manifest(), self.args(expires_at="2026-12-27T00:00:00Z"), self.env)


class PinnedExecutiveKeyTests(unittest.TestCase):
    """The pinned signer is exactly the existing hardware-bound executive key, nothing else."""

    FINGERPRINT = "SHA256:Nrt54B1m0oaGOlLxj0gc1/6+l6sNX84ecxnVNhTjAQ8"

    def test_the_pin_is_one_key_with_the_approved_fingerprint_and_the_same_material_as_the_override_signers(self):
        import json
        import subprocess
        import tempfile
        policy = json.loads((ROOT / "policy/executor-signers.json").read_text())
        self.assertEqual(policy["schema"], 1)
        self.assertEqual(policy["principal"], "SaurabhVermaIN")
        self.assertEqual(len(policy["ssh_public_keys"]), 1)
        key = policy["ssh_public_keys"][0]
        self.assertTrue(key.startswith("sk-ecdsa-sha2-nistp256@openssh.com "))
        with tempfile.NamedTemporaryFile("w", suffix=".pub") as handle:
            handle.write(key + "\n")
            handle.flush()
            shown = subprocess.run(["ssh-keygen", "-l", "-f", handle.name], capture_output=True, text=True, check=True).stdout
        self.assertIn(self.FINGERPRINT, shown)
        existing = [l.split() for l in (ROOT / "policy/executive-override-signers").read_text().splitlines()
                    if l.strip() and not l.startswith("#")]
        self.assertEqual([f"{row[2]} {row[3]}" for row in existing], [key])

    def test_the_release_approval_namespace_and_the_tag_namespace_stay_separate(self):
        overrides = (ROOT / "policy/executive-override-signers").read_text()
        self.assertIn('namespaces="synergie-release-override"', overrides)
        self.assertNotIn('"git"', overrides)
