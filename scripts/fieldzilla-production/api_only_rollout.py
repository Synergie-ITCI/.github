"""Fail-closed state checks for exact reviewed API-only ECS overlap releases.

No command-line mutation entry point is exposed. A protected workflow must
consume a one-use owner approval before calling ``begin``. The second host
must be retained until a separately approved capacity decision.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Callable
from typing import Any


CLUSTER = "fieldzilla-production"
API = CLUSTER + "-api"
ADMIN = CLUSTER + "-admin-web"
WORKER = CLUSTER + "-worker"
MERGE = "3733b0568812462683b8131903a9495b7b8e6eb8"
HEAD = "3a4d4c18947bd5a866719bfd39cfbf1c7c73447d"
CANDIDATE_DIGEST = "sha256:763fac2322dbc47924c69d3bd1fe7f63c629d5b84f4445fd78671c431b4d0f82"
PRIOR_DIGEST = "sha256:d2c07da32d2376523a5bc099836f5fdc13876973060f2532a20debae148f771f"
OWNER_V3_HEAD = "d74bd2d55e3e66923b7759a77dac476550aea52f"
OWNER_V3_MERGE = "8b28ff26cba8e54ca61e156004621b46bb7c1156"
OWNER_V3_CANDIDATE_DIGEST = "sha256:b445b7b4e2edde56ba72044b8b66653878f45938e68bce770467abc4fe1151a8"
OWNER_V3_PRIOR_DIGEST = CANDIDATE_DIGEST
OWNER_V3_ADMIN_DIGEST = "sha256:b608b8b00b8c77b652c7899f22ab5ee11a2647ea14b0267a3110f640e941dedc"
OWNER_V3_WORKER_DIGEST = "sha256:298f0d3f6ad254a53c1881b01722662c634c1091928da71518ddfe0ce1452153"
FILTER_HEAD = "df3da189ef486f315b301c135ad5bdd122db3e34"
FILTER_MERGE = "0eeb6ecac6294f82f32f6ff6494dc12586994fac"
FILTER_API_DIGEST = "sha256:1aeea248555f78a651c74a87fefc842fb5f2264145510789f8bc831c0cf63a56"
FILTER_PRIOR_API_DIGEST = OWNER_V3_CANDIDATE_DIGEST
FILTER_ADMIN_DIGEST = OWNER_V3_ADMIN_DIGEST
FILTER_WORKER_DIGEST = OWNER_V3_WORKER_DIGEST
PERFORMANCE_HEAD = "e930f84ef0078053e25fd00f510446259b3ab05d"
PERFORMANCE_MERGE = "02752949250793224bb60d4d56342be91e5b1fee"
PERFORMANCE_API_DIGEST = "sha256:ea80403f45fa88190e6010f903c763ccea550ee99c30a2cb100fbb3fc85f7d55"
PERFORMANCE_PRIOR_API_DIGEST = FILTER_API_DIGEST
PERFORMANCE_ADMIN_DIGEST = "sha256:c17d62e5785a82b445b5ca2f40306dad40b9e2fa9936c9e783b4f4fd18ec97b4"
PERFORMANCE_WORKER_DIGEST = FILTER_WORKER_DIGEST
DASHBOARD_HEAD = "28a2f7ee53fb5cb9cd61581509ecbcb1a009331f"
DASHBOARD_MERGE = "7e9312cf32d395d48be4b1def39535d3b2e9a1a3"
DASHBOARD_API_DIGEST = "sha256:9ec882cf6366dee1e4800b6baec9a1285725b5c58b114d5c53c28a25d33db310"
DASHBOARD_PRIOR_API_DIGEST = PERFORMANCE_API_DIGEST
DASHBOARD_ADMIN_DIGEST = "sha256:376af7f34aa027a419ed20dd21efea9225fdcb031bfe009ab73527bf5c0dd89d"
DASHBOARD_WORKER_DIGEST = PERFORMANCE_WORKER_DIGEST
API_REPOSITORY = (
    "918870682888.dkr.ecr.ap-south-1.amazonaws.com/"
    "synergie/fieldzilla/production/api"
)
API_TARGET_GROUP = (
    "arn:aws:elasticloadbalancing:ap-south-1:918870682888:"
    "targetgroup/pmp-production-api/07cce0ebb89838ce"
)
# v5 (review F5/image-repository check): the RUNNING API/Worker image (digest 0710d903..., source 4da40011) exists ONLY in synergie/fieldzilla/staging/api
# (readback 31 Dec: ImageNotFound in production/api). The unmodified route requires every running digest in production/api and would refuse on live state.
# For the CSV release only, the prior/worker digests are read from the staging repository; the CANDIDATE stays in production/api (published by C5).
CSV_PRIOR_API_REPOSITORY_NAME = "synergie/fieldzilla/staging/api"
PRODUCTION_API_REPOSITORY_NAME = "synergie/fieldzilla/production/api"


def prior_repository_name(manifest: dict[str, Any]) -> str:
    from admin_release_entry import CSV_PR
    return CSV_PRIOR_API_REPOSITORY_NAME if manifest.get("promotion_pr") == CSV_PR else PRODUCTION_API_REPOSITORY_NAME


def prior_image_repository(manifest: dict[str, Any]) -> str:
    return "918870682888.dkr.ecr.ap-south-1.amazonaws.com/" + prior_repository_name(manifest)
ASG = "fieldzilla-production-ecs"
ADMIN_TARGET_GROUP = (
    "arn:aws:elasticloadbalancing:ap-south-1:918870682888:"
    "targetgroup/pmp-production-admin/25d953f6c0365619"
)


class UnsafeRollout(RuntimeError):
    """A mutable production precondition differs from the approved manifest."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise UnsafeRollout(message)


