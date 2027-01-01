"""Fail-closed state checks for the PR 1005 Admin-only ECS overlap lane.

No command-line mutation entry point is exposed. A protected workflow must
consume a one-use owner approval before calling ``begin``. The second host
must be retained until a separately approved capacity decision.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Callable
from typing import Any

import admin_release_entry as csv_entry


CLUSTER = "fieldzilla-production"
ADMIN = CLUSTER + "-admin-web"
API = CLUSTER + "-api"
WORKER = CLUSTER + "-worker"
MERGE = "7a789447796d3c1e026d7535a0f7742f2f8e4f55"
HEAD = "235d86ffcadd8a631fb78b99bb53972bea773d6e"
OWNER_V3_MERGE = "8b28ff26cba8e54ca61e156004621b46bb7c1156"
OWNER_V3_HEAD = "d74bd2d55e3e66923b7759a77dac476550aea52f"
OWNER_V3_ADMIN_DIGEST = "sha256:485946f3e74971614d5552e01adefa689d28366e28150700ae3e0b7e0f230b83"
OWNER_V3_PRIOR_ADMIN_DIGEST = "sha256:b608b8b00b8c77b652c7899f22ab5ee11a2647ea14b0267a3110f640e941dedc"
OWNER_V3_API_DIGEST = "sha256:b445b7b4e2edde56ba72044b8b66653878f45938e68bce770467abc4fe1151a8"
OWNER_V3_WORKER_DIGEST = "sha256:298f0d3f6ad254a53c1881b01722662c634c1091928da71518ddfe0ce1452153"
FILTER_HEAD = "df3da189ef486f315b301c135ad5bdd122db3e34"
FILTER_MERGE = "0eeb6ecac6294f82f32f6ff6494dc12586994fac"
FILTER_ADMIN_DIGEST = "sha256:c17d62e5785a82b445b5ca2f40306dad40b9e2fa9936c9e783b4f4fd18ec97b4"
FILTER_PRIOR_ADMIN_DIGEST = OWNER_V3_PRIOR_ADMIN_DIGEST
FILTER_API_DIGEST = "sha256:1aeea248555f78a651c74a87fefc842fb5f2264145510789f8bc831c0cf63a56"
FILTER_WORKER_DIGEST = OWNER_V3_WORKER_DIGEST
RESPONSIVE_HEAD = "10c4563dfd72b8e0448409f19ddd28935d1db95d"
RESPONSIVE_MERGE = "6201770cb73295c19c06e1ec7b590eb73f6a0acc"
RESPONSIVE_ADMIN_DIGEST = "sha256:ffc2e61a5f7fec740fdd4d6c14455b023d83645e37292e88dbba186f56b8a38f"
RESPONSIVE_PRIOR_ADMIN_DIGEST = FILTER_ADMIN_DIGEST
RESPONSIVE_API_DIGEST = FILTER_API_DIGEST
RESPONSIVE_WORKER_DIGEST = FILTER_WORKER_DIGEST
PERFORMANCE_HEAD = "e930f84ef0078053e25fd00f510446259b3ab05d"
PERFORMANCE_MERGE = "02752949250793224bb60d4d56342be91e5b1fee"
PERFORMANCE_ADMIN_DIGEST = "sha256:376af7f34aa027a419ed20dd21efea9225fdcb031bfe009ab73527bf5c0dd89d"
PERFORMANCE_PRIOR_ADMIN_DIGEST = FILTER_ADMIN_DIGEST
PERFORMANCE_API_DIGEST = "sha256:ea80403f45fa88190e6010f903c763ccea550ee99c30a2cb100fbb3fc85f7d55"
PERFORMANCE_WORKER_DIGEST = FILTER_WORKER_DIGEST
ADMIN_REPOSITORY = (
    "918870682888.dkr.ecr.ap-south-1.amazonaws.com/"
    "synergie/fieldzilla/production/admin-web"
)
ADMIN_TARGET_GROUP = (
    "arn:aws:elasticloadbalancing:ap-south-1:918870682888:"
    "targetgroup/pmp-production-admin/25d953f6c0365619"
)
API_TARGET_GROUP = (
    "arn:aws:elasticloadbalancing:ap-south-1:918870682888:"
    "targetgroup/pmp-production-api/07cce0ebb89838ce"
)


class UnsafeRollout(RuntimeError):
    """A mutable production precondition differs from the approved manifest."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise UnsafeRollout(message)


