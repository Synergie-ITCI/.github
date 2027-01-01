"""Release binder: writes the one release-specific IAM statement from an owner-approved manifest.

The deploy role's policy is a fixed static base (api_only_static_policy.json, reviewed in code) plus exactly
one statement, RELEASE_SID, that names the promotion PR and source SHA and expires with the owner's approval.
This module renders that statement, refuses to touch a role whose existing policy is not exactly
static-base + (at most) one earlier RELEASE_SID statement, writes, reads back and returns an audit record.
It has no deploy, trust, boundary or other-role capability; its caller must have verified the owner
approval (ApprovalReceipt.verify, never consume) before calling bind().
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from datetime import datetime, timedelta, UTC
from pathlib import Path

RELEASE_SID = "RegisterOnlyExactApiSource"
RUN_SID = "RunOnlyExactMigrationRevision"                 # v28: present only when the approved manifest carries an online migration
PASS_SID = "PassOnlyExactMigrationExecutionRole"          # v34: the migration execution role is passable ONLY while this release statement exists (no permanent PassRole in the static base)
RELEASE_SIDS = (RELEASE_SID, RUN_SID, PASS_SID)
MIGRATION_ROLE_ARN = "arn:aws:iam::918870682888:role/SynergieFieldzillaProductionMigrationExecution"
CLUSTER_ARN = "arn:aws:ecs:ap-south-1:918870682888:cluster/fieldzilla-production"
MIGRATION_TD = re.compile(r"arn:aws:ecs:ap-south-1:918870682888:task-definition/fieldzilla-production-migration:[1-9][0-9]*")
POLICY_NAME = "FieldzillaPr1026ApiOnlyDeploy"
ROLE_NAME = "SynergieFieldzillaProductionApiOnlyDeploy"
ACCOUNT = "918870682888"
RESOURCE = f"arn:aws:ecs:ap-south-1:{ACCOUNT}:task-definition/fieldzilla-production-api:*"
STATIC = Path(__file__).with_name("api_only_static_policy.json")
SHA = re.compile(r"[0-9a-f]{40}")
MAX_WINDOW = timedelta(hours=2)
# v39: the migration grants (run + pass) and the registration grant are separated by ABSOLUTE time, inside ONE policy written ONCE: the migration statements stop at
# T1, the registration statement starts at T2 = T1 + SEPARATION_SECONDS. IAM evaluates aws:CurrentTime on the request, so no policy replacement, no propagation wait and no
# second write exist; the two can never both allow a request (skew between AWS clocks is seconds; the margin is minutes).
SEPARATION_SECONDS = 300
BIND_TO_RUN_GAP_SECONDS = 300          # bound on the time between the bind and the start of the migration (same workflow run)
MIN_DEPLOY_SECONDS = 1800              # the registration window must leave at least this long before the owner expiry; the runner's own time budget is the real check
STAMP = "%Y-%m-%dT%H:%M:%SZ"


class BinderRefusal(Exception):
    pass


def static_statements():
    doc = json.loads(STATIC.read_text())
    return doc["Statement"]


def render_binding(manifest, expires_at, *, now=None, not_before=None):
    """The single release statement, derived only from the approved manifest and the approval expiry."""
    pr, source, head = manifest.get("promotion_pr"), manifest.get("source_sha"), manifest.get("head_sha")
    if type(pr) is not int or pr < 1 or not isinstance(source, str) or not SHA.fullmatch(source) or source != head:
        raise BinderRefusal("Manifest release identity is malformed")
    expiry = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    now = now or datetime.now(UTC)
    if expiry.utcoffset() is None or not now < expiry <= now + MAX_WINDOW:
        raise BinderRefusal("Approval expiry must be in the future and within two hours")
    statement = {
        "Sid": RELEASE_SID,
        "Effect": "Allow",
        "Action": "ecs:RegisterTaskDefinition",
        "Resource": RESOURCE,
        "Condition": {
            "BoolIfExists": {"ecs:privileged": "false"},
            "StringEquals": {
                "aws:RequestTag/environment": "production",
                "aws:RequestTag/promotion-pr": str(pr),
                "aws:RequestTag/source-sha": source,
            },
            "DateLessThan": {"aws:CurrentTime": expiry.astimezone(UTC).strftime(STAMP)},
        },
    }
    if not_before is not None:
        statement["Condition"]["DateGreaterThan"] = {"aws:CurrentTime": not_before}
    return statement


def migration_revision(manifest):
    """The exact migration task-definition revision an approved manifest authorises, or None when it carries no online migration."""
    expansion = manifest.get("compatible_expansion")
    if expansion is None:
        return None
    arn = expansion.get("migration_task_definition") if isinstance(expansion, dict) else None
    if not isinstance(arn, str) or not MIGRATION_TD.fullmatch(arn):
        raise BinderRefusal("Manifest migration task definition is not one exact production migration revision")
    return arn


def render_run_binding(manifest, expires_at, *, now=None, until=None):
    """v28: ecs:RunTask on exactly the one approved migration revision, in the production cluster, expiring with the approval. Never StopTask, never another revision."""
    arn = migration_revision(manifest)
    if arn is None:
        raise BinderRefusal("Manifest carries no online migration")
    register = render_binding(manifest, expires_at, now=now)           # same identity and expiry validation as the registration statement
    return {
        "Sid": RUN_SID,
        "Effect": "Allow",
        "Action": "ecs:RunTask",
        "Resource": [arn],
        "Condition": {
            "ArnEquals": {"ecs:cluster": CLUSTER_ARN},
            "DateLessThan": {"aws:CurrentTime": until} if until else register["Condition"]["DateLessThan"],
        },
    }


def render_pass_binding(manifest, expires_at, *, now=None, until=None):
    """v34: iam:PassRole of exactly the migration execution role to ecs-tasks, present only with a migration, expiring with the approval."""
    if migration_revision(manifest) is None:
        raise BinderRefusal("Manifest carries no online migration")
    register = render_binding(manifest, expires_at, now=now)           # same identity and expiry validation
    return {
        "Sid": PASS_SID,
        "Effect": "Allow",
        "Action": "iam:PassRole",
        "Resource": [MIGRATION_ROLE_ARN],
        "Condition": {
            "StringEquals": {"iam:PassedToService": "ecs-tasks.amazonaws.com"},
            "DateLessThan": {"aws:CurrentTime": until} if until else register["Condition"]["DateLessThan"],
        },
    }


def _stamp(moment):
    return moment.astimezone(UTC).strftime(STAMP)


def _parse(stamp):
    return datetime.strptime(stamp, STAMP).replace(tzinfo=UTC)


def migration_windows(expires_at, *, now=None, migration_until=None):
    """(T1, T2): the migration statements end at T1, the registration statement starts at T2 = T1 + SEPARATION. T1 is derived from the bind time and the
    runner's own migration allowance unless it is read back from a live binding."""
    from migration_step import MIGRATION_ALLOWANCE
    now = now or datetime.now(UTC)
    t1 = _parse(migration_until) if migration_until else (now + timedelta(seconds=BIND_TO_RUN_GAP_SECONDS + MIGRATION_ALLOWANCE)).replace(microsecond=0)
    t2 = t1 + timedelta(seconds=SEPARATION_SECONDS)
    expiry = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    if not t2 + timedelta(seconds=MIN_DEPLOY_SECONDS) <= expiry:
        raise BinderRefusal("The approval window is too short for the migration, the separation and the deploy")
    return _stamp(t1), _stamp(t2)


