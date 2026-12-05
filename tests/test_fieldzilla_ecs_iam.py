import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import fieldzilla_ecs_iam as iam  # noqa: E402


class ComponentIamTests(unittest.TestCase):
    def test_all_four_scopes_are_exact_and_worker_free(self):
        for component in ("fieldzilla-admin", "fieldzilla-api"):
            for environment in ("staging", "production"):
                with self.subTest(component=component, environment=environment):
                    trust, policy = iam.documents(component, environment, "a" * 40)
                    subject = trust["Statement"][0]["Condition"]["StringEquals"]
                    self.assertEqual(subject["token.actions.githubusercontent.com:sub"],
                                     f"{iam.APP_REPO_SUBJECT}:environment:{component}-{environment}")
                    self.assertTrue(subject["token.actions.githubusercontent.com:job_workflow_ref"].endswith("a" * 40))
                    serialized = str(policy).lower()
                    self.assertNotIn("worker", serialized)
                    self.assertNotIn("autoscaling:", serialized)
                    self.assertNotIn("ssm:", serialized)
                    writes = [s for s in policy["Statement"] if s["Action"] in
                              ("ecs:UpdateService", "ecs:RegisterTaskDefinition")]
                    self.assertEqual(len(writes), 2)
                    for statement in writes:
                        self.assertIn("admin-web" if component == "fieldzilla-admin" else "api",
                                      statement["Resource"])
                    if environment == "production":
                        self.assertNotIn("ecr:putimage", serialized)
                    else:
                        self.assertIn("ecr:putimage", serialized)

    def test_unregistered_component_and_nonimmutable_workflow_ref_denied(self):
        with self.assertRaises(ValueError):
            iam.documents("fieldzilla-worker", "staging", "a" * 40)
        with self.assertRaises(ValueError):
            iam.documents("fieldzilla-admin", "production", "main")


if __name__ == "__main__":
    unittest.main()