def validate_manifest(manifest: dict[str, Any]) -> None:
    required = {
        "promotion_pr", "head_sha", "source_sha", "admin_digest",
        "prior_admin_digest", "prior_admin_task_definition",
        "api_task_definition", "api_task_arn", "api_digest",
        "worker_task_definition", "worker_task_arn", "worker_digest",
        "admin_task_arn", "old_host", "new_host", "api_host",
    }
    _require(set(manifest) == required, "Admin-only manifest fields differ")
    release = {
        1005: (HEAD, MERGE),
        1023: (OWNER_V3_HEAD, OWNER_V3_MERGE),
        1026: (FILTER_HEAD, FILTER_MERGE),
        1039: (RESPONSIVE_HEAD, RESPONSIVE_MERGE),
        1051: (PERFORMANCE_HEAD, PERFORMANCE_MERGE),
        csv_entry.CSV_PR: (csv_entry.ENTRY["head_sha"], csv_entry.ENTRY["merge_sha"]),
    }.get(manifest["promotion_pr"])
    _require(release is not None, "Promotion PR differs")
    if manifest["promotion_pr"] == csv_entry.CSV_PR:
        try:
            csv_entry.validate_manifest(manifest)
        except csv_entry.EntryError as error:
            raise UnsafeRollout(str(error)) from error
    _require((manifest["head_sha"], manifest["source_sha"]) == release,
             "Reviewed head or identical-tree merge differs")
    for key in ("admin_digest", "prior_admin_digest", "api_digest", "worker_digest"):
        _require(isinstance(manifest[key], str) and
                 re.fullmatch(r"sha256:[0-9a-f]{64}", manifest[key]) is not None,
                 f"{key} is not an immutable digest")
    _require(manifest["admin_digest"] != manifest["prior_admin_digest"],
             "Admin replacement digest must differ")
    if manifest["promotion_pr"] == 1023:
        _require(
            manifest["admin_digest"] == OWNER_V3_ADMIN_DIGEST
            and manifest["prior_admin_digest"] == OWNER_V3_PRIOR_ADMIN_DIGEST
            and manifest["api_digest"] == OWNER_V3_API_DIGEST
            and manifest["worker_digest"] == OWNER_V3_WORKER_DIGEST,
            "Owner v3 candidate, rollback, API, or Worker digest differs",
        )
        _require(
            manifest["prior_admin_task_definition"].endswith("/fieldzilla-production-admin-web:38")
            and manifest["worker_task_definition"].endswith("/fieldzilla-production-worker:6")
            and manifest["api_host"] == manifest["old_host"],
            "Owner v3 requires Admin :38, Worker :6 and API on the original Admin host",
        )
    if manifest["promotion_pr"] == 1026:
        _require(
            manifest["admin_digest"] == FILTER_ADMIN_DIGEST
            and manifest["prior_admin_digest"] == FILTER_PRIOR_ADMIN_DIGEST
            and manifest["api_digest"] == FILTER_API_DIGEST
            and manifest["worker_digest"] == FILTER_WORKER_DIGEST,
            "Filter candidate, rollback, API, or Worker digest differs",
        )
        _require(
            manifest["prior_admin_task_definition"].endswith("/fieldzilla-production-admin-web:38")
            and manifest["api_task_definition"].endswith("/fieldzilla-production-api:46")
            and manifest["worker_task_definition"].endswith("/fieldzilla-production-worker:6")
            and manifest["api_host"] == manifest["new_host"],
            "Filter release requires Admin :38, API :46 on the second host, and Worker :6",
        )
    if manifest["promotion_pr"] == 1039:
        _require(
            manifest["admin_digest"] == RESPONSIVE_ADMIN_DIGEST
            and manifest["prior_admin_digest"] == RESPONSIVE_PRIOR_ADMIN_DIGEST
            and manifest["api_digest"] == RESPONSIVE_API_DIGEST
            and manifest["worker_digest"] == RESPONSIVE_WORKER_DIGEST,
            "Responsive candidate, rollback, API, or Worker digest differs",
        )
        _require(
            manifest["prior_admin_task_definition"].endswith("/fieldzilla-production-admin-web:39")
            and manifest["api_task_definition"].endswith("/fieldzilla-production-api:46")
            and manifest["worker_task_definition"].endswith("/fieldzilla-production-worker:6")
            and manifest["api_host"] == manifest["old_host"],
            "Responsive release requires Admin :39 with API :46, and Worker :6 on the other host",
        )
    if manifest["promotion_pr"] == 1051:
        _require(
            manifest["admin_digest"] == PERFORMANCE_ADMIN_DIGEST
            and manifest["prior_admin_digest"] == PERFORMANCE_PRIOR_ADMIN_DIGEST
            and manifest["api_digest"] == PERFORMANCE_API_DIGEST
            and manifest["worker_digest"] == PERFORMANCE_WORKER_DIGEST,
            "Performance candidate, rollback, API, or Worker digest differs",
        )
        _require(
            manifest["prior_admin_task_definition"].endswith("/fieldzilla-production-admin-web:39")
            and manifest["api_task_definition"].endswith("/fieldzilla-production-api:47")
            and manifest["worker_task_definition"].endswith("/fieldzilla-production-worker:6")
            and manifest["api_host"] == manifest["new_host"],
            "Performance release requires Admin :39, API :47 on the second host, and Worker :6",
        )
    for key, family in (  # shape checks apply to every release, including CSV
        ("prior_admin_task_definition", ADMIN),
        ("api_task_definition", API),
        ("worker_task_definition", WORKER),
    ):
        _require(isinstance(manifest[key], str) and re.fullmatch(
            rf"arn:aws:ecs:ap-south-1:918870682888:task-definition/{family}:[1-9][0-9]*",
            manifest[key],
        ) is not None, f"{key} identity differs")
    for key in ("admin_task_arn", "api_task_arn", "worker_task_arn"):
        _require(isinstance(manifest[key], str) and re.fullmatch(
            rf"arn:aws:ecs:ap-south-1:918870682888:task/{CLUSTER}/[0-9a-f]{{32}}",
            manifest[key],
        ) is not None, f"{key} identity differs")
    for key in ("old_host", "new_host", "api_host"):
        _require(isinstance(manifest[key], str) and re.fullmatch(
            rf"arn:aws:ecs:ap-south-1:918870682888:container-instance/{CLUSTER}/[0-9a-f]{{32}}",
            manifest[key],
        ) is not None, f"{key} identity differs")
    _require(manifest["old_host"] != manifest["new_host"], "Overlap needs two hosts")
    _require(manifest["api_host"] in {manifest["old_host"], manifest["new_host"]},
             "API must remain on an approved host")


