import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import fieldzilla_ecs_iam as iam  # noqa: E402


class ComponentIamTests(unittest.TestCase):
    def test_all_four_scopes_are_exact_and_worker_only_in_staging_api(self):
        for component in ("fieldzilla-admin", "fieldzilla-api"):
            for environment in ("staging", "production"):
                with self.subTest(component=component, environment=environment):
                    trust, policy = iam.documents(component, environment, "a" * 40)
                    subject = trust["Statement"][0]["Condition"]["StringEquals"]
                    self.assertEqual(subject["token.actions.githubusercontent.com:sub"],
                                     f"{iam.APP_REPO_SUBJECT}:environment:{component}-{environment}")
                    self.assertTrue(subject["token.actions.githubusercontent.com:job_workflow_ref"].endswith("a" * 40))
                    companion = component == "fieldzilla-api" and environment == "staging"
                    worker = [s for s in policy["Statement"] if "Companion" in s["Sid"]]
                    self.assertEqual(bool(worker), companion)  # proved in test_fieldzilla_staging_worker
                    policy = {"Statement": [s for s in policy["Statement"] if s not in worker]}
                    serialized = str(policy).lower()
                    self.assertNotIn("worker", serialized)
                    self.assertNotIn("autoscaling:", serialized)
                    self.assertNotIn("ssm:", serialized)
                    writes = [s for s in policy["Statement"] if s["Action"] in
                              ("ecs:UpdateService", "ecs:RegisterTaskDefinition")]
                    migration = [s for s in writes if s["Sid"] == "RegisterTaggedMigrationTask"]
                    self.assertEqual(len(migration), 1 if component == "fieldzilla-api" else 0)
                    writes = [s for s in writes if s not in migration]
                    self.assertEqual(len(writes), 2)
                    for statement in writes:
                        self.assertIn("admin-web" if component == "fieldzilla-admin" else "api",
                                      statement["Resource"])
                    if environment == "production":
                        self.assertNotIn("ecr:putimage", serialized)
                    else:
                        self.assertIn("ecr:putimage", serialized)

    def test_only_the_api_may_migrate_and_snapshots_stay_in_their_environment(self):
        for component in ("fieldzilla-admin", "fieldzilla-api"):
            for environment in ("staging", "production"):
                _, policy = iam.documents(component, environment, "a" * 40)
                actions = [a for s in policy["Statement"] for a in
                           (s["Action"] if isinstance(s["Action"], list) else [s["Action"]])]
                api = component == "fieldzilla-api"
                self.assertEqual("ecs:RunTask" in actions, api)
                self.assertEqual("rds:CreateDBSnapshot" in actions, api)
                database = "fieldzilla" if environment == "staging" else "fieldzilla-production"
                prefix = ("fieldzilla-staging-release-" if environment == "staging" else "fieldzilla-release-")
                for statement in policy["Statement"]:
                    if "rds:" in str(statement["Action"]):
                        for resource in ([statement["Resource"]] if isinstance(statement["Resource"], str)
                                         else statement["Resource"]):
                            self.assertTrue(resource.endswith((f":db:{database}", f":snapshot:{prefix}*")), resource)
                for forbidden in ("rds:RestoreDBInstanceFromDBSnapshot", "rds:DeleteDBSnapshot",
                                  "rds:ModifyDBInstance", "rds:DeleteDBInstance",
                                  "secretsmanager:GetSecretValue", "ecs:StopTask", "iam:*"):
                    self.assertNotIn(forbidden, actions)
                for statement in policy["Statement"]:
                    if statement["Sid"] == "RunOnlyTheMigrationTask":
                        self.assertIn(f"fieldzilla-{environment}-release-migration:*", statement["Resource"])

    def test_unregistered_component_and_nonimmutable_workflow_ref_denied(self):
        with self.assertRaises(ValueError):
            iam.documents("fieldzilla-worker", "staging", "a" * 40)
        with self.assertRaises(ValueError):
            iam.documents("fieldzilla-admin", "production", "main")


if __name__ == "__main__":
    unittest.main()
