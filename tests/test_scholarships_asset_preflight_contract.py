import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pr-qa"))

from scholarships_asset_preflight_contract import (
    EXPECTED_BASE,
    EXPECTED_BRANCH,
    EXPECTED_FILES,
    EXPECTED_HEAD,
    EXPECTED_PR,
    EXPECTED_REPOSITORY,
    verify,
)


class AssetPreflightContractTests(unittest.TestCase):
    def arguments(self):
        return dict(
            repository=EXPECTED_REPOSITORY,
            pr_number=EXPECTED_PR,
            base_ref=EXPECTED_BASE,
            head_ref=EXPECTED_BRANCH,
            head_sha=EXPECTED_HEAD,
            changed_files=list(EXPECTED_FILES),
            file_digests=dict(EXPECTED_FILES),
        )

    def test_only_exact_certified_preflight_passes(self):
        self.assertEqual(verify(**self.arguments()), [])

    def test_changed_workflow_or_policy_fails(self):
        for path in EXPECTED_FILES:
            with self.subTest(path=path):
                arguments = self.arguments()
                arguments["file_digests"][path] = "0" * 64
                self.assertTrue(verify(**arguments))

    def test_extra_file_or_different_pr_fails(self):
        arguments = self.arguments()
        arguments["changed_files"].append("deploy/unrelated.json")
        self.assertTrue(verify(**arguments))
        arguments = self.arguments()
        arguments["pr_number"] = 144
        self.assertTrue(verify(**arguments))

    def test_different_source_or_branch_fails(self):
        arguments = self.arguments()
        arguments["head_sha"] = "0" * 40
        self.assertTrue(verify(**arguments))
        arguments = self.arguments()
        arguments["head_ref"] = "other-branch"
        self.assertTrue(verify(**arguments))
