"""The VLS IPL size exception is narrow, exact-head and short lived."""

import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path


POLICY = Path(__file__).resolve().parents[1] / "policy/pr-qa-policy.json"


class VlsiplPr14SizeRenewalTest(unittest.TestCase):
    def test_exact_binding_and_scope(self):
        policy = json.loads(POLICY.read_text())
        rows = [
            row for row in policy["one_time_baseline_alignments"]
            if (row.get("repository"), row.get("pr_number")) == ("Synergie-ITCI/Vlsipl", 14)
        ]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["expected_head_sha"], "d4f82d12adffde222827622849e705ffa0c4022b")
        self.assertEqual(row["expected_base_sha"], "be5e0809eaeb7a9962aa4058bae47eee0efa94e0")
        self.assertEqual((row["head_ref"], row["base_ref"]), ("release/vlsipl-2026-27-clean", "main"))
        self.assertEqual(row["relaxations"], ["diff_size"])
        self.assertEqual((row["allowed_changed_files"], row["minimum_changed_files"]), (106, 106))
        self.assertEqual(row["allowed_effective_additions"], 23999)
        issued = datetime.fromisoformat(row["issued_at"].replace("Z", "+00:00"))
        expiry = datetime.fromisoformat(row["expires_after"].replace("Z", "+00:00"))
        self.assertTrue(timedelta(0) < expiry - issued <= timedelta(hours=24))
        self.assertIn("No application merge or deployment authority", row["purpose"])


if __name__ == "__main__":
    unittest.main()
