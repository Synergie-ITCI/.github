"""Bounded FieldZilla ECS release target for the shared Synergie release gate.

Only Admin or API is selected by the registered application name. AWS IAM must
independently restrict the same service, task family and ECR repositories.
"""

import hashlib
import json
import os
import re
import time
import urllib.request


from fieldzilla_migration import SNAPSHOT_PREFIX, STAGING_SNAPSHOT_PREFIX, MigrationError, Migrator

ACCOUNT = "918870682888"
REGION = "ap-south-1"
SHA = re.compile(r"[0-9a-f]{40}\Z")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
COMPONENTS = {
    "fieldzilla-admin": {"service": "admin-web", "container": "admin-web"},
    "fieldzilla-api": {"service": "api", "container": "api"},
}
# Services that run the same image as a component and must move with it. Staging
# only: the production worker is released separately and is not touched here.
COMPANIONS = {("staging", "fieldzilla-api"): {"service": "worker", "container": "worker",
                                             "family": "fieldzilla-staging-worker"}}
COMPANION_STABLE_CHECKS = 12  # no load balancer: the same task must keep running for a minute


class EcsReleaseError(RuntimeError):
    pass


class Target:
    asks_only_about_changes = True  # asking runs a task; skip it when no revision was added
    reuses_artifact = True  # an immutable SHA tag cannot be pushed twice

    def __init__(self, environment, application, clients):
        if environment not in ("staging", "production") or application not in COMPONENTS:
            raise EcsReleaseError("unregistered ECS release target")
        self.environment, self.application = environment, application
        self.ecs, self.ecr, self.elb, self.sts = clients
        self.component = COMPONENTS[application]
        self.cluster = "fieldzilla" if environment == "staging" else "fieldzilla-production"
        self.service = self.component["service"] if environment == "staging" else f"fieldzilla-production-{self.component['service']}"
        self.family = f"fieldzilla-{environment}-{self.component['service']}"
        self.repository = f"synergie/fieldzilla/{environment}/{self.component['service']}"
        self.source_repository = f"synergie/fieldzilla/staging/{self.component['service']}"
        self.report, self.backup_object = "", "not taken"
        self.snapshot = None
        self.expected = None
        self.artifact = None
        self.migrations = []
        self.migrator = None  # set only for the one component that owns a database
        self.ledger = None  # what governed releases applied to the real staging database
        self.schema = []  # revisions the real staging database still needs
        self.companion = COMPANIONS.get((environment, application))
        self.companion_task = None  # what the companion ran before this release
        self.companion_moved = False

    def _service(self):
        response = self.ecs.describe_services(cluster=self.cluster, services=[self.service])
        services = response.get("services", [])
        if response.get("failures") or len(services) != 1:
            raise EcsReleaseError("expected ECS service is unavailable")
        service = services[0]
        if (service.get("status") != "ACTIVE" or service.get("serviceName") != self.service
                or service.get("clusterArn", "").split("/")[-1] != self.cluster
                or len(service.get("loadBalancers", [])) != 1):
            raise EcsReleaseError("ECS service or load balancer differs from registered target")
        return service

    def _task(self, arn):
        if not arn.startswith(f"arn:aws:ecs:{REGION}:{ACCOUNT}:task-definition/{self.family}:"):
            raise EcsReleaseError("task definition is outside registered family")
        response = self.ecs.describe_task_definition(taskDefinition=arn, include=["TAGS"])
        task = response["taskDefinition"]
        containers = task.get("containerDefinitions", [])
        if len(containers) != 1 or containers[0].get("name") != self.component["container"]:
            raise EcsReleaseError("unexpected task container layout")
        return task

    def _companion_service(self):
        name = self.companion["service"]
        response = self.ecs.describe_services(cluster=self.cluster, services=[name])
        services = response.get("services", [])
        if response.get("failures") or len(services) != 1:
            raise EcsReleaseError("companion ECS service is unavailable")
        service = services[0]
        if (service.get("status") != "ACTIVE" or service.get("serviceName") != name
                or service.get("clusterArn", "").split("/")[-1] != self.cluster
                or service.get("loadBalancers") or service.get("desiredCount") != 1):
            raise EcsReleaseError("companion ECS service differs from registered target")
        return service

    def _companion_definition(self, arn):
        prefix = f"arn:aws:ecs:{REGION}:{ACCOUNT}:task-definition/{self.companion['family']}:"
        if not arn.startswith(prefix):
            raise EcsReleaseError("companion task definition is outside registered family")
        task = self.ecs.describe_task_definition(taskDefinition=arn, include=["TAGS"])["taskDefinition"]
        containers = task.get("containerDefinitions", [])
        if len(containers) != 1 or containers[0].get("name") != self.companion["container"]:
            raise EcsReleaseError("unexpected companion container layout")
        return task

    def _companion_running(self, arn):
        """The single running companion task on this definition, or None."""
        service = self._companion_service()
        if (service.get("taskDefinition") != arn or service.get("runningCount") != 1
                or service.get("pendingCount") != 0 or len(service.get("deployments", [])) != 1):
            return None
        tasks = self.ecs.list_tasks(cluster=self.cluster, serviceName=self.companion["service"],
                                    desiredStatus="RUNNING").get("taskArns", [])
        if len(tasks) != 1:
            return None
        observed = self.ecs.describe_tasks(cluster=self.cluster, tasks=tasks).get("tasks", [])
        if len(observed) != 1 or observed[0].get("taskDefinitionArn") != arn:
            return None
        return tasks[0]

    def _wait_for_companion(self, arn):
        seen, count = None, 0
        for _ in range(120):
            task = self._companion_running(arn)
            count = count + 1 if task and task == seen else int(bool(task))
            seen = task
            if count >= COMPANION_STABLE_CHECKS:
                return
            time.sleep(5)
        raise EcsReleaseError("companion service did not stay running")

    def _image(self, repository, digest):
        if not DIGEST.fullmatch(digest):
            raise EcsReleaseError("invalid ECR digest")
        details = self.ecr.describe_images(repositoryName=repository, imageIds=[{"imageDigest": digest}])
        images = details.get("imageDetails", [])
        if len(images) != 1 or images[0].get("imageDigest") != digest:
            raise EcsReleaseError("immutable ECR image is unavailable")
        if images[0].get("imageManifestMediaType") != "application/vnd.oci.image.manifest.v1+json":
            raise EcsReleaseError("ECR image is not the expected single-platform manifest")
        return images[0]

    def _identity(self):
        service = self._service()
        task = self._task(service["taskDefinition"])
        image = task["containerDefinitions"][0]["image"]
        registry = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/"
        repositories = (self.repository, self.source_repository)
        matched = [name for name in repositories if image.startswith(f"{registry}{name}@")]
        if not matched:
            raise EcsReleaseError("live task image is outside registered ECR repositories")
        repository = matched[0]
        digest = image[len(f"{registry}{repository}@"):]
        details = self._image(repository, digest)
        tags = [tag for tag in details.get("imageTags", []) if SHA.fullmatch(tag)]
        if len(tags) != 1:
            raise EcsReleaseError("live image has no unique source SHA tag")
        return tags[0], digest, repository, service, task

    def preflight(self):
        if self.sts.get_caller_identity()["Account"] != ACCOUNT:
            raise EcsReleaseError("wrong AWS account")
        for name in {self.repository, self.source_repository}:
            repository = self.ecr.describe_repositories(repositoryNames=[name])["repositories"][0]
            if repository.get("imageTagMutability") != "IMMUTABLE":
                raise EcsReleaseError("ECR repository permits tag overwrite")
        _, _, _, service, _ = self._identity()
        config = service.get("deploymentConfiguration", {})
        if (service.get("desiredCount") != 1 or service.get("runningCount") != 1
                or service.get("pendingCount") != 0 or len(service.get("deployments", [])) != 1
                or config.get("minimumHealthyPercent") != 100
                or config.get("maximumPercent") != 200):
            raise EcsReleaseError("ECS overlap or stable baseline is not established")
        if self.companion:
            companion = self._companion_service()
            self._companion_definition(companion["taskDefinition"])
            if not self._companion_running(companion["taskDefinition"]):
                raise EcsReleaseError("companion service is not stable")

    def live(self):
        return self._identity()[0]

    def rollback_artifact_digest(self):
        """The immutable ECR digest of the task currently serving traffic."""
        return self._identity()[1].removeprefix("sha256:")

    def store(self, sha, digest, path):
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise EcsReleaseError("candidate manifest digest changed")
        manifest = json.loads(raw)
        if (manifest.get("source_sha") != sha or manifest.get("application") != self.application
                or manifest.get("repository") != self.source_repository):
            raise EcsReleaseError("candidate manifest scope mismatch")
        image = self._image(self.source_repository, manifest["image_digest"])
        if sha not in image.get("imageTags", []):
            raise EcsReleaseError("image tag does not bind exact source SHA")
        self.artifact = manifest

    def fetch(self, sha, digest):
        response = self.ecr.describe_images(repositoryName=self.source_repository,
                                            imageIds=[{"imageTag": sha}])
        details = response.get("imageDetails", [])
        if len(details) != 1:
            raise EcsReleaseError("staged candidate image missing")
        manifest = {"application": self.application, "source_sha": sha,
                    "repository": self.source_repository,
                    "image_digest": details[0]["imageDigest"]}
        raw = (json.dumps(manifest, sort_keys=True, separators=(",", ":")) + "\n").encode()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise EcsReleaseError("ECR image differs from signed staging artifact")
        self.artifact = manifest

    def data_base(self, previous):
        """The commit pending migrations are measured from: what production runs.

        Staging keeps no faithful copy of the production schema, so its rehearsal
        starts from the production revision in a database of its own.
        """
        if self.environment != "staging" or not self.migrator:
            return previous
        return Target("production", self.application,
                      (self.ecs, self.ecr, self.elb, self.sts)).live()

    def _staging_plan(self):
        parents = {name: entry["down"] for name, entry in self.ledger.applied().items()}
        return self.migrator.run("staging-plan", self._candidate_image(), self.artifact["source_sha"], [],
                                 [("FZ_LEDGER", json.dumps(parents, sort_keys=True))])

    def plan_schema(self, files, required):
        """What the real staging database still needs for this image. Reads only.

        files maps every revision of the released source to its description;
        required names the revisions this release adds, none of which may be skipped.
        """
        if self.environment != "staging" or not self.migrator:
            return []
        if not self.ledger:
            raise EcsReleaseError("no schema record is registered for the staging database")
        facts = self._staging_plan()
        changed = sorted(name for name, entry in self.ledger.applied().items()
                         if name in facts["applied"] and name in files and files[name]["sha256"] != entry["sha256"])
        if changed:
            raise EcsReleaseError("staging applied a different version of: " + ", ".join(changed))
        skipped = sorted(set(required) - set(facts["applied"]) - set(facts["pending"]))
        if skipped:
            raise EcsReleaseError("these revisions do not extend the staging database: " + ", ".join(skipped))
        unsafe = sorted(name for name in facts["pending"] if name not in files or not files[name]["runnable"])
        if unsafe:
            raise EcsReleaseError("staging cannot run these migrations safely: " + ", ".join(unsafe))
        self.schema = [{key: files[name][key] for key in ("name", "sha256", "down")} for name in facts["pending"]]
        return self.schema

    def _upgrade_staging(self, sha):
        """Advance the real staging database. The service is untouched unless this succeeds."""
        names = [item["name"] for item in self.schema]
        entry = self.ledger.begin(sha, self.schema, self.backup_object)
        try:
            facts = self.migrator.run("staging-upgrade", self._candidate_image(), sha, names)
        except MigrationError as error:
            self.ledger.finish(entry, False)
            print(f"migration: {error}")
            raise
        self.ledger.finish(entry, True)
        self.report += (f" Staging database: {', '.join(facts['before'])} -> {', '.join(facts['revisions'])};"
                        " kept if the code rolls back.")

    def _candidate_image(self):
        if not self.artifact:
            raise EcsReleaseError("candidate not verified")
        return (f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/"
                f"{self.source_repository}@{self.artifact['image_digest']}")

    def applied(self):
        """Revisions the database already has. A staging rehearsal database starts without them."""
        if self.environment != "production" or not self.migrator:
            return set()
        facts = self.migrator.run("attest", self._candidate_image(), self.artifact["source_sha"], [])
        return set(facts["applied"])

    def backup(self):
        sha, digest, repository, service, _ = self._identity()
        self._image(repository, digest)
        self.snapshot = {"sha": sha, "digest": digest, "repository": repository,
                         "task": service["taskDefinition"]}
        self.backup_object = self.snapshot["task"]
        if self.healthy() is not True:
            return False
        if self.companion:
            self.companion_task = self._companion_service()["taskDefinition"]
        if self.schema and self.environment == "staging":
            identifier = self._snapshot_name(STAGING_SNAPSHOT_PREFIX)
            self.backup_object = (f"{self.migrator.snapshot(identifier)}; "
                                  f"rollback task {self.snapshot['task']}")
        if self.migrations and self.environment == "production":
            if not self.migrator:
                return False
            self.backup_object = (f"{self.migrator.snapshot(self._snapshot_name(SNAPSHOT_PREFIX))}; "
                                  f"rollback task {self.snapshot['task']}")
        return True

    def _snapshot_name(self, prefix):
        return prefix + re.sub(r"[^a-z0-9]+", "-", f"{self.artifact['source_sha'][:12]}-"
                               f"{os.environ.get('GITHUB_RUN_ID', 'local')}-"
                               f"{os.environ.get('GITHUB_RUN_ATTEMPT', '1')}".lower())

    def _migrate(self, sha):
        """Run once, before the new code. The database is never downgraded or restored here."""
        if not self.migrator:
            raise EcsReleaseError("this component has no database")
        try:
            if self.environment == "production":
                facts = self.migrator.run("upgrade", self._candidate_image(), sha, self.migrations)
            else:
                facts = self.migrator.run("rehearse", self._candidate_image(), sha, self.migrations,
                                          [("FZ_REHEARSAL_DATABASE", f"fieldzilla_release_{sha[:12]}_test")])
        except MigrationError as error:
            print(f"migration: {error}")  # the gate records only the error type
            raise
        self.report = (f"Migrations {', '.join(sorted(self.migrations))}: revision "
                       f"{', '.join(facts['before'])} -> {', '.join(facts['revisions'])}"
                       + (" in production; kept if the release rolls back." if self.environment == "production"
                          else " in a throwaway rehearsal database."))

    def install(self, sha, digest):
        if not self.artifact or self.artifact["source_sha"] != sha:
            raise EcsReleaseError("candidate not verified")
        if self.migrations and not self.migrator:
            raise EcsReleaseError("migrations requested for a component without a database")
        if not self.snapshot or self.live() != self.snapshot["sha"]:
            raise EcsReleaseError("live ECS task drifted before update")
        image_digest = self.artifact["image_digest"]
        self._image(self.source_repository, image_digest)
        old_task = self._task(self.snapshot["task"])
        old_image = old_task["containerDefinitions"][0]["image"]
        registry = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/"
        if old_image != f"{registry}{self.snapshot['repository']}@{self.snapshot['digest']}":
            raise EcsReleaseError("rollback image differs from observed task")
        image = f"{registry}{self.source_repository}@{image_digest}"
        candidate = self._image_only(old_task, image)
        companion = None
        if self.companion:  # refuse an unreviewed definition before anything changes
            companion = self._image_only(self._companion_definition(self.companion_task), image)
        if self.migrations:
            self._migrate(sha)
        if self.schema:
            self._upgrade_staging(sha)
        if self._service()["taskDefinition"] != self.snapshot["task"]:
            raise EcsReleaseError("service changed before task registration")
        new_task = self._register(candidate, sha, self._task)
        if self._service()["taskDefinition"] != self.snapshot["task"]:
            raise EcsReleaseError("service changed before update")
        self.ecs.update_service(cluster=self.cluster, service=self.service, taskDefinition=new_task)
        self.expected = {"sha": sha, "digest": image_digest, "task": new_task}
        self._wait_for_healthy()
        if self.environment == "staging" and self.migrator and self.ledger:
            if self._staging_plan()["pending"]:
                raise EcsReleaseError("the staging database does not match the running code")
        if companion:
            self._install_companion(companion, sha)

    def _image_only(self, old_task, image):
        """The same task definition with only its image replaced."""
        allowed = {"family", "taskRoleArn", "executionRoleArn", "networkMode",
                   "containerDefinitions", "volumes", "placementConstraints",
                   "requiresCompatibilities", "cpu", "memory", "pidMode", "ipcMode",
                   "proxyConfiguration", "ephemeralStorage", "runtimePlatform",
                   "inferenceAccelerators", "enableFaultInjection"}
        metadata = {"taskDefinitionArn", "revision", "status", "requiresAttributes",
                    "compatibilities", "registeredAt", "registeredBy", "deregisteredAt"}
        if set(old_task) - allowed - metadata:
            raise EcsReleaseError("task definition has unreviewed fields")
        candidate = {key: old_task[key] for key in allowed if key in old_task}
        candidate["containerDefinitions"] = [dict(old_task["containerDefinitions"][0], image=image)]
        return candidate

    def _register(self, candidate, sha, describe):
        provenance_tags = [
            {"key": "environment", "value": self.environment},
            {"key": "source-sha", "value": sha},
            {"key": "application", "value": self.application},
        ]
        registered = self.ecs.register_task_definition(**candidate, tags=provenance_tags)["taskDefinition"]
        new_task = registered["taskDefinitionArn"]
        verified = describe(new_task)
        if any(verified.get(key) != value for key, value in candidate.items()):
            raise EcsReleaseError("registered task differs from image-only candidate")
        observed_tags = self.ecs.describe_task_definition(taskDefinition=new_task, include=["TAGS"]).get("tags", [])
        if sorted(observed_tags, key=lambda item: item["key"]) != sorted(provenance_tags, key=lambda item: item["key"]):
            raise EcsReleaseError("registered task provenance tags differ")
        return new_task

    def _install_companion(self, candidate, sha):
        new_task = self._register(candidate, sha, self._companion_definition)
        if self._companion_service()["taskDefinition"] != self.companion_task:
            raise EcsReleaseError("companion service changed before update")
        self.companion_moved = True
        self.ecs.update_service(cluster=self.cluster, service=self.companion["service"], taskDefinition=new_task)
        self._wait_for_companion(new_task)
        self.report += f" {self.companion['service']} runs the same image."

    def _wait_for_healthy(self):
        for _ in range(120):
            if self.healthy():
                return
            time.sleep(5)
        raise EcsReleaseError("ECS service and ALB target did not become healthy")

    def healthy(self):
        try:
            sha, digest, _, service, _ = self._identity()
            expected = self.expected or self.snapshot
            if expected and (sha != expected["sha"] or digest != expected["digest"]
                             or service["taskDefinition"] != expected["task"]):
                return False
            if service.get("runningCount") != service.get("desiredCount") or service.get("pendingCount") != 0:
                return False
            tasks = self.ecs.list_tasks(cluster=self.cluster, serviceName=self.service,
                                        desiredStatus="RUNNING").get("taskArns", [])
            if len(tasks) != 1:
                return False
            observed = self.ecs.describe_tasks(cluster=self.cluster, tasks=tasks)
            if observed.get("failures") or len(observed.get("tasks", [])) != 1:
                return False
            running = observed["tasks"][0]
            containers = running.get("containers", [])
            if (running.get("taskDefinitionArn") != service["taskDefinition"]
                    or len(containers) != 1 or containers[0].get("imageDigest") != digest):
                return False
            targets = self.elb.describe_target_health(
                TargetGroupArn=service["loadBalancers"][0]["targetGroupArn"]
            )["TargetHealthDescriptions"]
            # ECS may retain a deregistering target while the replacement is
            # already serving. Draining targets cannot receive new traffic;
            # every remaining target must be healthy.
            serving = [t for t in targets if t["TargetHealth"]["State"] != "draining"]
            if not serving or not all(t["TargetHealth"]["State"] == "healthy" for t in serving):
                return False
            domain = ("fieldzilla-staging.synergieinsights.in" if self.environment == "staging"
                      else "fieldzilla.synergieinsights.in")
            route = "/" if self.application == "fieldzilla-admin" else "/api/v1/health"
            with urllib.request.urlopen(f"https://{domain}{route}", timeout=15) as response:
                if response.status != 200:
                    return False
                if route != "/" and json.load(response) != {"status": "ok"}:
                    return False
            return True
        except (EcsReleaseError, KeyError, OSError, ValueError):
            return False

    def restore(self, sha):
        if not self.snapshot or self.snapshot["sha"] != sha:
            raise EcsReleaseError("rollback snapshot is unavailable or mismatched")
        self._image(self.snapshot["repository"], self.snapshot["digest"])
        if self.companion_moved:
            self.ecs.update_service(cluster=self.cluster, service=self.companion["service"],
                                    taskDefinition=self.companion_task)
        self.ecs.update_service(cluster=self.cluster, service=self.service,
                                taskDefinition=self.snapshot["task"])
        self.expected = self.snapshot
        self._wait_for_healthy()
        if self.companion_moved:
            self._wait_for_companion(self.companion_task)


def from_settings(environment, settings):
    if settings not in ({}, None):
        raise EcsReleaseError("ECS target does not accept caller-controlled AWS resources")
    import boto3
    clients = tuple(boto3.client(name, region_name=REGION)
                    for name in ("ecs", "ecr", "elbv2", "sts"))
    target = Target(environment, os.environ["APPLICATION"], clients)
    if target.application == "fieldzilla-api":
        target.migrator = Migrator(environment, clients[0],
                                   *(boto3.client(name, region_name=REGION) for name in ("logs", "rds")))
    return target
