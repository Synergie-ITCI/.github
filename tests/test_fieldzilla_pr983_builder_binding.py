"""The private PR #983 builder accepts only the reviewed source and active QA release."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from candidate_images import RELEASES  # noqa: E402
from issued_windows import PR983_BASE, PR983_REVISIONS, PR983_SOURCE, is_sql_free_update, legacy_sql_free_update  # noqa: E402


class FieldzillaPr983BuilderBindingTests(unittest.TestCase):
    def test_exact_source_merge_and_policy_release(self):
        self.assertEqual(RELEASES[983], (
            PR983_SOURCE,
            PR983_BASE,
            "ac8444afe57952477ec3f19a6e7161e358c8be6d",
            "pr-qa-v1-rc489",
            "ade6d1dc69fa8a424a285e6964fa61fdeffb6a60",
        ))

    def test_sql_free_rollout_requires_reviewed_source_and_existing_heads(self):
        manifest = {
            "scope": "production", "operation": "rollout", "promotion_pr": 983,
            "base_sha": PR983_BASE, "application": {"source_sha": PR983_SOURCE},
            "review_authorizations": {
                "baseline": "b59f20e7-b3cc-4f6a-8a09-64272dc9e867", "sql": None,
            },
            "database": {
                "name": "fieldzilla_production", "role": "pmp_fieldzilla_prod_migrator",
                "before": PR983_REVISIONS, "after": PR983_REVISIONS,
            },
        }
        self.assertTrue(is_sql_free_update(manifest))
        self.assertFalse(legacy_sql_free_update({**manifest, "application": {"source_sha": "0" * 40}}))
        self.assertFalse(legacy_sql_free_update({**manifest, "database": {**manifest["database"], "after": ["20260909_0041"]}}))


if __name__ == "__main__":
    unittest.main()
