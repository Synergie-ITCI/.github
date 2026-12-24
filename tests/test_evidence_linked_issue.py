from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pr-qa"))
from pr_qa import field_has_value


def body(value: str) -> str:
    return f"## Linked issue\n{value}\n"


class LinkedIssueParsingTests(unittest.TestCase):
    def test_bare_hash_reference_is_accepted(self):
        self.assertTrue(field_has_value(body("#24"), "linked issue"))

    def test_hash_reference_after_colon_form_is_accepted(self):
        self.assertTrue(field_has_value("Linked issue: #24\n", "linked issue"))

    def test_closes_url_and_ticket_forms_remain_accepted(self):
        for value in ("Closes #24", "https://github.com/o/r/issues/24", "ABC-12"):
            self.assertTrue(field_has_value(body(value), "linked issue"), value)

    def test_text_without_a_reference_is_rejected(self):
        for value in ("see ticket", "TBD", "none", "n/a", "", "#"):
            self.assertFalse(field_has_value(body(value), "linked issue"), value)

    def test_hash_decoration_before_text_is_still_stripped(self):
        self.assertFalse(field_has_value("Linked issue:\n### \nsee ticket\n", "linked issue"))

    def test_other_fields_unaffected(self):
        self.assertTrue(field_has_value("## Testing performed\nphpunit 46 pass\n", "testing performed"))
        self.assertFalse(field_has_value("## Testing performed\nTBD\n", "testing performed"))


if __name__ == "__main__":
    unittest.main()
