"""The chain-capable executor release changes only the immutable workflow identity in the deploy trust."""

import json
import unittest
from pathlib import Path

IAM = Path(__file__).resolve().parents[1] / "iam"
KEY = "token.actions.githubusercontent.com:job_workflow_ref"


class FieldzillaPr284ExecutorTrustTests(unittest.TestCase):
    def test_trust_changes_only_immutable_workflow_ref(self):
        old = json.loads((IAM / "fieldzilla-pr974-rc500-deploy-trust.json").read_text())
        new = json.loads((IAM / "fieldzilla-pr284-rc581-deploy-trust.json").read_text())
        values = new["Statement"][0]["Condition"]["StringEquals"]
        self.assertEqual(
            values[KEY],
            "Synergie-ITCI/.github/.github/workflows/fieldzilla-production-application.yml@refs/tags/pr-qa-v1-rc581",
        )
        old["Statement"][0]["Condition"]["StringEquals"][KEY] = values[KEY]
        self.assertEqual(new, old)


if __name__ == "__main__":
    unittest.main()
