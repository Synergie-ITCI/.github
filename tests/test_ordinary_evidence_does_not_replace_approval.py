"""Ordinary QA evidence removes only the central baseline record; approvals stay mandatory.

The record check (verify_issued_windows) runs inside ContextBoundReceipt's context check,
*before and in addition to* the human approval receipt. Passing it grants nothing.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from application_runner import ContextBoundReceipt  # noqa: E402


class Receipt:
    def __init__(self, verdict=True):
        self.verdict, self.calls = verdict, []

    def verify(self):
        self.calls.append("verify")
        if not self.verdict:
            raise ValueError("no valid Gate D approval")
        return "ok"

    def consume(self):
        self.calls.append("consume")
        if not self.verdict:
            raise ValueError("no valid Gate D approval")


class ApprovalStaysMandatory(unittest.TestCase):
    def test_record_check_passing_without_an_approval_still_blocks_execution(self):
        receipt = Receipt(verdict=False)
        bound = ContextBoundReceipt(receipt, lambda: None)  # ordinary evidence fully valid
        with self.assertRaisesRegex(ValueError, "Gate D"):
            bound.verify()
        with self.assertRaises(ValueError):
            bound.consume()

    def test_invalid_evidence_blocks_even_with_a_valid_approval(self):
        receipt = Receipt()

        def evidence():
            raise ValueError("ordinary-release proof failed")

        bound = ContextBoundReceipt(receipt, evidence)
        with self.assertRaises(ValueError):
            bound.verify()
        self.assertEqual(receipt.calls, [])

    def test_evidence_is_rechecked_before_every_consumption(self):
        seen = []
        bound = ContextBoundReceipt(Receipt(), lambda: seen.append(1))
        bound.verify()
        bound.consume()
        self.assertEqual(len(seen), 2)

    def test_runner_always_builds_the_receipt_from_the_exact_manifest(self):
        source = (ROOT / "scripts/fieldzilla-production/application_runner.py").read_text()
        validate = source[source.index("def validate("):source.index("def execute_infrastructure")]
        self.assertIn("ApprovalReceipt(", validate)
        self.assertNotIn("__ordinary_release__", validate)
        self.assertNotIn("__generic_migration__", validate)

    def test_gate_c_context_is_checked_before_the_record_free_routes_and_is_untouched(self):
        source = (ROOT / "scripts/fieldzilla-production/application_runner.py").read_text()
        authority = source[source.index("def current_authority"):source.index("bound = ContextBoundReceipt")]
        self.assertLess(authority.index("context("), authority.index("verify_qa_policy_evidence("))
        self.assertLess(authority.index("verify_qa_policy_evidence("), authority.index("verify_issued_windows("))
        gate_c = (ROOT / "scripts/fieldzilla-production/rehearsal_context.py").read_text()
        # Gate C: the promotion PR must be merged into main with exact-head required checks
        for needle in ("merged", "base", "main"):
            self.assertIn(needle, gate_c)


if __name__ == "__main__":
    unittest.main()
