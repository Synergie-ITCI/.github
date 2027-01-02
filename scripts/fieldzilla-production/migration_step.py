"""C3: bounded, ONLINE execution of ONE reviewed Alembic revision through the existing production migration task definition family.

Source-only draft. Reuses the certified pieces of application_executor: the in-image DATABASE_ATTESTATION (read-only identity, privilege and revision
proof), the exact `alembic upgrade <revision>` (now through the pinned in-image command, migration_command.py) and its task checks (exit code, task definition and image digest). Differences, all
deliberate: services are NOT stopped; the pinned command (never the manifest) imposes the database timeouts through asyncpg server_settings and reads them back with SHOW
before any DDL (v4 used PGOPTIONS, which asyncpg ignores: review F2); there is NO downgrade path -
the reviewed expansions are append-only audit changes - so a failed post-check keeps the compatible schema and the prior API keeps serving;
any uncertain outcome stops with exact owner instructions and nothing further is attempted. Needs a new narrow permission set
(see IAM-DESIGN-F5.md); nothing here runs by itself."""
from __future__ import annotations

import hashlib
import json
import re
import time

import migration_command
import migration_assurance
from compatible_expansion import NotCompatible, check_db_state

CLUSTER = "fieldzilla-production"
MIGRATION_FAMILY = "fieldzilla-production-migration"
EXECUTION_ROLE = "arn:aws:iam::918870682888:role/SynergieFieldzillaProductionMigrationExecution"
CONTAINER = "migration"
RUN_SECONDS, POLL_SECONDS = 600, 10
# F6: three one-off tasks (attest, upgrade, attest) of at most RUN_SECONDS plus start/poll slack, then the heartbeat wait. The accepted-route budget adds this to the rollout allowance.
HEARTBEAT_WAIT_SECONDS = 300
MIGRATION_ALLOWANCE = 3 * (RUN_SECONDS + 60) + HEARTBEAT_WAIT_SECONDS + 120
# v39: verbatim of release_binder.SEPARATION_SECONDS / BIND_TO_RUN_GAP_SECONDS (a test keeps them equal). The API registration grant starts this long after the migration grants end.
REGISTER_SEPARATION_SECONDS, BIND_TO_RUN_GAP_SECONDS = 300, 300
MIGRATION_TD_ENV = {"APP_ENVIRONMENT"}
MIGRATION_TD_SECRETS = {"APP_DATABASE_URL", "APP_DATABASE_CONTEXT_SECRET"}
HEARTBEAT_NAMESPACE, HEARTBEAT_METRIC = "FieldZilla/production", "WorkerHeartbeatCount"
REV = re.compile(r"^[0-9]{8}_[0-9]{4}$")
STARTED_BY = "api-only-migration"
MIGRATION_LOG_GROUP = "/synergie/fieldzilla/production/migration"
TD_ARN = re.compile(r"^arn:aws:ecs:ap-south-1:918870682888:task-definition/%s:[1-9][0-9]*$" % MIGRATION_FAMILY)       # exact family AND revision number (the exact revision is then compared with the evidence)
STREAM = re.compile(r"^[A-Za-z0-9_.-]{1,64}/%s/[0-9a-f]{32}$" % CONTAINER)
# Verbatim copy of application_executor.DATABASE_ATTESTATION at central main (blob 3375dbd3); the central integration imports it instead.
ATTESTATION_SHA256 = "f6adab0cd043c4cd5aabade1a338ae1074506313860e4414c3bbfa5de4000d10"


class MigrationStop(RuntimeError):
    pass


# R2 is the default. A separately reviewed, exact equivalent-evidence policy may
# certify a non-destructive expansion when every operational risk has been closed.
# An R1/local run alone never unlocks production.
PRODUCTION_TIER = "staging"
# Verbatim copies of release_binder (central main): the runner's own role, its boundary, its single inline policy. The runner compares them with release_binder at run time.
ROLE_NAME, POLICY_NAME = "SynergieFieldzillaProductionApiOnlyDeploy", "FieldzillaPr1026ApiOnlyDeploy"
BOUNDARY_ARN = "arn:aws:iam::918870682888:policy/SynergieFieldzillaProductionApiOnlyDeployBoundary"
CLUSTER_ARN = "arn:aws:ecs:ap-south-1:918870682888:cluster/" + CLUSTER
PASSROLE_APPROVED = {"arn:aws:iam::918870682888:role/SynergieFieldzillaProductionTaskExecution", "arn:aws:iam::918870682888:role/SynergieFieldzillaProductionApplication", EXECUTION_ROLE}   # N7
LOG_ARN = "arn:aws:logs:ap-south-1:918870682888:log-group:%s:log-stream:%s/%s/%s"


