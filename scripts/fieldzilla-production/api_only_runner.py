"""Approval-bound, API-only production ECS replacement for PR 1007.

The reusable workflow validates the exact artifact and one-use owner receipt
before assuming the narrowly scoped API role. This runner has no Admin, Worker,
ASG, database, listener, or Owner dashboard publication operation.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from api_only_rollout import (
    API, ADMIN, WORKER, CLUSTER, HEAD, MERGE, API_TARGET_GROUP, ADMIN_TARGET_GROUP,
    UnsafeRollout,
    begin, collect_snapshot, preflight, validate_manifest, verify_deployed,
)
from application_runner import github_api
from approval_receipts import ApprovalReceipt
from execution_artifact import read_manifest_artifact
from execution_gate import REPOSITORY


BASE = "7a789447796d3c1e026d7535a0f7742f2f8e4f55"
REGION = "ap-south-1"


class ApiAws:
    """Bounded CLI adapter; never emits AWS response bodies or secret values."""

    ALLOWED = {
        "autoscaling": {"describe-auto-scaling-groups"},
        "ecs": {
            "describe-services", "list-tasks", "describe-tasks",
            "list-container-instances", "describe-container-instances",
            "describe-task-definition", "register-task-definition", "update-service",
        },
        "elbv2": {"describe-target-health"},
        "ecr": {"describe-images"},
    }

    def __call__(self, service, action, request):
        if action not in self.ALLOWED.get(service, set()):
            raise UnsafeRollout("AWS action is outside API-only authority")
        result = subprocess.run(
            ["aws", service, action, "--region", REGION, "--output", "json",
             "--no-cli-pager", "--cli-input-json", json.dumps(request)],
            capture_output=True, text=True, check=False, timeout=60,
            env={**os.environ, "AWS_MAX_ATTEMPTS": "1"},
        )
        if result.returncode:
            raise UnsafeRollout(f"AWS {service}/{action} failed; no automatic retry")
        return json.loads(result.stdout or "{}")


def verify_source():
    pr = github_api(f"repos/{REPOSITORY}/pulls/1007")
    if (pr.get("state") != "closed" or pr.get("merged") is not True
            or pr.get("head", {}).get("sha") != HEAD
            or pr.get("base", {}).get("sha") != BASE
            or pr.get("merge_commit_sha") != MERGE):
        raise UnsafeRollout("Exact PR 1007 reviewed and merged identity differs")
    head = github_api(f"repos/{REPOSITORY}/git/commits/{HEAD}")
    merge = github_api(f"repos/{REPOSITORY}/git/commits/{MERGE}")
    if (head.get("tree", {}).get("sha") != merge.get("tree", {}).get("sha")
            or [row.get("sha") for row in merge.get("parents", [])] != [BASE, HEAD]):
        raise UnsafeRollout("QA-reviewed head and deployed merge trees differ")
    checks = github_api(f"repos/{REPOSITORY}/commits/{HEAD}/check-runs?per_page=100")
    if checks.get("total_count", 0) > 100:
        raise UnsafeRollout("Exact-head check history is too large to prove PASS")
    runs = checks.get("check_runs", [])
    for name in ("Architecture Governance", "pr-qa / Pull Request Quality Assurance"):
        matching = [row for row in runs if row.get("name") == name
                    and row.get("head_sha") == HEAD]
        latest = max(matching, key=lambda row: (row.get("completed_at") or "", row.get("id") or 0),
                     default={})
        if latest.get("status") != "completed" or latest.get("conclusion") != "success":
            raise UnsafeRollout("Exact-head governance or QA is not successful")


def load(args, operation="rollout"):
    if (os.environ.get("GITHUB_REPOSITORY") != REPOSITORY
            or os.environ.get("GITHUB_REF") != "refs/heads/main"
            or os.environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
            or os.environ.get("GITHUB_RUN_ATTEMPT") != "1"
            or os.environ.get("GITHUB_SHA") != args.caller_sha):
        raise UnsafeRollout("Main-only non-retried caller identity differs")
    actual_central = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parents[2],
        text=True, capture_output=True, check=True,
    ).stdout.strip()
    if actual_central != args.central_sha:
        raise UnsafeRollout("Immutable central checkout differs")
    metadata = github_api(f"repos/{REPOSITORY}/actions/artifacts/{args.artifact_id}")
    if metadata.get("size_in_bytes", 1024 * 1024 + 1) > 1024 * 1024:
        raise UnsafeRollout("Execution artifact is too large")
    raw, manifest = read_manifest_artifact(
        metadata=metadata,
        archive=github_api(f"repos/{REPOSITORY}/actions/artifacts/{args.artifact_id}/zip"),
        artifact_id=args.artifact_id, run_id=args.artifact_run_id,
        caller_sha=args.caller_sha, manifest_sha256=args.manifest_sha256,
    )
    validate_manifest(manifest)
    verify_source()
    receipt = ApprovalReceipt(
        api=github_api, raw_manifest=raw, operation=operation,
        promotion_pr=1007, comment_id=args.approval_comment_id,
        expires_at=args.expires_at, caller_sha=args.caller_sha,
        run_id=os.environ["GITHUB_RUN_ID"],
        run_attempt=os.environ["GITHUB_RUN_ATTEMPT"],
    )
    receipt.verify()
    return manifest, receipt


def check_writers(aws, manifest):
    """Call on every rollout poll; any ADMIN/Worker task turnover stops acceptance."""
    for name, prefix in ((ADMIN, "admin"), (WORKER, "worker")):
        result = aws("ecs", "describe-services", {
            "cluster": CLUSTER, "services": [name],
        })
        rows = result.get("services", [])
        if (result.get("failures") or len(rows) != 1
                or rows[0].get("taskDefinition") != manifest[prefix + "_task_definition"]
                or rows[0].get("desiredCount") != 1
                or rows[0].get("runningCount") != 1):
            raise UnsafeRollout(f"{name} service changed during API rollout")
        listed = aws("ecs", "list-tasks", {
            "cluster": CLUSTER, "serviceName": name, "desiredStatus": "RUNNING",
        }).get("taskArns", [])
        if listed != [manifest[prefix + "_task_arn"]]:
            raise UnsafeRollout(f"{name} task identity changed during API rollout")
        tasks = aws("ecs", "describe-tasks", {
            "cluster": CLUSTER, "tasks": listed,
        }).get("tasks", [])
        if (len(tasks) != 1
                or tasks[0].get("taskDefinitionArn") != manifest[prefix + "_task_definition"]
                or tasks[0].get("containerInstanceArn") != manifest["old_host"]
                or len(tasks[0].get("containers", [])) != 1
                or tasks[0]["containers"][0].get("imageDigest") != manifest[prefix + "_digest"]):
            raise UnsafeRollout(f"{name} image or host changed during API rollout")
    target = aws("elbv2", "describe-target-health", {
        "TargetGroupArn": ADMIN_TARGET_GROUP,
    }).get("TargetHealthDescriptions", [])
    old_host = aws("ecs", "describe-container-instances", {
        "cluster": CLUSTER, "containerInstances": [manifest["old_host"]],
    }).get("containerInstances", [])
    if (len(target) != 1 or target[0].get("TargetHealth", {}).get("State") != "healthy"
            or target[0].get("Target", {}).get("Port") != 80
            or len(old_host) != 1
            or old_host[0].get("containerInstanceArn") != manifest["old_host"]
            or target[0].get("Target", {}).get("Id") != old_host[0].get("ec2InstanceId")):
        raise UnsafeRollout("Admin ALB target health changed during API rollout")


def check_api_overlap(aws, manifest):
    """The original API target must remain healthy until the new one is healthy."""
    hosts = aws("ecs", "describe-container-instances", {
        "cluster": CLUSTER,
        "containerInstances": [manifest["old_host"], manifest["new_host"]],
    })
    rows = hosts.get("containerInstances", [])
    if (hosts.get("failures") or len(rows) != 2
            or {row.get("containerInstanceArn") for row in rows}
            != {manifest["old_host"], manifest["new_host"]}):
        raise UnsafeRollout("Two approved ECS hosts are unavailable during rollout")
    ids = {row["containerInstanceArn"]: row.get("ec2InstanceId") for row in rows}
    targets = aws("elbv2", "describe-target-health", {
        "TargetGroupArn": API_TARGET_GROUP,
    }).get("TargetHealthDescriptions", [])
    state = {row.get("Target", {}).get("Id"): row.get("TargetHealth", {}).get("State")
             for row in targets if row.get("Target", {}).get("Port") == 8000}
    if (len(state) != len(targets) or not set(state) <= set(ids.values())
            or state.get(ids[manifest["new_host"]]) != "healthy"
            and state.get(ids[manifest["old_host"]]) != "healthy"):
        raise UnsafeRollout("Original API target lost health before replacement was healthy")


def execute(manifest, receipt, aws, *, sleep=time.sleep):
    snapshot = collect_snapshot(aws)
    preflight(snapshot, manifest)
    result = aws("ecs", "describe-task-definition", {
        "taskDefinition": manifest["prior_api_task_definition"],
    })
    prior = result.get("taskDefinition", {})
    new_definition = begin(
        snapshot, manifest, prior,
        authorize=receipt.consume,
        read_snapshot=lambda: collect_snapshot(aws), aws=aws,
    )
    for _ in range(120):
        check_writers(aws, manifest)
        check_api_overlap(aws, manifest)
        try:
            final = collect_snapshot(aws)
            api_task = final["tasks"][API]["taskArn"]
            verify_deployed(final, manifest, new_definition, api_task)
        except UnsafeRollout:
            sleep(5)
        else:
            return {
                "status": "API_RUNTIME_HEALTHY_CUSTOMER_ACCEPTANCE_PENDING",
                "source_sha": MERGE, "api_task_definition": new_definition,
                "api_task_arn": api_task,
                "admin_task_arn": manifest["admin_task_arn"],
                "worker_task_arn": manifest["worker_task_arn"],
            }
    raise UnsafeRollout(
        "API did not reach verified healthy new-host state; inspect ECS circuit-breaker and retained rollback capacity"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("validate", "execute"))
    parser.add_argument("--artifact-id", type=int, required=True)
    parser.add_argument("--artifact-run-id", type=int, required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--approval-comment-id", type=int, required=True)
    parser.add_argument("--expires-at", required=True)
    parser.add_argument("--central-sha", required=True)
    parser.add_argument("--caller-sha", required=True)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.central_sha):
        raise UnsafeRollout("Central SHA is malformed")
    manifest, receipt = load(args)
    if args.mode == "validate":
        print("Exact API-only artifact and unused owner approval verified")
        return
    if args.report is None:
        raise UnsafeRollout("Private execution report path is required")
    report = execute(manifest, receipt, ApiAws())
    with args.report.open("x", encoding="utf-8") as output:
        json.dump(report, output, indent=2)
        output.write("\n")
    print(report["status"])


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        print("API-only execution stopped; inspect private evidence. Do not retry blindly.",
              file=sys.stderr)
        sys.exit(1)
