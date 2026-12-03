"""Filter release publication binds both images to one verified private build."""

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))
from candidate_publication import RELEASES, validate_manifest  # noqa: E402


class FilterCandidateBindingTests(unittest.TestCase):
    def manifest(self):
        release = RELEASES[1026]
        return {
            "operation": "prepare",
            "scope": "production-images",
            "application": {"source_sha": release["head"]},
            "caller_sha": "a" * 40,
            "base_sha": release["base"],
            "central_tag": "pr-qa-v1-rc512",
            "central_sha": "b" * 40,
            "promotion_pr": 1026,
            "expires_at": "2026-12-04T12:00:00Z",
            "review_authorizations": {"baseline": None, "sql": None},
            "qa_evidence": {
                "policy_release": release["qa_release"],
                "policy_sha": release["qa_sha"],
            },
            "recipes": {
                kind: {"path": f"apps/{kind}/Dockerfile", "sha256": "c" * 64}
                for kind in ("api", "admin-web")
            },
            "existing_images": {"api": None, "admin-web": None},
            "candidate_images": copy.deepcopy(release["candidate"]),
        }

    def test_exact_artifact_and_image_binding(self):
        release = RELEASES[1026]
        self.assertEqual(release["builder_tag"], "pr-qa-v1-rc511")
        self.assertEqual(release["builder_caller"], "3bf1393b78cd2570640c35a6db4d374a5c066430")
        self.assertEqual(release["candidate"]["run_id"], 47175222835)
        self.assertEqual(release["candidate"]["artifact_id"], 15760854876)
        self.assertEqual(set(release["candidate"]["images"]), {"api", "admin-web"})
        validate_manifest(self.manifest())

    def test_rejects_changed_or_missing_image(self):
        manifest = self.manifest()
        manifest["candidate_images"]["images"]["api"]["image_digest"] = "sha256:" + "d" * 64
        with self.assertRaises(ValueError):
            validate_manifest(manifest)
        manifest = self.manifest()
        del manifest["candidate_images"]["images"]["admin-web"]
        with self.assertRaises(ValueError):
            validate_manifest(manifest)


if __name__ == "__main__":
    unittest.main()
