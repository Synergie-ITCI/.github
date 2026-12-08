"""End to end: real runner, real SSM document and host script, throwaway repositories.

GitHub, S3 and SSM are fakes; php, mysqldump, runuser, sha256sum and the health
page are stand-ins. S3 URLs are file:// URLs that the real curl reads and writes.
"""

import contextlib
import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "tools" / "adapters")]
import release_aws  # noqa: E402
import release_override as authority  # noqa: E402
import release_run as run  # noqa: E402
import saksham  # noqa: E402
import sql_risk  # noqa: E402

REPOSITORY = "Synergie-ITCI/saksham"


def keypair(directory, name, passphrase=""):
    key = Path(directory) / name
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", passphrase, "-f", str(key)], check=True)
    return key


def signed(key, document):
    """What the owner's signing command produces (test keys have no passphrase)."""
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "document.json"
        path.write_text(document)
        subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(key), "-n", authority.NAMESPACE, str(path)],
                       check=True, capture_output=True)
        return authority.pack(document, Path(f"{path}.sig").read_text())


def trust(test):
    """A throwaway owner key registered for the duration of one test."""
    temp = tempfile.TemporaryDirectory()
    test.addCleanup(temp.cleanup)
    test.keys = Path(temp.name)
    test.owner = keypair(test.keys, "owner")
    test.signers = test.keys / "signers"
    public = Path(f"{test.owner}.pub").read_text()
    test.signers.write_text(f'# test\nexecutive namespaces="{authority.NAMESPACE}" {public}')
    patcher = mock.patch.object(authority, "SIGNERS", test.signers)
    patcher.start()
    test.addCleanup(patcher.stop)

BOT = {"login": "github-actions[bot]"}
STUB_PHP = """#!/bin/bash
if [ "$1" = scripts/run_migrations.php ]; then
  echo "$2" >> "$STATE/$DEPLOY_ENV.runs"
  [ -f "$STATE/fail-migration" ] && exit 1
  [ -f "$STATE/drops-column" ] && : > "$STATE/$DEPLOY_ENV.dropped"
  echo "$2" >> "$STATE/$DEPLOY_ENV.applied"; exit 0
fi
[ -f "$STATE/silent-php" ] && exit 0
case "$2" in
  *"SELECT version"*) cat "$STATE/$DEPLOY_ENV.applied" 2>/dev/null ;;
  *information_schema.columns*) echo "column users.id"; [ -f "$STATE/$DEPLOY_ENV.dropped" ] || echo "column users.name" ;;
  *"SUM(data_length"*) if [ -f "$STATE/hostile-size" ]; then cat "$STATE/hostile-size"; else echo 1000; fi ;;
  *"SHOW FULL TABLES"*) echo users ;;
  *base64_encode*) [ -f "$STATE/hostile" ] && cat "$STATE/hostile"; printf "H aA==\\nP MQ==\\nU dQ==\\nW dw==\\nD ZA==\\n" ;;
esac
printf "\\n--db-ok--\\n"
"""
STUB_CURL = """#!/bin/bash
for a in "$@"; do case "$a" in file://*) exec /usr/bin/curl "$@" ;; esac; done
if [ -f broken ]; then echo 'Fatal error'; else echo '<html>Saksham</html>'; fi
"""
STUB_DUMP = """#!/bin/bash
[ -f "$STATE/fail-backup" ] && exit 2
[ -f "$STATE/partial-dump" ] || echo 'CREATE TABLE `users` ('
echo '-- Dump completed'
"""


STUB_FLOCK = """#!/bin/bash
exit 0
"""
STUB_RUNUSER = """#!/bin/bash
shift 3
exec "$@"
"""
STUB_SHA = """#!/bin/bash
exec /usr/bin/shasum -a 256 "$@" 2>/dev/null || exec /usr/bin/env -i /usr/bin/sha256sum "$@"
"""


