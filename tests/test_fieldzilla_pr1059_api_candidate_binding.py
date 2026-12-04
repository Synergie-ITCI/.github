"""The dashboard query release builds only its exact reviewed API merge."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from candidate_images import RELEASES  # noqa: E402
from image_publication import kinds_for  # noqa: E402
from issued_windows import verify_pr1059_dashboard_api_image_scope  # noqa: E402

HEAD = "28a2f7ee53fb5cb9cd61581509ecbcb1a009331f"
BASE = "df352f70353d44d495b29437683775390b9fcfab"
MERGE = "7e9312cf32d395d48be4b1def39535d3b2e9a1a3"
ROOT_API = "repos/Synergie-ITCI/programme-management-platform"
EXCEPTION = (
    "ACCEPT FIELDZILLA DASHBOARD 1059 STAGING GAP AT "
    f"{HEAD} FOR PRODUCTION READ-ONLY ACCEPTANCE"
)
FILES = {
    "apps/api/app/modules/reporting/repository.py",
    "apps/api/tests/unit/test_outreach_metric_contract.py",
}
MANIFEST = {
    "scope": "production-images",
    "operation": "prepare",
    "promotion_pr": 1059,
    "application": {"source_sha": HEAD},
    "base_sha": BASE,
    "review_authorizations": {"baseline": None, "sql": None},
    "existing_images": {"api": None},
    "recipes": {"api": {"path": "apps/api/Dockerfile"}},
    "qa_evidence": {
        "policy_release": "pr-qa-v1-rc497",
        "policy_sha": "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
        "run_id": 47335959568,
        "artifact_id": 15841863118,
        "archive_sha256": "ea2b1fd426cd58d34c53ebc7e17a000885f289ec8ab0ebe3a18d9551eb1ca823",
    },
}


def fake_api(*, files=FILES, merge=MERGE, comment=EXCEPTION):
    def api(path):
        if path == f"{ROOT_API}/pulls/1059":
            return {"head": {"sha": HEAD}, "base": {"sha": BASE},
                    "merge_commit_sha": merge, "merged_at": "2026-12-04T13:02:30Z"}
        if path == f"{ROOT_API}/pulls/1062":
            return {"head": {"sha": "d2298eb93e7d7ed5022d96181878f323977d5aa1"},
                    "base": {"ref": "development"},
                    "merge_commit_sha": "60d3f161f0693a6b0feffbfa38ed6cc1310a112d",
                    "merged_at": "2026-12-04T12:55:00Z"}
        if path == f"{ROOT_API}/actions/runs/47335959568":
            return {"referenced_workflows": [{
                "path": "Synergie-ITCI/.github/.github/workflows/pr-qa.yml@main",
                "ref": "refs/heads/main",
                "sha": "f26e20010401c100f50629113b24557500928c2c",
            }]}
        if path == f"{ROOT_API}/pulls/1059/files?per_page=100":
            return [{"filename": name} for name in sorted(files)]
        if path == f"{ROOT_API}/issues/comments/7412246201":
            return {"user": {"login": "SaurabhVermaIN"},
                    "issue_url": f"https://api.github.com/{ROOT_API}/issues/1059",
                    "created_at": "2026-12-04T13:01:16Z",
                    "updated_at": "2026-12-04T13:01:16Z", "body": comment}
        raise AssertionError(path)

    return api


class DashboardApiCandidateBindingTests(unittest.TestCase):
    def test_exact_identity_and_api_only_scope(self):
        self.assertEqual(
            RELEASES[1059],
            (HEAD, BASE, MERGE, "pr-qa-v1-rc497",
             "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8"),
        )
        self.assertEqual(kinds_for(MANIFEST), ("api",))
        with patch("issued_windows.verify_no_changed_sql"):
            verify_pr1059_dashboard_api_image_scope(MANIFEST, api=fake_api())

    def test_rejects_admin_build_unreviewed_files_or_stale_exception(self):
        for manifest, api in (
            (MANIFEST | {"recipes": {"api": {}, "admin-web": {}}}, fake_api()),
            (MANIFEST, fake_api(files=FILES | {"apps/admin-web/src/App.tsx"})),
            (MANIFEST, fake_api(merge="0" * 40)),
            (MANIFEST, fake_api(comment=EXCEPTION + ".")),
        ):
            with self.assertRaises(ValueError):
                verify_pr1059_dashboard_api_image_scope(manifest, api=api)


if __name__ == "__main__":
    unittest.main()
