"""FieldZilla promotion PR #1318: one exact, short-lived, zero-relaxation baseline record."""

import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pr-qa"))

from baseline_authorization import schema_errors  # noqa: E402

HEAD = "0a51c7496889fe0135889c886cf3bae4de43d2ec"
BASE = "7d5b0826c901c40b0f0fdb2b199a85c7b9810659"
BASELINE_ID = "476c9898-31eb-4202-aaa8-d33ab98ff8dc"


class Pr1318ReleaseAuthorizationTests(unittest.TestCase):
    def row(self):
        policy = json.loads((ROOT / "policy/pr-qa-policy.json").read_text())
        rows = [r for r in policy["one_time_baseline_alignments"]
                if r.get("repository_id") == 1315697868 and r.get("pr_number") == 1318]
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
