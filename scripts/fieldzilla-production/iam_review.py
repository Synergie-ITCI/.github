"""Prepare the per-release IAM review package; never applies anything.

The per-release least-privilege policy stays per release (its source-sha request tag, log prefix,
container instance, snapshot and digests are the privilege boundary). What is automated is the
preparation: render the exact policy from the approved manifest (application_iam.deployment_policy),
hash it, and compare it with the policy currently attached, flagging any widening. The owner still
reviews and applies it (bin/aws-owner); nothing here has AWS credentials or performs a call.
"""

from __future__ import annotations

import hashlib
import json
import sys

from application_iam import deployment_policy


def _index(policy):
    rows = {}
    for statement in policy.get("Statement", []):
        if statement.get("Sid") in rows:
            raise ValueError("Policy has a duplicate Sid")
        rows[statement["Sid"]] = statement
    return rows


def _as_list(value):
    return [value] if isinstance(value, str) else list(value)


def widening(current, proposed):
    """Statements that grant more than current: a new action, a wildcard resource, or lost condition."""
    old, new, findings = _index(current), _index(proposed), []
    for sid, statement in new.items():
        if statement.get("Effect") != "Allow":
            findings.append(f"{sid}: not an Allow statement")
        if "*" in _as_list(statement["Resource"]):
            findings.append(f"{sid}: Resource '*'")
        if any(a == "*" or a.endswith(":*") for a in _as_list(statement["Action"])):
            findings.append(f"{sid}: wildcard Action")
        before = old.get(sid)
        if before is None:
            findings.append(f"{sid}: new statement")
            continue
        extra = set(_as_list(statement["Action"])) - set(_as_list(before["Action"]))
        if extra:
            findings.append(f"{sid}: new actions {sorted(extra)}")
        if before.get("Condition") and not statement.get("Condition"):
            findings.append(f"{sid}: condition removed")
    return findings


def prepare(manifest, current=None):
    policy = deployment_policy(manifest)
    body = json.dumps(policy, sort_keys=True, separators=(",", ":")).encode()
    changed = None
    if current is not None:
        old = _index(current)
        changed = sorted(sid for sid, s in _index(policy).items() if old.get(sid) != s)
    return {
        "policy": policy,
        "policy_sha256": hashlib.sha256(body).hexdigest(),
        "changed_statements": changed,
        "widening": widening(current, policy) if current is not None else None,
        "applied": False,
    }


if __name__ == "__main__":
    manifest = json.load(open(sys.argv[1]))
    current = json.load(open(sys.argv[2])) if len(sys.argv) > 2 else None
    print(json.dumps(prepare(manifest, current), indent=2, sort_keys=True))
