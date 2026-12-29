"""The Muskaan adapter, caller and roles."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "tools" / "adapters")]

import muskaan  # noqa: E402
import release_run as run  # noqa: E402

REPOSITORY = "Synergie-ITCI/muskaan"
SCRIPT = ROOT / "tools" / "adapters" / "muskaan.sh"


class Repository(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.top = Path(temp.name)
        self.repo = self.top / "app"
        self.repo.mkdir()
        self.git("init", "-q")
        self.write("index.php", "<?php // one\n")
        self.write("uploads/.htaccess", "guard\n")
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


class MuskaanReleaseTests(Repository):
    def test_registered_for_the_shared_engine(self):
        entry = run.application(REPOSITORY, "muskaan")
        self.assertEqual((entry["adapter"], entry["target"]), ("muskaan", "ssm-host"))

    def test_a_new_migration_is_runnable_and_its_risk_is_disclosed(self):
        self.write("application/migrations/014_add_table.php",
                   "<?php class Migration_Add_table { function up() { $this->dbforge->add_field(array()); "
                   "$this->dbforge->create_table('t', TRUE); } }\n")
        self.write("application/migrations/015_reset.php",
                   "<?php class Migration_Reset { function up() { $this->db->where_in('Id', array(1))"
                   "->update('ScholarshipAmount', array('UTRNumber' => NULL)); } }\n")
        added, edited = muskaan.data_changes(self.repo, self.first, self.commit())
        self.assertEqual([m["name"] for m in added], ["014_add_table", "015_reset"])
        self.assertTrue(all(m["runnable"] for m in added))
        self.assertEqual(added[0]["risk"], [])
        self.assertTrue(any("update" in r for r in added[1]["risk"]))
        self.assertEqual(edited, [])

    def test_code_that_reaches_outside_the_database_is_a_disclosed_risk(self):
        for source in ("<?php exec('rm -rf x');", "<?php $this->db->query('DROP TABLE a');",
                       "<?php $this->db->mystery();", "<?php // update( only in a comment\n$this->db->get('t');"):
            found = muskaan.risks(source)
            self.assertEqual(bool(found), "comment" not in source, source)

    def test_a_badly_named_or_stray_database_file_cannot_run(self):
        for name in ("application/migrations/x_bad.php", "other/dump.SQL"):
            self.write(name, "change\n")
        added, _ = muskaan.data_changes(self.repo, self.first, self.commit())
        self.assertEqual(len(added), 2)
        self.assertFalse(any(m["runnable"] for m in added))
        self.assertTrue(all(m["risk"] for m in added))

    def test_a_code_change_has_no_data_changes(self):
        self.write("index.php", "<?php // two\n")
        second = self.commit()
        self.assertEqual(muskaan.data_changes(self.repo, self.first, second), ([], []))
        self.assertFalse(muskaan.dependencies_changed(self.repo, self.first, second))


class MuskaanHostScriptTests(Repository):
    """Runs castrol.sh against a checkout whose upload folder is a link to shared storage."""

    def setUp(self):
        super().setUp()
        self.write("index.php", "<?php // two\n")
        self.write("added.php", "<?php\n")
        self.second = self.commit()
        self.git("reset", "-q", "--hard", self.first)
        shared = self.top / "shared"
        (self.repo / "uploads").rename(shared)
        (shared / "photo.jpg").write_text("user upload")
        (self.repo / "uploads").symlink_to(shared)
        bin_dir = self.top / "bin"
        bin_dir.mkdir()
        for name, body in (("flock", "exit 0"), ("php", "echo; echo --db-ok--")):
            (bin_dir / name).write_text(f"#!/bin/sh\n{body}\n")
            (bin_dir / name).chmod(0o755)
        self.env = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "APP_DIR": str(self.repo),
                    "WORK_DIR": str(self.top / "work"), "LOG_DIR": str(self.top),
                    "DEPLOY_ENV": "production", "HEALTH_URL": "file:///dev/null"}

    def host(self, *args):
        return subprocess.run(["bash", str(SCRIPT), *args], env=self.env, capture_output=True, text=True)

    def assert_link_intact(self):
        self.assertTrue((self.repo / "uploads").is_symlink())
        self.assertEqual((self.repo / "uploads" / "photo.jpg").read_text(), "user upload")

    def test_install_and_restore_keep_the_shared_folder_linked(self):
        self.assertEqual(self.host("preflight").returncode, 0)
        done = self.host("install", self.second, "a1", "-")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.host("live").stdout.strip(), self.second)
        self.assertTrue((self.repo / "added.php").exists())
        self.assert_link_intact()
        done = self.host("restore", self.first)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.host("live").stdout.strip(), self.first)
        self.assertEqual((self.repo / "index.php").read_text(), "<?php // one\n")
        self.assertFalse((self.repo / "added.php").exists())
        self.assert_link_intact()

    def test_a_release_touching_shared_storage_is_refused(self):
        (self.repo / "uploads").unlink()
        self.git("checkout", "-q", "--", "uploads")
        self.write("uploads/.htaccess", "changed\n")
        third = self.commit()
        self.git("reset", "-q", "--hard", self.first)
        (self.repo / "uploads").rename(self.top / "plain")
        (self.repo / "uploads").symlink_to(self.top / "shared")
        done = self.host("install", third, "a1", "-")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("shared storage", done.stderr)
        self.assertEqual(self.host("live").stdout.strip(), self.first)
        self.assert_link_intact()

    def test_a_file_edited_on_the_host_is_never_overwritten(self):
        (self.repo / "index.php").write_text("hand edit")
        self.assertNotEqual(self.host("preflight").returncode, 0)
        self.assertNotEqual(self.host("install", self.second, "a1", "-").returncode, 0)
        self.assertEqual((self.repo / "index.php").read_text(), "hand edit")

    def test_report_files_the_application_writes_are_kept(self):
        report = self.repo / "output" / "all.csv"
        self.git("config", "release.applicationWritten", "output")
        self.write("output/all.csv", "repository copy\n")
        base = self.commit()
        self.write("index.php", "<?php // three\n")
        next_commit = self.commit()
        self.git("reset", "-q", "--soft", base)
        self.git("reset", "-q", "--", ".")
        (self.repo / "index.php").write_text("<?php // one\n")
        self.git("checkout", "-q", "--", "index.php")
        report.write_text("live report data\n")
        self.assertEqual(self.host("preflight").returncode, 0)
        done = self.host("install", next_commit, "a2", "-")
        self.assertEqual(done.returncode, 0, done.stderr)
        done = self.host("restore", base)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(report.read_text(), "live report data\n")
        self.git("config", "--unset-all", "release.applicationWritten")
        self.assertNotEqual(self.host("preflight").returncode, 0)

    def test_a_database_without_a_migration_record_is_refused_before_anything_runs(self):
        text = SCRIPT.read_text()
        self.assertIn("release_migrations", text)
        self.assertIn("must be baselined by the owner first", text)
        self.assertNotIn("FROM migrations", text)
        self.assertIn('how <> \\"skipped\\"', text)
        self.assertLess(text.index("have_record ||"), text.index('app_php scripts/run_migrations.php'))

    def test_a_migration_needs_the_applications_runner(self):
        done = self.host("install", self.second, "a1", "-", "014_x")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("run_migrations.php", done.stderr)

    def test_a_migration_name_is_checked_before_it_runs(self):
        done = self.host("install", self.second, "a1", "-", "../evil")
        self.assertNotEqual(done.returncode, 0)

    def test_the_host_script_has_valid_syntax(self):
        self.assertEqual(subprocess.run(["bash", "-n", str(SCRIPT)]).returncode, 0)


class MuskaanConfigurationTests(unittest.TestCase):
    def test_caller_runs_the_application_tests_before_releasing(self):
        caller = (ROOT / "examples" / "synergie-release-muskaan-caller.yml").read_text()
        self.assertIn("application: muskaan", caller)
        self.assertIn("  release:\n    needs: tests\n", caller)
        self.assertIn("php-version: '8.1'", caller)
        self.assertIn("php tests/migration_static.php", caller)
        self.assertIn("branches: [staging]", caller)
        self.assertEqual(caller.count("synergie-release.yml@<commit>"), 1)

    def test_roles_are_limited_to_muskaan(self):
        for name, branch in (("staging", "staging"), ("production", "main")):
            trust = (ROOT / "iam" / f"synergie-release-muskaan-{name}-trust.template.json").read_text()
            condition = json.loads(trust)["Statement"][0]["Condition"]["StringEquals"]
            self.assertEqual(condition["token.actions.githubusercontent.com:sub"],
                             f"repo:{REPOSITORY}:environment:muskaan-{name}")
            self.assertEqual(condition["token.actions.githubusercontent.com:ref"], f"refs/heads/{branch}")
            policy = (ROOT / "iam" / f"synergie-release-muskaan-{name}-policy.template.json").read_text()
            self.assertNotIn("astrol", policy + trust)
            self.assertIn(f"/db/{name}/", policy)


if __name__ == "__main__":
    unittest.main()
