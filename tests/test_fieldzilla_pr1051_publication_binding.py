"""PR 1051 publication is pinned to one verified API/Admin OCI artifact."""

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))
from candidate_publication import RELEASES, validate_manifest  # noqa: E402


class PerformancePublicationBindingTests(unittest.TestCase):
    def manifest(self):
        release = RELEASES[1051]
        return {
            "operation": "prepare", "scope": "production-images",
            "application": {"source_sha": release["head"]},
            "caller_sha": "a" * 40, "base_sha": release["base"],
            "central_tag": "pr-qa-v1-rc528", "central_sha": "b" * 40,
            "promotion_pr": 1051, "expires_at": "2026-12-05T12:00:00Z",
            "review_authorizations": {"baseline": None, "sql": None},
            "qa_evidence": {
                "policy_release": release["qa_release"],
                "policy_sha": release["qa_sha"],
                "run_id": 47297181157, "artifact_id": 15822338972,
                "archive_sha256": "02bc7cd23ed150ab918e2baed3ff84e1ee513e937e09776600f6c5c7f1ad8bd1",
            },
            "recipes": {
                "api": {"path": "apps/api/Dockerfile", "sha256": "47f71fbe2c9e97dd710189aed6cc570f40c601219449750776c0d781b77f0a44"},
                "admin-web": {"path": "apps/admin-web/Dockerfile", "sha256": "516d168408be599f63ab0831c29f6f922acaa6971a55cd490d3241cc203ff0c9"},
            },
            "existing_images": {"api": None, "admin-web": None},
            "candidate_images": copy.deepcopy(release["candidate"]),
        }

    def test_exact_api_admin_artifact_passes(self):
        release = RELEASES[1051]
        self.assertEqual(release["builder_tag"], "pr-qa-v1-rc527")
        self.assertEqual(release["builder_caller"], "c80b97525eaa7f86f34698b091fb4a2ae3955c20")
        self.assertEqual(release["candidate"]["artifact_id"], 15827186762)
        validate_manifest(self.manifest())

    def test_changed_digest_or_extra_worker_is_rejected(self):
        changed = self.manifest()
        changed["candidate_images"]["images"]["api"]["image_digest"] = "sha256:" + "0" * 64
        with self.assertRaises(ValueError):
            validate_manifest(changed)
        changed = self.manifest()
        changed["candidate_images"]["images"]["worker"] = changed["candidate_images"]["images"]["api"]
        with self.assertRaises(ValueError):
            validate_manifest(changed)


if __name__ == "__main__":
    unittest.main()
