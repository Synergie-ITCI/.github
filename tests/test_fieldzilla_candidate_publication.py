"""Cross-run candidate publication accepts only the exact reviewed artifact."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))
from candidate_images import BASE, HEAD, QA_RELEASE, QA_SHA
from candidate_publication import artifact_metadata, validate_manifest


class CandidatePublicationTests(unittest.TestCase):
    def setUp(self):
        self.caller = "b" * 40
        self.manifest = {
            "operation": "prepare",
            "scope": "production-images",
            "application": {"source_sha": HEAD},
            "caller_sha": self.caller,
            "base_sha": BASE,
            "central_tag": "pr-qa-v1-rc449",
            "central_sha": "c" * 40,
            "promotion_pr": 893,
            "expires_at": "2026-11-29T12:00:00Z",
            "review_authorizations": {
                "baseline": "2ac1cdac-6cf6-46d3-94a7-fc9301496682",
                "sql": None,
            },
            "qa_evidence": {
                "policy_release": QA_RELEASE,
                "policy_sha": QA_SHA,
                "run_id": 46227791535,
                "artifact_id": 15302120187,
                "archive_sha256": "d" * 64,
            },
            "recipes": {
                kind: {"path": "apps/" + kind + "/Dockerfile", "sha256": "e" * 64}
                for kind in ("api", "admin-web")
            },
            "existing_images": {"api": None, "admin-web": None},
            "candidate_images": {
                "artifact_id": 123,
                "run_id": 456,
                "archive_sha256": "f" * 64,
                "images": {
                    kind: {
                        "image_digest": "sha256:" + char * 64,
                        "archive_sha256": char * 64,
                    }
                    for kind, char in (("api", "1"), ("admin-web", "2"))
                },
            },
        }

    def test_manifest_binds_both_image_and_archive_digests(self):
        self.assertEqual(
            validate_manifest(self.manifest), self.manifest["candidate_images"]
        )
        self.manifest["candidate_images"]["images"]["api"]["image_digest"] = (
            "sha256:" + "3" * 64
        )
        # A different digest is a different approvable manifest; missing or malformed is rejected.
        del self.manifest["candidate_images"]["images"]["admin-web"]["archive_sha256"]
        with self.assertRaises(ValueError):
            validate_manifest(self.manifest)

    def test_artifact_rejects_wrong_run_branch_and_digest(self):
        candidate = self.manifest["candidate_images"]
        artifact = {
            "id": 123,
            "name": "fieldzilla-pr893-candidate-images-08b9c6b49715362fa2f9148cd965cd37d13141eb",
            "expired": False,
            "digest": "sha256:" + "f" * 64,
            "size_in_bytes": 512,
            "workflow_run": {
                "id": 456,
                "head_sha": self.caller,
                "head_branch": "main",
                "repository_id": 1315697868,
                "head_repository_id": 1315697868,
            },
        }
        run = {
            "id": 456,
            "head_sha": self.caller,
            "event": "workflow_dispatch",
            "run_attempt": 1,
            "status": "completed",
            "conclusion": "success",
            "path": ".github/workflows/fieldzilla-production-hosting.yml",
        }

        def api(path):
            return artifact if "/artifacts/" in path else run

        with patch("candidate_publication.github_api", side_effect=api):
            self.assertEqual(artifact_metadata(candidate, self.caller), artifact)
            for target, key, wrong in (
                (artifact, "digest", "sha256:" + "0" * 64),
                (artifact["workflow_run"], "head_branch", "feature"),
                (run, "conclusion", "failure"),
                (run, "run_attempt", 2),
            ):
                original = target[key]
                target[key] = wrong
                with self.subTest(key=key), self.assertRaises(ValueError):
                    artifact_metadata(candidate, self.caller)
                target[key] = original


if __name__ == "__main__":
    unittest.main()
