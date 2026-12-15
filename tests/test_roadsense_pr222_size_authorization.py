"""Bind the RoadSense main promotion size decision to one reviewed head."""

import json
import sys
import unittest
import uuid
from datetime import datetime, timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pr-qa"))
from baseline_authorization import schema_errors


class RoadSensePR222SizeAuthorizationTests(unittest.TestCase):
    def test_only_exact_main_promotion_diff_size_is_authorized(self):
        policy = json.loads((ROOT / "policy/pr-qa-policy.json").read_text())
        entries = [row for row in policy["one_time_baseline_alignments"]
                   if (row.get("repository"), row.get("pr_number")) ==
                   ("Synergie-ITCI/roadsense-production-dashboard", 222)]
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        schema = json.loads((ROOT / "schemas/one-time-baseline.schema.json").read_text())
        self.assertEqual(schema_errors(entry, schema), [])
        self.assertTrue(entry["enabled"])
        self.assertEqual(entry["repository_id"], 1426678649)
        self.assertEqual(entry["expected_head_sha"], "9cd97167cf3f7532e419f240f3e4f0bfe52c3198")
        self.assertEqual(entry["expected_base_sha"], "ce4da18032ea8aefa0b56c579ea3789c043ccc90")
        self.assertEqual((entry["head_ref"], entry["base_ref"]), ("staging", "main"))
        self.assertEqual((entry["allowed_effective_additions"], entry["allowed_changed_files"],
                          entry["minimum_changed_files"]), (66817, 196, 196))
        self.assertEqual(entry["relaxations"], ["diff_size"])
        self.assertEqual(policy["minimum_thresholds"]["max_additions"], 5000)
        self.assertEqual(uuid.UUID(entry["authorization_id"]).version, 4)
        self.assertEqual(entry["required_pr_body_marker"],
                         "ROADSENSE-PR222-EXACT-HEAD-SIZE-" +
                         entry["authorization_id"].split("-")[0].upper())
        issued = datetime.fromisoformat(entry["issued_at"].replace("Z", "+00:00"))
        expiry = datetime.fromisoformat(entry["expires_after"].replace("Z", "+00:00"))
        self.assertGreater(expiry, issued)
        self.assertLessEqual(expiry - issued, timedelta(hours=24))
        self.assertIn("grants no Gate C approval, main merge, production publication or deployment authority",
                      entry["purpose"])
        self.assertNotIn("promotion_scope", entry)


if __name__ == "__main__":
    unittest.main()
