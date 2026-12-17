"""The VLS IPL adapter, caller and roles."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "tools" / "adapters")]

import release_approve  # noqa: E402
import release_aws  # noqa: E402
import release_run as run  # noqa: E402
import vlsipl  # noqa: E402

REPOSITORY = "Synergie-ITCI/Vlsipl"
SCRIPT = ROOT / "tools" / "adapters" / "vlsipl.sh"


class Repository(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.top = Path(temp.name)
        self.repo = self.top / "app"
        self.repo.mkdir()
        self.git("init", "-q")
        self.write("index.php", "<?php // one\n")
        self.first = self.commit()

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                               *args], capture_output=True, text=True, check=True).stdout.strip()

    def write(self, name, text):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "change")
        return self.git("rev-parse", "HEAD")


class VlsiplReleaseTests(Repository):
    def test_registered_for_the_shared_engine(self):
        entry = run.application(REPOSITORY, "vlsipl")
        self.assertEqual((entry["adapter"], entry["target"]), ("vlsipl", "ssm-host"))

    def test_no_database_change_can_be_released(self):
        for name in ("db/2027_x.sql", "application/migrations/003_x.php", "scripts/migrate_x.php"):
            self.write(name, "change\n")
        added, edited = vlsipl.data_changes(self.repo, self.first, self.commit())
        self.assertEqual((len(added), edited), (3, []))
        self.assertFalse(any(m["runnable"] for m in added))

    def test_the_fixed_document_builds_for_both_environments(self):
        for environment in ("staging", "production"):
            built = release_aws.document("vlsipl", environment, "www-data", "/var/www/x/public_html",
                                         "/var/www/x/logs", "https://example.invalid/", "/var/lib/synergie-release/x")
            self.assertEqual(sorted(built["parameters"]), sorted(release_aws.PARAMETERS))
            self.assertLess(len(json.dumps(built)), 64000)

    def test_caller_and_roles_name_only_this_application(self):
        caller = (ROOT / "examples/synergie-release-vlsipl-caller.yml").read_text()
        self.assertIn("application: vlsipl", caller)
        self.assertIn("php-version: '7.0'", caller)
        for environment in ("staging", "production"):
            for kind in ("policy", "trust"):
                text = (ROOT / f"iam/synergie-release-vlsipl-{environment}-{kind}.template.json").read_text()
                json.loads(text)
                self.assertNotIn("astrol", text)
            self.assertIn(f"environment:vlsipl-{environment}", text)
            self.assertIn('"1009383366"', text)


class Api:
    def __init__(self, head):
        self.head, self.posted = head, []

    def call(self, path, body=None, method=None):
        if path == "branches/staging":
            return {"commit": {"sha": self.head}}
        self.posted.append((path, body))
        return {"id": 1}


class Store:
    """A target that can only keep the artifact: any server contact fails the test."""

    def __init__(self):
        self.stored = []

    def store(self, sha, digest, path):
        self.stored.append((sha, digest, Path(path).read_bytes()))


class NoStagingServerTests(Repository):
    def setUp(self):
        super().setUp()
        self.git("branch", "-M", "main")
        self.git("remote", "add", "origin", str(self.repo))
        self.git("checkout", "-qb", "staging")

    def test_only_the_registered_two_have_no_staging_server(self):
        registry = json.loads(run.APPLICATIONS.read_text())
        without = [name for name, entry in registry.items()
                   for item in (entry if isinstance(entry, list) else [entry])
                   if not run.has_staging_server(item)]
        self.assertEqual(without, [REPOSITORY, "Synergie-ITCI/LoginSSO", "Synergie-ITCI/myscholar"])
        # Only LoginSSO may release a database change that way; VLS IPL is still refused.
        self.assertFalse(run.rehearses_database(run.application(REPOSITORY, "vlsipl")))
        for value in (None, 0, "false"):
            self.assertTrue(run.has_staging_server({"staging_server": value}))

    def test_build_stores_and_records_without_a_server(self):
        self.write("index.php", "<?php // next\n")
        sha = self.commit()
        api, store = Api(sha), Store()
        run.build_only(api, self.repo, store, vlsipl, sha)
        payload = api.posted[0][1]["payload"]
        self.assertEqual(payload["candidate"]["sha"], sha)
        self.assertEqual(payload["candidate"]["artifact_sha256"], store.stored[0][1])
        self.assertIs(payload["deployed_to_staging"], False)
        self.assertEqual(api.posted[1][1]["state"], "success")

    def test_database_change_and_moved_branch_are_refused(self):
        self.write("db/2027_x.sql", "change\n")
        sha = self.commit()
        for head in (sha, self.first):
            api, store = Api(head), Store()
            with self.assertRaises(run.Refused):
                run.build_only(api, self.repo, store, vlsipl, sha)
            self.assertEqual((api.posted, store.stored), ([], []))

    def test_the_approval_window_says_so(self):
        release = {"application": "vlsipl", "changes": [], "migrations": [], "healthy": True,
                   "problems": [], "sha": "0" * 40, "staging_server": False}
        self.assertIn("NOT run on any server", release_approve.describe(release))
        self.assertNotIn("health check", release_approve.describe(dict(release, staging_server=False)).split("Production")[0])
        self.assertIn("Staging: passed its health check",
                      release_approve.describe(dict(release, staging_server=True)))


class VlsiplHostScriptTests(Repository):
    """Runs vlsipl.sh with stand-ins for PHP and the web server."""

    def setUp(self):
        super().setUp()
        self.write("index.php", "<?php // two\n")
        self.second = self.commit()
        self.git("reset", "-q", "--hard", self.first)
        settings = self.top / "settings.env"
        settings.write_text("".join(f"{k}=x\n" for k in (
            "CRON_SECRET", "SMS_GATEWAY_USER_ID", "SMS_GATEWAY_PASSWORD", "SMS_GATEWAY_SENDER_ID", "ZOOM_ACCOUNT_ID",
            "ZOOM_CLIENT_ID", "ZOOM_CLIENT_SECRET", "IDFY_ACCOUNT_ID", "IDFY_API_KEY")))
        self.settings = settings
        (self.repo / ".htaccess").write_text(f"SetEnv VLSIPL_ENV_FILE {settings}\n")
        bin_dir = self.top / "bin"
        bin_dir.mkdir()
        # curl stand-in: home page body, or the status code chosen for the requested path.
        curl = ('case "$*" in\n'
                '  *http_code*api/*) printf "%s" "${API_CODE:-403}" ;;\n'
                '  *http_code*download.php*) printf "%s" "${DOWNLOAD_CODE:-403}" ;;\n'
                '  *http_code*) printf "%s" "${FILE_CODE:-404}" ;;\n'
                '  *) [ "${HOME_FAILS:-}" = "" ] || exit 22; echo "<html>ok</html>" ;;\nesac')
        for name, body in (("flock", "exit 0"), ("sleep", "echo \"$1\" >> \"$SLEEPS\""), ("php", "echo; echo --db-ok--"), ("curl", curl)):
            (bin_dir / name).write_text(f"#!/bin/sh\n{body}\n")
            (bin_dir / name).chmod(0o755)
        self.env = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "APP_DIR": str(self.repo),
                    "WORK_DIR": str(self.top / "work"), "LOG_DIR": str(self.top),
                    "DEPLOY_ENV": "production", "HEALTH_URL": "https://example.invalid/", "SLEEPS": str(self.top / "sleeps")}

    def host(self, *args, **extra):
        return subprocess.run(["bash", str(SCRIPT), *args], env=dict(self.env, **extra), capture_output=True, text=True)

    def test_install_health_and_restore(self):
        for args in (("preflight",), ("install", self.second, "a1", "-"), ("healthy",)):
            done = self.host(*args)
            self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.host("restore", self.first).returncode, 0)
        self.assertEqual(self.host("live").stdout.strip(), self.first)

    def test_health_waits_for_the_code_cache(self):
        self.assertEqual(self.host("healthy").returncode, 0)
        self.assertEqual((self.top / "sleeps").read_text().split(), ["5"])

    def test_bad_responses_fail_health(self):
        self.assertEqual(self.host("healthy").returncode, 0)
        for extra in ({"HOME_FAILS": "1"}, {"API_CODE": "500"}, {"API_CODE": "200"},
                      {"DOWNLOAD_CODE": "200"}, {"FILE_CODE": "200"}):
            with self.subTest(extra):
                self.assertNotEqual(self.host("healthy", **extra).returncode, 0)

    def test_preflight_needs_every_setting(self):
        self.settings.write_text("CRON_SECRET=x\n")
        done = self.host("preflight")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("setting missing", done.stderr)

    def test_migrations_are_never_run(self):
        done = self.host("install", self.second, "a1", "-", "2027_x.sql")
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(self.host("live").stdout.strip(), self.first)


if __name__ == "__main__":
    unittest.main()
