"""Candidate staging: who may ask, what may be applied to the real staging database, and in what order."""

import io
import json
import sys
import types
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "tools" / "adapters"), str(ROOT / "pr-qa")]
import fieldzilla_api  # noqa: E402
import fieldzilla_ecs_iam  # noqa: E402
import fieldzilla_migration  # noqa: E402
import pr_qa  # noqa: E402
import release_ecs  # noqa: E402
import release_run  # noqa: E402

SHA, MAIN = "a" * 40, "b" * 40
REPOSITORY = "Synergie-ITCI/programme-management-platform"
REQUIRED = ["Architecture Governance", "pr-qa / Pull Request Quality Assurance"]


# ---------- eligibility ----------

class Api:
    def __init__(self, pull=None, results=None):
        self.pull = pull if pull is not None else {
            "number": 7, "state": "open", "base": {"ref": "main"},
            "head": {"sha": SHA, "repo": {"full_name": REPOSITORY}}}
        self.results = results or {name: "success" for name in REQUIRED}

    def call(self, path, body=None, method=None):
        if path.endswith("/pulls"):
            return [self.pull]
        if path == "rules/branches/main":
            return [{"type": "required_status_checks",
                     "parameters": {"required_status_checks": [{"context": n} for n in REQUIRED]}}]
        if "/check-runs" in path:
            return {"check_runs": [{"id": i, "name": n, "head_sha": SHA, "status": "completed", "conclusion": c}
                                   for i, (n, c) in enumerate(self.results.items())]}
        if path == "branches/main":
            return {"commit": {"sha": MAIN}}
        raise AssertionError(path)


class Eligibility(unittest.TestCase):
    env = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
           "GITHUB_ACTOR": "owner", "GITHUB_TRIGGERING_ACTOR": "owner", "GITHUB_REPOSITORY": REPOSITORY}
    registration = {"environment": "release-candidate-fieldzilla-api", "actors": ["owner"]}

    def check(self, api=None, env=None, added=(), edited=(), breaking=(), schema_change=False,
              ancestor=True, registration=None, sha=SHA):
        adapter = types.SimpleNamespace(
            revisions=None, data_changes=lambda *a: ([{"name": n} for n in added], list(edited)),
            breaking_changes=lambda *a: list(breaking))
        done = types.SimpleNamespace(returncode=0 if ancestor else 1)
        with mock.patch.object(release_run, "git"), mock.patch.object(release_run.subprocess, "run", return_value=done):
            return release_run.eligible_candidate(
                api or Api(), Path("."), adapter, self.registration if registration is None else registration,
                sha, env or self.env, schema_change)

    def refused(self, text, **kwargs):
        with self.assertRaisesRegex(release_run.Refused, text):
            self.check(**kwargs)

    def test_an_exact_checked_open_pull_request_head_is_admitted(self):
        self.assertEqual(self.check(), {"kind": "candidate", "pr": 7, "main": MAIN, "actor": "owner"})

    def test_every_missing_condition_refuses(self):
        self.refused("not registered", registration={})
        self.refused("from main", env=dict(self.env, GITHUB_REF="refs/heads/feature"))
        self.refused("from main", env=dict(self.env, GITHUB_EVENT_NAME="push"))
        self.refused("may not stage", env=dict(self.env, GITHUB_ACTOR="someone"))
        self.refused("may not stage", env=dict(self.env, GITHUB_TRIGGERING_ACTOR="someone"))  # a re-run
        self.refused("full commit SHA", sha="abc123")
        head = {"sha": SHA, "repo": {"full_name": "fork/programme-management-platform"}}
        base = {"number": 7, "state": "open", "base": {"ref": "main"}, "head": head}
        self.refused("open pull request", api=Api(base))
        same = {"sha": SHA, "repo": {"full_name": REPOSITORY}}
        self.refused("open pull request", api=Api(dict(base, head=same, state="closed")))
        self.refused("open pull request", api=Api(dict(base, head=same, base={"ref": "development"})))
        self.refused("open pull request", api=Api(dict(base, head=dict(same, sha=MAIN))))
        for conclusion in ("failure", "skipped", None):
            self.refused("required checks", api=Api(results=dict.fromkeys(REQUIRED, conclusion)))
        self.refused("current main", ancestor=False)

    def test_database_changes_must_be_requested_new_and_additive(self):
        self.refused("existing migrations", edited=["x.py"])
        self.refused("not requested", added=["20261219_0106"])
        self.refused("only add", added=["20261219_0106"], breaking=["x.py"], schema_change=True)
        self.assertEqual(self.check(added=["20261219_0106"], schema_change=True)["pr"], 7)


