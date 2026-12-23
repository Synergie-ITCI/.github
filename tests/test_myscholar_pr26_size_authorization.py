"""Bind the MyScholar PR 26 size allowance to one exact PR head and base."""

import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pr-qa"))

import pr_qa as qa
from adapters.base import PRContext
from baseline_authorization import schema_errors

REPOSITORY = "Synergie-ITCI/myscholar"


class MyScholarPr26SizeAuthorizationTests(unittest.TestCase):
    def test_exact_scope_and_only_diff_size(self):
        policy = json.loads((ROOT / "policy/pr-qa-policy.json").read_text())
        schema = json.loads((ROOT / "schemas/one-time-baseline.schema.json").read_text())
        entries = [
            item for item in policy["one_time_baseline_alignments"]
            if item.get("repository") == REPOSITORY and item.get("pr_number") == 26
        ]
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(schema_errors(entry, schema), [])
        self.assertEqual(entry["repository_id"], 986067390)
        self.assertEqual(entry["expected_head_sha"], "524e4ffdcd0be4643d96aa0d5e17be3ed6c5c7a9")
        self.assertEqual(entry["expected_base_sha"], "ed4e654314446d2e17c66eb95981d513d263acf4")
        self.assertEqual((entry["head_ref"], entry["base_ref"]), ("staging", "main"))
        self.assertEqual(entry["allowed_effective_additions"], 5770)
        self.assertEqual(entry["allowed_changed_files"], 58)
        self.assertEqual(entry["minimum_changed_files"], 58)
        self.assertEqual(entry["relaxations"], ["diff_size"])
        self.assertEqual(entry["required_pr_body_marker"], "MYSCHOLAR-PR26-EXACT-SIZE-524E4FF")
        self.assertNotIn("promotion_scope", entry)
        issued = datetime.fromisoformat(entry["issued_at"].replace("Z", "+00:00"))
        expires = datetime.fromisoformat(entry["expires_after"].replace("Z", "+00:00"))
        self.assertLessEqual(expires - issued, timedelta(hours=24))

        ctx = PRContext(
            repo=ROOT, config={}, policy=policy, changed_files=[],
            head_ref=entry["head_ref"], base_ref=entry["base_ref"],
            event={"repository": {"full_name": REPOSITORY}, "pull_request": {"number": 26}},
        )
        self.assertEqual(qa.baseline_policy(ctx), entry)
        ctx.event["pull_request"]["number"] = 27
        self.assertNotEqual(qa.baseline_policy(ctx), entry)


if __name__ == "__main__":
    unittest.main()
