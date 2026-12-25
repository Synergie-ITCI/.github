"""Bind the Scholarship Intelligence PR #14 exception to its reviewed content."""

import json
from pathlib import Path
from unittest import TestCase


ROOT = Path(__file__).resolve().parents[1]
POLICY = json.loads((ROOT / "policy/pr-qa-policy.json").read_text())
REPOSITORY = "Synergie-ITCI/scholarship-ops-intelligence"
ENTRIES = [
    row for row in POLICY["governance"]["critical_infrastructure_paths"]
    if row.get("repository") == REPOSITORY and row.get("pr_number") == 14
]


class ScholarshipOpsPr14ExceptionTests(TestCase):
    def test_there_is_exactly_one_entry_for_one_pull_request(self):
        self.assertEqual(len(ENTRIES), 1)
        self.assertEqual(ENTRIES[0]["pr_number"], 14)
        self.assertNotIn("protected_staging_ancestor_sha", ENTRIES[0])

    def test_entry_is_bound_to_the_reviewed_base_head_and_files(self):
        entry = ENTRIES[0]
        self.assertEqual(entry["expected_base_sha"],
                         "2c892e5138a14ddbe694975a938a8785f191a9eb")
        self.assertEqual(entry["expected_head_sha"],
                         "fff06af0458569076597967e090e3f45bb038dbf")
        self.assertEqual(len(entry["paths"]), 8)
        self.assertEqual(set(entry["paths"]), set(entry["file_sha256"]))
        for path, digest in entry["file_sha256"].items():
            self.assertNotIn("*", path)
            self.assertRegex(digest, r"^[0-9a-f]{64}$")