def _service(snapshot: dict[str, Any], name: str) -> dict[str, Any]:
    services = snapshot.get("services", {})
    _require(isinstance(services, dict) and name in services,
             "Exact production service snapshot is unavailable")
    service = services[name]
    _require(service.get("serviceName") == name and service.get("status") == "ACTIVE"
             and service.get("desiredCount") == 1 and service.get("runningCount") == 1
             and service.get("pendingCount") == 0,
             f"{name} service is not stable at one task")
    deployments = service.get("deployments", [])
    _require(len(deployments) == 1 and deployments[0].get("status") == "PRIMARY"
             and deployments[0].get("rolloutState") == "COMPLETED",
             f"{name} has a concurrent deployment")
    return service


def _task(snapshot: dict[str, Any], name: str, expected_arn: str,
          expected_definition: str, expected_digest: str, expected_host: str) -> None:
    tasks = snapshot.get("tasks", {})
    _require(isinstance(tasks, dict) and name in tasks, f"{name} task is unavailable")
    row = tasks[name]
    containers = row.get("containers", [])
    _require(row.get("taskArn") == expected_arn
             and row.get("taskDefinitionArn") == expected_definition
             and row.get("containerInstanceArn") == expected_host
             and row.get("lastStatus") == "RUNNING"
             and len(containers) == 1
             and containers[0].get("imageDigest") == expected_digest,
             f"{name} task identity, location, or image differs")


