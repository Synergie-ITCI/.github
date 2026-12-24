"""Exact #1366 API-only overlap: live Admin and worker:13 stay untouched."""

import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "fieldzilla-production"))
sys.path.insert(0, str(ROOT / "tests"))
import api_only_rollout as rollout  # noqa: E402
from test_fieldzilla_pr1007_api_only import fixture  # noqa: E402

NEW_DIGEST = "sha256:" + "a" * 64


def exclusion_fixture():
    manifest, snapshot, prior = fixture()
    manifest.update({
        "promotion_pr": 1366,
        "head_sha": rollout.EXCLUSION_HEAD,
        "source_sha": rollout.EXCLUSION_HEAD,
        "api_digest": NEW_DIGEST,
        "prior_api_digest": rollout.EXCLUSION_PRIOR_API_DIGEST,
        "prior_api_task_definition": manifest["prior_api_task_definition"].replace(":43", ":90"),
        "admin_task_definition": manifest["admin_task_definition"].replace(":38", ":75"),
        "worker_task_definition": manifest["worker_task_definition"].replace(":6", ":13"),
        "admin_digest": rollout.EXCLUSION_ADMIN_DIGEST,
        "worker_digest": rollout.EXCLUSION_WORKER_DIGEST,
    })
    api = snapshot["services"][rollout.API]
    api["deploymentConfiguration"] = {
        "minimumHealthyPercent": 100, "maximumPercent": 200,
        "deploymentCircuitBreaker": {"enable": True, "rollback": True},
    }
    for name, prefix in ((rollout.API, "prior_api"), (rollout.ADMIN, "admin"),
                         (rollout.WORKER, "worker")):
        task = snapshot["tasks"][name]
        task["taskDefinitionArn"] = manifest[f"{prefix}_task_definition"]
        task["containers"][0]["imageDigest"] = manifest[f"{prefix}_digest"]
        snapshot["services"][name]["taskDefinition"] = manifest[f"{prefix}_task_definition"]
    # Live layout: API and Admin share the old host; the worker runs on the other.
    snapshot["tasks"][rollout.WORKER]["containerInstanceArn"] = manifest["new_host"]
    snapshot["candidate_tag"] = manifest["source_sha"]
    snapshot["candidate_digest"] = manifest["api_digest"]
    prior["taskDefinitionArn"] = manifest["prior_api_task_definition"]
    prior["containerDefinitions"][0]["image"] = (
        rollout.API_REPOSITORY + "@" + manifest["prior_api_digest"]
    )
    return manifest, snapshot, prior


class ExclusionApiOnlyTests(unittest.TestCase):
    def test_exact_release_preserves_admin_and_worker(self):
        manifest, snapshot, prior = exclusion_fixture()
        rollout.preflight(snapshot, manifest)
        request = rollout.api_task_request(prior, manifest)
        self.assertEqual(request["containerDefinitions"][0]["image"],
                         rollout.API_REPOSITORY + "@" + NEW_DIGEST)
        tags = {row["key"]: row["value"] for row in request["tags"]}
        self.assertEqual(tags["source-sha"], rollout.EXCLUSION_HEAD)
        self.assertEqual(tags["promotion-pr"], "1366")
        update = rollout.api_update_request("arn:aws:ecs:ap-south-1:918870682888:"
                                            "task-definition/fieldzilla-production-api:94")
        self.assertEqual(update["deploymentConfiguration"]["minimumHealthyPercent"], 100)
        self.assertEqual(update["deploymentConfiguration"]["maximumPercent"], 200)
        self.assertEqual(rollout.rollback_request(manifest)["taskDefinition"],
                         manifest["prior_api_task_definition"])
        self.assertEqual(rollout.protected_host(manifest, rollout.ADMIN), manifest["old_host"])
        self.assertEqual(rollout.protected_host(manifest, rollout.WORKER), manifest["new_host"])

    def test_registry_digest_must_equal_manifest_digest(self):
        manifest, snapshot, _ = exclusion_fixture()
        snapshot["candidate_digest"] = "sha256:" + "b" * 64
        with self.assertRaises(rollout.UnsafeRollout):
            rollout.preflight(snapshot, manifest)

    def test_image_tag_is_the_reviewed_head_only(self):
        manifest, snapshot, _ = exclusion_fixture()
        with self.assertRaises(rollout.UnsafeRollout):
            rollout.validate_manifest({**manifest, "source_sha": rollout.EXCLUSION_MERGE})
        with self.assertRaises(rollout.UnsafeRollout):
            rollout.validate_manifest({**manifest, "source_sha": "0" * 40})
        snapshot["candidate_tag"] = rollout.EXCLUSION_MERGE
        with self.assertRaises(rollout.UnsafeRollout):
            rollout.preflight(snapshot, manifest)

    def test_replacement_must_differ_from_rollback_and_be_a_digest(self):
        manifest, _, _ = exclusion_fixture()
        for bad in (manifest["prior_api_digest"], "latest", None):
            with self.assertRaises(rollout.UnsafeRollout):
                rollout.validate_manifest({**manifest, "api_digest": bad})

    def test_stale_or_wrong_baselines_are_rejected(self):
        manifest, snapshot, _ = exclusion_fixture()
        for key, value in (("prior_api_digest", rollout.DASHBOARD_API_DIGEST),
                           ("admin_digest", rollout.PERFORMANCE_ADMIN_DIGEST),
                           ("worker_digest", rollout.PERFORMANCE_WORKER_DIGEST),
                           ("worker_task_definition",
                            manifest["worker_task_definition"].replace(":13", ":6")),
                           ("head_sha", rollout.DASHBOARD_HEAD)):
            with self.assertRaises(rollout.UnsafeRollout):
                rollout.validate_manifest({**manifest, key: value})
        moved = copy.deepcopy(snapshot)
        moved["tasks"][rollout.WORKER]["containerInstanceArn"] = manifest["old_host"]
        with self.assertRaises(rollout.UnsafeRollout):
            rollout.preflight(moved, manifest)

    def test_circuit_breaker_and_overlap_settings_are_required(self):
        manifest, snapshot, _ = exclusion_fixture()
        for config in ({"minimumHealthyPercent": 0, "maximumPercent": 100,
                        "deploymentCircuitBreaker": {"enable": True, "rollback": True}},
                       {"minimumHealthyPercent": 100, "maximumPercent": 200,
                        "deploymentCircuitBreaker": {"enable": False, "rollback": True}}):
            changed = copy.deepcopy(snapshot)
            changed["services"][rollout.API]["deploymentConfiguration"] = config
            with self.assertRaises(rollout.UnsafeRollout):
                rollout.preflight(changed, manifest)

    def test_iam_binding_matches_the_reviewed_release(self):
        policy = json.loads((ROOT / "iam" / "fieldzilla-pr1366-api-only-deploy-policy.json").read_text())
        text = json.dumps(policy)
        self.assertIn(rollout.EXCLUSION_HEAD, text)
        self.assertIn('"1366"', text)
        for other in (rollout.PERFORMANCE_MERGE, rollout.DASHBOARD_MERGE, '"1051"', '"1059"'):
            self.assertNotIn(other, text)


if __name__ == "__main__":
    unittest.main()
