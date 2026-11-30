"""The superseding FieldZilla release remains exact and short-lived."""

import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pr-qa"))
from baseline_authorization import schema_errors  # noqa: E402

HEAD = "a4488b59f7a58e92195abb6e1196a8a1bcb9240a"
BASE = "7a3d88fc734398de6aa0f75c564e2e847057cdf7"
MIGRATION = "e4fcfdf0295f7e4e150d29d33aa931c273ffd9432f06fe0b006721ab86c57789"


class FieldzillaPr915ReleaseAuthorizationTests(unittest.TestCase):
    def test_exact_no_relaxation_review(self):
        policy = json.loads((ROOT / "policy/pr-qa-policy.json").read_text())
        rows = [row for row in policy["one_time_baseline_alignments"] if row.get("repository_id") == 1315697868 and row.get("pr_number") == 915]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["expected_head_sha"], row["expected_base_sha"]), (HEAD, BASE))
        self.assertEqual((row["allowed_changed_files"], row["allowed_effective_additions"]), (1, 2))
        self.assertEqual(row["relaxations"], [])
        self.assertEqual(schema_errors(row, json.loads((ROOT / "schemas/one-time-baseline.schema.json").read_text())), [])
        self.assertEqual(datetime.fromisoformat(row["expires_after"]) - datetime.fromisoformat(row["issued_at"]), timedelta(hours=12))

    def test_migration_review_is_rebound_to_corrected_bytes(self):
        policy = json.loads((ROOT / "policy/audited-migration-authorizations.json").read_text())
        rows = [row for row in policy if row.get("repository_id") == 1315697868 and row.get("pr_number") == 915]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["expected_head_sha"], row["expected_base_sha"]), (HEAD, BASE))
        self.assertEqual(row["migration_sha256"], MIGRATION)
        self.assertEqual(row["delete_fingerprints"], [])
        self.assertIn("does not authorize production execution", row["purpose"])
        self.assertEqual(schema_errors(policy, json.loads((ROOT / "schemas/audited-migration-authorizations.schema.json").read_text())), [])


if __name__ == "__main__":
    unittest.main()
