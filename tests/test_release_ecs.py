"""Adversarial checks for the registered, single-component ECS target."""

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import release_ecs  # noqa: E402


class EcsTargetTests(unittest.TestCase):
    def setUp(self):
        self.ecs, self.ecr, self.elb, self.sts = (MagicMock() for _ in range(4))
        self.target = release_ecs.Target("staging", "fieldzilla-admin",
                                         (self.ecs, self.ecr, self.elb, self.sts))
        self.sha = "a" * 40
        self.digest = "sha256:" + "b" * 64
        self.task = f"arn:aws:ecs:ap-south-1:{release_ecs.ACCOUNT}:task-definition/fieldzilla-staging-admin-web:1"
        self.image = (f"{release_ecs.ACCOUNT}.dkr.ecr.ap-south-1.amazonaws.com/"
                      f"{self.target.repository}@{self.digest}")
        self.service = {
            "serviceName": "admin-web", "status": "ACTIVE",
            "clusterArn": f"arn:aws:ecs:ap-south-1:{release_ecs.ACCOUNT}:cluster/fieldzilla",
            "taskDefinition": self.task, "desiredCount": 1, "runningCount": 1,
            "pendingCount": 0, "deployments": [{}],
            "deploymentConfiguration": {"minimumHealthyPercent": 100, "maximumPercent": 200},
            "loadBalancers": [{"targetGroupArn": "exact-admin-target"}],
        }
        self.task_data = {"family": self.target.family,
                          "taskDefinitionArn": self.task,
                          "containerDefinitions": [{"name": "admin-web", "image": self.image}]}
        self.ecs.describe_services.return_value = {"services": [self.service]}
        self.ecs.describe_task_definition.return_value = {"taskDefinition": self.task_data, "tags": []}
        self.ecr.describe_images.return_value = {"imageDetails": [{"imageDigest": self.digest,
                                                                      "imageTags": [self.sha],
                                                                      "imageManifestMediaType":
                                                                      "application/vnd.oci.image.manifest.v1+json"}]}
        self.ecr.describe_repositories.return_value = {"repositories": [{"imageTagMutability": "IMMUTABLE"}]}
        self.sts.get_caller_identity.return_value = {"Account": release_ecs.ACCOUNT}

    def test_preflight_rejects_service_outside_registered_component(self):
        self.service["serviceName"] = "worker"
        with self.assertRaises(release_ecs.EcsReleaseError):
            self.target.preflight()

    def test_preflight_rejects_missing_overlap_capacity(self):
        self.service["deploymentConfiguration"]["minimumHealthyPercent"] = 50
        with self.assertRaises(release_ecs.EcsReleaseError):
            self.target.preflight()

    def test_preflight_rejects_mutable_ecr_tags(self):
        self.ecr.describe_repositories.return_value = {"repositories": [{"imageTagMutability": "MUTABLE"}]}
        with self.assertRaises(release_ecs.EcsReleaseError):
            self.target.preflight()

    def test_preflight_rejects_wrong_tenant_account(self):
        self.sts.get_caller_identity.return_value = {"Account": "000000000000"}
        with self.assertRaises(release_ecs.EcsReleaseError):
            self.target.preflight()

    def test_manifest_must_match_exact_component_and_digest(self):
        manifest = {"application": "fieldzilla-api", "source_sha": self.sha,
                    "repository": self.target.source_repository, "image_digest": self.digest}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "candidate.json"
            path.write_text(json.dumps(manifest))
            with self.assertRaises(release_ecs.EcsReleaseError):
                self.target.store(self.sha, hashlib.sha256(path.read_bytes()).hexdigest(), path)
        self.ecs.update_service.assert_not_called()

    def test_health_allows_only_draining_old_target_beside_healthy_replacement(self):
        self.target.expected = {"sha": self.sha, "digest": self.digest, "task": self.task}
        self.target._identity = MagicMock(return_value=(self.sha, self.digest,
                                                        self.target.repository, self.service, self.task_data))
        self.ecs.list_tasks.return_value = {"taskArns": ["exact-running-task"]}
        self.ecs.describe_tasks.return_value = {"tasks": [{
            "taskDefinitionArn": self.task, "containers": [{"imageDigest": self.digest}],
        }]}
        healthy = {"TargetHealth": {"State": "healthy"}}
        draining = {"TargetHealth": {"State": "draining"}}
        unhealthy = {"TargetHealth": {"State": "unhealthy"}}
        with patch.object(release_ecs.urllib.request, "urlopen") as open_url:
            open_url.return_value.__enter__.return_value.status = 200
            self.elb.describe_target_health.return_value = {
                "TargetHealthDescriptions": [healthy, draining]}
            self.assertTrue(self.target.healthy())
            self.elb.describe_target_health.return_value = {
                "TargetHealthDescriptions": [draining]}
            self.assertFalse(self.target.healthy())
            self.elb.describe_target_health.return_value = {
                "TargetHealthDescriptions": [healthy, unhealthy]}
            self.assertFalse(self.target.healthy())

    def test_rollback_uses_only_snapshotted_admin_task(self):
        self.target.snapshot = {"sha": self.sha, "digest": self.digest,
                                "repository": self.target.repository, "task": self.task}
        self.target._wait_for_healthy = MagicMock()
        with self.assertRaises(release_ecs.EcsReleaseError):
            self.target.restore("c" * 40)
        self.ecs.update_service.assert_not_called()
        self.target.restore(self.sha)
        self.ecs.update_service.assert_called_once_with(cluster="fieldzilla", service="admin-web",
                                                        taskDefinition=self.task)

    def test_caller_cannot_select_worker_or_arbitrary_resources(self):
        with self.assertRaises(release_ecs.EcsReleaseError):
            release_ecs.Target("production", "fieldzilla-worker",
                               (self.ecs, self.ecr, self.elb, self.sts))
        with self.assertRaises(release_ecs.EcsReleaseError):
            release_ecs.from_settings("staging", {"service": "worker"})


if __name__ == "__main__":
    unittest.main()
