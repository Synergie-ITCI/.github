"""PR #974 candidate window binds only the reviewed mobile backend integration."""

import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pr-qa"))

from baseline_authorization import schema_errors  # noqa: E402


class FieldzillaPr974CandidateWindowTests(unittest.TestCase):
    def test_exact_short_lived_zero_relaxation_record(self):
        policy = json.loads((ROOT / "policy/pr-qa-policy.json").read_text())
        rows = [row for row in policy["one_time_baseline_alignments"]
                if row.get("repository_id") == 1315697868 and row.get("pr_number") == 974]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["expected_head_sha"], row["expected_base_sha"]),
                         ("d87e6471d98bbcb5c72d5981dfdc516d01d54d57",
                          "67c0a83b81b5c01043212ea0787fddac0ec9d7d2"))
        self.assertEqual((row["allowed_changed_files"], row["allowed_effective_additions"]), (8, 255))
        self.assertEqual(row["relaxations"], [])
        self.assertEqual(datetime.fromisoformat(row["expires_after"]) - datetime.fromisoformat(row["issued_at"]),
                         timedelta(hours=12))
        schema = json.loads((ROOT / "schemas/one-time-baseline.schema.json").read_text())
        self.assertEqual(schema_errors(row, schema), [])


if __name__ == "__main__":
    unittest.main()
