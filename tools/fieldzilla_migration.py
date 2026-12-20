"""Alembic migrations for the FieldZilla API ECS component.

One-off ECS tasks run the exact candidate image. Staging rehearses on a database
created for the release and dropped afterwards, then applies what the staging
database is missing before the new code serves; production upgrades its own
database. Both take a verified manual snapshot before changing a real database.
Nothing here downgrades or restores a database: that would discard transactions
accepted after the backup.
"""

import json
import re
import time

ACCOUNT = "918870682888"
REGION = "ap-south-1"
MARKER = "FZ_RELEASE="
FAILURE = "FZ_RELEASE_FAILED="
PRODUCTION_DATABASE = "fieldzilla-production"
SNAPSHOT_PREFIX = "fieldzilla-release-"
STAGING_DATABASE = "fieldzilla"  # the RDS instance, not the database inside it
STAGING_SNAPSHOT_PREFIX = "fieldzilla-staging-release-"
SECRETS = f"arn:aws:secretsmanager:{REGION}:{ACCOUNT}:secret:"


def _secret(name, keys):
    return [{"name": key, "valueFrom": f"{SECRETS}{name}:{key}::"} for key in keys]


ENVIRONMENTS = {
    "staging": {
        "cluster": "fieldzilla",
        "database": STAGING_DATABASE,
        "snapshot_prefix": STAGING_SNAPSHOT_PREFIX,
        "family": "fieldzilla-staging-release-migration",
        "log_group": "/synergie/fieldzilla/staging/migration",
        "execution_role": "SynergieFieldzillaStagingMigrationExecution",
        "task_role": "SynergieFieldzillaStagingTask",
        "environment": [],
        "secrets": _secret("/synergie/fieldzilla/staging/runtime-pp9aAx", (
            "APP_SECRET_KEY", "APP_DATABASE_CONTEXT_SECRET", "APP_DATABASE_URL",
            "APP_FIELD_ENCRYPTION_MASTER_KEY", "APP_CORS_ORIGINS", "APP_ADMIN_WEB_BASE_URL",
            "APP_SMS_GATEWAY_URL", "APP_SMS_GATEWAY_USERID", "APP_SMS_GATEWAY_PASSWORD",
            "APP_SMS_GATEWAY_SENDERID", "APP_SMS_API_KEY", "APP_SMS_OTP_TEMPLATE",
        )) + [{"name": "APP_MIGRATION_DB_PASSWORD",
               "valueFrom": f"{SECRETS}rds!db-66dc9146-2f00-40bf-a0ae-c78f4b984dbc-gbUi1V:password::"}],
    },
    "production": {
        "cluster": "fieldzilla-production",
        "database": PRODUCTION_DATABASE,
        "snapshot_prefix": SNAPSHOT_PREFIX,
        "family": "fieldzilla-production-release-migration",
        "log_group": "/synergie/fieldzilla/production/migration",
        "execution_role": "SynergieFieldzillaProductionMigrationExecution",
        "task_role": None,
        "environment": [{"name": "APP_ENVIRONMENT", "value": "production"}],
        "secrets": _secret("/synergie/fieldzilla/production/migration-Ye8e9f",
                           ("APP_DATABASE_URL", "APP_DATABASE_CONTEXT_SECRET")),
    },
}

