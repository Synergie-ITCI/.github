"""Migration releases: fail closed on anything not rehearsed, backed up or exactly planned."""

import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path[:0] = [str(TOOLS), str(TOOLS / "adapters")]
import fieldzilla_api  # noqa: E402
import fieldzilla_migration as migration  # noqa: E402
import release_ecs  # noqa: E402
import release_gate  # noqa: E402
import release_run  # noqa: E402

VERSIONS = "apps/api/alembic/versions"
SHA, DIGEST = "a" * 40, "sha256:" + "b" * 64
IMAGE = f"{migration.ACCOUNT}.dkr.ecr.ap-south-1.amazonaws.com/synergie/fieldzilla/staging/api@{DIGEST}"


def revision(name, down, body="op.execute('select 1')"):
    return (f'revision: str = "{name}"\ndown_revision: str = "{down}"\nbranch_labels = None\n'
            f'depends_on = None\n\ndef upgrade():\n    {body}\n')


class DataChanges(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name)
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "test")
        self.write("20260101_0001_base.py", revision("20260101_0001", "x"))
        (self.repo / "apps/api/alembic/env.py").write_text("# env\n")
        self.base = self.commit()

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True,
                              capture_output=True).stdout.decode().strip()

    def write(self, name, text):
        path = self.repo / VERSIONS / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "c", "--allow-empty")
        return self.git("rev-parse", "HEAD")

    def changes(self):
        return fieldzilla_api.data_changes(self.repo, self.base, self.commit())

    def test_no_migration_means_nothing_to_run(self):
        (self.repo / "apps/api/main.py").write_text("x = 1\n")
        self.assertEqual(self.changes(), ([], []))

    def test_new_revision_is_disclosed_as_a_risk_and_runnable(self):
        self.write("20260102_0002_next.py", revision("20260102_0002", "20260101_0001",
                                                     "op.drop_column('t', 'c')"))
        added, edited = self.changes()
        self.assertEqual((edited, [m["name"] for m in added]), ([], ["20260102_0002"]))
        self.assertTrue(added[0]["runnable"])
        self.assertIn("drop_column", added[0]["risk"])
        self.assertIn("Python migration, not automatically classified", added[0]["risk"])

    def test_edited_history_or_runtime_is_refused(self):
        self.write("20260101_0001_base.py", revision("20260101_0001", "x", "pass"))
        (self.repo / "apps/api/alembic/env.py").write_text("# changed\n")
        self.assertEqual(sorted(self.changes()[1]),
                         ["apps/api/alembic/env.py", f"{VERSIONS}/20260101_0001_base.py"])

    def test_unsafe_shapes_are_not_runnable(self):
        for text in (revision("20260102_0002", "20260101_0001", "op.get_context().autocommit_block()"),
                     revision("20260102_0002", "20260101_0001", "op.execute('CREATE INDEX CONCURRENTLY i')"),
                     revision("20269999_9999", "20260101_0001"),
                     revision("20260102_0002", "20260101_0001").replace('= "20260101_0001"', '= ("a", "b")'),
                     "def broken(:\n"):
            with self.subTest(text=text[:60]):
                self.write("20260102_0002_next.py", text)
                self.assertFalse(self.changes()[0][0]["runnable"])

    def test_two_branches_from_one_parent_are_not_runnable(self):
        self.write("20260102_0002_a.py", revision("20260102_0002", "20260101_0001"))
        self.write("20260103_0003_b.py", revision("20260103_0003", "20260101_0001"))
        self.assertEqual([m["runnable"] for m in self.changes()[0]], [False, False])


