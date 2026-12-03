"""Critical guards for the new Admin-only overlap lane."""

import copy
import json
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "fieldzilla-production"))
import admin_only_rollout as rollout  # noqa: E402
import admin_only_runner as runner  # noqa: E402


def fixture():
    prefix = "arn:aws:ecs:ap-south-1:918870682888:"
    task = lambda value: prefix + "task/fieldzilla-production/" + value * 32
    host = lambda value: prefix + "container-instance/fieldzilla-production/" + value * 32
    definition = lambda name, revision: prefix + f"task-definition/fieldzilla-production-{name}:{revision}"
    manifest = {
        "promotion_pr": 1005,
        "head_sha": rollout.HEAD,
        "source_sha": rollout.MERGE,
        "admin_digest": "sha256:" + "a" * 64,
        "prior_admin_digest": "sha256:" + "b" * 64,
        "prior_admin_task_definition": definition("admin-web", 38),
        "api_task_definition": definition("api", 43),
        "worker_task_definition": definition("worker", 6),
        "api_task_arn": task("2"),
        "worker_task_arn": task("3"),
        "admin_task_arn": task("1"),
        "api_digest": "sha256:" + "c" * 64,
        "worker_digest": "sha256:" + "d" * 64,
        "old_host": host("4"),
        "new_host": host("5"),
        "api_host": host("5"),
    }
    services = {}
    tasks = {}
    for name, key, task_key, digest_key in (
        (rollout.ADMIN, "prior_admin_task_definition", "admin_task_arn", "prior_admin_digest"),
        (rollout.API, "api_task_definition", "api_task_arn", "api_digest"),
        (rollout.WORKER, "worker_task_definition", "worker_task_arn", "worker_digest"),
    ):
        services[name] = {
            "serviceName": name, "status": "ACTIVE", "desiredCount": 1,
            "runningCount": 1, "pendingCount": 0,
            "taskDefinition": manifest[key],
            "deployments": [{"status": "PRIMARY", "rolloutState": "COMPLETED"}],
        }
        tasks[name] = {
            "taskArn": manifest[task_key], "taskDefinitionArn": manifest[key],
            "containerInstanceArn": manifest["api_host"] if name == rollout.API else manifest["old_host"],
            "lastStatus": "RUNNING",
            "containers": [{"imageDigest": manifest[digest_key]}],
        }
    services[rollout.ADMIN]["loadBalancers"] = [{
        "targetGroupArn": rollout.ADMIN_TARGET_GROUP,
        "containerName": "admin-web", "containerPort": 80,
    }]
    snapshot = {
        "container_instances": {manifest["old_host"], manifest["new_host"]},
        "asg": {"MinSize": 2, "DesiredCapacity": 2, "MaxSize": 2},
        "services": services, "tasks": tasks,
        "admin_target_health": "healthy", "api_target_health": "healthy",
        "admin_target_host": manifest["old_host"],
        "api_target_host": manifest["api_host"],
        "candidate_digest": manifest["admin_digest"],
        "candidate_tag": rollout.MERGE,
    }
    prior = {
        "taskDefinitionArn": manifest["prior_admin_task_definition"],
        "family": rollout.ADMIN, "networkMode": "bridge",
        "executionRoleArn": "arn:aws:iam::918870682888:role/SynergieFieldzillaProductionAdminExecution",
        "containerDefinitions": [{
            "name": "admin-web",
            "image": rollout.ADMIN_REPOSITORY + "@" + manifest["prior_admin_digest"],
            "memory": 128,
            "portMappings": [{"containerPort": 80, "hostPort": 80, "protocol": "tcp"}],
        }],
    }
    return manifest, snapshot, prior


