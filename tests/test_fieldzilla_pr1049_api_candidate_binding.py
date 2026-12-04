"""The upload recovery candidate requires its exact Gate C and staging evidence."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from candidate_images import RELEASES  # noqa: E402
from image_publication import kinds_for  # noqa: E402
from issued_windows import verify_pr1049_upload_api_image_scope  # noqa: E402

HEAD, BASE, MERGE, _, _ = RELEASES[1049]
ROOT_API = "repos/Synergie-ITCI/programme-management-platform"
MANIFEST = {
    "scope": "production-images",
    "operation": "prepare",
    "promotion_pr": 1049,
    "application": {"source_sha": HEAD},
    "base_sha": BASE,
    "review_authorizations": {"baseline": None, "sql": None},
    "existing_images": {"api": None},
    "recipes": {"api": {"path": "apps/api/Dockerfile"}},
    "qa_evidence": {
        "policy_release": "pr-qa-v1-rc497",
        "policy_sha": "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
        "run_id": 47391567907,
        "artifact_id": 15870052233,
        "archive_sha256": "c79aa56a99c727717638745864f9675a25dee8a393ef6dd35f379c724127807c",
    },
}
FILES = {
    "apps/api/alembic/versions/20261204_0085_reopen_expired_private_uploads.py",
    "apps/api/pyproject.toml",
    "apps/api/tests/architecture/test_architecture_governance.py",
    "apps/api/tests/architecture/test_case_identity_uniqueness.py",
    "apps/api/tests/architecture/test_consent_resumable_artifacts.py",
    "apps/api/tests/architecture/test_development_form_scoped_otp_lineage.py",
    "apps/api/tests/architecture/test_managed_kms_field_encryption.py",
    "apps/api/tests/architecture/test_normalized_submissions.py",
    "apps/api/tests/architecture/test_p1l_audit_contracts.py",
    "apps/api/tests/architecture/test_phase1_delta_sync.py",
    "apps/api/tests/architecture/test_phase1_incentives.py",
    "apps/api/tests/architecture/test_submission_finalization_migration.py",
    "apps/api/tests/architecture/test_submission_reviews_amendments.py",
}


def api_response(path, *, acceptance="success", gate_c=None, files=FILES):
    if path == f"{ROOT_API}/pulls/1049":
        return {"head": {"sha": HEAD}, "base": {"sha": BASE},
                "merge_commit_sha": MERGE, "merged_at": "2026-12-04T20:28:00Z"}
    if path == f"{ROOT_API}/actions/runs/47391567907":
        return {"referenced_workflows": [{
            "path": "Synergie-ITCI/.github/.github/workflows/pr-qa.yml@main",
            "ref": "refs/heads/main",
            "sha": "3323b830f8153ae19e7cac67190de0100a6e5ebb",
        }]}
    if path == f"{ROOT_API}/pulls/1049/files?per_page=100":
        return [{"filename": name} for name in sorted(files)]
    if path == f"{ROOT_API}/actions/runs/47416617726":
        return {"head_sha": "c54d53b7378d1a0b80b6753a12700e978b0bb07e",
                "path": ".github/workflows/fieldzilla-staging-images.yml",
                "event": "workflow_dispatch", "run_attempt": 1,
                "conclusion": acceptance}
    if path == f"{ROOT_API}/issues/comments/7423335632":
        return {"user": {"login": "SaurabhVermaIN"},
                "issue_url": f"https://api.github.com/{ROOT_API}/issues/1049",
                "created_at": "2026-12-04T20:27:50Z",
                "updated_at": "2026-12-04T20:27:50Z",
                "body": gate_c or f"GATE C APPROVED target_sha={HEAD}"}
    raise AssertionError(path)


class UploadCandidateTests(unittest.TestCase):
    def test_exact_api_only_candidate(self):
        self.assertEqual(kinds_for(MANIFEST), ("api",))
        verify_pr1049_upload_api_image_scope(MANIFEST, api=api_response)

    def test_rejects_failed_staging_or_wrong_gate_c(self):
        for response in (
            lambda path: api_response(path, acceptance="failure"),
            lambda path: api_response(path, gate_c=f"GATE C APPROVED target_sha={HEAD}."),
            lambda path: api_response(path, files=FILES | {"apps/admin-web/src/App.tsx"}),
        ):
            with self.assertRaises(ValueError):
                verify_pr1049_upload_api_image_scope(MANIFEST, api=response)


if __name__ == "__main__":
    unittest.main()