class Tasks(unittest.TestCase):
    def setUp(self):
        self.ecs, self.logs, self.rds = MagicMock(), MagicMock(), MagicMock()
        self.logs.exceptions.ResourceNotFoundException = KeyError
        self.task = "arn:aws:ecs:ap-south-1:1:task/fieldzilla-production/abc"
        self.ecs.register_task_definition.return_value = {"taskDefinition": {"taskDefinitionArn": "def:1"}}
        self.ecs.run_task.return_value = {"tasks": [{"taskArn": self.task}]}
        self.stopped(0)
        self.output('FZ_RELEASE={"revisions": ["20261204_0085"]}')
        self.migrator = migration.Migrator("production", self.ecs, self.logs, self.rds, sleep=lambda _: None)

    def stopped(self, code, digest=DIGEST):
        self.ecs.describe_tasks.return_value = {"tasks": [
            {"lastStatus": "STOPPED", "containers": [{"exitCode": code, "imageDigest": digest}]}]}

    def output(self, *lines):
        self.logs.get_log_events.return_value = {"events": [{"message": line} for line in lines]}

    def test_runs_the_exact_image_with_only_the_migration_secrets(self):
        self.migrator.run("upgrade", IMAGE, SHA, ["20261204_0085"])
        definition = self.ecs.register_task_definition.call_args.kwargs
        container = definition["containerDefinitions"][0]
        self.assertEqual(container["image"], IMAGE)
        self.assertEqual(definition["family"], "fieldzilla-production-release-migration")
        self.assertEqual([s["name"] for s in container["secrets"]],
                         ["APP_DATABASE_URL", "APP_DATABASE_CONTEXT_SECRET"])
        self.assertNotIn("taskRoleArn", definition)

    def test_any_doubtful_outcome_raises(self):
        for arrange in (lambda: self.stopped(1), lambda: self.stopped(0, "sha256:" + "c" * 64),
                        lambda: self.output("unrelated"),
                        lambda: self.output("FZ_RELEASE={}", "FZ_RELEASE={}"),
                        lambda: setattr(self.ecs.run_task, "return_value", {"failures": [{}], "tasks": []}),
                        lambda: setattr(self.ecs.describe_tasks, "return_value",
                                        {"tasks": [{"lastStatus": "RUNNING"}]})):
            self.setUp()
            arrange()
            with self.assertRaises(migration.MigrationError):
                self.migrator.run("upgrade", IMAGE, SHA, ["20261204_0085"])

    def test_snapshot_must_be_new_encrypted_available_and_recoverable(self):
        good = {"Status": "available", "Encrypted": True, "SnapshotType": "manual",
                "DBInstanceIdentifier": "fieldzilla-production"}
        self.rds.describe_db_instances.return_value = {"DBInstances": [
            {"BackupRetentionPeriod": 30, "LatestRestorableTime": datetime.now(timezone.utc)}]}
        self.rds.describe_db_snapshots.return_value = {"DBSnapshots": [good]}
        self.assertEqual(self.migrator.snapshot("fieldzilla-release-x"), "fieldzilla-release-x")
        for bad in ({"Encrypted": False}, {"DBInstanceIdentifier": "fieldzilla"}, {"Status": "creating"}):
            self.rds.describe_db_snapshots.return_value = {"DBSnapshots": [dict(good, **bad)]}
            with self.assertRaises(migration.MigrationError):
                self.migrator.snapshot("fieldzilla-release-x")
        self.rds.describe_db_instances.return_value = {"DBInstances": [{"BackupRetentionPeriod": 0}]}
        self.rds.create_db_snapshot.reset_mock()
        with self.assertRaises(migration.MigrationError):
            self.migrator.snapshot("fieldzilla-release-x")
        self.rds.create_db_snapshot.assert_not_called()
        with self.assertRaises(migration.MigrationError):
            self.migrator.snapshot("someone-elses-name")