class FakeAws:
    """S3 as a directory; SSM by executing the real document with the same parameter checks."""

    def __init__(self, store, env, environment, settings):
        self.store, self.env = store, env
        self.document = release_aws.document(
            "saksham", environment, "ubuntu", settings["APP_DIR"], settings["LOG_DIR"],
            settings["HEALTH_URL"], settings["WORK_DIR"])
        self.sent = []

    def path(self, name):
        target = self.store / name
        target.parent.mkdir(parents=True, exist_ok=True)
        return target

    def put_artifact(self, name, source):
        with open(self.path(name), "xb") as out:  # create only
            out.write(Path(source).read_bytes())

    def get_url(self, name):
        return self.path(name).as_uri()

    put_url = get_url

    def digest(self, name):
        data = self.path(name).read_bytes()
        return hashlib.sha256(data).hexdigest(), len(data)

    def run(self, parameters):
        values = {}
        for name, spec in self.document["parameters"].items():
            values[name] = parameters.get(name, spec["default"])
            if not re.fullmatch(spec["allowedPattern"], values[name]):
                raise RuntimeError(f"parameter rejected: {name}")
        script = "\n".join(self.document["mainSteps"][0]["inputs"]["runCommand"])
        for name, value in values.items():
            script = script.replace("{{ %s }}" % name, value)
        self.sent.append(parameters["Action"])
        done = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                              env=self.env, timeout=300)
        if done.returncode:
            raise RuntimeError(done.stderr[-400:])
        return done.stdout.strip()


