"""End to end: real runner and real host script on throwaway repositories.

GitHub is an in-memory fake; php, curl and mysqldump are stand-ins.
"""

import contextlib
import io
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import release_run as run  # noqa: E402
import release_sql  # noqa: E402

OWNER = {"login": "SaurabhVermaIN", "id": 52234089}
BOT = {"login": "github-actions[bot]"}
STUB_PHP = """#!/bin/bash
if [ "$1" = scripts/run_migrations.php ]; then
  [ -f "$STATE/fail-migration" ] && exit 1
  echo "$2" >> "$STATE/$DEPLOY_ENV.applied"; exit 0
fi
[ -f "$STATE/silent-php" ] && exit 0
case "$2" in
  *"SELECT version"*) cat "$STATE/$DEPLOY_ENV.applied" 2>/dev/null ;;
  *escapeshellarg*) printf "H=h\\nP=1\\nU=u\\nW=w\\nD=d\\n" ;;
esac
printf "\\n--db-ok--\\n"
"""
STUB_CURL = """#!/bin/bash
if [ -f broken ]; then echo 'Fatal error'; else echo '<html>Saksham</html>'; fi
"""
STUB_DUMP = """#!/bin/bash
[ -f "$STATE/fail-backup" ] && exit 2
echo '-- Dump completed'
"""