class Breaking(unittest.TestCase):
    def found(self, source):
        with mock.patch.object(fieldzilla_api, "_git", side_effect=["apps/api/alembic/versions/x.py\n", source]):
            return fieldzilla_api.breaking_changes(Path("."), MAIN, SHA)

    def test_only_the_upgrade_is_read(self):
        additive = ('"""Never drop table."""\n\n\ndef upgrade():\n'
                    '    op.execute("ALTER TABLE t ENABLE ROW LEVEL SECURITY")\n'
                    '    op.execute("GRANT SELECT, INSERT, UPDATE ON t TO app")\n'
                    '    op.create_foreign_key("f", "t", "u", ["a"], ["b"], ondelete="RESTRICT")\n'
                    '\n\ndef downgrade():\n    op.drop_table("t")\n')
        self.assertEqual(self.found(additive), [])
        for statement in ('op.drop_column("t", "c")', 'op.alter_column("t", "c", nullable=False)',
                          'op.execute("DELETE FROM t")', 'op.execute("UPDATE t SET a = 1")',
                          'op.execute(f"DROP TABLE {TABLE}")', 'op.rename_table("a", "b")'):
            with self.subTest(statement):
                self.assertEqual(self.found(f"def upgrade():\n    {statement}\n"), ["x.py"])


# ---------- the script that reads the real staging database ----------

class Script:
    """Run the in-image script against a described revision graph instead of a database."""

    def __init__(self, parents):
        self.parents = parents  # name -> down revision

    def plan(self, current, ledger=None):
        parents = self.parents

        class Directory:
            @staticmethod
            def from_config(_):
                return Directory()

            def get_revision(self, name):
                return types.SimpleNamespace(revision=name, down_revision=parents[name])

            def get_heads(self):
                return [n for n in parents if n not in set(parents.values())]

            def iterate_revisions(self, head, _):
                while head:
                    yield types.SimpleNamespace(revision=head)
                    head = parents[head]

        class Url:
            host, database = "fieldzilla.example", "fieldzilla_admin_staging"

            def set(self, **_):
                return self

        class Result:
            returns_rows = True

            def __init__(self, rows):
                self.rows = rows

            def fetchall(self):
                return self.rows

        class Connection:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                return False

            async def execute(self, statement):
                if "alembic_version" in statement:
                    return Result([(name,) for name in current])
                return Result([("fieldzilla_admin_staging", "pmp_migration_owner", False, False)])

        class Engine:
            def connect(self):
                return Connection()

            async def dispose(self):
                pass

        modules = {name: types.ModuleType(name) for name in (
            "alembic", "alembic.config", "alembic.script", "sqlalchemy", "sqlalchemy.engine",
            "sqlalchemy.ext", "sqlalchemy.ext.asyncio")}
        modules["alembic.config"].Config = lambda _: None
        modules["alembic.script"].ScriptDirectory = Directory
        modules["sqlalchemy"].text = lambda value: value
        modules["sqlalchemy.engine"].make_url = lambda _: Url()
        modules["sqlalchemy.ext.asyncio"].create_async_engine = lambda *_, **__: Engine()
        env = {"FZ_MODE": "staging-plan", "FZ_PENDING": "[]", "FZ_LEDGER": json.dumps(ledger or {}),
               "APP_DATABASE_URL": "x", "APP_MIGRATION_DB_PASSWORD": "x"}
        output = io.StringIO()
        with mock.patch.dict(sys.modules, modules), mock.patch.dict("os.environ", env), redirect_stdout(output):
            try:
                exec(compile(fieldzilla_migration.SCRIPT, "script", "exec"), {})
            except SystemExit:
                pass
        line = output.getvalue().strip()
        return json.loads(line[len("FZ_RELEASE="):]) if line.startswith("FZ_RELEASE=") else line.split("=", 1)[1]


