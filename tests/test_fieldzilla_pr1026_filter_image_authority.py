"""Exact source, QA, file scope and owner exception for filter image builds."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from candidate_images import RELEASES  # noqa: E402
from issued_windows import (  # noqa: E402
    PR1026_FILTER_BASE,
    PR1026_FILTER_FILES,
    PR1026_FILTER_HEAD,
    PR1026_FILTER_MERGE,
    PR1026_QA_ARCHIVE,
    PR1026_QA_ARTIFACT,
    PR1026_QA_RELEASE,
    PR1026_QA_RUN,
    PR1026_QA_SHA,
    PR1026_QA_WORKFLOW_SHA,
    verify_pr1026_filter_image_scope,
)


class FilterImageAuthorityTests(unittest.TestCase):
    def setUp(self):
        self.manifest = {
            "scope": "production-images",
            "operation": "prepare",
            "promotion_pr": 1026,
            "application": {"source_sha": PR1026_FILTER_HEAD},
            "base_sha": PR1026_FILTER_BASE,
            "review_authorizations": {"baseline": None, "sql": None},
            "existing_images": {"api": None, "admin-web": None},
            "recipes": {"api": {}, "admin-web": {}},
            "qa_evidence": {
                "policy_release": PR1026_QA_RELEASE,
                "policy_sha": PR1026_QA_SHA,
                "run_id": PR1026_QA_RUN,
                "artifact_id": PR1026_QA_ARTIFACT,
                "archive_sha256": PR1026_QA_ARCHIVE,
            },
        }
        self.pr = {
            "head": {"sha": PR1026_FILTER_HEAD},
            "base": {"sha": PR1026_FILTER_BASE},
            "merge_commit_sha": PR1026_FILTER_MERGE,
            "merged_at": "2026-12-03T18:05:48Z",
        }
        self.files = [{"filename": path} for path in sorted(PR1026_FILTER_FILES)]
        self.comment = {
            "user": {"login": "SaurabhVermaIN"},
            "issue_url": (
                "https://api.github.com/repos/Synergie-ITCI/"
                "programme-management-platform/issues/1026"
            ),
            "created_at": "2026-12-03T17:56:00Z",
            "updated_at": "2026-12-03T17:56:00Z",
            "body": (
                "ACCEPT FIELDZILLA FILTER 1026 STAGING DATA GAP AT "
                f"{PR1026_FILTER_HEAD} FOR PRODUCTION READ-ONLY ACCEPTANCE"
            ),
        }

    def api(self, path):
        if path.endswith("/pulls/1026"):
            return self.pr
        if path.endswith(f"/actions/runs/{PR1026_QA_RUN}"):
            return {"referenced_workflows": [{
                "path": "Synergie-ITCI/.github/.github/workflows/pr-qa.yml@main",
                "ref": "refs/heads/main",
                "sha": PR1026_QA_WORKFLOW_SHA,
            }]}
        if path.endswith("/pulls/1026/files?per_page=100"):
            return self.files
        if path.endswith("/issues/comments/7387337613"):
            return self.comment
        raise AssertionError(path)

    def test_exact_two_image_authority(self):
        self.assertEqual(
            RELEASES[1026],
            (PR1026_FILTER_HEAD, PR1026_FILTER_BASE, PR1026_FILTER_MERGE,
             PR1026_QA_RELEASE, PR1026_QA_SHA),
        )
        with patch("issued_windows.verify_no_changed_sql") as sql:
            verify_pr1026_filter_image_scope(self.manifest, api=self.api)
        sql.assert_called_once()

    def test_rejects_changed_source_scope_and_owner_record(self):
        with patch("issued_windows.verify_no_changed_sql"):
            for mutation in (
                {"application": {"source_sha": "f" * 40}},
                {"base_sha": "f" * 40},
                {"qa_evidence": {**self.manifest["qa_evidence"], "run_id": 1}},
                {"existing_images": {"api": None}},
            ):
                with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                    verify_pr1026_filter_image_scope(
                        {**self.manifest, **mutation}, api=self.api
                    )
            self.files.append({"filename": "apps/mobile/src/changed.ts"})
            with self.assertRaisesRegex(ValueError, "file scope"):
                verify_pr1026_filter_image_scope(self.manifest, api=self.api)
            self.files.pop()
            self.comment["updated_at"] = "2026-12-03T17:57:00Z"
            with self.assertRaisesRegex(ValueError, "owner staging exception"):
                verify_pr1026_filter_image_scope(self.manifest, api=self.api)


if __name__ == "__main__":
    unittest.main()
