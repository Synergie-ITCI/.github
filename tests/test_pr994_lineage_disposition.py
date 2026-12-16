"""Fail-closed checks for the single historical PR #994 architecture disposition."""

import unittest
from importlib.machinery import SourceFileLoader
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "release-preflight"
preflight = SourceFileLoader("release_preflight_pr994", str(SCRIPT)).load_module()


class PR994LineageDispositionTests(unittest.TestCase):
    def arguments(self):
        return dict(
            pr={"number": 994},
            commit="576006689a8185fbd1a7050a2eaa60ed5f4fffb9",
            head="5f5340cce584745b73926e2b0d794c2833549b97",
            architecture={"id": 152883110250, "status": "completed", "conclusion": "failure"},
            commits=[
                "576006689a8185fbd1a7050a2eaa60ed5f4fffb9",
                "4b2d4301c4d72459204cab153a6451690512fd41",
            ],
            changed_paths=["policy/framework-releases.json"],
            old_test_blob="54d58ce35891db2d0f46ece789272c1c8c6834b8",
            corrected_test_blob="1b305380e4334c3efadcdbd99a1fa8e739bb9ac7",
        )

    def test_exact_reviewed_disposition(self):
        self.assertTrue(preflight.reviewed_pr994_architecture_failure(**self.arguments()))

    def test_other_pr_or_check_fails(self):
        for field, value in (("pr", {"number": 993}), ("commit", "0" * 40),
                             ("head", "0" * 40), ("architecture", {"id": 152883110250,
                                                                "status": "completed", "conclusion": "success"})):
            with self.subTest(field=field):
                arguments = self.arguments()
                arguments[field] = value
                self.assertFalse(preflight.reviewed_pr994_architecture_failure(**arguments))

    def test_missing_correction_or_changed_files_fails(self):
        arguments = self.arguments()
        arguments["commits"] = arguments["commits"][:1]
        self.assertFalse(preflight.reviewed_pr994_architecture_failure(**arguments))
        arguments = self.arguments()
        arguments["changed_paths"].append("scripts/release-preflight")
        self.assertFalse(preflight.reviewed_pr994_architecture_failure(**arguments))

    def test_uncertified_test_blobs_fail(self):
        for field in ("old_test_blob", "corrected_test_blob"):
            with self.subTest(field=field):
                arguments = self.arguments()
                arguments[field] = "0" * 40
                self.assertFalse(preflight.reviewed_pr994_architecture_failure(**arguments))
