"""Pin the one-time RoadSense evidence-size decision to the reviewed PR patch."""

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class RoadSensePR187SizeAuthorizationTests(unittest.TestCase):
    def test_only_exact_diff_size_is_authorized(self):
        policy = json.loads((ROOT / "policy/pr-qa-policy.json").read_text())
        entries = [entry for entry in policy["one_time_baseline_alignments"]
                   if (entry.get("repository"), entry.get("pr_number")) ==
                   ("Synergie-ITCI/roadsense-production-dashboard", 187)]
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry["repository_id"], 1426678649)
        self.assertEqual(entry["expected_head_sha"],
                         "970fad6f7a674c2222e1676b3bad85601502657b")
        self.assertEqual(entry["expected_base_sha"],
                         "cbb2f8c797e4e45684147706a6f08c3ec24db2e8")
        self.assertEqual((entry["head_ref"], entry["base_ref"]),
                         ("promote/parliamentary-intelligence-main", "main"))
        self.assertEqual((entry["allowed_effective_additions"],
                          entry["allowed_changed_files"],
                          entry["minimum_changed_files"]), (5233, 25, 25))
        self.assertEqual(entry["relaxations"], ["diff_size"])
        self.assertIn("3865b6fdb0b3791c2f40863d7e40d5dcfa82d23d50869e06637c496d0d06a74b",
                      entry["purpose"])
        self.assertNotIn("promotion_scope", entry)


if __name__ == "__main__":
    unittest.main()
