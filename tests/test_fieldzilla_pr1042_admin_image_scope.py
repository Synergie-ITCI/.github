"""The font candidate bypasses expired migration rows only for its exact PR."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from issued_windows import (  # noqa: E402
    PR1042_FONT_BASE,
    PR1042_FONT_FILES,
    PR1042_FONT_HEAD,
    PR1042_FONT_MERGE,
    PR1042_QA_ARCHIVE,
    PR1042_QA_ARTIFACT,
    PR1042_QA_RUN,
    PR1042_QA_WORKFLOW_SHA,
    verify_pr1042_admin_font_image_scope,
)


class OwnerV3FontImageScopeTests(unittest.TestCase):
    def setUp(self):
        self.manifest = {
            "scope": "production-images",
            "operation": "prepare",
            "promotion_pr": 1042,
            "application": {"source_sha": PR1042_FONT_HEAD},
            "base_sha": PR1042_FONT_BASE,
            "review_authorizations": {"baseline": None, "sql": None},
            "existing_images": {"admin-web": None},
            "recipes": {"admin-web": {"path": "apps/admin-web/Dockerfile", "sha256": "a" * 64}},
            "qa_evidence": {
                "policy_release": "pr-qa-v1-rc497",
                "policy_sha": "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
                "run_id": PR1042_QA_RUN,
                "artifact_id": PR1042_QA_ARTIFACT,
                "archive_sha256": PR1042_QA_ARCHIVE,
            },
        }

    def api(self, path):
        if path.endswith("/pulls/1042"):
            return {
                "head": {"sha": PR1042_FONT_HEAD},
                "base": {"sha": PR1042_FONT_BASE},
                "merge_commit_sha": PR1042_FONT_MERGE,
                "merged_at": "2026-12-04T05:02:52Z",
            }
        if path.endswith(f"/actions/runs/{PR1042_QA_RUN}"):
            return {"referenced_workflows": [{
                "path": "Synergie-ITCI/.github/.github/workflows/pr-qa.yml@main",
                "ref": "refs/heads/main",
                "sha": PR1042_QA_WORKFLOW_SHA,
            }]}
        if path.endswith("/pulls/1042/files?per_page=100"):
            return [{"filename": name} for name in sorted(PR1042_FONT_FILES)]
        raise AssertionError(path)

    def test_exact_admin_only_source_is_accepted(self):
        with patch("issued_windows.verify_no_changed_sql") as no_sql:
            verify_pr1042_admin_font_image_scope(self.manifest, api=self.api)
        no_sql.assert_called_once()

    def test_api_image_or_changed_source_is_rejected(self):
        for change in (
            {"existing_images": {"admin-web": None, "api": None}},
            {"application": {"source_sha": "0" * 40}},
            {"review_authorizations": {"baseline": "0" * 36, "sql": None}},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify_pr1042_admin_font_image_scope({**self.manifest, **change}, api=self.api)


if __name__ == "__main__":
    unittest.main()
