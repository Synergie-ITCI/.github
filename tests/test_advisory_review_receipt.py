import unittest

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from advisory_review_receipt import assess


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.candidate = {"repository": "Synergie-ITCI/example", "base_sha": "a" * 40, "head_sha": "b" * 40}
        self.receipt = {**self.candidate, "reviewer_identity": "reviewer-session-2",
                        "implementer_identity": "implementer-session-1", "risk": "HIGH", "policy_ref": "policy@a1b2", "reviewed_paths": ["src/example.py"],
                        "reviewed_at": "2026-12-22T12:00:00Z", "findings": []}

    def test_format_is_advisory_not_approval(self):
        self.assertEqual(assess(self.receipt, self.candidate), "ADVISORY_IDENTITY_UNVERIFIED")

    def test_changed_head_and_wrong_repository_fail(self):
        self.assertEqual(assess(self.receipt, {**self.candidate, "head_sha": "c" * 40}),
                         "REJECTED_STALE_CANDIDATE")
        self.assertEqual(assess(self.receipt, {**self.candidate, "repository": "Synergie-ITCI/other"}),
                         "REJECTED_WRONG_REPOSITORY")

    def test_self_review_and_missing_scope_fail(self):
        self.assertEqual(assess({**self.receipt, "reviewer_identity": "implementer-session-1"}, self.candidate),
                         "REJECTED_SELF_REVIEW")
        self.assertEqual(assess({**self.receipt, "findings": None}, self.candidate),
                         "REJECTED_INVALID_SCOPE")

    def test_missing_or_unsafe_reviewed_scope_fails(self):
        self.assertEqual(assess({**self.receipt, "reviewed_paths": []}, self.candidate),
                         "REJECTED_INVALID_SCOPE")
        self.assertEqual(assess({**self.receipt, "reviewed_paths": ["../secrets"]}, self.candidate),
                         "REJECTED_INVALID_SCOPE")

    def test_malformed_record_and_identity_fail_closed(self):
        self.assertEqual(assess([], self.candidate), "REJECTED_MALFORMED_RECORD")
        self.assertEqual(assess(self.receipt, []), "REJECTED_MALFORMED_RECORD")
        self.assertEqual(assess({**self.receipt, "reviewer_identity": 7}, self.candidate),
                         "REJECTED_SELF_REVIEW")

    def test_tampered_untrusted_identity_cannot_be_certified(self):
        forged = {**self.receipt, "reviewer_identity": "claimed-independent-reviewer"}
        self.assertEqual(assess(forged, self.candidate), "ADVISORY_IDENTITY_UNVERIFIED")


if __name__ == "__main__":
    unittest.main()
