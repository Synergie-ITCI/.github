"""PR #966 candidate window binds only the reviewed dashboard source."""

import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pr-qa"))

from baseline_authorization import schema_errors  # noqa: E402


class FieldzillaPr966CandidateWindowTests(unittest.TestCase):
    def test_exact_short_lived_zero_relaxation_record(self):
        policy = json.loads((ROOT / "policy/pr-qa-policy.json").read_text())
        rows = [
            row for row in policy["one_time_baseline_alignments"]
            if row.get("repository_id") == 1315697868 and row.get("pr_number") == 966
        ]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["authorization_id"], "5e9d4256-426b-4b29-92e4-f26e75d8c038")
        self.assertEqual(
            (row["expected_head_sha"], row["expected_base_sha"]),
            (
                "44afd49d05d150b3dcd6808dd24724f0642b7392",
                "e217853031a90ae876736477be5abe5447e0b140",
            ),
        )
        self.assertEqual(row["head_ref"], "feat/nidaan-dashboard-visual-sections")
        self.assertEqual((row["allowed_changed_files"], row["allowed_effective_additions"]), (24, 1411))
        self.assertIn("03acee5f1f8f548f401a99d61f3d733d80edcda1", row["purpose"])
        self.assertEqual(row["relaxations"], [])
        self.assertEqual(
            datetime.fromisoformat(row["expires_after"]) - datetime.fromisoformat(row["issued_at"]),
            timedelta(hours=12),
        )
        schema = json.loads((ROOT / "schemas/one-time-baseline.schema.json").read_text())
        self.assertEqual(schema_errors(row, schema), [])


if __name__ == "__main__":
    unittest.main()
