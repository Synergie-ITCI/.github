"""Bounded ECS execution engine for the existing production release lane.

Callers must revalidate the exact GitHub execution approval via authorize before
any mutation. No listener, database restore, secret-value read or IAM write is
implemented. Failure leaves a journal and requires reviewed recovery; restarting
an interrupted invocation is deliberately not an automatic retry mechanism.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from application_plan import REGISTRY, ACCOUNT, REGION, render
from issued_windows import (
    PR893_MERGE,
    PR915_BASE,
    PR915_MERGE,
    PR915_SOURCE,
    PR923_BASE,
    PR923_MERGE,
    PR923_SOURCE,
    PR929_BASE,
    PR929_MERGE,
    PR929_SOURCE,
    PR938_BASE,
    PR938_MERGE,
    PR938_SOURCE,
    PR957_BASE,
    PR957_MERGE,
    PR957_SOURCE,
    PR966_BASE,
    PR966_MERGE,
    PR966_SOURCE,
    PR983_BASE,
    PR983_MERGE,
    PR983_SOURCE,
    PR988_BASE,
    PR988_MERGE,
    PR988_SOURCE,
    PR974_BASE,
    PR974_MERGE,
    PR974_SOURCE,
    SQL_FREE_PR893_BASE,
    SQL_FREE_PR893_SOURCE,
)


class ExecutionError(RuntimeError):
    pass


class RuntimeNotReady(ExecutionError):
    """Expected bounded startup delay, never an identity mismatch."""


def registry_source_tag(manifest: dict[str, Any]) -> str:
    """Exact reviewed heads use their verified, identical-tree merge images."""
    source = manifest["application"]["source_sha"]
    if manifest.get("scope") == "production" and manifest.get("promotion_pr") == 893:
        if source != SQL_FREE_PR893_SOURCE or manifest.get("base_sha") != SQL_FREE_PR893_BASE:
            raise ExecutionError("PR #893 reviewed source/base differs")
        return PR893_MERGE
    if manifest.get("scope") == "production" and manifest.get("promotion_pr") == 915:
        if source != PR915_SOURCE or manifest.get("base_sha") != PR915_BASE:
            raise ExecutionError("PR #915 reviewed source/base differs")
        return PR915_MERGE
    if manifest.get("scope") == "production" and manifest.get("promotion_pr") == 923:
        if source != PR923_SOURCE or manifest.get("base_sha") != PR923_BASE:
            raise ExecutionError("PR #923 reviewed source/base differs")
        return PR923_MERGE
    if manifest.get("scope") == "production" and manifest.get("promotion_pr") == 929:
        if source != PR929_SOURCE or manifest.get("base_sha") != PR929_BASE:
            raise ExecutionError("PR #929 reviewed source/base differs")
        return PR929_MERGE
    if manifest.get("scope") == "production" and manifest.get("promotion_pr") == 938:
        if source != PR938_SOURCE or manifest.get("base_sha") != PR938_BASE:
            raise ExecutionError("PR #938 reviewed source/base differs")
        return PR938_MERGE
    if manifest.get("scope") == "production" and manifest.get("promotion_pr") == 957:
        if source != PR957_SOURCE or manifest.get("base_sha") != PR957_BASE:
            raise ExecutionError("PR #957 reviewed source/base differs")
        return PR957_MERGE
    if manifest.get("scope") == "production" and manifest.get("promotion_pr") == 966:
        if source != PR966_SOURCE or manifest.get("base_sha") != PR966_BASE:
            raise ExecutionError("PR #966 reviewed source/base differs")
        return PR966_MERGE
    if manifest.get("scope") == "production" and manifest.get("promotion_pr") == 983:
        if source != PR983_SOURCE or manifest.get("base_sha") != PR983_BASE:
            raise ExecutionError("PR #983 reviewed source/base differs")
        return PR983_MERGE
    if manifest.get("scope") == "production" and manifest.get("promotion_pr") == 988:
        if source != PR988_SOURCE or manifest.get("base_sha") != PR988_BASE:
            raise ExecutionError("PR #988 reviewed source/base differs")
        return PR988_MERGE
    if manifest.get("scope") == "production" and manifest.get("promotion_pr") == 974:
        if source != PR974_SOURCE or manifest.get("base_sha") != PR974_BASE:
            raise ExecutionError("PR #974 reviewed source/base differs")
        return PR974_MERGE
    return source


class Aws:
    """CLI adapter: no shell, no credentials in arguments, no raw error echo."""

    def __call__(
        self, service: str, action: str, request: dict[str, Any]
    ) -> dict[str, Any]:
        allowed = {
            "sts": {"get-caller-identity"},
            "ecr": {"describe-images"},
            "rds": {"describe-db-snapshots"},
            "ecs": {
                "describe-services",
                "describe-clusters",
                "list-tasks",
                "describe-tasks",
                "describe-container-instances",
                "describe-task-definition",
                "register-task-definition",
                "create-service",
                "update-service",
                "run-task",
            },
            "elbv2": {"describe-target-health"},
            "logs": {"get-log-events"},
        }
        if action not in allowed.get(service, set()):
            raise ExecutionError(
                "AWS action is outside the application executor boundary"
            )
        result = subprocess.run(
            [
                "aws",
                service,
                action,
                "--region",
                REGION,
                "--output",
                "json",
                "--no-cli-pager",
                "--cli-input-json",
                json.dumps(request),
            ],
            env={**os.environ, "AWS_MAX_ATTEMPTS": "1"},
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if result.returncode:
            raise ExecutionError(
                f"AWS {service}/{action} failed; inspect the private journal before retry"
            )
        return json.loads(result.stdout or "{}")


class Executor:
    def __init__(
        self,
        manifest: dict[str, Any],
        *,
        aws: Callable,
        authorize: Callable[[], None],
        journal: Path,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.manifest = manifest
        self.scope = manifest["scope"]
        self.has_worker = self.scope == "production" and "worker_digest" in manifest
        # The worker runs the API image (python -m app.worker.loop). An explicit target
        # digest, equal to the approved API digest, rolls it forward; without the field
        # the worker is restored byte-for-byte as before.
        self.worker_rollout = self.has_worker and "worker_target_digest" in manifest
        if self.worker_rollout and (
            manifest["worker_target_digest"] != manifest["application"]["api_digest"]
        ):
            raise ExecutionError("Worker target must be the approved API image digest")
        self.worker_definition_request: dict[str, Any] | None = None
        self.migration_command: list[str] | None = None
        self.plan = render(manifest["application"], scope=self.scope)
        self.cluster = "fieldzilla-" + self.scope
        self.instance = manifest.get("container_instance_arn", "")
        if not re.fullmatch(
            rf"arn:aws:ecs:{REGION}:{ACCOUNT}:container-instance/{self.cluster}/[0-9a-f]{{32}}",
            self.instance,
        ):
            raise ExecutionError("The exact target container instance must be approved")
        self.aws = aws
        self.authorize = authorize
        self.sleep = sleep
        self.journal = journal
        # O_EXCL prevents an ambiguous partial execution from being replayed.
        self.stream = journal.open("x", encoding="utf-8")
        os.chmod(journal, 0o600)
        self.digest = hashlib.sha256(
            json.dumps(manifest, sort_keys=True).encode()
        ).hexdigest()
        self.tasks: dict[str, str] = {}
        self.record(
            "started",
            scope=self.scope,
            source=self.plan["source_sha"],
            manifest_sha256=self.digest,
        )

    def close(self):
        self.stream.close()

    def record(self, event: str, **fields):
        self.stream.write(json.dumps({"event": event, **fields}) + "\n")
        self.stream.flush()
        os.fsync(self.stream.fileno())

    def mutate(self, action: str, request: dict[str, Any]) -> dict[str, Any]:
        self.authorize()
        self.record("mutation_started", action=action)
        result = self.aws("ecs", action, request)
        self.record("mutation_completed", action=action)
        return result

    def service(self, kind: str) -> dict[str, Any] | None:
        name = self.cluster + "-" + kind
        reply = self.aws(
            "ecs", "describe-services", {"cluster": self.cluster, "services": [name]}
        )
        rows = reply.get("services", [])
        if not rows:
            failures = reply.get("failures", [])
            if failures and all(f.get("reason") == "MISSING" for f in failures):
                return None
            raise ExecutionError("Service lookup failed")
        if (
            len(rows) != 1
            or reply.get("failures")
            or rows[0].get("serviceName") != name
            or rows[0].get("clusterArn", "").rsplit("/", 1)[-1] != self.cluster
            or rows[0].get("status") != "ACTIVE"
        ):
            raise ExecutionError("Unexpected service identity")
        return rows[0]

    def quiet(self):
        kinds = ("api", "admin-web", "worker") if self.has_worker else ("api", "admin-web")
        for kind in kinds:
            current = self.service(kind)
            if current and any(
                current.get(key) != 0
                for key in ("desiredCount", "runningCount", "pendingCount")
            ):
                raise ExecutionError("Target service is not stopped")
        reply = self.aws("ecs", "describe-clusters", {"clusters": [self.cluster]})
        rows = reply.get("clusters", [])
        expected = f"arn:aws:ecs:{REGION}:{ACCOUNT}:cluster/{self.cluster}"
        if (
            reply.get("failures")
            or len(rows) != 1
            or rows[0].get("clusterArn") != expected
            or rows[0].get("status") != "ACTIVE"
        ):
            raise ExecutionError("Exact target cluster readback is unavailable")
        # Counts cover standalone and service tasks, including tasks that have
        # not started yet. This is an observation, not an atomic writer fence;
        # the governed execution lane must separately exclude other writers.
        for key in ("runningTasksCount", "pendingTasksCount"):
            count = rows[0].get(key)
            if type(count) is not int or count != 0:
                raise ExecutionError("A target-cluster task can still write")

    def build_worker_definition(self) -> dict[str, Any]:
        """Derive the new worker definition from the exact prior one; only the image changes.

        Everything else (environment, secrets, command, roles, ports) is carried over, so
        reviewed runtime configuration is preserved. A prior definition that does not match
        the expected worker shape is refused before any approval is consumed.
        """

        prior = self.manifest["prior_tasks"]["worker"]
        reply = self.aws("ecs", "describe-task-definition", {"taskDefinition": prior})
        current = reply.get("taskDefinition")
        api = self.plan["task_definitions"][0]
        if (
            reply.get("failures")
            or not isinstance(current, dict)
            or current.get("taskDefinitionArn") != prior
            or current.get("family") != self.cluster + "-worker"
            or current.get("status") != "ACTIVE"
            or current.get("networkMode") != "bridge"
            or current.get("executionRoleArn") != api["executionRoleArn"]
            or current.get("taskRoleArn") != api["taskRoleArn"]
            or len(current.get("containerDefinitions", [])) != 1
        ):
            raise ExecutionError("Prior worker definition differs from the reviewed shape")
        container = current["containerDefinitions"][0]
        if (
            container.get("name") != "worker"
            or container.get("command") != ["python", "-m", "app.worker.loop"]
            or not str(container.get("image", "")).startswith(REGISTRY + "/api@sha256:")
            or container.get("portMappings")
            or container.get("privileged")
        ):
            raise ExecutionError("Prior worker container differs from the reviewed shape")
        definition = copy.deepcopy(current)
        for field in WORKER_READ_ONLY_FIELDS:
            definition.pop(field, None)
        container = definition["containerDefinitions"][0]
        container["image"] = REGISTRY + "/api@" + self.manifest["worker_target_digest"]
        options = container.get("logConfiguration", {}).get("options")
        if isinstance(options, dict):
            options["awslogs-stream-prefix"] = self.plan["source_sha"]
        definition["tags"] = [
            {"key": "environment", "value": "production"},
            {"key": "source-sha", "value": self.plan["source_sha"]},
        ]
        return definition

    def preflight(self):
        if self.scope == "production":
            database = self.manifest.get("database")
            if not isinstance(database, dict):
                raise ExecutionError("Reviewed database transition is unavailable")
            before, after = database.get("before"), database.get("after")
            if (not isinstance(before, list) or not isinstance(after, list)
                    or not before or not after
                    or any(not isinstance(row, str) or not re.fullmatch(r"[0-9]{8}_[0-9]{4}", row)
                           for row in [*before, *after])
                    or len(set(before)) != len(before)
                    or len(set(after)) != len(after)):
                raise ExecutionError("Reviewed database revisions are malformed")
            if before == after:
                self.migration_command = ["alembic", "current"]
            else:
                added, removed = set(after) - set(before), set(before) - set(after)
                if (len(added) != 1 or len(removed) != 1
                        or len(before) != len(after)):
                    raise ExecutionError("Reviewed database transition is not one exact revision")
                target = next(iter(added))
                self.migration_command = ["alembic", "upgrade", target]
        identity = self.aws("sts", "get-caller-identity", {})
        role = (
            "SynergieFieldzillaProduction"
            + ("Rehearsal" if self.scope.endswith("rehearsal") else "")
            + "ApplicationDeploy"
        )
        pattern = rf"arn:aws:sts::{ACCOUNT}:assumed-role/{role}/[^/]+"
        if identity.get("Account") != ACCOUNT or not re.fullmatch(
            pattern, identity.get("Arn", "")
        ):
            raise ExecutionError(
                "Execution identity is not the exact scoped deployment role"
            )
        for kind in ("api", "admin-web"):
            reply = self.aws(
                "ecr",
                "describe-images",
                {
                    "repositoryName": "synergie/fieldzilla/production/" + kind,
                    "imageIds": [{"imageTag": registry_source_tag(self.manifest)}],
                },
            )
            rows = reply.get("imageDetails", [])
            if (
                len(rows) != 1
                or rows[0].get("imageDigest")
                != self.manifest["application"][kind + "_digest"]
            ):
                raise ExecutionError("Registry source tag/digest differs")
        if self.scope == "production":
            snapshot = self.aws(
                "rds",
                "describe-db-snapshots",
                {
                    "DBSnapshotIdentifier": self.manifest["snapshot_id"],
                },
            ).get("DBSnapshots", [])
            if (
                len(snapshot) != 1
                or snapshot[0].get("Status") != "available"
                or snapshot[0].get("SnapshotType") != "manual"
                or snapshot[0].get("Encrypted") is not True
                or snapshot[0].get("DBInstanceIdentifier") != "fieldzilla-production"
            ):
                raise ExecutionError(
                    "Exact encrypted manual production snapshot is not Available"
                )
        if set(self.manifest["prior_tasks"]) != (
            {"api", "admin-web", "worker"}
            if self.has_worker
            else {"api", "admin-web"}
        ):
            raise ExecutionError("Every exact prior service state must be recorded")
        for request in self.plan["service_preparation"]:
            kind = request["serviceName"].removeprefix(self.cluster + "-")
            current = self.service(kind)
            expected = self.manifest["prior_tasks"][kind]
            if current is None:
                if expected is not None:
                    raise ExecutionError("Expected prior service is missing")
            elif (
                current.get("taskDefinition") != expected
                or current.get("loadBalancers") != request["loadBalancers"]
            ):
                raise ExecutionError("Prior service identity or target group changed")
        if self.has_worker:
            worker = self.service("worker")
            if (
                worker is None
                or worker.get("taskDefinition") != self.manifest["prior_tasks"]["worker"]
                or worker.get("loadBalancers") != []
                or any(worker.get(key) != value for key, value in (
                    ("desiredCount", 1), ("runningCount", 1), ("pendingCount", 0)
                ))
            ):
                raise ExecutionError("Exact prior worker identity changed")
            cluster = self.aws("ecs", "describe-clusters", {"clusters": [self.cluster]})
            clusters = cluster.get("clusters", [])
            if (cluster.get("failures") or len(clusters) != 1
                    or clusters[0].get("clusterArn") != f"arn:aws:ecs:{REGION}:{ACCOUNT}:cluster/{self.cluster}"
                    or clusters[0].get("runningTasksCount") != 3
                    or clusters[0].get("pendingTasksCount") != 0):
                raise ExecutionError("Production cluster writer count differs")
            # Reject an unexpected fourth task before stopping any service.
            listing = self.aws("ecs", "list-tasks", {
                "cluster": self.cluster, "containerInstance": self.instance,
                "desiredStatus": "RUNNING",
            })
            arns = listing.get("taskArns", [])
            if listing.get("nextToken") or len(arns) != 3:
                raise ExecutionError("Production writer set differs from three services")
            tasks = self.aws("ecs", "describe-tasks", {
                "cluster": self.cluster, "tasks": arns,
            })
            expected_groups = {"service:" + self.cluster + "-" + kind
                               for kind in ("api", "admin-web", "worker")}
            rows = tasks.get("tasks", [])
            if (tasks.get("failures") or len(rows) != 3
                    or {row.get("group") for row in rows} != expected_groups
                    or any(row.get("containerInstanceArn") != self.instance
                           or row.get("lastStatus") != "RUNNING" for row in rows)):
                raise ExecutionError("Production task identity differs")
            worker_task = next(row for row in rows if row["group"].endswith("-worker"))
            containers = worker_task.get("containers", [])
            if (worker_task.get("taskDefinitionArn") != self.manifest["prior_tasks"]["worker"]
                    or len(containers) != 1 or containers[0].get("name") != "worker"
                    or containers[0].get("imageDigest") != self.manifest["worker_digest"]):
                raise ExecutionError("Prior worker image differs")
            if self.worker_rollout:
                # Read-only; validates the prior definition before approval is consumed.
                self.worker_definition_request = self.build_worker_definition()
        else:
            self.quiet()

    def stop_writers(self):
        if not self.has_worker:
            raise ExecutionError("Only production has a live writer fence")
        # Frontends stop producing new outbox work while Worker drains.
        for kind in ("api", "admin-web"):
            current = self.service(kind)
            if current is None or current.get("taskDefinition") != self.manifest["prior_tasks"][kind]:
                raise ExecutionError("Writer changed before maintenance stop")
            self.mutate("update-service", {
                "cluster": self.cluster, "service": self.cluster + "-" + kind,
                "desiredCount": 0,
            })
            self.record("writer_stop_requested", kind=kind)
        for _ in range(120):
            if all(
                (row := self.service(kind)) is not None
                and all(row.get(key) == 0 for key in ("desiredCount", "runningCount", "pendingCount"))
                for kind in ("api", "admin-web")
            ):
                break
            self.sleep(5)
        else:
            raise ExecutionError("Frontend drain timed out; reviewed recovery required")
        self.record("frontends_stopped")
        self.attest_queue("before")
        current = self.service("worker")
        if (current is None or current.get("taskDefinition") != self.manifest["prior_tasks"]["worker"]
                or current.get("desiredCount") != 1 or current.get("runningCount") != 1):
            raise ExecutionError("Worker changed before maintenance stop")
        self.mutate("update-service", {
            "cluster": self.cluster, "service": self.cluster + "-worker",
            "desiredCount": 0,
        })
        self.record("writer_stop_requested", kind="worker")
        for _ in range(120):
            try:
                self.quiet()
                self.record("writer_fence_verified")
                break
            except ExecutionError as error:
                if str(error) not in {"Target service is not stopped", "A target-cluster task can still write"}:
                    raise
            self.sleep(5)
        else:
            raise ExecutionError("Writer fence timed out; keep services stopped for reviewed recovery")
        self.attest_queue("after")
        self.quiet()

    def prepare(self):
        self.preflight()
        for definition in self.plan["task_definitions"]:
            kind = definition["containerDefinitions"][0]["name"]
            arn = (
                self.mutate("register-task-definition", definition)
                .get("taskDefinition", {})
                .get("taskDefinitionArn", "")
            )
            if not re.fullmatch(
                rf"arn:aws:ecs:{REGION}:{ACCOUNT}:task-definition/{self.cluster}-{kind}:\d+",
                arn,
            ):
                raise ExecutionError(
                    "Registered task identity differs; stop for manual inspection"
                )
            self.tasks[kind] = arn
            self.record("task_registered", kind=kind, arn=arn)
        if self.worker_rollout:
            if self.worker_definition_request is None:
                raise ExecutionError("Worker definition was not validated in preflight")
            arn = (
                self.mutate("register-task-definition", self.worker_definition_request)
                .get("taskDefinition", {})
                .get("taskDefinitionArn", "")
            )
            if not re.fullmatch(
                rf"arn:aws:ecs:{REGION}:{ACCOUNT}:task-definition/{self.cluster}-worker:\d+",
                arn,
            ) or arn == self.manifest["prior_tasks"]["worker"]:
                raise ExecutionError(
                    "Registered worker identity differs; stop for manual inspection"
                )
            self.tasks["worker"] = arn
            self.record("task_registered", kind="worker", arn=arn)
        if self.has_worker:
            self.stop_writers()
        for request in self.plan["service_preparation"]:
            kind = request["serviceName"].removeprefix(self.cluster + "-")
            current = self.service(kind)
            expected = self.manifest["prior_tasks"].get(kind)
            if current is not None:
                if (
                    current.get("taskDefinition") != expected
                    or current.get("loadBalancers") != request["loadBalancers"]
                ):
                    raise ExecutionError(
                        "Prior service task or target-group binding differs"
                    )
                self.mutate(
                    "update-service",
                    {
                        "cluster": self.cluster,
                        "service": request["serviceName"],
                        "taskDefinition": self.tasks[kind],
                        "desiredCount": 0,
                    },
                )
            else:
                if expected is not None:
                    raise ExecutionError("Expected prior service is missing")
                self.mutate(
                    "create-service",
                    {
                        **request,
                        "taskDefinition": self.tasks[kind],
                        "clientToken": hashlib.sha256(
                            (self.digest + kind).encode()
                        ).hexdigest()[:36],
                    },
                )
        self.quiet()

    def task(
        self, kind: str, *, command: list[str] | None = None, phase: str = "migration",
        task_definition: str | None = None, expected_digest: str | None = None,
    ) -> dict[str, Any]:
        definition = task_definition or self.tasks[kind]
        digest = expected_digest or self.manifest["application"]["api_digest"]
        request: dict[str, Any] = {
            "cluster": self.cluster,
            "taskDefinition": definition,
            "count": 1,
            "launchType": "EC2",
            "clientToken": self.digest[:32] + phase,
        }
        if command is not None:
            request["overrides"] = {
                "containerOverrides": [{"name": kind, "command": command}]
            }
        self.record("task_launch_requested", kind=kind, phase=phase)
        reply = self.mutate("run-task", request)
        rows = reply.get("tasks", [])
        if reply.get("failures") or len(rows) != 1:
            raise ExecutionError("Task did not start; inspect journal without replay")
        arn = rows[0].get("taskArn", "")
        if not re.fullmatch(
            rf"arn:aws:ecs:{REGION}:{ACCOUNT}:task/{self.cluster}/[0-9a-f]+", arn
        ):
            raise ExecutionError("Task ARN differs")
        self.record("task_started", kind=kind, arn=arn)
        for _ in range(120):
            reply = self.aws(
                "ecs", "describe-tasks", {"cluster": self.cluster, "tasks": [arn]}
            )
            tasks = reply.get("tasks", [])
            if reply.get("failures") or len(tasks) != 1:
                raise ExecutionError("Task readback unavailable")
            row = tasks[0]
            if row.get("lastStatus") == "STOPPED":
                containers = row.get("containers", [])
                if (
                    len(containers) != 1
                    or containers[0].get("exitCode") != 0
                    or row.get("taskDefinitionArn") != definition
                    or containers[0].get("imageDigest") != digest
                ):
                    raise ExecutionError(
                        "Task failed; no automatic migration retry or database rollback"
                    )
                self.record("task_succeeded", arn=arn)
                return row
            self.sleep(5)
        raise ExecutionError(
            "Task outcome unresolved; hold writes and inspect, never replay blindly"
        )

    def attest_queue_pre_stop(self):
        """Check aggregate outbox counts before changing any live service."""
        if not self.has_worker or self.manifest.get("promotion_pr") not in {893, 915, 923, 929, 938}:
            raise ExecutionError("Pre-stop queue proof is limited to reviewed production releases")
        prior = self.manifest["prior_tasks"]["worker"]
        reply = self.aws("ecs", "describe-task-definition", {"taskDefinition": prior})
        definition = reply.get("taskDefinition", {})
        containers = definition.get("containerDefinitions", [])
        if definition.get("taskDefinitionArn") != prior or len(containers) != 1:
            raise ExecutionError("Prior Worker task definition differs")
        container = containers[0]
        image = container.get("image", "")
        logs = container.get("logConfiguration", {})
        options = logs.get("options", {})
        prefix = options.get("awslogs-stream-prefix", "")
        if (container.get("name") != "worker"
                or not re.fullmatch(re.escape(REGISTRY + "/api@") + r"sha256:[0-9a-f]{64}", image)
                or image.split("@", 1)[1] != self.manifest["worker_digest"]
                or container.get("portMappings") != []
                or logs.get("logDriver") != "awslogs"
                or options.get("awslogs-group") != "/synergie/fieldzilla/production/worker"
                or options.get("awslogs-region") != REGION
                or not re.fullmatch(r"[0-9a-f]{40}", prefix)):
            raise ExecutionError("Prior Worker image, port or log identity differs")
        self.attest_queue(
            "pre-stop", task_definition=prior, expected_digest=self.manifest["worker_digest"],
            log_prefix=prefix,
        )
        # The one-off task must leave the cluster before the three-writer fence
        # is revalidated. ECS task counts can lag its STOPPED readback briefly.
        for _ in range(12):
            reply = self.aws("ecs", "describe-clusters", {"clusters": [self.cluster]})
            rows = reply.get("clusters", [])
            if (not reply.get("failures") and len(rows) == 1
                    and rows[0].get("clusterArn") == f"arn:aws:ecs:{REGION}:{ACCOUNT}:cluster/{self.cluster}"
                    and rows[0].get("runningTasksCount") == 3
                    and rows[0].get("pendingTasksCount") == 0):
                break
            self.sleep(5)
        else:
            raise ExecutionError("Pre-stop queue probe did not leave the writer cluster")

    def attest_queue(
        self, phase: str, *, task_definition: str | None = None,
        expected_digest: str | None = None, log_prefix: str | None = None,
    ):
        if not self.has_worker or phase not in {"pre-stop", "before", "after"}:
            raise ExecutionError("Unknown queue attestation phase")
        kind = "worker" if phase == "pre-stop" else "api"
        row = self.task(
            kind, command=["python", "-c", QUEUE_ATTESTATION], phase="queue-" + phase,
            task_definition=task_definition, expected_digest=expected_digest,
        )
        task_id = row["taskArn"].rsplit("/", 1)[-1]
        request = {
            "logGroupName": "/synergie/fieldzilla/production/" + kind,
            "logStreamName": (log_prefix or self.plan["source_sha"]) + "/" + kind + "/" + task_id,
            "startFromHead": True,
        }
        observed = []
        for _ in range(12):
            reply = self.aws("logs", "get-log-events", request)
            for event in reply.get("events", []):
                message = event.get("message", "")
                if message.startswith("FZ_QUEUE_ATTESTATION="):
                    observed.append(json.loads(message.split("=", 1)[1]))
            token = reply.get("nextForwardToken")
            if not token or request.get("nextToken") == token:
                break
            request["nextToken"] = token
        if len(observed) != 1:
            raise ExecutionError("Queue attestation is absent or ambiguous")
        facts = observed[0]
        if (type(facts.get("tenants")) is not int or facts["tenants"] < 1
                or type(facts.get("processing")) is not int or facts["processing"] != 0
                or type(facts.get("due")) is not int or facts["due"] < 0
                or (phase in {"pre-stop", "before"} and facts["due"] != 0)):
            raise ExecutionError("Outbox is not safely drained; keep writes fenced")
        self.record("queue_attested", phase=phase, tenants=facts["tenants"],
                    processing=facts["processing"], due=facts["due"])

    def attest_database(self, phase: str):
        if phase not in {"before", "after"}:
            raise ExecutionError("Unknown database attestation phase")
        self.quiet()
        row = self.task(
            "migration",
            command=["python", "-c", DATABASE_ATTESTATION],
            phase="db-" + phase,
        )
        task_id = row["taskArn"].rsplit("/", 1)[-1]
        request = {
            "logGroupName": "/synergie/fieldzilla/" + self.scope + "/migration",
            "logStreamName": self.plan["source_sha"] + "/migration/" + task_id,
            "startFromHead": True,
        }
        observed = []
        for _ in range(12):
            reply = self.aws("logs", "get-log-events", request)
            for event in reply.get("events", []):
                message = event.get("message", "")
                if message.startswith("FZ_DB_ATTESTATION="):
                    observed.append(json.loads(message.split("=", 1)[1]))
            token = reply.get("nextForwardToken")
            if not token or request.get("nextToken") == token:
                break
            request["nextToken"] = token
        if len(observed) != 1:
            raise ExecutionError("Database attestation is absent or ambiguous")
        expected = self.manifest["database"]
        facts = observed[0]
        if (
            facts.get("database") != expected["name"]
            or facts.get("role") != expected["role"]
            or facts.get("superuser") is not False
            or facts.get("bypassrls") is not False
            or facts.get("revisions") != sorted(expected[phase])
        ):
            raise ExecutionError("Database identity, privilege or revision differs")
        self.record("database_attested", phase=phase, revisions=facts["revisions"])

    def migrate(self):
        if self.scope == "production" and self.migration_command is None:
            raise ExecutionError("Reviewed database transition is unavailable")
        self.attest_database("before")
        self.quiet()
        # The reviewed manifest selects the exact target. The task definition's
        # historical default command must not select a migration for new sources.
        self.task("migration", command=self.migration_command)
        self.attest_database("after")

    def start(self):
        self.quiet()
        for kind in ("api", "admin-web"):
            current = self.service(kind)
            if current is None or current.get("taskDefinition") != self.tasks[kind]:
                raise ExecutionError("Prepared service changed before start")
            self.mutate(
                "update-service",
                {
                    "cluster": self.cluster,
                    "service": self.cluster + "-" + kind,
                    "desiredCount": 1,
                    "taskDefinition": self.tasks[kind],
                },
            )
        # Caller must perform exact task/image/target health and authenticated
        # sync verification before traffic is eligible. Merely starting is not PASS.
        self.record("awaiting_runtime_verification")

    def restore_worker(self):
        if not self.has_worker:
            return
        current = self.service("worker")
        if (current is None
                or current.get("taskDefinition") != self.manifest["prior_tasks"]["worker"]
                or current.get("desiredCount") != 0
                or current.get("runningCount") != 0
                or current.get("pendingCount") != 0):
            raise ExecutionError("Worker changed before restoration")
        request = {
            "cluster": self.cluster,
            "service": self.cluster + "-worker",
            "desiredCount": 1,
        }
        if self.worker_rollout:
            request["taskDefinition"] = self.tasks["worker"]
        self.mutate("update-service", request)
        self.record("worker_restoration_requested", rolled_forward=self.worker_rollout)

    def running_service_tasks(self) -> list[dict[str, Any]]:
        # ECS rejects serviceName together with containerInstance. Keep the IAM
        # restriction on the approved host and identify services after readback.
        listing = self.aws("ecs", "list-tasks", {
            "cluster": self.cluster,
            "containerInstance": self.instance,
            "desiredStatus": "RUNNING",
        })
        arns = listing.get("taskArns", [])
        if listing.get("nextToken") or len(arns) != len(set(arns)):
            raise ExecutionError("Exact running task list is unavailable")
        if not arns:
            raise RuntimeNotReady("Expected service tasks are not listed yet")
        reply = self.aws("ecs", "describe-tasks", {"cluster": self.cluster, "tasks": arns})
        rows = reply.get("tasks", [])
        groups = {"service:" + self.cluster + "-" + kind for kind in
                  (("api", "admin-web", "worker") if self.has_worker else ("api", "admin-web"))}
        if (reply.get("failures") or len(rows) != len(arns)
                or {row.get("taskArn") for row in rows} != set(arns)
                or len({row.get("group") for row in rows}) != len(rows)
                or any(row.get("group") not in groups
                       or row.get("containerInstanceArn") != self.instance
                       or row.get("desiredStatus") != "RUNNING" for row in rows)):
            raise ExecutionError("Running host task identity differs")
        for row in rows:
            kind = row["group"].removeprefix("service:" + self.cluster + "-")
            definition = (
                self.tasks["worker"] if self.worker_rollout else self.manifest["prior_tasks"]["worker"]
            ) if kind == "worker" else self.tasks[kind]
            digest = (
                self.manifest["worker_target_digest"] if self.worker_rollout
                else self.manifest["worker_digest"]
            ) if kind == "worker" else self.manifest["application"][kind + "_digest"]
            if row.get("taskDefinitionArn") != definition:
                raise ExecutionError("Running host task definition differs")
            containers = row.get("containers", [])
            if containers and (len(containers) != 1
                               or containers[0].get("name") != kind
                               or (containers[0].get("imageDigest") is not None
                                   and containers[0]["imageDigest"] != digest)):
                raise ExecutionError(
                    "Restored worker identity or image differs" if kind == "worker"
                    else "Running host task image differs"
                )
            if row.get("lastStatus") == "RUNNING":
                if (len(containers) != 1 or containers[0].get("name") != kind
                        or containers[0].get("lastStatus") != "RUNNING"
                        or containers[0].get("imageDigest") != digest):
                    raise ExecutionError(
                        "Restored worker identity or image differs" if kind == "worker"
                        else "Running host task image differs"
                    )
        # ECS can list an expected task with desiredStatus RUNNING before its
        # lastStatus becomes RUNNING. Keep that startup state inside the bounded
        # runtime wait; unexpected identities and terminal states still fail.
        if any(row.get("lastStatus") in {"PROVISIONING", "PENDING", "ACTIVATING"}
               for row in rows):
            raise RuntimeNotReady("Expected service task is still starting")
        if any(row.get("lastStatus") != "RUNNING" for row in rows):
            raise ExecutionError("Running host task state differs")
        return rows

    def wait_worker(self, *, attempts: int = 120):
        if not self.has_worker or type(attempts) is not int or not 1 <= attempts <= 120:
            raise ExecutionError("Invalid worker verification request")
        name = self.cluster + "-worker"
        expected = self.tasks["worker"] if self.worker_rollout else self.manifest["prior_tasks"]["worker"]
        expected_digest = (
            self.manifest["worker_target_digest"] if self.worker_rollout else self.manifest["worker_digest"]
        )
        for attempt in range(attempts):
            current = self.service("worker")
            if current is None or current.get("taskDefinition") != expected or current.get("desiredCount") != 1:
                raise ExecutionError("Restored worker service identity differs")
            if current.get("runningCount") == 1 and current.get("pendingCount") == 0:
                deployments = current.get("deployments", [])
                if (len(deployments) != 1
                        or deployments[0].get("status") != "PRIMARY"
                        or deployments[0].get("rolloutState") != "COMPLETED"
                        or deployments[0].get("taskDefinition") != expected):
                    raise ExecutionError("Restored worker rollout is not stable")
                try:
                    matches = [row for row in self.running_service_tasks()
                               if row.get("group") == "service:" + name]
                except RuntimeNotReady:
                    if attempt + 1 < attempts:
                        self.sleep(5)
                    continue
                if len(matches) != 1:
                    raise ExecutionError("Restored worker task count differs")
                row = matches[0]
                containers = row.get("containers", [])
                if (row.get("group") != "service:" + name
                        or row.get("taskDefinitionArn") != expected
                        or row.get("containerInstanceArn") != self.instance
                        or row.get("lastStatus") != "RUNNING"
                        or len(containers) != 1
                        or containers[0].get("name") != "worker"
                        or containers[0].get("lastStatus") != "RUNNING"
                        or containers[0].get("imageDigest") != expected_digest):
                    raise ExecutionError("Restored worker identity or image differs")
                self.record("worker_verified", task=row["taskArn"], digest=containers[0]["imageDigest"])
                return {"task": row["taskArn"], "digest": containers[0]["imageDigest"]}
            if attempt + 1 < attempts:
                self.sleep(5)
        raise ExecutionError("Worker did not recover within ten minutes")

    def verify_runtime(self):
        """Read back exact stable tasks and their healthy ALB registrations.

        This is infrastructure evidence only. The caller must separately prove
        normal authentication, evidence delivery and acknowledged sync.
        """
        observed = {}
        for request in self.plan["service_preparation"]:
            kind = request["serviceName"].removeprefix(self.cluster + "-")
            current = self.service(kind)
            if (
                current is None
                or current.get("taskDefinition") != self.tasks[kind]
                or current.get("loadBalancers") != request["loadBalancers"]
                or current.get("desiredCount") != 1
            ):
                raise ExecutionError(
                    "Service changed from the exact requested definition or count"
                )
            if current.get("runningCount") != 1 or current.get("pendingCount") != 0:
                raise RuntimeNotReady("Service is still starting")
            deployments = current.get("deployments", [])
            allowed = {self.tasks[kind], self.manifest["prior_tasks"].get(kind)}
            if not deployments or any(
                row.get("taskDefinition") not in allowed
                or row.get("rolloutState") == "FAILED"
                for row in deployments
            ):
                raise ExecutionError("Failed or unexpected service deployment")
            if (
                len(deployments) != 1
                or deployments[0].get("status") != "PRIMARY"
                or deployments[0].get("rolloutState") != "COMPLETED"
            ):
                raise RuntimeNotReady("Known service rollout is still in progress")
            matches = [row for row in self.running_service_tasks()
                       if row.get("group") == "service:" + request["serviceName"]]
            if len(matches) != 1:
                raise ExecutionError("Expected exactly one service task")
            task = matches[0]
            containers = task.get("containers", [])
            if (
                not re.fullmatch(rf"arn:aws:ecs:{REGION}:{ACCOUNT}:task/{self.cluster}/[0-9a-f]+", task.get("taskArn", ""))
                or task.get("taskDefinitionArn") != self.tasks[kind]
                or task.get("group") != "service:" + request["serviceName"]
                or task.get("lastStatus") != "RUNNING"
                or task.get("desiredStatus") != "RUNNING"
                or len(containers) != 1
                or containers[0].get("name") != kind
                or containers[0].get("lastStatus") != "RUNNING"
                or containers[0].get("imageDigest")
                != self.manifest["application"][kind + "_digest"]
            ):
                raise ExecutionError("Executing task identity, state or image differs")
            instance = task.get("containerInstanceArn", "")
            prefix = (
                f"arn:aws:ecs:{REGION}:{ACCOUNT}:container-instance/{self.cluster}/"
            )
            if (
                instance != self.instance
                or not instance.startswith(prefix)
                or not re.fullmatch("[0-9a-f]+", instance[len(prefix) :])
            ):
                raise ExecutionError("Task host is outside the exact target cluster")
            hosts = self.aws(
                "ecs",
                "describe-container-instances",
                {
                    "cluster": self.cluster,
                    "containerInstances": [instance],
                },
            )
            host_rows = hosts.get("containerInstances", [])
            if (
                hosts.get("failures")
                or len(host_rows) != 1
                or host_rows[0].get("containerInstanceArn") != instance
                or host_rows[0].get("status") != "ACTIVE"
                or host_rows[0].get("agentConnected") is not True
                or not re.fullmatch(
                    r"i-[0-9a-f]+", host_rows[0].get("ec2InstanceId", "")
                )
            ):
                raise ExecutionError("Exact service host cannot be verified")
            bindings = containers[0].get("networkBindings", [])
            expected_port = request["loadBalancers"][0]["containerPort"]
            if (
                len(bindings) != 1
                or bindings[0].get("containerPort") != expected_port
                or bindings[0].get("hostPort") != expected_port
                or bindings[0].get("protocol") != "tcp"
            ):
                raise ExecutionError(
                    "Task port differs from the reviewed bridge-mode binding"
                )
            target = {"Id": host_rows[0]["ec2InstanceId"], "Port": expected_port}
            health = self.aws(
                "elbv2",
                "describe-target-health",
                {
                    "TargetGroupArn": request["loadBalancers"][0]["targetGroupArn"],
                },
            ).get("TargetHealthDescriptions", [])
            if not health:
                raise RuntimeNotReady("Executing service target is not registered yet")
            if len(health) != 1 or health[0].get("Target") != target:
                raise ExecutionError(
                    "Target registration differs from the executing task"
                )
            state = health[0].get("TargetHealth", {}).get("State")
            if state in {"initial", "unhealthy"}:
                raise RuntimeNotReady("Exact service target has not become healthy")
            if state != "healthy":
                raise ExecutionError("Exact service target is in an unexpected state")
            observed[kind] = {"task": task["taskArn"], "digest": containers[0]["imageDigest"]}
        self.record(
            "runtime_artifacts_verified",
            services=observed,
            acceptance="authenticated application smoke still required",
        )
        return observed

    def wait_runtime(self, *, attempts: int = 120):
        """Wait only for expected startup states; identity drift fails immediately."""
        if type(attempts) is not int or not 1 <= attempts <= 120:
            raise ExecutionError(
                "Runtime wait must stay within the bounded ten-minute window"
            )
        for attempt in range(attempts):
            try:
                return self.verify_runtime()
            except RuntimeNotReady:
                if attempt + 1 < attempts:
                    self.sleep(5)
        self.record("runtime_wait_timed_out")
        raise ExecutionError(
            "Runtime did not become healthy; reviewed recovery is required"
        )

    def hold_for_recovery(self):
        # No database operation or automatic previous-image rollback. Accepted
        # writes, receipts, evidence and encryption keys remain in place.
        for kind in (("api", "admin-web", "worker") if self.has_worker else ("api", "admin-web")):
            current = self.service(kind)
            if current is not None:
                if current.get("taskDefinition") not in {
                    self.tasks.get(kind),
                    self.manifest["prior_tasks"].get(kind),
                }:
                    raise ExecutionError(
                        "Recovery target changed; stop before scaling an unexpected task"
                    )
                self.mutate(
                    "update-service",
                    {
                        "cluster": self.cluster,
                        "service": self.cluster + "-" + kind,
                        "desiredCount": 0,
                    },
                )
        self.record("recovery_requested", database="preserved; no restore or downgrade")


WORKER_READ_ONLY_FIELDS = (
    "taskDefinitionArn", "revision", "status", "requiresAttributes", "compatibilities",
    "registeredAt", "registeredBy", "deregisteredAt",
)


# The one-off attestor emits metadata only. Exceptions deliberately omit URLs,
# credentials and SQL details from shared logs. No secret values leave ECS.
DATABASE_ATTESTATION = r"""
import asyncio, json, os, sys
async def main():
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine
    engine = create_async_engine(os.environ["APP_DATABASE_URL"])
    try:
        async with engine.connect() as connection:
            row = (await connection.execute(text("SELECT current_database(), current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname=current_user"))).one()
            exists = (await connection.execute(text("SELECT to_regclass('public.alembic_version') IS NOT NULL"))).scalar_one()
            versions = sorted((await connection.execute(text("SELECT version_num FROM public.alembic_version"))).scalars()) if exists else []
            print("FZ_DB_ATTESTATION=" + json.dumps({"database": row[0], "role": row[1], "superuser": row[2], "bypassrls": row[3], "revisions": versions}), flush=True)
    finally:
        await engine.dispose()
