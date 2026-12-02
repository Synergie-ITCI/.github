"""PR #983 candidate window binds only the reviewed preview and trend source."""

import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pr-qa"))
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from baseline_authorization import schema_errors  # noqa: E402
from issued_windows import PR983_BASE, PR983_SOURCE, PR983_REVISIONS, is_sql_free_update  # noqa: E402


class FieldzillaPr983CandidateWindowTests(unittest.TestCase):
    def test_exact_short_lived_zero_relaxation_record_and_sql_free_heads(self):
        policy = json.loads((ROOT / "policy/pr-qa-policy.json").read_text())
        rows = [row for row in policy["one_time_baseline_alignments"]
                if row.get("repository_id") == 1315697868 and row.get("pr_number") == 983]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["expected_head_sha"], row["expected_base_sha"]),
                         (PR983_SOURCE, PR983_BASE))
        self.assertEqual((row["allowed_changed_files"], row["allowed_effective_additions"]), (5, 156))
        self.assertEqual(row["relaxations"], [])
        self.assertEqual(datetime.fromisoformat(row["expires_after"]) - datetime.fromisoformat(row["issued_at"]),
                         timedelta(hours=12))
        schema = json.loads((ROOT / "schemas/one-time-baseline.schema.json").read_text())
        self.assertEqual(schema_errors(row, schema), [])
        manifest = {
            "scope": "production", "operation": "rollout", "promotion_pr": 983,
            "base_sha": PR983_BASE, "application": {"source_sha": PR983_SOURCE},
            "review_authorizations": {"baseline": row["authorization_id"], "sql": None},
            "database": {"name": "fieldzilla_production", "role": "pmp_fieldzilla_prod_migrator",
                         "before": PR983_REVISIONS, "after": PR983_REVISIONS},
        }
        self.assertTrue(is_sql_free_update(manifest))
        self.assertFalse(is_sql_free_update({**manifest, "application": {"source_sha": "0" * 40}}))


if __name__ == "__main__":
    unittest.main()
