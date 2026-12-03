"""PR 1007 capacity increment: pin two hosts and scale out, never scale in.

The caller must verify the exact reviewed PR, immutable central release and a
one-use owner approval before invoking ``begin``. AWS reads are authoritative;
the manifest is an expected-state assertion, not a source of live facts.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any


PR = 1007
SOURCE = "3733b0568812462683b8131903a9495b7b8e6eb8"
HEAD = "3a4d4c18947bd5a866719bfd39cfbf1c7c73447d"
API_DIGEST = "sha256:d2c07da32d2376523a5bc099836f5fdc13876973060f2532a20debae148f771f"
WORKER_DIGEST = "sha256:298f0d3f6ad254a53c1881b01722662c634c1091928da71518ddfe0ce1452153"
CLUSTER = "fieldzilla-production"
ASG = "fieldzilla-production-ecs"
ASG_ARN = (
    "arn:aws:autoscaling:ap-south-1:918870682888:autoScalingGroup:"
    "1f873be8-56fd-4966-94c4-b46d87e6707a:"
    "autoScalingGroupName/fieldzilla-production-ecs"
)
ADMIN = CLUSTER + "-admin-web"
API = CLUSTER + "-api"
WORKER = CLUSTER + "-worker"
SERVICES = (ADMIN, API, WORKER)
ADMIN_TARGET_GROUP = (
    "arn:aws:elasticloadbalancing:ap-south-1:918870682888:"
    "targetgroup/pmp-production-admin/25d953f6c0365619"
)
API_TARGET_GROUP = (
    "arn:aws:elasticloadbalancing:ap-south-1:918870682888:"
    "targetgroup/pmp-production-api/07cce0ebb89838ce"
)
TASK_RE = re.compile(
    r"arn:aws:ecs:ap-south-1:918870682888:task/fieldzilla-production/[0-9a-f]{32}"
)
DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")


class UnsafeCapacity(RuntimeError):
    """No capacity mutation is safe under the observed production state."""


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise UnsafeCapacity(reason)


def validate_manifest(manifest: dict[str, Any]) -> None:
    required = {
        "promotion_pr", "head_sha", "source_sha", "asg_arn", "old_ec2_instance_id",
        "admin_task_arn", "admin_task_definition", "admin_digest",
        "api_task_arn", "api_task_definition", "api_digest",
        "worker_task_arn", "worker_task_definition", "worker_digest",
    }
    require(isinstance(manifest, dict) and set(manifest) == required,
            "Capacity manifest fields differ")
    require(manifest["promotion_pr"] == PR and manifest["head_sha"] == HEAD
            and manifest["source_sha"] == SOURCE and manifest["asg_arn"] == ASG_ARN,
            "PR, reviewed source, or target ASG differs")
    require(re.fullmatch(r"i-[0-9a-f]{17}", str(manifest["old_ec2_instance_id"]))
            is not None, "Original EC2 host identity differs")
    for name in ("admin", "api", "worker"):
        require(TASK_RE.fullmatch(str(manifest[name + "_task_arn"])) is not None,
                f"{name} task ARN is invalid")
        require(re.fullmatch(
            rf"arn:aws:ecs:ap-south-1:918870682888:task-definition/"
            rf"fieldzilla-production-{name if name != 'admin' else 'admin-web'}:[1-9][0-9]*",
            str(manifest[name + "_task_definition"]),
        ) is not None, f"{name} task definition is invalid")
        require(DIGEST_RE.fullmatch(str(manifest[name + "_digest"])) is not None,
                f"{name} digest is invalid")
    require(manifest["api_digest"] == API_DIGEST
            and manifest["worker_digest"] == WORKER_DIGEST
            and manifest["admin_task_definition"].endswith("/fieldzilla-production-admin-web:38")
            and manifest["api_task_definition"].endswith("/fieldzilla-production-api:43")
            and manifest["worker_task_definition"].endswith("/fieldzilla-production-worker:6"),
            "API or Worker baseline differs from approved production state")


def collect(aws: Callable[[str, str, dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    """Read exactly the existing ASG, all services and their running tasks."""
    response = aws("autoscaling", "describe-auto-scaling-groups", {
        "AutoScalingGroupNames": [ASG],
    })
    groups = response.get("AutoScalingGroups", [])
    require(len(groups) == 1 and groups[0].get("AutoScalingGroupName") == ASG
            and groups[0].get("AutoScalingGroupARN") == ASG_ARN,
            "Exact production ASG is unavailable")
    services_response = aws("ecs", "describe-services", {
        "cluster": CLUSTER, "services": list(SERVICES),
    })
    rows = services_response.get("services", [])
    require(not services_response.get("failures") and len(rows) == 3
            and {row.get("serviceName") for row in rows} == set(SERVICES),
            "Exact production services are unavailable")
    services = {row["serviceName"]: row for row in rows}
    tasks = {}
    for name in SERVICES:
        listing = aws("ecs", "list-tasks", {
            "cluster": CLUSTER, "serviceName": name, "desiredStatus": "RUNNING",
        })
        arns = listing.get("taskArns", [])
        require(not listing.get("nextToken") and len(arns) == 1,
                f"{name} does not have exactly one running task")
        result = aws("ecs", "describe-tasks", {"cluster": CLUSTER, "tasks": arns})
        found = result.get("tasks", [])
        require(not result.get("failures") and len(found) == 1
                and found[0].get("taskArn") == arns[0]
                and found[0].get("group") == "service:" + name,
                f"{name} task readback differs")
        tasks[name] = found[0]
    instances = aws("ecs", "list-container-instances", {"cluster": CLUSTER})
    arns = instances.get("containerInstanceArns", [])
    require(not instances.get("nextToken"), "ECS host inventory is paginated")
    host_reply = aws("ecs", "describe-container-instances", {
        "cluster": CLUSTER, "containerInstances": arns,
    })
    hosts = host_reply.get("containerInstances", [])
    require(not host_reply.get("failures") and len(hosts) == len(arns)
            and {row.get("containerInstanceArn") for row in hosts} == set(arns),
            "ECS host readback differs")
    targets = {}
    for key, group in (("admin", ADMIN_TARGET_GROUP), ("api", API_TARGET_GROUP)):
        target_reply = aws("elbv2", "describe-target-health", {
            "TargetGroupArn": group,
        })
        targets[key] = target_reply.get("TargetHealthDescriptions", [])
    return {"asg": groups[0], "services": services, "tasks": tasks,
            "container_instances": arns, "hosts": hosts, "targets": targets}


def _assert_service_and_task(snapshot: dict[str, Any], manifest: dict[str, Any],
                             short: str) -> str:
    name = {"admin": ADMIN, "api": API, "worker": WORKER}[short]
    service = snapshot["services"][name]
    require(service.get("status") == "ACTIVE" and service.get("desiredCount") == 1
            and service.get("runningCount") == 1 and service.get("pendingCount") == 0
            and service.get("taskDefinition") == manifest[short + "_task_definition"],
            f"{short} service identity or count differs")
    deployments = service.get("deployments", [])
    require(len(deployments) == 1 and deployments[0].get("status") == "PRIMARY"
            and deployments[0].get("rolloutState") == "COMPLETED",
            f"{short} has a concurrent deployment")
    task = snapshot["tasks"][name]
    containers = task.get("containers", [])
    require(task.get("taskArn") == manifest[short + "_task_arn"]
            and task.get("taskDefinitionArn") == manifest[short + "_task_definition"]
            and task.get("lastStatus") == "RUNNING" and len(containers) == 1
            and containers[0].get("imageDigest") == manifest[short + "_digest"],
            f"{short} task identity or image differs")
    host = task.get("containerInstanceArn")
    require(isinstance(host, str) and host in snapshot["container_instances"],
            f"{short} task host differs")
    return host


def preflight(snapshot: dict[str, Any], manifest: dict[str, Any]) -> None:
    validate_manifest(manifest)
    group = snapshot["asg"]
    require((group.get("MinSize"), group.get("DesiredCapacity"), group.get("MaxSize"))
            == (1, 1, 2), "ASG capacity or bounds differ from approved 1/1/2")
    instances = group.get("Instances", [])
    require(len(instances) == 1
            and instances[0].get("InstanceId") == manifest["old_ec2_instance_id"]
            and instances[0].get("LifecycleState") == "InService"
            and instances[0].get("HealthStatus") == "Healthy",
            "Original ASG instance is not uniquely healthy")
    require(len(snapshot["container_instances"]) == 1,
            "Exactly one ECS host is required before scale-out")
    hosts = snapshot["hosts"]
    require(len(hosts) == 1 and hosts[0].get("status") == "ACTIVE"
            and hosts[0].get("ec2InstanceId") == manifest["old_ec2_instance_id"],
            "Original ECS host does not match approved EC2 instance")
    hosts = {_assert_service_and_task(snapshot, manifest, short)
             for short in ("admin", "api", "worker")}
    require(hosts == {snapshot["hosts"][0]["containerInstanceArn"]},
            "Admin, API and Worker are not on the original host")
    _assert_targets(snapshot, manifest)


def _assert_targets(snapshot: dict[str, Any], manifest: dict[str, Any]) -> None:
    for key, port in (("admin", 80), ("api", 8000)):
        rows = snapshot["targets"][key]
        require(len(rows) == 1
                and rows[0].get("Target", {}).get("Id") == manifest["old_ec2_instance_id"]
                and rows[0].get("Target", {}).get("Port") == port
                and rows[0].get("TargetHealth", {}).get("State") == "healthy",
                f"{key} ALB target is not uniquely healthy on original host")


def execute(manifest: dict[str, Any], *, authorize: Callable[[], None],
            aws: Callable[[str, str, dict[str, Any]], dict[str, Any]]) -> None:
    """Use fresh AWS reads on both sides of approval consumption before scale-out."""
    preflight(collect(aws), manifest)
    authorize()
    preflight(collect(aws), manifest)
    aws("autoscaling", "update-auto-scaling-group", {
        "AutoScalingGroupName": ASG, "MinSize": 2, "DesiredCapacity": 2,
    })


def verify_ready(snapshot: dict[str, Any], manifest: dict[str, Any]) -> str:
    """Accept a second healthy host while all three original tasks remain exact."""
    validate_manifest(manifest)
    group = snapshot["asg"]
    require((group.get("MinSize"), group.get("DesiredCapacity"), group.get("MaxSize"))
            == (2, 2, 2), "ASG did not reach approved 2/2/2")
    instances = group.get("Instances", [])
    require(len(instances) == 2 and all(
        row.get("LifecycleState") == "InService" and row.get("HealthStatus") == "Healthy"
        for row in instances), "Both ASG instances are not InService and healthy")
    ids = {row.get("InstanceId") for row in instances}
    require(manifest["old_ec2_instance_id"] in ids and len(ids) == 2,
            "Original host or new host identity differs")
    require(len(snapshot["container_instances"]) == 2
            and len(set(snapshot["container_instances"])) == 2,
            "Two distinct ECS hosts are not registered")
    host_rows = snapshot["hosts"]
    require(len(host_rows) == 2
            and all(row.get("status") == "ACTIVE" for row in host_rows)
            and {row.get("ec2InstanceId") for row in host_rows} == ids,
            "ECS hosts do not match the two healthy ASG instances")
    hosts = {_assert_service_and_task(snapshot, manifest, short)
             for short in ("admin", "api", "worker")}
    original_ecs = next(row["containerInstanceArn"] for row in host_rows
                        if row["ec2InstanceId"] == manifest["old_ec2_instance_id"])
    require(hosts == {original_ecs},
            "Original Admin, API or Worker moved during scale-out")
    _assert_targets(snapshot, manifest)
    new_ec2 = next(iter(ids - {manifest["old_ec2_instance_id"]}))
    return str(new_ec2)