def sh(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


class Api:
    def __init__(self, work, origin):
        self.work, self.origin = work, origin
        self.deployments, self.statuses, self.reviews, self.merged = [], {}, [], []
        self.clock = datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc)
        self.actor, self.attempt, self.run_id, self.check = dict(OWNER), 1, 500, "success"

    def tick(self, minutes=1):
        self.clock += timedelta(minutes=minutes)
        return self.clock.isoformat()

    def pages(self, path):
        if path.startswith("deployments?environment="):
            name = path.split("=")[1]
            return [d for d in self.deployments if d["environment"] == name]
        return self.reviews

    def call(self, path, body=None, method=None):
        if path == "deployments":
            item = {"id": len(self.deployments) + 1, "sha": body["ref"], "creator": dict(BOT),
                    "environment": body["environment"], "payload": body["payload"]}
            self.deployments.append(item)
            return item
        if path.startswith("deployments/"):
            number = int(path.split("/")[1])
            if body is None:
                return self.statuses.get(number, [])
            self.statuses[number] = [{"state": body["state"], "created_at": self.tick()}]
            return {}
        if path.startswith("branches/"):
            return {"commit": {"sha": sh(self.origin, "rev-parse", path.split("/")[1])}}
        if path.startswith("actions/runs/"):
            return {"id": self.run_id, "triggering_actor": self.actor, "run_attempt": self.attempt,
                    "event": "workflow_dispatch", "head_branch": "main", "created_at": self.requested}
        if path == "rules/branches/main":
            return [{"type": "required_status_checks",
                     "parameters": {"required_status_checks": [{"context": "pr-qa"}]}}]
        if path.endswith("check-runs?per_page=100"):
            return {"check_runs": [{"name": "pr-qa", "conclusion": self.check, "started_at": "x"}]}
        if path.startswith("pulls?"):
            return [{"number": 9, "head": {"sha": sh(self.origin, "rev-parse", "staging")}}]
        if method == "PUT":
            sh(self.work, "fetch", "-q", "origin")
            sh(self.work, "checkout", "-q", "-B", "main", "origin/main")
            sh(self.work, "merge", "-q", "--no-ff", "-m", "promote", body["sha"])
            sh(self.work, "push", "-q", "origin", "main")
            self.merged.append(body["sha"])
            return {}
        raise AssertionError(path)


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.state, bin_dir = base / "state", base / "bin"
        self.state.mkdir()
        bin_dir.mkdir()
        for name, text in (("php", STUB_PHP), ("curl", STUB_CURL), ("mysqldump", STUB_DUMP)):
            (bin_dir / name).write_text(text)
            (bin_dir / name).chmod(0o755)
        self.origin, self.work = base / "origin.git", base / "work"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True)
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.work)], check=True,
                       capture_output=True)
        self.commit({"index.php": "v1", "composer.json": "{}"}, "main")
        self.old = sh(self.work, "rev-parse", "HEAD")
        sh(self.work, "push", "-q", "origin", "HEAD:staging")
        self.hosts = {}
        for env in ("staging", "production"):
            app = base / env
            subprocess.run(["git", "clone", "-q", str(self.origin), str(app)], check=True)
            settings = {"APP_DIR": str(app), "BACKUP_DIR": str(base / ("backup-" + env)),
                        "HEALTH_URL": "http://x/", "LOG_DIR": str(base / "logs"), "DEPLOY_ENV": env,
                        "STATE": str(self.state), "PATH": f"{bin_dir}:{os.environ['PATH']}"}
            self.hosts[env] = run.Host(["bash", "-s", "--"], settings)
        self.runner = base / "runner"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.runner)], check=True)
        self.api = Api(self.work, self.origin)
        patcher = mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "Synergie-ITCI/saksham",
                                               "GITHUB_STEP_SUMMARY": str(base / "summary")})
        patcher.start()
        self.addCleanup(patcher.stop)

    def commit(self, files, branch):
        sh(self.work, "checkout", "-q", "-B", branch)
        for name, text in files.items():
            (self.work / name).parent.mkdir(parents=True, exist_ok=True)
            (self.work / name).write_text(text)
        sh(self.work, "add", "-A")
        sh(self.work, "commit", "-q", "-m", "change")
        sh(self.work, "push", "-q", "origin", branch)
        return sh(self.work, "rev-parse", "HEAD")

    def quiet(self, fn, *args, **kwargs):
        with contextlib.redirect_stdout(io.StringIO()):
            return fn(*args, **kwargs)

    def stage(self, files):
        sha = self.commit(files, "staging")
        sh(self.runner, "fetch", "-q", "origin")
        self.quiet(run.stage, self.api, self.runner, self.hosts["staging"], sha)
        return sha, run.artifact_digest(self.runner, sha)

    def approve(self, release, age=timedelta(0)):
        self.api.requested = self.api.tick()
        env = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_RUN_ID": str(self.api.run_id),
               "RELEASE_INPUT": release}
        return self.quiet(run.produce, self.api, self.runner, self.hosts["production"], env,
                          now=self.api.clock + timedelta(minutes=1) + age)

    def live(self, env="production"):
        return self.quiet(self.hosts[env].live)

    def assert_refused(self, release, text, **kwargs):
        with self.assertRaisesRegex(run.Refused, text):
            self.approve(release, **kwargs)
        self.assertEqual(self.live(), self.old)
        self.assertEqual(self.api.merged, [])

    MIGRATION = "database/migrations/023_note.sql"

    def test_one_approval_promotes_migrates_and_deploys_the_tested_commit(self):
        sha, digest = self.stage({"index.php": "v2", self.MIGRATION: "ALTER TABLE a ADD COLUMN n INT NULL;"})
        self.assertEqual(self.live("staging"), sha)
        self.assertEqual(self.approve(f"{sha}:{digest}"), "deployed")
        self.assertEqual(self.live(), sha)
        self.assertEqual(self.api.merged, [sha])
        self.assertEqual((self.state / "production.applied").read_text(), "023_note\n")
        self.assertTrue(list(Path(self.hosts["production"].settings["BACKUP_DIR"]).glob("*.sql.gz")))

    def test_approval_cannot_be_used_twice(self):
        sha, digest = self.stage({"index.php": "v2"})
        self.approve(f"{sha}:{digest}")
        with self.assertRaisesRegex(run.Refused, "already been used"):
            self.approve(f"{sha}:{digest}")

    def test_expired_approval(self):
        sha, digest = self.stage({"index.php": "v2"})
        self.assert_refused(f"{sha}:{digest}", "expired", age=timedelta(hours=24))

    def test_wrong_commit_or_artifact(self):
        first, first_digest = self.stage({"index.php": "v2"})
        second, second_digest = self.stage({"index.php": "v3"})
        self.assert_refused(f"{first}:{first_digest}", "staging has moved")
        self.assert_refused(f"{second}:{first_digest}", "commit and artifact")
        self.assert_refused(f"{'0' * 40}:{second_digest}", "no healthy staging")
        self.assert_refused("latest", "release must be")

    def test_other_actor_rerun_and_failed_check(self):
        sha, digest = self.stage({"index.php": "v2"})
        self.api.actor = {"login": "dev", "id": 1}
        self.assert_refused(f"{sha}:{digest}", "Executive Release Authority")
        self.api.actor, self.api.attempt = dict(OWNER), 2
        self.assert_refused(f"{sha}:{digest}", "first attempt")
        self.api.attempt, self.api.check = 1, "failure"
        self.assert_refused(f"{sha}:{digest}", "required check")

    def test_records_not_written_by_the_workflow_are_ignored(self):
        sha, digest = self.stage({"index.php": "v2"})
        for item in self.api.deployments:
            item["creator"] = {"login": "SaurabhVermaIN"}
        self.assert_refused(f"{sha}:{digest}", "no healthy staging")

    def test_unhealthy_staging_cannot_be_approved(self):
        with self.assertRaises(run.Refused):
            self.stage({"broken": "x"})
        self.assertEqual(self.live("staging"), self.old)
        sha = sh(self.work, "rev-parse", "staging")
        self.assert_refused(f"{sha}:{run.artifact_digest(self.work, sha)}", "no healthy staging")

    def test_destructive_migration_and_dependency_change_are_refused(self):
        sha, digest = self.stage({self.MIGRATION: "DELETE FROM users;"})
        self.assert_refused(f"{sha}:{digest}", "separate authorization")
        with self.assertRaisesRegex(run.Refused, "023_note"):  # applied files must not change
            self.stage({self.MIGRATION: "CREATE TABLE IF NOT EXISTS t (i INT);"})
        sh(self.work, "reset", "-q", "--hard", sha)
        sh(self.work, "push", "-q", "-f", "origin", "staging")
        sha, digest = self.stage({"composer.json": "{ }"})
        self.assert_refused(f"{sha}:{digest}", "dependencies changed")

    def test_unhealthy_production_rolls_back_and_consumes_the_approval(self):
        sha, digest = self.stage({"index.php": "v2"})
        (self.state / "ignored").write_text("")
        real = self.hosts["production"].healthy
        checks = iter([False])
        self.hosts["production"].healthy = lambda: next(checks, None) is None and real()
        self.assertEqual(self.approve(f"{sha}:{digest}"), "rolled_back")
        self.assertEqual(self.live(), self.old)
        with self.assertRaisesRegex(run.Refused, "already been used"):
            self.approve(f"{sha}:{digest}")

    def test_failed_migration_rolls_back_and_failed_backup_changes_nothing(self):
        sha, digest = self.stage({"index.php": "v2", self.MIGRATION: "CREATE TABLE IF NOT EXISTS t (i INT);"})
        (self.state / "fail-migration").write_text("")
        self.assertEqual(self.approve(f"{sha}:{digest}"), "rolled_back")
        self.assertEqual(self.live(), self.old)
        (self.state / "fail-migration").unlink()
        (self.state / "fail-backup").write_text("")
        self.api.run_id += 1
        self.assertEqual(self.approve(f"{sha}:{digest}"), "refused")
        self.assertEqual(self.live(), self.old)

    def test_php_that_exits_early_is_not_a_healthy_database(self):
        (self.state / "silent-php").write_text("")
        self.assertFalse(self.quiet(self.hosts["production"].healthy))
        with self.assertRaises(RuntimeError):
            self.quiet(self.hosts["production"].applied)

    @unittest.skipUnless(shutil.which("php"), "needs php")
    def test_host_script_reaches_the_database_through_a_guarded_env_file(self):
        app = Path(self.hosts["production"].settings["APP_DIR"])
        (app / "application").mkdir()
        (app / "application" / "env.php").write_text(
            "<?php if (!defined('BASEPATH')) exit('No direct script access allowed');\n"
            "function saksham_load_env($p) { putenv('DB_HOST=127.0.0.1'); putenv('DB_PORT=1'); }\n")
        settings = dict(self.hosts["production"].settings, PATH=os.environ["PATH"])
        done = subprocess.run(["bash", "-s", "--", "applied"], capture_output=True, text=True,
                              input="".join(f"export {k}={shlex.quote(v)}\n" for k, v in settings.items())
                              + (ROOT / "tools" / "saksham_host.sh").read_text())
        self.assertNotEqual(done.returncode, 0)
        self.assertRegex(done.stderr, "database unreachable|mysqli")

    def test_preflight_needs_writable_git_directories_not_writable_objects(self):
        app = Path(self.hosts["production"].settings["APP_DIR"])
        sh(app, "fsck")
        obj = next(p for p in (app / ".git" / "objects").rglob("*") if p.is_file())
        obj.chmod(0o444)
        self.quiet(self.hosts["production"].preflight)
        locked = app / ".git" / "refs"
        locked.chmod(0o555)
        self.addCleanup(locked.chmod, 0o755)
        if os.access(locked, os.W_OK):
            self.skipTest("running with privileges that ignore permissions")
        with self.assertRaises(RuntimeError):
            self.quiet(self.hosts["production"].preflight)

    def test_preflight_refuses_modified_tracked_files(self):
        app = Path(self.hosts["production"].settings["APP_DIR"])
        (app / "index.php").write_text("edited on the host")
        with self.assertRaises(RuntimeError):
            self.quiet(self.hosts["production"].preflight)

    def test_developer_promotion_needs_the_owner_review_after_staging(self):
        sha, _ = self.stage({"index.php": "v2"})
        self.api.call("pulls/9/merge", {"sha": sha, "merge_method": "merge"}, "PUT")
        merge = sh(self.origin, "rev-parse", "main")
        pull = {"number": 9, "base": {"ref": "main"}, "merged_at": "x", "merge_commit_sha": merge,
                "user": {"login": "dev", "id": 1}, "head": {"sha": sha}}
        original = self.api.call
        self.api.call = lambda path, *a: [pull] if path == f"commits/{merge}/pulls" else original(path, *a)
        env = {"GITHUB_EVENT_NAME": "push", "GITHUB_SHA": merge}
        produce = lambda: self.quiet(run.produce, self.api, self.runner, self.hosts["production"], env,
                                     now=self.api.clock + timedelta(minutes=1))
        self.assertEqual(produce(), "none")  # no review
        review = {"id": 77, "user": dict(OWNER), "state": "APPROVED", "commit_id": self.old,
                  "submitted_at": self.api.tick()}
        self.api.reviews = [review]
        self.assertEqual(produce(), "none")  # review of another commit
        review["commit_id"] = sha
        self.assertEqual(produce(), "deployed")
        self.assertEqual(self.live(), sha)


