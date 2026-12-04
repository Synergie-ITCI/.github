"""Exact #1059 API rollout preserves the live Admin and Worker baseline."""

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "fieldzilla-production"))
sys.path.insert(0, str(ROOT / "tests"))
import api_only_rollout as rollout  # noqa: E402
from test_fieldzilla_pr1007_api_only import fixture  # noqa: E402


def dashboard_fixture():
    manifest, snapshot, prior = fixture()
    manifest.update({
        "promotion_pr": 1059,
        "head_sha": rollout.DASHBOARD_HEAD,
        "source_sha": rollout.DASHBOARD_MERGE,
        "api_digest": rollout.DASHBOARD_API_DIGEST,
        "prior_api_digest": rollout.DASHBOARD_PRIOR_API_DIGEST,
        "prior_api_task_definition": manifest["prior_api_task_definition"].replace(":43", ":47"),
        "admin_task_definition": manifest["admin_task_definition"].replace(":38", ":41"),
        "admin_digest": rollout.DASHBOARD_ADMIN_DIGEST,
        "worker_digest": rollout.DASHBOARD_WORKER_DIGEST,
    })
    api = snapshot["services"][rollout.API]
    api["taskDefinition"] = manifest["prior_api_task_definition"]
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
    snapshot["candidate_tag"] = manifest["source_sha"]
    snapshot["candidate_digest"] = manifest["api_digest"]
    prior["taskDefinitionArn"] = manifest["prior_api_task_definition"]
    prior["containerDefinitions"][0]["image"] = (
        rollout.API_REPOSITORY + "@" + manifest["prior_api_digest"]
    )
    return manifest, snapshot, prior


class DashboardApiOnlyTests(unittest.TestCase):
    def test_exact_api_release_and_recovery_preserve_writers(self):
        manifest, snapshot, prior = dashboard_fixture()
        rollout.preflight(snapshot, manifest)
        request = rollout.api_task_request(prior, manifest)
        self.assertEqual(request["containerDefinitions"][0]["image"],
                         rollout.API_REPOSITORY + "@" + manifest["api_digest"])
        self.assertEqual(rollout.rollback_request(manifest)["taskDefinition"],
                         manifest["prior_api_task_definition"])
        self.assertEqual(rollout.protected_host(manifest, rollout.ADMIN), manifest["old_host"])
        self.assertEqual(rollout.protected_host(manifest, rollout.WORKER), manifest["old_host"])

    def test_stale_baselines_are_rejected(self):
        manifest, snapshot, _ = dashboard_fixture()
        for key, value in (("prior_api_digest", rollout.FILTER_API_DIGEST),
                           ("admin_digest", rollout.PERFORMANCE_ADMIN_DIGEST)):
            changed = {**manifest, key: value}
            with self.assertRaises(rollout.UnsafeRollout):
                rollout.validate_manifest(changed)
        changed = copy.deepcopy(snapshot)
        changed["tasks"][rollout.WORKER]["containerInstanceArn"] = manifest["new_host"]
        with self.assertRaises(rollout.UnsafeRollout):
            rollout.preflight(changed, manifest)


if __name__ == "__main__":
    unittest.main()
