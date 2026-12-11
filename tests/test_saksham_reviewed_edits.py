"""Saksham adapter: reviewed edits to applied migrations are accepted only for their pinned bytes.

Uses synthetic migrations in a throwaway repository and patches the pinned table, so no real
migration content (which once held a secret) enters this repository.
"""

import hashlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "tools" / "adapters")]
import saksham  # noqa: E402

OLD = b"INSERT INTO t VALUES (1, 'placeholder-old');\n"
NEW = b"INSERT INTO t VALUES (0, '') ON DUPLICATE KEY UPDATE id = id;\n"
OTHER = b"INSERT INTO t VALUES (1, 'something-else');\n"


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


class ReviewedEditsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "test")
        (self.repo / "database/migrations").mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True).stdout.decode().strip()

    def commit(self, files):
        for name, raw in files.items():
            path = self.repo / "database/migrations" / f"{name}.sql"
            if raw is None:
                path.unlink()
            else:
                path.write_bytes(raw)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "change")
        return self.git("rev-parse", "HEAD")

    def pinned(self, before=OLD, after=NEW):
        return mock.patch.dict(saksham.REVIEWED_EDITS, {"010_reviewed": (digest(before), digest(after))}, clear=True)

    def test_pinned_edit_is_not_reported(self):
        old = self.commit({"010_reviewed": OLD})
        new = self.commit({"010_reviewed": NEW})
        with self.pinned():
            self.assertEqual(saksham.data_changes(self.repo, old, new), ([], []))

    def test_edit_to_other_bytes_is_still_refused(self):
        old = self.commit({"010_reviewed": OLD})
        new = self.commit({"010_reviewed": OTHER})
        with self.pinned():
            self.assertEqual(saksham.data_changes(self.repo, old, new)[1], ["010_reviewed"])

    def test_edit_from_other_starting_bytes_is_still_refused(self):
        old = self.commit({"010_reviewed": OTHER})
        new = self.commit({"010_reviewed": NEW})
        with self.pinned():
            self.assertEqual(saksham.data_changes(self.repo, old, new)[1], ["010_reviewed"])

    def test_reverse_edit_is_still_refused(self):
        old = self.commit({"010_reviewed": NEW})
        new = self.commit({"010_reviewed": OLD})
        with self.pinned():
            self.assertEqual(saksham.data_changes(self.repo, old, new)[1], ["010_reviewed"])

    def test_deletion_is_still_refused(self):
        old = self.commit({"010_reviewed": OLD, "011_keep": OTHER})
        new = self.commit({"010_reviewed": None})
        with self.pinned():
            self.assertEqual(saksham.data_changes(self.repo, old, new)[1], ["010_reviewed"])

    def test_unlisted_migration_edit_is_still_refused(self):
        old = self.commit({"012_unlisted": OLD})
        new = self.commit({"012_unlisted": NEW})
        with self.pinned():
            self.assertEqual(saksham.data_changes(self.repo, old, new)[1], ["012_unlisted"])

    def test_added_migrations_are_unaffected(self):
        old = self.commit({"010_reviewed": OLD})
        new = self.commit({"010_reviewed": NEW, "030_new": OTHER})
        with self.pinned():
            added, edited = saksham.data_changes(self.repo, old, new)
        self.assertEqual(edited, [])
        self.assertEqual([m["name"] for m in added], ["030_new"])

    def test_real_pins_are_well_formed(self):
        self.assertEqual(set(saksham.REVIEWED_EDITS), {"010_sso_settings", "020_reset_sso_settings"})
        for before, after in saksham.REVIEWED_EDITS.values():
            self.assertRegex(before, r"^[0-9a-f]{64}$")
            self.assertRegex(after, r"^[0-9a-f]{64}$")
            self.assertNotEqual(before, after)


if __name__ == "__main__":
    unittest.main()
