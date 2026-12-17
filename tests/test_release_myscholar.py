"""The MyScholar adapter, caller and roles."""

import json
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "tools" / "adapters")]

import myscholar  # noqa: E402
import release_aws  # noqa: E402
import release_run as run  # noqa: E402

REPOSITORY = "Synergie-ITCI/myscholar"
SCRIPT = ROOT / "tools" / "adapters" / "myscholar.sh"


class Repository(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.top = Path(temp.name)
        self.repo = self.top / "app"
        self.repo.mkdir()
        self.git("init", "-q")
        self.write("index.php", "<?php // one\n")
        self.write("application/controllers/home.php", "<?php // home\n")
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

    def migrations(self, *names):
        for name in names:
            self.write(f"database/migrations/{name}.sql", "-- stand-in\n")


class RegistrationTests(unittest.TestCase):
    def test_registered_for_the_shared_engine(self):
        entry = run.application(REPOSITORY, "myscholar")
        self.assertEqual((entry["adapter"], entry["target"]), ("myscholar", "ssm-host"))
        self.assertFalse(run.has_staging_server(entry))
        self.assertTrue(run.rehearses_database(entry))
        self.assertRegex(entry["bootstrap_live_sha"], r"^[0-9a-f]{40}$")

    def test_the_fixed_document_builds_for_production(self):
        built = release_aws.document("myscholar", "production", "www-data", "/var/www/x/public_html",
                                     "/var/www/x/public_html/application/logs", "https://example.invalid/",
                                     "/var/lib/synergie-release-myscholar")
        self.assertEqual(sorted(built["parameters"]), sorted(release_aws.PARAMETERS))
        self.assertLess(len(json.dumps(built)), 64000)

    def test_the_host_script_parses_and_pins_the_same_migrations(self):
        subprocess.run(["bash", "-n", str(SCRIPT)], check=True)
        text = SCRIPT.read_text()
        for name, digest in myscholar.PINNED.items():
            self.assertIn(f"{name} {digest}", text)
        for name in myscholar.EXCLUDED:
            self.assertNotIn(name, text)

    def test_the_host_script_keeps_the_protected_paths_and_the_login_model(self):
        text = SCRIPT.read_text()
        for protected in myscholar.PROTECTED:
            self.assertIn(protected, text)
        self.assertIn(" ".join(myscholar.RETAINED_ON_RESTORE), text)

    def test_caller_and_roles_name_only_this_application(self):
        caller = (ROOT / "examples/synergie-release-myscholar-caller.yml").read_text()
        self.assertIn("application: myscholar", caller)
        self.assertIn("database_rehearsal: true", caller)
        self.assertIn("php-version: '7.0'", caller)
        for environment in ("staging", "production"):
            for kind in ("policy", "trust"):
                text = (ROOT / f"iam/synergie-release-myscholar-{environment}-{kind}.template.json").read_text()
                json.loads(text)
                self.assertNotIn("astrol", text)
                self.assertNotIn("ipl", text.replace("principal", "").lower().replace("pipeline", ""))
            self.assertIn(f"environment:myscholar-{environment}", text)
            self.assertIn('"986067390"', text) if kind == "trust" else None
        production = json.loads((ROOT / "iam/synergie-release-myscholar-production-policy.template.json").read_text())
        self.assertIn("document/Synergie-Release-Myscholar-Production", json.dumps(production))


class MigrationTests(Repository):
    def pinned_repo(self):
        for name in myscholar.PINNED:
            self.write(f"database/migrations/{name}.sql", "x\n")

    def test_unreviewed_bytes_block_a_pinned_name(self):
        self.migrations(*myscholar.PINNED)
        added, edited = myscholar.data_changes(self.repo, self.first, self.commit())
        self.assertEqual(added, [])
        self.assertEqual(edited, sorted(myscholar.PINNED))

    def test_an_unpinned_file_blocks_and_the_shiksha_copy_is_not_released(self):
        self.migrations("2027_01_01_something_new")
        added, edited = myscholar.data_changes(self.repo, self.first, self.commit())
        self.assertIn("2027_01_01_something_new", edited)
        self.assertEqual(added, [])
        self.assertFalse(any(m["name"] in myscholar.EXCLUDED for m in added))

    def test_a_missing_pinned_file_blocks(self):
        added, edited = myscholar.data_changes(self.repo, self.first, self.first)
        self.assertEqual((added, sorted(edited)), ([], sorted(myscholar.PINNED)))

    def test_no_dependency_change_can_exist(self):
        self.assertFalse(myscholar.dependencies_changed(self.repo, self.first, self.first))


class ArtifactTests(Repository):
    def release(self):
        self.write("application/config/database.php", "<?php // secret\n")
        self.write("application/logs/index.html", "x")
        self.write("assets/uploads/index.html", "x")
        self.write("assets/uploads/applicant.pdf", "x")
        self.write("assets/css/a.css", "a{}")
        self.write("assets/dashboard/css/G/作業のお願い.txt", "x")
        self.write("tests/ci.sh", "x")
        self.write("database/MIGRATION_SAFETY.md", "x")
        self.write(".env", "SECRET=1")
        self.write("deploy/apache.conf", "x")
        return self.commit()

    def test_archive_is_reproducible_and_carries_only_the_release_area(self):
        sha = self.release()
        first, digest = myscholar.build_artifact(self.repo, sha, self.top)
        (self.top / "again").mkdir()
        second, again = myscholar.build_artifact(self.repo, sha, self.top / "again")
        self.assertEqual(digest, again)
        with tarfile.open(first) as archive:
            names = set(archive.getnames())
            manifest = json.load(archive.extractfile(myscholar.MANIFEST))
        self.assertEqual(manifest["sha"], sha)
        self.assertEqual(set(manifest["files"]) | {myscholar.MANIFEST}, names)
        for kept in ("index.php", "application/controllers/home.php", "assets/css/a.css",
                     "assets/dashboard/css/G/作業のお願い.txt"):
            self.assertIn(kept, names)
        for left_out in ("application/config/database.php", "application/logs/index.html", "assets/uploads/index.html",
                         "assets/uploads/applicant.pdf", "tests/ci.sh", "database/MIGRATION_SAFETY.md", ".env",
                         "deploy/apache.conf"):
            self.assertNotIn(left_out, names)

    def test_an_unsafe_path_cannot_be_released(self):
        self.write("assets/bad;name.txt", "x")
        sha = self.commit()
        with self.assertRaises(RuntimeError):
            myscholar.build_artifact(self.repo, sha, self.top)


if __name__ == "__main__":
    unittest.main()