def collect_snapshot(aws: Callable[[str, str, dict[str, Any]], dict[str, Any]],
                     candidate_tag: str = MERGE) -> dict[str, Any]:
    """Read current AWS state; never accept caller-supplied task or health facts."""
    _require(candidate_tag in {MERGE, OWNER_V3_MERGE, FILTER_MERGE, RESPONSIVE_MERGE, PERFORMANCE_MERGE}
             or (csv_entry.ENTRY["merge_sha"] is not None and candidate_tag == csv_entry.ENTRY["merge_sha"]),
             "Candidate tag differs from reviewed merge")
    service_names = (ADMIN, API, WORKER)
    reply = aws("ecs", "describe-services", {
        "cluster": CLUSTER, "services": list(service_names),
    })
    services = reply.get("services", [])
    _require(not reply.get("failures") and len(services) == 3
             and {row.get("serviceName") for row in services} == set(service_names),
             "Exact production services are unavailable")
    by_name = {row["serviceName"]: row for row in services}
    tasks = {}
    for name in service_names:
        listing = aws("ecs", "list-tasks", {
            "cluster": CLUSTER, "serviceName": name, "desiredStatus": "RUNNING",
        })
        arns = listing.get("taskArns", [])
        _require(not listing.get("nextToken") and len(arns) == 1,
                 f"{name} does not have exactly one running task")
        result = aws("ecs", "describe-tasks", {
            "cluster": CLUSTER, "tasks": arns,
        })
        rows = result.get("tasks", [])
        _require(not result.get("failures") and len(rows) == 1
                 and rows[0].get("taskArn") == arns[0]
                 and rows[0].get("group") == "service:" + name,
                 f"{name} task readback differs")
        tasks[name] = rows[0]
    instances = aws("ecs", "list-container-instances", {"cluster": CLUSTER})
    arns = instances.get("containerInstanceArns", [])
    _require(not instances.get("nextToken") and len(arns) == 2
             and len(set(arns)) == 2, "Exactly two registered ECS hosts required")
    instances_reply = aws("ecs", "describe-container-instances", {
        "cluster": CLUSTER, "containerInstances": arns,
    })
    rows = instances_reply.get("containerInstances", [])
    _require(not instances_reply.get("failures") and len(rows) == 2
             and {row.get("containerInstanceArn") for row in rows} == set(arns)
             and all(row.get("status") == "ACTIVE" for row in rows),
             "ECS host readback differs")
    ec2_by_host = {row["containerInstanceArn"]: row.get("ec2InstanceId")
                   for row in rows}
    _require(all(isinstance(value, str) and value.startswith("i-")
                 for value in ec2_by_host.values())
             and len(set(ec2_by_host.values())) == 2,
             "ECS hosts do not map to two distinct EC2 instances")
    asg = aws("autoscaling", "describe-auto-scaling-groups", {
        "AutoScalingGroupNames": ["fieldzilla-production-ecs"],
    }).get("AutoScalingGroups", [])
    _require(len(asg) == 1 and asg[0].get("AutoScalingGroupName") == "fieldzilla-production-ecs",
             "Exact production ASG is unavailable")

    def target(group: str) -> tuple[str, str, set[str]]:
        result = aws("elbv2", "describe-target-health", {
            "TargetGroupArn": group,
        })
        rows = result.get("TargetHealthDescriptions", [])
        healthy = [row for row in rows if row.get("TargetHealth", {}).get("State") == "healthy"]
        draining = [row for row in rows if row.get("TargetHealth", {}).get("State") == "draining"]
        _require(len(healthy) == 1 and len(healthy) + len(draining) == len(rows)
                 and len(draining) <= (1 if group == ADMIN_TARGET_GROUP else 0),
                 "ALB target is not uniquely healthy")
        hosts = []
        for row in rows:
            target = row.get("Target", {})
            _require(target.get("Port") == (80 if group == ADMIN_TARGET_GROUP else 8000),
                     "ALB target port differs")
            host = next((arn for arn, ec2 in ec2_by_host.items()
                         if ec2 == target.get("Id")), None)
            _require(host is not None, "ALB target does not map to approved ECS host")
            hosts.append(host)
        return "healthy", hosts[rows.index(healthy[0])], {
            hosts[rows.index(row)] for row in draining
        }

    admin_health, admin_host, admin_draining = target(ADMIN_TARGET_GROUP)
    api_health, api_host, _ = target(API_TARGET_GROUP)
    images = aws("ecr", "describe-images", {
        "repositoryName": "synergie/fieldzilla/production/admin-web",
        "imageIds": [{"imageTag": candidate_tag}],
    }).get("imageDetails", [])
    _require(len(images) == 1 and candidate_tag in images[0].get("imageTags", []),
             "Exact reviewed merge image is unavailable")
    return {
        "container_instances": set(arns), "services": by_name,
        "asg": asg[0],
        "tasks": tasks, "admin_target_health": admin_health,
        "admin_target_host": admin_host, "api_target_health": api_health,
        "api_target_host": api_host,
        "admin_draining_hosts": admin_draining,
        "candidate_tag": candidate_tag, "candidate_digest": images[0].get("imageDigest"),
    }


