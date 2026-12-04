"""PR 1059 publication accepts only the verified API OCI artifact."""

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))
from candidate_publication import RELEASES, validate_manifest  # noqa: E402


class DashboardApiPublicationBindingTests(unittest.TestCase):
    def manifest(self):
        release = RELEASES[1059]
        return {
            "operation": "prepare", "scope": "production-images",
            "application": {"source_sha": release["head"]},
            "caller_sha": "a" * 40, "base_sha": release["base"],
            "central_tag": "pr-qa-v1-rc536", "central_sha": "b" * 40,
            "promotion_pr": 1059, "expires_at": "2026-12-05T12:00:00Z",
            "review_authorizations": {"baseline": None, "sql": None},
            "qa_evidence": {
                "policy_release": release["qa_release"],
                "policy_sha": release["qa_sha"],
                "run_id": 47335959568, "artifact_id": 15841863118,
                "archive_sha256": "ea2b1fd426cd58d34c53ebc7e17a000885f289ec8ab0ebe3a18d9551eb1ca823",
            },
            "recipes": {
                "api": {"path": "apps/api/Dockerfile", "sha256": "47f71fbe2c9e97dd710189aed6cc570f40c601219449750776c0d781b77f0a44"},
            },
            "existing_images": {"api": None},
            "candidate_images": copy.deepcopy(release["candidate"]),
        }

    def test_exact_api_artifact_passes(self):
        release = RELEASES[1059]
        self.assertEqual(release["builder_tag"], "pr-qa-v1-rc535")
        self.assertEqual(release["builder_caller"], "5bf760ac0180ccfca44d136065d6b5aa39b52991")
        self.assertEqual(release["candidate"]["artifact_id"], 15848440795)
        validate_manifest(self.manifest())

    def test_changed_digest_or_extra_service_is_rejected(self):
        changed = self.manifest()
        changed["candidate_images"]["images"]["api"]["image_digest"] = "sha256:" + "0" * 64
        with self.assertRaises(ValueError):
            validate_manifest(changed)
        changed = self.manifest()
        changed["candidate_images"]["images"]["admin-web"] = changed["candidate_images"]["images"]["api"]
        with self.assertRaises(ValueError):
            validate_manifest(changed)


if __name__ == "__main__":
    unittest.main()
