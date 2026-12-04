"""Filter rollout keeps Admin and Worker unchanged across separate API/Admin steps."""

import copy
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "fieldzilla-production"))
sys.path.insert(0, str(ROOT / "tests"))
import api_only_rollout as api  # noqa: E402
import admin_only_rollout as admin  # noqa: E402
import api_only_runner as api_runner  # noqa: E402
import admin_only_runner as admin_runner  # noqa: E402
from test_fieldzilla_pr1007_api_only import fixture as api_fixture  # noqa: E402
from test_fieldzilla_pr1005_admin_only import fixture as admin_fixture  # noqa: E402


def filter_api_fixture():
    manifest, snapshot, prior = api_fixture()
    manifest.update({
        "promotion_pr": 1026, "head_sha": api.FILTER_HEAD,
        "source_sha": api.FILTER_MERGE, "api_digest": api.FILTER_API_DIGEST,
        "prior_api_digest": api.FILTER_PRIOR_API_DIGEST,
        "prior_api_task_definition": manifest["prior_api_task_definition"].replace(":43", ":45"),
        "admin_digest": api.FILTER_ADMIN_DIGEST,
        "worker_digest": api.FILTER_WORKER_DIGEST,
    })
    service = snapshot["services"][api.API]
    service["taskDefinition"] = manifest["prior_api_task_definition"]
    service["deploymentConfiguration"] = {
        "minimumHealthyPercent": 100, "maximumPercent": 200,
        "deploymentCircuitBreaker": {"enable": True, "rollback": True},
    }
    for name, prefix in ((api.API, "prior_api"), (api.ADMIN, "admin"),
                         (api.WORKER, "worker")):
        task = snapshot["tasks"][name]
        task["taskDefinitionArn"] = manifest[prefix + "_task_definition"]
        task["containers"][0]["imageDigest"] = manifest[prefix + "_digest"]
    snapshot["candidate_tag"] = manifest["source_sha"]
    snapshot["candidate_digest"] = manifest["api_digest"]
    prior["taskDefinitionArn"] = manifest["prior_api_task_definition"]
    prior["containerDefinitions"][0]["image"] = api.API_REPOSITORY + "@" + manifest["prior_api_digest"]
    return manifest, snapshot, prior


def filter_admin_fixture():
    manifest, snapshot, prior = admin_fixture()
    manifest.update({
        "promotion_pr": 1026, "head_sha": admin.FILTER_HEAD,
        "source_sha": admin.FILTER_MERGE,
        "admin_digest": admin.FILTER_ADMIN_DIGEST,
        "prior_admin_digest": admin.FILTER_PRIOR_ADMIN_DIGEST,
        "api_digest": admin.FILTER_API_DIGEST,
        "worker_digest": admin.FILTER_WORKER_DIGEST,
        "api_task_definition": manifest["api_task_definition"].replace(":43", ":46"),
    })
    for name, prefix in ((admin.ADMIN, "prior_admin"), (admin.API, "api"),
                         (admin.WORKER, "worker")):
        task = snapshot["tasks"][name]
        task["taskDefinitionArn"] = manifest[prefix + "_task_definition"]
        task["containers"][0]["imageDigest"] = manifest[prefix + "_digest"]
        snapshot["services"][name]["taskDefinition"] = manifest[prefix + "_task_definition"]
    snapshot["services"][admin.ADMIN]["deploymentConfiguration"] = {
        "minimumHealthyPercent": 0, "maximumPercent": 100,
        "deploymentCircuitBreaker": {"enable": True, "rollback": False},
    }
    snapshot["candidate_tag"] = manifest["source_sha"]
    snapshot["candidate_digest"] = manifest["admin_digest"]
    prior["containerDefinitions"][0]["image"] = admin.ADMIN_REPOSITORY + "@" + manifest["prior_admin_digest"]
    return manifest, snapshot, prior