def require_certified_tier(evidence, *, review_api=None) -> None:
    """Refuse uncertified routes before any AWS call, task start or receipt consumption."""
    if isinstance(evidence, dict) and evidence.get("rehearsal_tier") == PRODUCTION_TIER and evidence.get("acknowledged_residuals") == []:
        return
    if isinstance(evidence, dict) and evidence.get("rehearsal_tier") == migration_assurance.ROUTE:
        try:
            row = migration_assurance.record_for(evidence)
            migration_assurance.need(review_api is not None, "Independent review readback is unavailable")
            migration_assurance.verify_live_review(row, review_api)
        except migration_assurance.AssuranceRefused as error:
            raise MigrationStop(str(error)) from None
        return
    raise MigrationStop("Production execution requires certified R2 or an exact independently reviewed equivalent-evidence record; R1/local evidence alone never unlocks it; nothing was run")


def _now_stamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())        # a seam so tests pin the clock; IAM enforces the same expiry itself


def _list(v):
    return v if isinstance(v, list) else [v] if v is not None else []


def _match(pattern: str, value: str) -> bool:
    if "[" in pattern: return False
    return re.fullmatch(re.escape(pattern).replace(r"\*", ".*").replace(r"\?", "."), value) is not None


def _statements(doc):
    if not isinstance(doc, dict) or not isinstance(doc.get("Statement"), (list, dict)): raise MigrationStop("An IAM policy document is absent or malformed; nothing was run")
    return [x for x in _list(doc["Statement"]) if isinstance(x, dict)]


def _stamp_seconds(stamp: str) -> int:
    from datetime import datetime, timezone
    return int(datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp())


def _covers(st, action: str, resource: str | None) -> bool:
    acts = [a for a in _list(st.get("Action")) if isinstance(a, str)]
    ress = [r for r in _list(st.get("Resource")) if isinstance(r, str)]
    return any(_match(a.lower(), action.lower()) for a in acts) and (resource is None or any(_match(r, resource) for r in ress))