class StagingPlan(unittest.TestCase):
    # "side" is an independent historical head the staging database never took.
    graph = {"r1": None, "side": "r1", "r2": "r1", "r3": "r2"}

    def test_pending_follows_the_line_the_database_is_on(self):
        facts = Script(self.graph).plan(["r2"])
        self.assertEqual((facts["pending"], facts["ahead"]), (["r3"], []))
        self.assertEqual(Script(self.graph).plan(["r3"])["pending"], [])

    def test_a_database_advanced_by_a_governed_candidate_serves_older_code(self):
        facts = Script(self.graph).plan(["r4"], {"r4": "r3"})
        self.assertEqual((facts["pending"], facts["ahead"]), ([], ["r4"]))

    def test_unrecorded_or_diverged_history_refuses(self):
        self.assertEqual(Script(self.graph).plan(["r4"]),
                         "database_is_ahead_of_this_source_without_a_governed_record")
        self.assertEqual(Script(self.graph).plan(["r4"], {"r4": "r2"}),
                         "new_migrations_diverge_from_an_unmerged_candidate_on_staging")


# ---------- the deployment ----------

class Ledger:
    def __init__(self, applied=None):
        self.entries, self.events = applied or {}, []

    def applied(self):
        return self.entries

    def begin(self, sha, applied, backup):
        self.events.append(("begin", [m["name"] for m in applied]))
        return 1

    def finish(self, entry, succeeded):
        self.events.append(("finish", succeeded))


def revision(name, sha256="1", runnable=True):
    return {"name": name, "sha256": sha256, "down": "r2", "runnable": runnable}


class Deployment(unittest.TestCase):
    def setUp(self):
        self.target = release_ecs.Target("staging", "fieldzilla-api", [MagicMock() for _ in range(4)])
        self.target.migrator, self.target.ledger = MagicMock(), Ledger()
        self.target.companion = None  # the worker is covered in test_fieldzilla_staging_worker
        self.target.artifact = {"source_sha": SHA, "image_digest": "sha256:" + "c" * 64}

    def test_plan_refuses_skipped_edited_and_unrunnable_revisions(self):
        run = self.target.migrator.run
        run.return_value = {"applied": ["r2"], "pending": ["r3"]}
        files = {"r2": revision("r2"), "r3": revision("r3")}
        self.assertEqual([m["name"] for m in self.target.plan_schema(files, ["r3"])], ["r3"])
        with self.assertRaisesRegex(release_ecs.EcsReleaseError, "do not extend"):
            self.target.plan_schema(files, ["elsewhere"])
        with self.assertRaisesRegex(release_ecs.EcsReleaseError, "safely"):
            self.target.plan_schema(dict(files, r3=revision("r3", runnable=False)), [])
        self.target.ledger = Ledger({"r2": {"down": "r1", "sha256": "other"}})
        with self.assertRaisesRegex(release_ecs.EcsReleaseError, "different version"):
            self.target.plan_schema(files, [])

    def test_production_and_components_without_a_database_plan_nothing(self):
        for environment, component in (("production", "fieldzilla-api"), ("staging", "fieldzilla-admin")):
            target = release_ecs.Target(environment, component, [MagicMock() for _ in range(4)])
            if environment == "production":
                target.migrator = MagicMock()
            self.assertEqual(target.plan_schema({}, []), [])
        self.target.ledger = None
        with self.assertRaises(release_ecs.EcsReleaseError):
            self.target.plan_schema({}, [])

    def test_a_snapshot_precedes_a_real_staging_change(self):
        self.target.schema = [revision("r3")]
        self.target._identity = MagicMock(return_value=(MAIN, "sha256:d", "repo", {"taskDefinition": "task"}, {}))
        self.target._image = MagicMock()
        self.target.healthy = MagicMock(return_value=True)
        self.target.migrator.snapshot.side_effect = lambda name: name
        self.assertTrue(self.target.backup())
        self.assertTrue(self.target.migrator.snapshot.call_args[0][0].startswith("fieldzilla-staging-release-"))
        self.target.migrator.snapshot.side_effect = fieldzilla_migration.MigrationError("no recovery")
        with self.assertRaises(fieldzilla_migration.MigrationError):
            self.target.backup()

    def test_each_environment_snapshots_only_its_own_database(self):
        rds = MagicMock()
        for environment, other in (("staging", "fieldzilla-release-x"), ("production", "fieldzilla-staging-release-x")):
            migrator = fieldzilla_migration.Migrator(environment, MagicMock(), MagicMock(), rds)
            with self.assertRaises(fieldzilla_migration.MigrationError):
                migrator.snapshot(other)
        rds.create_db_snapshot.assert_not_called()

    def install(self):
        registry = f"{release_ecs.ACCOUNT}.dkr.ecr.ap-south-1.amazonaws.com/"
        self.target.snapshot = {"sha": MAIN, "digest": "sha256:" + "d" * 64, "repository": "repo", "task": "old"}
        self.target.schema = [revision("r3")]
        self.target.live = MagicMock(return_value=MAIN)
        self.target._image = MagicMock()
        self.target._task = MagicMock(return_value={"containerDefinitions": [
            {"image": f"{registry}repo@sha256:{'d' * 64}"}]})
        self.target._service = MagicMock(return_value={"taskDefinition": "old"})
        self.target.install(SHA, "digest")

    def test_a_failed_migration_never_starts_the_new_code(self):
        self.target.migrator.run.side_effect = fieldzilla_migration.MigrationError("boom")
        with self.assertRaises(fieldzilla_migration.MigrationError), redirect_stdout(io.StringIO()):
            self.install()
        self.target.ecs.register_task_definition.assert_not_called()
        self.target.ecs.update_service.assert_not_called()
        self.assertEqual(self.target.ledger.events, [("begin", ["r3"]), ("finish", False)])

    def test_the_database_is_upgraded_before_the_service_is_touched(self):
        order = []
        self.target.migrator.run.side_effect = lambda mode, *a: order.append(mode) or {
            "before": ["r2"], "revisions": ["r3"], "pending": []}
        self.target.ecs.register_task_definition.side_effect = lambda **_: order.append("register") or (_ for _ in ()).throw(
            RuntimeError("stop here"))
        with self.assertRaisesRegex(RuntimeError, "stop here"):
            self.install()
        self.assertEqual(order, ["staging-upgrade", "register"])
        self.assertEqual(self.target.ledger.events[-1], ("finish", True))


