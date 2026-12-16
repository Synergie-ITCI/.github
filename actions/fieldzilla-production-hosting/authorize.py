#!/usr/bin/env python3
"""Authorize one exact FieldZilla production hosting plan through GitHub evidence.

This action is deliberately independent of the staging-only OpenTofu authorizer.
It never grants an approval: it verifies an existing owner-authored approval.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.request
from urllib.error import HTTPError
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_partial_state import EXPIRY as PARTIAL_EXPIRY, EXPECTED_TAGS, PARTIAL_COUNTS, SOURCE as PARTIAL_SOURCE
from verify_interrupted_state import COUNTS as INTERRUPTED_COUNTS, EXPIRY as INTERRUPTED_EXPIRY, ID_SHA256 as INTERRUPTED_ID_SHA256, SOURCE as INTERRUPTED_SOURCE, TAGS as INTERRUPTED_TAGS, identity_digest
from verify_kms_residual_state import ALIAS as KMS_RESIDUAL_ALIAS, COUNTS as KMS_RESIDUAL_COUNTS, EXPIRY as KMS_RESIDUAL_EXPIRY, ID_SHA256 as KMS_RESIDUAL_ID_SHA256, KEY_ID as KMS_RESIDUAL_KEY_ID, SOURCE as KMS_RESIDUAL_SOURCE, TAGS as KMS_RESIDUAL_TAGS


REPOSITORY = "Synergie-ITCI/programme-management-platform"
OWNER = "SaurabhVermaIN"
ENVIRONMENT = "synergie-app-production"
STATE_KEY = "programme-management-platform/fieldzilla/production/hosting/opentofu.tfstate"
REHEARSAL_STATE_KEY = "programme-management-platform/fieldzilla/production-rehearsal/opentofu.tfstate"
WORKFLOW = ".github/workflows/fieldzilla-production-hosting.yml"
ALLOWED_ACTIONS = {"create", "no-op"}
SHA40 = re.compile(r"^[0-9a-f]{40}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")


def fail(message):
    raise SystemExit(message)


def api(path, method="GET", payload=None):
    token = os.environ["GITHUB_TOKEN"]
    data = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(
        "https://api.github.com/" + path,
        data=data,
        method=method,
        headers={
            "Authorization": "Bearer " + token,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except HTTPError as error:
        permissions = error.headers.get("X-Accepted-GitHub-Permissions", "not supplied")
        remaining = error.headers.get("X-RateLimit-Remaining", "not supplied")
        fail(f"GitHub API {method} {path}: HTTP {error.code}; "
             f"accepted permissions: {permissions}; rate limit remaining: {remaining}")


def require_identity(args):
    if os.environ.get("GITHUB_REPOSITORY") != REPOSITORY:
        fail("unexpected repository")
    if os.environ.get("GITHUB_REF") != "refs/heads/main":
        fail("production workflow must run from main")
    if not SHA40.fullmatch(args.source_sha) or not SHA40.fullmatch(args.caller_sha):
        fail("source/caller SHA must be exact commits")
    if os.environ.get("GITHUB_SHA") != args.caller_sha:
        fail("caller commit mismatch")
    if not re.fullmatch(r"refs/tags/pr-qa-v1-rc[0-9]+", args.workflow_tag):
        fail("central workflow must use immutable approved release tag")
    expected = f"Synergie-ITCI/.github/{WORKFLOW}@{args.workflow_tag}"
    if os.environ.get("CENTRAL_WORKFLOW_REF") != expected:
        fail("central workflow identity mismatch")
    if args.target == "rehearsal":
        try:
            expires = datetime.fromisoformat(args.expires_at.replace("Z", "+00:00"))
        except (AttributeError, ValueError):
            fail("rehearsal expiry must be exact UTC")
        remaining = (expires - datetime.now(timezone.utc)).total_seconds()
        if not 0 < remaining <= 4 * 3600:
            fail("rehearsal expiry must be within four hours and in the future")
        if args.phase != "phase1" and not re.fullmatch(r"20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", args.resource_expires_at or ""):
            fail("cleanup must bind original resource expiry")


def check_plan(path, phase):
    doc = json.loads(Path(path).read_text())
    changes = [c for c in doc.get("resource_changes", []) if c.get("mode") == "managed"]
    if not changes:
        fail("empty managed-resource plan")
    if phase == "production-routing":
        check_production_routing_plan(changes)
        return
    if phase == "production-monitoring":
        check_production_monitoring_plan(changes)
        return
    if phase == "production-capacity":
        check_production_capacity_plan(changes)
        return
    shared = []
    creates = 0
    unchanged = 0
    for change in changes:
        address = change["address"]
        actions = change["change"]["actions"]
        if len(actions) != 1 or actions[0] not in ALLOWED_ACTIONS:
            fail(f"non-additive action: {address}: {actions}")
        if change.get("previous_address") or change["change"].get("importing"):
            fail(f"state move or import is not authorized: {address}")
        if actions == ["no-op"]:
            if change["change"].get("before") != change["change"].get("after"):
                fail(f"inconsistent no-op: {address}")
            unchanged += 1
        else:
            creates += 1
        if "staging" in address.lower():
            fail(f"staging resource: {address}")
        after = change["change"].get("after")
        if after is not None and "staging" in json.dumps(after, sort_keys=True).lower():
            fail(f"staging reference or name in planned resource: {address}")
        if change["type"].startswith("aws_lb_") and change["type"] != "aws_lb_target_group":
            if phase == "phase1":
                fail("phase 1 cannot include the shared ALB")
            if actions == ["create"]:
                shared.append(address.split("[")[0])
    expected_shared = {
        "aws_lb_listener_certificate.production",
        "aws_lb_listener_rule.hosting_health",
        "aws_lb_listener_rule.application_pending",
    }
    if not creates:
        fail("plan contains no infrastructure additions")
    if phase == "phase1" and shared:
        fail("phase 1 cannot change the shared ALB")
    if phase == "phase2" and (set(shared) != expected_shared or creates != 3):
        fail("phase 2 shared ALB additions differ from reviewed allowlist")
    if phase == "production-bootstrap":
        expected = {
            "aws_lb_listener_rule.private_validation_api": (
                302, "api.fieldzilla-validation.invalid",
                "arn:aws:elasticloadbalancing:ap-south-1:918870682888:targetgroup/pmp-production-api/07cce0ebb89838ce",
            ),
            "aws_lb_listener_rule.private_validation_admin": (
                303, "admin.fieldzilla-validation.invalid",
                "arn:aws:elasticloadbalancing:ap-south-1:918870682888:targetgroup/pmp-production-admin/25d953f6c0365619",
            ),
        }
        bootstrap = {
            "aws_secretsmanager_secret.migration",
            "aws_iam_role.admin_execution",
            "aws_iam_role_policy_attachment.admin_execution",
            "aws_iam_role.migration_execution",
            "aws_iam_role_policy_attachment.migration_execution",
            "aws_iam_role_policy.migration_secret",
        }
        added = {c["address"].split("[")[0] for c in changes if c["change"]["actions"] == ["create"]}
        initial = (set(shared) == set(expected) and len(shared) == 2
                   and added == bootstrap | set(expected) and creates == 8)
        residual = (not shared and added == {
            "aws_secretsmanager_secret.migration", "aws_iam_role_policy.migration_secret"
        } and creates == 2)
        if not initial and not residual:
            fail("production bootstrap must add only the reviewed initial or residual resources")
        if residual:
            existing = (bootstrap | set(expected)) - added
            noops = [c["address"].split("[")[0] for c in changes
                     if c["change"]["actions"] == ["no-op"]]
            if not existing <= set(noops) or any(noops.count(address) != 1 for address in existing):
                fail("residual bootstrap is missing a previously created resource")
            role_names = {
                "aws_iam_role.admin_execution": "SynergieFieldzillaProductionAdminExecution",
                "aws_iam_role.migration_execution": "SynergieFieldzillaProductionMigrationExecution",
            }
            for change in changes:
                base = change["address"].split("[")[0]
                if base in role_names and change["change"]["actions"] == ["no-op"]:
                    if (change["change"].get("after") or {}).get("name") != role_names[base]:
                        fail(f"residual bootstrap role identity differs: {base}")
                if base in {"aws_iam_role_policy_attachment.admin_execution",
                            "aws_iam_role_policy_attachment.migration_execution"} and change["change"]["actions"] == ["no-op"]:
                    after = change["change"].get("after") or {}
                    if (after.get("role") != role_names[base.replace("aws_iam_role_policy_attachment", "aws_iam_role")]
                            or after.get("policy_arn") != "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"):
                        fail(f"residual bootstrap task policy attachment differs: {base}")
        for change in changes:
            if (change["change"]["actions"] not in (["create"], ["no-op"])
                    or change["address"].split("[")[0] not in expected):
                continue
            base = change["address"].split("[")[0]
            priority, hostname, target = expected[base]
            after = change["change"].get("after") or {}
            actions = after.get("action") or []
            conditions = after.get("condition") or []
            if (after.get("priority") != priority
                    or after.get("listener_arn") != "arn:aws:elasticloadbalancing:ap-south-1:918870682888:listener/app/fieldzilla/abd764c361a9627c/a6e9b94e09bf76f8"
                    or len(actions) != 1 or actions[0].get("type") != "forward"
                    or actions[0].get("target_group_arn") != target
                    or len(conditions) != 2):
                fail(f"private validation listener identity differs: {base}")
            observed = []
            for condition in conditions:
                populated = {key: value for key, value in condition.items() if value not in (None, [], {}, "")}
                populated.pop("field", None)
                if set(populated) == {"host_header"}:
                    observed.append(("host", populated["host_header"]))
                elif set(populated) == {"source_ip"}:
                    observed.append(("source", populated["source_ip"]))
                else:
                    fail(f"private validation has an unexpected condition: {base}")
            if sorted(observed, key=str) != sorted([
                ("host", [{"values": [hostname]}]),
                ("source", [{"values": ["192.0.2.1/32"]}]),
            ], key=str):
                fail(f"private validation conditions differ: {base}")
    if phase == "production-network-repair":
        expected_ports = {
            "aws_vpc_security_group_egress_rule.production_admin_from_alb": 80,
            "aws_vpc_security_group_egress_rule.production_api_from_alb": 8000,
        }
        added = [c for c in changes if c["change"]["actions"] == ["create"]]
        if set(shared) or {c["address"] for c in added} != set(expected_ports) or creates != 2:
            fail("network repair must add only the two production ALB egress rules")
        for change in added:
            after = change["change"].get("after") or {}
            port = expected_ports[change["address"]]
            if (
                after.get("security_group_id") != "sg-0d86252daff26172b"
                or after.get("referenced_security_group_id") != "sg-0d9cdc2a3d5ef9243"
                or after.get("ip_protocol") != "tcp"
                or after.get("from_port") != port
                or after.get("to_port") != port
                or after.get("cidr_ipv4") not in (None, "")
                or after.get("cidr_ipv6") not in (None, "")
                or after.get("prefix_list_id") not in (None, "")
            ):
                fail("network repair target or port differs from the reviewed boundary")
    print(json.dumps({"phase": phase, "creates": creates, "unchanged": unchanged, "shared_alb_additions": shared}, sort_keys=True))


def check_production_routing_plan(changes):
    """Allow only the reviewed production-host API addition and Admin cutover."""
    listener = "arn:aws:elasticloadbalancing:ap-south-1:918870682888:listener/app/fieldzilla/abd764c361a9627c/a6e9b94e09bf76f8"
    api_target = "arn:aws:elasticloadbalancing:ap-south-1:918870682888:targetgroup/pmp-production-api/07cce0ebb89838ce"
    admin_target = "arn:aws:elasticloadbalancing:ap-south-1:918870682888:targetgroup/pmp-production-admin/25d953f6c0365619"
    expected = {
        "aws_lb_listener_rule.application_api[0]": ["create"],
        "aws_lb_listener_rule.application_pending[0]": ["update"],
    }
    changed = {}
    for change in changes:
        address = change["address"]
        actions = change["change"]["actions"]
        if change.get("previous_address") or change["change"].get("importing"):
            fail(f"routing plan contains a state move or import: {address}")
        if actions == ["no-op"]:
            if change["change"].get("before") != change["change"].get("after"):
                fail(f"inconsistent routing no-op: {address}")
            continue
        if address not in expected or actions != expected[address] or address in changed:
            fail(f"unreviewed production routing action: {address}: {actions}")
        changed[address] = change
    if set(changed) != set(expected):
        fail("routing plan must contain exactly the API addition and Admin cutover")

    def conditions(after):
        observed = []
        for condition in after.get("condition") or []:
            populated = {key: value for key, value in condition.items() if value not in (None, [], {}, "")}
            if set(populated) == {"host_header"}:
                observed.append(("host", populated["host_header"]))
            elif set(populated) == {"path_pattern"}:
                observed.append(("path", populated["path_pattern"]))
            else:
                fail("routing rule has an unexpected condition")
        return observed

    def forward(after, target):
        actions = after.get("action") or []
        return (len(actions) == 1 and actions[0].get("type") == "forward"
                and actions[0].get("target_group_arn") == target
                and not actions[0].get("fixed_response")
                and not actions[0].get("redirect")
                and not actions[0].get("authenticate_oidc")
                and not actions[0].get("authenticate_cognito"))

    api = changed["aws_lb_listener_rule.application_api[0]"]["change"]["after"] or {}
    if (api.get("listener_arn") != listener or api.get("priority") != 299
            or not forward(api, api_target)
            or conditions(api) != [
                ("host", [{"values": ["fieldzilla.synergieinsights.in"]}]),
                ("path", [{"values": ["/api/v1/*"]}]),
            ]):
        fail("production API routing identity differs")

    cutover = changed["aws_lb_listener_rule.application_pending[0]"]["change"]
    before, after = cutover.get("before") or {}, cutover.get("after") or {}
    if (before.get("listener_arn") != listener or after.get("listener_arn") != listener
            or before.get("priority") != 301 or after.get("priority") != 301
            or conditions(before) != [("host", [{"values": ["fieldzilla.synergieinsights.in"]}])]
            or conditions(after) != conditions(before)
            or len(before.get("action") or []) != 1
            or before["action"][0].get("type") != "fixed-response"
            or before["action"][0].get("fixed_response") != [{
                "content_type": "text/plain",
                "message_body": "FieldZilla team application not deployed",
                "status_code": "503",
            }]
            or len(after.get("action") or []) != 1
            or after["action"][0] != {
                **before["action"][0],
                "type": "forward",
                "target_group_arn": admin_target,
            }
            or {key: value for key, value in before.items() if key != "action"}
               != {key: value for key, value in after.items() if key != "action"}):
        fail("production Admin cutover changes more than the reviewed 503 action")
    print(json.dumps({"phase": "production-routing", "creates": 1, "updates": 1}, sort_keys=True))


ALARM_RECIPIENT = "saurabh.verma@synergie.in"
MONITORING_CREATES = {
    "aws_sns_topic.alerts": "aws_sns_topic",
    f'aws_sns_topic_subscription.alert_email["{ALARM_RECIPIENT}"]': "aws_sns_topic_subscription",
    "aws_db_event_subscription.database": "aws_db_event_subscription",
    "aws_cloudwatch_metric_alarm.database_cpu": "aws_cloudwatch_metric_alarm",
    "aws_cloudwatch_metric_alarm.database_free_storage": "aws_cloudwatch_metric_alarm",
    "aws_cloudwatch_metric_alarm.database_freeable_memory": "aws_cloudwatch_metric_alarm",
    "aws_cloudwatch_metric_alarm.target_5xx": "aws_cloudwatch_metric_alarm",
    'aws_cloudwatch_metric_alarm.healthy_hosts["api"]': "aws_cloudwatch_metric_alarm",
    'aws_cloudwatch_metric_alarm.healthy_hosts["admin"]': "aws_cloudwatch_metric_alarm",
    "aws_cloudwatch_metric_alarm.outbox_dead_letter": "aws_cloudwatch_metric_alarm",
    "aws_cloudwatch_metric_alarm.worker_heartbeat": "aws_cloudwatch_metric_alarm",
    "aws_cloudwatch_log_metric_filter.outbox_dead_letter": "aws_cloudwatch_log_metric_filter",
    "aws_cloudwatch_log_metric_filter.worker_heartbeat": "aws_cloudwatch_log_metric_filter",
}
MONITORING_UPDATE = "aws_lb_target_group.api"

# Incremental P0 alert additions have their own exact plan shape. The
# original monitoring bootstrap contract remains unchanged.
P0_MONITORING_CREATES = {
    "aws_cloudwatch_metric_alarm.alb_5xx": "aws_cloudwatch_metric_alarm",
    "aws_cloudwatch_metric_alarm.api_memory": "aws_cloudwatch_metric_alarm",
    "aws_cloudwatch_event_rule.api_unexpected_stop": "aws_cloudwatch_event_rule",
    "aws_cloudwatch_event_target.api_unexpected_stop": "aws_cloudwatch_event_target",
    "aws_sns_topic_policy.alerts_with_ecs_events": "aws_sns_topic_policy",
}
P0_TOPIC = "arn:aws:sns:ap-south-1:918870682888:synergie-fieldzilla-production-alerts"
P0_RULE = "fieldzilla-production-api-unexpected-stop"
P0_RULE_ARN = f"arn:aws:events:ap-south-1:918870682888:rule/{P0_RULE}"
P0_CLUSTER = "arn:aws:ecs:ap-south-1:918870682888:cluster/fieldzilla-production"



def check_production_capacity_plan(changes):
    """Permit only the reviewed two-host CPU increase; preserve every other resource."""
    expected = {
        "aws_launch_template.production": "aws_launch_template",
        "aws_autoscaling_group.production": "aws_autoscaling_group",
    }
    seen = set()
    template_id = "lt-091c01b8d831cae36"
    for change in changes:
        address = change["address"]
        actions = change["change"]["actions"]
        if change.get("previous_address") or change["change"].get("importing"):
            fail(f"capacity plan contains a state move or import: {address}")
        if "staging" in address.lower():
            fail(f"staging resource in production capacity plan: {address}")
        before = change["change"].get("before") or {}
        after = change["change"].get("after") or {}
        if actions == ["no-op"]:
            if before != after:
                fail(f"inconsistent capacity no-op: {address}")
            continue
        if actions != ["update"] or address not in expected or address in seen:
            fail(f"unreviewed production capacity action: {address}: {actions}")
        if change["type"] != expected[address]:
            fail(f"unexpected capacity resource type: {address}")
        seen.add(address)
        if address == "aws_launch_template.production":
            if (before.get("id") != template_id or after.get("id") != template_id
                    or before.get("instance_type") != "c6g.medium"
                    or after.get("instance_type") != "c6g.large"):
                fail("capacity plan must update only the existing production host type")
            ignored = {"instance_type", "default_version", "latest_version"}
            unknown = change["change"].get("after_unknown") or {}
            if (before.get("default_version") != 1 or before.get("latest_version") != 1
                    or after.get("default_version") is not None
                    or after.get("latest_version") is not None
                    or unknown.get("default_version") is not True
                    or unknown.get("latest_version") is not True):
                fail("capacity plan must create the next default and latest template version")
            if any(before.get(key) != after.get(key)
                   for key in set(before) | set(after) if key not in ignored):
                fail("capacity plan changes another launch-template field")
        else:
            if any(before.get(key) != after.get(key)
                   for key in set(before) | set(after) if key != "launch_template"):
                fail("capacity plan changes another Auto Scaling group field")
            if any(before.get(key) != 2 or after.get(key) != 2
                   for key in ("min_size", "max_size", "desired_capacity")):
                fail("capacity plan must keep the existing two-host bounds")
            old = before.get("launch_template") or []
            new = after.get("launch_template") or []
            unknown = (change["change"].get("after_unknown") or {}).get("launch_template") or []
            if (len(old) != 1 or len(new) != 1
                    or len(unknown) != 1 or unknown[0].get("version") is not True
                    or old[0].get("id") != template_id
                    or new[0].get("id") != template_id
                    or old[0].get("version") != "1"
                    or new[0].get("version") is not None
                    or {k: v for k, v in old[0].items() if k != "version"}
                       != {k: v for k, v in new[0].items() if k != "version"}):
                fail("capacity plan must reference only the new production template version")
    if seen != set(expected):
        fail("capacity plan must update exactly the production template and group")
    print(json.dumps({"phase": "production-capacity", "updates": 2}, sort_keys=True))


def check_p0_monitoring_plan(changes):
    """Permit the reviewed alert additions or the exact partial-apply continuation."""
    created = {}
    existing = {}
    for change in changes:
        address = change["address"]
        operation = change["change"]["actions"]
        if change.get("previous_address") or change["change"].get("importing"):
            fail(f"P0 monitoring plan contains a state move or import: {address}")
        if "staging" in address.lower():
            fail(f"staging resource in P0 monitoring plan: {address}")
        if operation == ["no-op"]:
            if change["change"].get("before") != change["change"].get("after"):
                fail(f"inconsistent P0 monitoring no-op: {address}")
            if address in P0_MONITORING_CREATES:
                if address in existing or address in created:
                    fail(f"duplicate P0 monitoring resource: {address}")
                if change["type"] != P0_MONITORING_CREATES[address]:
                    fail(f"unexpected P0 monitoring resource type: {address}")
                existing[address] = change["change"].get("after") or {}
            continue
        if (operation != ["create"] or address not in P0_MONITORING_CREATES
                or address in created or change["type"] != P0_MONITORING_CREATES[address]):
            fail(f"unreviewed P0 monitoring action: {address}: {operation}")
        created[address] = change["change"].get("after") or {}
    completed = {"aws_cloudwatch_metric_alarm.api_memory", "aws_sns_topic_policy.alerts_with_ecs_events"}
    if not (set(created) == set(P0_MONITORING_CREATES) and not existing
            or set(created) == set(P0_MONITORING_CREATES) - completed and set(existing) == completed):
        fail("P0 monitoring plan must create all five resources or only the three missing after partial apply")
    reviewed = created | existing

    for address, expected in {
        "aws_cloudwatch_metric_alarm.alb_5xx": {
            "alarm_name": "fieldzilla-shared-alb-generated-5xx",
            "metric_name": "HTTPCode_ELB_5XX_Count",
            "namespace": "AWS/ApplicationELB",
            "period": 60,
            "statistic": "Sum",
            "threshold": 5,
            "evaluation_periods": 2,
            "comparison_operator": "GreaterThanOrEqualToThreshold",
            "treat_missing_data": "notBreaching",
            "dimensions": {"LoadBalancer": "app/fieldzilla/abd764c361a9627c"},
        },
        "aws_cloudwatch_metric_alarm.api_memory": {
            "alarm_name": "fieldzilla-production-api-memory-high",
            "metric_name": "MemoryUtilization",
            "namespace": "AWS/ECS",
            "period": 60,
            "statistic": "Maximum",
            "threshold": 80,
            "evaluation_periods": 2,
            "comparison_operator": "GreaterThanOrEqualToThreshold",
            "treat_missing_data": "notBreaching",
            "dimensions": {"ClusterName": "fieldzilla-production", "ServiceName": "fieldzilla-production-api"},
        },
    }.items():
        after = reviewed[address]
        # The AWS provider reads an omitted all-period default back as zero.
        # Accept that representation only for the already installed no-op alarm.
        allowed_datapoints = (None, 0, 2) if address in existing else (None, 2)
        if any(after.get(key) != value for key, value in expected.items()):
            fail(f"P0 alarm differs from reviewed metric/threshold: {address}")
        if (after.get("actions_enabled") is not True
                or after.get("alarm_actions") != [P0_TOPIC]
                or after.get("ok_actions") != [P0_TOPIC]):
            fail(f"P0 alarm must notify the existing owner topic: {address}")
        if (after.get("unit") not in (None, "")
                or after.get("insufficient_data_actions") not in (None, [])
                or after.get("datapoints_to_alarm") not in allowed_datapoints):
            fail(f"P0 alarm changes reviewed evaluation or notification: {address}")

    rule = reviewed["aws_cloudwatch_event_rule.api_unexpected_stop"]
    expected_pattern = {
        "source": ["aws.ecs"],
        "detail-type": ["ECS Task State Change"],
        "detail": {
            "clusterArn": [P0_CLUSTER],
            "group": ["service:fieldzilla-production-api"],
            "lastStatus": ["STOPPED"],
            "stopCode": ["EssentialContainerExited", "TaskFailedToStart"],
        },
    }
    try:
        pattern = json.loads(rule.get("event_pattern") or "")
    except ValueError:
        fail("P0 API stop rule has no valid event pattern")
    if (rule.get("name") != P0_RULE or pattern != expected_pattern
            or rule.get("event_bus_name") != "default"
            or rule.get("is_enabled") is not True
            or rule.get("schedule_expression") not in (None, "")):
        fail("P0 API stop rule is not scoped to unexpected production API exits")

    target = reviewed["aws_cloudwatch_event_target.api_unexpected_stop"]
    transformers = target.get("input_transformer") or []
    expected_paths = {
        "task": "$.detail.taskArn",
        "stopped_reason": "$.detail.stoppedReason",
        "exit_code": "$.detail.containers[0].exitCode",
        "container_reason": "$.detail.containers[0].reason",
    }
    if (target.get("rule") != P0_RULE or target.get("arn") != P0_TOPIC
            or target.get("event_bus_name") != "default"
            or target.get("role_arn") not in (None, "")
            or target.get("input") not in (None, "")
            or target.get("input_path") not in (None, "")
            or target.get("dead_letter_config") not in (None, [])
            or target.get("retry_policy") not in (None, [])
            or len(transformers) != 1
            or transformers[0].get("input_paths") != expected_paths
            or transformers[0].get("input_template") != (
                "\"FieldZilla production API task stopped unexpectedly. Task: <task>. "
                "Stop: <stopped_reason>. Exit: <exit_code>. Container: <container_reason>.\""
            )):
        fail("P0 API stop target must publish only the reviewed redacted fields")

    policy = reviewed["aws_sns_topic_policy.alerts_with_ecs_events"]
    try:
        document = json.loads(policy.get("policy") or "")
    except ValueError:
        fail("P0 alert topic policy is not plan-verifiable")
    raw_statements = document.get("Statement", [])
    if (not isinstance(raw_statements, list) or len(raw_statements) != 2
            or any(not isinstance(item, dict) for item in raw_statements)
            or len({item.get("Sid") for item in raw_statements}) != 2):
        fail("P0 alert topic policy contains unreviewed or duplicate statements")
    statements = {item["Sid"]: item for item in raw_statements}
    owner_actions = {
        "SNS:GetTopicAttributes", "SNS:SetTopicAttributes", "SNS:AddPermission",
        "SNS:RemovePermission", "SNS:DeleteTopic", "SNS:Subscribe",
        "SNS:ListSubscriptionsByTopic", "SNS:Publish",
    }
    original = statements.get("__default_statement_ID", {})
    extra = statements.get("AllowFieldZillaApiStopEvent", {})
    if (policy.get("arn") != P0_TOPIC or document.get("Id") != "__default_policy_ID"
            or set(statements) != {"__default_statement_ID", "AllowFieldZillaApiStopEvent"}
            or original.get("Effect") != "Allow" or original.get("Principal") != {"AWS": "*"}
            or set(original.get("Action", [])) != owner_actions
            or original.get("Resource") != P0_TOPIC
            or original.get("Condition") != {"StringEquals": {"AWS:SourceOwner": "918870682888"}}
            or extra.get("Effect") != "Allow"
            or extra.get("Principal") != {"Service": "events.amazonaws.com"}
            or extra.get("Action") != "SNS:Publish"
            or extra.get("Resource") != P0_TOPIC
            or extra.get("Condition") != {"ArnEquals": {"aws:SourceArn": P0_RULE_ARN}}):
        fail("P0 alert topic policy changes owner access or grants unreviewed publish rights")
    print(json.dumps({"phase": "production-monitoring", "p0_alert_creates": len(created)}, sort_keys=True))


def check_production_monitoring_plan(changes):
    """Allow only the reviewed alarm/SNS additions and the one API health-path update.

    Every other managed resource must be an unchanged no-op. The only subscriber that may
    be created is the designated owner address, and every alarm must notify on alarm and
    recovery. No deletion, replacement, move or import is accepted.
    """
    requested = {change["address"] for change in changes
                 if change["change"]["actions"] != ["no-op"]}
    partial = set(P0_MONITORING_CREATES) - {"aws_cloudwatch_metric_alarm.api_memory", "aws_sns_topic_policy.alerts_with_ecs_events"}
    if requested in (set(P0_MONITORING_CREATES), partial):
        check_p0_monitoring_plan(changes)
        return
    created = {}
    updated = None
    for change in changes:
        address = change["address"]
        actions = change["change"]["actions"]
        if change.get("previous_address") or change["change"].get("importing"):
            fail(f"monitoring plan contains a state move or import: {address}")
        if "staging" in address.lower():
            fail(f"staging resource in production monitoring plan: {address}")
        if actions == ["no-op"]:
            if change["change"].get("before") != change["change"].get("after"):
                fail(f"inconsistent monitoring no-op: {address}")
            continue
        if actions == ["create"] and address in MONITORING_CREATES and address not in created:
            if change["type"] != MONITORING_CREATES[address]:
                fail(f"unexpected resource type for {address}")
            after = change["change"].get("after") or {}
            unknown = change["change"].get("after_unknown") or {}
            if change["type"] == "aws_sns_topic_subscription" and (
                after.get("protocol") != "email" or after.get("endpoint") != ALARM_RECIPIENT
            ):
                fail("the only permitted alarm subscriber is the designated owner email")
            if change["type"] == "aws_cloudwatch_metric_alarm" and not (
                unknown.get("alarm_actions") and unknown.get("ok_actions")
            ):
                fail(f"alarm must notify on alarm and recovery: {address}")
            created[address] = change
            continue
        if actions == ["update"] and address == MONITORING_UPDATE and updated is None:
            updated = change
            continue
        fail(f"unreviewed production monitoring action: {address}: {actions}")
    if set(created) != set(MONITORING_CREATES):
        fail("monitoring plan must contain exactly the reviewed alarm and notification additions")
    if updated is None:
        fail("monitoring plan must contain the API target-group health-path update")
    before = updated["change"].get("before") or {}
    after = updated["change"].get("after") or {}
    health_before = before.get("health_check") or []
    health_after = after.get("health_check") or []
    if (
        len(health_before) != 1
        or len(health_after) != 1
        or health_before[0].get("path") != "/api/v1/health"
        or health_after[0].get("path") != "/api/v1/health/ready"
        or {k: v for k, v in health_before[0].items() if k != "path"}
        != {k: v for k, v in health_after[0].items() if k != "path"}
        or {k: v for k, v in before.items() if k != "health_check"}
        != {k: v for k, v in after.items() if k != "health_check"}
    ):
        fail("the target-group update must change only the health-check path to /api/v1/health/ready")
    print(json.dumps({"phase": "production-monitoring", "creates": len(created), "updates": 1}, sort_keys=True))


def check_rehearsal_plan(path, phase="phase1", source=None, resource_expiry=None):
    doc = json.loads(Path(path).read_text())
    changes = [c for c in doc.get("resource_changes", []) if c.get("mode") == "managed"]
    creates = 0
    required = {
        "aws_vpc.rehearsal", "aws_db_instance.rehearsal",
        "aws_s3_bucket.attachments", "aws_s3_bucket_logging.attachments",
        "aws_lb.rehearsal", "aws_ecs_cluster.rehearsal",
        "aws_cloudwatch_log_group.container_insights",
    }
    addresses = {c["address"].split("[")[0] for c in changes}
    if phase == "phase1" and not required.issubset(addresses):
        fail("isolated rehearsal target is incomplete")
    partial_counts = {}
    interrupted_identities = []
    if phase == "cleanup-partial" and (source != PARTIAL_SOURCE or resource_expiry != PARTIAL_EXPIRY):
        fail("partial cleanup does not bind the exact failed source and resource expiry")
    if phase == "cleanup-interrupted" and (source != INTERRUPTED_SOURCE or resource_expiry != INTERRUPTED_EXPIRY):
        fail("interrupted cleanup does not bind the exact failed source and resource expiry")
    if phase == "cleanup-kms-residual" and (source != KMS_RESIDUAL_SOURCE or resource_expiry != KMS_RESIDUAL_EXPIRY):
        fail("KMS residual cleanup does not bind the exact failed source and resource expiry")
    for change in changes:
        address = change["address"]
        base_address = address.split("[")[0]
        actions = change["change"]["actions"]
        allowed = {
            "phase1": (["create"], ["no-op"]),
            "cleanup-protection": (["update"], ["no-op"]),
            "cleanup-destroy": (["delete"],),
            "cleanup-partial": (["delete"],),
            "cleanup-interrupted": (["delete"],),
            "cleanup-kms-residual": (["delete"],),
        }[phase]
        if actions not in allowed:
            fail(f"rehearsal phase cannot perform this action: {address}: {actions}")
        if change.get("previous_address") or change["change"].get("importing"):
            fail(f"rehearsal state move or import: {address}")
        if actions == ["no-op"] and change["change"].get("before") != change["change"].get("after"):
            fail(f"inconsistent rehearsal no-op: {address}")
        after = json.dumps(change["change"].get("before") if phase in {"cleanup-destroy", "cleanup-partial", "cleanup-interrupted", "cleanup-kms-residual"} else change["change"].get("after"), sort_keys=True).lower()
        # Production-rehearsal names are allowed; standalone production and all
        # staging references are forbidden in managed resource values.
        isolated = after.replace("production-rehearsal", "rehearsal").replace("productionrehearsal", "rehearsal")
        if "staging" in address.lower() or "staging" in isolated or "production" in isolated:
            fail(f"rehearsal references staging or production: {address}")
        if actions == ["create"]:
            creates += 1
        if phase == "cleanup-partial":
            partial_counts[base_address] = partial_counts.get(base_address, 0) + 1
            before = change["change"].get("before") or {}
            tags = before.get("tags_all") or {}
            # The failed S3 create left this exact isolated bucket without tags.
            # Its state was checked separately; refresh reports the live empty set.
            untagged_partial_bucket = (
                address == "aws_s3_bucket.attachments"
                and before.get("id") == "syn-fz-rehearsal-attachments-918870682888-aps1"
                and before.get("bucket") == before.get("id")
                and before.get("tags") == {}
                and tags == {}
            )
            if not untagged_partial_bucket and any(tags.get(key) != value for key, value in EXPECTED_TAGS.items()):
                fail(f"partial cleanup plan resource tags differ from the failed rehearsal: {address}")
        if phase == "cleanup-interrupted":
            partial_counts[base_address] = partial_counts.get(base_address, 0) + 1
            before = change["change"].get("before") or {}
            interrupted_identities.append((base_address, change.get("index"), before.get("id")))
            tags = before.get("tags_all")
            if tags is not None and any(tags.get(key) != value for key, value in INTERRUPTED_TAGS.items()):
                fail(f"interrupted cleanup plan resource tags differ: {address}")
        if phase == "cleanup-kms-residual":
            partial_counts[base_address] = partial_counts.get(base_address, 0) + 1
            before = change["change"].get("before") or {}
            interrupted_identities.append((base_address, change.get("index"), before.get("id")))
            if base_address == "aws_kms_alias.rehearsal":
                if (before.get("id"), before.get("name"), before.get("target_key_id")) != (KMS_RESIDUAL_ALIAS, KMS_RESIDUAL_ALIAS, KMS_RESIDUAL_KEY_ID):
                    fail("KMS residual alias identity differs from exact state")
            elif base_address == "aws_kms_key.rehearsal":
                if (before.get("id") != KMS_RESIDUAL_KEY_ID or before.get("tags_all") != KMS_RESIDUAL_TAGS
                        or before.get("deletion_window_in_days") != 7 or before.get("is_enabled") is not True):
                    fail("KMS residual key identity or lifecycle differs from exact state")
        if phase == "cleanup-protection" and actions == ["update"]:
            if address != "aws_db_instance.rehearsal" or change["change"]["before"].get("deletion_protection") is not True or change["change"]["after"].get("deletion_protection") is not False:
                fail("cleanup protection must only disable isolated RDS deletion protection")
    if phase == "phase1" and creates == 0:
        fail("rehearsal plan has no isolated additions")
    if phase == "cleanup-protection" and sum(c["change"]["actions"] == ["update"] for c in changes) != 1:
        fail("cleanup protection plan must have exactly one RDS update")
    if phase == "cleanup-destroy" and not required.issubset(addresses):
        fail("cleanup destroy must own the complete isolated target")
    if phase == "cleanup-partial" and partial_counts != PARTIAL_COUNTS:
        fail("partial cleanup plan does not match the exact failed-state inventory")
    if phase == "cleanup-interrupted" and partial_counts != INTERRUPTED_COUNTS:
        fail("interrupted cleanup plan does not match the exact failed-state inventory")
    if phase == "cleanup-interrupted" and identity_digest(interrupted_identities) != INTERRUPTED_ID_SHA256:
        fail("interrupted cleanup plan resource identities differ from exact state")
    if phase == "cleanup-kms-residual" and partial_counts != KMS_RESIDUAL_COUNTS:
        fail("KMS residual cleanup plan does not match exact two-resource inventory")
    if phase == "cleanup-kms-residual" and identity_digest(interrupted_identities) != KMS_RESIDUAL_ID_SHA256:
        fail("KMS residual cleanup plan resource identities differ from exact state")
    print(json.dumps({"target": "rehearsal", "phase": phase, "creates": creates, "managed": len(changes)}, sort_keys=True))


def verify_artifact(args):
    run = api(f"repos/{REPOSITORY}/actions/runs/{args.plan_run_id}")
    if run["conclusion"] != "success" or run["head_sha"] != args.caller_sha:
        fail("source plan run is not successful on approved caller commit")
    if run["name"] != "FieldZilla Production Hosting":
        fail("source plan workflow mismatch")
    artifact = api(f"repos/{REPOSITORY}/actions/artifacts/{args.artifact_id}")
    if artifact["expired"] or artifact["workflow_run"]["id"] != args.plan_run_id:
        fail("artifact expired or belongs to another run")
    if artifact["name"] != args.artifact_name:
        fail("artifact name mismatch")
    if artifact.get("digest") != "sha256:" + args.artifact_digest:
        fail("GitHub artifact digest mismatch")
    plan = Path(args.artifact_dir) / "hosting.tfplan"
    if hashlib.sha256(plan.read_bytes()).hexdigest() != args.plan_sha256:
        fail("binary plan SHA-256 mismatch")
    metadata = json.loads((Path(args.artifact_dir) / "metadata.json").read_text())
    required = {
        "repository": REPOSITORY,
        "source_sha": args.source_sha,
        "caller_sha": args.caller_sha,
        "phase": args.phase,
        "state_key": REHEARSAL_STATE_KEY if args.target == "rehearsal" else STATE_KEY,
        "plan_sha256": args.plan_sha256,
    }
    if args.target == "rehearsal":
        required["target"] = "rehearsal"
        required["expires_at"] = args.expires_at
        required["resource_expires_at"] = args.resource_expires_at or ""
    if any(metadata.get(key) != value for key, value in required.items()):
        fail("artifact metadata mismatch")
    lock = Path(args.artifact_dir) / ".terraform.lock.hcl"
    if hashlib.sha256(lock.read_bytes()).hexdigest() != metadata.get("provider_lock_sha256"):
        fail("provider lock mismatch")


def probe_owner_comment(args):
    """Prove exact owner-comment read access without granting or consuming approval."""
    if args.approval_comment_id < 1:
        fail("exact comment ID is required for the read-only probe")
    path = f"repos/{REPOSITORY}/issues/comments/{args.approval_comment_id}"
    comment = api(path)
    target = getattr(args, "target", "production")
    if (comment.get("id") != args.approval_comment_id
            or comment["user"]["login"] != OWNER or comment["user"]["id"] != 52234089
            or comment.get("author_association") not in ("OWNER", "MEMBER", "COLLABORATOR")
            or comment.get("issue_url") != f"https://api.github.com/repos/{REPOSITORY}/issues/{717 if target == 'rehearsal' else 674}"):
        fail("probe did not read the designated owner's comment on the target PR")
    print(json.dumps({
        "probe": "owner_comment_read", "result": "PASS", "comment_id": comment["id"],
        "author": OWNER, "issue_url": comment["issue_url"],
        "body_sha256": hashlib.sha256(comment["body"].encode()).hexdigest(),
        "approval_granted": False, "approval_consumed": False,
    }, sort_keys=True))


def approval_text(args):
    target = getattr(args, "target", "production")
    state_key = REHEARSAL_STATE_KEY if target == "rehearsal" else STATE_KEY
    title = ("PRODUCTION REHEARSAL" + (" " + args.phase.upper() if args.phase != "phase1" else "")) if target == "rehearsal" else f"PRODUCTION HOSTING {args.phase}"
    expected = (
        f"APPROVE FIELDZILLA {title}\n"
        f"Source: {args.source_sha}\nCaller: {args.caller_sha}\n"
        f"Plan run: {args.plan_run_id}\nArtifact ID: {args.artifact_id}\n"
        f"Artifact SHA-256: {args.artifact_digest}\nPlan SHA-256: {args.plan_sha256}\n"
        f"State key: {state_key}"
    )
    if target == "rehearsal":
        expected += f"\nExpires at: {args.expires_at}\nBudget USD: 5"
        if args.phase != "phase1":
            expected += f"\nOriginal resource expiry: {args.resource_expires_at}"
    return expected


def render_approval_template(args):
    if args.plan_run_id != int(os.environ.get("GITHUB_RUN_ID", "0")) or not args.artifact_id or args.artifact_id < 1:
        fail("approval template requires this plan run and uploaded artifact ID")
    if not SHA256.fullmatch(args.artifact_digest or "") or not SHA256.fullmatch(args.plan_sha256 or ""):
        fail("approval template requires exact artifact and plan digests")
    artifact_dir = Path(args.artifact_dir)
    metadata = json.loads((artifact_dir / "metadata.json").read_text())
    expected = {
        "repository": REPOSITORY, "source_sha": args.source_sha, "caller_sha": args.caller_sha,
        "phase": args.phase, "target": args.target, "expires_at": args.expires_at,
        "resource_expires_at": args.resource_expires_at,
        "state_key": REHEARSAL_STATE_KEY if args.target == "rehearsal" else STATE_KEY,
        "plan_sha256": args.plan_sha256,
    }
    if any(metadata.get(key) != value for key, value in expected.items()):
        fail("approval template metadata differs from this exact plan")
    actual_plan_sha = hashlib.sha256((artifact_dir / "hosting.tfplan").read_bytes()).hexdigest()
    if actual_plan_sha != args.plan_sha256:
        fail("approval template binary plan hash differs")
    Path(args.template_output).write_text(approval_text(args) + "\n")


def verify_owner_approval(args):
    target = getattr(args, "target", "production")
    environment = api(f"repos/{REPOSITORY}/environments/{ENVIRONMENT}")
    if any(rule["type"] == "required_reviewers" for rule in environment.get("protection_rules", [])):
        fail("native environment reviewers are available; fallback must not be used")
    if args.approval_comment_id < 1:
        fail("exact owner approval comment is required")
    comment = api(f"repos/{REPOSITORY}/issues/comments/{args.approval_comment_id}")
    if (comment["user"]["login"] != OWNER or comment["user"]["id"] != 52234089
            or comment.get("author_association") not in ("OWNER", "MEMBER", "COLLABORATOR")):
        fail("approval is not from the designated owner")
    issue = 717 if target == "rehearsal" else 674
    if comment.get("issue_url") != f"https://api.github.com/repos/{REPOSITORY}/issues/{issue}":
        fail("approval must be on the exact target PR")
    expected = approval_text(args)
    # GitHub's comment editor can persist CRLF for an otherwise exact owner
    # approval. Normalize only that transport representation; all fields,
    # ordering, author, edit timestamp and single-use checks remain exact.
    if comment["body"].replace("\r\n", "\n").strip() != expected:
        fail("owner approval does not match this exact release")
    created = datetime.fromisoformat(comment["created_at"].replace("Z", "+00:00"))
    updated = datetime.fromisoformat(comment["updated_at"].replace("Z", "+00:00"))
    now = datetime.now(timezone.utc)
    if updated != created or not 0 <= (now - created).total_seconds() <= 3600:
        fail("approval was edited, expired, or is future-dated")
    marker = ("fieldzilla-rehearsal-hosting-approval" if target == "rehearsal" else "fieldzilla-hosting-approval") + f":{args.approval_comment_id}"
    def payload_of(deployment):
        payload = deployment.get("payload") or {}
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except json.JSONDecodeError:
                return {}
        return payload if isinstance(payload, dict) else {}
    for page in range(1, 101):
        deployments = api(f"repos/{REPOSITORY}/deployments?environment={ENVIRONMENT}&per_page=100&page={page}")
        if any(payload_of(d).get("authorization") == marker for d in deployments):
            fail("approval comment was already consumed")
        if len(deployments) < 100:
            break
    else:
        fail("deployment history too large to prove approval is unused")
    return marker


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["probe", "plan", "apply", "consume", "approval-template"])
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--caller-sha", required=True)
    parser.add_argument("--workflow-tag", required=True)
    parser.add_argument("--phase", required=True, choices=["phase1", "phase2", "production-bootstrap", "production-network-repair", "production-routing", "production-monitoring", "production-capacity", "cleanup-protection", "cleanup-destroy", "cleanup-partial", "cleanup-interrupted", "cleanup-kms-residual"])
    parser.add_argument("--target", choices=["production", "rehearsal"], default="production")
    parser.add_argument("--expires-at")
    parser.add_argument("--resource-expires-at")
    parser.add_argument("--plan-json")
    parser.add_argument("--plan-run-id", type=int)
    parser.add_argument("--artifact-id", type=int)
    parser.add_argument("--artifact-name")
    parser.add_argument("--artifact-digest")
    parser.add_argument("--plan-sha256")
    parser.add_argument("--artifact-dir")
    parser.add_argument("--template-output")
    parser.add_argument("--approval-comment-id", type=int, default=0)
    args = parser.parse_args()
    require_identity(args)
    if args.target == "rehearsal" and (args.phase == "phase2" or not args.expires_at):
        fail("rehearsal requires an isolated phase and an exact expiry")
    if args.target == "production" and args.phase not in {"phase1", "phase2", "production-bootstrap", "production-network-repair", "production-routing", "production-monitoring", "production-capacity"}:
        fail("production hosting cannot run rehearsal cleanup")
    if args.mode == "probe":
        probe_owner_comment(args)
        return
    if args.mode == "plan":
        (check_rehearsal_plan(args.plan_json, args.phase, args.source_sha, args.resource_expires_at) if args.target == "rehearsal" else check_plan(args.plan_json, args.phase))
        return
    if args.mode == "approval-template":
        render_approval_template(args)
        return
    if not SHA256.fullmatch(args.plan_sha256 or "") or not SHA256.fullmatch(args.artifact_digest or ""):
        fail("exact plan and artifact digests required")
    verify_artifact(args)
    (check_rehearsal_plan(args.plan_json, args.phase, args.source_sha, args.resource_expires_at) if args.target == "rehearsal" else check_plan(args.plan_json, args.phase))
    marker = verify_owner_approval(args)
    if args.mode == "consume":
        api(f"repos/{REPOSITORY}/deployments", "POST", {
            "ref": args.caller_sha,
            "environment": ENVIRONMENT,
            "task": "fieldzilla-production-hosting-apply",
            "auto_merge": False,
            "required_contexts": [],
            "payload": {"authorization": marker, "plan_sha256": args.plan_sha256},
        })
        print("exact owner approval consumed")
    else:
        print("exact owner approval verified")


if __name__ == "__main__":
    main()
