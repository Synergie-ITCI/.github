"""Bind the Scholarship Intelligence promotion exceptions (PR #12 and #13) to the reviewed content."""

import json
from pathlib import Path
from unittest import TestCase


ROOT = Path(__file__).resolve().parents[1]
POLICY = json.loads((ROOT / "policy/pr-qa-policy.json").read_text())
ENTRIES = {
    row["pr_number"]: row for row in POLICY["governance"]["critical_infrastructure_paths"]
    if row.get("repository") == "Synergie-ITCI/scholarship-ops-intelligence"
}
HEAD = "c6c2374d7b5ad31fa68a9d0a861d7e78aab6e469"


class ScholarshipOpsPromotionExceptionTests(TestCase):
    def test_staging_promotion_is_bound_to_base_and_head(self):
        entry = ENTRIES[12]
        self.assertEqual(entry["expected_base_sha"], "dce0802661e519757117b4748b8bb23806c4a73c")
        self.assertEqual(entry["expected_head_sha"], HEAD)
        self.assertNotIn("protected_staging_ancestor_sha", entry)

    def test_main_promotion_is_bound_to_base_and_staging_ancestor(self):
        entry = ENTRIES[13]
        self.assertEqual(entry["expected_base_sha"], "4236b0be744b6bef9d5f2983d83e4ca02539ae83")
        self.assertEqual(entry["protected_staging_ancestor_sha"], HEAD)
        self.assertNotIn("expected_head_sha", entry)

    def test_promotions_carry_exactly_the_reviewed_files_and_controls(self):
        reviewed = ENTRIES[10]
        for number in (12, 13):
            for field in ("paths", "file_sha256", "required_reviewers", "required_controls", "risk"):
                self.assertEqual(ENTRIES[number][field], reviewed[field])
