"""Release binder entry point: verify the owner approval (never consume it), then bind.

`verify` runs before any AWS credential exists. `bind` runs with the binder role, which can only read and
write one inline policy on one role; this adapter additionally refuses any other IAM action or target.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

import release_binder as rb
from api_only_runner import load
from api_only_rollout import UnsafeRollout


class BinderAws:
    ALLOWED = {("iam", "get-role-policy"), ("iam", "put-role-policy")}
    READ_ROLE = {("iam", "get-role"), ("iam", "list-role-policies"), ("iam", "list-attached-role-policies")}

    READ_BOUNDARY = {("iam", "get-policy"), ("iam", "get-policy-version")}

    def __call__(self, service, action, request):
        if (service, action) in self.READ_BOUNDARY:
            if request.get("PolicyArn") != rb.BOUNDARY_ARN or set(request) - {"PolicyArn", "VersionId"}:
                raise UnsafeRollout("Binder may only read the approved boundary policy")
        elif (service, action) in self.READ_ROLE:
            if set(request) != {"RoleName"} or request["RoleName"] != rb.ROLE_NAME:
                raise UnsafeRollout("Binder may only inspect the one deploy role")
        elif (service, action) not in self.ALLOWED:
            raise UnsafeRollout("AWS action is outside binder authority")
        elif request.get("RoleName") != rb.ROLE_NAME or request.get("PolicyName") != rb.POLICY_NAME:
            raise UnsafeRollout("Binder may only touch its one designated policy")
        result = subprocess.run(
            ["aws", service, action, "--output", "json", "--no-cli-pager", "--cli-input-json", json.dumps(request)],
            capture_output=True, text=True, check=False, timeout=60,
            env={**os.environ, "AWS_MAX_ATTEMPTS": "1"},
        )
        if result.returncode:
            raise UnsafeRollout(f"AWS {service}/{action} failed; no automatic retry")
        return json.loads(result.stdout or "{}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("verify", "bind"))
    for name in ("artifact-id", "artifact-run-id", "manifest-sha256", "approval-comment-id",
                 "expires-at", "central-sha", "caller-sha"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--report")
    args = parser.parse_args(argv)
    args.artifact_id, args.artifact_run_id = int(args.artifact_id), int(args.artifact_run_id)
    args.approval_comment_id = int(args.approval_comment_id)
    manifest, receipt = load(args, operation="rollout")  # verifies owner approval; never consumes
    if args.mode == "verify":
        print("Owner approval verified and unconsumed; no AWS call made")
        return 0
    if not args.report:
        raise SystemExit("bind requires --report")
    audit = rb.bind(BinderAws(), manifest, args.expires_at)
    with open(args.report, "x", encoding="utf-8") as handle:
        json.dump(audit, handle, sort_keys=True)
    print("Release binding written and read back")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (rb.BinderRefusal, UnsafeRollout, ValueError):
        print("Binder stopped; nothing further was changed", file=sys.stderr)
        sys.exit(1)
