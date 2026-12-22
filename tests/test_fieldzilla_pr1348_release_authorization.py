"""FieldZilla release promotion PR #1348 (batch 2): exact, short-lived release authorisation records.

Asserts the bound identity, the one-record-per-PR rule, the 24 h window and schema validity.
The chain verifier itself is covered in tests/test_fieldzilla_audited_migration_chain.py.
"""

import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pr-qa"))

from baseline_authorization import schema_errors  # noqa: E402
from migration_authorization import validate_records  # noqa: E402

PR = 1348
HEAD = "9229242f71d45f74ba0fca21e5533a0fbea0cb94"
BASE = "3058b70bbe67945ac50610b653e7469752adbb87"
HEAD_REF = "promote/fieldzilla-release-batch-2"
CHAIN = [
    ("apps/api/alembic/versions/20261221_0111_consent_script_recordings.py",
     "f1c392bf3f4be90cf3773ea67f44566c63ae75e2a56c884e7146e69f3b348946"),
    ("apps/api/alembic/versions/20261221_0112_survey_completion_gap_export.py",
     "5d8bea615b4d09afb72cac026ec3fe7b03111a4c9a4f99d85820d749977083fe"),
]
DATABASE = {"before": ["20260909_0041", "20261221_0110"], "after": ["20260909_0041", "20261221_0112"]}


class Pr1348ReleaseAuthorizationTests(unittest.TestCase):
    def rows(self):
        policy = json.loads((ROOT / "policy/pr-qa-policy.json").read_text())
        baseline = [r for r in policy["one_time_baseline_alignments"]
                    if r.get("repository_id") == 1315697868 and r.get("pr_number") == PR]
        sql = json.loads((ROOT / "policy/audited-migration-authorizations.json").read_text())
        reviews = [r for r in sql if r.get("repository_id") == 1315697868 and r.get("pr_number") == PR]
        self.assertEqual((len(baseline), len(reviews)), (1, 1))
        return baseline[0], reviews[0], sql

    def test_exact_head_base_ids_and_zero_relaxation_baseline(self):
        baseline, review, _ = self.rows()
        for row in (baseline, review):
            self.assertEqual((row["expected_head_sha"], row["expected_base_sha"]), (HEAD, BASE))
            self.assertEqual((row["head_ref"], row["base_ref"]), (HEAD_REF, "main"))
        self.assertNotEqual(baseline["authorization_id"], review["authorization_id"])
        self.assertEqual(baseline["relaxations"], [])
        schema = json.loads((ROOT / "schemas/one-time-baseline.schema.json").read_text())
        self.assertEqual(schema_errors(baseline, schema), [])

    def test_windows_are_at_most_24_hours_and_match_between_records(self):
        baseline, review, _ = self.rows()
        self.assertEqual(baseline["issued_at"], review["issued_at"])
        self.assertEqual(baseline["expires_after"], review["expires_at"])
        span = datetime.fromisoformat(review["expires_at"]) - datetime.fromisoformat(review["issued_at"])
        self.assertGreater(span, timedelta(0))
        self.assertLessEqual(span, timedelta(hours=24))

    def test_sql_record_is_the_exact_ordered_chain_and_valid(self):
        _, review, sql = self.rows()
        self.assertEqual([(i["migration_path"], i["migration_sha256"]) for i in review["migration_chain"]], CHAIN)
        self.assertEqual((review["migration_path"], review["migration_sha256"]), CHAIN[-1])
        self.assertEqual(review["expected_database"], DATABASE)
        self.assertEqual(review["approved_reviewer"], {"login": "SaurabhVermaIN", "id": 52234089})
        validate_records(sql)
        schema = json.loads((ROOT / "schemas/audited-migration-authorizations.schema.json").read_text())
        self.assertEqual(schema_errors(sql, schema), [])


if __name__ == "__main__":
    unittest.main()
