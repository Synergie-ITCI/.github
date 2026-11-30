"""The PR #913 release review binds exact source and migration bytes."""

import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pr-qa"))
from baseline_authorization import schema_errors  # noqa: E402

HEAD = "ae214e949b5247429ba44457048175de7b0d04fa"
BASE = "7ddb93c056e9a72d44f97780777f20ae1793a333"
MIGRATION_SHA256 = "383217777ed62d223dd267862c0b939d78f98d963a6c4726e333cac187541ab3"


class FieldzillaPr913ReleaseAuthorizationTests(unittest.TestCase):
    def test_review_is_exact_and_expires_without_relaxation(self) -> None:
        policy = json.loads((ROOT / "policy/pr-qa-policy.json").read_text())
        matches = [
            row for row in policy["one_time_baseline_alignments"]
            if row.get("repository") == "Synergie-ITCI/programme-management-platform"
            and row.get("pr_number") == 913
        ]
        self.assertEqual(len(matches), 1)
        row = matches[0]
        self.assertEqual((row["expected_head_sha"], row["expected_base_sha"]), (HEAD, BASE))
        self.assertEqual((row["allowed_changed_files"], row["allowed_effective_additions"]), (27, 720))
        self.assertEqual(row["relaxations"], [])
        self.assertEqual(
            schema_errors(row, json.loads((ROOT / "schemas/one-time-baseline.schema.json").read_text())),
            [],
        )
        self.assertEqual(
            datetime.fromisoformat(row["expires_after"]) - datetime.fromisoformat(row["issued_at"]),
            timedelta(hours=12),
        )

    def test_sql_review_is_exact_and_does_not_grant_execution(self) -> None:
        rows = json.loads((ROOT / "policy/audited-migration-authorizations.json").read_text())
        matches = [row for row in rows if row.get("pr_number") == 913]
        self.assertEqual(len(matches), 1)
        row = matches[0]
        self.assertEqual((row["expected_head_sha"], row["expected_base_sha"]), (HEAD, BASE))
        self.assertEqual(row["migration_sha256"], MIGRATION_SHA256)
        self.assertEqual(row["delete_fingerprints"], [])
        self.assertEqual(row["approved_reviewer"], {"login": "SaurabhVermaIN", "id": 52234089})
        self.assertIn("does not authorize production execution", row["purpose"])
        self.assertEqual(
            schema_errors(rows, json.loads((ROOT / "schemas/audited-migration-authorizations.schema.json").read_text())),
            [],
        )


if __name__ == "__main__":
    unittest.main()
