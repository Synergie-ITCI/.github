"""The Owner v3 API replacement preserves the split-host production baseline."""

import copy
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "fieldzilla-production"))
sys.path.insert(0, str(ROOT / "tests"))
import api_only_rollout as rollout  # noqa: E402
import api_only_runner as runner  # noqa: E402
from test_fieldzilla_pr1007_api_only import fixture  # noqa: E402


def owner_v3_fixture():
    manifest, snapshot, prior = fixture()
    manifest.update({
        "promotion_pr": 1023,
        "head_sha": rollout.OWNER_V3_HEAD,
        "source_sha": rollout.OWNER_V3_MERGE,
        "api_digest": rollout.OWNER_V3_CANDIDATE_DIGEST,
        "prior_api_digest": rollout.OWNER_V3_PRIOR_DIGEST,
        "prior_api_task_definition": manifest["prior_api_task_definition"].replace(":43", ":44"),
        "admin_digest": rollout.OWNER_V3_ADMIN_DIGEST,
        "worker_digest": rollout.OWNER_V3_WORKER_DIGEST,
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
        if name != rollout.API:
            task["containerInstanceArn"] = manifest["new_host"]
    snapshot["admin_target_host"] = manifest["new_host"]
    snapshot["candidate_tag"] = manifest["source_sha"]
    snapshot["candidate_digest"] = manifest["api_digest"]
    prior["taskDefinitionArn"] = manifest["prior_api_task_definition"]
    prior["containerDefinitions"][0]["image"] = (
        rollout.API_REPOSITORY + "@" + manifest["prior_api_digest"]
    )
    return manifest, snapshot, prior


class OwnerV3ApiOnlyTests(unittest.TestCase):
    def test_exact_split_host_baseline_and_api_request(self):
        manifest, snapshot, prior = owner_v3_fixture()
        rollout.preflight(snapshot, manifest)
        request = rollout.api_task_request(prior, manifest)
        self.assertEqual(request["containerDefinitions"][0]["image"],
                         rollout.API_REPOSITORY + "@" + manifest["api_digest"])
        self.assertIn({"key": "promotion-pr", "value": "1023"}, request["tags"])
        rollout.verify_unchanged(snapshot, manifest)

    def test_rejects_old_single_host_or_zero_minimum_baseline(self):
        manifest, snapshot, _ = owner_v3_fixture()
        old = copy.deepcopy(snapshot)
        old["services"][rollout.API]["deploymentConfiguration"]["minimumHealthyPercent"] = 0
        with self.assertRaises(rollout.UnsafeRollout):
            rollout.preflight(old, manifest)
        old = copy.deepcopy(snapshot)
        old["tasks"][rollout.ADMIN]["containerInstanceArn"] = manifest["old_host"]
        with self.assertRaises(rollout.UnsafeRollout):
            rollout.preflight(old, manifest)

    def test_rejects_wrong_worker_digest_or_source(self):
        manifest, _, _ = owner_v3_fixture()
        wrong = {**manifest, "worker_digest": "sha256:" + "e" * 64}
        with self.assertRaises(rollout.UnsafeRollout):
            rollout.validate_manifest(wrong)
        wrong = {**manifest, "source_sha": rollout.MERGE}
        with self.assertRaises(rollout.UnsafeRollout):
            rollout.validate_manifest(wrong)

    def test_runtime_guard_keeps_admin_and_worker_on_their_original_host(self):
        manifest, snapshot, _ = owner_v3_fixture()
        target_id = "i-0123456789abcdef0"

        def aws(service, action, request):
            if service == "ecs" and action == "describe-services":
                return {"services": [snapshot["services"][request["services"][0]]]}
            if service == "ecs" and action == "list-tasks":
                return {"taskArns": [snapshot["tasks"][request["serviceName"]]["taskArn"]]}
            if service == "ecs" and action == "describe-tasks":
                task = next(row for row in snapshot["tasks"].values()
                            if row["taskArn"] == request["tasks"][0])
                return {"tasks": [task]}
            if service == "elbv2" and action == "describe-target-health":
                return {"TargetHealthDescriptions": [{
                    "Target": {"Id": target_id, "Port": 80},
                    "TargetHealth": {"State": "healthy"},
                }]}
            if service == "ecs" and action == "describe-container-instances":
                return {"containerInstances": [{
                    "containerInstanceArn": manifest["new_host"],
                    "ec2InstanceId": target_id,
                }]}
            raise AssertionError((service, action, request))

        runner.check_writers(aws, manifest)
        snapshot["tasks"][rollout.WORKER]["containerInstanceArn"] = manifest["old_host"]
        with self.assertRaises(rollout.UnsafeRollout):
            runner.check_writers(aws, manifest)

    def test_exact_source_checks_are_required(self):
        manifest, _, _ = owner_v3_fixture()
        base = runner.OWNER_V3_BASE

        def github(path):
            if path.endswith("/pulls/1023"):
                return {"state": "closed", "merged": True,
                        "head": {"sha": rollout.OWNER_V3_HEAD},
                        "base": {"sha": base},
                        "merge_commit_sha": rollout.OWNER_V3_MERGE}
            if path.endswith("/git/commits/" + rollout.OWNER_V3_HEAD):
                return {"tree": {"sha": "same"}}
            if path.endswith("/git/commits/" + rollout.OWNER_V3_MERGE):
                return {"tree": {"sha": "same"}, "parents": [
                    {"sha": base}, {"sha": rollout.OWNER_V3_HEAD},
                ]}
            return {"total_count": 2, "check_runs": [
                {"name": name, "head_sha": rollout.OWNER_V3_HEAD,
                 "status": "completed", "conclusion": "success", "id": index}
                for index, name in enumerate((
                    "Architecture Governance", "pr-qa / Pull Request Quality Assurance"
                ), 1)
            ]}

        with patch.object(runner, "github_api", side_effect=github):
            runner.verify_source(manifest)
        with patch.object(runner, "github_api", side_effect=lambda path: {
            **github(path), "merge_commit_sha": rollout.MERGE
        } if path.endswith("/pulls/1023") else github(path)):
            with self.assertRaises(rollout.UnsafeRollout):
                runner.verify_source(manifest)

    def test_separately_authorized_recovery_restores_only_api(self):
        manifest, restored, _ = owner_v3_fixture()
        deployed = copy.deepcopy(restored)
        new_definition = manifest["prior_api_task_definition"].replace(":44", ":45")
        deployed["services"][rollout.API]["taskDefinition"] = new_definition
        deployed["tasks"][rollout.API].update({
            "taskArn": manifest["api_task_arn"].replace("1", "9"),
            "taskDefinitionArn": new_definition,
            "containerInstanceArn": manifest["new_host"],
            "containers": [{"imageDigest": manifest["api_digest"]}],
        })
        deployed["api_target_host"] = manifest["new_host"]
        calls = []
        rollout.begin_rollback(
            deployed, manifest,
            authorize=lambda: calls.append("owner-recovery-receipt"),
            read_snapshot=lambda: deployed,
            aws=lambda service, action, request: calls.append((service, action, request)),
        )
        self.assertEqual(calls, [
            "owner-recovery-receipt",
            ("ecs", "update-service", rollout.rollback_request(manifest)),
        ])
        rollout.verify_rolled_back(restored, manifest)
        changed = copy.deepcopy(deployed)
        changed["tasks"][rollout.ADMIN]["containers"][0]["imageDigest"] = "sha256:" + "e" * 64
        with self.assertRaises(rollout.UnsafeRollout):
            rollout.begin_rollback(changed, manifest, authorize=lambda: None,
                                   read_snapshot=lambda: changed, aws=lambda *args: None)

    def test_old_api_release_cannot_use_explicit_recovery(self):
        legacy, _, _ = fixture()
        with self.assertRaises(rollout.UnsafeRollout):
            rollout.rollback_request(legacy)


if __name__ == "__main__":
    unittest.main()
