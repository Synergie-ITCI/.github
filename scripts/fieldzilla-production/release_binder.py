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
POLICY_NAME = "FieldzillaPr1026ApiOnlyDeploy"
ROLE_NAME = "SynergieFieldzillaProductionApiOnlyDeploy"
ACCOUNT = "918870682888"
RESOURCE = f"arn:aws:ecs:ap-south-1:{ACCOUNT}:task-definition/fieldzilla-production-api:*"
STATIC = Path(__file__).with_name("api_only_static_policy.json")
SHA = re.compile(r"[0-9a-f]{40}")
MAX_WINDOW = timedelta(hours=2)


class BinderRefusal(Exception):
    pass


def static_statements():
    doc = json.loads(STATIC.read_text())
    return doc["Statement"]


def render_binding(manifest, expires_at, *, now=None):
    """The single release statement, derived only from the approved manifest and the approval expiry."""
    pr, source, head = manifest.get("promotion_pr"), manifest.get("source_sha"), manifest.get("head_sha")
    if type(pr) is not int or pr < 1 or not isinstance(source, str) or not SHA.fullmatch(source) or source != head:
        raise BinderRefusal("Manifest release identity is malformed")
    expiry = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    now = now or datetime.now(UTC)
    if expiry.utcoffset() is None or not now < expiry <= now + MAX_WINDOW:
        raise BinderRefusal("Approval expiry must be in the future and within two hours")
    return {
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
            "DateLessThan": {"aws:CurrentTime": expiry.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")},
        },
    }


def _canon(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def check_existing(policy_document):
    """The live policy must be exactly the static base plus at most one earlier release statement."""
    if not isinstance(policy_document, dict) or policy_document.get("Version") != "2012-10-17":
        raise BinderRefusal("Live policy document is malformed")
    statements = policy_document.get("Statement")
    if not isinstance(statements, list):
        raise BinderRefusal("Live policy statements are malformed")
    others = [s for s in statements if s.get("Sid") != RELEASE_SID]
    releases = [s for s in statements if s.get("Sid") == RELEASE_SID]
    if len(releases) > 1:
        raise BinderRefusal("Live policy holds more than one release statement")
    if sorted(map(_canon, others)) != sorted(map(_canon, static_statements())):
        raise BinderRefusal("Live policy differs from the reviewed static base")
    return releases[0] if releases else None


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
    """Verify state, write the binding, read it back. `aws` is a callable (service, action, request)->dict."""
    statement = render_binding(manifest, expires_at, now=now)
    check_role_shape(aws)
    before = aws("iam", "get-role-policy", {"RoleName": ROLE_NAME, "PolicyName": POLICY_NAME})
    previous = check_existing(before.get("PolicyDocument"))
    document = {"Version": "2012-10-17", "Statement": copy.deepcopy(static_statements()) + [statement]}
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
        "previous_release_statement": previous,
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
    """Deploy-side preflight: the live binding is exactly this manifest's and still in its window."""
    live = aws("iam", "get-role-policy", {"RoleName": ROLE_NAME, "PolicyName": POLICY_NAME})
    release = check_existing(live.get("PolicyDocument"))
    if release is None:
        raise BinderRefusal("No release binding is present")
    cond = release["Condition"]
    expires = cond["DateLessThan"]["aws:CurrentTime"]
    if expires_at is not None and not _same_instant(expires, expires_at):
        raise BinderRefusal("Live binding expiry differs from the verified owner receipt's expiry")
    expected = render_binding(manifest, expires, now=(now or datetime.now(UTC)))
    if _canon(release) != _canon(expected):
        raise BinderRefusal("Live release binding is not this manifest's")
    return expires
