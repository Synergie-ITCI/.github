"""The PR #929 OTP dashboard correction has an exact, SQL-free, short-lived review."""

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


HEAD = "62524b28e24605f68f63a6c4a6d51886f98bf179"
BASE = "8438a407d843fa614d647bb0278bbc4d32fa1c83"
MERGE = "b9250ebec78cba1e547a871c181a32ea4fc7b9d6"
REVISIONS = ["20260909_0041", "20261130_0083"]


class FieldzillaPr929DashboardReleaseAuthorizationTests(unittest.TestCase):
    def test_review_is_exact_time_limited_and_has_no_relaxations(self):
        policy = json.loads((ROOT / "policy/pr-qa-policy.json").read_text())
        rows = [
            row for row in policy["one_time_baseline_alignments"]
            if row.get("repository_id") == 1315697868 and row.get("pr_number") == 929
        ]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["expected_head_sha"], row["expected_base_sha"]), (HEAD, BASE))
        self.assertEqual((row["head_ref"], row["base_ref"]), ("fix/dashboard-actionable-otp-metrics", "main"))
        self.assertEqual((row["allowed_changed_files"], row["allowed_effective_additions"]), (8, 125))
        self.assertEqual(row["relaxations"], [])
        self.assertIn(MERGE, row["purpose"])
        self.assertEqual(
            datetime.fromisoformat(row["expires_after"]) - datetime.fromisoformat(row["issued_at"]),
            timedelta(hours=12),
        )
        schema = json.loads((ROOT / "schemas/one-time-baseline.schema.json").read_text())
        self.assertEqual(schema_errors(row, schema), [])

    def test_rollout_keeps_existing_schema_and_rejects_unreviewed_sql(self):
        manifest = {
            "scope": "production", "operation": "rollout", "promotion_pr": 929,
            "application": {"source_sha": HEAD}, "base_sha": BASE,
            "review_authorizations": {"baseline": "90862baa-fb43-4b6f-80a1-6cd7ee659f03", "sql": None},
            "database": {
                "name": "fieldzilla_production", "role": "pmp_fieldzilla_prod_migrator",
                "before": REVISIONS, "after": REVISIONS,
            },
        }
        self.assertTrue(is_sql_free_update(manifest))
        self.assertFalse(legacy_sql_free_update({**manifest, "application": {"source_sha": "0" * 40}}))
        self.assertFalse(legacy_sql_free_update({**manifest, "database": {**manifest["database"], "after": ["20260909_0041", "20261201_0084"]}}))

        def no_sql(path):
            if path.endswith("/pulls/929/files?per_page=100&page=1"):
                return [{"filename": "apps/api/app/modules/reporting/repository.py"}]
            raise AssertionError(path)

        verify_no_changed_sql(manifest, api=no_sql)

        def changed_sql(path):
            if path.endswith("/pulls/929/files?per_page=100&page=1"):
                return [{"filename": "apps/api/alembic/versions/20261201_0084_unreviewed.py"}]
            raise AssertionError(path)

        with self.assertRaises(ValueError):
            verify_no_changed_sql(manifest, api=changed_sql)


if __name__ == "__main__":
    unittest.main()
