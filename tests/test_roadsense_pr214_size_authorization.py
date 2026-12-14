"""Keep the RoadSense PR #214 size decision bound to its reviewed head."""

import json
import sys
import unittest
import uuid
from datetime import datetime, timedelta
from pathlib import Path


POLICY = Path(__file__).resolve().parents[1] / "policy/pr-qa-policy.json"
ROOT = POLICY.parents[1]
sys.path.insert(0, str(ROOT / "pr-qa"))
from baseline_authorization import schema_errors


class RoadSensePR214SizeAuthorizationTests(unittest.TestCase):
    def test_only_exact_head_diff_size_is_authorized(self):
        entries = json.loads(POLICY.read_text())["one_time_baseline_alignments"]
        matches = [entry for entry in entries if (
            entry.get("repository"), entry.get("pr_number")) ==
            ("Synergie-ITCI/roadsense-production-dashboard", 214)]
        self.assertEqual(len(matches), 1)
        entry = matches[0]
        schema = json.loads((ROOT / "schemas/one-time-baseline.schema.json").read_text())
        self.assertEqual(schema_errors(entry, schema), [])
        self.assertTrue(entry["enabled"])
        self.assertEqual(entry["repository_id"], 1426678649)
        self.assertEqual(entry["expected_head_sha"],
                         "7ec554ec93ebbdbc5665db24546292af7506beec")
        self.assertEqual(entry["expected_base_sha"],
                         "7cc0e936da2bb1e0252864d18cc3411dd7ba0b6e")
        self.assertEqual((entry["head_ref"], entry["base_ref"]),
                         ("feature/morth-2025-integration", "development"))
        self.assertEqual((entry["allowed_effective_additions"],
                          entry["allowed_changed_files"],
                          entry["minimum_changed_files"]), (66331, 189, 189))
        self.assertEqual(entry["relaxations"], ["diff_size"])
        self.assertEqual(uuid.UUID(entry["authorization_id"]).version, 4)
        self.assertEqual(entry["required_pr_body_marker"],
                         "ROADSENSE-PR214-EXACT-HEAD-SIZE-" +
                         entry["authorization_id"].split("-")[0].upper())
        issued = datetime.fromisoformat(entry["issued_at"].replace("Z", "+00:00"))
        expiry = datetime.fromisoformat(entry["expires_after"].replace("Z", "+00:00"))
        self.assertLessEqual(expiry - issued, timedelta(hours=24))
        self.assertGreater(expiry, issued)
        self.assertIn("grants no data publication, merge or deployment authority",
                      entry["purpose"])
        self.assertNotIn("promotion_scope", entry)


if __name__ == "__main__":
    unittest.main()
