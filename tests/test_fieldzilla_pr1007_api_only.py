"""Critical guards for the new API-only overlap lane."""

import copy
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "fieldzilla-production"))
import api_only_rollout as rollout  # noqa: E402
import api_only_runner as runner  # noqa: E402


def fixture():
    prefix = "arn:aws:ecs:ap-south-1:918870682888:"
    task = lambda value: prefix + "task/fieldzilla-production/" + value * 32
    host = lambda value: prefix + "container-instance/fieldzilla-production/" + value * 32
    definition = lambda name, revision: prefix + f"task-definition/fieldzilla-production-{name}:{revision}"
    manifest = {
        "promotion_pr": 1007,
        "head_sha": rollout.HEAD,
        "source_sha": rollout.MERGE,
        "api_digest": rollout.CANDIDATE_DIGEST,
        "prior_api_digest": rollout.PRIOR_DIGEST,
        "prior_api_task_definition": definition("api", 43),
        "admin_task_definition": definition("admin-web", 38),
        "worker_task_definition": definition("worker", 6),
        "admin_task_arn": task("2"),
        "worker_task_arn": task("3"),
        "api_task_arn": task("1"),
        "admin_digest": "sha256:" + "c" * 64,
        "worker_digest": "sha256:" + "d" * 64,
        "old_host": host("4"),
        "new_host": host("5"),
    }
    services = {}
    tasks = {}
    for name, key, task_key, digest_key in (
        (rollout.API, "prior_api_task_definition", "api_task_arn", "prior_api_digest"),
        (rollout.ADMIN, "admin_task_definition", "admin_task_arn", "admin_digest"),
        (rollout.WORKER, "worker_task_definition", "worker_task_arn", "worker_digest"),
    ):
        services[name] = {
            "serviceName": name, "status": "ACTIVE", "desiredCount": 1,
            "runningCount": 1, "pendingCount": 0,
            "taskDefinition": manifest[key],
            "deployments": [{"status": "PRIMARY", "rolloutState": "COMPLETED"}],
            "deploymentConfiguration": {"minimumHealthyPercent": 0, "maximumPercent": 100, "deploymentCircuitBreaker": {"rollback": False}},
        }
        tasks[name] = {
            "taskArn": manifest[task_key], "taskDefinitionArn": manifest[key],
            "containerInstanceArn": manifest["old_host"], "lastStatus": "RUNNING",
            "containers": [{"imageDigest": manifest[digest_key]}],
        }
    services[rollout.API]["loadBalancers"] = [{
        "targetGroupArn": rollout.API_TARGET_GROUP,
        "containerName": "api", "containerPort": 8000,
    }]
    snapshot = {
        "container_instances": {manifest["old_host"], manifest["new_host"]},
        "services": services, "tasks": tasks,
        "api_target_health": "healthy", "admin_target_health": "healthy",
        "api_target_host": manifest["old_host"],
        "admin_target_host": manifest["old_host"],
        "candidate_digest": manifest["api_digest"],
        "candidate_tag": rollout.MERGE,
    }
    prior = {
        "taskDefinitionArn": manifest["prior_api_task_definition"],
        "family": rollout.API, "networkMode": "bridge",
        "executionRoleArn": "arn:aws:iam::918870682888:role/SynergieFieldzillaProductionTaskExecution",
        "containerDefinitions": [{
            "name": "api",
            "image": rollout.API_REPOSITORY + "@" + manifest["prior_api_digest"],
            "memory": 128,
            "portMappings": [{"containerPort": 8000, "hostPort": 8000, "protocol": "tcp"}],
        }],
    }
    return manifest, snapshot, prior