_SHA = re.compile(r"[0-9a-f]{40}")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
# Extra manifest facts a generic release must state; each is re-read from live AWS
# and GitHub by preflight()/verify_source() and bound by the one-use owner receipt.
GENERIC_FIELDS = {"admin_host", "worker_host", "prior_source_sha", "worker_source_sha"}


def is_generic(manifest: dict[str, Any]) -> bool:
    """A release with no reviewed-in-code entry: everything comes from evidence."""
    return manifest.get("promotion_pr") not in _legacy_releases()


def _legacy_releases() -> dict[int, tuple[str, str, str, str]]:
    return {
        1007: (HEAD, MERGE, CANDIDATE_DIGEST, PRIOR_DIGEST),
        1023: (OWNER_V3_HEAD, OWNER_V3_MERGE, OWNER_V3_CANDIDATE_DIGEST, OWNER_V3_PRIOR_DIGEST),
        1026: (FILTER_HEAD, FILTER_MERGE, FILTER_API_DIGEST, FILTER_PRIOR_API_DIGEST),
        1051: (PERFORMANCE_HEAD, PERFORMANCE_MERGE, PERFORMANCE_API_DIGEST, PERFORMANCE_PRIOR_API_DIGEST),
        1059: (DASHBOARD_HEAD, DASHBOARD_MERGE, DASHBOARD_API_DIGEST, DASHBOARD_PRIOR_API_DIGEST),
    }


def _validate_generic(manifest: dict[str, Any]) -> None:
    """Shape and relationships only. Every fact is proven elsewhere from evidence:
    GitHub (verify_source), live ECS/ALB/ECR (preflight) and the one-use owner
    receipt bound to these exact manifest bytes."""
    pr = manifest["promotion_pr"]
    _require(isinstance(pr, int) and not isinstance(pr, bool) and pr > 0,
             "Promotion PR is malformed")
    for key in ("head_sha", "source_sha", "prior_source_sha", "worker_source_sha"):
        _require(isinstance(manifest[key], str) and _SHA.fullmatch(manifest[key]) is not None,
                 f"{key} is not a full commit SHA")
    # The production image tag published for a reviewed head is that head.
    _require(manifest["source_sha"] == manifest["head_sha"],
             "Image tag must be the reviewed head")
    _require(manifest["worker_source_sha"] != manifest["head_sha"]
             and manifest["prior_source_sha"] != manifest["head_sha"],
             "Replacement must differ from the running source")
    for key in ("api_digest", "prior_api_digest", "admin_digest", "worker_digest"):
        _require(isinstance(manifest[key], str) and _DIGEST.fullmatch(manifest[key]) is not None,
                 f"{key} is not an immutable digest")
    _require(manifest["api_digest"] != manifest["prior_api_digest"],
             "API replacement digest must differ")
    for key, family in (
        ("prior_api_task_definition", API),
        ("admin_task_definition", ADMIN),
        ("worker_task_definition", WORKER),
    ):
        _require(isinstance(manifest[key], str) and re.fullmatch(
            rf"arn:aws:ecs:ap-south-1:918870682888:task-definition/{family}:[1-9][0-9]*",
            manifest[key],
        ) is not None, f"{key} identity differs")
    for key in ("api_task_arn", "admin_task_arn", "worker_task_arn"):
        _require(isinstance(manifest[key], str) and re.fullmatch(
            rf"arn:aws:ecs:ap-south-1:918870682888:task/{CLUSTER}/[0-9a-f]{{32}}",
            manifest[key],
        ) is not None, f"{key} identity differs")
    for key in ("old_host", "new_host", "admin_host", "worker_host"):
        _require(isinstance(manifest[key], str) and re.fullmatch(
            rf"arn:aws:ecs:ap-south-1:918870682888:container-instance/{CLUSTER}/[0-9a-f]{{32}}",
            manifest[key],
        ) is not None, f"{key} identity differs")
    _require(manifest["old_host"] != manifest["new_host"], "Overlap needs two hosts")
    hosts = {manifest["old_host"], manifest["new_host"]}
    _require(manifest["admin_host"] in hosts and manifest["worker_host"] in hosts,
             "Admin and Worker must run on the two approved hosts")


