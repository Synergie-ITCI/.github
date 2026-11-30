"""Bind the NIDAAN migration-analysis infrastructure authorisation to one exact PR head."""

import hashlib
import json
from pathlib import Path
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[1]
POLICY = json.loads((ROOT / "policy/pr-qa-policy.json").read_text())
REPOSITORY = "Synergie-ITCI/programme-management-platform"
ENTRIES = [
    row
    for row in POLICY["governance"]["critical_infrastructure_paths"]
    if row.get("repository") == REPOSITORY and row.get("pr_number") == 912
]


class NidaanMigrationAnalysisAuthorizationTests(TestCase):
    def test_single_exact_entry(self):
        self.assertEqual(len(ENTRIES), 1)
        entry = ENTRIES[0]
        self.assertEqual(entry["expected_base_sha"], "7a3d88fc734398de6aa0f75c564e2e847057cdf7")
        self.assertEqual(entry["expected_head_sha"], "06651d3c4344ce8fc416dea0f04bf8b59ebccb76")

    def test_scope_is_only_the_migration_analysis_root_with_file_hashes(self):
        entry = ENTRIES[0]
        self.assertEqual(set(entry["paths"]), set(entry["file_sha256"]))
        self.assertEqual(len(entry["paths"]), 14)
        for path, digest in entry["file_sha256"].items():
            self.assertTrue(path.startswith("deploy/production/migration-analysis/"), path)
            self.assertEqual(len(digest), 64)
            self.assertNotIn("*", path)

    def test_no_workflow_or_blanket_paths_and_controls_are_retained(self):
        entry = ENTRIES[0]
        self.assertFalse(any(p.startswith(".github/") for p in entry["paths"]))
        self.assertEqual(entry["required_reviewers"], ["SaurabhVermaIN"])
        for control in ("plan-apply-separation", "no-apply-from-pull-request",
                        "environment-approval-before-apply", "exact-head-and-file-sha256"):
            self.assertIn(control, entry["required_controls"])

    def test_standing_hosting_authorization_is_not_widened(self):
        standing = next(
            row for row in POLICY["governance"]["critical_infrastructure_paths"]
            if row.get("repository") == REPOSITORY and "pr_number" not in row
        )
        self.assertNotIn("deploy/production/migration-analysis/**", standing["paths"])
        self.assertEqual(len(standing["paths"]), 6)

    def test_hash_format_only(self):
        for digest in ENTRIES[0]["file_sha256"].values():
            int(digest, 16)
            self.assertEqual(digest, digest.lower())
        self.assertTrue(hashlib.sha256(b"").hexdigest())