class AdminOnlyTests(unittest.TestCase):
    def test_authorization_precedes_only_admin_mutations(self):
        manifest, snapshot, prior = fixture()
        calls = []
        new_arn = manifest["prior_admin_task_definition"].replace(":38", ":39")

        def aws(service, action, request):
            calls.append((service, action, request))
            if action == "register-task-definition":
                return {"taskDefinition": {"taskDefinitionArn": new_arn}}
            return {}

        result = rollout.begin(snapshot, manifest, prior,
                               authorize=lambda: calls.append(("approval",)),
                               read_snapshot=lambda: snapshot, aws=aws)
        self.assertEqual(result, new_arn)
        self.assertEqual([row[1] if len(row) > 1 else row[0] for row in calls],
                         ["approval", "register-task-definition", "update-service"])
        self.assertEqual(calls[-1][2]["service"], rollout.ADMIN)
        self.assertEqual(calls[-1][2]["deploymentConfiguration"], {
            "minimumHealthyPercent": 100, "maximumPercent": 200,
            "deploymentCircuitBreaker": {"enable": True, "rollback": True},
        })
        self.assertEqual(calls[1][2]["containerDefinitions"][0]["image"],
                         rollout.ADMIN_REPOSITORY + "@" + manifest["admin_digest"])
        self.assertEqual(prior["containerDefinitions"][0]["image"],
                         rollout.ADMIN_REPOSITORY + "@" + manifest["prior_admin_digest"])

    def test_fail_closed_on_api_or_worker_drift_before_approval(self):
        for name in (rollout.API, rollout.WORKER):
            manifest, snapshot, prior = fixture()
            snapshot["tasks"][name]["taskArn"] = "other"
            calls = []
            with self.assertRaises(rollout.UnsafeRollout):
                rollout.begin(snapshot, manifest, prior,
                              authorize=lambda: calls.append("approve"),
                              read_snapshot=lambda: snapshot,
                              aws=lambda *args: calls.append(args))
            self.assertEqual(calls, [])

    def test_requires_second_host_and_healthy_targets(self):
        for change in ("single_host", "admin_unhealthy", "api_unhealthy", "asg_scale_in", "api_relocated"):
            manifest, snapshot, _ = fixture()
            if change == "single_host":
                snapshot["container_instances"].remove(manifest["new_host"])
            elif change == "admin_unhealthy":
                snapshot["admin_target_health"] = "unhealthy"
            elif change == "asg_scale_in":
                snapshot["asg"]["MinSize"] = 1
            elif change == "api_relocated":
                snapshot["tasks"][rollout.API]["containerInstanceArn"] = manifest["old_host"]
            else:
                snapshot["api_target_health"] = "unhealthy"
            with self.assertRaises(rollout.UnsafeRollout):
                rollout.preflight(snapshot, manifest)

    def test_rechecks_live_state_after_approval_before_mutation(self):
        manifest, snapshot, prior = fixture()
        drifted = copy.deepcopy(snapshot)
        drifted["tasks"][rollout.WORKER]["containers"][0]["imageDigest"] = "sha256:" + "e" * 64
        calls = []
        with self.assertRaises(rollout.UnsafeRollout):
            rollout.begin(snapshot, manifest, prior,
                          authorize=lambda: calls.append("approval"),
                          read_snapshot=lambda: drifted,
                          aws=lambda *args: calls.append(args))
        self.assertEqual(calls, ["approval"])

    def test_collects_authoritative_candidate_and_two_host_health(self):
        manifest, snapshot, _ = fixture()
        ec2 = {manifest["old_host"]: "i-old", manifest["new_host"]: "i-new"}

        def aws(service, action, request):
            if action == "describe-services":
                return {"services": list(snapshot["services"].values())}
            if action == "list-tasks":
                return {"taskArns": [snapshot["tasks"][request["serviceName"]]["taskArn"]]}
            if action == "describe-tasks":
                name = next(name for name, row in snapshot["tasks"].items()
                            if row["taskArn"] == request["tasks"][0])
                return {"tasks": [{**snapshot["tasks"][name], "group": "service:" + name}]}
            if action == "list-container-instances":
                return {"containerInstanceArns": list(ec2)}
            if action == "describe-container-instances":
                return {"containerInstances": [
                    {"containerInstanceArn": arn, "ec2InstanceId": instance, "status": "ACTIVE"}
                    for arn, instance in ec2.items()
                ]}
            if action == "describe-auto-scaling-groups":
                return {"AutoScalingGroups": [{
                    "AutoScalingGroupName": "fieldzilla-production-ecs",
                    "MinSize": 2, "DesiredCapacity": 2, "MaxSize": 2,
                }]}
            if action == "describe-target-health":
                port = 80 if request["TargetGroupArn"] == rollout.ADMIN_TARGET_GROUP else 8000
                return {"TargetHealthDescriptions": [{
                    "Target": {"Id": "i-old" if port == 80 else "i-new", "Port": port},
                    "TargetHealth": {"State": "healthy"},
                }]}
            if action == "describe-images":
                return {"imageDetails": [{
                    "imageDigest": manifest["admin_digest"], "imageTags": [rollout.MERGE],
                }]}
            raise AssertionError((service, action, request))

        live = rollout.collect_snapshot(aws)
        rollout.preflight(live, manifest)
        self.assertEqual(live["candidate_digest"], manifest["admin_digest"])
        self.assertEqual(live["api_target_host"], manifest["api_host"])

    def test_runtime_writer_poll_fails_immediately_on_api_target_health(self):
        manifest, snapshot, _ = fixture()

        def aws(service, action, request):
            if action == "describe-services":
                return {"services": [snapshot["services"][request["services"][0]]]}
            if action == "list-tasks":
                return {"taskArns": [snapshot["tasks"][request["serviceName"]]["taskArn"]]}
            if action == "describe-tasks":
                name = next(name for name, row in snapshot["tasks"].items()
                            if row["taskArn"] == request["tasks"][0])
                return {"tasks": [snapshot["tasks"][name]]}
            if action == "describe-target-health":
                self.assertEqual(request, {"TargetGroupArn": rollout.API_TARGET_GROUP})
                return {"TargetHealthDescriptions": [{
                    "Target": {"Port": 8000}, "TargetHealth": {"State": "unhealthy"},
                }]}
            raise AssertionError((service, action, request))

        with self.assertRaisesRegex(rollout.UnsafeRollout, "API ALB target health changed"):
            runner.check_writers(aws, manifest)

    def test_rollback_targets_prior_admin_only(self):
        manifest, _, _ = fixture()
        request = rollout.rollback_request(manifest)
        self.assertEqual(request["service"], rollout.ADMIN)
        self.assertEqual(request["taskDefinition"], manifest["prior_admin_task_definition"])

    def test_separate_recover_approval_precedes_admin_only_rollback(self):
        manifest, snapshot, _ = fixture()
        new_arn = manifest["prior_admin_task_definition"].replace(":38", ":39")
        new_task = manifest["admin_task_arn"].replace("1" * 32, "6" * 32)
        snapshot["services"][rollout.ADMIN]["taskDefinition"] = new_arn
        snapshot["tasks"][rollout.ADMIN].update({
            "taskArn": new_task, "taskDefinitionArn": new_arn,
            "containerInstanceArn": manifest["new_host"],
            "containers": [{"imageDigest": manifest["admin_digest"]}],
        })
        snapshot["admin_target_host"] = manifest["new_host"]
        calls = []
        rollout.begin_rollback(
            snapshot, manifest, authorize=lambda: calls.append("recover approval"),
            read_snapshot=lambda: snapshot,
            aws=lambda service, action, request: calls.append((service, action, request)),
        )
        self.assertEqual(calls[0], "recover approval")
        self.assertEqual(calls[1][1], "update-service")
        self.assertEqual(calls[1][2]["service"], rollout.ADMIN)
        self.assertEqual(calls[1][2]["taskDefinition"], manifest["prior_admin_task_definition"])

    def test_accepts_only_healthy_new_admin_on_second_host(self):
        manifest, snapshot, _ = fixture()
        new_arn = manifest["prior_admin_task_definition"].replace(":38", ":39")
        new_task = manifest["admin_task_arn"].replace("1" * 32, "6" * 32)
        snapshot["services"][rollout.ADMIN]["taskDefinition"] = new_arn
        snapshot["tasks"][rollout.ADMIN].update({
            "taskArn": new_task,
            "taskDefinitionArn": new_arn,
            "containerInstanceArn": manifest["new_host"],
            "containers": [{"imageDigest": manifest["admin_digest"]}],
        })
        snapshot["admin_target_host"] = manifest["new_host"]
        rollout.verify_deployed(snapshot, manifest, new_arn, new_task)
        snapshot["admin_target_health"] = "initial"
        with self.assertRaises(rollout.UnsafeRollout):
            rollout.verify_deployed(snapshot, manifest, new_arn, new_task)

    def test_iam_cannot_update_api_worker_or_scale_hosts(self):
        policy = json.loads((ROOT / "iam/fieldzilla-pr1005-admin-only-deploy-policy.json").read_text())
        updates = [row for row in policy["Statement"] if "ecs:UpdateService" in row["Action"]]
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0]["Resource"],
                         "arn:aws:ecs:ap-south-1:918870682888:service/fieldzilla-production/fieldzilla-production-admin-web")
        actions = {action for row in policy["Statement"]
                   for action in ([row["Action"]] if isinstance(row["Action"], str) else row["Action"])}
        self.assertFalse({"autoscaling:UpdateAutoScalingGroup", "ecs:DeleteService",
                          "ecs:StopTask", "elasticloadbalancing:ModifyListener"} & actions)
        self.assertEqual(runner.AdminAws.ALLOWED["autoscaling"], {"describe-auto-scaling-groups"})
        self.assertNotIn("register-targets", runner.AdminAws.ALLOWED["elbv2"])
        self.assertEqual({"register-task-definition", "update-service"}
                         & runner.AdminAws.ALLOWED["ecs"],
                         {"register-task-definition", "update-service"})


if __name__ == "__main__":
    unittest.main()
