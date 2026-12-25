"""The reviewed boundary document bounds exactly the static base plus the release binding, and nothing writes IAM."""

import copy
import json
import sys
import unittest
from datetime import datetime, UTC
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

import api_only_runner as runner  # noqa: E402
import release_binder as rb  # noqa: E402
import release_binder_runner as brr  # noqa: E402
from api_only_rollout import UnsafeRollout  # noqa: E402

BOUNDARY = json.loads(rb.BOUNDARY_DOCUMENT.read_text())
SIDS = {s["Sid"]: s for s in BOUNDARY["Statement"]}
S = "0" * 40


class BoundaryContentTests(unittest.TestCase):
    def test_every_static_statement_sits_inside_the_boundary_verbatim(self):
        for statement in rb.static_statements():
            with self.subTest(sid=statement["Sid"]):
                self.assertEqual(SIDS[statement["Sid"]], statement)

    def test_the_release_statement_cannot_exceed_the_boundary_maximum(self):
        release = rb.render_binding({"promotion_pr": 1, "head_sha": S, "source_sha": S}, "2026-12-24T20:00:00Z",
                                    now=datetime(2026, 12, 24, 19, 0, tzinfo=UTC))
        maximum = SIDS["ReleaseBindingMaximum"]
        self.assertEqual((release["Action"], release["Resource"]), (maximum["Action"], maximum["Resource"]))
        self.assertNotIn("Condition", maximum)  # the binding is strictly narrower than its ceiling

    def test_no_iam_or_sts_write_is_allowed_and_reads_are_limited_to_two_arns(self):
        allows = [s for s in BOUNDARY["Statement"] if s["Effect"] == "Allow"]
        for s in allows:
            actions = [s["Action"]] if isinstance(s["Action"], str) else s["Action"]
            for action in actions:
                if action.startswith(("iam:", "sts:")):
                    self.assertIn(action.split(":")[1], {"PassRole", "GetRole", "ListRolePolicies",
                                                         "ListAttachedRolePolicies", "GetRolePolicy",
                                                         "GetPolicy", "GetPolicyVersion"}, action)
        deny_reads = SIDS["DenyIamReadsExceptOwnRoleAndBoundary"]
        self.assertEqual(set(deny_reads["NotResource"]), {
            "arn:aws:iam::918870682888:role/SynergieFieldzillaProductionApiOnlyDeploy", rb.BOUNDARY_ARN})
        denied = " ".join(SIDS["DenyIamAndOrgWrites"]["Action"])
        for prefix in ("Put", "Attach", "Update", "Create", "Delete", "Detach", "Tag"):
            self.assertIn(f"iam:{prefix}*", denied)
        self.assertNotIn("iam:PassRole", denied)
        self.assertIn("sts:*", denied)

    def test_the_boundary_is_checked_by_content_not_only_by_arn(self):
        class Iam:
            def __init__(self, doc):
                self.doc = doc

            def __call__(self, service, action, request):
                if action == "get-policy":
                    return {"Policy": {"DefaultVersionId": "v3"}}
                return {"PolicyVersion": {"Document": self.doc}}
        rb.check_boundary_content(Iam(copy.deepcopy(BOUNDARY)))
        widened = copy.deepcopy(BOUNDARY)
        widened["Statement"].append({"Effect": "Allow", "Action": "*", "Resource": "*"})
        removed = copy.deepcopy(BOUNDARY)
        removed["Statement"] = [s for s in removed["Statement"] if not s["Sid"].startswith("DenyIamAndOrg")]
        for bad in (widened, removed, {}):
            with self.assertRaises(rb.BinderRefusal):
                rb.check_boundary_content(Iam(bad))


class AdapterScopeTests(unittest.TestCase):
    def test_deploy_adapter_reads_only_its_own_role_and_boundary(self):
        aws = runner.ApiAws()
        for service, action, request in (
                ("iam", "get-role", {"RoleName": "SomeOtherRole"}),
                ("iam", "get-policy", {"PolicyArn": "arn:aws:iam::aws:policy/AdministratorAccess"}),
                ("iam", "put-role-policy", {"RoleName": rb.ROLE_NAME}),
                ("iam", "update-assume-role-policy", {"RoleName": rb.ROLE_NAME})):
            with self.subTest(action=action), self.assertRaises(UnsafeRollout):
                aws(service, action, request)

    def test_binder_adapter_reads_only_the_approved_boundary(self):
        aws = brr.BinderAws()
        with self.assertRaises(UnsafeRollout):
            aws("iam", "get-policy", {"PolicyArn": "arn:aws:iam::aws:policy/AdministratorAccess"})
        with self.assertRaises(UnsafeRollout):
            aws("iam", "get-policy-version", {"PolicyArn": rb.BOUNDARY_ARN, "VersionId": "v1", "Extra": 1})


if __name__ == "__main__":
    unittest.main()
