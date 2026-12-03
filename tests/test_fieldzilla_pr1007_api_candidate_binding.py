"""PR #1007 publication binds only the verified API candidate artifact."""

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))
from candidate_publication import RELEASES, validate_manifest


class ApiCandidateBindingTests(unittest.TestCase):
    def manifest(self):
        release = RELEASES[1007]
        return {
            "operation": "prepare",
            "scope": "production-images",
            "application": {"source_sha": release["head"]},
            "caller_sha": "a" * 40,
            "base_sha": release["base"],
            "central_tag": "pr-qa-v1-rc503",
            "central_sha": "b" * 40,
            "promotion_pr": 1007,
            "expires_at": "2026-12-04T00:00:00Z",
            "review_authorizations": {"baseline": None, "sql": None},
            "qa_evidence": {
                "policy_release": release["qa_release"],
                "policy_sha": release["qa_sha"],
            },
            "recipes": {"api": {"path": "apps/api/Dockerfile", "sha256": "c" * 64}},
            "existing_images": {"api": None},
            "candidate_images": copy.deepcopy(release["candidate"]),
        }

    def test_exact_api_only_candidate(self):
        release = RELEASES[1007]
        self.assertEqual(release["kinds"], ("api",))
        self.assertEqual(release["builder_tag"], "pr-qa-v1-rc502")
        self.assertEqual(release["builder_caller"], "fc0b539c597925e4eaadbe276ad6f3adb92d6050")
        self.assertEqual(release["candidate"]["artifact_id"], 15704796663)
        self.assertEqual(release["candidate"]["run_id"], 47076970487)
        self.assertEqual(release["candidate"]["archive_sha256"], "8a3d9f28094390b077fa278f1498abd831a1de537520d4b37eb877cb4a94e0d8")
        self.assertEqual(set(release["candidate"]["images"]), {"api"})
        validate_manifest(self.manifest())

    def test_rejects_extra_admin_or_altered_digest(self):
        manifest = self.manifest()
        manifest["candidate_images"]["images"]["admin-web"] = manifest["candidate_images"]["images"]["api"]
        with self.assertRaises(ValueError):
            validate_manifest(manifest)
        manifest = self.manifest()
        manifest["candidate_images"]["images"]["api"]["image_digest"] = "sha256:" + "d" * 64
        with self.assertRaises(ValueError):
            validate_manifest(manifest)


if __name__ == "__main__":
    unittest.main()
