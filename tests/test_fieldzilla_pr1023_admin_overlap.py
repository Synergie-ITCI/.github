"""Fail-closed Admin overlap after the reviewed Owner v3 API is healthy."""

import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))
sys.path.insert(0, str(ROOT / "tests"))
import admin_only_rollout as rollout  # noqa: E402
from test_fieldzilla_pr1005_admin_only import fixture  # noqa: E402


def owner_v3_fixture():
    manifest, snapshot, prior = fixture()
    manifest.update({
        "promotion_pr": 1023,
        "head_sha": rollout.OWNER_V3_HEAD,
        "source_sha": rollout.OWNER_V3_MERGE,
        "admin_digest": rollout.OWNER_V3_ADMIN_DIGEST,
        "prior_admin_digest": rollout.OWNER_V3_PRIOR_ADMIN_DIGEST,
        "api_digest": rollout.OWNER_V3_API_DIGEST,
        "worker_digest": rollout.OWNER_V3_WORKER_DIGEST,
        "api_host": manifest["old_host"],
    })
    for name, digest in ((rollout.ADMIN, manifest["prior_admin_digest"]),
                         (rollout.API, manifest["api_digest"]),
                         (rollout.WORKER, manifest["worker_digest"])):
        snapshot["tasks"][name]["containers"][0]["imageDigest"] = digest
    snapshot["tasks"][rollout.API]["containerInstanceArn"] = manifest["old_host"]
    snapshot["api_target_host"] = manifest["old_host"]
    snapshot["candidate_digest"] = manifest["admin_digest"]
    snapshot["candidate_tag"] = manifest["source_sha"]
    snapshot["services"][rollout.ADMIN]["deploymentConfiguration"] = {
        "minimumHealthyPercent": 0, "maximumPercent": 100,
        "deploymentCircuitBreaker": {"rollback": False},
    }
    prior["containerDefinitions"][0]["image"] = (
        rollout.ADMIN_REPOSITORY + "@" + manifest["prior_admin_digest"]
    )
    return manifest, snapshot, prior


class OwnerV3AdminOverlapTests(unittest.TestCase):
    def test_admin_deploy_policy_reads_task_definitions_only_in_production_region(self):
        policy = json.loads((ROOT / "iam/fieldzilla-pr1023-admin-only-deploy-policy.json").read_text())
        read = [row for row in policy["Statement"]
                if row["Action"] == "ecs:DescribeTaskDefinition"]
        self.assertEqual(read, [{
            "Sid": "ReadTaskDefinitionsInProductionRegion",
            "Effect": "Allow",
            "Action": "ecs:DescribeTaskDefinition",
            "Resource": "*",
            "Condition": {"StringEquals": {"aws:RequestedRegion": "ap-south-1"}},
        }])
        cluster_list = [row for row in policy["Statement"]
                        if row["Action"] == "ecs:ListContainerInstances"]
        self.assertEqual(cluster_list, [{
            "Sid": "ListOnlyProductionClusterHosts",
            "Effect": "Allow",
            "Action": "ecs:ListContainerInstances",
            "Resource": "arn:aws:ecs:ap-south-1:918870682888:cluster/fieldzilla-production",
        }])
        updates = [row for row in policy["Statement"]
                   if row["Action"] == "ecs:UpdateService"]
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0]["Resource"],
                         "arn:aws:ecs:ap-south-1:918870682888:service/"
                         "fieldzilla-production/fieldzilla-production-admin-web")

    def test_exact_api_first_admin_second_request(self):
        manifest, snapshot, prior = owner_v3_fixture()
        rollout.preflight(snapshot, manifest)
        request = rollout.admin_task_request(prior, manifest)
        self.assertEqual(request["containerDefinitions"][0]["image"],
                         rollout.ADMIN_REPOSITORY + "@" + rollout.OWNER_V3_ADMIN_DIGEST)
        self.assertIn({"key": "promotion-pr", "value": "1023"}, request["tags"])
        self.assertIn({"key": "source-sha", "value": rollout.OWNER_V3_MERGE}, request["tags"])

    def test_rejects_wrong_image_or_api_placement(self):
        for key, value in (
            ("admin_digest", "sha256:" + "e" * 64),
            ("prior_admin_digest", "sha256:" + "e" * 64),
            ("api_digest", "sha256:" + "e" * 64),
            ("worker_digest", "sha256:" + "e" * 64),
            ("api_host", owner_v3_fixture()[0]["new_host"]),
        ):
            manifest, _, _ = owner_v3_fixture()
            manifest[key] = value
            with self.assertRaises(rollout.UnsafeRollout):
                rollout.validate_manifest(manifest)

    def test_rejects_admin_config_drift_before_approval(self):
        manifest, snapshot, _ = owner_v3_fixture()
        changed = copy.deepcopy(snapshot)
        changed["services"][rollout.ADMIN]["deploymentConfiguration"]["minimumHealthyPercent"] = 100
        with self.assertRaisesRegex(rollout.UnsafeRollout, "deployment settings"):
            rollout.preflight(changed, manifest)

    def test_rechecks_worker_and_api_before_mutation(self):
        manifest, snapshot, prior = owner_v3_fixture()
        changed = copy.deepcopy(snapshot)
        changed["tasks"][rollout.API]["containers"][0]["imageDigest"] = "sha256:" + "e" * 64
        calls = []
        with self.assertRaises(rollout.UnsafeRollout):
            rollout.begin(
                snapshot, manifest, prior,
                authorize=lambda: calls.append("owner approval"),
                read_snapshot=lambda: changed,
                aws=lambda *args: calls.append(args),
            )
        self.assertEqual(calls, ["owner approval"])


if __name__ == "__main__":
    unittest.main()