def validate_manifest(manifest: dict[str, Any]) -> None:
    required = {
        "promotion_pr", "head_sha", "source_sha", "api_digest",
        "prior_api_digest", "prior_api_task_definition",
        "admin_task_definition", "admin_task_arn", "admin_digest",
        "worker_task_definition", "worker_task_arn", "worker_digest",
        "api_task_arn", "old_host", "new_host",
    }
    generic = is_generic(manifest)
    allowed = (required | GENERIC_FIELDS) if generic else required
    if generic and "compatible_expansion" in manifest:
        # One reviewed compatible schema expansion. Shape only here; every claim is bound to runner-derived facts in compatible_expansion.verify.
        allowed = allowed | {"compatible_expansion"}
        from compatible_expansion import NotCompatible, validate_evidence_shape
        try:
            validate_evidence_shape(manifest["compatible_expansion"])
        except NotCompatible as error:
            _require(False, f"compatible_expansion is malformed: {error}")
    if generic and "acceptance" in manifest:
        allowed = allowed | {"acceptance"}
        from api_only_acceptance import validate_acceptance
        validate_acceptance(manifest["acceptance"])
    _require(set(manifest) == allowed, "API-only manifest fields differ")
    release = manifest.get("promotion_pr")
    releases = _legacy_releases()
    if generic:
        _validate_generic(manifest)
        return
    _require(release in releases, "Promotion PR differs")
    head, merge, candidate, prior = releases[release]
    _require(manifest["head_sha"] == head and manifest["source_sha"] == merge,
             "Reviewed head or identical-tree merge differs")
    for key in ("api_digest", "prior_api_digest", "admin_digest", "worker_digest"):
        _require(isinstance(manifest[key], str) and
                 re.fullmatch(r"sha256:[0-9a-f]{64}", manifest[key]) is not None,
                 f"{key} is not an immutable digest")
    _require(manifest["api_digest"] != manifest["prior_api_digest"],
             "API replacement digest must differ")
    _require(manifest["api_digest"] == candidate
             and manifest["prior_api_digest"] == prior,
             "API replacement or rollback digest differs from approved values")
    _require(manifest["prior_api_task_definition"].endswith(
                 {1007: "/fieldzilla-production-api:43", 1023: "/fieldzilla-production-api:44", 1026: "/fieldzilla-production-api:45", 1051: "/fieldzilla-production-api:46", 1059: "/fieldzilla-production-api:47"}[release])
             and manifest["admin_task_definition"].endswith(
                 "/fieldzilla-production-admin-web:41" if release == 1059
                 else "/fieldzilla-production-admin-web:39" if release == 1051
                 else "/fieldzilla-production-admin-web:38")
             and manifest["worker_task_definition"].endswith("/fieldzilla-production-worker:6"),
             "Existing API or Worker task definition differs from approved baseline")
    if release == 1023:
        _require(manifest["admin_digest"] == OWNER_V3_ADMIN_DIGEST
                 and manifest["worker_digest"] == OWNER_V3_WORKER_DIGEST,
                 "Admin or Worker baseline digest differs")
    if release == 1026:
        _require(manifest["admin_digest"] == FILTER_ADMIN_DIGEST
                 and manifest["worker_digest"] == FILTER_WORKER_DIGEST,
                 "Filter release Admin or Worker baseline digest differs")
    if release == 1051:
        _require(manifest["admin_digest"] == PERFORMANCE_ADMIN_DIGEST
                 and manifest["worker_digest"] == PERFORMANCE_WORKER_DIGEST,
                 "Performance release Admin or Worker baseline digest differs")
    if release == 1059:
        _require(manifest["admin_digest"] == DASHBOARD_ADMIN_DIGEST
                 and manifest["worker_digest"] == DASHBOARD_WORKER_DIGEST,
                 "Dashboard release Admin or Worker baseline digest differs")
    for key, family in (
        ("prior_api_task_definition", API),
        ("admin_task_definition", ADMIN),
        ("worker_task_definition", WORKER),
    ):
        _require(isinstance(manifest[key], str) and re.fullmatch(
            rf"arn:aws:ecs:ap-south-1:918870682888:task-definition/{family}:[1-9][0-9]*",
            manifest[key],
        ) is not None, f"{key} identity differs")
    for key in ("api_task_arn", "admin_task_arn", "worker_task_arn"):
        _require(isinstance(manifest[key], str) and re.fullmatch(
            rf"arn:aws:ecs:ap-south-1:918870682888:task/{CLUSTER}/[0-9a-f]{{32}}",
            manifest[key],
        ) is not None, f"{key} identity differs")
    for key in ("old_host", "new_host"):
        _require(isinstance(manifest[key], str) and re.fullmatch(
            rf"arn:aws:ecs:ap-south-1:918870682888:container-instance/{CLUSTER}/[0-9a-f]{{32}}",
            manifest[key],
        ) is not None, f"{key} identity differs")
    _require(manifest["old_host"] != manifest["new_host"], "Overlap needs two hosts")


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
                     candidate_tag: str = MERGE,
                     prior_digest: str | None = None,
                     worker_digest: str | None = None,
                     prior_repository: str = PRODUCTION_API_REPOSITORY_NAME) -> dict[str, Any]:
    """Read current AWS state; never accept caller-supplied task or health facts."""
    _require(candidate_tag in {MERGE, OWNER_V3_MERGE, FILTER_MERGE, PERFORMANCE_MERGE, DASHBOARD_MERGE}
             or _SHA.fullmatch(candidate_tag) is not None,
             "Candidate tag differs from reviewed merge")
    asg_reply = aws("autoscaling", "describe-auto-scaling-groups", {
        "AutoScalingGroupNames": [ASG],
    })
    asgs = asg_reply.get("AutoScalingGroups", [])
    _require(len(asgs) == 1 and asgs[0].get("AutoScalingGroupName") == ASG
             and (asgs[0].get("MinSize"), asgs[0].get("DesiredCapacity"),
                  asgs[0].get("MaxSize")) == (2, 2, 2),
             "Approved two-host ASG state differs")
    asg_instances = asgs[0].get("Instances", [])
    _require(len(asg_instances) == 2 and all(
        row.get("LifecycleState") == "InService"
        and row.get("HealthStatus") == "Healthy" for row in asg_instances),
        "Both production ASG hosts must be healthy")
    service_names = (API, ADMIN, WORKER)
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
    _require(set(ec2_by_host.values()) == {row.get("InstanceId") for row in asg_instances},
             "ECS hosts differ from the two approved ASG hosts")

    def target(group: str) -> tuple[str, str, set[str]]:
        result = aws("elbv2", "describe-target-health", {
            "TargetGroupArn": group,
        })
        rows = result.get("TargetHealthDescriptions", [])
        healthy = [row for row in rows if row.get("TargetHealth", {}).get("State") == "healthy"]
        draining = [row for row in rows if row.get("TargetHealth", {}).get("State") == "draining"]
        _require(len(healthy) == 1 and len(healthy) + len(draining) == len(rows)
                 and len(draining) <= (1 if group == API_TARGET_GROUP else 0),
                 "ALB target is not uniquely healthy")
        hosts = []
        for row in rows:
            target = row.get("Target", {})
            _require(target.get("Port") == (8000 if group == API_TARGET_GROUP else 80),
                     "ALB target port differs")
            host = next((arn for arn, ec2 in ec2_by_host.items()
                         if ec2 == target.get("Id")), None)
            _require(host is not None, "ALB target does not map to approved ECS host")
            hosts.append(host)
        return "healthy", hosts[rows.index(healthy[0])], {
            hosts[rows.index(row)] for row in draining
        }

    api_health, api_host, api_draining = target(API_TARGET_GROUP)
    admin_health, admin_host, _ = target(ADMIN_TARGET_GROUP)
    images = aws("ecr", "describe-images", {
        "repositoryName": "synergie/fieldzilla/production/api",
        "imageIds": [{"imageTag": candidate_tag}],
    }).get("imageDetails", [])
    _require(len(images) == 1 and candidate_tag in images[0].get("imageTags", []),
             "Exact reviewed merge image is unavailable")
    def tags_of(digest: str, what: str, repository: str = "synergie/fieldzilla/production/api") -> set[str]:
        # Registry tags are immutable in the production repository; reading them back
        # by digest (not only digest-by-tag) proves tag and digest name one image.
        rows = aws("ecr", "describe-images", {
            "repositoryName": repository,
            "imageIds": [{"imageDigest": digest}],
        }).get("imageDetails", [])
        _require(len(rows) == 1 and rows[0].get("imageDigest") == digest,
                 f"{what} image is not in the registry")
        return set(rows[0].get("imageTags", []))

    prior_tags = tags_of(prior_digest, "Running API", prior_repository) if prior_digest is not None else set()
    worker_tags = tags_of(worker_digest, "Running Worker", prior_repository) if worker_digest is not None else set()
    candidate_tags = (tags_of(images[0].get("imageDigest"), "Candidate API")
                      if prior_digest is not None else set())
    return {
        "prior_tags": prior_tags, "worker_tags": worker_tags, "candidate_tags": candidate_tags,
        "container_instances": set(arns), "services": by_name,
        "tasks": tasks, "api_target_health": api_health,
        "api_target_host": api_host, "admin_target_health": admin_health,
        "admin_target_host": admin_host,
        "api_draining_hosts": api_draining,
        "candidate_tag": candidate_tag, "candidate_digest": images[0].get("imageDigest"),
    }


