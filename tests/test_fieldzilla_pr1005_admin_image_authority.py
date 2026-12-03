"""Fail-closed scope checks for the reviewed PR 1005 Admin image release."""

import copy
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))
from issued_windows import (PR1005_ADMIN_BASE, PR1005_ADMIN_FILES, PR1005_ADMIN_HEAD,
                            PR1005_ADMIN_MERGE, PR1005_QA_ARCHIVE, PR1005_QA_ARTIFACT,
                            PR1005_QA_RELEASE, PR1005_QA_RUN, PR1005_QA_SHA,
                            verify_pr1005_admin_image_scope)


class AdminImageAuthorityTests(unittest.TestCase):
    def setUp(self):
        self.manifest = {
            "scope": "production-images", "operation": "prepare", "promotion_pr": 1005,
            "application": {"source_sha": PR1005_ADMIN_HEAD}, "base_sha": PR1005_ADMIN_BASE,
            "review_authorizations": {"baseline": None, "sql": None},
            "recipes": {"admin-web": {"path": "apps/admin-web/Dockerfile", "sha256": "a" * 64}},
            "existing_images": {"admin-web": None},
            "qa_evidence": {"policy_release": PR1005_QA_RELEASE, "policy_sha": PR1005_QA_SHA,
                            "run_id": PR1005_QA_RUN, "artifact_id": PR1005_QA_ARTIFACT,
                            "archive_sha256": PR1005_QA_ARCHIVE},
        }
        self.pr = {"head": {"sha": PR1005_ADMIN_HEAD}, "base": {"sha": PR1005_ADMIN_BASE},
                   "merge_commit_sha": PR1005_ADMIN_MERGE, "merged_at": "2026-12-03T06:35:18Z"}
        self.files = [{"filename": path} for path in sorted(PR1005_ADMIN_FILES)]

    def api(self, path):
        if path.endswith("/pulls/1005"):
            return self.pr
        if path.endswith("/pulls/1005/files?per_page=100"):
            return self.files
        raise AssertionError(path)

    def test_accepts_only_exact_admin_image_scope(self):
        with patch("issued_windows.verify_no_changed_sql") as sql:
            verify_pr1005_admin_image_scope(self.manifest, api=self.api)
        sql.assert_called_once()

    def test_rejects_changed_source_review_and_image_kind(self):
        for mutation in (
            {"promotion_pr": 1004},
            {"application": {"source_sha": "f" * 40}},
            {"base_sha": "f" * 40},
            {"qa_evidence": {**self.manifest["qa_evidence"], "run_id": 1}},
            {"qa_evidence": {**self.manifest["qa_evidence"], "policy_sha": "f" * 40}},
            {"recipes": {**self.manifest["recipes"], "api": {"path": "apps/api/Dockerfile", "sha256": "a" * 64}}},
            {"existing_images": {"api": None, "admin-web": None}},
            {"review_authorizations": {"baseline": "invented", "sql": None}},
        ):
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                verify_pr1005_admin_image_scope({**self.manifest, **mutation}, api=self.api)

    def test_rejects_extra_file_and_changed_merge(self):
        self.files.append({"filename": "apps/api/app/main.py"})
        with self.assertRaises(ValueError):
            verify_pr1005_admin_image_scope(self.manifest, api=self.api)
        self.files.pop()
        self.pr["merge_commit_sha"] = "f" * 40
        with self.assertRaises(ValueError):
            verify_pr1005_admin_image_scope(self.manifest, api=self.api)


if __name__ == "__main__":
    unittest.main()
