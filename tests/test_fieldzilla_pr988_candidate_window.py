"""PR #988 candidate window binds only the reviewed chart fix."""

import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pr-qa"))

from baseline_authorization import schema_errors  # noqa: E402


class FieldzillaPr988CandidateWindowTests(unittest.TestCase):
    def test_exact_short_lived_zero_relaxation_record(self):
        policy = json.loads((ROOT / "policy/pr-qa-policy.json").read_text())
        rows = [row for row in policy["one_time_baseline_alignments"]
                if row.get("repository_id") == 1315697868 and row.get("pr_number") == 988]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["expected_head_sha"], row["expected_base_sha"]),
                         ("a3f0e75aa6bded702a8f8b3bbdd5c7b764d7218f",
                          "da393efb0c28cd43384c5369a503394670cdd401"))
        self.assertEqual((row["allowed_changed_files"], row["allowed_effective_additions"]), (5, 22))
        self.assertEqual(row["relaxations"], [])
        self.assertEqual(datetime.fromisoformat(row["expires_after"]) - datetime.fromisoformat(row["issued_at"]),
                         timedelta(hours=12))
        schema = json.loads((ROOT / "schemas/one-time-baseline.schema.json").read_text())
        self.assertEqual(schema_errors(row, schema), [])


if __name__ == "__main__":
    unittest.main()
