"""The private PR #988 builder accepts only the reviewed chart fix."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from candidate_images import RELEASES  # noqa: E402
from issued_windows import PR988_BASE, PR988_REVISIONS, PR988_SOURCE, is_sql_free_update, legacy_sql_free_update  # noqa: E402


class FieldzillaPr988BuilderBindingTests(unittest.TestCase):
    def test_exact_source_merge_and_policy_release(self):
        self.assertEqual(RELEASES[988], (
            PR988_SOURCE,
            PR988_BASE,
            "0c9fca69552487169863e0044e762302cbdd6a45",
            "pr-qa-v1-rc493",
            "f7387fe9020328268323261f04b6a51eda33cec6",
        ))

    def test_sql_free_rollout_requires_reviewed_source_and_existing_heads(self):
        manifest = {
            "scope": "production", "operation": "rollout", "promotion_pr": 988,
            "base_sha": PR988_BASE, "application": {"source_sha": PR988_SOURCE},
            "review_authorizations": {
                "baseline": "91a11784-1680-4fe1-96f9-36a31fa793a7", "sql": None,
            },
            "database": {
                "name": "fieldzilla_production", "role": "pmp_fieldzilla_prod_migrator",
                "before": PR988_REVISIONS, "after": PR988_REVISIONS,
            },
        }
        self.assertTrue(is_sql_free_update(manifest))
        self.assertFalse(legacy_sql_free_update({**manifest, "application": {"source_sha": "0" * 40}}))
        self.assertFalse(legacy_sql_free_update({**manifest, "database": {**manifest["database"], "after": ["20260909_0041"]}}))


if __name__ == "__main__":
    unittest.main()