try:
    asyncio.run(main())
except Exception:
    print("FZ_DB_ATTESTATION_FAILED", flush=True)
    sys.exit(1)
"""


# Runs from the exact digest-pinned API task with its existing runtime role.
# The same tenant discovery and RLS context are used by the production worker.
# Only aggregate counts leave the task; no event, tenant or payload is logged.
QUEUE_ATTESTATION = r"""
import asyncio, json, sys
from sqlalchemy import select, text
from app.core.database import session_factory
from app.core.tenant_context import set_database_tenant_context
from app.modules.tenants.models import Tenant
async def main():
    async with session_factory() as session:
        tenants = list(await session.scalars(select(Tenant.id).order_by(Tenant.id)))
    processing = due = 0
    for tenant_id in tenants:
        async with session_factory() as session:
            await set_database_tenant_context(session, tenant_id)
            row = (await session.execute(text('''
                SELECT count(*) FILTER (WHERE status = 'processing'),
                       count(*) FILTER (WHERE status = 'pending' AND next_attempt_at <= now())
                  FROM outbox_events WHERE tenant_id = :tenant
            '''), {"tenant": tenant_id})).one()
            processing += row[0]
            due += row[1]
    print("FZ_QUEUE_ATTESTATION=" + json.dumps({"tenants": len(tenants), "processing": processing, "due": due}), flush=True)
try:
    asyncio.run(main())
except Exception:
    print("FZ_QUEUE_ATTESTATION_FAILED", flush=True)
    sys.exit(1)
"""