def worker_host(manifest: dict[str, Any]) -> str:
    """Preserve the reviewed Worker host for each Admin overlap release."""
    return (manifest["new_host"] if manifest["promotion_pr"] in {1039, 1051, csv_entry.CSV_PR}
            else manifest["old_host"])


def preflight(snapshot: dict[str, Any], manifest: dict[str, Any]) -> None:
    """Reject drift before registration or any ECS service update."""
    validate_manifest(manifest)
    asg = snapshot.get("asg", {})
    _require(all(asg.get(key) == 2 for key in ("MinSize", "DesiredCapacity", "MaxSize")),
             "Two-host rollback capacity is not pinned")
    _require(snapshot.get("container_instances") ==
             {manifest["old_host"], manifest["new_host"]},
             "Exactly two approved active ECS hosts are required")
    admin = _service(snapshot, ADMIN)
    api = _service(snapshot, API)
    worker = _service(snapshot, WORKER)
    if manifest["promotion_pr"] in {1023, 1026, 1039, 1051, csv_entry.CSV_PR}:
        config = admin.get("deploymentConfiguration", {})
        expected = ((100, 200, True) if manifest["promotion_pr"] in {1039, 1051, csv_entry.CSV_PR}
                    else (0, 100, False))
        _require((config.get("minimumHealthyPercent"),
                  config.get("maximumPercent"),
                  config.get("deploymentCircuitBreaker", {}).get("rollback")) == expected,
                 "Original Admin deployment settings differ from verified baseline")
    for service, key in ((admin, "prior_admin_task_definition"),
                         (api, "api_task_definition"),
                         (worker, "worker_task_definition")):
        _require(service.get("taskDefinition") == manifest[key],
                 "Existing task definition differs")
    _task(snapshot, ADMIN, manifest["admin_task_arn"],
          manifest["prior_admin_task_definition"], manifest["prior_admin_digest"],
          manifest["old_host"])
    for name in (API, WORKER):
        prefix = "api" if name == API else "worker"
        _task(snapshot, name, manifest[prefix + "_task_arn"],
              manifest[prefix + "_task_definition"], manifest[prefix + "_digest"],
              manifest["api_host"] if name == API else worker_host(manifest))
    _require(snapshot.get("admin_target_health") == "healthy"
             and snapshot.get("admin_target_host") == manifest["old_host"]
             and not snapshot.get("admin_draining_hosts")
             and snapshot.get("api_target_health") == "healthy"
             and snapshot.get("api_target_host") == manifest["api_host"],
             "Existing Admin and API ALB targets must be healthy")
    _require(snapshot.get("candidate_digest") == manifest["admin_digest"]
             and snapshot.get("candidate_tag") == manifest["source_sha"],
             "Published Admin candidate provenance differs")
    _require(admin.get("loadBalancers") == [{
        "targetGroupArn": ADMIN_TARGET_GROUP,
        "containerName": "admin-web", "containerPort": 80,
    }], "Admin target group binding differs")


