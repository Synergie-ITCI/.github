"""The private PR #974 builder accepts only the reviewed mobile backend integration."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from candidate_images import RELEASES  # noqa: E402
from issued_windows import PR974_BASE, PR974_REVISIONS, PR974_SOURCE, is_sql_free_update, legacy_sql_free_update  # noqa: E402


class FieldzillaPr974BuilderBindingTests(unittest.TestCase):
    def test_exact_source_merge_and_policy_release(self):
        self.assertEqual(RELEASES[974], (
            PR974_SOURCE,
            PR974_BASE,
            "118203cc1d9ddf3c9c306c8fc28a82545555aefd",
            "pr-qa-v1-rc497",
            "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
        ))

    def test_sql_free_rollout_requires_reviewed_source_and_existing_heads(self):
        manifest = {
            "scope": "production", "operation": "rollout", "promotion_pr": 974,
            "base_sha": PR974_BASE, "application": {"source_sha": PR974_SOURCE},
            "review_authorizations": {
                "baseline": "8f6131a2-a0a7-4662-ae11-58e0c172ac58", "sql": None,
            },
            "database": {
                "name": "fieldzilla_production", "role": "pmp_fieldzilla_prod_migrator",
                "before": PR974_REVISIONS, "after": PR974_REVISIONS,
            },
        }
        self.assertTrue(is_sql_free_update(manifest))
        self.assertFalse(legacy_sql_free_update({**manifest, "application": {"source_sha": "0" * 40}}))
        self.assertFalse(legacy_sql_free_update({**manifest, "database": {**manifest["database"], "after": ["20260909_0041"]}}))


if __name__ == "__main__":
    unittest.main()
