"""PR #915 rollout binds corrected migration bytes and the deployed 0082 lineage."""

import base64
import hashlib
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))
from issued_windows import (  # noqa: E402
    PR915_BASE,
    PR915_MIGRATION,
    PR915_SOURCE,
    verify_pr915_dashboard_export_migration,
)


class FieldzillaPr915ProductionBindingTests(unittest.TestCase):
    def setUp(self):
        self.content = b"def upgrade():\n    pass\n"
        self.manifest = {
            "scope": "production",
            "promotion_pr": 915,
            "application": {"source_sha": PR915_SOURCE},
            "base_sha": PR915_BASE,
            "review_authorizations": {"sql": "840ede90-5881-46b2-82ae-d3bf585b3abf"},
            "database": {
                "name": "fieldzilla_production",
                "role": "pmp_fieldzilla_prod_migrator",
                "before": ["20260909_0041", "20261128_0082"],
                "after": ["20260909_0041", "20261130_0083"],
            },
        }

    def api(self, path):
        if path.endswith(f"/contents/{PR915_MIGRATION}?ref={PR915_SOURCE}"):
            return {"type": "file", "encoding": "base64", "content": base64.b64encode(self.content).decode()}
        if path.endswith("/pulls/915/files?per_page=100&page=1"):
            return [{"filename": PR915_MIGRATION}]
        raise AssertionError(path)

    def test_exact_migration_transition_and_byte_hash(self):
        with patch("issued_windows.PR915_MIGRATION_SHA256", hashlib.sha256(self.content).hexdigest()):
            verify_pr915_dashboard_export_migration(self.manifest, api=self.api)
            for change in (
                {"application": {"source_sha": "0" * 40}},
                {"base_sha": "0" * 40},
                {"database": {**self.manifest["database"], "after": ["20260909_0041", "20261128_0082"]}},
                {"review_authorizations": {"sql": None}},
            ):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    verify_pr915_dashboard_export_migration({**self.manifest, **change}, api=self.api)
        with self.assertRaisesRegex(ValueError, "bytes differ"):
            verify_pr915_dashboard_export_migration(self.manifest, api=self.api)

    def test_changed_pr_file_is_rejected(self):
        def changed(path):
            if "/pulls/915/files?" in path:
                return [{"filename": "apps/api/alembic/versions/unreviewed.py"}]
            return self.api(path)

        with patch("issued_windows.PR915_MIGRATION_SHA256", hashlib.sha256(self.content).hexdigest()):
            with self.assertRaisesRegex(ValueError, "changed files differ"):
                verify_pr915_dashboard_export_migration(self.manifest, api=changed)


if __name__ == "__main__":
    unittest.main()