# Runs inside the candidate image. It prints one metadata line and never a URL,
# credential or row. `production` applies the pending revisions to the service
# database; `rehearse` builds the same starting point in a throwaway database;
# `staging-plan` and `staging-upgrade` read and advance the real staging database.
SCRIPT = r'''
import asyncio, json, os, subprocess, sys
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

def fail(code):
    print("FZ_RELEASE_FAILED=" + code, flush=True)
    sys.exit(1)

scripts = ScriptDirectory.from_config(Config("alembic.ini"))
mode = os.environ["FZ_MODE"]
pending = set(json.loads(os.environ["FZ_PENDING"]))

def ancestors(heads):
    return {item.revision for head in heads for item in scripts.iterate_revisions(head, "base")}

def chain():
    below = {scripts.get_revision(name).down_revision for name in pending}
    tips = [name for name in pending if name not in below]
    roots = [name for name in pending if scripts.get_revision(name).down_revision not in pending]
    if len(tips) != 1 or len(roots) != 1:
        fail("pending_is_not_one_chain")
    return scripts.get_revision(roots[0]).down_revision, tips[0]

async def query(url, statements, autocommit=False):
    options = {"isolation_level": "AUTOCOMMIT"} if autocommit else {}
    engine = create_async_engine(url, **options)
    try:
        async with engine.connect() as connection:
            results = []
            for statement in statements:
                result = await connection.execute(text(statement))
                results.append(result.fetchall() if result.returns_rows else [])
            return results
    finally:
        await engine.dispose()

def state(url):
    role, versions = asyncio.run(query(url, [
        "SELECT current_database(), current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname=current_user",
        "SELECT version_num FROM public.alembic_version",
    ]))
    return {"database": role[0][0], "role": role[0][1], "superuser": role[0][2],
            "bypassrls": role[0][3], "revisions": sorted(row[0] for row in versions)}

def alembic(url, revision):
    environment = dict(os.environ, APP_DATABASE_URL=url.render_as_string(hide_password=False))
    if subprocess.run(["alembic", "upgrade", revision], env=environment,
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
        fail("alembic_upgrade")

def upgrade(url, tip):
    before = state(url)
    if ancestors([tip]) - ancestors(before["revisions"]) != pending:
        fail("database_revision_differs_from_approved_plan")
    alembic(url, tip)
    after = state(url)
    if tip not in after["revisions"] or not pending <= ancestors(after["revisions"]):
        fail("revision_not_reached")
    return before, after

def production():
    url = make_url(os.environ["APP_DATABASE_URL"])
    if url.database != "fieldzilla_production":
        fail("wrong_database")
    if mode == "attest":
        facts = state(url)
        facts["applied"] = sorted(ancestors(facts["revisions"]))
    else:
        before, after = upgrade(url, chain()[1])
        facts = dict(after, before=before["revisions"])
    if facts["superuser"] or facts["bypassrls"]:
        fail("migration_role_is_privileged")
    return facts

def staging_source():
    source = make_url(os.environ["APP_DATABASE_URL"])
    if not str(source.host).startswith("fieldzilla.") or source.database != "fieldzilla_admin_staging":
        fail("wrong_staging_target")
    return source

def known(name):
    try:
        return scripts.get_revision(name) is not None
    except Exception:
        return False

def staging():
    url = staging_source().set(username="pmp_migration_owner",
                               password=os.environ["APP_MIGRATION_DB_PASSWORD"])
    if mode == "staging-upgrade":
        before, after = upgrade(url, chain()[1])
        return dict(after, before=before["revisions"])
    facts = state(url)
    # A candidate not yet on main may have advanced this database. The governed
    # record of what it applied leads back to a revision this image knows.
    parents = json.loads(os.environ["FZ_LEDGER"])
    line, ahead = set(), []
    for revision in facts["revisions"]:
        while not known(revision):
            ahead.append(revision)
            revision = parents.get(revision)
            if revision is None:
                fail("database_is_ahead_of_this_source_without_a_governed_record")
        line.add(revision)
    applied = ancestors(line)
    # Only branches this database is already on; an independent historical head stays out.
    wanted = set()
    for head in scripts.get_heads():
        if ancestors([head]) & line:
            wanted |= ancestors([head])
    if ahead and wanted - applied:
        fail("new_migrations_diverge_from_an_unmerged_candidate_on_staging")
    return dict(facts, applied=sorted(applied), ahead=sorted(ahead), pending=sorted(wanted - applied))

def rehearse():
    source = staging_source()
    name = os.environ["FZ_REHEARSAL_DATABASE"]
    if not name.startswith("fieldzilla_release_") or not name.endswith("_test") or not name.replace("_", "").isalnum():
        fail("unsafe_rehearsal_name")
    admin = source.set(username="pmp_migration_owner",
                       password=os.environ["APP_MIGRATION_DB_PASSWORD"], database="postgres")
    marker = "synergie-release-rehearsal:" + name
    find = ("SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = '" + name + "'")

    def drop_own():
        rows = asyncio.run(query(admin, [find]))[0]
        if rows and rows[0][0] != marker:
            fail("rehearsal_database_not_ours")
        if rows:
            asyncio.run(query(admin, ["DROP DATABASE " + name], autocommit=True))

    drop_own()
    asyncio.run(query(admin, ["CREATE DATABASE " + name + " OWNER pmp_migration_owner",
                              "COMMENT ON DATABASE " + name + " IS '" + marker + "'"], autocommit=True))
    try:
        url = admin.set(database=name)
        baseline, tip = chain()
        alembic(url, baseline)
        before, after = upgrade(url, tip)
        return {"database": name, "before": before["revisions"], "revisions": after["revisions"]}
    finally:
        drop_own()

try:
    facts = rehearse() if mode == "rehearse" else staging() if mode.startswith("staging-") else production()
except SystemExit:
    raise
except BaseException as error:
    fail(type(error).__name__)
print("FZ_RELEASE=" + json.dumps(facts, sort_keys=True), flush=True)
'''


class MigrationError(RuntimeError):
    pass