class TargetOrder(unittest.TestCase):
    def target(self, environment="production", application="fieldzilla-api"):
        target = release_ecs.Target(environment, application, tuple(MagicMock() for _ in range(4)))
        target.artifact = {"source_sha": SHA, "image_digest": DIGEST}
        target.migrator = MagicMock()
        target.migrator.snapshot.side_effect = lambda name: name
        target.healthy = lambda: True
        target.companion = None  # the staging worker is covered in test_fieldzilla_staging_worker
        target._identity = lambda: ("c" * 40, DIGEST, "repo", {"taskDefinition": "task:1"}, {})
        target._image = lambda *a: {}
        return target

    def test_backup_snapshots_only_a_production_release_with_migrations(self):
        for environment, migrations, expected in (("production", ["20261204_0085"], 1),
                                                  ("production", [], 0),
                                                  ("staging", ["20261204_0085"], 0)):
            target = self.target(environment)
            target.migrations = migrations
            self.assertTrue(target.backup())
            self.assertEqual(target.migrator.snapshot.call_count, expected)

    def test_failed_snapshot_refuses_before_anything_changes(self):
        target = self.target()
        target.migrations = ["20261204_0085"]
        target.migrator.snapshot.side_effect = migration.MigrationError("no")
        target.live = lambda: "c" * 40
        target.install = MagicMock()
        outcome, _ = release_gate.deploy({"sha": SHA, "artifact_sha256": "b" * 64}, "c" * 40, target)
        self.assertEqual(outcome, "refused")
        target.install.assert_not_called()

    def test_failed_migration_never_updates_the_service_or_restores_the_database(self):
        target = self.target()
        target.migrations = ["20261204_0085"]
        target.migrator.run.side_effect = migration.MigrationError("alembic_upgrade")
        target.live = lambda: "c" * 40
        target._wait_for_healthy = lambda: None
        registry = f"{migration.ACCOUNT}.dkr.ecr.ap-south-1.amazonaws.com/"
        target._task = lambda arn: {"family": "f", "containerDefinitions": [
            {"name": "api", "image": f"{registry}repo@{DIGEST}"}]}
        target._service = lambda: {"taskDefinition": "task:1"}
        outcome, log = release_gate.deploy({"sha": SHA, "artifact_sha256": "b" * 64}, "c" * 40, target)
        self.assertEqual(outcome, "rolled_back", log)
        target.ecs.register_task_definition.assert_not_called()
        self.assertEqual([c.args[0] for c in target.migrator.run.call_args_list], ["upgrade"])
        self.assertEqual(target.ecs.update_service.call_args.kwargs["taskDefinition"], "task:1")
        self.assertFalse([n for n, *_ in target.migrator.method_calls if "restore" in n or "downgrade" in n])

    def test_applied_reads_production_and_never_the_rehearsal(self):
        production = self.target()
        production.migrator.run.return_value = {"applied": ["20261201_0084"]}
        self.assertEqual(production.applied(), {"20261201_0084"})
        staging = self.target("staging")
        self.assertEqual(staging.applied(), set())
        staging.migrator.run.assert_not_called()

    def test_a_component_without_a_database_cannot_migrate(self):
        target = self.target("production", "fieldzilla-admin")
        target.migrator = None
        target.migrations = ["20261204_0085"]
        self.assertFalse(target.backup())
        with self.assertRaises(release_ecs.EcsReleaseError):
            target.install(SHA, "b" * 64)
        self.assertEqual(target.data_base("c" * 40), "c" * 40)


class Disclosure(unittest.TestCase):
    """A component candidate is already on main; what is pending is measured from production."""

    def stage(self, added):
        records, bases = [], []
        host = MagicMock()
        host.live.return_value = "9" * 40
        host.data_base.return_value = "7" * 40
        host.applied.return_value = set()
        host.report = ""
        adapter = MagicMock(COMPONENT="apps/api")
        adapter.build_artifact.return_value = (Path("x"), "b" * 64)
        adapter.data_changes.side_effect = lambda repo, old, new: (bases.append(old) or (added, []))
        api = MagicMock()
        api.call.return_value = {"commit": {"sha": SHA}}
        with patch.object(release_run, "reviewed_head"), patch.object(release_run, "summary"), \
                patch.object(release_run, "release_tree", return_value="c" * 40), \
                patch.object(release_run, "set_state"), \
                patch.object(release_run, "record", side_effect=lambda *a: records.append(a[3]) or 1), \
                patch.object(release_run.release_gate, "deploy", return_value=("deployed", [])):
            release_run.stage(api, Path("."), host, adapter, SHA)
        return host, bases, records[0]

    def test_pending_migration_is_disclosed_from_the_production_base(self):
        change = {"name": "20261204_0085", "sha256": "d" * 64, "risk": ["x"], "runnable": True, "down": "y"}
        host, bases, payload = self.stage([change])
        self.assertEqual(bases, ["7" * 40])
        self.assertEqual([m["name"] for m in payload["candidate"]["migrations"]], ["20261204_0085"])
        self.assertEqual(payload["applied"], [{"name": "20261204_0085", "sha256": "d" * 64}])
        self.assertEqual(host.migrations, ["20261204_0085"])

    def test_nothing_database_related_runs_without_a_migration(self):
        host, _, payload = self.stage([])
        host.applied.assert_not_called()
        self.assertEqual((payload["candidate"]["migrations"], host.migrations), ([], []))


if __name__ == "__main__":
    unittest.main()
