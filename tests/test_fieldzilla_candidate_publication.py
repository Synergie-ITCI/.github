"""Cross-run candidate publication accepts only the exact reviewed artifact."""

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))
from candidate_publication import (
    ARTIFACT_NAME,
    BASE,
    CANDIDATE_ARCHIVE_SHA256,
    CANDIDATE_ARTIFACT_ID,
    CANDIDATE_IMAGES,
    CANDIDATE_RUN_ID,
    HEAD,
    MERGE,
    QA_RELEASE,
    QA_SHA,
    RELEASES,
)
from candidate_publication import (
    BUILDER_CALLER,
    BUILDER_SHA,
    BUILDER_TAG,
    artifact_metadata,
    ecr_image_digest,
    validate_manifest,
    verify_builder,
    verify_existing_images,
)


class CandidatePublicationTests(unittest.TestCase):
    def setUp(self):
        self.caller = "b" * 40
        self.manifest = {
            "operation": "prepare",
            "scope": "production-images",
            "application": {"source_sha": HEAD},
            "caller_sha": self.caller,
            "base_sha": BASE,
            "central_tag": "pr-qa-v1-rc462",
            "central_sha": "c" * 40,
            "promotion_pr": 915,
            "expires_at": "2026-11-30T12:00:00Z",
            "review_authorizations": {
                "baseline": "f9e28081-2e4d-498d-a4a4-8d1f27f3774a",
                "sql": "840ede90-5881-46b2-82ae-d3bf585b3abf",
            },
            "qa_evidence": {
                "policy_release": QA_RELEASE,
                "policy_sha": QA_SHA,
                "run_id": 46358616723,
                "artifact_id": 15351500368,
                "archive_sha256": "b6c2ed3acbcf14445574188dfc9abfa9e71b562ecaa6f7700e237389405f59e5",
            },
            "recipes": {
                kind: {"path": "apps/" + kind + "/Dockerfile", "sha256": "e" * 64}
                for kind in ("api", "admin-web")
            },
            "existing_images": {"api": None, "admin-web": None},
            "candidate_images": {
                "artifact_id": CANDIDATE_ARTIFACT_ID,
                "run_id": CANDIDATE_RUN_ID,
                "archive_sha256": CANDIDATE_ARCHIVE_SHA256,
                "images": {kind: row.copy() for kind, row in CANDIDATE_IMAGES.items()},
            },
        }

    def test_manifest_binds_both_image_and_archive_digests(self):
        self.assertEqual(
            validate_manifest(self.manifest), self.manifest["candidate_images"]
        )
        candidate = self.manifest["candidate_images"]
        for target, key, wrong in (
            (candidate, "artifact_id", CANDIDATE_ARTIFACT_ID + 1),
            (candidate, "run_id", CANDIDATE_RUN_ID + 1),
            (candidate, "archive_sha256", "0" * 64),
            (candidate["images"]["api"], "image_digest", "sha256:" + "3" * 64),
            (candidate["images"]["admin-web"], "archive_sha256", "4" * 64),
        ):
            original = target[key]
            target[key] = wrong
            with self.subTest(key=key, wrong=wrong), self.assertRaises(ValueError):
                validate_manifest(self.manifest)
            target[key] = original

    def test_pr923_accepts_only_exact_reviewed_candidate(self):
        release = RELEASES[923]
        manifest = {
            **self.manifest,
            "application": {"source_sha": release["head"]},
            "base_sha": release["base"],
            "promotion_pr": 923,
            "qa_evidence": {
                **self.manifest["qa_evidence"],
                "policy_release": release["qa_release"],
                "policy_sha": release["qa_sha"],
            },
            "candidate_images": release["candidate"],
        }
        self.assertEqual(validate_manifest(manifest), release["candidate"])
        metadata = {
            "central_tag": release["builder_tag"],
            "central_sha": release["builder_sha"],
            "caller_sha": release["builder_caller"],
            "qa_evidence": manifest["qa_evidence"],
            "recipes": manifest["recipes"],
        }
        verify_builder(metadata, manifest)
        for key, wrong in (
            ("promotion_pr", 915),
            ("base_sha", BASE),
            ("candidate_images", RELEASES[915]["candidate"]),
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_manifest({**manifest, key: wrong})
        with self.assertRaises(ValueError):
            verify_builder({**metadata, "central_sha": BUILDER_SHA}, manifest)

    def test_pr929_accepts_only_exact_reviewed_candidate(self):
        release = RELEASES[929]
        manifest = {
            **self.manifest,
            "application": {"source_sha": release["head"]},
            "base_sha": release["base"],
            "promotion_pr": 929,
            "qa_evidence": {
                **self.manifest["qa_evidence"],
                "policy_release": release["qa_release"],
                "policy_sha": release["qa_sha"],
            },
            "candidate_images": release["candidate"],
        }
        self.assertEqual(validate_manifest(manifest), release["candidate"])
        metadata = {
            "central_tag": release["builder_tag"],
            "central_sha": release["builder_sha"],
            "caller_sha": release["builder_caller"],
            "qa_evidence": manifest["qa_evidence"],
            "recipes": manifest["recipes"],
        }
        verify_builder(metadata, manifest)
        for key, wrong in (
            ("promotion_pr", 923),
            ("base_sha", BASE),
            ("candidate_images", RELEASES[923]["candidate"]),
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_manifest({**manifest, key: wrong})
        with self.assertRaises(ValueError):
            verify_builder({**metadata, "central_sha": BUILDER_SHA}, manifest)

    def test_pr938_accepts_only_exact_reviewed_candidate(self):
        release = RELEASES[938]
        manifest = {
            **self.manifest,
            "application": {"source_sha": release["head"]},
            "base_sha": release["base"],
            "promotion_pr": 938,
            "qa_evidence": {
                **self.manifest["qa_evidence"],
                "policy_release": release["qa_release"],
                "policy_sha": release["qa_sha"],
            },
            "candidate_images": release["candidate"],
        }
        self.assertEqual(validate_manifest(manifest), release["candidate"])
        verify_builder({
            "central_tag": release["builder_tag"],
            "central_sha": release["builder_sha"],
            "caller_sha": release["builder_caller"],
            "qa_evidence": manifest["qa_evidence"],
            "recipes": manifest["recipes"],
        }, manifest)
        for key, wrong in (
            ("promotion_pr", 929),
            ("base_sha", BASE),
            ("candidate_images", RELEASES[929]["candidate"]),
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_manifest({**manifest, key: wrong})

    def test_pr957_binds_exact_candidate_and_builder(self):
        release = RELEASES[957]
        manifest = {
            **self.manifest,
            "application": {"source_sha": release["head"]},
            "base_sha": release["base"],
            "promotion_pr": 957,
            "qa_evidence": {
                **self.manifest["qa_evidence"],
                "policy_release": release["qa_release"],
                "policy_sha": release["qa_sha"],
            },
            "candidate_images": release["candidate"],
        }
        self.assertEqual(validate_manifest(manifest), release["candidate"])
        verify_builder({
            "central_tag": release["builder_tag"],
            "central_sha": release["builder_sha"],
            "caller_sha": release["builder_caller"],
            "qa_evidence": manifest["qa_evidence"],
            "recipes": manifest["recipes"],
        }, manifest)
        for key, wrong in (
            ("base_sha", BASE),
            ("candidate_images", RELEASES[938]["candidate"]),
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_manifest({**manifest, key: wrong})

    def test_pr966_binds_exact_dashboard_candidate_and_builder(self):
        release = RELEASES[966]
        manifest = {
            **self.manifest,
            "application": {"source_sha": release["head"]},
            "base_sha": release["base"],
            "promotion_pr": 966,
            "review_authorizations": {
                "baseline": "5e9d4256-426b-4b29-92e4-f26e75d8c038",
                "sql": None,
            },
            "qa_evidence": {
                **self.manifest["qa_evidence"],
                "policy_release": release["qa_release"],
                "policy_sha": release["qa_sha"],
                "run_id": 46826032759,
                "artifact_id": 15579839794,
                "archive_sha256": "734c39bc99cd74a2dc00b8a58aa5d4bda54782c2782824fabb1baeee9de0ee8d",
            },
            "candidate_images": release["candidate"],
        }
        self.assertEqual(validate_manifest(manifest), release["candidate"])
        verify_builder({
            "central_tag": release["builder_tag"],
            "central_sha": release["builder_sha"],
            "caller_sha": release["builder_caller"],
            "qa_evidence": manifest["qa_evidence"],
            "recipes": manifest["recipes"],
        }, manifest)
        for key, wrong in (
            ("base_sha", BASE),
            ("candidate_images", RELEASES[957]["candidate"]),
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_manifest({**manifest, key: wrong})

    def test_pr983_binds_exact_preview_candidate_and_builder(self):
        release = RELEASES[983]
        manifest = {
            **self.manifest,
            "application": {"source_sha": release["head"]},
            "base_sha": release["base"],
            "promotion_pr": 983,
            "review_authorizations": {
                "baseline": "b59f20e7-b3cc-4f6a-8a09-64272dc9e867",
                "sql": None,
            },
            "qa_evidence": {
                **self.manifest["qa_evidence"],
                "policy_release": release["qa_release"],
                "policy_sha": release["qa_sha"],
                "run_id": 46866315533,
                "artifact_id": 15598584578,
                "archive_sha256": "cee6cc45282cc842b12376ce25d3a024b4e69657de0d3a15ad7edb23012b2b27",
            },
            "candidate_images": release["candidate"],
        }
        self.assertEqual(validate_manifest(manifest), release["candidate"])
        verify_builder({
            "central_tag": release["builder_tag"],
            "central_sha": release["builder_sha"],
            "caller_sha": release["builder_caller"],
            "qa_evidence": manifest["qa_evidence"],
            "recipes": manifest["recipes"],
        }, manifest)
        for key, wrong in (
            ("base_sha", BASE),
            ("candidate_images", RELEASES[966]["candidate"]),
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_manifest({**manifest, key: wrong})

    def test_pr988_binds_exact_chart_candidate_and_builder(self):
        release = RELEASES[988]
        manifest = {
            **self.manifest,
            "application": {"source_sha": release["head"]},
            "base_sha": release["base"],
            "promotion_pr": 988,
            "review_authorizations": {
                "baseline": "91a11784-1680-4fe1-96f9-36a31fa793a7",
                "sql": None,
            },
            "qa_evidence": {
                **self.manifest["qa_evidence"],
                "policy_release": release["qa_release"],
                "policy_sha": release["qa_sha"],
                "run_id": 46891824536,
                "artifact_id": 15615801939,
                "archive_sha256": "fbcc04d1f6a592cb39e01ca4306b7378292c23de2cf8b30515dcf7912b53d232",
            },
            "candidate_images": release["candidate"],
        }
        self.assertEqual(validate_manifest(manifest), release["candidate"])
        verify_builder({
            "central_tag": release["builder_tag"],
            "central_sha": release["builder_sha"],
            "caller_sha": release["builder_caller"],
            "qa_evidence": manifest["qa_evidence"],
            "recipes": manifest["recipes"],
        }, manifest)
        with self.assertRaises(ValueError):
            validate_manifest({**manifest, "candidate_images": RELEASES[983]["candidate"]})

    def test_pr974_binds_exact_mobile_backend_candidate_and_builder(self):
        release = RELEASES[974]
        manifest = {
            **self.manifest,
            "application": {"source_sha": release["head"]},
            "base_sha": release["base"],
            "promotion_pr": 974,
            "review_authorizations": {
                "baseline": "8f6131a2-a0a7-4662-ae11-58e0c172ac58",
                "sql": None,
            },
            "qa_evidence": {
                **self.manifest["qa_evidence"],
                "policy_release": release["qa_release"],
                "policy_sha": release["qa_sha"],
                "run_id": 46950449977,
                "artifact_id": 15648043476,
                "archive_sha256": "648b540286c0c9fd9662db225f1caaf8f2fb802a5bc2eec889830b22262c4133",
            },
            "candidate_images": release["candidate"],
        }
        self.assertEqual(validate_manifest(manifest), release["candidate"])
        verify_builder({
            "central_tag": release["builder_tag"],
            "central_sha": release["builder_sha"],
            "caller_sha": release["builder_caller"],
            "qa_evidence": manifest["qa_evidence"],
            "recipes": manifest["recipes"],
        }, manifest)
        with self.assertRaises(ValueError):
            validate_manifest({**manifest, "candidate_images": RELEASES[988]["candidate"]})

    def test_artifact_rejects_wrong_run_branch_and_digest(self):
        candidate = self.manifest["candidate_images"]
        artifact = {
            "id": CANDIDATE_ARTIFACT_ID,
            "name": ARTIFACT_NAME,
            "expired": False,
            "digest": "sha256:" + CANDIDATE_ARCHIVE_SHA256,
            "size_in_bytes": 512,
            "workflow_run": {
                "id": CANDIDATE_RUN_ID,
                "head_sha": self.caller,
                "head_branch": "main",
                "repository_id": 1315697868,
                "head_repository_id": 1315697868,
            },
        }
        run = {
            "id": CANDIDATE_RUN_ID,
            "head_sha": self.caller,
            "event": "workflow_dispatch",
            "run_attempt": 1,
            "status": "completed",
            "conclusion": "success",
            "path": ".github/workflows/fieldzilla-production-hosting.yml",
        }

        def api(path):
            return artifact if "/artifacts/" in path else run

        with patch("candidate_publication.github_api", side_effect=api):
            self.assertEqual(artifact_metadata(candidate, self.caller), artifact)
            for target, key, wrong in (
                (artifact, "digest", "sha256:" + "0" * 64),
                (artifact["workflow_run"], "head_branch", "feature"),
                (run, "conclusion", "failure"),
                (run, "run_attempt", 2),
            ):
                original = target[key]
                target[key] = wrong
                with self.subTest(key=key), self.assertRaises(ValueError):
                    artifact_metadata(candidate, self.caller)
                target[key] = original

    def test_recovery_requires_exact_preexisting_api_and_absent_admin(self):
        digest = self.manifest["candidate_images"]["images"]["api"]["image_digest"]
        self.manifest["existing_images"]["api"] = digest
        with patch("candidate_publication.ecr_image_digest", side_effect=[digest, None]):
            self.assertEqual(
                verify_existing_images(
                    self.manifest, self.manifest["candidate_images"]
                ),
                {"api": digest, "admin-web": None},
            )
        for actual in (None, "sha256:" + "3" * 64):
            with self.subTest(actual=actual), patch(
                "candidate_publication.ecr_image_digest", side_effect=[actual, None]
            ), self.assertRaises(ValueError):
                verify_existing_images(self.manifest, self.manifest["candidate_images"])

    def test_registry_readback_uses_existing_batch_get_permission(self):
        digest = "sha256:" + "1" * 64
        with patch("candidate_publication.command") as command:
            command.return_value = (
                '{"images":[{"imageId":{"imageTag":"' + MERGE + '",'
                '"imageDigest":"' + digest + '"}}],"failures":[]}'
            ).encode()
            self.assertEqual(ecr_image_digest("api"), digest)
            self.assertIn("batch-get-image", command.call_args.args[0])
            command.return_value = b'{"images":[],"failures":[{"failureCode":"ImageNotFound"}]}'
            self.assertIsNone(ecr_image_digest("admin-web"))
            command.return_value = b'{"images":[],"failures":[{"failureCode":"AccessDenied"}]}'
            with self.assertRaises(ValueError):
                ecr_image_digest("admin-web")

    def test_rc462_publisher_trust_changes_only_immutable_workflow_ref(self):
        old = json.loads(
            (ROOT / "iam/fieldzilla-pr893-rc451-publisher-trust.json").read_text()
        )
        new = json.loads(
            (ROOT / "iam/fieldzilla-pr915-rc462-publisher-trust.json").read_text()
        )
        condition = new["Statement"][0]["Condition"]["StringEquals"]
        self.assertEqual(
            condition["token.actions.githubusercontent.com:job_workflow_ref"],
            "Synergie-ITCI/.github/.github/workflows/fieldzilla-production-candidate-images.yml@refs/tags/pr-qa-v1-rc462",
        )
        old["Statement"][0]["Condition"]["StringEquals"][
            "token.actions.githubusercontent.com:job_workflow_ref"
        ] = condition["token.actions.githubusercontent.com:job_workflow_ref"]
        self.assertEqual(new, old)

    def test_rc467_publisher_trust_changes_only_immutable_workflow_ref(self):
        old = json.loads(
            (ROOT / "iam/fieldzilla-pr915-rc462-publisher-trust.json").read_text()
        )
        new = json.loads(
            (ROOT / "iam/fieldzilla-pr923-rc467-publisher-trust.json").read_text()
        )
        key = "token.actions.githubusercontent.com:job_workflow_ref"
        condition = new["Statement"][0]["Condition"]["StringEquals"]
        self.assertEqual(
            condition[key],
            "Synergie-ITCI/.github/.github/workflows/fieldzilla-production-candidate-images.yml@refs/tags/pr-qa-v1-rc467",
        )
        old["Statement"][0]["Condition"]["StringEquals"][key] = condition[key]
        self.assertEqual(new, old)

    def test_rc471_publisher_trust_changes_only_immutable_workflow_ref(self):
        old = json.loads(
            (ROOT / "iam/fieldzilla-pr923-rc467-publisher-trust.json").read_text()
        )
        new = json.loads(
            (ROOT / "iam/fieldzilla-pr929-rc471-publisher-trust.json").read_text()
        )
        key = "token.actions.githubusercontent.com:job_workflow_ref"
        condition = new["Statement"][0]["Condition"]["StringEquals"]
        self.assertEqual(
            condition[key],
            "Synergie-ITCI/.github/.github/workflows/fieldzilla-production-candidate-images.yml@refs/tags/pr-qa-v1-rc471",
        )
        old["Statement"][0]["Condition"]["StringEquals"][key] = condition[key]
        self.assertEqual(new, old)

    def test_rc475_publisher_trust_changes_only_immutable_workflow_ref(self):
        old = json.loads(
            (ROOT / "iam/fieldzilla-pr929-rc471-publisher-trust.json").read_text()
        )
        new = json.loads(
            (ROOT / "iam/fieldzilla-pr938-rc475-publisher-trust.json").read_text()
        )
        key = "token.actions.githubusercontent.com:job_workflow_ref"
        condition = new["Statement"][0]["Condition"]["StringEquals"]
        self.assertEqual(
            condition[key],
            "Synergie-ITCI/.github/.github/workflows/fieldzilla-production-candidate-images.yml@refs/tags/pr-qa-v1-rc475",
        )
        old["Statement"][0]["Condition"]["StringEquals"][key] = condition[key]
        self.assertEqual(new, old)

    def test_rc481_publisher_trust_changes_only_immutable_workflow_ref(self):
        old = json.loads(
            (ROOT / "iam/fieldzilla-pr938-rc475-publisher-trust.json").read_text()
        )
        new = json.loads(
            (ROOT / "iam/fieldzilla-pr957-rc481-publisher-trust.json").read_text()
        )
        key = "token.actions.githubusercontent.com:job_workflow_ref"
        condition = new["Statement"][0]["Condition"]["StringEquals"]
        self.assertEqual(
            condition[key],
            "Synergie-ITCI/.github/.github/workflows/fieldzilla-production-candidate-images.yml@refs/tags/pr-qa-v1-rc481",
        )
        old["Statement"][0]["Condition"]["StringEquals"][key] = condition[key]
        self.assertEqual(new, old)

    def test_rc487_publisher_trust_changes_only_immutable_workflow_ref(self):
        old = json.loads(
            (ROOT / "iam/fieldzilla-pr957-rc481-publisher-trust.json").read_text()
        )
        new = json.loads(
            (ROOT / "iam/fieldzilla-pr966-rc487-publisher-trust.json").read_text()
        )
        key = "token.actions.githubusercontent.com:job_workflow_ref"
        condition = new["Statement"][0]["Condition"]["StringEquals"]
        self.assertEqual(
            condition[key],
            "Synergie-ITCI/.github/.github/workflows/fieldzilla-production-candidate-images.yml@refs/tags/pr-qa-v1-rc487",
        )
        old["Statement"][0]["Condition"]["StringEquals"][key] = condition[key]
        self.assertEqual(new, old)

    def test_rc491_publisher_trust_changes_only_immutable_workflow_ref(self):
        old = json.loads(
            (ROOT / "iam/fieldzilla-pr966-rc487-publisher-trust.json").read_text()
        )
        new = json.loads(
            (ROOT / "iam/fieldzilla-pr983-rc491-publisher-trust.json").read_text()
        )
        key = "token.actions.githubusercontent.com:job_workflow_ref"
        condition = new["Statement"][0]["Condition"]["StringEquals"]
        self.assertEqual(
            condition[key],
            "Synergie-ITCI/.github/.github/workflows/fieldzilla-production-candidate-images.yml@refs/tags/pr-qa-v1-rc491",
        )
        old["Statement"][0]["Condition"]["StringEquals"][key] = condition[key]
        self.assertEqual(new, old)

    def test_rc495_publisher_trust_changes_only_immutable_workflow_ref(self):
        old = json.loads(
            (ROOT / "iam/fieldzilla-pr983-rc491-publisher-trust.json").read_text()
        )
        new = json.loads(
            (ROOT / "iam/fieldzilla-pr988-rc495-publisher-trust.json").read_text()
        )
        key = "token.actions.githubusercontent.com:job_workflow_ref"
        condition = new["Statement"][0]["Condition"]["StringEquals"]
        self.assertEqual(
            condition[key],
            "Synergie-ITCI/.github/.github/workflows/fieldzilla-production-candidate-images.yml@refs/tags/pr-qa-v1-rc495",
        )
        old["Statement"][0]["Condition"]["StringEquals"][key] = condition[key]
        self.assertEqual(new, old)

    def test_rc499_publisher_trust_changes_only_immutable_workflow_ref(self):
        old = json.loads(
            (ROOT / "iam/fieldzilla-pr988-rc495-publisher-trust.json").read_text()
        )
        new = json.loads(
            (ROOT / "iam/fieldzilla-pr974-rc499-publisher-trust.json").read_text()
        )
        key = "token.actions.githubusercontent.com:job_workflow_ref"
        condition = new["Statement"][0]["Condition"]["StringEquals"]
        self.assertEqual(
            condition[key],
            "Synergie-ITCI/.github/.github/workflows/fieldzilla-production-candidate-images.yml@refs/tags/pr-qa-v1-rc499",
        )
        old["Statement"][0]["Condition"]["StringEquals"][key] = condition[key]
        self.assertEqual(new, old)

    def test_recovery_keeps_original_candidate_build_provenance(self):
        metadata = {
            "central_tag": BUILDER_TAG,
            "central_sha": BUILDER_SHA,
            "caller_sha": BUILDER_CALLER,
            "qa_evidence": self.manifest["qa_evidence"],
            "recipes": self.manifest["recipes"],
        }
        verify_builder(metadata, self.manifest)
        metadata["central_sha"] = "0" * 40
        with self.assertRaises(ValueError):
            verify_builder(metadata, self.manifest)


if __name__ == "__main__":
    unittest.main()
