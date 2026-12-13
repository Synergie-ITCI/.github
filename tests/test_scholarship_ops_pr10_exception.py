"""Bind the Scholarship Intelligence PR #10 exception to its reviewed content."""

import json
from pathlib import Path
from unittest import TestCase


ROOT = Path(__file__).resolve().parents[1]
POLICY = json.loads((ROOT / "policy/pr-qa-policy.json").read_text())
REPOSITORY = "Synergie-ITCI/scholarship-ops-intelligence"
ENTRIES = [
    row for row in POLICY["governance"]["critical_infrastructure_paths"]
    if row.get("repository") == REPOSITORY and row.get("pr_number") == 10
]


class ScholarshipOpsPr10ExceptionTests(TestCase):
    def test_there_is_exactly_one_entry_for_one_pull_request(self):
        self.assertEqual(len(ENTRIES), 1)
        self.assertEqual(ENTRIES[0]["pr_number"], 10)
        self.assertNotIn("protected_staging_ancestor_sha", ENTRIES[0])

    def test_entry_is_bound_to_the_reviewed_base_head_and_files(self):
        entry = ENTRIES[0]
        self.assertEqual(entry["expected_base_sha"],
                         "ff6d04c90b867a5e264e72a4f4410ca189dc5770")
        self.assertEqual(entry["expected_head_sha"],
                         "96f9eafe0ee8126089340841922a5a18ea8dd414")
        self.assertEqual(len(entry["paths"]), 17)
        self.assertEqual(set(entry["paths"]), set(entry["file_sha256"]))
        for path, digest in entry["file_sha256"].items():
            self.assertNotIn("*", path)
            self.assertRegex(digest, r"^[0-9a-f]{64}$")
