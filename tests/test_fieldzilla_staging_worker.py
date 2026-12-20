"""The staging API release moves the worker with it, and only in staging."""

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import fieldzilla_ecs_iam as iam  # noqa: E402
import release_ecs  # noqa: E402

PREFIX = f"arn:aws:ecs:ap-south-1:{release_ecs.ACCOUNT}:task-definition/"
REGISTRY = f"{release_ecs.ACCOUNT}.dkr.ecr.ap-south-1.amazonaws.com/synergie/fieldzilla/"
OLD = PREFIX + "fieldzilla-staging-worker:20"
NEW = PREFIX + "fieldzilla-staging-worker:21"
API_OLD = PREFIX + "fieldzilla-staging-api:1"
API_NEW = PREFIX + "fieldzilla-staging-api:2"
SHA, DIGEST = "a" * 40, "sha256:" + "b" * 64


def definition(arn, name, image):
    return {"family": arn.split("/")[1].split(":")[0], "taskDefinitionArn": arn,
            "containerDefinitions": [{"name": name, "image": image, "command": [name]}]}


class WorkerCoordinationTests(unittest.TestCase):
    def setUp(self):
        self.ecs, ecr, elb, sts = (MagicMock() for _ in range(4))
        self.target = release_ecs.Target("staging", "fieldzilla-api", (self.ecs, ecr, elb, sts))
        self.definitions = {
            OLD: definition(OLD, "worker", REGISTRY + "production/api@" + DIGEST),
            API_OLD: definition(API_OLD, "api", REGISTRY + "staging/api@" + DIGEST),
        }
        self.running = {"api": API_OLD, "worker": OLD}
        self.updates = []
        self.crash = False

        def register(tags, **task):
            arn = NEW if task["family"].endswith("worker") else API_NEW
            self.definitions[arn] = dict(task, taskDefinitionArn=arn)
            self.tags = tags
            return {"taskDefinition": {"taskDefinitionArn": arn}}

        def update(cluster, service, taskDefinition):
            self.updates.append((service, taskDefinition))
            self.running[service] = taskDefinition

        def services(cluster, services):
            name = services[0]
            arn = self.running[name]
            return {"services": [{"serviceName": name, "status": "ACTIVE", "clusterArn": "x/fieldzilla",
                                  "taskDefinition": arn, "desiredCount": 1, "runningCount": 1,
                                  "pendingCount": 0, "deployments": [{}], "loadBalancers": []}]}

        def tasks(cluster, serviceName, desiredStatus):
            if self.crash and self.running[serviceName] == NEW:
                return {"taskArns": []}
            return {"taskArns": [self.running[serviceName]]}

        self.ecs.register_task_definition.side_effect = register
        self.ecs.update_service.side_effect = update
        self.ecs.describe_services.side_effect = services
        self.ecs.list_tasks.side_effect = tasks
        self.ecs.describe_tasks.side_effect = lambda cluster, tasks: {
            "tasks": [{"taskDefinitionArn": tasks[0]}]}
        self.ecs.describe_task_definition.side_effect = lambda taskDefinition, include: {
            "taskDefinition": self.definitions[taskDefinition], "tags": getattr(self, "tags", [])}

        self.target.artifact = {"source_sha": SHA, "image_digest": DIGEST}
        self.target.snapshot = {"sha": "c" * 40, "digest": DIGEST, "task": API_OLD,
                                "repository": "synergie/fieldzilla/staging/api"}
        self.target.companion_task = OLD
        self.target.live = MagicMock(return_value="c" * 40)
        self.target._image = MagicMock()
        self.target._service = lambda: {"taskDefinition": self.running["api"]}
        self.target._wait_for_healthy = MagicMock()
        patcher = patch.object(release_ecs.time, "sleep")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_worker_gets_the_api_image_after_the_api_and_keeps_its_own_command(self):
        self.target.install(SHA, "digest")
        self.assertEqual(self.updates, [("api", API_NEW), ("worker", NEW)])
        container = self.definitions[NEW]["containerDefinitions"][0]
        self.assertEqual(container["image"], REGISTRY + "staging/api@" + DIGEST)
        self.assertEqual(container["command"], ["worker"])

    def test_a_worker_that_does_not_stay_up_fails_the_release_and_both_go_back(self):
        self.crash = True
        with self.assertRaises(release_ecs.EcsReleaseError):
            self.target.install(SHA, "digest")
        self.target.restore("c" * 40)
        self.assertEqual(self.updates[-2:], [("worker", OLD), ("api", API_OLD)])

    def test_an_unreviewed_worker_definition_stops_before_anything_changes(self):
        self.definitions[OLD]["surprise"] = True
        self.target.schema = [{"name": "x"}]
        self.target._upgrade_staging = MagicMock()
        with self.assertRaises(release_ecs.EcsReleaseError):
            self.target.install(SHA, "digest")
        self.target._upgrade_staging.assert_not_called()
        self.assertEqual(self.updates, [])

    def test_an_unstable_worker_is_refused_before_the_release_starts(self):
        self.target.companion_task = None
        self.target.sts.get_caller_identity.return_value = {"Account": release_ecs.ACCOUNT}
        self.target.ecr.describe_repositories.return_value = {"repositories": [{"imageTagMutability": "IMMUTABLE"}]}
        self.target._identity = MagicMock(return_value=("c" * 40, DIGEST, "repo", {
            "taskDefinition": API_OLD, "desiredCount": 1, "runningCount": 1, "pendingCount": 0, "deployments": [{}],
            "deploymentConfiguration": {"minimumHealthyPercent": 100, "maximumPercent": 200}}, {}))
        self.target.preflight()
        self.target.healthy = MagicMock(return_value=True)
        self.target.backup()
        self.assertEqual(self.target.companion_task, OLD)
        self.crash = True
        self.running["worker"] = NEW
        self.definitions[NEW] = definition(NEW, "worker", "image")
        with self.assertRaises(release_ecs.EcsReleaseError):
            self.target.preflight()
        self.assertEqual(self.updates, [])

    def test_production_and_admin_have_no_companion(self):
        for environment, application in (("production", "fieldzilla-api"), ("production", "fieldzilla-admin"),
                                         ("staging", "fieldzilla-admin")):
            target = release_ecs.Target(environment, application, [MagicMock() for _ in range(4)])
            self.assertIsNone(target.companion)
            _, policy = iam.documents(application, environment, "a" * 40)
            self.assertNotIn("worker", str(policy).lower())

    def test_staging_api_may_update_only_the_staging_worker(self):
        _, policy = iam.documents("fieldzilla-api", "staging", "a" * 40)
        updates = [s["Resource"] for s in policy["Statement"] if s["Action"] == "ecs:UpdateService"]
        cluster = f"arn:aws:ecs:ap-south-1:{release_ecs.ACCOUNT}:service/fieldzilla/"
        self.assertEqual(updates, [cluster + "api", cluster + "worker"])


if __name__ == "__main__":
    unittest.main()