def protected_host(manifest: dict[str, Any], name: str) -> str:
    """Preserve each unchanged service's reviewed host during API overlap."""
    if is_generic(manifest):
        return manifest["admin_host"] if name == ADMIN else manifest["worker_host"]
    if manifest["promotion_pr"] == 1051:
        return manifest["old_host"] if name == ADMIN else manifest["new_host"]
    return (manifest["old_host"] if manifest["promotion_pr"] in {1007, 1026, 1059}
            else manifest["new_host"])


def preflight(snapshot: dict[str, Any], manifest: dict[str, Any]) -> None:
    """Reject drift before registration or any ECS service update."""
    validate_manifest(manifest)
    _require(snapshot.get("container_instances") ==
             {manifest["old_host"], manifest["new_host"]},
             "Exactly two approved active ECS hosts are required")
    api = _service(snapshot, API)
    admin = _service(snapshot, ADMIN)
    worker = _service(snapshot, WORKER)
    configuration = api.get("deploymentConfiguration", {})
    expected_configuration = (0, 100, False) if manifest["promotion_pr"] == 1007 else (100, 200, True)
    _require((configuration.get("minimumHealthyPercent"),
              configuration.get("maximumPercent"),
              configuration.get("deploymentCircuitBreaker", {}).get("rollback"))
             == expected_configuration,
             "Existing API deployment settings differ from approved baseline")
    if is_generic(manifest) or manifest["promotion_pr"] in {1023, 1026, 1051, 1059}:
        _require(configuration.get("deploymentCircuitBreaker", {}).get("enable") is True,
                 "API automatic rollback is not enabled")
    for service, key in ((api, "prior_api_task_definition"),
                         (admin, "admin_task_definition"),
                         (worker, "worker_task_definition")):
        _require(service.get("taskDefinition") == manifest[key],
                 "Existing task definition differs")
    _task(snapshot, API, manifest["api_task_arn"],
          manifest["prior_api_task_definition"], manifest["prior_api_digest"],
          manifest["old_host"])
    for name in (ADMIN, WORKER):
        prefix = "admin" if name == ADMIN else "worker"
        _task(snapshot, name, manifest[prefix + "_task_arn"],
              manifest[prefix + "_task_definition"], manifest[prefix + "_digest"],
              protected_host(manifest, name))
    _require(snapshot.get("api_target_health") == "healthy"
             and snapshot.get("api_target_host") == manifest["old_host"]
             and not snapshot.get("api_draining_hosts")
             and snapshot.get("admin_target_health") == "healthy"
             and snapshot.get("admin_target_host") == protected_host(manifest, ADMIN),
             "Existing API and Admin ALB targets must be healthy")
    if is_generic(manifest):
        _require(manifest["prior_source_sha"] in snapshot.get("prior_tags", set()),
                 "Running API image was not built from the stated prior source")
        _require(manifest["worker_source_sha"] in snapshot.get("worker_tags", set()),
                 "Running Worker image was not built from the stated source")
        _require(manifest["source_sha"] in snapshot.get("candidate_tags", set()),
                 "Candidate image digest does not carry the reviewed head tag")
    _require(snapshot.get("candidate_digest") == manifest["api_digest"]
             and snapshot.get("candidate_tag") == manifest["source_sha"],
             "Published API candidate provenance differs")
    _require(api.get("loadBalancers") == [{
        "targetGroupArn": API_TARGET_GROUP,
        "containerName": "api", "containerPort": 8000,
    }], "API target group binding differs")


