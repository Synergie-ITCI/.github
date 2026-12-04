"""The sync recovery release builds one API image from its exact reviewed merge."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from candidate_images import RELEASES  # noqa: E402
from image_publication import kinds_for  # noqa: E402
from issued_windows import verify_pr1048_sync_image_scope  # noqa: E402

HEAD, BASE, MERGE = RELEASES[1048][:3]
ROOT_API = "repos/Synergie-ITCI/programme-management-platform"
FILES = [
    "apps/api/app/modules/assignments/service.py",
    "apps/api/app/modules/media/api.py",
    "apps/api/app/modules/media/service.py",
    "apps/api/app/modules/sync/api.py",
    "apps/api/tests/architecture/test_p1d_evidence_contracts.py",
    "apps/api/tests/unit/test_assignment_refusal_reasons.py",
]
MANIFEST = {
    "scope": "production-images",
    "operation": "prepare",
    "promotion_pr": 1048,
    "application": {"source_sha": HEAD},
    "base_sha": BASE,
    "review_authorizations": {"baseline": None, "sql": None},
    "existing_images": {"api": None},
    "recipes": {"api": "apps/api/Dockerfile"},
    "qa_evidence": {
        "policy_release": "pr-qa-v1-rc497",
        "policy_sha": "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
        "run_id": 47299945383,
        "artifact_id": 15822394201,
        "archive_sha256": "7fd9599daa40d3e2ca2fb85fffcad7b4a549046544f3e8abd99bc329ce64d3a2",
    },
}


def fake_api(files=FILES, merge=MERGE):
    def api(path):
        if path == f"{ROOT_API}/pulls/1048":
            return {"head": {"sha": HEAD}, "base": {"sha": BASE},
                    "merge_commit_sha": merge, "merged_at": "2026-12-04T08:47:47Z"}
        if path == f"{ROOT_API}/actions/runs/47299945383":
            return {"referenced_workflows": [{
                "path": "Synergie-ITCI/.github/.github/workflows/pr-qa.yml@main",
                "ref": "refs/heads/main",
                "sha": "d8a8ede0c038453b0ab124f120c391a9e264d5a8"}]}
        if path.startswith(f"{ROOT_API}/pulls/1048/files"):
            return [{"filename": name, "status": "modified"} for name in files]
        raise AssertionError(path)

    return api


class SyncCandidateBindingTests(unittest.TestCase):
    def test_exact_reviewed_merge_identity(self):
        self.assertEqual(
            (HEAD, BASE, MERGE),
            ("a771d7f80fbbe43e20066fedf220a5256e5b4f89",
             "02752949250793224bb60d4d56342be91e5b1fee",
             "65c48ec6ea7428d046da15d2a8b7fdcda3bd2f7c"),
        )

    def test_release_builds_api_only(self):
        self.assertEqual(kinds_for({"promotion_pr": 1048}), ("api",))

    def test_other_files_merge_or_images_are_refused(self):
        for manifest, api in (
            (MANIFEST, fake_api(files=FILES + ["apps/api/alembic/versions/x.py"])),
            (MANIFEST, fake_api(merge="0" * 40)),
            (MANIFEST | {"recipes": {"api": "a", "admin-web": "b"}}, fake_api()),
        ):
            with self.assertRaises(ValueError):
                verify_pr1048_sync_image_scope(manifest, api=api)


if __name__ == "__main__":
    unittest.main()