class ApiOnlyTests(unittest.TestCase):
    def test_latest_exact_head_governance_passes_after_cancelled_prior_run(self):
        from api_only_runner import BASE

        def github(path):
            if path.endswith("/pulls/1007"):
                return {"state": "closed", "merged": True,
                        "head": {"sha": rollout.HEAD}, "base": {"sha": BASE},
                        "merge_commit_sha": rollout.MERGE}
            if path.endswith("/git/commits/" + rollout.HEAD):
                return {"tree": {"sha": "same"}}
            if path.endswith("/git/commits/" + rollout.MERGE):
                return {"tree": {"sha": "same"},
                        "parents": [{"sha": BASE}, {"sha": rollout.HEAD}]}
            return {"total_count": 3, "check_runs": [
                {"name": "Architecture Governance", "head_sha": rollout.HEAD,
                 "status": "completed", "conclusion": "cancelled",
                 "completed_at": "2026-12-03T08:02:13Z", "id": 1},
                {"name": "Architecture Governance", "head_sha": rollout.HEAD,
                 "status": "completed", "conclusion": "success",
                 "completed_at": "2026-12-03T08:06:39Z", "id": 2},
                {"name": "pr-qa / Pull Request Quality Assurance",
                 "head_sha": rollout.HEAD, "status": "completed",
                 "conclusion": "success", "completed_at": "2026-12-03T08:06:35Z", "id": 3},
            ]}

        with patch.object(runner, "github_api", side_effect=github):
            runner.verify_source()

    def test_old_api_target_stays_healthy_until_new_target_is_healthy(self):
        manifest, _, _ = fixture()
        state = {"i-old": "healthy", "i-new": "initial"}

        def aws(service, action, request):
            if action == "describe-container-instances":
                return {"containerInstances": [
                    {"containerInstanceArn": manifest["old_host"], "ec2InstanceId": "i-old"},
                    {"containerInstanceArn": manifest["new_host"], "ec2InstanceId": "i-new"},
                ]}
            if action == "describe-target-health":
                return {"TargetHealthDescriptions": [
                    {"Target": {"Id": host, "Port": 8000},
                     "TargetHealth": {"State": health}}
                    for host, health in state.items()
                ]}
            raise AssertionError((service, action, request))

        runner.check_api_overlap(aws, manifest)
        state["i-old"] = "draining"
        with self.assertRaisesRegex(rollout.UnsafeRollout, "before replacement was healthy"):
            runner.check_api_overlap(aws, manifest)
        state["i-new"] = "healthy"
        runner.check_api_overlap(aws, manifest)

    def test_authorization_precedes_only_api_mutations(self):
        manifest, snapshot, prior = fixture()
        calls = []
        new_arn = manifest["prior_api_task_definition"].replace(":43", ":44")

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
        self.assertEqual(calls[-1][2]["service"], rollout.API)
        self.assertEqual(calls[-1][2]["deploymentConfiguration"], {
            "minimumHealthyPercent": 100, "maximumPercent": 200,
            "deploymentCircuitBreaker": {"enable": True, "rollback": True},
        })
        self.assertEqual(calls[1][2]["containerDefinitions"][0]["image"],
                         rollout.API_REPOSITORY + "@" + manifest["api_digest"])
        self.assertEqual(prior["containerDefinitions"][0]["image"],
                         rollout.API_REPOSITORY + "@" + manifest["prior_api_digest"])

    def test_fail_closed_on_admin_or_worker_drift_before_approval(self):
        for name in (rollout.ADMIN, rollout.WORKER):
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
        for change in ("single_host", "api_unhealthy", "admin_unhealthy"):
            manifest, snapshot, _ = fixture()
            if change == "single_host":
                snapshot["container_instances"].remove(manifest["new_host"])
            elif change == "api_unhealthy":
                snapshot["api_target_health"] = "unhealthy"
            else:
                snapshot["admin_target_health"] = "unhealthy"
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
            if action == "describe-auto-scaling-groups":
                return {"AutoScalingGroups": [{
                    "AutoScalingGroupName": rollout.ASG,
                    "MinSize": 2, "DesiredCapacity": 2, "MaxSize": 2,
                    "Instances": [
                        {"InstanceId": "i-old", "LifecycleState": "InService", "HealthStatus": "Healthy"},
                        {"InstanceId": "i-new", "LifecycleState": "InService", "HealthStatus": "Healthy"},
                    ],
                }]}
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
            if action == "describe-target-health":
                port = 8000 if request["TargetGroupArn"] == rollout.API_TARGET_GROUP else 80
                return {"TargetHealthDescriptions": [{
                    "Target": {"Id": "i-old", "Port": port},
                    "TargetHealth": {"State": "healthy"},
                }]}
            if action == "describe-images":
                return {"imageDetails": [{
                    "imageDigest": manifest["api_digest"], "imageTags": [rollout.MERGE],
                }]}
            raise AssertionError((service, action, request))

        live = rollout.collect_snapshot(aws)
        rollout.preflight(live, manifest)
        self.assertEqual(live["candidate_digest"], manifest["api_digest"])
        self.assertEqual(live["admin_target_host"], manifest["old_host"])

    def test_runtime_writer_poll_fails_immediately_on_admin_target_health(self):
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
                return {"TargetHealthDescriptions": [{
                    "Target": {"Port": 80}, "TargetHealth": {"State": "unhealthy"},
                }]}
            if action == "describe-container-instances":
                return {"containerInstances": [{
                    "containerInstanceArn": manifest["old_host"],
                    "ec2InstanceId": "i-old",
                }]}
            raise AssertionError((service, action, request))

        with self.assertRaisesRegex(rollout.UnsafeRollout, "Admin ALB target health changed"):
            runner.check_writers(aws, manifest)

    def test_accepts_only_healthy_new_api_on_second_host(self):
        manifest, snapshot, _ = fixture()
        new_arn = manifest["prior_api_task_definition"].replace(":43", ":44")
        new_task = manifest["api_task_arn"].replace("1" * 32, "6" * 32)
        snapshot["services"][rollout.API]["taskDefinition"] = new_arn
        snapshot["tasks"][rollout.API].update({
            "taskArn": new_task,
            "taskDefinitionArn": new_arn,
            "containerInstanceArn": manifest["new_host"],
            "containers": [{"imageDigest": manifest["api_digest"]}],
        })
        snapshot["api_target_host"] = manifest["new_host"]
        rollout.verify_deployed(snapshot, manifest, new_arn, new_task)
        snapshot["api_target_health"] = "initial"
        with self.assertRaises(rollout.UnsafeRollout):
            rollout.verify_deployed(snapshot, manifest, new_arn, new_task)

    def test_iam_cannot_update_admin_worker_or_scale_hosts(self):
        policy = json.loads((ROOT / "iam/fieldzilla-pr1007-api-only-deploy-policy.json").read_text())
        updates = [row for row in policy["Statement"] if "ecs:UpdateService" in row["Action"]]
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0]["Resource"],
                         "arn:aws:ecs:ap-south-1:918870682888:service/fieldzilla-production/fieldzilla-production-api")
        actions = {action for row in policy["Statement"]
                   for action in ([row["Action"]] if isinstance(row["Action"], str) else row["Action"])}
        self.assertFalse({"autoscaling:UpdateAutoScalingGroup", "ecs:DeleteService",
                          "ecs:StopTask", "elasticloadbalancing:ModifyListener"} & actions)
        self.assertEqual(runner.ApiAws.ALLOWED["autoscaling"],
                         {"describe-auto-scaling-groups"})
        self.assertNotIn("register-targets", runner.ApiAws.ALLOWED["elbv2"])
        self.assertEqual({"register-task-definition", "update-service"}
                         & runner.ApiAws.ALLOWED["ecs"],
                         {"register-task-definition", "update-service"})

    def test_host_inventory_read_uses_exact_cluster_resource(self):
        cluster = "arn:aws:ecs:ap-south-1:918870682888:cluster/fieldzilla-production"
        for kind in ("capacity", "only-deploy"):
            path = ROOT / f"iam/fieldzilla-pr1007-api-{kind}-policy.json"
            policy = json.loads(path.read_text())
            matches = [row for row in policy["Statement"]
                       if "ecs:ListContainerInstances" in row["Action"]]
            self.assertEqual(len(matches), 1)
            self.assertEqual(matches[0]["Resource"], cluster)
            self.assertNotIn("Condition", matches[0])

    def test_task_definition_read_uses_supported_region_scope(self):
        policy = json.loads((ROOT / "iam/fieldzilla-pr1007-api-only-deploy-policy.json").read_text())
        matches = [row for row in policy["Statement"]
                   if row["Action"] == "ecs:DescribeTaskDefinition"]
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["Resource"], "*")
        self.assertEqual(matches[0]["Condition"]["StringEquals"],
                         {"aws:RequestedRegion": "ap-south-1"})


if __name__ == "__main__":
    unittest.main()
