"""Approval-bound, API-only production ECS replacement for exact releases.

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
    begin_recovery, collect_recovery_snapshot,
    API, ADMIN, WORKER, CLUSTER, HEAD, MERGE, API_TARGET_GROUP, ADMIN_TARGET_GROUP,
    OWNER_V3_HEAD, OWNER_V3_MERGE, FILTER_HEAD, FILTER_MERGE,
    PERFORMANCE_HEAD, PERFORMANCE_MERGE, DASHBOARD_HEAD, DASHBOARD_MERGE, protected_host,
    UnsafeRollout,
    begin, begin_rollback, collect_snapshot, is_generic, preflight, prior_repository_name, validate_manifest,
    verify_deployed, verify_rolled_back,
)
import csv_image_scope
from application_runner import github_api
from compatible_expansion import NotCompatible, verify as verify_expansion
from expansion_facts import collect as expansion_facts
from migration_step import BIND_TO_RUN_GAP_SECONDS, MIGRATION_ALLOWANCE, REGISTER_SEPARATION_SECONDS, MigrationStop, online_migrate, once, require_certified_tier, validate_request, worker_heartbeat
from approval_receipts import ApprovalReceipt, LinkedRecoveryReceipt
from execution_artifact import read_manifest_artifact
from execution_gate import REPOSITORY


BASE = "7a789447796d3c1e026d7535a0f7742f2f8e4f55"
OWNER_V3_BASE = "68c54e032df1d04030a677291756ca3c6cfbe4e0"
FILTER_BASE = "735a5f4165fd3baca8e7aa7cbe407175cecc0351"
PERFORMANCE_BASE = "ce7bc228d36127cdf3f9a1e53d39e598a6652d42"
DASHBOARD_BASE = "df352f70353d44d495b29437683775390b9fcfab"
REGION = "ap-south-1"


class ApiAws:
    """Bounded CLI adapter; never emits AWS response bodies or secret values."""

    ALLOWED = {
        "autoscaling": {"describe-auto-scaling-groups"},
        "ecs": {
            "describe-services", "list-tasks", "describe-tasks",
            "list-container-instances", "describe-container-instances",
            "describe-task-definition", "register-task-definition", "update-service",
            "run-task",        # migration step only: validate_request pins cluster, startedBy, exact migration-family revision, one container override
        },
        "elbv2": {"describe-target-health"},
        "ecr": {"describe-images"},
        "iam": {"get-role", "list-role-policies", "list-attached-role-policies", "get-role-policy",
                "get-policy", "get-policy-version"},
        "logs": {"start-query", "get-query-results", "get-log-events"},      # get-log-events: the migration log group only (validate_request)
        "cloudwatch": {"get-metric-statistics"},
    }

    accepts_timeout = True

    def __call__(self, service, action, request, *, timeout=60):
        if action not in self.ALLOWED.get(service, set()):
            raise UnsafeRollout("AWS action is outside API-only authority")
        if (service, action) in {("ecs", "run-task"), ("logs", "get-log-events")}:
            try:
                validate_request(service, action, request)
            except MigrationStop as error:
                raise UnsafeRollout(str(error)) from None
        if service == "iam":  # the deploy role may read only its own configuration
            from release_binder import BOUNDARY_ARN, ROLE_NAME
            if action in {"get-policy", "get-policy-version"}:
                if request.get("PolicyArn") != BOUNDARY_ARN:
                    raise UnsafeRollout("IAM reads are limited to the deploy role's own boundary")
            elif request.get("RoleName") != ROLE_NAME:
                raise UnsafeRollout("IAM reads are limited to the deploy role itself")
        result = subprocess.run(
            ["aws", service, action, "--region", REGION, "--output", "json",
             "--no-cli-pager", "--cli-input-json", json.dumps(request)],
            capture_output=True, text=True, check=False, timeout=timeout,
            env={**os.environ, "AWS_MAX_ATTEMPTS": "1"},
        )
        if result.returncode:
            raise UnsafeRollout(f"AWS {service}/{action} failed; no automatic retry")
        return json.loads(result.stdout or "{}")


MIGRATION_PATH = re.compile(r"(^|/)(alembic|migrations?)/|\.sql$", re.IGNORECASE)
# Anything the running code and the schema share: ORM mappings, startup/configuration,
# schema readiness, dependencies and the container recipe. Old and new API tasks and
# the Worker must see the same mappings, so none may differ in either comparison.
SHARED_PATH = re.compile(
    r"^apps/api/(app/main\.py|app/core/|app/modules/[^/]+/models(\.py|/)|app/shared/"
    r"|pyproject\.toml|Dockerfile|requirements[^/]*\.txt)")
# The queue contract and the Worker itself: the unchanged Worker must already contain
# every change to them, so none may differ between its source and the candidate.
QUEUE_PATH = re.compile(r"^apps/api/app/(modules/outbox/|worker/)")
# Required status checks are read from the protected main ruleset, not hardcoded.


GITHUB_COMPARE_FILE_CAP = 300
GITHUB_COMPARE_COMMIT_CAP = 250


def compare_files(base, head):
    """One unpaged compare read. GitHub returns the changed-file list only with the
    first response and caps it at 300 files (and the commit list at 250), so there is
    nothing further to page: a list at the cap, or a commit count at its cap, may be
    truncated and is rejected."""
    span = github_api(f"repos/{REPOSITORY}/compare/{base}...{head}")
    if span.get("status") != "ahead":
        raise UnsafeRollout("Running source is not an ancestor of the candidate")
    commits, files = span.get("total_commits"), span.get("files")
    if (not isinstance(commits, int) or isinstance(commits, bool)
            or commits >= GITHUB_COMPARE_COMMIT_CAP or not isinstance(files, list)):
        raise UnsafeRollout("Source comparison may be truncated or is malformed")
    if len(files) >= GITHUB_COMPARE_FILE_CAP:
        raise UnsafeRollout("Source comparison may be truncated at the GitHub file cap")
    return files


def _paths(files):
    for row in files:
        for key in ("filename", "previous_filename"):
            if row.get(key):
                yield row[key]


def expansion_result(manifest):
    """F3: the ONE place that decides whether this manifest may migrate. Returns (verified, api_span, worker_span); verified is {} when no expansion is required
    (then evidence must be absent: compatible_expansion.verify refuses it), else the facts-bound verified result. execute() calls this again, so the migration can only
    ever run with a result produced here for the same revision. A migration or ORM-mapping change overlaps safely only as ONE reviewed compatible expansion;
    claims are checked against facts this runner derives itself (source trees of the running builds, digests, the staging run, workflow blob and run artifact)."""
    head_sha = manifest["head_sha"]
    api_span = list(_paths(compare_files(manifest["prior_source_sha"], head_sha)))
    worker_span = list(_paths(compare_files(manifest["worker_source_sha"], head_sha)))

    def blob_at_head(path):
        return github_api(f"repos/{REPOSITORY}/contents/{path}?ref={head_sha}").get("sha", "")

    def source_at_head(path):
        import base64
        return base64.b64decode(github_api(f"repos/{REPOSITORY}/contents/{path}?ref={head_sha}").get("content", "")).decode()

    results = []
    for span in (api_span, worker_span):
        try:
            needs = any(MIGRATION_PATH.search(p) or SHARED_PATH.search(p) for p in span)
            facts = expansion_facts(manifest, github_api, REPOSITORY) if needs else None
            rehearsed = csv_image_scope.CANDIDATE_HEAD if manifest.get("promotion_pr") == csv_image_scope.CSV_PR else ""     # N8: the rehearsal ran on the rehearsed head; C5 proves the release tree relates to it
            results.append(verify_expansion(span, manifest.get("compatible_expansion"), facts, blob_at_head, source_at_head, head_sha=head_sha, require_db=False, rehearsed_head_sha=rehearsed))
        except NotCompatible as error:
            raise UnsafeRollout("Schema, mapping, startup or dependency change blocks overlap: %s" % error) from None
    if results[0] != results[1]:
        raise UnsafeRollout("The API and Worker spans disagree about the expansion: refusing")
    verified = results[0]
    if verified and manifest["promotion_pr"] == csv_image_scope.CSV_PR:
        try:
            csv_image_scope.bind_expansion(manifest["compatible_expansion"], head_sha)
        except ValueError as error:
            raise UnsafeRollout(str(error)) from None
    return verified, api_span, worker_span


REGISTRATION_GRACE_SECONDS = 5
# v39: worst case between the start of the migration phase and the opening of the registration window: bind-to-run gap + separation + grace, on top of the migration allowance.
REGISTRATION_WAIT_ALLOWANCE = BIND_TO_RUN_GAP_SECONDS + REGISTER_SEPARATION_SECONDS + 60


def migration_extra(manifest):
    return MIGRATION_ALLOWANCE + REGISTRATION_WAIT_ALLOWANCE if manifest.get("compatible_expansion") else 0


def _live_policy(aws):
    import release_binder
    return aws("iam", "get-role-policy", {"RoleName": release_binder.ROLE_NAME, "PolicyName": release_binder.POLICY_NAME}).get("PolicyDocument")


def assert_migration_fits(aws, *, now=time.time):
    """Before the first run-task: the whole migration allowance must end before the run/pass grants do (T1); otherwise nothing is started."""
    import release_binder
    until = release_binder.migration_until(_live_policy(aws))
    if until is None:
        raise UnsafeRollout("The live binding carries no migration grant; nothing was run")
    if now() + MIGRATION_ALLOWANCE > release_binder._parse(until).timestamp():
        raise UnsafeRollout("The migration would outlive its time-limited grant; nothing was run")


def wait_for_registration_window(aws, *, sleep=time.sleep, now=time.time, deadline=None):
    """After the migration: wait until the registration grant opens (T2, enforced by IAM on aws:CurrentTime, not by this wait). Returns the seconds waited."""
    import release_binder
    start = release_binder.registration_not_before(_live_policy(aws))
    if start is None:
        return 0
    wait = release_binder._parse(start).timestamp() + REGISTRATION_GRACE_SECONDS - now()
    if wait <= 0:
        return 0
    if deadline is not None and wait >= deadline.remaining():
        raise UnsafeRollout("The registration window opens after this run's deadline; the prior API was not replaced and the schema was not downgraded")
    sleep(wait)
    return wait


def _text_at(ref, path):
    """UTF-8 text of one file at an exact commit (bounded), read from GitHub; "" when it is absent or not a bounded base64 file."""
    import base64

    reply = github_api(f"repos/{REPOSITORY}/contents/{path}?ref={ref}")
    encoded = reply.get("content", "")
    if reply.get("type") != "file" or reply.get("encoding") != "base64" or not isinstance(encoded, str) or len(encoded) > 1_500_000:
        return ""
    return base64.b64decode(encoded.replace("\n", ""), validate=True).decode("utf-8")


def verify_generic_source(manifest, caller_sha):
    """Evidence-derived equivalent of the reviewed-in-code identity.

    Everything the legacy table hardcodes is read from GitHub: the promotion PR
    must be merged by a two-parent merge whose tree equals the reviewed head, the
    complete required check set of main must be current successes on that head and
    the merge must be on main. For mixed-version operation, between the source of
    the running API image and the candidate nothing the schema or startup depends on
    may differ (migrations, SQL, ORM mappings, configuration, dependencies, image
    recipe), and between the source of the running Worker and the candidate nothing
    it depends on may differ either (the above plus the queue contract and the Worker).
    The unchanged Worker therefore already contains every queue and mapping change."""
    promotion_pr, head_sha = manifest["promotion_pr"], manifest["head_sha"]
    pr = github_api(f"repos/{REPOSITORY}/pulls/{promotion_pr}")
    merge_sha, base_sha = pr.get("merge_commit_sha"), pr.get("base", {}).get("sha")
    if (pr.get("state") != "closed" or pr.get("merged") is not True
            or pr.get("base", {}).get("ref") != "main"
            or pr.get("head", {}).get("sha") != head_sha
            or not isinstance(merge_sha, str) or not isinstance(base_sha, str)):
        raise UnsafeRollout("Exact API release reviewed and merged identity differs")
    head = github_api(f"repos/{REPOSITORY}/git/commits/{head_sha}")
    merge = github_api(f"repos/{REPOSITORY}/git/commits/{merge_sha}")
    if (head.get("tree", {}).get("sha") != merge.get("tree", {}).get("sha")
            or [row.get("sha") for row in merge.get("parents", [])] != [base_sha, head_sha]):
        raise UnsafeRollout("QA-reviewed head and deployed merge trees differ")
    onto_main = github_api(f"repos/{REPOSITORY}/compare/{merge_sha}...{caller_sha}")
    if onto_main.get("status") not in {"ahead", "identical"}:
        raise UnsafeRollout("Reviewed merge is not on the protected main caller")
    if promotion_pr == csv_image_scope.CSV_PR:      # v26: the mandatory fieldzilla-exec-v2 online-migration callers, read from the same merge...caller compare
        try:
            csv_image_scope.gate_d_caller_delta(onto_main, hosting_at_merge=_text_at(merge_sha, csv_image_scope.GATE_D_HOSTING_PATH),
                                                hosting_at_caller=_text_at(caller_sha, csv_image_scope.GATE_D_HOSTING_PATH))
        except ValueError as error:
            raise UnsafeRollout(str(error)) from None
    verified, api_span, worker_span = expansion_result(manifest)
    if bool(verified) != ("compatible_expansion" in manifest):
        raise UnsafeRollout("Expansion evidence and the verified source span disagree: refusing")
    for path in worker_span:
        if QUEUE_PATH.search(path):
            raise UnsafeRollout("Queue or Worker change is not in the running Worker")
    require_current_checks(head_sha)


def required_contexts():
    """The complete required status-check policy of main, read live (never a subset)."""
    rules = github_api(f"repos/{REPOSITORY}/rules/branches/main")
    contexts = {check.get("context")
                for rule in rules if rule.get("type") == "required_status_checks"
                for check in rule.get("parameters", {}).get("required_status_checks", [])}
    if not contexts or None in contexts or "Architecture Governance" not in contexts:
        raise UnsafeRollout("Required check policy of main is unavailable or incomplete")
    return contexts


def require_current_checks(head_sha):
    """Every required check: newest run for the exact head, from GitHub Actions, completed
    successfully, with no newer or concurrent run pending or failing."""
    contexts = required_contexts()
    rows = []
    for page in range(1, 6):
        reply = github_api(
            f"repos/{REPOSITORY}/commits/{head_sha}/check-runs?per_page=100&page={page}")
        batch = reply.get("check_runs", [])
        rows.extend(batch)
        if len(batch) < 100:
            break
    else:
        raise UnsafeRollout("Exact-head check history is too large to prove PASS")
    for name in contexts:
        named = [row for row in rows if row.get("name") == name]
        if not named or any(row.get("head_sha") != head_sha
                            or row.get("app", {}).get("slug") != "github-actions"
                            for row in named):
            raise UnsafeRollout(f"Required check '{name}' is missing or not from GitHub Actions")
        newest = max(named, key=lambda row: row.get("id") or 0)
        if newest.get("status") != "completed" or newest.get("conclusion") != "success":
            raise UnsafeRollout(f"Newest run of required check '{name}' is not a success")
        if any(row.get("status") != "completed" for row in named):
            raise UnsafeRollout(f"A run of required check '{name}' is still pending")


def verify_source(manifest=None, caller_sha=None):
    if manifest is not None and is_generic(manifest):
        verify_generic_source(manifest, caller_sha or os.environ.get("CALLER_SHA", ""))
        return
    promotion_pr = 1007 if manifest is None else manifest["promotion_pr"]
    if promotion_pr not in {1007, 1023, 1026, 1051, 1059}:
        raise UnsafeRollout("Promotion PR is outside API-only authority")
    head_sha, base_sha, merge_sha = {
        1007: (HEAD, BASE, MERGE),
        1023: (OWNER_V3_HEAD, OWNER_V3_BASE, OWNER_V3_MERGE),
        1026: (FILTER_HEAD, FILTER_BASE, FILTER_MERGE),
        1051: (PERFORMANCE_HEAD, PERFORMANCE_BASE, PERFORMANCE_MERGE),
        1059: (DASHBOARD_HEAD, DASHBOARD_BASE, DASHBOARD_MERGE),
    }[promotion_pr]
    pr = github_api(f"repos/{REPOSITORY}/pulls/{promotion_pr}")
    if (pr.get("state") != "closed" or pr.get("merged") is not True
            or pr.get("head", {}).get("sha") != head_sha
            or pr.get("base", {}).get("sha") != base_sha
            or pr.get("merge_commit_sha") != merge_sha):
        raise UnsafeRollout("Exact API release reviewed and merged identity differs")
    head = github_api(f"repos/{REPOSITORY}/git/commits/{head_sha}")
    merge = github_api(f"repos/{REPOSITORY}/git/commits/{merge_sha}")
    if (head.get("tree", {}).get("sha") != merge.get("tree", {}).get("sha")
            or [row.get("sha") for row in merge.get("parents", [])] != [base_sha, head_sha]):
        raise UnsafeRollout("QA-reviewed head and deployed merge trees differ")
    checks = github_api(f"repos/{REPOSITORY}/commits/{head_sha}/check-runs?per_page=100")
    if checks.get("total_count", 0) > 100:
        raise UnsafeRollout("Exact-head check history is too large to prove PASS")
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
    if operation == "recover" and not is_generic(manifest) and manifest["promotion_pr"] not in {1023, 1026, 1051, 1059}:
        raise UnsafeRollout("Explicit API recovery is outside reviewed releases")
    verify_source(manifest, args.caller_sha)
    receipt = ApprovalReceipt(
        api=github_api, raw_manifest=raw, operation=operation,
        promotion_pr=manifest["promotion_pr"], comment_id=args.approval_comment_id,
        expires_at=args.expires_at, caller_sha=args.caller_sha,
        run_id=os.environ["GITHUB_RUN_ID"],
        run_attempt=os.environ["GITHUB_RUN_ATTEMPT"],
    )
    receipt.verify()
    return manifest, receipt


def snap(aws, manifest):
    """Generic releases also prove which source the running API image was built from."""
    generic = is_generic(manifest)
    return collect_snapshot(aws, manifest["source_sha"],
                            manifest["prior_api_digest"] if generic else None,
                            manifest["worker_digest"] if generic else None,
                            prior_repository_name(manifest))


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
        host = protected_host(manifest, name)
        if (len(tasks) != 1
                or tasks[0].get("taskDefinitionArn") != manifest[prefix + "_task_definition"]
                or tasks[0].get("containerInstanceArn") != host
                or len(tasks[0].get("containers", [])) != 1
                or tasks[0]["containers"][0].get("imageDigest") != manifest[prefix + "_digest"]):
            raise UnsafeRollout(f"{name} image or host changed during API rollout")
    target = aws("elbv2", "describe-target-health", {
        "TargetGroupArn": ADMIN_TARGET_GROUP,
    }).get("TargetHealthDescriptions", [])
    host = protected_host(manifest, ADMIN)
    old_host = aws("ecs", "describe-container-instances", {
        "cluster": CLUSTER, "containerInstances": [host],
    }).get("containerInstances", [])
    if (len(target) != 1 or target[0].get("TargetHealth", {}).get("State") != "healthy"
            or target[0].get("Target", {}).get("Port") != 80
            or len(old_host) != 1
            or old_host[0].get("containerInstanceArn") != host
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


class Deadline:
    """Absolute monotonic end of a phase. None means unbounded (used only by tests and legacy modes)."""

    def __init__(self, end=None, clock=time.monotonic):
        self.end, self.clock = end, clock

    def remaining(self):
        return float("inf") if self.end is None else self.end - self.clock()

    def expired(self):
        return self.remaining() <= 0


class BoundedAws:
    """Every AWS call gets a timeout no longer than the time left in the phase, and none starts after it."""

    def __init__(self, inner, deadline=None, per_call=60):
        self.inner, self.deadline, self.per_call = inner, deadline or Deadline(), per_call

    def __call__(self, service, action, request):
        remaining = self.deadline.remaining()
        if remaining <= 0:
            raise UnsafeRollout("Phase deadline reached before the AWS call; no further action taken")
        if getattr(self.inner, "accepts_timeout", False):
            return self.inner(service, action, request, timeout=max(1, min(self.per_call, remaining)))
        return self.inner(service, action, request)


def expansion_probe(aws, manifest, since_ms):
    """Post-migration checks before the API is touched: Admin/Worker unchanged, the running API target still healthy, the Worker still heartbeating."""
    out = []
    for name, check in (("writers_unchanged", check_writers), ("api_overlap_healthy", check_api_overlap)):
        try:
            check(aws, manifest)
            out.append((name, True))
        except UnsafeRollout:
            out.append((name, False))
    out.append(("worker_task_continuity_after_upgrade", worker_heartbeat(aws, since_ms)))
    return out


def require_certified(manifest):
    """A migration needs certified R2 or an exact reviewed equivalent record before AWS calls or receipt consumption."""
    if manifest.get("compatible_expansion") is not None:
        try:
            require_certified_tier(manifest["compatible_expansion"], review_api=github_api)
        except MigrationStop as error:
            raise UnsafeRollout(str(error)) from None


def execute(manifest, receipt, aws, *, sleep=time.sleep, deadline=None, state=None):
    require_certified(manifest)
    snapshot = snap(aws, manifest)
    preflight(snapshot, manifest)
    authorize = receipt.consume
    verified, _, _ = expansion_result(manifest) if is_generic(manifest) else ({}, None, None)
    evidence = manifest.get("compatible_expansion")
    if bool(evidence) != bool(verified) or (verified and verified.get("revision") != evidence["revision"]):
        raise UnsafeRollout("Migration evidence is not backed by a verified expansion for this exact revision; nothing was run")
    if verified and deadline is None:
        raise UnsafeRollout("A migration release runs only in measured-acceptance mode, which carries the migration time budget; nothing was run")
    if evidence:
        # ONE owner receipt covers this exact manifest, which contains both the migration and the API replacement; it is consumed at the first
        # mutation and cannot be reused. The migration never stops a service and never downgrades; if it fails or any post-check fails the prior API
        # (still compatible with the kept schema) has NOT been replaced and keeps serving.
        authorize = once(receipt.consume)
        assert_migration_fits(aws)                                      # v39: before the receipt is consumed and before any run-task
        try:
            review_kw = {"review_api": github_api} if evidence.get("rehearsal_tier") == "equivalent-postgres" else {}
            migrated = online_migrate(aws, manifest, authorize=authorize,
                                      probe=lambda since_ms: expansion_probe(aws, manifest, since_ms), sleep=sleep, **review_kw)
        except MigrationStop as error:
            raise UnsafeRollout(f"Online migration stopped: {error}") from None
        if migrated["status"] != "upgraded":
            raise UnsafeRollout(f"Online migration did not complete ({migrated['status']}); the prior API was not replaced and the schema was not downgraded")
        wait_for_registration_window(aws, sleep=sleep, deadline=deadline)   # v39: the API registration grant opens only after the migration grants ended (IAM-enforced)
    result = aws("ecs", "describe-task-definition", {
        "taskDefinition": manifest["prior_api_task_definition"],
    })
    prior = result.get("taskDefinition", {})
    new_definition = begin(
        snapshot, manifest, prior,
        authorize=authorize,
        read_snapshot=lambda: snap(aws, manifest), aws=aws,
        on_registered=None if state is None else (lambda arn: state.__setitem__("candidate", arn)),
    )
    for _ in range(120):
        if deadline is not None and deadline.expired():
            break
        check_writers(aws, manifest)
        check_api_overlap(aws, manifest)
        try:
            final = snap(aws, manifest)
            api_task = final["tasks"][API]["taskArn"]
            verify_deployed(final, manifest, new_definition, api_task)
        except UnsafeRollout:
            sleep(5)
        else:
            return {
                "status": "API_RUNTIME_HEALTHY_CUSTOMER_ACCEPTANCE_PENDING",
                "source_sha": manifest["source_sha"], "api_task_definition": new_definition,
                "api_task_arn": api_task,
                "admin_task_arn": manifest["admin_task_arn"],
                "worker_task_arn": manifest["worker_task_arn"],
            }
    raise UnsafeRollout(
        "API did not reach verified healthy new-host state; inspect ECS circuit-breaker and retained rollback capacity"
    )


def execute_rollback(manifest, receipt, aws, *, sleep=time.sleep):
    """Separate recovery receipt restores the reviewed prior API task."""
    snapshot = snap(aws, manifest)
    check_writers(aws, manifest)
    begin_rollback(
        snapshot, manifest, authorize=receipt.consume,
        read_snapshot=lambda: snap(aws, manifest), aws=aws,
    )
    for _ in range(120):
        check_writers(aws, manifest)
        check_api_overlap(aws, manifest)
        try:
            final = snap(aws, manifest)
            verify_rolled_back(final, manifest)
        except UnsafeRollout:
            sleep(5)
        else:
            return {
                "status": "PRIOR_API_RUNTIME_RESTORED",
                "source_sha": manifest["source_sha"],
                "api_task_definition": manifest["prior_api_task_definition"],
                "api_task_arn": final["tasks"][API]["taskArn"],
                "admin_task_arn": manifest["admin_task_arn"],
                "worker_task_arn": manifest["worker_task_arn"],
            }
    raise UnsafeRollout("Prior API target did not become healthy; inspect ECS state")


def execute_recovery(manifest, receipt, aws, candidate, *, sleep=time.sleep, deadline=None):
    """Automatic recovery of an authorised rollout, from the state a failure actually leaves behind.

    Reads through collect_recovery_snapshot (tolerant of in-flight/failed API states, strict for everything else),
    authorises only a definition THIS run registered, consumes the linked receipt, re-reads, restores only the
    approved prior API, then polls for convergence without aborting merely because no API target is healthy yet."""
    def read():
        return collect_recovery_snapshot(aws, manifest, candidate)
    snapshot = read()
    check_writers(aws, manifest)
    begin_recovery(snapshot, manifest, candidate, authorize=receipt.consume, read_snapshot=read, aws=aws)
    for _ in range(120):
        if deadline is not None and deadline.expired():
            break
        check_writers(aws, manifest)  # protected-writer drift is never tolerated
        try:
            check_api_overlap(aws, manifest)
            final = snap(aws, manifest)
            verify_rolled_back(final, manifest)
        except UnsafeRollout:
            sleep(5)
            continue
        return {
            "status": "PRIOR_API_RUNTIME_RESTORED",
            "source_sha": manifest["source_sha"],
            "api_task_definition": manifest["prior_api_task_definition"],
            "api_task_arn": final["tasks"][API]["taskArn"],
            "admin_task_arn": manifest["admin_task_arn"],
            "worker_task_arn": manifest["worker_task_arn"],
        }
    raise UnsafeRollout("Prior API did not converge within the recovery deadline; escalate with the report "
                        "and use the separately authorised recovery mode")




RECOVER_ACCEPTED_SECONDS = 2400


def discover_candidate(aws, manifest):
    """For the owner-authorised fallback: the API service's current definition if it is not the approved prior.

    The run that registered it is gone, so identity cannot come from memory; execute_recovery still verifies the
    definition's family, image digest and promotion/source/environment tags against this manifest."""
    rows = aws("ecs", "describe-services", {"cluster": CLUSTER, "services": [API]}).get("services", [])
    if len(rows) != 1 or rows[0].get("serviceName") != API:
        raise UnsafeRollout("API service could not be read for recovery")
    current = rows[0].get("taskDefinition")
    return None if current == manifest["prior_api_task_definition"] else current


