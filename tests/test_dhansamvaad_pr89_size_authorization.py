"""Bind the Dhansamvaad development alignment size allowance to one exact PR."""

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

REPOSITORY = "Synergie-ITCI/dhansamvaad-new.synergieinsights.in"


class DhansamvaadPr89SizeAuthorizationTests(unittest.TestCase):
    def test_exact_scope_and_only_diff_size(self):
        policy = json.loads((ROOT / "policy/pr-qa-policy.json").read_text())
        schema = json.loads((ROOT / "schemas/one-time-baseline.schema.json").read_text())
        entries = [
            item for item in policy["one_time_baseline_alignments"]
            if item.get("repository") == REPOSITORY and item.get("pr_number") == 89
        ]
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(schema_errors(entry, schema), [])
        self.assertEqual(entry["repository_id"], 1117288929)
        self.assertEqual(entry["expected_head_sha"], "f56f166e63370b856bbb07c80914730fb7df1f21")
        self.assertEqual(entry["expected_base_sha"], "15c358363edceeb0114af189ac049a32b52e6357")
        self.assertEqual((entry["head_ref"], entry["base_ref"]),
                         ("chore/align-development-and-rollback-fix", "development"))
        self.assertEqual(entry["allowed_effective_additions"], 7855)
        self.assertEqual(entry["allowed_changed_files"], 105)
        self.assertEqual(entry["minimum_changed_files"], 105)
        self.assertEqual(entry["relaxations"], ["diff_size"])
        self.assertNotIn("promotion_scope", entry)
        issued = datetime.fromisoformat(entry["issued_at"].replace("Z", "+00:00"))
        expires = datetime.fromisoformat(entry["expires_after"].replace("Z", "+00:00"))
        self.assertEqual(expires - issued, timedelta(hours=23))

        ctx = PRContext(
            repo=ROOT, config={}, policy=policy, changed_files=[],
            head_ref=entry["head_ref"], base_ref=entry["base_ref"],
            event={"repository": {"full_name": REPOSITORY}, "pull_request": {"number": 89}},
        )
        self.assertEqual(qa.baseline_policy(ctx), entry)
        ctx.event["pull_request"]["number"] = 86
        self.assertNotEqual(qa.baseline_policy(ctx), entry)


if __name__ == "__main__":
    unittest.main()
