"""Only the reviewed responsive Admin source receives image-build authority."""

import copy
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))
from issued_windows import verify_pr1039_responsive_admin_image_scope  # noqa: E402


class ResponsiveAdminImageScopeTests(unittest.TestCase):
    def setUp(self):
        self.head = "10c4563dfd72b8e0448409f19ddd28935d1db95d"
        self.base = "86741be9c9f7b6ab11e91f62188803357dede72e"
        self.merge = "6201770cb73295c19c06e1ec7b590eb73f6a0acc"
        self.manifest = {
            "scope": "production-images", "operation": "prepare", "promotion_pr": 1039,
            "application": {"source_sha": self.head}, "base_sha": self.base,
            "review_authorizations": {"baseline": None, "sql": None},
            "existing_images": {"admin-web": None},
            "recipes": {"admin-web": {"path": "apps/admin-web/Dockerfile"}},
            "qa_evidence": {
                "policy_release": "pr-qa-v1-rc497",
                "policy_sha": "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
                "run_id": 47258998726,
                "artifact_id": 15805413046,
                "archive_sha256": "8a40c641b0d13766f394ab2f83456689c22bb4bffc09edb22d0858a223d1d591",
            },
        }
        root = "repos/Synergie-ITCI/programme-management-platform"
        self.responses = {
            f"{root}/pulls/1039": {
                "head": {"sha": self.head}, "base": {"sha": self.base},
                "merge_commit_sha": self.merge, "merged_at": "2026-12-04T04:13:20Z",
            },
            f"{root}/actions/runs/47258998726": {"referenced_workflows": [{
                "path": "Synergie-ITCI/.github/.github/workflows/pr-qa.yml@main",
                "ref": "refs/heads/main",
                "sha": "56142832669a54a969df988a91fca73984596b4e",
            }]},
            f"{root}/pulls/1039/files?per_page=100": [
                {"filename": path} for path in (
                    "apps/admin-web/src/SurveyorAssignments.tsx",
                    "apps/admin-web/src/components.test.tsx",
                    "apps/admin-web/src/components.tsx",
                    "apps/admin-web/src/styles.css",
                    "docs/acceptance/responsive-layout-2026-12-04/after-1024.png",
                    "docs/acceptance/responsive-layout-2026-12-04/before-1024.png",
                    "docs/acceptance/responsive-layout-2026-12-04/viewport-audit.md",
                )
            ],
            f"{root}/issues/comments/7400954594": {
                "user": {"login": "SaurabhVermaIN"},
                "issue_url": f"https://api.github.com/{root}/issues/1039",
                "created_at": "2026-12-04T04:13:00Z",
                "updated_at": "2026-12-04T04:13:00Z",
                "body": "ACCEPT FIELDZILLA RESPONSIVE 1039 STAGING VISUAL GAP AT "
                        f"{self.head} FOR PRODUCTION READ-ONLY ACCEPTANCE",
            },
        }

    def check(self, manifest):
        with patch("issued_windows.verify_no_changed_sql"):
            verify_pr1039_responsive_admin_image_scope(
                manifest, api=lambda path: self.responses[path]
            )

    def test_exact_scope_passes(self):
        self.check(self.manifest)

    def test_api_recipe_is_rejected(self):
        changed = copy.deepcopy(self.manifest)
        changed["recipes"]["api"] = {"path": "apps/api/Dockerfile"}
        with self.assertRaises(ValueError):
            self.check(changed)

    def test_edited_owner_receipt_is_rejected(self):
        self.responses[
            "repos/Synergie-ITCI/programme-management-platform/issues/comments/7400954594"
        ]["updated_at"] = "2026-12-04T04:14:00Z"
        with self.assertRaises(ValueError):
            self.check(self.manifest)


if __name__ == "__main__":
    unittest.main()
