"""Approval-bound, Admin-only production ECS replacement for PR 1005.

The reusable workflow validates the exact artifact and one-use owner receipt
before assuming the narrowly scoped Admin role. This runner has no API, Worker,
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

import admin_release_entry as csv_entry
from admin_only_rollout import (
    ADMIN, API, WORKER, CLUSTER, HEAD, MERGE, OWNER_V3_HEAD, OWNER_V3_MERGE,
    FILTER_HEAD, FILTER_MERGE, RESPONSIVE_HEAD, RESPONSIVE_MERGE,
    PERFORMANCE_HEAD, PERFORMANCE_MERGE,
    API_TARGET_GROUP, UnsafeRollout,
    begin, begin_rollback, collect_snapshot, preflight, validate_manifest, worker_host,
    verify_deployed, verify_rolled_back,
)
from application_runner import github_api
from approval_receipts import ApprovalReceipt
from execution_artifact import read_manifest_artifact
from execution_gate import REPOSITORY


BASE = "0e2c70e4db13d4060a801d3db8bfd37fa8dd6cee"
OWNER_V3_BASE = "68c54e032df1d04030a677291756ca3c6cfbe4e0"
FILTER_BASE = "735a5f4165fd3baca8e7aa7cbe407175cecc0351"
RESPONSIVE_BASE = "86741be9c9f7b6ab11e91f62188803357dede72e"
PERFORMANCE_BASE = "ce7bc228d36127cdf3f9a1e53d39e598a6652d42"
REGION = "ap-south-1"


class AdminAws:
    """Bounded CLI adapter; never emits AWS response bodies or secret values."""

    ALLOWED = {
        "ecs": {
            "describe-services", "list-tasks", "describe-tasks",
            "list-container-instances", "describe-container-instances",
            "describe-task-definition", "register-task-definition", "update-service",
        },
        "elbv2": {"describe-target-health"},
        "ecr": {"describe-images"},
        "autoscaling": {"describe-auto-scaling-groups"},
    }

    def __call__(self, service, action, request):
        if action not in self.ALLOWED.get(service, set()):
            raise UnsafeRollout("AWS action is outside Admin-only authority")
        result = subprocess.run(
            ["aws", service, action, "--region", REGION, "--output", "json",
             "--no-cli-pager", "--cli-input-json", json.dumps(request)],
            capture_output=True, text=True, check=False, timeout=60,
            env={**os.environ, "AWS_MAX_ATTEMPTS": "1"},
        )
        if result.returncode:
            raise UnsafeRollout(f"AWS {service}/{action} failed; no automatic retry")
        return json.loads(result.stdout or "{}")


def verify_source(manifest):
    release = {
        1005: (HEAD, BASE, MERGE),
        1023: (OWNER_V3_HEAD, OWNER_V3_BASE, OWNER_V3_MERGE),
        1026: (FILTER_HEAD, FILTER_BASE, FILTER_MERGE),
        1039: (RESPONSIVE_HEAD, RESPONSIVE_BASE, RESPONSIVE_MERGE),
        1051: (PERFORMANCE_HEAD, PERFORMANCE_BASE, PERFORMANCE_MERGE),
        csv_entry.CSV_PR: (csv_entry.ENTRY["head_sha"], csv_entry.ENTRY["base_sha"], csv_entry.ENTRY["merge_sha"]),
    }.get(manifest["promotion_pr"])
    if release is None:
        raise UnsafeRollout("Admin-only promotion PR differs")
    if manifest["promotion_pr"] == csv_entry.CSV_PR:
        try:
            csv_entry.verify_source(github_api, REPOSITORY, manifest)
        except csv_entry.EntryError as error:
            raise UnsafeRollout(str(error)) from error
    head_sha, base_sha, merge_sha = release
    pr = github_api(f"repos/{REPOSITORY}/pulls/{manifest['promotion_pr']}")
    if (pr.get("state") != "closed" or pr.get("merged") is not True
            or pr.get("head", {}).get("sha") != head_sha
            or pr.get("base", {}).get("sha") != base_sha
            or pr.get("merge_commit_sha") != merge_sha):
        raise UnsafeRollout("Exact Admin-only reviewed and merged identity differs")
    head = github_api(f"repos/{REPOSITORY}/git/commits/{head_sha}")
    merge = github_api(f"repos/{REPOSITORY}/git/commits/{merge_sha}")
    if (head.get("tree", {}).get("sha") != merge.get("tree", {}).get("sha")
            or [row.get("sha") for row in merge.get("parents", [])] != [base_sha, head_sha]):
        raise UnsafeRollout("QA-reviewed head and deployed merge trees differ")
    checks = github_api(f"repos/{REPOSITORY}/commits/{head_sha}/check-runs?per_page=100")
    if checks.get("total_count", 0) > 100:
        raise UnsafeRollout("Exact-head check history exceeds bounded read")
    runs = checks.get("check_runs", [])
    for name in ("Architecture Governance", "pr-qa / Pull Request Quality Assurance"):
        matching = [row for row in runs if row.get("name") == name
                    and row.get("head_sha") == head_sha]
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
    verify_source(manifest)
    receipt = ApprovalReceipt(
        api=github_api, raw_manifest=raw, operation=operation,
        promotion_pr=manifest["promotion_pr"], comment_id=args.approval_comment_id,
        expires_at=args.expires_at, caller_sha=args.caller_sha,
        run_id=os.environ["GITHUB_RUN_ID"],
        run_attempt=os.environ["GITHUB_RUN_ATTEMPT"],
    )
    receipt.verify()
    return manifest, receipt


def check_writers(aws, manifest):
    """Call on every rollout poll; any API/Worker task turnover stops acceptance."""
    for name, prefix in ((API, "api"), (WORKER, "worker")):
        result = aws("ecs", "describe-services", {
            "cluster": CLUSTER, "services": [name],
        })
        rows = result.get("services", [])
        if (result.get("failures") or len(rows) != 1
                or rows[0].get("taskDefinition") != manifest[prefix + "_task_definition"]
                or rows[0].get("desiredCount") != 1
                or rows[0].get("runningCount") != 1):
            raise UnsafeRollout(f"{name} service changed during Admin rollout")
        listed = aws("ecs", "list-tasks", {
            "cluster": CLUSTER, "serviceName": name, "desiredStatus": "RUNNING",
        }).get("taskArns", [])
        if listed != [manifest[prefix + "_task_arn"]]:
            raise UnsafeRollout(f"{name} task identity changed during Admin rollout")
        tasks = aws("ecs", "describe-tasks", {
            "cluster": CLUSTER, "tasks": listed,
        }).get("tasks", [])
        if (len(tasks) != 1
                or tasks[0].get("taskDefinitionArn") != manifest[prefix + "_task_definition"]
                or tasks[0].get("containerInstanceArn") != (
                    manifest["api_host"] if name == API else worker_host(manifest)
                )
                or len(tasks[0].get("containers", [])) != 1
                or tasks[0]["containers"][0].get("imageDigest") != manifest[prefix + "_digest"]):
            raise UnsafeRollout(f"{name} image or host changed during Admin rollout")
    target = aws("elbv2", "describe-target-health", {
        "TargetGroupArn": API_TARGET_GROUP,
    }).get("TargetHealthDescriptions", [])
    host = None
    if manifest["promotion_pr"] in {1023, 1026, 1039, 1051, csv_entry.CSV_PR}:
        host = aws("ecs", "describe-container-instances", {
            "cluster": CLUSTER, "containerInstances": [manifest["api_host"]],
        }).get("containerInstances", [])
    if (len(target) != 1 or target[0].get("TargetHealth", {}).get("State") != "healthy"
            or target[0].get("Target", {}).get("Port") != 8000
            or (manifest["promotion_pr"] in {1023, 1026, 1039, 1051, csv_entry.CSV_PR} and (
                len(host) != 1
                or host[0].get("containerInstanceArn") != manifest["api_host"]
                or target[0].get("Target", {}).get("Id") != host[0].get("ec2InstanceId")
            ))):
        raise UnsafeRollout("API ALB target health changed during Admin rollout")


def execute(manifest, receipt, aws, *, sleep=time.sleep):
    snapshot = collect_snapshot(aws, manifest["source_sha"])
    preflight(snapshot, manifest)
    result = aws("ecs", "describe-task-definition", {
        "taskDefinition": manifest["prior_admin_task_definition"],
    })
    prior = result.get("taskDefinition", {})
    new_definition = begin(
        snapshot, manifest, prior,
        authorize=receipt.consume,
        read_snapshot=lambda: collect_snapshot(aws, manifest["source_sha"]), aws=aws,
    )
    for _ in range(120):
        check_writers(aws, manifest)
        try:
            final = collect_snapshot(aws, manifest["source_sha"])
            admin_task = final["tasks"][ADMIN]["taskArn"]
            verify_deployed(final, manifest, new_definition, admin_task)
        except UnsafeRollout:
            sleep(5)
        else:
            return {
                "status": "ADMIN_RUNTIME_HEALTHY_CUSTOMER_ACCEPTANCE_PENDING",
                "source_sha": manifest["source_sha"], "admin_task_definition": new_definition,
                "admin_task_arn": admin_task,
                "api_task_arn": manifest["api_task_arn"],
                "worker_task_arn": manifest["worker_task_arn"],
            }
    raise UnsafeRollout(
        "Admin did not reach verified healthy new-host state; inspect ECS circuit-breaker and retained rollback capacity"
    )


def execute_rollback(manifest, receipt, aws, *, sleep=time.sleep):
    """Separate recover approval rolls only Admin back while writers stay fixed."""
    snapshot = collect_snapshot(aws, manifest["source_sha"])
    check_writers(aws, manifest)
    begin_rollback(
        snapshot, manifest, authorize=receipt.consume,
        read_snapshot=lambda: collect_snapshot(aws, manifest["source_sha"]), aws=aws,
    )
    for _ in range(120):
        check_writers(aws, manifest)
        try:
            final = collect_snapshot(aws, manifest["source_sha"])
            verify_rolled_back(final, manifest)
        except UnsafeRollout:
            sleep(5)
        else:
            return {
                "status": "PRIOR_ADMIN_RUNTIME_RESTORED",
                "source_sha": manifest["source_sha"],
                "admin_task_definition": manifest["prior_admin_task_definition"],
                "admin_task_arn": final["tasks"][ADMIN]["taskArn"],
                "api_task_arn": manifest["api_task_arn"],
                "worker_task_arn": manifest["worker_task_arn"],
            }
    raise UnsafeRollout("Prior Admin target did not become healthy; inspect ECS state")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("validate", "execute", "validate-rollback", "rollback"))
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
    operation = "recover" if args.mode in {"validate-rollback", "rollback"} else "rollout"
    manifest, receipt = load(args, operation=operation)
    if args.mode in {"validate", "validate-rollback"}:
        print("Exact Admin-only artifact and unused owner approval verified")
        return
    if args.report is None:
        raise UnsafeRollout("Private execution report path is required")
    report = (execute_rollback if args.mode == "rollback" else execute)(
        manifest, receipt, AdminAws()
    )
    with args.report.open("x", encoding="utf-8") as output:
        json.dump(report, output, indent=2)
        output.write("\n")
    print(report["status"])


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        print("Admin-only execution stopped; inspect private evidence. Do not retry blindly.",
              file=sys.stderr)
        sys.exit(1)
