"""Exact PR #1007 API-only image release authority."""

import hashlib
import json
import tempfile
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from candidate_images import RELEASES as BUILD_RELEASES, build as build_candidate
from image_publication import kinds_for, publisher_policy, validate_request
from issued_windows import verify_pr1007_api_image_scope

HEAD = "3a4d4c18947bd5a866719bfd39cfbf1c7c73447d"
BASE = "7a789447796d3c1e026d7535a0f7742f2f8e4f55"
MERGE = "3733b0568812462683b8131903a9495b7b8e6eb8"


class ApiOnlyImageAuthority(unittest.TestCase):
    def test_exact_source_and_kind(self):
        self.assertEqual(
            BUILD_RELEASES[1007],
            (HEAD, BASE, MERGE, "pr-qa-v1-rc497", "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8"),
        )
        self.assertEqual(kinds_for({"promotion_pr": 1007}), ("api",))
        self.assertEqual(kinds_for({"promotion_pr": 988}), ("api", "admin-web"))
        manifest = {
            "operation": "prepare", "scope": "production-images",
            "application": {"source_sha": HEAD}, "caller_sha": "a" * 40,
            "base_sha": BASE, "central_tag": "pr-qa-v1-rc501",
            "central_sha": "b" * 40, "promotion_pr": 1007,
            "expires_at": "2026-12-04T00:00:00Z",
            "review_authorizations": {"baseline": None, "sql": None},
            "qa_evidence": {},
            "recipes": {"api": {"path": "apps/api/Dockerfile", "sha256": "c" * 64}},
            "existing_images": {"api": None},
        }
        self.assertEqual(validate_request(manifest), HEAD)
        for wrong in ({"api": manifest["recipes"]["api"], "admin-web": manifest["recipes"]["api"]},
                      {"admin-web": manifest["recipes"]["api"]}):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                validate_request({**manifest, "recipes": wrong})

    def test_publisher_policy_names_only_api_repository(self):
        policy = publisher_policy(("api",))
        resources = json.dumps(policy)
        self.assertIn("repository/synergie/fieldzilla/production/api", resources)
        self.assertNotIn("repository/synergie/fieldzilla/production/admin-web", resources)
        self.assertNotIn("production/worker", resources)

    def test_candidate_build_invokes_only_api_recipe(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            candidate = root / "candidate"
            recipe = candidate / "apps/api/Dockerfile"
            recipe.parent.mkdir(parents=True)
            recipe.write_text("FROM scratch\n")
            docker_config = root / "fieldzilla-candidate-docker-config"
            docker_config.mkdir()
            manifest = {
                "promotion_pr": 1007, "caller_sha": "a" * 40,
                "central_tag": "pr-qa-v1-rc501", "central_sha": "b" * 40,
                "qa_evidence": {},
                "recipes": {"api": {"sha256": hashlib.sha256(recipe.read_bytes()).hexdigest()}},
            }
            calls = []
            def command(args, **kwargs):
                calls.append(args)
                if args[:3] == ["git", "rev-parse", "HEAD"]:
                    return (MERGE + "\n").encode()
                if args[:2] == ["git", "status"]:
                    return b""
                if args[:3] == ["git", "rev-parse", "HEAD^{tree}"]:
                    return b"tree\n"
                if args[:3] == ["git", "ls-tree", "-r"]:
                    return b""
                if args[:3] == ["docker", "buildx", "build"]:
                    destination = next(arg[14:] for arg in args if arg.startswith("type=oci,dest="))
                    Path(destination).write_bytes(b"synthetic OCI")
                    return b""
                return b"version\n"
            with patch("candidate_images.command", side_effect=command), \
                 patch("candidate_images.verify_oci", return_value={"image_digest": "sha256:" + "c" * 64}), \
                 patch("candidate_images.verify_release"):
                metadata = build_candidate(
                    manifest, candidate, root / "output",
                    {"RUNNER_TEMP": str(root), "DOCKER_CONFIG": str(docker_config), "GITHUB_RUN_ID": "1"},
                )
            builds = [args for args in calls if args[:3] == ["docker", "buildx", "build"]]
            self.assertEqual(len(builds), 1)
            self.assertIn(str(recipe), builds[0])
            self.assertEqual(set(metadata["images"]), {"api"})
            self.assertFalse((root / "output/admin-web.oci.tar").exists())

    def test_scope_rejects_non_api_reviewed_files(self):
        manifest = {
            "scope": "production-images", "operation": "prepare",
            "promotion_pr": 1007, "application": {"source_sha": HEAD},
            "base_sha": BASE, "review_authorizations": {"baseline": None, "sql": None},
            "existing_images": {"api": None}, "recipes": {"api": {}},
            "qa_evidence": {
                "policy_release": "pr-qa-v1-rc497",
                "policy_sha": "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
                "run_id": 47062940009, "artifact_id": 15698111523,
                "archive_sha256": "a699765860d91e263b3ce168056ffbef04753b5d32d75ff8926c934a5733ca2a",
            },
        }
        def api(path):
            if path.endswith("/pulls/1007"):
                return {"head": {"sha": HEAD}, "base": {"sha": BASE},
                        "merge_commit_sha": MERGE, "merged_at": "2026-12-03T08:07:48Z"}
            if "/pulls/1007/files?" in path:
                return [{"filename": "apps/admin-web/src/styles.css"}]
            raise AssertionError(path)
        with self.assertRaisesRegex(ValueError, "file scope"):
            verify_pr1007_api_image_scope(manifest, api=api)


if __name__ == "__main__":
    unittest.main()
