"""FieldZilla promotion PR #1322: one exact, short-lived, zero-relaxation baseline record."""

import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pr-qa"))

from baseline_authorization import schema_errors  # noqa: E402

HEAD = "c478384fa03c44297218efb99950460aa37118b7"
BASE = "624aa3fa1f5af329aa70ad31fdf0f77654993682"
BASELINE_ID = "f5b8f630-d4ae-4a3f-8684-4080732bbbc5"


class Pr1322ReleaseAuthorizationTests(unittest.TestCase):
    def row(self):
        policy = json.loads((ROOT / "policy/pr-qa-policy.json").read_text())
        rows = [r for r in policy["one_time_baseline_alignments"]
                if r.get("repository_id") == 1315697868 and r.get("pr_number") == 1322]
        self.assertEqual(len(rows), 1)
        return rows[0]

    def test_exact_head_base_id_and_zero_relaxation(self):
        row = self.row()
        self.assertEqual((row["expected_head_sha"], row["expected_base_sha"]), (HEAD, BASE))
        self.assertEqual((row["head_ref"], row["base_ref"]), ("staging", "main"))
        self.assertEqual(row["authorization_id"], BASELINE_ID)
        self.assertEqual(row["relaxations"], [])
        schema = json.loads((ROOT / "schemas/one-time-baseline.schema.json").read_text())
        self.assertEqual(schema_errors(row, schema), [])

    def test_window_is_at_most_24_hours(self):
        row = self.row()
        span = datetime.fromisoformat(row["expires_after"]) - datetime.fromisoformat(row["issued_at"])
        self.assertGreater(span, timedelta(0))
        self.assertLessEqual(span, timedelta(hours=24))


if __name__ == "__main__":
    unittest.main()
