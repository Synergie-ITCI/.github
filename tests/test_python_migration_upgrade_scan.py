"""Python (Alembic) migrations: the downgrade body is not scanned, everything else still is.

Scoped by policy to named repositories; every other repository keeps the whole-file scan.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pr-qa"))
import pr_qa as qa  # noqa: E402
from adapters.base import PRContext  # noqa: E402

POLICY = json.loads((ROOT / "policy" / "pr-qa-policy.json").read_text())
LISTED = "Synergie-ITCI/programme-management-platform"

DOWNGRADE_ONLY = '''"""add table"""
revision = "0001"


def upgrade() -> None:
    op.execute("CREATE TABLE widgets (id int)")


def downgrade() -> None:
    op.execute("DROP TABLE widgets")
    op.execute("DELETE FROM widgets")
'''

UPGRADE_DROP = '''revision = "0002"


def upgrade() -> None:
    op.execute("DROP TABLE legacy")


def downgrade() -> None:
    op.execute("CREATE TABLE legacy (id int)")
'''

MODULE_LEVEL_SQL = '''revision = "0003"
FUNCTION = "CREATE FUNCTION f() ... DELETE FROM role_permissions ..."


def upgrade() -> None:
    op.execute(FUNCTION)


def downgrade() -> None:
    op.execute("DROP FUNCTION f()")


TRAILER = "DELETE FROM after_downgrade"
'''


class PythonMigrationUpgradeScan(unittest.TestCase):
    def ctx(self, repository: str) -> PRContext:
        return PRContext(
            repo=ROOT, config={}, policy=POLICY, changed_files=[], head_ref="h", base_ref="main",
            event={"repository": {"full_name": repository}, "pull_request": {"number": 1}},
        )

    def risk(self, repository: str, source: str) -> str:
        text = qa.migration_risk_text(self.ctx(repository), source).upper()
        return "critical" if "DROP TABLE" in text or "DELETE FROM" in text else "clear"

    def test_listed_repository_ignores_destructive_statements_only_in_downgrade(self):
        self.assertEqual(self.risk(LISTED, DOWNGRADE_ONLY), "clear")

    def test_listed_repository_still_blocks_destructive_upgrade(self):
        self.assertEqual(self.risk(LISTED, UPGRADE_DROP), "critical")

    def test_listed_repository_still_sees_module_level_sql_and_code_after_downgrade(self):
        scanned = qa.migration_risk_text(self.ctx(LISTED), MODULE_LEVEL_SQL)
        self.assertIn("DELETE FROM role_permissions", scanned)
        self.assertIn("DELETE FROM after_downgrade", scanned)
        self.assertNotIn("DROP FUNCTION", scanned)

    def test_other_repositories_keep_the_whole_file_scan(self):
        for repository in ("Synergie-ITCI/other-app", ""):
            self.assertEqual(self.risk(repository, DOWNGRADE_ONLY), "critical")
            self.assertEqual(
                qa.migration_risk_text(self.ctx(repository), DOWNGRADE_ONLY), DOWNGRADE_ONLY
            )

    def test_non_alembic_file_in_listed_repository_is_scanned_whole(self):
        php = "<?php function up() {} function down() { DROP TABLE x; }"
        self.assertEqual(qa.migration_risk_text(self.ctx(LISTED), php), "function up() {} ")

    def test_only_this_repository_is_listed(self):
        self.assertEqual(POLICY["python_migration_upgrade_scan_repositories"], [LISTED])


if __name__ == "__main__":
    unittest.main()