def execute_with_acceptance(manifest, rollout_receipt, recovery_receipt, aws, probe, *, sleep=time.sleep,
                            preflight=None, budget=None, bounded=None, clock=time.monotonic):
    """Deploy, measure, and on breach restore only the manifest's prior API target, once.

    One absolute monotonic budget covers pre-checks, rollout, measurement and recovery. Deploy and measurement may
    only use time before `work_end`; the final RECOVERY_ALLOWANCE is reserved. When `bounded` (a BoundedAws that
    `aws` and `probe` were built on) is given, no AWS call can outlive its phase."""
    require_certified(manifest)                 # H1: first statement, before any import, budget or AWS use
    from api_only_acceptance import (ROLLOUT_ALLOWANCE, RECOVERY_ALLOWANCE, assert_complete_baseline,
                                     required_seconds, run_acceptance)
    acceptance = manifest.get("acceptance")
    if acceptance is None:
        raise UnsafeRollout("Measured acceptance requires an acceptance section in the approved manifest")
    extra = migration_extra(manifest)           # F6: attest + upgrade + attest + heartbeat wait are part of the budget, not hidden inside the rollout allowance
    run_end = clock() + required_seconds(acceptance) + extra
    work_end = run_end - RECOVERY_ALLOWANCE

    def phase(end):
        deadline = Deadline(end, clock)
        if bounded is not None:
            bounded.deadline = deadline
        return deadline

    phase(work_end)
    if preflight is not None:
        preflight()  # whole-role state and live binding, immediately before privileged use
    recovery_receipt.preflight()  # a recovery that could not be authorised must stop the rollout before it starts
    baseline = probe.baseline() if hasattr(probe, "baseline") else probe()  # raises when unavailable
    assert_complete_baseline(baseline, acceptance["thresholds"])
    if budget is not None:
        budget()  # receipt, workflow and STS time cover rollout + window + worst-case recovery
    state = {}
    try:
        report = execute(manifest, rollout_receipt, aws, sleep=sleep, state=state,
                         deadline=phase(min(work_end, clock() + ROLLOUT_ALLOWANCE + extra)))
        phase(work_end)
    except Exception as failure:
        # A partial rollout may already have changed ECS: restore the approved prior target if the rollout
        # was authorised (its record exists); if it never started, verify() refuses and nothing changed.
        try:
            recovery_receipt.verify()
        except Exception:  # noqa: BLE001
            raise failure
        execute_recovery(manifest, recovery_receipt, aws, state.get("candidate"), sleep=sleep, deadline=phase(run_end))
        if state.get("candidate") is None:
            # N5: no API task definition was ever registered, so the API was never changed. Say exactly that, and carry the cause (for an UNCERTAIN
            # migration it names the one task the owner must stop) in the message the owner reads, not only in the exception chain.
            raise UnsafeRollout("Rollout stopped BEFORE any API change (the prior API was never replaced; the database schema, if migrated, was NOT downgraded). Cause: %s" % str(failure)[:600]) from failure
        raise UnsafeRollout("Rollout failed; the approved prior API target was restored") from failure
    outcome = run_acceptance(acceptance, probe, sleep=sleep, clock=clock)
    report["acceptance"] = outcome
    if outcome["accepted"]:
        report["status"] = "API_RUNTIME_ACCEPTED_WITHIN_APPROVED_THRESHOLDS"
        return report
    recovery_receipt.verify()  # same-run consumed rollout record, unused marker; consume follows inside the recovery
    recovery = execute_recovery(manifest, recovery_receipt, aws, state.get("candidate") or report.get("api_task_definition"),
                                sleep=sleep, deadline=phase(run_end))
    recovery["acceptance"] = outcome
    recovery["status"] = "ACCEPTANCE_BREACH_PRIOR_API_RESTORED"
    return recovery


