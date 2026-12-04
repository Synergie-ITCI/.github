"""Only the reviewed PR 1051 API/Admin source receives image-build authority."""

import copy
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))
from issued_windows import verify_pr1051_performance_image_scope  # noqa: E402


class PerformanceImageScopeTests(unittest.TestCase):
    def setUp(self):
        head = "e930f84ef0078053e25fd00f510446259b3ab05d"
        base = "ce7bc228d36127cdf3f9a1e53d39e598a6652d42"
        merge = "02752949250793224bb60d4d56342be91e5b1fee"
        root = "repos/Synergie-ITCI/programme-management-platform"
        self.manifest = {
            "scope": "production-images", "operation": "prepare", "promotion_pr": 1051,
            "application": {"source_sha": head}, "base_sha": base,
            "review_authorizations": {"baseline": None, "sql": None},
            "existing_images": {"api": None, "admin-web": None},
            "recipes": {"api": {}, "admin-web": {}},
            "qa_evidence": {
                "policy_release": "pr-qa-v1-rc497",
                "policy_sha": "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
                "run_id": 47297181157,
                "artifact_id": 15822338972,
                "archive_sha256": "02bc7cd23ed150ab918e2baed3ff84e1ee513e937e09776600f6c5c7f1ad8bd1",
            },
        }
        self.responses = {
            f"{root}/pulls/1051": {
                "head": {"sha": head}, "base": {"sha": base},
                "merge_commit_sha": merge, "merged_at": "2026-12-04T08:39:26Z",
            },
            f"{root}/actions/runs/47297181157": {"referenced_workflows": [{
                "path": "Synergie-ITCI/.github/.github/workflows/pr-qa.yml@main",
                "ref": "refs/heads/main",
                "sha": "fca7081ec2dc33d2cb2e66ee9b91b9aa51e394b1",
            }]},
            f"{root}/pulls/1051/files?per_page=100": [
                {"filename": path} for path in (
                    "apps/admin-web/nginx.conf",
                    "apps/api/app/modules/reporting/analytics.py",
                    "apps/api/app/modules/reporting/dashboard_config.py",
                    "apps/api/app/modules/reporting/repository.py",
                    "apps/api/tests/unit/test_dashboard_configuration.py",
                )
            ],
            f"{root}/issues/comments/7406204455": {
                "user": {"login": "SaurabhVermaIN"},
                "issue_url": f"https://api.github.com/{root}/issues/1051",
                "created_at": "2026-12-04T08:38:27Z",
                "updated_at": "2026-12-04T08:38:27Z",
                "body": "ACCEPT FIELDZILLA PERFORMANCE 1051 STAGING GAP AT "
                        f"{head} FOR PRODUCTION READ-ONLY ACCEPTANCE",
            },
        }

    def check(self, manifest):
        with patch("issued_windows.verify_no_changed_sql"):
            verify_pr1051_performance_image_scope(
                manifest, api=lambda path: self.responses[path]
            )

    def test_exact_scope_passes(self):
        self.check(self.manifest)

    def test_worker_or_extra_image_is_rejected(self):
        changed = copy.deepcopy(self.manifest)
        changed["recipes"]["worker"] = {}
        with self.assertRaises(ValueError):
            self.check(changed)

    def test_edited_owner_receipt_is_rejected(self):
        self.responses[
            "repos/Synergie-ITCI/programme-management-platform/issues/comments/7406204455"
        ]["updated_at"] = "2026-12-04T08:39:27Z"
        with self.assertRaises(ValueError):
            self.check(self.manifest)

    def test_different_qa_artifact_is_rejected(self):
        changed = copy.deepcopy(self.manifest)
        changed["qa_evidence"]["artifact_id"] = 1
        with self.assertRaises(ValueError):
            self.check(changed)


if __name__ == "__main__":
    unittest.main()
