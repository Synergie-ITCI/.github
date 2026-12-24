"""The binder workflow and runner can write exactly one policy and cannot deploy; identity is verified first."""

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

import release_binder as rb  # noqa: E402
import release_binder_runner as runner  # noqa: E402
from api_only_rollout import UnsafeRollout  # noqa: E402

WF = (ROOT / ".github/workflows/fieldzilla-production-release-binder.yml").read_text()
DEPLOY = (ROOT / ".github/workflows/fieldzilla-production-api-only.yml").read_text()


class BinderInspectionTests(unittest.TestCase):
    def test_inspection_is_limited_to_the_one_deploy_role(self):
        aws = runner.BinderAws()
        for action in ("get-role", "list-role-policies", "list-attached-role-policies"):
            for request in ({"RoleName": "OtherRole"}, {"RoleName": rb.ROLE_NAME, "PolicyName": rb.POLICY_NAME},
                            {"RoleName": rb.ROLE_NAME, "Extra": 1}):
                with self.subTest(action=action, request=request), self.assertRaisesRegex(UnsafeRollout, "only inspect"):
                    aws("iam", action, request)
        for action in ("list-roles", "get-user", "list-policies", "get-role-policy-versions"):
            with self.assertRaisesRegex(UnsafeRollout, "outside binder authority"):
                aws("iam", action, {"RoleName": rb.ROLE_NAME, "PolicyName": rb.POLICY_NAME})


class BinderAdapterTests(unittest.TestCase):
    def test_only_get_and_put_of_the_one_policy_are_possible(self):
        aws = runner.BinderAws()
        for service, action in (("iam", "attach-role-policy"), ("iam", "put-role-permissions-boundary"),
                                ("iam", "update-assume-role-policy"), ("iam", "create-role"),
                                ("sts", "assume-role"), ("ecs", "update-service"), ("ecr", "put-image")):
            with self.assertRaisesRegex(UnsafeRollout, "outside binder authority"):
                aws(service, action, {})
        for request in ({"RoleName": "OtherRole", "PolicyName": rb.POLICY_NAME},
                        {"RoleName": rb.ROLE_NAME, "PolicyName": "Other"},
                        {"RoleName": runner.rb.ROLE_NAME.replace("ApiOnlyDeploy", "ReleaseBinder"), "PolicyName": rb.POLICY_NAME}):
            with self.assertRaisesRegex(UnsafeRollout, "one designated policy"):
                aws("iam", "put-role-policy", request)


class BinderWorkflowTests(unittest.TestCase):
    def test_identity_is_verified_before_any_aws_credential(self):
        self.assertLess(WF.index("Verify exact caller and immutable workflow identity"),
                        WF.index("configure-aws-credentials"))
        self.assertLess(WF.index("Verify release and unused owner approval before AWS"),
                        WF.index("configure-aws-credentials"))
        for needle in ("refs/heads/main", "workflow_dispatch", "GITHUB_RUN_ATTEMPT'] == '1'",
                       "fieldzilla-production-release-binder.yml@refs/tags/", "job_workflow_sha",
                       "synergie-app-production", "repository_id"):
            self.assertIn(needle, WF)

    def test_it_assumes_only_the_binder_role_and_never_the_deploy_or_publisher_roles(self):
        roles = re.findall(r"role-to-assume: (arn:aws:iam::\d+:role/\w+)", WF)
        self.assertEqual(roles, ["arn:aws:iam::918870682888:role/SynergieFieldzillaProductionReleaseBinder"])

    def test_it_cannot_deploy_and_does_not_consume_the_approval(self):
        for forbidden in ("update-service", "register-task-definition", "api_only_runner.py execute",
                          "api_only_runner.py rollback", "deployments: write", "ecr "):
            self.assertNotIn(forbidden, WF)
        self.assertIn("never consumes", WF)

    def test_it_is_serialised_with_the_deploy(self):
        group = re.search(r"concurrency:\n  group: (\S+)", WF).group(1)
        self.assertEqual(group, re.search(r"concurrency:\n  group: (\S+)", DEPLOY).group(1))
        self.assertIn("cancel-in-progress: false", WF)

    def test_deploy_workflow_cannot_assume_the_binder_role(self):
        self.assertNotIn("ReleaseBinder", DEPLOY)

    def test_no_release_specific_value_is_hardcoded(self):
        self.assertIsNone(re.search(r"\b1[0-9]{3}\b(?!\d)", re.sub(r"rc[0-9]+|918870682888|1315697868|209829096", "", WF)))


if __name__ == "__main__":
    unittest.main()