def time_budget(*, acceptance, expires_at, env=os.environ, now=time.time, extra=0):
    """Read the budget limits the workflow hands us and refuse unless all cover the worst case."""
    from datetime import datetime
    from api_only_acceptance import assert_time_budget
    try:
        deadline = float(env["WORKFLOW_DEADLINE_EPOCH"])
        credentials = float(env["STS_EXPIRES_AT_EPOCH"])
        receipt = datetime.fromisoformat(expires_at.replace("Z", "+00:00")).timestamp()
    except (KeyError, ValueError) as error:
        raise UnsafeRollout("Time-budget inputs are missing or malformed; nothing was changed") from error
    assert_time_budget(dict(acceptance, window_seconds=acceptance["window_seconds"] + extra), now=now(), receipt_expires_at=receipt, workflow_deadline=deadline,
                       credentials_expire_at=credentials)


def load_linked(args):
    """One owner rollout comment authorises the rollout and a bounded recovery in this same run."""
    manifest, rollout = load(args, operation="rollout")
    require_certified(manifest)
    recovery = LinkedRecoveryReceipt(
        api=github_api, raw_manifest=rollout.raw, operation="recover",
        promotion_pr=manifest["promotion_pr"], comment_id=args.approval_comment_id,
        expires_at=args.expires_at, caller_sha=args.caller_sha,
        run_id=os.environ["GITHUB_RUN_ID"], run_attempt=os.environ["GITHUB_RUN_ATTEMPT"],
    )
    recovery.preflight()
    return manifest, rollout, recovery


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("validate", "execute", "validate-rollback", "rollback",
                                         "validate-accepted", "execute-accepted",
                                         "validate-recover-accepted", "recover-accepted"))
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
    if args.mode in {"validate-recover-accepted", "recover-accepted"}:
        manifest, receipt = load(args, operation="recover")  # the owner's own recover comment, bound to these bytes
        if args.mode == "validate-recover-accepted":
            print("Exact artifact and unused owner recovery approval verified")
            return
        if args.report is None:
            raise UnsafeRollout("Private execution report path is required")
        tag = os.environ["WORKFLOW_TAG"]
        if not re.fullmatch(r"fieldzilla-exec-v[1-9][0-9]*", tag):
            raise UnsafeRollout("Accepted recovery runs only from an immutable executor tag")
        bounded = BoundedAws(ApiAws(), Deadline(time.monotonic() + RECOVER_ACCEPTED_SECONDS))
        report = execute_recovery(manifest, receipt, bounded, discover_candidate(bounded, manifest),
                                  deadline=Deadline(time.monotonic() + RECOVER_ACCEPTED_SECONDS))
        with args.report.open("x", encoding="utf-8") as output:
            json.dump(report, output, indent=2)
            output.write("\n")
        print(report["status"])
        return
    if args.mode in {"validate-accepted", "execute-accepted"}:
        manifest, rollout, recovery = load_linked(args)       # refuses every non-staging tier before anything else (H1)
        from api_only_acceptance import CloudWatchProbe
        if "acceptance" not in manifest:
            raise UnsafeRollout("Measured acceptance requires an acceptance section in the approved manifest")
        if args.mode == "validate-accepted":
            print("Exact API-only artifact, acceptance section and unused linked approval verified")
            return
        if args.report is None:
            raise UnsafeRollout("Private execution report path is required")
        bounded = BoundedAws(ApiAws())
        aws = bounded
        import release_binder
        tag = os.environ["WORKFLOW_TAG"]
        if not re.fullmatch(r"fieldzilla-exec-v[1-9][0-9]*", tag):
            raise UnsafeRollout("Accepted rollouts run only from an immutable executor tag")
        report = execute_with_acceptance(
            manifest, rollout, recovery, aws,
            CloudWatchProbe(aws, target_group=API_TARGET_GROUP, started_at=time.time()),
            preflight=lambda: release_binder.assert_role_state(aws, manifest, tag, expires_at=args.expires_at),
            budget=lambda: time_budget(acceptance=manifest["acceptance"], expires_at=args.expires_at, extra=migration_extra(manifest)),
            bounded=bounded)
        with args.report.open("x", encoding="utf-8") as output:
            json.dump(report, output, indent=2)
            output.write("\n")
        print(report["status"])
        return
    operation = "recover" if args.mode in {"validate-rollback", "rollback"} else "rollout"
    manifest, receipt = load(args, operation=operation)
    if operation == "rollout":
        require_certified(manifest)
    if args.mode in {"validate", "validate-rollback"}:
        print("Exact API-only artifact and unused owner approval verified")
        return
    if args.report is None:
        raise UnsafeRollout("Private execution report path is required")
    report = (execute_rollback if args.mode == "rollback" else execute)(
        manifest, receipt, ApiAws()
    )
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
