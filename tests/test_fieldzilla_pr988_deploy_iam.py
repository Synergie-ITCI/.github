"""The PR #988 deploy role changes only reviewed source identities."""

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IAM = ROOT / "iam"


class FieldzillaPr988DeployIamTests(unittest.TestCase):
    def test_trust_changes_only_immutable_workflow_ref(self):
        old = json.loads((IAM / "fieldzilla-pr983-rc492-deploy-trust.json").read_text())
        new = json.loads((IAM / "fieldzilla-pr988-rc496-deploy-trust.json").read_text())
        key = "token.actions.githubusercontent.com:job_workflow_ref"
        values = new["Statement"][0]["Condition"]["StringEquals"]
        self.assertEqual(values[key],
                         "Synergie-ITCI/.github/.github/workflows/fieldzilla-production-application.yml@refs/tags/pr-qa-v1-rc496")
        old["Statement"][0]["Condition"]["StringEquals"][key] = values[key]
        self.assertEqual(new, old)

    def test_policy_changes_only_source_and_snapshot(self):
        old = (IAM / "fieldzilla-pr983-owner-preview-deploy-policy.json").read_text()
        new = (IAM / "fieldzilla-pr988-owner-chart-deploy-policy.json").read_text()
        expected = old.replace(
            "a374e017873ee0ba2a230a6fea6577cbbc61df49",
            "a3f0e75aa6bded702a8f8b3bbdd5c7b764d7218f",
        ).replace(
            "fieldzilla-production-pre-owner-v3-preview-20261202-1235z",
            "fieldzilla-production-pre-owner-v3-chart-20261202-1517z",
        )
        self.assertEqual(json.loads(new), json.loads(expected))


if __name__ == "__main__":
    unittest.main()