def render_bindings(manifest, expires_at, *, now=None, migration_until=None):
    if migration_revision(manifest) is None:
        return [render_binding(manifest, expires_at, now=now)]
    t1, t2 = migration_windows(expires_at, now=now, migration_until=migration_until)
    return [render_binding(manifest, expires_at, now=now, not_before=t2),
            render_run_binding(manifest, expires_at, now=now, until=t1),
            render_pass_binding(manifest, expires_at, now=now, until=t1)]


def _at(statement, key):
    return (((statement or {}).get("Condition") or {}).get(key) or {}).get("aws:CurrentTime")


def registration_not_before(policy_document):
    """The T2 stamp of the live registration statement, or None when it has no start bound (a release without a migration)."""
    return _at(live_state(policy_document)[0], "DateGreaterThan")


def migration_until(policy_document):
    """The T1 stamp of the live migration statements, or None."""
    return _at(live_state(policy_document)[1], "DateLessThan")


def _canon(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def live_state(policy_document):
    """(registration, run, pass) of the live policy; the static base must be exact and each release statement present at most once.

    v39: a registration statement may share the document with the migration run/pass statements ONLY when it provably cannot overlap them: it starts at least
    SEPARATION_SECONDS after the migration statements end, and run and pass end together."""
    if not isinstance(policy_document, dict) or policy_document.get("Version") != "2012-10-17":
        raise BinderRefusal("Live policy document is malformed")
    statements = policy_document.get("Statement")
    if not isinstance(statements, list):
        raise BinderRefusal("Live policy statements are malformed")
    others = [s for s in statements if s.get("Sid") not in RELEASE_SIDS]
    releases = [s for s in statements if s.get("Sid") == RELEASE_SID]
    runs = [s for s in statements if s.get("Sid") == RUN_SID]
    passes = [s for s in statements if s.get("Sid") == PASS_SID]
    if len(releases) > 1 or len(runs) > 1 or len(passes) > 1:
        raise BinderRefusal("Live policy holds more than one release statement")
    if sorted(map(_canon, others)) != sorted(map(_canon, static_statements())):
        raise BinderRefusal("Live policy differs from the reviewed static base")
    if (runs or passes) and not releases:
        raise BinderRefusal("Live policy holds a migration run or pass statement without a registration statement")
    if bool(runs) != bool(passes):
        raise BinderRefusal("Live policy holds only one of the migration run and pass statements")
    if runs:
        ends, start = _at(runs[0], "DateLessThan"), _at(releases[0], "DateGreaterThan")
        try:
            disjoint = (ends == _at(passes[0], "DateLessThan") and _parse(start) >= _parse(ends) + timedelta(seconds=SEPARATION_SECONDS))
        except (TypeError, ValueError):
            disjoint = False
        if not disjoint:
            raise BinderRefusal("The registration statement is not separated in time from the migration run and pass statements")
    return (releases[0] if releases else None, runs[0] if runs else None, passes[0] if passes else None)


def check_existing(policy_document):
    """The registration statement of the live policy, if any (the whole document is validated)."""
    return live_state(policy_document)[0]


def _expired(statement, now):
    stamp = _at(statement, "DateLessThan")
    try:
        return _parse(stamp) <= now
    except (TypeError, ValueError):
        return False            # a statement whose expiry cannot be read is treated as live


def existing_run_statement(policy_document):
    """The earlier migration run statement, if any (check_existing has already validated the document)."""
    runs = [s for s in policy_document.get("Statement", []) if s.get("Sid") == RUN_SID]
    return runs[0] if runs else None


def existing_pass_statement(policy_document):
    passes = [s for s in policy_document.get("Statement", []) if s.get("Sid") == PASS_SID]
    return passes[0] if passes else None


BOUNDARY_ARN = f"arn:aws:iam::{ACCOUNT}:policy/SynergieFieldzillaProductionApiOnlyDeployBoundary"


BOUNDARY_DOCUMENT = Path(__file__).with_name("deploy_role_boundary.json")


def check_boundary_content(aws):
    """The attached boundary policy's live default version must equal the reviewed document, not just its ARN."""
    meta = aws("iam", "get-policy", {"PolicyArn": BOUNDARY_ARN}).get("Policy", {})
    version = meta.get("DefaultVersionId")
    if not isinstance(version, str):
        raise BinderRefusal("Permission boundary has no default version")
    live = aws("iam", "get-policy-version", {"PolicyArn": BOUNDARY_ARN, "VersionId": version}).get("PolicyVersion", {})
    if _canon(live.get("Document")) != _canon(json.loads(BOUNDARY_DOCUMENT.read_text())):
        raise BinderRefusal("Permission boundary content differs from the reviewed document")


def check_role_shape(aws):
    """The deploy role must carry exactly its permission boundary and its one inline policy.

    IAM cannot limit the policy NAME a binder writes, so this is the preventive and detective control:
    any other inline policy, any attached managed policy, or a missing or different boundary stops the bind.
    """
    role = aws("iam", "get-role", {"RoleName": ROLE_NAME}).get("Role", {})
    if role.get("PermissionsBoundary", {}).get("PermissionsBoundaryArn") != BOUNDARY_ARN:
        raise BinderRefusal("Deploy role does not carry the approved permission boundary")
    check_boundary_content(aws)
    inline = aws("iam", "list-role-policies", {"RoleName": ROLE_NAME}).get("PolicyNames")
    if inline != [POLICY_NAME]:
        raise BinderRefusal("Deploy role has unexpected inline policies")
    attached = aws("iam", "list-attached-role-policies", {"RoleName": ROLE_NAME}).get("AttachedPolicies")
    if attached != []:
        raise BinderRefusal("Deploy role has unexpected attached managed policies")


REPOSITORY_ID, OWNER_ID = "1315697868", "209829096"
DEPLOY_WORKFLOW = "Synergie-ITCI/.github/.github/workflows/fieldzilla-production-api-only.yml"


def expected_deploy_trust(executor_tag):
    """The only trust the deploy role may have: this repository, production environment, main, the exact executor tag."""
    host = "token.actions.githubusercontent.com"
    return {"Version": "2012-10-17", "Statement": [{
        "Effect": "Allow",
        "Principal": {"Federated": f"arn:aws:iam::{ACCOUNT}:oidc-provider/{host}"},
        "Action": "sts:AssumeRoleWithWebIdentity",
        "Condition": {"StringEquals": {
            f"{host}:repository_owner_id": OWNER_ID, f"{host}:repository_id": REPOSITORY_ID,
            f"{host}:sub": f"repo:Synergie-ITCI@{OWNER_ID}/programme-management-platform@{REPOSITORY_ID}:environment:synergie-app-production",
            f"{host}:environment": "synergie-app-production",
            f"{host}:job_workflow_ref": f"{DEPLOY_WORKFLOW}@refs/tags/{executor_tag}",
            f"{host}:ref": "refs/heads/main", f"{host}:aud": "sts.amazonaws.com"}}}]}


def assert_role_state(aws, manifest, executor_tag, *, expires_at=None, now=None):
    """Immediately before privileged use: the whole deploy role is exactly what was approved.

    Boundary, inline policy set, managed attachments and trust policy are enumerated and compared, then
    the live release binding must be this manifest's and unexpired. Returns the binding expiry.
    """
    check_role_shape(aws)
    role = aws("iam", "get-role", {"RoleName": ROLE_NAME}).get("Role", {})
    if _canon(role.get("AssumeRolePolicyDocument")) != _canon(expected_deploy_trust(executor_tag)):
        raise BinderRefusal("Deploy role trust differs from the approved executor trust")
    return assert_binding_current(aws, manifest, expires_at=expires_at, now=now)


def bind(aws, manifest, expires_at, *, now=None):
    """Verify state, write the ONE time-separated binding once, read it back. `aws` is a callable (service, action, request)->dict."""
    current = now or datetime.now(UTC)
    statements = render_bindings(manifest, expires_at, now=now)
    check_role_shape(aws)
    before = aws("iam", "get-role-policy", {"RoleName": ROLE_NAME, "PolicyName": POLICY_NAME})
    registration, run, pass_ = live_state(before.get("PolicyDocument"))
    # A previous release's statements may be replaced only when they cannot be live on any replica: expired. (A same-kind previous registration of a release
    # without a migration is replaceable as before; a migration release, or a live migration statement, needs everything expired.)
    previous = (registration, run, pass_) if len(statements) > 1 else (run, pass_)
    if any(p is not None and not _expired(p, current) for p in previous):
        raise BinderRefusal("A previous release statement is still live; it must expire before a new binding is written")
    document = {"Version": "2012-10-17", "Statement": copy.deepcopy(static_statements()) + statements}
    aws("iam", "put-role-policy", {
        "RoleName": ROLE_NAME, "PolicyName": POLICY_NAME, "PolicyDocument": json.dumps(document),
    })
    after = aws("iam", "get-role-policy", {"RoleName": ROLE_NAME, "PolicyName": POLICY_NAME})
    if _canon(after.get("PolicyDocument")) != _canon(document):
        raise BinderRefusal("Read-back differs from the written binding")
    check_role_shape(aws)
    return {
        "role": ROLE_NAME, "policy": POLICY_NAME, "promotion_pr": manifest["promotion_pr"],
        "source_sha": manifest["source_sha"], "expires_at": expires_at,
        "previous_release_statement": registration,
        "migration_run_resource": statements[1]["Resource"][0] if len(statements) > 1 else None,
        "migration_until": _at(statements[1], "DateLessThan") if len(statements) > 1 else None,
        "registration_not_before": _at(statements[0], "DateGreaterThan"),
        "before_sha256": hashlib.sha256(_canon(before["PolicyDocument"]).encode()).hexdigest(),
        "after_sha256": hashlib.sha256(_canon(document).encode()).hexdigest(),
    }


def _same_instant(a, b):
    try:
        left = datetime.fromisoformat(a.replace("Z", "+00:00"))
        right = datetime.fromisoformat(b.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return False
    return left.utcoffset() is not None and right.utcoffset() is not None and left == right


def assert_binding_current(aws, manifest, *, expires_at=None, now=None):
    """Deploy-side preflight: the live binding is exactly this manifest's, time-separated, and still inside the owner window."""
    live = aws("iam", "get-role-policy", {"RoleName": ROLE_NAME, "PolicyName": POLICY_NAME})
    release = check_existing(live.get("PolicyDocument"))
    if release is None:
        raise BinderRefusal("No release binding is present")
    expires = _at(release, "DateLessThan")
    if expires_at is not None and not _same_instant(expires, expires_at):
        raise BinderRefusal("Live binding expiry differs from the verified owner receipt's expiry")
    until = migration_until(live.get("PolicyDocument"))
    expected = render_bindings(manifest, expires, now=(now or datetime.now(UTC)), migration_until=until)
    live_run = existing_run_statement(live.get("PolicyDocument"))
    if _canon(release) != _canon(expected[0]):
        raise BinderRefusal("Live release binding is not this manifest's")
    if _canon(live_run) != _canon(expected[1] if len(expected) > 1 else None):          # exactly the approved migration revision, or none at all
        raise BinderRefusal("Live migration run binding is not this manifest's")
    if _canon(existing_pass_statement(live.get("PolicyDocument"))) != _canon(expected[2] if len(expected) > 2 else None):   # the role may be passed only with the matching run grant
        raise BinderRefusal("Live migration pass binding is not this manifest's")
    return expires