def sh(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


class Api:
    def __init__(self, work, origin):
        self.work, self.origin = work, origin
        self.deployments, self.statuses, self.merged = [], {}, []
        self.clock = datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc)
        self.run_id, self.check = 500, "success"

    def tick(self, minutes=1):
        self.clock += timedelta(minutes=minutes)
        return self.clock.isoformat()

    def pages(self, path):
        if path.startswith("deployments?environment="):
            name = path.split("=")[1]
            return [d for d in self.deployments if d["environment"] == name]
        raise AssertionError(path)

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
        if path == "rules/branches/main":
            return [{"type": "required_status_checks",
                     "parameters": {"required_status_checks": [{"context": "pr-qa"}]}}]
        if "/check-runs?" in path:
            return {"check_runs": [{"id": 1, "name": "pr-qa", "head_sha": path.split("/")[1],
                                    "status": "completed", "conclusion": self.check}]}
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
        stubs = [("php", STUB_PHP), ("curl", STUB_CURL), ("mysqldump", STUB_DUMP),
                 ("runuser", STUB_RUNUSER)]
        if not shutil.which("flock"):
            stubs.append(("flock", STUB_FLOCK))
        if not shutil.which("sha256sum"):
            stubs.append(("sha256sum", STUB_SHA))
        for name, text in stubs:
            (bin_dir / name).write_text(text)
            (bin_dir / name).chmod(0o755)
        self.origin, self.work = base / "origin.git", base / "work"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True)
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.work)], check=True,
                       capture_output=True)
        self.commit({"index.php": "v1", "composer.json": "{}"}, "main")
        self.old = sh(self.work, "rev-parse", "HEAD")
        sh(self.work, "push", "-q", "origin", "HEAD:staging")
        self.hosts, self.settings, self.env = {}, {}, {}
        self.store = base / "s3"
        for env in ("staging", "production"):
            app = base / env
            subprocess.run(["git", "clone", "-q", str(self.origin), str(app)], check=True)
            self.settings[env] = {"APP_DIR": str(app), "WORK_DIR": str(base / ("work-" + env)),
                                  "HEALTH_URL": "http://x/", "LOG_DIR": str(base / "logs")}
            self.env[env] = dict(os.environ, STATE=str(self.state), DEPLOY_ENV=env,
                                 PATH=f"{bin_dir}:{os.environ['PATH']}")
            aws = FakeAws(self.store, self.env[env], env, self.settings[env])
            self.hosts[env] = release_aws.Host(aws, env)
        self.runner = base / "runner"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.runner)], check=True)
        self.api = Api(self.work, self.origin)
        self.approvals = {}
        trust(self)
        patcher = mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "Synergie-ITCI/saksham",
                                               "GITHUB_STEP_SUMMARY": str(base / "summary")})
        patcher.start()
        self.addCleanup(patcher.stop)
        for module in (run, release_aws):
            pause = mock.patch.object(module, "RETRY_SECONDS", 0)
            pause.start()
            self.addCleanup(pause.stop)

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
        self.quiet(run.stage, self.api, self.runner, self.hosts["staging"], saksham, sha)
        candidate = [d for d in self.api.deployments if d["sha"] == sha][-1]["payload"]["candidate"]
        return sha, candidate["artifact_sha256"]

    def approval(self, release):
        """The owner signs once for a release value; submitting it again is the same approval."""
        if release not in self.approvals:
            sha, digest, *flag = release.split(":")
            self.api.tick()
            self.approvals[release] = signed(self.owner, authority.approval_document(
                REPOSITORY, sha, digest, flag == ["destructive"], self.api.clock))
        return self.approvals[release]

    def submit(self, value, age=timedelta(0), event="workflow_dispatch"):
        self.api.run_id += 1
        env = {"GITHUB_EVENT_NAME": event, "GITHUB_RUN_ID": str(self.api.run_id),
               "AUTHORIZATION_INPUT": value, "GITHUB_REPOSITORY": REPOSITORY}
        return self.quiet(run.produce, self.api, self.runner, self.hosts["production"], saksham, env,
                          now=self.api.clock + timedelta(minutes=1) + age)

    def approve(self, release, age=timedelta(0)):
        return self.submit(self.approval(release), age)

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
        self.assertEqual(len(list((self.store / "db" / "production").glob("*.backup.gz"))), 1)
        self.assertEqual(list(Path(self.settings["production"]["WORK_DIR"]).glob("db.*")), [])
        installed = list((self.store / "releases" / sha).glob("*.bundle"))
        self.assertEqual([release_aws.sha256_file(installed[0])], [digest])

    def test_refused_merge_keeps_the_same_approval_for_the_same_artifact(self):
        sha, digest = self.stage({"index.php": "v2"})
        real = self.api.call

        def refusing(path, body=None, method=None):
            if method == "PUT":
                raise run.urllib.error.HTTPError(path, 405, "merge refused", None, None)
            return real(path, body, method)

        with mock.patch.object(self.api, "call", refusing):
            with self.assertRaisesRegex(run.Refused, "stays valid"):
                self.approve(f"{sha}:{digest}")
        self.assertEqual(self.live(), self.old)
        self.assertEqual([d for d in self.api.deployments if d["environment"] == "release-production"], [])
        real("pulls/9/merge", {"sha": sha}, "PUT")  # an agent merges with the usual access
        self.assertEqual(self.approve(f"{sha}:{digest}"), "deployed")
        self.assertEqual(self.live(), sha)
        with self.assertRaisesRegex(run.Refused, "already been used"):
            self.approve(f"{sha}:{digest}")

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

    def test_nothing_but_the_owners_signature_starts_production(self):
        sha, digest = self.stage({"index.php": "v2"})
        document = authority.approval_document(REPOSITORY, sha, digest, False, self.api.clock)
        for value, event in (("", "workflow_dispatch"),
                             (f"{sha}:{digest}", "workflow_dispatch"),  # what an agent can type
                             (signed(keypair(self.keys, "agent"), document), "workflow_dispatch"),
                             (signed(self.owner, document), "push")):
            with self.subTest(value=value[:30], event=event), self.assertRaises(run.Refused):
                self.submit(value, event=event)
        self.signers.write_text("# none registered\n")
        with self.assertRaisesRegex(run.Refused, "no executive signing key"):
            self.submit(signed(self.owner, document))
        self.assertEqual(self.live(), self.old)
        self.assertEqual(self.api.merged, [])
        self.assertEqual([d for d in self.api.deployments if d["environment"] == "release-production"], [])

    def test_an_approval_cannot_be_stretched_or_widened(self):
        sha, digest = self.stage({"index.php": "v2"})
        long = authority.request(REPOSITORY, sha, digest, [], 1, 24, "Approve for Production",
                                 self.api.clock, kind="approval")
        for document in (long.replace('"uses": 1', '"uses": 3'),
                         long.replace('"rules": []', '"rules": ["required-checks"]'),
                         long.replace('"not_after": "2026-12', '"not_after": "2027-12')):
            with self.assertRaisesRegex(run.Refused, "not authorized"):
                self.submit(signed(self.owner, document))

    def test_failed_check(self):
        sha, digest = self.stage({"index.php": "v2"})
        self.api.check = "failure"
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
        self.assert_refused(f"{sha}:{'a' * 64}", "no healthy staging")

    def test_destructive_migration_is_disclosed_and_covered_by_the_same_approval(self):
        sha, digest = self.stage({self.MIGRATION: "DELETE FROM users;"})
        text = Path(os.environ["GITHUB_STEP_SUMMARY"]).read_text()
        self.assertIn("Destructive or irreversible", text)
        self.assertIn("DELETE FROM users", text)
        self.assertIn(f"commit `{sha}`; artifact `{digest}`", text)
        self.assertIn("Approve for Production app", text)
        self.assert_refused(f"{sha}:{digest}", "does not accept")
        self.assertEqual(self.approve(f"{sha}:{digest}:destructive"), "deployed")

    def test_edited_migration_and_dependency_change_are_refused(self):
        sha, digest = self.stage({self.MIGRATION: "DELETE FROM users;"})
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
        with self.assertRaisesRegex(run.Refused, "already been used"):  # failure consumed it
            self.approve(f"{sha}:{digest}")
        self.approvals.clear()  # the owner signs again
        self.assertEqual(self.approve(f"{sha}:{digest}"), "refused")
        self.assertEqual(self.live(), self.old)

    def test_schema_removed_by_an_undisclosed_migration_rolls_back(self):
        sha, digest = self.stage({"index.php": "v2", self.MIGRATION: "CREATE TABLE IF NOT EXISTS t (i INT);"})
        (self.state / "drops-column").write_text("")
        self.assertEqual(self.approve(f"{sha}:{digest}"), "rolled_back")
        self.assertEqual(self.live(), self.old)

    def test_repeating_an_install_never_repeats_a_migration(self):
        host = self.hosts["production"]
        send = {"Sha": self.old, "Attempt": "a-1", "Migrations": "023_note"}
        self.quiet(host.run, "install", **send)
        self.quiet(host.run, "install", **send)
        self.assertEqual((self.state / "production.runs").read_text(), "023_note\n")
        (self.state / "fail-migration").write_text("")
        send = {"Sha": self.old, "Attempt": "a-2", "Migrations": "024_other"}
        for _ in range(2):
            with self.assertRaises(RuntimeError):
                self.quiet(host.run, "install", **send)
        self.assertEqual((self.state / "production.runs").read_text(), "023_note\n024_other\n")

    def flaky(self, action, failures):
        aws = self.hosts["production"].aws
        real, seen = aws.run, []

        def run_once_connected(parameters):
            if parameters["Action"] == action:
                seen.append(action)
                if len(seen) <= failures:
                    raise OSError("connection reset")
            return real(parameters)

        aws.run = run_once_connected
        return seen

    def test_temporary_failures_are_retried_within_the_same_approval(self):
        sha, digest = self.stage({"index.php": "v2"})
        seen = self.flaky("backup", 2)
        self.assertEqual(self.approve(f"{sha}:{digest}"), "deployed")
        self.assertEqual(len(seen), 3)

    def test_retries_are_bounded_and_install_is_never_re_sent(self):
        sha, digest = self.stage({"index.php": "v2"})
        seen = self.flaky("backup", 99)
        self.assertEqual(self.approve(f"{sha}:{digest}"), "refused")
        self.assertEqual(len(seen), 3)
        self.api.run_id += 1
        sent = self.flaky("install", 99)
        seen.clear()
        self.hosts["production"].aws.sent.clear()
        with self.assertRaises(RuntimeError):
            self.quiet(self.hosts["production"].run, "install", Sha=self.old)
        self.assertEqual(len(sent), 1)

    def test_a_dump_missing_a_table_is_not_a_backup(self):
        sha, digest = self.stage({"index.php": "v2"})
        (self.state / "partial-dump").write_text("")
        self.assertEqual(self.approve(f"{sha}:{digest}"), "refused")
        self.assertEqual(self.live(), self.old)

    def test_what_application_code_prints_is_never_executed(self):
        host, planted = self.hosts["production"], Path(self.settings["production"]["APP_DIR"]) / "planted"
        (self.state / "hostile").write_text(f"$(touch {planted})\nH=$(touch {planted})\nX $(touch {planted})\n")
        self.assertTrue(self.quiet(host.backup))
        (self.state / "hostile-size").write_text(f"a[$(touch {planted})]\n")
        with self.assertRaises(RuntimeError):
            self.quiet(host.backup)
        self.assertFalse(planted.exists())

    def test_application_code_runs_only_through_the_unprivileged_runner(self):
        base = Path(self.settings["production"]["APP_DIR"]).parent
        seen, bin_dir = base / "ran-as", base / "bin"
        (bin_dir / "sudo").write_text('#!/bin/bash\nshift\nwhile [[ "$1" == *=* ]]; do export "$1"; shift; done\nexec "$@"\n')
        (bin_dir / "app-runner").write_text(f'#!/bin/bash\necho "$1" >> {seen}\nexec php "$@"\n')
        for name in ("sudo", "app-runner"):
            (bin_dir / name).chmod(0o755)
        aws = self.hosts["production"].aws
        aws.document = release_aws.document(
            "saksham", "production", "ubuntu", self.settings["production"]["APP_DIR"], str(base / "logs"),
            "http://x/", self.settings["production"]["WORK_DIR"], str(bin_dir / "app-runner"))
        self.quiet(self.hosts["production"].run, "install", Sha=self.old, Attempt="a",
                   Migrations="023_note")
        self.assertIn("scripts/run_migrations.php", seen.read_text())
        self.assertIn("-r", seen.read_text())

    def test_no_release_path_restores_a_database(self):
        actions = release_aws.PARAMETERS["Action"]
        self.assertEqual(actions, r"^(live|preflight|fetch|applied|backup|install|healthy|restore)$")
        restore = (ROOT / "tools" / "adapters" / "saksham.sh").read_text().split("  restore)")[1]
        self.assertNotRegex(restore, r"\bmysql\b|db_php")

    def test_backup_whose_stored_bytes_differ_changes_nothing(self):
        sha, digest = self.stage({"index.php": "v2"})
        aws = self.hosts["production"].aws
        real = aws.run

        def corrupt(parameters):
            output = real(parameters)
            if parameters["Action"] == "backup":
                (stored,) = (aws.store / "db" / "production").glob("*.backup.gz")
                data = bytearray(stored.read_bytes())
                data[-1] ^= 1  # same size, different content
                stored.write_bytes(bytes(data))
            return output

        aws.run = corrupt
        self.assertEqual(self.approve(f"{sha}:{digest}"), "refused")
        self.assertEqual(self.live(), self.old)

    def test_stored_object_digest_is_computed_from_the_downloaded_bytes(self):
        class S3:
            def get_object(self, Bucket, Key):
                assert (Bucket, Key) == ("b", "p/db/x")
                return {"Body": io.BytesIO(b"z" * 3_000_000)}

        aws = release_aws.Aws.__new__(release_aws.Aws)
        aws.s3, aws.bucket, aws.prefix = S3(), "b", "p"
        self.assertEqual(aws.digest("db/x"), (hashlib.sha256(b"z" * 3_000_000).hexdigest(), 3_000_000))

    def test_php_that_exits_early_is_not_a_healthy_database(self):
        (self.state / "silent-php").write_text("")
        self.assertFalse(self.quiet(self.hosts["production"].healthy))
        with self.assertRaises(RuntimeError):
            self.quiet(self.hosts["production"].applied)

    @unittest.skipUnless(shutil.which("php"), "needs php")
    def test_host_script_reaches_the_database_through_a_guarded_env_file(self):
        app = Path(self.settings["production"]["APP_DIR"])
        (app / "application").mkdir()
        (app / "application" / "env.php").write_text(
            "<?php if (!defined('BASEPATH')) exit('No direct script access allowed');\n"
            "function saksham_load_env($p) { putenv('DB_HOST=127.0.0.1'); putenv('DB_PORT=1'); }\n")
        done = subprocess.run(["bash", str(ROOT / "tools" / "adapters" / "saksham.sh"), "applied"],
                              capture_output=True, text=True,
                              env=dict(os.environ, DEPLOY_ENV="production", **self.settings["production"]))
        self.assertNotEqual(done.returncode, 0)
        self.assertRegex(done.stderr, "database unreachable|mysqli")

    def test_errors_logged_by_a_bad_release_do_not_condemn_the_restored_one(self):
        log = Path(self.settings["production"]["LOG_DIR"]) / "app-error.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("")
        host = self.hosts["production"]
        self.quiet(host.run, "install", Sha=self.old)
        log.write_text("PHP Fatal error: from the bad release\n")
        self.assertFalse(self.quiet(host.healthy))
        self.quiet(host.restore, self.old)
        self.assertTrue(self.quiet(host.healthy))
        log.write_text(log.read_text() + "PHP Fatal error: after the restore\n")
        self.assertFalse(self.quiet(host.healthy))

    def test_a_changed_artifact_is_refused_by_the_host(self):
        sha, digest = self.stage({"index.php": "v2"})
        stored = self.store / "releases" / sha / f"{digest}.bundle"
        stored.write_bytes(stored.read_bytes() + b"x")
        with self.assertRaisesRegex(RuntimeError, "fetch"):
            self.approve(f"{sha}:{digest}")
        self.assertEqual(self.live(), self.old)
        self.assertEqual(self.api.merged, [])

    def test_document_parameters_reject_injection(self):
        aws = self.hosts["production"].aws
        for parameters in ({"Action": "live; id"}, {"Action": "restore", "Sha": "$(id)"},
                           {"Action": "fetch", "Url": "https://x/\"; id; \""},
                           {"Action": "install", "Migrations": "001_a; id"},
                           {"Action": "install", "Migrations": "-rf"}):
            with self.assertRaisesRegex(RuntimeError, "parameter rejected"):
                aws.run(parameters)
        with self.assertRaises(ValueError):
            release_aws.document("saksham", "production", "ubuntu", "/a; id", "/l", "https://x/", "/w")

    def test_preflight_needs_writable_git_directories_not_writable_objects(self):
        app = Path(self.settings["production"]["APP_DIR"])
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
        app = Path(self.settings["production"]["APP_DIR"])
        (app / "index.php").write_text("edited on the host")
        with self.assertRaises(RuntimeError):
            self.quiet(self.hosts["production"].preflight)

    def test_only_additive_statements_pass(self):
        for sql in ("ALTER TABLE `a` ADD COLUMN `x` VARCHAR(20) NULL, ADD INDEX i (x);",
                    "ALTER TABLE a ADD x INT NOT NULL DEFAULT 0;", "CREATE INDEX i ON a (x);",
                    "-- note; DROP TABLE a\\nCREATE TABLE IF NOT EXISTS t (x INT COMMENT 'drop; delete');"):
            self.assertEqual(sql_risk.unsafe_statements(sql.replace("\\n", "\n")), [], sql)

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
            self.assertTrue(sql_risk.unsafe_statements(sql), sql)


if __name__ == "__main__":
    unittest.main()
