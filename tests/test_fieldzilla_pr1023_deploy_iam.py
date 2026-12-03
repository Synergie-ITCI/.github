"""Owner v3 rollout roles stay confined to one ECS service each."""

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IAM = ROOT / "iam"
MERGE = "8b28ff26cba8e54ca61e156004621b46bb7c1156"


class OwnerDashboardDeployIamTests(unittest.TestCase):
    def test_api_and_admin_roles_are_separate_and_exact(self):
        for kind, service in (("api", "fieldzilla-production-api"),
                              ("admin", "fieldzilla-production-admin-web")):
            with self.subTest(kind=kind):
                policy = json.loads((IAM / f"fieldzilla-pr1023-{kind}-only-deploy-policy.json").read_text())
                statements = policy["Statement"]
                updates = [row for row in statements if "ecs:UpdateService" in row["Action"]]
                registrations = [row for row in statements if "ecs:RegisterTaskDefinition" in row["Action"]]
                self.assertEqual(len(updates), 1)
                self.assertEqual(len(registrations), 1)
                self.assertEqual(updates[0]["Resource"],
                                 f"arn:aws:ecs:ap-south-1:918870682888:service/fieldzilla-production/{service}")
                self.assertEqual(registrations[0]["Resource"],
                                 f"arn:aws:ecs:ap-south-1:918870682888:task-definition/{service}:*")
                tags = registrations[0]["Condition"]["StringEquals"]
                self.assertEqual(tags["aws:RequestTag/source-sha"], MERGE)
                self.assertEqual(tags["aws:RequestTag/promotion-pr"], "1023")
                self.assertNotIn("worker", json.dumps(policy).lower())
                self.assertFalse(any("autoscaling:UpdateAutoScalingGroup" in str(row["Action"])
                                     for row in statements))

    def test_oidc_trust_is_main_and_exact_reusable_workflow(self):
        for kind in ("api", "admin"):
            with self.subTest(kind=kind):
                template = (IAM / f"fieldzilla-pr1023-{kind}-only-deploy-trust.template.json").read_text()
                self.assertEqual(template.count("${IMMUTABLE_RELEASE_TAG}"), 1)
                trust = json.loads(template.replace("${IMMUTABLE_RELEASE_TAG}", "pr-qa-v1-rc509"))
                condition = trust["Statement"][0]["Condition"]["StringEquals"]
                self.assertEqual(condition["token.actions.githubusercontent.com:ref"], "refs/heads/main")
                self.assertEqual(condition["token.actions.githubusercontent.com:environment"],
                                 "synergie-app-production")
                self.assertEqual(condition["token.actions.githubusercontent.com:job_workflow_ref"],
                                 f"Synergie-ITCI/.github/.github/workflows/fieldzilla-production-{kind}-only.yml@refs/tags/pr-qa-v1-rc509")


if __name__ == "__main__":
    unittest.main()
