"""The PR #923 visual release has an exact, SQL-free, short-lived review."""

import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pr-qa"))
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from baseline_authorization import schema_errors  # noqa: E402
from issued_windows import is_sql_free_update, legacy_sql_free_update, verify_no_changed_sql  # noqa: E402


HEAD = "c02a430e18a7f1caaf9e8ace7d8a9a7e991b30e8"
BASE = "05284504c9d14d8d909c66b6677b77828ef484aa"
MERGE = "8f1b1d0db144bdaa46d0175934cc22cf390bba7e"
REVISIONS = ["20260909_0041", "20261130_0083"]


class FieldzillaPr923DashboardReleaseAuthorizationTests(unittest.TestCase):
    def test_review_is_exact_time_limited_and_has_no_relaxations(self):
        policy = json.loads((ROOT / "policy/pr-qa-policy.json").read_text())
        rows = [
            row for row in policy["one_time_baseline_alignments"]
            if row.get("repository_id") == 1315697868 and row.get("pr_number") == 923
        ]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["expected_head_sha"], row["expected_base_sha"]), (HEAD, BASE))
        self.assertEqual((row["head_ref"], row["base_ref"]), ("feat/enterprise-dashboard-visuals", "main"))
        self.assertEqual((row["allowed_changed_files"], row["allowed_effective_additions"]), (24, 756))
        self.assertEqual(row["relaxations"], [])
        self.assertIn(MERGE, row["purpose"])
        self.assertEqual(
            datetime.fromisoformat(row["expires_after"]) - datetime.fromisoformat(row["issued_at"]),
            timedelta(hours=12),
        )
        schema = json.loads((ROOT / "schemas/one-time-baseline.schema.json").read_text())
        self.assertEqual(schema_errors(row, schema), [])

    def test_rollout_keeps_the_existing_schema_and_rejects_other_revisions(self):
        manifest = {
            "scope": "production", "operation": "rollout", "promotion_pr": 923,
            "application": {"source_sha": HEAD}, "base_sha": BASE,
            "review_authorizations": {"baseline": "0d3d30a3-4204-455e-b366-16b5e1d30376", "sql": None},
            "database": {
                "name": "fieldzilla_production", "role": "pmp_fieldzilla_prod_migrator",
                "before": REVISIONS, "after": REVISIONS,
            },
        }
        self.assertTrue(is_sql_free_update(manifest))
        self.assertFalse(legacy_sql_free_update({**manifest, "application": {"source_sha": "0" * 40}}))
        self.assertFalse(legacy_sql_free_update({**manifest, "database": {**manifest["database"], "after": ["20260909_0041", "20261130_0084"]}}))

        def no_sql(path):
            if path.endswith("/pulls/923/files?per_page=100&page=1"):
                return [{"filename": "apps/admin-web/src/analytics/widgets.tsx"}]
            raise AssertionError(path)

        verify_no_changed_sql(manifest, api=no_sql)

        def changed_sql(path):
            if path.endswith("/pulls/923/files?per_page=100&page=1"):
                return [{"filename": "apps/api/alembic/versions/20261130_0084_unreviewed.py"}]
            raise AssertionError(path)

        with self.assertRaises(ValueError):
            verify_no_changed_sql(manifest, api=changed_sql)


if __name__ == "__main__":
    unittest.main()