def api_task_request(prior_definition: dict[str, Any],
                       manifest: dict[str, Any]) -> dict[str, Any]:
    """Copy the exact live API definition; change only the image and source tag."""
    validate_manifest(manifest)
    _require(prior_definition.get("taskDefinitionArn") ==
             manifest["prior_api_task_definition"], "Prior API definition differs")
    containers = prior_definition.get("containerDefinitions", [])
    _require(len(containers) == 1 and containers[0].get("name") == "api"
             and containers[0].get("image") ==
             f"{prior_image_repository(manifest)}@{manifest['prior_api_digest']}"
             and prior_definition.get("networkMode") == "bridge"
             and containers[0].get("portMappings") == [{
                 "containerPort": 8000, "hostPort": 8000, "protocol": "tcp",
             }], "Prior API runtime shape differs")
    fields = ("family", "taskRoleArn", "executionRoleArn", "networkMode",
              "containerDefinitions", "volumes", "placementConstraints",
              "requiresCompatibilities", "cpu", "memory", "runtimePlatform")
    request = {key: copy.deepcopy(prior_definition[key]) for key in fields
               if key in prior_definition and prior_definition[key] is not None}
    request["containerDefinitions"][0]["image"] = (
        f"{API_REPOSITORY}@{manifest['api_digest']}"
    )
    request["tags"] = [
        {"key": "environment", "value": "production"},
        {"key": "source-sha", "value": manifest["source_sha"]},
        {"key": "promotion-pr", "value": str(manifest["promotion_pr"])},
    ]
    return request