class FilterDeployBindingTests(unittest.TestCase):
    def test_source_verifiers_require_exact_merged_head_and_checks(self):
        def github(path):
            if path.endswith("/pulls/1026"):
                return {"state": "closed", "merged": True,
                        "head": {"sha": api.FILTER_HEAD},
                        "base": {"sha": api_runner.FILTER_BASE},
                        "merge_commit_sha": api.FILTER_MERGE}
            if path.endswith("/git/commits/" + api.FILTER_HEAD):
                return {"tree": {"sha": "same"}}
            if path.endswith("/git/commits/" + api.FILTER_MERGE):
                return {"tree": {"sha": "same"}, "parents": [
                    {"sha": api_runner.FILTER_BASE}, {"sha": api.FILTER_HEAD}]}
            return {"total_count": 2, "check_runs": [
                {"name": name, "head_sha": api.FILTER_HEAD,
                 "status": "completed", "conclusion": "success", "id": index}
                for index, name in enumerate((
                    "Architecture Governance", "pr-qa / Pull Request Quality Assurance"), 1)
            ]}

        with patch.object(api_runner, "github_api", side_effect=github), \
                patch.object(admin_runner, "github_api", side_effect=github):
            api_runner.verify_source({"promotion_pr": 1026})
            admin_runner.verify_source({"promotion_pr": 1026})

    def test_api_rollout_preserves_admin_worker_on_original_host(self):
        manifest, snapshot, prior = filter_api_fixture()
        api.preflight(snapshot, manifest)
        self.assertEqual(api.api_task_request(prior, manifest)["containerDefinitions"][0]["image"],
                         api.API_REPOSITORY + "@" + api.FILTER_API_DIGEST)
        moved = copy.deepcopy(snapshot)
        moved["tasks"][api.ADMIN]["containerInstanceArn"] = manifest["new_host"]
        with self.assertRaises(api.UnsafeRollout):
            api.preflight(moved, manifest)
        self.assertEqual(api.rollback_request(manifest)["taskDefinition"],
                         manifest["prior_api_task_definition"])

    def test_admin_rollout_requires_filter_api_and_original_worker(self):
        manifest, snapshot, prior = filter_admin_fixture()
        admin.preflight(snapshot, manifest)
        self.assertEqual(admin.admin_task_request(prior, manifest)["containerDefinitions"][0]["image"],
                         admin.ADMIN_REPOSITORY + "@" + admin.FILTER_ADMIN_DIGEST)
        moved = copy.deepcopy(snapshot)
        moved["tasks"][admin.WORKER]["containerInstanceArn"] = manifest["new_host"]
        with self.assertRaises(admin.UnsafeRollout):
            admin.preflight(moved, manifest)
        wrong = {**manifest, "api_digest": "sha256:" + "e" * 64}
        with self.assertRaises(admin.UnsafeRollout):
            admin.validate_manifest(wrong)

    def test_roles_are_exact_and_separate(self):
        for kind, service in (("api", api.API), ("admin", admin.ADMIN)):
            with self.subTest(kind=kind):
                policy = json.loads((ROOT / "iam" / f"fieldzilla-pr1026-{kind}-only-deploy-policy.json").read_text())
                registrations = [row for row in policy["Statement"] if "ecs:RegisterTaskDefinition" in row["Action"]]
                updates = [row for row in policy["Statement"] if "ecs:UpdateService" in row["Action"]]
                self.assertEqual(len(registrations), 1)
                self.assertEqual(len(updates), 1)
                self.assertEqual(registrations[0]["Condition"]["StringEquals"]["aws:RequestTag/promotion-pr"], "1026")
                self.assertEqual(registrations[0]["Condition"]["StringEquals"]["aws:RequestTag/source-sha"], api.FILTER_MERGE)
                self.assertTrue(updates[0]["Resource"].endswith("/" + service))
                self.assertNotIn("worker", json.dumps(policy).lower())
                if kind == "admin":
                    host_reads = [row for row in policy["Statement"]
                                  if row["Action"] == "ecs:ListContainerInstances"]
                    self.assertEqual(len(host_reads), 1)
                    self.assertEqual(host_reads[0]["Resource"],
                                     "arn:aws:ecs:ap-south-1:918870682888:cluster/fieldzilla-production")
                trust = (ROOT / "iam" / f"fieldzilla-pr1026-{kind}-only-deploy-trust.template.json").read_text()
                self.assertEqual(trust.count("${IMMUTABLE_RELEASE_TAG}"), 1)


if __name__ == "__main__":
    unittest.main()
