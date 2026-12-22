import unittest
from datetime import datetime, timedelta, timezone

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from assurance_cockpit import check_state, to_html


NOW = datetime(2026, 12, 22, tzinfo=timezone.utc)


class EvidenceTests(unittest.TestCase):
    def candidate(self, conclusion="success", sha="a" * 40, observed=None):
        return {"head_sha": "a" * 40, "observed_at": (observed or NOW).isoformat(),
                "expected_checks": ["PR-QA"],
                "required_checks": [{"name": "PR-QA", "sha": sha, "conclusion": conclusion}]}

    def test_exact_current_success_is_qa_only(self):
        self.assertEqual(check_state(self.candidate(), NOW), "QA_REPORTED")

    def test_failure_blocks(self):
        self.assertEqual(check_state(self.candidate("failure"), NOW), "BLOCKED")

    def test_wrong_sha_and_stale_evidence_are_unknown(self):
        self.assertEqual(check_state(self.candidate(sha="b" * 40), NOW), "UNKNOWN")
        self.assertEqual(check_state(self.candidate(observed=NOW-timedelta(hours=7)), NOW), "UNKNOWN")
        self.assertEqual(check_state(self.candidate(observed=NOW+timedelta(minutes=1)), NOW), "UNKNOWN")

    def test_missing_or_skipped_check_is_unknown(self):
        self.assertEqual(check_state({}, NOW), "UNKNOWN")
        self.assertEqual(check_state(self.candidate("skipped"), NOW), "UNKNOWN")
        candidate = self.candidate()
        candidate["expected_checks"].append("Architecture Governance")
        self.assertEqual(check_state(candidate, NOW), "UNKNOWN")

    def test_malformed_snapshot_is_unknown(self):
        candidate = self.candidate()
        candidate["required_checks"] = [{"sha": "a" * 40, "conclusion": "success"}]
        self.assertEqual(check_state(candidate, NOW), "UNKNOWN")

    def test_untrusted_repository_text_is_escaped(self):
        report = {"observed_at": NOW.isoformat(), "repositories": [{"repository": "<script>alert(1)</script>",
                  "open_pr_count": 1, "central_pr_qa": "UNKNOWN", "qa_state": "UNKNOWN", "deployed_sha": "UNKNOWN"}]}
        page = to_html(report)
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;", page)

    def test_untrusted_repository_url_is_not_linked(self):
        report = {"observed_at": NOW.isoformat(), "repositories": [{"repository": "example",
                  "url": "javascript:alert(1)", "open_pr_count": 0, "central_pr_qa": "UNKNOWN",
                  "qa_state": "UNKNOWN", "deployed_sha": "UNKNOWN"}]}
        self.assertNotIn("href=", to_html(report))


if __name__ == "__main__":
    unittest.main()
