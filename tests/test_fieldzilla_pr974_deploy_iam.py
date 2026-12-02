"""The PR #974 deploy role changes only reviewed source identities."""

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IAM = ROOT / "iam"


class FieldzillaPr974DeployIamTests(unittest.TestCase):
    def test_trust_changes_only_immutable_workflow_ref(self):
        old = json.loads((IAM / "fieldzilla-pr988-rc496-deploy-trust.json").read_text())
        new = json.loads((IAM / "fieldzilla-pr974-rc500-deploy-trust.json").read_text())
        key = "token.actions.githubusercontent.com:job_workflow_ref"
        values = new["Statement"][0]["Condition"]["StringEquals"]
        self.assertEqual(
            values[key],
            "Synergie-ITCI/.github/.github/workflows/fieldzilla-production-application.yml@refs/tags/pr-qa-v1-rc500",
        )
        old["Statement"][0]["Condition"]["StringEquals"][key] = values[key]
        self.assertEqual(new, old)

    def test_policy_changes_only_source_and_snapshot(self):
        old = (IAM / "fieldzilla-pr988-owner-chart-deploy-policy.json").read_text()
        new = (IAM / "fieldzilla-pr974-mobile-api-deploy-policy.json").read_text()
        expected = old.replace(
            "a3f0e75aa6bded702a8f8b3bbdd5c7b764d7218f",
            "d87e6471d98bbcb5c72d5981dfdc516d01d54d57",
        ).replace(
            "fieldzilla-production-pre-owner-v3-chart-20261202-1517z",
            "fieldzilla-production-pre-mobile-backend-20261202-2057z",
        )
        self.assertEqual(json.loads(new), json.loads(expected))


if __name__ == "__main__":
    unittest.main()
