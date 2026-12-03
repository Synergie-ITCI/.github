"""The PR 1007 capacity lane can add one host but cannot scale in or move writers."""

import copy
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from api_only_capacity import (  # noqa: E402
    ADMIN, API, ASG_ARN, HEAD, SOURCE, WORKER, UnsafeCapacity,
    execute, preflight, verify_ready,
)


OLD_EC2 = "i-" + "a" * 17
NEW_EC2 = "i-" + "b" * 17
OLD_HOST = "arn:aws:ecs:ap-south-1:918870682888:container-instance/fieldzilla-production/" + "c" * 32
NEW_HOST = "arn:aws:ecs:ap-south-1:918870682888:container-instance/fieldzilla-production/" + "d" * 32


def fixture():
    manifest = {"promotion_pr": 1007, "head_sha": HEAD, "source_sha": SOURCE,
                "asg_arn": ASG_ARN, "old_ec2_instance_id": OLD_EC2}
    services, tasks = {}, {}
    for short, name in (("admin", ADMIN), ("api", API), ("worker", WORKER)):
        revision = {"admin": 38, "api": 43, "worker": 6}[short]
        definition = f"arn:aws:ecs:ap-south-1:918870682888:task-definition/{name}:{revision}"
        arn = "arn:aws:ecs:ap-south-1:918870682888:task/fieldzilla-production/" + {"admin": "1", "api": "2", "worker": "3"}[short] * 32
        digest = {"admin": "sha256:" + "a" * 64,
                  "api": "sha256:d2c07da32d2376523a5bc099836f5fdc13876973060f2532a20debae148f771f",
                  "worker": "sha256:298f0d3f6ad254a53c1881b01722662c634c1091928da71518ddfe0ce1452153"}[short]
        manifest.update({short + "_task_arn": arn, short + "_task_definition": definition,
                         short + "_digest": digest})
        services[name] = {"status": "ACTIVE", "desiredCount": 1,
                          "runningCount": 1, "pendingCount": 0,
                          "taskDefinition": definition,
                          "deployments": [{"status": "PRIMARY", "rolloutState": "COMPLETED"}]}
        tasks[name] = {"taskArn": arn, "taskDefinitionArn": definition,
                       "lastStatus": "RUNNING", "containerInstanceArn": OLD_HOST,
                       "containers": [{"imageDigest": digest}]}
    snapshot = {
        "asg": {"MinSize": 1, "DesiredCapacity": 1, "MaxSize": 2,
                "Instances": [{"InstanceId": OLD_EC2,
                               "LifecycleState": "InService", "HealthStatus": "Healthy"}]},
        "services": services, "tasks": tasks, "container_instances": [OLD_HOST],
        "hosts": [{"containerInstanceArn": OLD_HOST, "ec2InstanceId": OLD_EC2,
                   "status": "ACTIVE"}],
        "targets": {key: [{"Target": {"Id": OLD_EC2, "Port": port},
                            "TargetHealth": {"State": "healthy"}}]
                    for key, port in (("admin", 80), ("api", 8000))},
    }
    return manifest, snapshot