def api_update_request(new_definition: str) -> dict[str, Any]:
    _require(re.fullmatch(
        rf"arn:aws:ecs:ap-south-1:918870682888:task-definition/{API}:[1-9][0-9]*",
        new_definition,
    ) is not None, "New task must be an API definition")
    return {
        "cluster": CLUSTER,
        "service": API,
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
          aws: Callable[[str, str, dict[str, Any]], dict[str, Any]],
          on_registered: Callable[[str], None] | None = None) -> str:
    """One-use approval callback must precede the only two allowed mutations."""
    preflight(snapshot, manifest)
    request = api_task_request(prior_definition, manifest)
    authorize()
    # Approval can take time. Re-read mutable production state immediately before
    # either ECS mutation; the original snapshot is only pre-approval evidence.
    preflight(read_snapshot(), manifest)
    result = aws("ecs", "register-task-definition", request)
    arn = result.get("taskDefinition", {}).get("taskDefinitionArn", "")
    _require(arn != manifest["prior_api_task_definition"],
             "New API task definition was not registered")
    if on_registered is not None:
        on_registered(arn)  # recovery is bound to exactly this definition
    update = api_update_request(arn)
    aws("ecs", "update-service", update)
    return arn


def verify_unchanged(snapshot: dict[str, Any], manifest: dict[str, Any]) -> None:
    """Post-update ADMIN/Worker protection; also use before any rollback."""
    validate_manifest(manifest)
    for name in (ADMIN, WORKER):
        prefix = "admin" if name == ADMIN else "worker"
        row = _service(snapshot, name)
        _require(row.get("taskDefinition") == manifest[prefix + "_task_definition"],
                 f"{name} service definition changed")
        _task(snapshot, name, manifest[prefix + "_task_arn"],
              manifest[prefix + "_task_definition"], manifest[prefix + "_digest"],
              protected_host(manifest, name))
    _require(snapshot.get("admin_target_health") == "healthy"
             and snapshot.get("admin_target_host") == protected_host(manifest, ADMIN),
             "Admin target health changed")


def verify_deployed(snapshot: dict[str, Any], manifest: dict[str, Any],
                    new_definition: str, new_task_arn: str) -> None:
    """Accept only a healthy API task on the new host with protected writers intact."""
    verify_unchanged(snapshot, manifest)
    api_update_request(new_definition)
    api = _service(snapshot, API)
    _require(api.get("taskDefinition") == new_definition,
             "API service did not reach the reviewed definition")
    _task(snapshot, API, new_task_arn, new_definition,
          manifest["api_digest"], manifest["new_host"])
    _require(snapshot.get("api_target_health") == "healthy"
             and snapshot.get("api_target_host") == manifest["new_host"]
             and snapshot.get("api_draining_hosts", set()) <= {manifest["old_host"]},
             "New API ALB target is not healthy on the second host")


def rollback_request(manifest: dict[str, Any]) -> dict[str, Any]:
    """Restore the exact reviewed prior API task with overlap preserved."""
    validate_manifest(manifest)
    _require(is_generic(manifest) or manifest["promotion_pr"] in {1023, 1026, 1051, 1059},
             "Explicit API recovery is outside reviewed releases")
    return api_update_request(manifest["prior_api_task_definition"])


def begin_rollback(snapshot: dict[str, Any], manifest: dict[str, Any], *,
                   authorize: Callable[[], None],
                   read_snapshot: Callable[[], dict[str, Any]],
                   aws: Callable[[str, str, dict[str, Any]], dict[str, Any]]) -> None:
    """Consume a separate recovery receipt before restoring the prior API."""
    api = _service(snapshot, API)
    current_definition = api.get("taskDefinition", "")
    current_task_arn = snapshot.get("tasks", {}).get(API, {}).get("taskArn", "")
    rollback_request(manifest)
    verify_deployed(snapshot, manifest, current_definition, current_task_arn)
    authorize()
    verify_deployed(read_snapshot(), manifest, current_definition, current_task_arn)
    aws("ecs", "update-service", rollback_request(manifest))