class Records(unittest.TestCase):
    def test_a_candidate_never_becomes_release_evidence(self):
        entry = release_run.application(REPOSITORY, "fieldzilla-api")
        candidate = entry["candidate_staging"]["environment"]
        self.assertNotIn(candidate, release_run.deployment_environments(entry))
        self.assertNotIn(entry["schema_ledger"], release_run.deployment_environments(entry))

    def test_the_staging_workflow_has_no_production_path(self):
        text = (ROOT / ".github/workflows/synergie-staging.yml").read_text()
        for word in ("production_role_arn", "-production", "authorization", "contents: write"):
            self.assertNotIn(word, text)

    def test_only_staging_roles_may_trust_the_staging_workflow(self):
        trust, _ = fieldzilla_ecs_iam.documents("fieldzilla-api", "staging", SHA, MAIN)
        refs = trust["Statement"][0]["Condition"]["StringEquals"]["token.actions.githubusercontent.com:job_workflow_ref"]
        self.assertEqual(refs[1], f"Synergie-ITCI/.github/.github/workflows/synergie-staging.yml@{MAIN}")
        with self.assertRaises(ValueError):
            fieldzilla_ecs_iam.documents("fieldzilla-api", "production", SHA, MAIN)


class Callers(unittest.TestCase):
    def test_only_the_exact_staging_caller_is_recognised(self):
        commit = pr_qa.run_git(ROOT, ["rev-parse", "HEAD"]).strip()
        for component in ("admin", "api"):
            path = f".github/workflows/fieldzilla-{component}-staging.yml"
            text = (ROOT / f"examples/synergie-staging-fieldzilla-{component}-caller.yml").read_text()
            text = text.replace("<commit>", commit)
            with tempfile.TemporaryDirectory() as directory:
                ctx = types.SimpleNamespace(repo=Path(directory), config={}, policy={},
                                            event={"repository": {"full_name": REPOSITORY}})
                self.assertTrue(pr_qa.synergie_release_caller_details(ctx, path, text))
                for changed in (text.replace("Staging\n", "Production\n"), text.replace(commit, "0" * 40)):
                    self.assertNotEqual(changed, text)
                    self.assertFalse(pr_qa.synergie_release_caller_details(ctx, path, changed))


if __name__ == "__main__":
    unittest.main()
