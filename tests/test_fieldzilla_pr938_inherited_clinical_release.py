"""PR #938 inherits the reviewed migration without broadening release scope."""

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
    PR935_MERGE,
    PR935_MIGRATION,
    PR938_BASE,
    PR938_FILES,
    PR938_MERGE,
    PR938_SOURCE,
    verify_pr938_inherited_clinical_migration,
)

BASELINE_ID = "4b3211f2-71e1-4532-808f-d91e24ce0dd5"
SQL_ID = "b3d37fc5-2a87-4b4a-a4c2-d4876c864e7b"


class Pr938InheritedClinicalReleaseTests(unittest.TestCase):
    def test_exact_short_lived_zero_relaxation_records(self):
        policy = json.loads((ROOT / "policy/pr-qa-policy.json").read_text())
        rows = [r for r in policy["one_time_baseline_alignments"] if r.get("pr_number") == 938]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["expected_head_sha"], row["expected_base_sha"]),
                         (PR938_SOURCE, PR938_BASE))
        self.assertEqual(row["authorization_id"], BASELINE_ID)
        self.assertEqual(row["relaxations"], [])
        self.assertIn(PR938_MERGE, row["purpose"])
        self.assertEqual(datetime.fromisoformat(row["expires_after"]) -
                         datetime.fromisoformat(row["issued_at"]), timedelta(hours=12))
        schema = json.loads((ROOT / "schemas/one-time-baseline.schema.json").read_text())
        self.assertEqual(schema_errors(row, schema), [])
        sql = json.loads((ROOT / "policy/audited-migration-authorizations.json").read_text())
        reviews = [r for r in sql if r.get("pr_number") == 938]
        self.assertEqual(len(reviews), 1)
        review = reviews[0]
        self.assertEqual(review["authorization_id"], SQL_ID)
        self.assertEqual(review["migration_path"], PR935_MIGRATION)
        self.assertEqual(review["delete_fingerprints"], [])
        self.assertEqual((review["expected_head_sha"], review["expected_base_sha"]),
                         (PR938_SOURCE, PR938_BASE))
        self.assertEqual(RELEASES[938][:3], (PR938_SOURCE, PR938_BASE, PR938_MERGE))
        self.assertEqual(RELEASES[938][3:], (
            "pr-qa-v1-rc473", "7a75dac6174d74068559630fd9f6c8f8c5adcf4b"
        ))

    def test_exact_inherited_migration_ancestry_bytes_and_changed_files(self):
        content = b"reviewed unchanged migration fixture"
        manifest = {
            "scope": "production", "promotion_pr": 938,
            "application": {"source_sha": PR938_SOURCE}, "base_sha": PR938_BASE,
            "review_authorizations": {"sql": SQL_ID},
            "database": {"name": "fieldzilla_production", "role": "pmp_fieldzilla_prod_migrator",
                         "before": ["20260909_0041", "20261130_0083"],
                         "after": ["20260909_0041", "20261201_0084"]},
        }

        def api(path):
            if path.endswith(f"/compare/{PR935_MERGE}...{PR938_BASE}"):
                return {"status": "ahead", "behind_by": 0,
                        "merge_base_commit": {"sha": PR935_MERGE}}
            if path.endswith(f"/contents/{PR935_MIGRATION}?ref={PR938_SOURCE}"):
                return {"type": "file", "encoding": "base64",
                        "content": base64.b64encode(content).decode()}
            if path.endswith("/pulls/938/files?per_page=100&page=1"):
                return [{"filename": name} for name in sorted(PR938_FILES)]
            raise AssertionError(path)

        with patch("issued_windows.PR935_MIGRATION_SHA256", hashlib.sha256(content).hexdigest()):
            verify_pr938_inherited_clinical_migration(manifest, api=api)
            for change in ({"base_sha": "0" * 40},
                           {"review_authorizations": {"sql": None}},
                           {"database": {**manifest["database"], "after": ["20261130_0083"]}}):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    verify_pr938_inherited_clinical_migration({**manifest, **change}, api=api)
        with self.assertRaisesRegex(ValueError, "bytes differ"):
            verify_pr938_inherited_clinical_migration(manifest, api=api)


if __name__ == "__main__":
    unittest.main()