def collect_recovery_snapshot(aws: Callable[[str, str, dict[str, Any]], dict[str, Any]],
                              manifest: dict[str, Any], candidate: str | None) -> dict[str, Any]:
    """Safety-specific read for automatic recovery.

    Strict for everything recovery must not disturb (ASG, hosts, Admin, Worker, Admin target) and tolerant only
    where a failed or in-flight API rollout legitimately looks odd: any number of API tasks, any target states,
    up to two API deployments. Unknown hosts, tasks or definitions are still refused later by verify_recoverable."""
    asgs = aws("autoscaling", "describe-auto-scaling-groups", {"AutoScalingGroupNames": [ASG]}).get("AutoScalingGroups", [])
    _require(len(asgs) == 1 and asgs[0].get("AutoScalingGroupName") == ASG
             and (asgs[0].get("MinSize"), asgs[0].get("DesiredCapacity"), asgs[0].get("MaxSize")) == (2, 2, 2)
             and len(asgs[0].get("Instances", [])) == 2
             and all(r.get("LifecycleState") == "InService" and r.get("HealthStatus") == "Healthy"
                     for r in asgs[0]["Instances"]), "Approved two-host ASG state differs")
    names = (API, ADMIN, WORKER)
    reply = aws("ecs", "describe-services", {"cluster": CLUSTER, "services": list(names)})
    rows = reply.get("services", [])
    _require(not reply.get("failures") and len(rows) == 3 and {r.get("serviceName") for r in rows} == set(names),
             "Exact production services are unavailable")
    by_name = {r["serviceName"]: r for r in rows}

    def running(name: str) -> list[dict[str, Any]]:
        listing = aws("ecs", "list-tasks", {"cluster": CLUSTER, "serviceName": name, "desiredStatus": "RUNNING"})
        arns = listing.get("taskArns", [])
        _require(not listing.get("nextToken") and len(arns) <= 4, f"{name} has an unexpected task count")
        if not arns:
            return []
        described = aws("ecs", "describe-tasks", {"cluster": CLUSTER, "tasks": arns})
        found = described.get("tasks", [])
        _require(not described.get("failures") and {t.get("taskArn") for t in found} == set(arns)
                 and all(t.get("group") == "service:" + name for t in found), f"{name} task readback differs")
        return found

    tasks = {}
    for name in (ADMIN, WORKER):
        found = running(name)
        _require(len(found) == 1, f"{name} does not have exactly one running task")
        tasks[name] = found[0]
    api_tasks = running(API)
    listing = aws("ecs", "list-container-instances", {"cluster": CLUSTER})
    arns = listing.get("containerInstanceArns", [])
    _require(not listing.get("nextToken") and len(arns) == 2 and len(set(arns)) == 2,
             "Exactly two registered ECS hosts required")
    hosts = aws("ecs", "describe-container-instances", {"cluster": CLUSTER, "containerInstances": arns})
    host_rows = hosts.get("containerInstances", [])
    _require(not hosts.get("failures") and len(host_rows) == 2
             and {r.get("containerInstanceArn") for r in host_rows} == set(arns)
             and all(r.get("status") == "ACTIVE" for r in host_rows), "ECS host readback differs")
    ec2 = {r["containerInstanceArn"]: r.get("ec2InstanceId") for r in host_rows}
    _require(len(set(ec2.values())) == 2 and set(ec2.values()) == {r.get("InstanceId") for r in asgs[0]["Instances"]},
             "ECS hosts differ from the two approved ASG hosts")

    def targets(group: str, port: int) -> list[tuple[str, str]]:
        rows = aws("elbv2", "describe-target-health", {"TargetGroupArn": group}).get("TargetHealthDescriptions", [])
        found = []
        for row in rows:
            target = row.get("Target", {})
            _require(target.get("Port") == port, "ALB target port differs")
            host = next((arn for arn, ident in ec2.items() if ident == target.get("Id")), None)
            _require(host is not None, "ALB target does not map to approved ECS host")
            found.append((host, row.get("TargetHealth", {}).get("State", "")))
        return found

    admin_targets = targets(ADMIN_TARGET_GROUP, 80)
    healthy_admin = [h for h, state in admin_targets if state == "healthy"]
    _require(len(healthy_admin) == 1 and len(admin_targets) == 1, "Admin target is not uniquely healthy")
    snapshot = {
        "container_instances": set(arns), "services": by_name, "tasks": tasks, "api_tasks": api_tasks,
        "api_targets": targets(API_TARGET_GROUP, 8000),
        "admin_target_health": "healthy", "admin_target_host": healthy_admin[0], "candidate_definition": None,
    }
    if candidate:
        described = aws("ecs", "describe-task-definition", {"taskDefinition": candidate, "include": ["TAGS"]})
        snapshot["candidate_definition"] = {"definition": described.get("taskDefinition", {}),
                                            "tags": {t.get("key"): t.get("value") for t in described.get("tags", [])}}
    return snapshot