def admin_task_request(prior_definition: dict[str, Any],
                       manifest: dict[str, Any]) -> dict[str, Any]:
    """Copy the exact live Admin definition; change only the image and source tag."""
    validate_manifest(manifest)
    _require(prior_definition.get("taskDefinitionArn") ==
             manifest["prior_admin_task_definition"], "Prior Admin definition differs")
    containers = prior_definition.get("containerDefinitions", [])
    _require(len(containers) == 1 and containers[0].get("name") == "admin-web"
             and containers[0].get("image") ==
             f"{csv_entry.PRIOR_ADMIN_REPOSITORY if manifest['promotion_pr'] == csv_entry.CSV_PR else ADMIN_REPOSITORY}"
             f"@{manifest['prior_admin_digest']}"
             and prior_definition.get("networkMode") == "bridge"
             and containers[0].get("portMappings") == [{
                 "containerPort": 80, "hostPort": 80, "protocol": "tcp",
             }], "Prior Admin runtime shape differs")
    fields = ("family", "taskRoleArn", "executionRoleArn", "networkMode",
              "containerDefinitions", "volumes", "placementConstraints",
              "requiresCompatibilities", "cpu", "memory", "runtimePlatform")
    request = {key: copy.deepcopy(prior_definition[key]) for key in fields
               if key in prior_definition and prior_definition[key] is not None}
    request["containerDefinitions"][0]["image"] = (
        f"{ADMIN_REPOSITORY}@{manifest['admin_digest']}"
    )
    request["tags"] = [
        {"key": "environment", "value": "production"},
        {"key": "source-sha", "value": manifest["source_sha"]},
        {"key": "promotion-pr", "value": str(manifest["promotion_pr"])},
    ]
    return request


def admin_update_request(new_definition: str) -> dict[str, Any]:
    _require(re.fullmatch(
        rf"arn:aws:ecs:ap-south-1:918870682888:task-definition/{ADMIN}:[1-9][0-9]*",
        new_definition,
    ) is not None, "New task must be an Admin definition")
    return {
        "cluster": CLUSTER,
        "service": ADMIN,
        "taskDefinition": new_definition,
        "deploymentConfiguration": {
            "minimumHealthyPercent": 100,
            "maximumPercent": 200,
            "deploymentCircuitBreaker": {"enable": True, "rollback": True},
        },
    }


def begin(snapshot: dict[str, Any], manifest: dict[str, Any],
          prior_definition: dict[str, Any], *, authorize: Callable[[], None],
          read_snapshot: Callable[[], dict[str, Any]],
          aws: Callable[[str, str, dict[str, Any]], dict[str, Any]]) -> str:
    """One-use approval callback must precede the only two allowed mutations."""
    preflight(snapshot, manifest)
    request = admin_task_request(prior_definition, manifest)
    authorize()
    # Approval can take time. Re-read mutable production state immediately before
    # either ECS mutation; the original snapshot is only pre-approval evidence.
    preflight(read_snapshot(), manifest)
    result = aws("ecs", "register-task-definition", request)
    arn = result.get("taskDefinition", {}).get("taskDefinitionArn", "")
    _require(arn != manifest["prior_admin_task_definition"],
             "New Admin task definition was not registered")
    update = admin_update_request(arn)
    aws("ecs", "update-service", update)
    return arn