class ApiCapacityTests(unittest.TestCase):
    def test_iam_has_only_exact_asg_two_host_pin_write_action(self):
        policy = json.loads((ROOT / "iam/fieldzilla-pr1007-api-capacity-policy.json").read_text())
        actions = [(action, statement["Resource"])
                   for statement in policy["Statement"]
                   for action in (statement["Action"] if isinstance(statement["Action"], list)
                                  else [statement["Action"]])]
        writes = [(action, resource) for action, resource in actions
                  if not (action.startswith("ecs:Describe") or action.startswith("ecs:List")
                          or action.startswith("autoscaling:Describe")
                          or action.startswith("elasticloadbalancing:Describe"))]
        self.assertEqual(writes, [("autoscaling:UpdateAutoScalingGroup", ASG_ARN)])
        update = next(row for row in policy["Statement"]
                      if row["Action"] == "autoscaling:UpdateAutoScalingGroup")
        self.assertEqual(update["Condition"]["NumericEquals"], {"autoscaling:MinSize": 2})

    def test_protected_capacity_workflow_uses_only_dedicated_role_and_runner(self):
        workflow = (ROOT / ".github/workflows/fieldzilla-production-api-only.yml").read_text()
        self.assertIn("SynergieFieldzillaProductionApiCapacity", workflow)
        self.assertIn("api_only_capacity_runner.py validate", workflow)
        self.assertIn("api_only_capacity_runner.py execute", workflow)
        self.assertNotIn("application_runner.py execute-production", workflow)
        self.assertNotIn("fieldzilla-production-application.yml", workflow)

    def test_role_trust_requires_immutable_capacity_workflow_and_production_environment(self):
        trust = json.loads((ROOT / "iam/fieldzilla-pr1007-api-capacity-trust.template.json").read_text())
        conditions = trust["Statement"][0]["Condition"]["StringEquals"]
        self.assertEqual(conditions["token.actions.githubusercontent.com:job_workflow_ref"],
                         "Synergie-ITCI/.github/.github/workflows/fieldzilla-production-api-only.yml@refs/tags/${IMMUTABLE_RELEASE_TAG}")
        self.assertEqual(conditions["token.actions.githubusercontent.com:environment"],
                         "synergie-app-production")
        self.assertEqual(conditions["token.actions.githubusercontent.com:ref"],
                         "refs/heads/main")

    def test_exact_baseline_and_one_approved_scale_out(self):
        manifest, snapshot = fixture()
        calls = []
        with patch("api_only_capacity.collect", side_effect=[snapshot, snapshot]) as reads:
            execute(manifest, authorize=lambda: calls.append("approval"),
                    aws=lambda service, action, request: calls.append((service, action, request)))
        self.assertEqual(reads.call_count, 2)
        self.assertEqual(calls, ["approval", (
            "autoscaling", "update-auto-scaling-group",
            {"AutoScalingGroupName": "fieldzilla-production-ecs", "MinSize": 2,
             "DesiredCapacity": 2})])

    def test_drift_rejects_before_approval_or_aws(self):
        manifest, snapshot = fixture()
        events = []
        snapshot["tasks"][API]["containers"][0]["imageDigest"] = "sha256:" + "f" * 64
        with self.assertRaises(UnsafeCapacity):
            with patch("api_only_capacity.collect", return_value=snapshot):
                execute(manifest, authorize=lambda: events.append("approval"),
                        aws=lambda *args: events.append("aws"))
        self.assertEqual(events, [])

    def test_asg_or_target_drift_rejects(self):
        manifest, snapshot = fixture()
        snapshot["asg"]["DesiredCapacity"] = 2
        with self.assertRaises(UnsafeCapacity):
            preflight(snapshot, manifest)

    def test_drift_after_approval_still_prevents_aws_write(self):
        manifest, snapshot = fixture()
        drifted = copy.deepcopy(snapshot)
        drifted["tasks"][WORKER]["taskArn"] = "arn:aws:ecs:ap-south-1:918870682888:task/fieldzilla-production/" + "f" * 32
        events = []
        with patch("api_only_capacity.collect", side_effect=[snapshot, drifted]):
            with self.assertRaises(UnsafeCapacity):
                execute(manifest, authorize=lambda: events.append("approval"),
                        aws=lambda *args: events.append("aws"))
        self.assertEqual(events, ["approval"])
        snapshot["asg"]["DesiredCapacity"] = 1
        snapshot["targets"]["api"][0]["TargetHealth"]["State"] = "unhealthy"
        with self.assertRaises(UnsafeCapacity):
            preflight(snapshot, manifest)

    def test_second_host_requires_original_tasks_and_targets(self):
        manifest, snapshot = fixture()
        ready = copy.deepcopy(snapshot)
        ready["asg"]["MinSize"] = 2
        ready["asg"]["DesiredCapacity"] = 2
        ready["asg"]["Instances"].append({"InstanceId": NEW_EC2,
                                           "LifecycleState": "InService",
                                           "HealthStatus": "Healthy"})
        ready["container_instances"].append(NEW_HOST)
        ready["hosts"].append({"containerInstanceArn": NEW_HOST,
                               "ec2InstanceId": NEW_EC2, "status": "ACTIVE"})
        self.assertEqual(verify_ready(ready, manifest), NEW_EC2)
        ready["tasks"][WORKER]["containerInstanceArn"] = NEW_HOST
        with self.assertRaises(UnsafeCapacity):
            verify_ready(ready, manifest)

    def test_wrong_source_or_host_rejects(self):
        manifest, snapshot = fixture()
        manifest["source_sha"] = "0" * 40
        with self.assertRaises(UnsafeCapacity):
            preflight(snapshot, manifest)
        manifest["source_sha"] = SOURCE
        manifest["old_ec2_instance_id"] = NEW_EC2
        with self.assertRaises(UnsafeCapacity):
            preflight(snapshot, manifest)


if __name__ == "__main__":
    unittest.main()