def _check_document(doc, who: str, needs: list, *, exact: bool) -> None:
    """needs = [(action, concrete resource, required condition or None)]. Every need must be allowed and not denied. For the role's own policy (exact=True) it must
    also carry nothing broader: no wildcard action, no StopTask, no RunTask or PassRole on any other resource."""
    sts = _statements(doc)
    for action, resource, cond in needs:
        if any(x.get("Effect") == "Deny" and "NotAction" not in x and _covers(x, action, resource) for x in sts):
            raise MigrationStop("%s denies %s; nothing was run" % (who, action))
        hits = [x for x in sts if x.get("Effect") == "Allow" and "NotAction" not in x and "NotResource" not in x and _covers(x, action, resource)]
        if cond:
            hits = [x for x in hits if json.dumps((x.get("Condition") or {}).get(cond[0], {}).get(cond[1]), sort_keys=True) == json.dumps(cond[2], sort_keys=True)]
        if not hits:
            raise MigrationStop("%s does not allow %s on %s%s; nothing was run" % (who, action, resource, " with the required condition" if cond else ""))
    if not exact:
        return
    td_arn = next(r for a, r, _ in needs if a == "ecs:RunTask")
    pass_until = []                                                     # v39: stamps of the PassRole statements for the migration execution role
    register_statements = []
    for x in sts:
        if x.get("Effect") != "Allow": continue
        if "NotAction" in x or "NotResource" in x:
            raise MigrationStop("%s has a NotAction/NotResource allow; nothing was run" % who)
        acts = [a for a in _list(x.get("Action")) if isinstance(a, str)]
        if any(_match(a.lower(), "ecs:registertaskdefinition") for a in acts):
            register_statements.append(x)
        for a in acts:                                                  # a pattern that would reach StopTask/RunTask/PassRole must BE exactly RunTask or PassRole (checked below), never a wildcard
            if a.lower() not in ("ecs:runtask", "iam:passrole") and (a == "*" or any(_match(a.lower(), t) for t in ("ecs:stoptask", "ecs:runtask", "iam:passrole"))):
                raise MigrationStop("%s allows a wildcard action or ecs:StopTask; nothing was run" % who)
        if any(a.lower() == "ecs:stoptask" for a in acts):
            raise MigrationStop("%s allows a wildcard action or ecs:StopTask; nothing was run" % who)
        if any(a.lower() == "ecs:runtask" for a in acts) and _list(x.get("Resource")) != [td_arn]:
            raise MigrationStop("%s allows ecs:RunTask on something other than exactly this revision; nothing was run" % who)
        if any(a.lower() == "iam:passrole" for a in acts):
            # N7: the live static policy already carries PassOnlyExistingApiTaskRoles (TaskExecution, Application). Accept exactly the approved three roles, never any other
            # resource, and never without the ecs-tasks service condition.
            ress = _list(x.get("Resource"))
            if not ress or not set(ress) <= PASSROLE_APPROVED:
                raise MigrationStop("%s allows iam:PassRole on something other than the approved TaskExecution/Application/MigrationExecution roles; nothing was run" % who)
            cond = x.get("Condition") or {}
            if json.dumps((cond.get("StringEquals") or {}).get("iam:PassedToService"), sort_keys=True) != json.dumps("ecs-tasks.amazonaws.com") or set(cond) not in ({"StringEquals"}, {"StringEquals", "DateLessThan"}) or set(cond["StringEquals"]) != {"iam:PassedToService"}:
                raise MigrationStop("%s allows iam:PassRole without exactly the ecs-tasks service condition; nothing was run" % who)
            expiry = cond.get("DateLessThan")
            if expiry is not None:                                      # v34: the only extra condition is a bounded, unexpired release expiry (it can only narrow the grant)
                stamp = expiry.get("aws:CurrentTime") if isinstance(expiry, dict) and set(expiry) == {"aws:CurrentTime"} else None
                if not isinstance(stamp, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", stamp) or stamp <= _now_stamp():
                    raise MigrationStop("%s has a PassRole expiry that is malformed or already past; nothing was run" % who)
            if EXECUTION_ROLE in ress and (expiry is None or ress != [EXECUTION_ROLE]):
                raise MigrationStop("%s allows a permanent or shared PassRole of the migration execution role; it must be its own release-bound, expiring statement; nothing was run" % who)
            if EXECUTION_ROLE in ress:
                pass_until.append(expiry["aws:CurrentTime"])
    for x in register_statements:                                       # v39: the API registration must start AFTER the migration role can no longer be passed, by the fixed separation
        start = ((x.get("Condition") or {}).get("DateGreaterThan") or {}).get("aws:CurrentTime")
        try:
            ok = bool(pass_until) and start is not None and _stamp_seconds(start) >= _stamp_seconds(max(pass_until)) + REGISTER_SEPARATION_SECONDS
        except (TypeError, ValueError):
            ok = False
        if not ok:
            raise MigrationStop("%s allows ecs:RegisterTaskDefinition without starting at least %d s after the migration role can last be passed; nothing was run" % (who, REGISTER_SEPARATION_SECONDS))


def iam_gate(aws, evidence: dict, td: dict) -> dict:
    """H1(b): the runner reads ITS OWN effective permission (role policy AND boundary; effective = intersection) and refuses before any run-task or receipt consumption unless the
    exact reviewed revision, the PassRole to the migration execution role (ecs-tasks only) and the migration log read are all allowed by both, and nothing broader is in the role policy.
    Reads only the role and its boundary (the only IAM reads ApiAws lets through). Binder rendering of the per-release statement is design only (IAM-DESIGN-F5.md)."""
    role = (aws("iam", "get-role", {"RoleName": ROLE_NAME}).get("Role") or {})
    if (role.get("PermissionsBoundary") or {}).get("PermissionsBoundaryArn") != BOUNDARY_ARN:
        raise MigrationStop("The deploy role does not carry the reviewed boundary; nothing was run")
    if aws("iam", "list-role-policies", {"RoleName": ROLE_NAME}).get("PolicyNames") != [POLICY_NAME]:
        raise MigrationStop("The deploy role does not have exactly the one reviewed inline policy; nothing was run")
    if aws("iam", "list-attached-role-policies", {"RoleName": ROLE_NAME}).get("AttachedPolicies") != []:
        raise MigrationStop("The deploy role has an attached managed policy; nothing was run")
    role_doc = aws("iam", "get-role-policy", {"RoleName": ROLE_NAME, "PolicyName": POLICY_NAME}).get("PolicyDocument")
    version = ((aws("iam", "get-policy", {"PolicyArn": BOUNDARY_ARN}).get("Policy") or {}).get("DefaultVersionId"))
    if not isinstance(version, str) or not re.fullmatch(r"v[1-9][0-9]*", version): raise MigrationStop("The boundary version is absent; nothing was run")
    boundary_doc = (aws("iam", "get-policy-version", {"PolicyArn": BOUNDARY_ARN, "VersionId": version}).get("PolicyVersion") or {}).get("Document")
    tdarn = evidence["migration_task_definition"]
    stream = LOG_ARN % (td["group"], td["prefix"], CONTAINER, "0" * 32)
    needs = [("ecs:RunTask", tdarn, ("ArnEquals", "ecs:cluster", CLUSTER_ARN)),
             ("iam:PassRole", EXECUTION_ROLE, ("StringEquals", "iam:PassedToService", "ecs-tasks.amazonaws.com")),
             ("logs:GetLogEvents", stream, None), ("ecs:ListTagsForResource", tdarn, None), ("ecs:DescribeTasks", None, None), ("ecs:ListTasks", None, None)]
    _check_document(role_doc, "The deploy role policy", needs, exact=True)
    _check_document(boundary_doc, "The deploy role boundary", [(a, r, c) for a, r, c in needs], exact=False)
    return {"role": ROLE_NAME, "boundary_version": version, "run_task_resource": tdarn}


def attestation_source() -> str:
    try:
        from application_executor import DATABASE_ATTESTATION as live      # central integration
        src = live
    except ImportError:
        import os
        src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tests", "fixture_database_attestation.txt")).read()
    if hashlib.sha256(src.encode()).hexdigest() != ATTESTATION_SHA256:
        raise MigrationStop("The database attestation script differs from the reviewed one")
    return src


def command(action: str, revision: str | None = None) -> list[str]:
    if action == "attest":
        return ["python", "-c", attestation_source()]
    if action == "upgrade" and isinstance(revision, str) and REV.match(revision):
        return migration_command.argv(revision)                    # pinned in-image command: exact revision only, never "head", "+1", "base" or a range
    raise MigrationStop("Only the read-only attestation and an exact-revision upgrade are allowed (no downgrade of an append-only audit expansion)")


def validate_request(service: str, action: str, request: dict) -> None:
    """N1: the structured allow-list the production API-only AWS adapter (ApiAws) applies to the two NEW actions the migration step needs, and only these.
    Anything outside the exact shape below raises MigrationStop; there is no stop-task, no register-task-definition for the migration family and no free-form override."""
    def need(ok, what):
        if not ok: raise MigrationStop("AWS request outside the migration allow-list: %s" % what)
    need(isinstance(request, dict), "request is not an object")
    if (service, action) == ("ecs", "run-task"):
        need(set(request) == {"cluster", "taskDefinition", "launchType", "count", "startedBy", "overrides"}, "run-task fields")
        need(request["cluster"] == CLUSTER and request["startedBy"] == STARTED_BY and request["launchType"] == "EC2" and request["count"] == 1 and type(request["count"]) is int, "run-task cluster/startedBy/launch/count")
        need(isinstance(request["taskDefinition"], str) and TD_ARN.match(request["taskDefinition"]), "task definition is not an exact migration-family revision ARN")
        ov = request["overrides"]
        need(isinstance(ov, dict) and set(ov) == {"containerOverrides"} and isinstance(ov["containerOverrides"], list) and len(ov["containerOverrides"]) == 1, "overrides shape")
        co = ov["containerOverrides"][0]
        need(isinstance(co, dict) and set(co) == {"name", "command", "environment"} and co["name"] == CONTAINER, "container override fields")
        cmd, env = co["command"], co["environment"]
        need(isinstance(cmd, list) and all(isinstance(x, str) for x in cmd), "command shape")
        need(cmd == command("attest") or (len(cmd) == 4 and cmd[:3] == ["python", "-c", migration_command.WRAPPER_SOURCE] and REV.match(cmd[3])), "command is neither the reviewed attestation nor the pinned exact-revision upgrade")
        need(isinstance(env, list), "environment shape")
        if env:
            need(len(env) == 2 and all(isinstance(e, dict) and set(e) == {"name", "value"} for e in env) and [e["name"] for e in env] == ["FZ_ROW_TABLE", "FZ_ROW_MAX"], "environment names")
            need(cmd != command("attest") and bool(migration_command.TABLE.match(str(env[0]["value"]))) and re.fullmatch(r"[0-9]{1,8}", str(env[1]["value"])) and int(env[1]["value"]) <= 10_000_000, "row-check environment values")
        else:
            need(cmd == command("attest"), "the upgrade requires the row-check environment")
    elif (service, action) == ("logs", "get-log-events"):
        need(set(request) <= {"logGroupName", "logStreamName", "startFromHead", "nextToken"} and {"logGroupName", "logStreamName"} <= set(request), "get-log-events fields")
        need(request["logGroupName"] == MIGRATION_LOG_GROUP and isinstance(request["logStreamName"], str) and STREAM.match(request["logStreamName"]), "log group/stream")
        need(request.get("startFromHead", True) is True and isinstance(request.get("nextToken", ""), str), "get-log-events options")
    else:
        raise MigrationStop("not a migration action")


def overrides(argv: list[str], env: list[dict] | None = None) -> dict:
    return {"containerOverrides": [{"name": CONTAINER, "command": argv, "environment": list(env or [])}]}


def verify_migration_td(reply: dict, evidence: dict, manifest: dict) -> dict:
    """The reviewed migration task definition: exact ARN, family, candidate image digest, execution role, container, source tag, log options."""
    td, tags = reply.get("taskDefinition") or {}, {t.get("key"): t.get("value") for t in reply.get("tags", [])}
    c = (td.get("containerDefinitions") or [{}])
    opts = (c[0].get("logConfiguration") or {}).get("options", {})
    secrets = {x.get("name") for x in (c[0].get("secrets") or [])}
    env = {x.get("name") for x in (c[0].get("environment") or [])}
    ok = (td.get("taskDefinitionArn") == evidence["migration_task_definition"] and td.get("family") == MIGRATION_FAMILY and td.get("status") == "ACTIVE"
          and td.get("taskRoleArn") in (None, "") and c[0].get("entryPoint") in (None, []) and c[0].get("user") in (None, "") and c[0].get("workingDirectory") in (None, "")
          and secrets == MIGRATION_TD_SECRETS and env == MIGRATION_TD_ENV and td.get("networkMode") == "bridge"
          and len(c) == 1 and c[0].get("name") == CONTAINER and td.get("executionRoleArn") == EXECUTION_ROLE
          and str(c[0].get("image", "")).endswith("@" + manifest["api_digest"]) and tags.get("source-sha") == manifest["head_sha"]
          and tags.get("environment") == "production" and opts.get("awslogs-group") == MIGRATION_LOG_GROUP and opts.get("awslogs-stream-prefix"))
    if not ok: raise MigrationStop("The migration task definition is not the reviewed one for this candidate")
    return {"arn": td["taskDefinitionArn"], "group": opts["awslogs-group"], "prefix": opts["awslogs-stream-prefix"]}


def run_one(aws, td: dict, argv: list[str], digest: str, env: list[dict] | None = None, *, sleep=time.sleep, clock=time.monotonic) -> dict:
    """One bounded one-off task from the reviewed definition. Refuses to start while another one-off migration task exists.
    F6: ANY failure after the task has started (including the phase deadline of the surrounding BoundedAws, which raises a different exception type)
    becomes an UNCERTAIN MigrationStop that names the exact task, so the owner is told to stop that task and read the database before anything else."""
    if aws("ecs", "list-tasks", {"cluster": CLUSTER, "startedBy": STARTED_BY, "desiredStatus": "RUNNING"}).get("taskArns"):
        raise MigrationStop("A previous migration one-off task is still running")
    if not TD_ARN.match(str(td["arn"])): raise MigrationStop("The migration task definition is not an exact family revision ARN")
    started = aws("ecs", "run-task", {"cluster": CLUSTER, "taskDefinition": td["arn"], "launchType": "EC2", "count": 1, "startedBy": STARTED_BY, "overrides": overrides(argv, env)})
    tasks = started.get("tasks", [])
    if started.get("failures") or len(tasks) != 1:
        raise MigrationStop("run-task did not start exactly one task")
    arn, deadline = tasks[0]["taskArn"], clock() + RUN_SECONDS
    if not re.fullmatch(r"arn:aws:ecs:ap-south-1:918870682888:task/%s/[0-9a-f]+" % CLUSTER, arn): raise MigrationStop("The started task ARN differs")
    try:
        while True:
            sleep(POLL_SECONDS)
            t = (aws("ecs", "describe-tasks", {"cluster": CLUSTER, "tasks": [arn]}).get("tasks") or [{}])[0]
            if t.get("lastStatus") == "STOPPED":
                cs = t.get("containers") or []
                if t.get("startedBy") != STARTED_BY or t.get("taskDefinitionArn") != td["arn"] or len(cs) != 1 or cs[0].get("imageDigest") != digest:
                    raise MigrationStop("The stopped task is not the one that was started from the reviewed definition and digest")
                return {"exit_code": cs[0].get("exitCode"), "task_arn": arn}
            if clock() > deadline:
                raise MigrationStop("UNCERTAIN: migration task %s did not stop within %ds (owner: stop exactly this task, then read the database state)" % (arn, RUN_SECONDS))
    except MigrationStop:
        raise
    except Exception as error:                                            # noqa: BLE001 - deadline, throttling, anything: the task may still be running
        raise MigrationStop("UNCERTAIN: lost control of migration task %s (%s); owner: stop exactly this task, then read the database state before anything else" % (arn, type(error).__name__)) from None


def read_marker(aws, td: dict, task_arn: str, marker: str, failed_marker: str | None = None) -> list:
    """Every JSON object printed after `marker=` by that exact task's own log stream (bounded pages)."""
    request = {"logGroupName": td["group"], "logStreamName": "%s/%s/%s" % (td["prefix"], CONTAINER, task_arn.rsplit("/", 1)[-1]), "startFromHead": True}
    seen = []
    for _ in range(12):
        reply = aws("logs", "get-log-events", request)
        for e in reply.get("events", []):
            m = e.get("message", "")
            if m.startswith(marker + "="): seen.append(m.split("=", 1)[1])
            if failed_marker and m.startswith(failed_marker): raise MigrationStop("The task reported %s" % failed_marker)
        token = reply.get("nextForwardToken")
        if not token or request.get("nextToken") == token: break
        request["nextToken"] = token
    return seen


def attest(aws, td: dict, digest: str, **kw) -> dict:
    r = run_one(aws, td, command("attest"), digest, **kw)
    if r["exit_code"] != 0: raise MigrationStop("The database attestation task failed")
    seen = [json.loads(x) for x in read_marker(aws, td, r["task_arn"], "FZ_DB_ATTESTATION", "FZ_DB_ATTESTATION_FAILED")]
    if len(seen) != 1: raise MigrationStop("The database attestation is absent or ambiguous")
    return seen[0]


def once(consume):
    """The owner's one-use receipt covers this exact manifest, which contains BOTH the migration and the API replacement: consume it at the first
    mutation and allow the rest of THIS run only. A second run or a retry finds the receipt used and stops."""
    state = {"used": False}
    def authorize():
        if not state["used"]:
            consume(); state["used"] = True
    return authorize


def online_migrate(aws, manifest: dict, *, authorize, probe, review_api=None, sleep=time.sleep, clock=time.monotonic, now_ms=lambda: int(time.time() * 1000)) -> dict:
    """attest(before) -> authorize -> bounded upgrade of exactly one revision -> attest(after) -> post-checks. Never downgrades, never stops a service.
    F1: the whole alembic_version ledger is compared (two rows in production). F2: the bounds are proven by the command's own SHOW readback, read back here."""
    e = manifest["compatible_expansion"]
    require_certified_tier(e, review_api=review_api)                    # before any AWS call
    td = verify_migration_td(aws("ecs", "describe-task-definition", {"taskDefinition": e["migration_task_definition"], "include": ["TAGS"]}), e, manifest)
    iam_gate(aws, e, td)                                               # H1(b): before the first run-task and before the receipt is consumed
    kw = {"sleep": sleep, "clock": clock}
    try:
        before = attest(aws, td, manifest["api_digest"], **kw)
        check_db_state(e, before, phase="before")
    except NotCompatible as error:
        raise MigrationStop("database state before the migration: %s; nothing was run" % error)
    authorize()
    env = migration_command.environment(e["row_check"]["table"], e["row_check"]["max_rows"])
    up = run_one(aws, td, command("upgrade", e["revision"]), manifest["api_digest"], env, **kw)
    after = attest(aws, td, manifest["api_digest"], **kw)
    if up["exit_code"] != 0:
        if sorted(after.get("revisions", [])) == e["database_revisions_before"]:
            return {"status": "upgrade_failed_head_unchanged", "head": e["running_api_head"]}
        raise MigrationStop("UNCERTAIN: upgrade failed and the revisions are %s; owner must inspect before anything else" % after.get("revisions"))
    try:
        check_db_state(e, after, phase="after")
    except NotCompatible as error:
        raise MigrationStop("UNCERTAIN: upgrade exited 0 but %s" % error)
    marks = read_marker(aws, td, up["task_arn"], "FZ_MIGRATION_PRECHECK")
    try:
        pre = json.loads(marks[0]) if len(marks) == 1 else None
    except ValueError:
        pre = None
    try:
        migration_command.validate_precheck(pre, table=e["row_check"]["table"], max_rows=e["row_check"]["max_rows"])
        precheck_ok = True
    except ValueError:
        precheck_ok = False
    if not precheck_ok:
        raise MigrationStop("UNCERTAIN: the schema is at %s but the bounded-session readback is absent or differs; owner must inspect before any API replacement" % e["revision"])
    finished_ms = now_ms()
    failed = [n for n, ok in probe(finished_ms) if not ok]
    if not failed:
        return {"status": "upgraded", "head": e["revision"]}
    return {"status": "postcheck_failed_schema_kept", "failed": failed, "head": e["revision"],
            "next": "the prior API is still serving and has NOT been replaced; keep the schema at %s; do not downgrade; investigate before any API replacement" % e["revision"]}


def worker_heartbeat(aws, since_ms: int, *, sleep=time.sleep, clock=time.monotonic, now_ms=lambda: int(time.time() * 1000)) -> bool:
    """The unchanged Worker emits its heartbeat AFTER the upgrade finished. Reads the existing WorkerHeartbeatCount metric (cloudwatch:GetMetricStatistics is already
    granted; no log read of worker content). Only 60 s datapoints that START at or after the next whole minute following `since_ms` can count, so a
    heartbeat from before the upgrade can never satisfy it (F6). Bounded wait."""
    from datetime import datetime, timezone
    start_s = -(-since_ms // 60000) * 60                                # first whole minute boundary at or after the upgrade finish
    deadline = clock() + HEARTBEAT_WAIT_SECONDS
    while True:
        reply = aws("cloudwatch", "get-metric-statistics", {
            "Namespace": HEARTBEAT_NAMESPACE, "MetricName": HEARTBEAT_METRIC, "StartTime": datetime.fromtimestamp(start_s, timezone.utc).isoformat(),
            "EndTime": datetime.fromtimestamp(now_ms() / 1000 + 120, timezone.utc).isoformat(), "Period": 60, "Statistics": ["Sum"]})
        for d in reply.get("Datapoints", []):
            ts = d.get("Timestamp")
            ts_s = ts.timestamp() if hasattr(ts, "timestamp") else datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
            if ts_s >= start_s and d.get("Sum", 0) > 0:
                return True
        if clock() > deadline:
            return False
        sleep(30)