def verify_unchanged(snapshot: dict[str, Any], manifest: dict[str, Any]) -> None:
    """Post-update API/Worker protection; also use before any rollback."""
    validate_manifest(manifest)
    asg = snapshot.get("asg", {})
    _require(all(asg.get(key) == 2 for key in ("MinSize", "DesiredCapacity", "MaxSize")),
             "Two-host rollback capacity changed")
    for name in (API, WORKER):
        prefix = "api" if name == API else "worker"
        row = _service(snapshot, name)
        _require(row.get("taskDefinition") == manifest[prefix + "_task_definition"],
                 f"{name} service definition changed")
        _task(snapshot, name, manifest[prefix + "_task_arn"],
              manifest[prefix + "_task_definition"], manifest[prefix + "_digest"],
              manifest["api_host"] if name == API else worker_host(manifest))
    _require(snapshot.get("api_target_health") == "healthy"
             and snapshot.get("api_target_host") == manifest["api_host"],
             "API target health changed")


def verify_deployed(snapshot: dict[str, Any], manifest: dict[str, Any],
                    new_definition: str, new_task_arn: str) -> None:
    """Accept only a healthy Admin task on the new host with protected writers intact."""
    verify_unchanged(snapshot, manifest)
    admin_update_request(new_definition)
    admin = _service(snapshot, ADMIN)
    _require(admin.get("taskDefinition") == new_definition,
             "Admin service did not reach the reviewed definition")
    _task(snapshot, ADMIN, new_task_arn, new_definition,
          manifest["admin_digest"], manifest["new_host"])
    _require(snapshot.get("admin_target_health") == "healthy"
             and snapshot.get("admin_target_host") == manifest["new_host"]
             and snapshot.get("admin_draining_hosts", set()) <= {manifest["old_host"]},
             "New Admin ALB target is not healthy on the second host")


def rollback_request(manifest: dict[str, Any]) -> dict[str, Any]:
    validate_manifest(manifest)
    return admin_update_request(manifest["prior_admin_task_definition"])


def begin_rollback(snapshot: dict[str, Any], manifest: dict[str, Any], *,
                   authorize: Callable[[], None],
                   read_snapshot: Callable[[], dict[str, Any]],
                   aws: Callable[[str, str, dict[str, Any]], dict[str, Any]]) -> None:
    """Separate recover approval restores only the prior Admin definition."""
    admin = _service(snapshot, ADMIN)
    current_definition = admin.get("taskDefinition", "")
    current_task_arn = snapshot.get("tasks", {}).get(ADMIN, {}).get("taskArn", "")
    verify_deployed(snapshot, manifest, current_definition, current_task_arn)
    authorize()
    fresh = read_snapshot()
    verify_deployed(fresh, manifest, current_definition, current_task_arn)
    aws("ecs", "update-service", rollback_request(manifest))


def verify_rolled_back(snapshot: dict[str, Any], manifest: dict[str, Any]) -> None:
    verify_unchanged(snapshot, manifest)
    admin = _service(snapshot, ADMIN)
    _require(admin.get("taskDefinition") == manifest["prior_admin_task_definition"],
             "Admin service has not restored prior definition")
    _task(snapshot, ADMIN, snapshot.get("tasks", {}).get(ADMIN, {}).get("taskArn", ""),
          manifest["prior_admin_task_definition"], manifest["prior_admin_digest"],
          manifest["old_host"])
    _require(snapshot.get("admin_target_health") == "healthy"
             and snapshot.get("admin_target_host") == manifest["old_host"],
             "Restored Admin target is not healthy on original host")