class SqlTests(unittest.TestCase):
    def test_only_additive_statements_pass(self):
        for sql in ("ALTER TABLE `a` ADD COLUMN `x` VARCHAR(20) NULL, ADD INDEX i (x);",
                    "ALTER TABLE a ADD x INT NOT NULL DEFAULT 0;", "CREATE INDEX i ON a (x);",
                    "-- note; DROP TABLE a\\nCREATE TABLE IF NOT EXISTS t (x INT COMMENT 'drop; delete');"):
            self.assertEqual(release_sql.unsafe_statements(sql.replace("\\n", "\n")), [], sql)

    def test_everything_else_needs_separate_authorization(self):
        for sql in ("DROP TABLE a;", "DELETE FROM a;", "UPDATE a SET x=1;", "TRUNCATE a;",
                    "INSERT INTO a VALUES (1);", "ALTER TABLE a DROP COLUMN x;",
                    "ALTER TABLE a MODIFY x INT;", "ALTER TABLE a RENAME TO b;",
                    "ALTER TABLE a ADD x INT NOT NULL;", "ALTER TABLE a ADD UNIQUE KEY u (x);",
                    "ALTER TABLE a ADD CONSTRAINT FOREIGN KEY (x) REFERENCES b (y);",
                    "ALTER TABLE a ADD x INT, DROP y;", "CREATE TABLE t (x INT);",
                    "CREATE TABLE IF NOT EXISTS t AS SELECT * FROM a;", "/*!50000 DROP TABLE a */;",
                    "SET @s = 'DROP TABLE a'; PREPARE p FROM @s; EXECUTE p;", "", "-- only a comment",
                    "CREATE INDEX i ON a (x); DROP TABLE a", "ALTER TABLE a ADD x INT; 'unterminated"):
            self.assertTrue(release_sql.unsafe_statements(sql), sql)


if __name__ == "__main__":
    unittest.main()
