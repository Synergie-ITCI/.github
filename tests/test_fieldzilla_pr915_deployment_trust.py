"""Reviewed deployment OIDC trust changes only its immutable executor pin."""

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class FieldzillaPr915DeploymentTrustTests(unittest.TestCase):
    def test_rc483_deploy_trust_changes_only_immutable_workflow_ref(self):
        old = json.loads(
            (ROOT / "iam/fieldzilla-pr957-rc482-deploy-trust.json").read_text()
        )
        new = json.loads(
            (ROOT / "iam/fieldzilla-pr957-rc483-deploy-trust.json").read_text()
        )
        key = "token.actions.githubusercontent.com:job_workflow_ref"
        condition = new["Statement"][0]["Condition"]["StringEquals"]
        self.assertEqual(
            condition[key],
            "Synergie-ITCI/.github/.github/workflows/fieldzilla-production-application.yml@refs/tags/pr-qa-v1-rc483",
        )
        old["Statement"][0]["Condition"]["StringEquals"][key] = condition[key]
        self.assertEqual(new, old)

    def test_rc482_deploy_trust_changes_only_immutable_workflow_ref(self):
        old = json.loads(
            (ROOT / "iam/fieldzilla-pr938-rc476-deploy-trust.json").read_text()
        )
        new = json.loads(
            (ROOT / "iam/fieldzilla-pr957-rc482-deploy-trust.json").read_text()
        )
        key = "token.actions.githubusercontent.com:job_workflow_ref"
        condition = new["Statement"][0]["Condition"]["StringEquals"]
        self.assertEqual(
            condition[key],
            "Synergie-ITCI/.github/.github/workflows/fieldzilla-production-application.yml@refs/tags/pr-qa-v1-rc482",
        )
        old["Statement"][0]["Condition"]["StringEquals"][key] = condition[key]
        self.assertEqual(new, old)

    def test_rc476_deploy_trust_changes_only_immutable_workflow_ref(self):
        old = json.loads(
            (ROOT / "iam/fieldzilla-pr929-rc471-deploy-trust.json").read_text()
        )
        new = json.loads(
            (ROOT / "iam/fieldzilla-pr938-rc476-deploy-trust.json").read_text()
        )
        key = "token.actions.githubusercontent.com:job_workflow_ref"
        condition = new["Statement"][0]["Condition"]["StringEquals"]
        self.assertEqual(
            condition[key],
            "Synergie-ITCI/.github/.github/workflows/fieldzilla-production-application.yml@refs/tags/pr-qa-v1-rc476",
        )
        old["Statement"][0]["Condition"]["StringEquals"][key] = condition[key]
        self.assertEqual(new, old)

    def test_rc471_deploy_trust_changes_only_immutable_workflow_ref(self):
        old = json.loads(
            (ROOT / "iam/fieldzilla-pr923-rc468-deploy-trust.json").read_text()
        )
        new = json.loads(
            (ROOT / "iam/fieldzilla-pr929-rc471-deploy-trust.json").read_text()
        )
        key = "token.actions.githubusercontent.com:job_workflow_ref"
        condition = new["Statement"][0]["Condition"]["StringEquals"]
        self.assertEqual(
            condition[key],
            "Synergie-ITCI/.github/.github/workflows/fieldzilla-production-application.yml@refs/tags/pr-qa-v1-rc471",
        )
        old["Statement"][0]["Condition"]["StringEquals"][key] = condition[key]
        self.assertEqual(new, old)

    def test_rc468_changes_only_the_reviewed_pr923_executor_pin(self):
        old = json.loads(
            (ROOT / "iam/fieldzilla-pr915-rc464-deploy-trust.json").read_text()
        )
        new = json.loads(
            (ROOT / "iam/fieldzilla-pr923-rc468-deploy-trust.json").read_text()
        )
        key = "token.actions.githubusercontent.com:job_workflow_ref"
        condition = new["Statement"][0]["Condition"]["StringEquals"]
        self.assertEqual(
            condition[key],
            "Synergie-ITCI/.github/.github/workflows/fieldzilla-production-application.yml@refs/tags/pr-qa-v1-rc468",
        )
        old["Statement"][0]["Condition"]["StringEquals"][key] = condition[key]
        self.assertEqual(new, old)

    def test_rc463_preserves_exact_production_security_conditions(self):
        old = json.loads(
            (ROOT / "iam/fieldzilla-pr893-rc457-deploy-trust.json").read_text()
        )
        new = json.loads(
            (ROOT / "iam/fieldzilla-pr915-rc463-deploy-trust.json").read_text()
        )
        key = "token.actions.githubusercontent.com:job_workflow_ref"
        condition = new["Statement"][0]["Condition"]["StringEquals"]
        self.assertEqual(
            condition[key],
            "Synergie-ITCI/.github/.github/workflows/fieldzilla-production-application.yml@refs/tags/pr-qa-v1-rc463",
        )
        old["Statement"][0]["Condition"]["StringEquals"][key] = condition[key]
        self.assertEqual(new, old)

    def test_rc464_changes_only_the_reviewed_executor_pin(self):
        old = json.loads(
            (ROOT / "iam/fieldzilla-pr915-rc463-deploy-trust.json").read_text()
        )
        new = json.loads(
            (ROOT / "iam/fieldzilla-pr915-rc464-deploy-trust.json").read_text()
        )
        key = "token.actions.githubusercontent.com:job_workflow_ref"
        condition = new["Statement"][0]["Condition"]["StringEquals"]
        self.assertEqual(
            condition[key],
            "Synergie-ITCI/.github/.github/workflows/fieldzilla-production-application.yml@refs/tags/pr-qa-v1-rc464",
        )
        old["Statement"][0]["Condition"]["StringEquals"][key] = condition[key]
        self.assertEqual(new, old)


if __name__ == "__main__":
    unittest.main()
