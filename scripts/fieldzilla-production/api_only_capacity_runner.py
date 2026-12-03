"""Protected PR 1007 capacity lane; pins two hosts and never updates ECS services.

Run `validate` before AWS role assumption and `execute` only in the separately
approved production environment with the dedicated ASG-only role. An execution
failure is not automatically retried because the owner approval is one-use.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import time

from api_only_capacity import (HEAD, PR, SOURCE, UnsafeCapacity, collect,
                                 execute, validate_manifest, verify_ready)
from approval_receipts import ApprovalReceipt
from application_runner import github_api


REPOSITORY = "Synergie-ITCI/programme-management-platform"
ROLE = "SynergieFieldzillaProductionApiCapacity"


def unique_object(pairs):
    value = {}
    for key, entry in pairs:
        if key in value:
            raise ValueError("Duplicate capacity manifest property")
        value[key] = entry
    return value


def source_and_qa() -> None:
    pr = github_api(f"repos/{REPOSITORY}/pulls/{PR}")
    if (pr.get("number") != PR or not pr.get("merged_at")
            or pr.get("head", {}).get("sha") != HEAD
            or pr.get("merge_commit_sha") != SOURCE):
        raise ValueError("Reviewed PR 1007 source or merge identity differs")
    commits = [github_api(f"repos/{REPOSITORY}/git/commits/{sha}")
               for sha in (HEAD, SOURCE)]
    if (commits[0].get("tree", {}).get("sha") != commits[1].get("tree", {}).get("sha")
            or [row.get("sha") for row in commits[1].get("parents", [])][1:] != [HEAD]):
        raise ValueError("PR 1007 merge tree differs from QA-reviewed head")
    checks = github_api(f"repos/{REPOSITORY}/commits/{HEAD}/check-runs?per_page=100")
    if checks.get("total_count", 0) > 100:
        raise ValueError("PR 1007 check history is too large to prove exact PASS")
    for name in ("Architecture Governance", "pr-qa / Pull Request Quality Assurance"):
        matching = [row for row in checks.get("check_runs", [])
                    if row.get("name") == name and row.get("head_sha") == HEAD]
        latest = max(matching, key=lambda row: (row.get("completed_at") or "", row.get("id") or 0),
                     default={})
        if latest.get("conclusion") != "success" or latest.get("status") != "completed":
            raise ValueError("PR 1007 latest exact-head governance or QA is not PASS")


def manifest_and_receipt():
    raw = os.environ.get("EXECUTION_MANIFEST", "").encode()
    expected = os.environ.get("MANIFEST_SHA256", "")
    if (len(raw) > 64 * 1024 or not re.fullmatch(r"[0-9a-f]{64}", expected)
            or hashlib.sha256(raw).hexdigest() != expected):
        raise ValueError("Capacity manifest bytes or digest differ")
    manifest = json.loads(raw, object_pairs_hook=unique_object)
    validate_manifest(manifest)
    caller = os.environ.get("CALLER_SHA", "")
    if (not re.fullmatch(r"[0-9a-f]{40}", caller)
            or os.environ.get("GITHUB_REPOSITORY") != REPOSITORY
            or os.environ.get("GITHUB_REF") != "refs/heads/main"
            or os.environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
            or os.environ.get("GITHUB_SHA") != caller):
        raise ValueError("Capacity caller is not exact protected main")
    receipt = ApprovalReceipt(
        api=github_api, raw_manifest=raw, operation="prepare", promotion_pr=PR,
        comment_id=int(os.environ["APPROVAL_COMMENT_ID"]),
        expires_at=os.environ["APPROVAL_EXPIRES_AT"], caller_sha=caller,
        run_id=os.environ["GITHUB_RUN_ID"],
        run_attempt=os.environ["GITHUB_RUN_ATTEMPT"],
    )
    source_and_qa()
    receipt.verify()
    return manifest, receipt


class Aws:
    """No shell and only capacity reads plus an ASG 2/2/2 update."""

    ALLOWED = {
        "sts": {"get-caller-identity"},
        "autoscaling": {"describe-auto-scaling-groups", "update-auto-scaling-group"},
        "ecs": {"describe-services", "list-tasks", "describe-tasks",
                "list-container-instances", "describe-container-instances"},
        "elbv2": {"describe-target-health"},
    }

    def __call__(self, service, action, request):
        if action not in self.ALLOWED.get(service, set()):
            raise ValueError("AWS action is outside the capacity-only boundary")
        command = ["aws", service, action, "--region", "ap-south-1", "--output",
                   "json", "--no-cli-pager", "--cli-input-json", json.dumps(request)]
        result = subprocess.run(command, capture_output=True, text=True,
                                timeout=60, check=False,
                                env={**os.environ, "AWS_MAX_ATTEMPTS": "1"})
        if result.returncode:
            raise RuntimeError(f"AWS {service}/{action} failed; no automatic retry")
        return json.loads(result.stdout or "{}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("validate", "execute"))
    args = parser.parse_args()
    manifest, receipt = manifest_and_receipt()
    if args.mode == "validate":
        print("PR 1007 capacity identity and unused owner approval verified; no AWS role assumed")
        return
    aws = Aws()
    identity = aws("sts", "get-caller-identity", {})
    if (identity.get("Account") != "918870682888"
            or not re.fullmatch(
                rf"arn:aws:sts::918870682888:assumed-role/{ROLE}/[A-Za-z0-9+=,.@_-]+",
                str(identity.get("Arn", "")),
            )):
        raise ValueError("Dedicated API capacity role identity differs")
    execute(manifest, authorize=receipt.consume, aws=aws)
    deadline = time.monotonic() + 600
    while True:
        current = collect(aws)
        try:
            new_host = verify_ready(current, manifest)
        except UnsafeCapacity as error:
            # Only host-arrival states may be polled. Service, task, target or
            # ASG drift fails immediately rather than being hidden by waiting.
            if str(error) not in {
                "Both ASG instances are not InService and healthy",
                "Two distinct ECS hosts are not registered",
                "ECS hosts do not match the two healthy ASG instances",
            } or time.monotonic() >= deadline:
                raise
            time.sleep(15)
        else:
            print(json.dumps({"status": "TWO_HOSTS_READY", "new_ec2": new_host,
                              "api_and_worker": "UNCHANGED"}))
            return


if __name__ == "__main__":
    main()