class Migrator:
    def __init__(self, environment, ecs, logs, rds, sleep=time.sleep):
        self.environment, self.settings = environment, ENVIRONMENTS[environment]
        self.ecs, self.logs, self.rds, self.sleep = ecs, logs, rds, sleep

    def run(self, mode, image, sha, pending, extra=()):
        """Run SCRIPT once in the exact image and return its metadata line."""
        settings = self.settings
        digest = image.rsplit("@", 1)[-1]
        environment = settings["environment"] + [
            {"name": "FZ_MODE", "value": mode},
            {"name": "FZ_PENDING", "value": json.dumps(sorted(pending))},
        ] + [{"name": key, "value": value} for key, value in extra]
        definition = {
            "family": settings["family"],
            "executionRoleArn": f"arn:aws:iam::{ACCOUNT}:role/{settings['execution_role']}",
            "networkMode": "bridge",
            "requiresCompatibilities": ["EC2"],
            "containerDefinitions": [{
                "name": "migration", "image": image, "essential": True, "memory": 512,
                "command": ["python", "-c", SCRIPT],
                "environment": environment, "secrets": settings["secrets"],
                "logConfiguration": {"logDriver": "awslogs", "options": {
                    "awslogs-group": settings["log_group"], "awslogs-region": REGION,
                    "awslogs-stream-prefix": f"release-{sha}"}},
            }],
        }
        if settings["task_role"]:
            definition["taskRoleArn"] = f"arn:aws:iam::{ACCOUNT}:role/{settings['task_role']}"
        tags = [{"key": "environment", "value": self.environment},
                {"key": "application", "value": "fieldzilla-api"},
                {"key": "source-sha", "value": sha}]
        arn = self.ecs.register_task_definition(**definition, tags=tags)["taskDefinition"]["taskDefinitionArn"]
        reply = self.ecs.run_task(cluster=settings["cluster"], taskDefinition=arn, count=1,
                                  launchType="EC2", startedBy="synergie-release")
        tasks = reply.get("tasks", [])
        if reply.get("failures") or len(tasks) != 1:
            raise MigrationError(f"{mode} task did not start")
        task = tasks[0]["taskArn"]
        for _ in range(180):
            found = self.ecs.describe_tasks(cluster=settings["cluster"], tasks=[task]).get("tasks", [])
            if len(found) == 1 and found[0].get("lastStatus") == "STOPPED":
                break
            self.sleep(5)
        else:
            raise MigrationError(f"{mode} task outcome is unknown; inspect {task} and do not replay")
        containers = found[0].get("containers", [])
        stream = f"release-{sha}/migration/{task.rsplit('/', 1)[-1]}"
        exit_code = containers[0].get("exitCode") if len(containers) == 1 else None
        lines = self._lines(stream)
        if exit_code != 0 or containers[0].get("imageDigest") != digest:
            reason = next((line[len(FAILURE):] for line in lines if line.startswith(FAILURE)), "task failed")
            raise MigrationError(f"{mode} failed: {re.sub(r'[^A-Za-z0-9_ ]', '', reason)[:80]}")
        results = [line[len(MARKER):] for line in lines if line.startswith(MARKER)]
        if len(results) != 1:
            raise MigrationError(f"{mode} result is absent or ambiguous")
        return json.loads(results[0])

    def _lines(self, stream):
        for _ in range(12):
            try:
                events = self.logs.get_log_events(logGroupName=self.settings["log_group"],
                                                  logStreamName=stream, startFromHead=True)["events"]
            except self.logs.exceptions.ResourceNotFoundException:
                events = []
            lines = [event["message"].strip() for event in events]
            if any(line.startswith((MARKER, FAILURE)) for line in lines):
                return lines
            self.sleep(5)
        return []

    def snapshot(self, identifier):
        """A new encrypted manual snapshot of this environment's database, verified Available."""
        database = self.settings["database"]
        if not identifier.startswith(self.settings["snapshot_prefix"]):
            raise MigrationError("snapshots are only taken under this environment's release prefix")
        instances = self.rds.describe_db_instances(DBInstanceIdentifier=database)["DBInstances"]
        if (len(instances) != 1 or instances[0].get("BackupRetentionPeriod", 0) < 1
                or not instances[0].get("LatestRestorableTime")):
            raise MigrationError("point-in-time recovery is not available")
        self.rds.create_db_snapshot(DBSnapshotIdentifier=identifier,
                                    DBInstanceIdentifier=database)
        for _ in range(240):
            rows = self.rds.describe_db_snapshots(DBSnapshotIdentifier=identifier)["DBSnapshots"]
            if len(rows) == 1 and rows[0].get("Status") == "available":
                if (rows[0].get("Encrypted") is not True or rows[0].get("SnapshotType") != "manual"
                        or rows[0].get("DBInstanceIdentifier") != database):
                    raise MigrationError("snapshot is not an encrypted manual snapshot of this database")
                return identifier
            self.sleep(5)
        raise MigrationError("snapshot did not become available")
