"""PR #935 clinical release is exact-SHA, additive and separately gated."""

import base64
import hashlib
import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pr-qa"))
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from baseline_authorization import schema_errors  # noqa: E402
from candidate_images import RELEASES  # noqa: E402
from issued_windows import (  # noqa: E402
    PR935_BASE,
    PR935_MERGE,
    PR935_MIGRATION,
    PR935_SOURCE,
    verify_pr935_clinical_correction_migration,
)

BASELINE_ID = "e01923dc-1d6f-46e6-ac57-63a672126e7e"
SQL_ID = "1070ff20-4306-4f81-ae06-bd669b815aa6"


class FieldzillaPr935ClinicalReleaseTests(unittest.TestCase):
    def test_exact_short_lived_zero_relaxation_records(self):
        policy = json.loads((ROOT / "policy/pr-qa-policy.json").read_text())
        rows = [r for r in policy["one_time_baseline_alignments"] if r.get("pr_number") == 935]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["expected_head_sha"], row["expected_base_sha"]), (PR935_SOURCE, PR935_BASE))
        self.assertEqual(row["authorization_id"], BASELINE_ID)
        self.assertEqual(row["relaxations"], [])
        self.assertIn(PR935_MERGE, row["purpose"])
        self.assertEqual(datetime.fromisoformat(row["expires_after"]) - datetime.fromisoformat(row["issued_at"]), timedelta(hours=12))
        schema = json.loads((ROOT / "schemas/one-time-baseline.schema.json").read_text())
        self.assertEqual(schema_errors(row, schema), [])
        sql = json.loads((ROOT / "policy/audited-migration-authorizations.json").read_text())
        reviews = [r for r in sql if r.get("pr_number") == 935]
        self.assertEqual(len(reviews), 1)
        review = reviews[0]
        self.assertEqual(review["authorization_id"], SQL_ID)
        self.assertEqual(review["migration_path"], PR935_MIGRATION)
        self.assertEqual(review["delete_fingerprints"], [])
        self.assertEqual((review["expected_head_sha"], review["expected_base_sha"]), (PR935_SOURCE, PR935_BASE))
        self.assertEqual(datetime.fromisoformat(review["expires_at"]) - datetime.fromisoformat(review["issued_at"]), timedelta(hours=12))
        self.assertEqual(RELEASES[935][:3], (PR935_SOURCE, PR935_BASE, PR935_MERGE))

    def test_exact_migration_transition_and_bytes(self):
        content = b"additive migration fixture"
        manifest = {
            "scope": "production", "promotion_pr": 935,
            "application": {"source_sha": PR935_SOURCE}, "base_sha": PR935_BASE,
            "review_authorizations": {"sql": SQL_ID},
            "database": {"name": "fieldzilla_production", "role": "pmp_fieldzilla_prod_migrator",
                         "before": ["20260909_0041", "20261130_0083"],
                         "after": ["20260909_0041", "20261201_0084"]},
        }
        def api(path):
            if path.endswith(f"/contents/{PR935_MIGRATION}?ref={PR935_SOURCE}"):
                return {"type": "file", "encoding": "base64", "content": base64.b64encode(content).decode()}
            if path.endswith("/pulls/935/files?per_page=100&page=1"):
                return [{"filename": PR935_MIGRATION}]
            raise AssertionError(path)
        with patch("issued_windows.PR935_MIGRATION_SHA256", hashlib.sha256(content).hexdigest()):
            verify_pr935_clinical_correction_migration(manifest, api=api)
            for change in ({"application": {"source_sha": "0" * 40}},
                           {"base_sha": "0" * 40},
                           {"review_authorizations": {"sql": None}},
                           {"database": {**manifest["database"], "after": ["20260909_0041", "20261130_0083"]}}):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    verify_pr935_clinical_correction_migration({**manifest, **change}, api=api)
        with self.assertRaisesRegex(ValueError, "bytes differ"):
            verify_pr935_clinical_correction_migration(manifest, api=api)


if __name__ == "__main__":
    unittest.main()