def _verify_candidate_definition(record: dict[str, Any] | None, manifest: dict[str, Any], candidate: str) -> None:
    """The definition must be exactly what THIS authorised run registers: family, digest, one container, tags."""
    _require(record is not None, "Candidate definition could not be read")
    definition, tags = record["definition"], record["tags"]
    containers = definition.get("containerDefinitions", [])
    _require(definition.get("taskDefinitionArn") == candidate and definition.get("family") == API
             and len(containers) == 1
             and str(containers[0].get("image", "")).endswith("@" + manifest["api_digest"]),
             "Candidate definition is not this release's reviewed API definition")
    _require(tags.get("promotion-pr") == str(manifest["promotion_pr"]) and tags.get("source-sha") == manifest["source_sha"]
             and tags.get("environment") == "production", "Candidate definition tags are not this release's")


def verify_recoverable(snapshot: dict[str, Any], manifest: dict[str, Any], candidate: str | None) -> str:
    """Exact-state authorisation for automatic recovery; raises (nothing changed) unless every fact holds.

    `candidate` is the definition THIS run registered (None if it never registered one). Returns
    "already_restored" when the service already targets the approved prior, else "restore"."""
    rollback_request(manifest)
    verify_unchanged(snapshot, manifest)
    _require(snapshot.get("container_instances") == {manifest["old_host"], manifest["new_host"]},
             "Exactly two approved active ECS hosts are required for recovery")
    api = snapshot.get("services", {}).get(API, {})
    prior = manifest["prior_api_task_definition"]
    allowed = {prior} | ({candidate} if candidate else set())
    _require(api.get("serviceName") == API and api.get("status") == "ACTIVE" and api.get("desiredCount") == 1,
             "API service is not active at one desired task")
    configuration = api.get("deploymentConfiguration", {})
    _require((configuration.get("minimumHealthyPercent"), configuration.get("maximumPercent"),
              configuration.get("deploymentCircuitBreaker", {}).get("enable"),
              configuration.get("deploymentCircuitBreaker", {}).get("rollback"))
             == ((0, 100, False, False) if manifest["promotion_pr"] == 1007 else (100, 200, True, True)),
             "API deployment settings or circuit breaker drifted; recovery is not automatic")
    deployments = api.get("deployments", [])
    _require(1 <= len(deployments) <= 2 and sum(d.get("status") == "PRIMARY" for d in deployments) == 1
             and all(d.get("status") in {"PRIMARY", "ACTIVE"} and d.get("taskDefinition") in allowed for d in deployments),
             "API deployments include an unexpected or unauthorised definition")
    current = api.get("taskDefinition", "")
    _require(current in allowed, "API service targets a definition this run did not register")
    for task in snapshot.get("api_tasks", []):
        digest = (task.get("containers") or [{}])[0].get("imageDigest")
        expected = {prior: manifest["prior_api_digest"], candidate: manifest["api_digest"]}
        _require(task.get("taskDefinitionArn") in allowed and len(task.get("containers", [])) == 1
                 and digest == expected.get(task.get("taskDefinitionArn"))
                 and task.get("containerInstanceArn") in {manifest["old_host"], manifest["new_host"]},
                 "An API task is not an approved prior or candidate task")
    if candidate and (current == candidate or any(d.get("taskDefinition") == candidate for d in deployments)):
        _verify_candidate_definition(snapshot.get("candidate_definition"), manifest, candidate)
    return "already_restored" if current == prior else "restore"


def begin_recovery(snapshot: dict[str, Any], manifest: dict[str, Any], candidate: str | None, *,
                   authorize: Callable[[], None],
                   read_snapshot: Callable[[], dict[str, Any]],
                   aws: Callable[[str, str, dict[str, Any]], dict[str, Any]]) -> bool:
    """Consume the linked recovery receipt, re-read state, then restore only the approved prior API."""
    if verify_recoverable(snapshot, manifest, candidate) == "already_restored":
        return False
    authorize()
    if verify_recoverable(read_snapshot(), manifest, candidate) == "already_restored":
        return False
    aws("ecs", "update-service", rollback_request(manifest))
    return True


def verify_rolled_back(snapshot: dict[str, Any], manifest: dict[str, Any]) -> None:
    """Accept only the reviewed prior API task with Admin and Worker unchanged."""
    rollback_request(manifest)
    verify_unchanged(snapshot, manifest)
    api = _service(snapshot, API)
    _require(api.get("taskDefinition") == manifest["prior_api_task_definition"],
             "API service did not restore the prior task definition")
    _task(snapshot, API, snapshot.get("tasks", {}).get(API, {}).get("taskArn", ""),
          manifest["prior_api_task_definition"], manifest["prior_api_digest"],
          manifest["old_host"])
    _require(snapshot.get("api_target_health") == "healthy"
             and snapshot.get("api_target_host") == manifest["old_host"]
             and snapshot.get("api_draining_hosts", set()) <= {manifest["new_host"]},
             "Restored API ALB target is not healthy on its original host")
