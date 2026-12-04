"""PR 1051 deploys exact API/Admin images while preserving the other services."""

import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "fieldzilla-production"))
sys.path.insert(0, str(ROOT / "tests"))
import api_only_rollout as api  # noqa: E402
import admin_only_rollout as admin  # noqa: E402
from test_fieldzilla_pr1026_deploy_binding import filter_api_fixture  # noqa: E402
from test_fieldzilla_pr1039_admin_rollout_binding import responsive_fixture  # noqa: E402


def performance_api_fixture():
    manifest, snapshot, prior = filter_api_fixture()
    manifest.update({
        "promotion_pr": 1051, "head_sha": api.PERFORMANCE_HEAD,
        "source_sha": api.PERFORMANCE_MERGE,
        "api_digest": api.PERFORMANCE_API_DIGEST,
        "prior_api_digest": api.PERFORMANCE_PRIOR_API_DIGEST,
        "prior_api_task_definition": manifest["prior_api_task_definition"].replace(":45", ":46"),
        "admin_task_definition": manifest["admin_task_definition"].replace(":38", ":39"),
        "admin_digest": "sha256:c17d62e5785a82b445b5ca2f40306dad40b9e2fa9936c9e783b4f4fd18ec97b4",
        "worker_digest": api.PERFORMANCE_WORKER_DIGEST,
    })
    snapshot["services"][api.API]["taskDefinition"] = manifest["prior_api_task_definition"]
    snapshot["services"][api.ADMIN]["taskDefinition"] = manifest["admin_task_definition"]
    for name, prefix in ((api.API, "prior_api"), (api.ADMIN, "admin"), (api.WORKER, "worker")):
        task = snapshot["tasks"][name]
        task["taskDefinitionArn"] = manifest[prefix + "_task_definition"]
        task["containers"][0]["imageDigest"] = manifest[prefix + "_digest"]
    snapshot["tasks"][api.WORKER]["containerInstanceArn"] = manifest["new_host"]
    snapshot["candidate_tag"] = manifest["source_sha"]
    snapshot["candidate_digest"] = manifest["api_digest"]
    prior["taskDefinitionArn"] = manifest["prior_api_task_definition"]
    prior["containerDefinitions"][0]["image"] = api.API_REPOSITORY + "@" + manifest["prior_api_digest"]
    return manifest, snapshot, prior


def performance_admin_fixture():
    manifest, snapshot, prior = responsive_fixture()
    manifest.update({
        "promotion_pr": 1051, "head_sha": admin.PERFORMANCE_HEAD,
        "source_sha": admin.PERFORMANCE_MERGE,
        "admin_digest": admin.PERFORMANCE_ADMIN_DIGEST,
        "prior_admin_digest": admin.PERFORMANCE_PRIOR_ADMIN_DIGEST,
        "api_digest": admin.PERFORMANCE_API_DIGEST,
        "worker_digest": admin.PERFORMANCE_WORKER_DIGEST,
        "api_task_definition": manifest["api_task_definition"].replace(":46", ":47"),
    })
    manifest["api_host"] = manifest["new_host"]
    for name, prefix in ((admin.ADMIN, "prior_admin"), (admin.API, "api"), (admin.WORKER, "worker")):
        snapshot["services"][name]["taskDefinition"] = manifest[prefix + "_task_definition"]
        snapshot["tasks"][name]["taskDefinitionArn"] = manifest[prefix + "_task_definition"]
        snapshot["tasks"][name]["containers"][0]["imageDigest"] = manifest[prefix + "_digest"]
    for name in (admin.API, admin.WORKER):
        snapshot["tasks"][name]["containerInstanceArn"] = manifest["new_host"]
    snapshot["api_target_host"] = manifest["new_host"]
    snapshot["candidate_tag"] = manifest["source_sha"]
    snapshot["candidate_digest"] = manifest["admin_digest"]
    prior["containerDefinitions"][0]["image"] = admin.ADMIN_REPOSITORY + "@" + manifest["prior_admin_digest"]
    return manifest, snapshot, prior


class PerformanceRolloutBindingTests(unittest.TestCase):
    def test_api_rollout_preserves_admin_and_worker_on_distinct_hosts(self):
        manifest, snapshot, prior = performance_api_fixture()
        api.preflight(snapshot, manifest)
        self.assertEqual(api.protected_host(manifest, api.ADMIN), manifest["old_host"])
        self.assertEqual(api.protected_host(manifest, api.WORKER), manifest["new_host"])
        self.assertEqual(api.api_task_request(prior, manifest)["containerDefinitions"][0]["image"],
                         api.API_REPOSITORY + "@" + api.PERFORMANCE_API_DIGEST)
        self.assertEqual(api.rollback_request(manifest)["taskDefinition"],
                         manifest["prior_api_task_definition"])
        wrong = copy.deepcopy(snapshot)
        wrong["tasks"][api.WORKER]["containerInstanceArn"] = manifest["old_host"]
        with self.assertRaises(api.UnsafeRollout):
            api.preflight(wrong, manifest)

    def test_admin_rollout_requires_new_api_and_preserves_worker(self):
        manifest, snapshot, prior = performance_admin_fixture()
        admin.preflight(snapshot, manifest)
        self.assertEqual(admin.worker_host(manifest), manifest["new_host"])
        self.assertEqual(admin.admin_task_request(prior, manifest)["containerDefinitions"][0]["image"],
                         admin.ADMIN_REPOSITORY + "@" + admin.PERFORMANCE_ADMIN_DIGEST)
        wrong = copy.deepcopy(snapshot)
        wrong["tasks"][admin.API]["containers"][0]["imageDigest"] = "sha256:" + "0" * 64
        with self.assertRaises(admin.UnsafeRollout):
            admin.preflight(wrong, manifest)

    def test_existing_iam_scopes_change_only_registration_tags(self):
        for kind, original in (("api", "fieldzilla-pr1026-api-only-deploy-policy.json"),
                               ("admin", "fieldzilla-pr1039-admin-only-deploy-policy.json")):
            with self.subTest(kind=kind):
                old = json.loads((ROOT / "iam" / original).read_text())
                new = json.loads((ROOT / "iam" / f"fieldzilla-pr1051-{kind}-only-deploy-policy.json").read_text())
                registration = next(row for row in new["Statement"] if "ecs:RegisterTaskDefinition" in row["Action"])
                tags = registration["Condition"]["StringEquals"]
                self.assertEqual(tags["aws:RequestTag/source-sha"], api.PERFORMANCE_MERGE)
                self.assertEqual(tags["aws:RequestTag/promotion-pr"], "1051")
                old_registration = next(row for row in old["Statement"] if "ecs:RegisterTaskDefinition" in row["Action"])
                tags.update(old_registration["Condition"]["StringEquals"])
                self.assertEqual(new, old)


if __name__ == "__main__":
    unittest.main()
