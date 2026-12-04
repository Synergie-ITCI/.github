"""Responsive release publication is pinned to one private Admin artifact."""

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))
from candidate_publication import RELEASES, validate_manifest  # noqa: E402


class ResponsiveAdminPublicationBindingTests(unittest.TestCase):
    def manifest(self):
        release = RELEASES[1039]
        return {
            "operation": "prepare", "scope": "production-images",
            "application": {"source_sha": release["head"]},
            "caller_sha": "a" * 40, "base_sha": release["base"],
            "central_tag": "pr-qa-v1-rc520", "central_sha": "b" * 40,
            "promotion_pr": 1039, "expires_at": "2026-12-05T12:00:00Z",
            "review_authorizations": {"baseline": None, "sql": None},
            "qa_evidence": {
                "policy_release": release["qa_release"],
                "policy_sha": release["qa_sha"],
                "run_id": 47258998726, "artifact_id": 15805413046,
                "archive_sha256": "8a40c641b0d13766f394ab2f83456689c22bb4bffc09edb22d0858a223d1d591",
            },
            "recipes": {"admin-web": {
                "path": "apps/admin-web/Dockerfile",
                "sha256": "516d168408be599f63ab0831c29f6f922acaa6971a55cd490d3241cc203ff0c9",
            }},
            "existing_images": {"admin-web": None},
            "candidate_images": copy.deepcopy(release["candidate"]),
        }

    def test_exact_admin_artifact_passes(self):
        release = RELEASES[1039]
        self.assertEqual(release["kinds"], ("admin-web",))
        self.assertEqual(release["builder_caller"], "ba58f8a7c499c927f145d2a08a4d1af5c10d3f9b")
        self.assertEqual(release["candidate"]["artifact_id"], 15813794515)
        validate_manifest(self.manifest())

    def test_api_image_and_changed_digest_are_rejected(self):
        changed = self.manifest()
        changed["candidate_images"]["images"]["api"] = changed["candidate_images"]["images"]["admin-web"]
        with self.assertRaises(ValueError):
            validate_manifest(changed)
        changed = self.manifest()
        changed["candidate_images"]["images"]["admin-web"]["image_digest"] = "sha256:" + "0" * 64
        with self.assertRaises(ValueError):
            validate_manifest(changed)


if __name__ == "__main__":
    unittest.main()
