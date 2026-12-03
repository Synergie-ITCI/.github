"""Exact API and Admin image authority for the reviewed Owner v3 dashboard."""

import copy
import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from candidate_images import RELEASES, build  # noqa: E402
from image_publication import kinds_for, publisher_policy, validate_request  # noqa: E402
from issued_windows import (  # noqa: E402
    PR1023_DASHBOARD_BASE,
    PR1023_DASHBOARD_FILES,
    PR1023_DASHBOARD_HEAD,
    PR1023_DASHBOARD_MERGE,
    PR1023_QA_ARCHIVE,
    PR1023_QA_ARTIFACT,
    PR1023_QA_RELEASE,
    PR1023_QA_RUN,
    PR1023_QA_SHA,
    PR1023_QA_WORKFLOW_SHA,
    verify_pr1023_dashboard_image_scope,
)


class DashboardImageAuthorityTests(unittest.TestCase):
    def setUp(self):
        self.manifest = {
            "scope": "production-images", "operation": "prepare", "promotion_pr": 1023,
            "application": {"source_sha": PR1023_DASHBOARD_HEAD},
            "base_sha": PR1023_DASHBOARD_BASE, "caller_sha": "a" * 40,
            "central_tag": "pr-qa-v1-rc507", "central_sha": "b" * 40,
            "expires_at": "2026-12-04T00:00:00Z",
            "review_authorizations": {"baseline": None, "sql": None},
            "recipes": {
                kind: {"path": f"apps/{kind}/Dockerfile", "sha256": "c" * 64}
                for kind in ("api", "admin-web")
            },
            "existing_images": {"api": None, "admin-web": None},
            "qa_evidence": {
                "policy_release": PR1023_QA_RELEASE, "policy_sha": PR1023_QA_SHA,
                "run_id": PR1023_QA_RUN, "artifact_id": PR1023_QA_ARTIFACT,
                "archive_sha256": PR1023_QA_ARCHIVE,
            },
        }
        self.pr = {
            "head": {"sha": PR1023_DASHBOARD_HEAD},
            "base": {"sha": PR1023_DASHBOARD_BASE},
            "merge_commit_sha": PR1023_DASHBOARD_MERGE,
            "merged_at": "2026-12-03T15:48:30Z",
        }
        self.files = [{"filename": path} for path in sorted(PR1023_DASHBOARD_FILES)]
        self.workflow_sha = PR1023_QA_WORKFLOW_SHA

    def api(self, path):
        if path.endswith("/pulls/1023"):
            return self.pr
        if path.endswith(f"/actions/runs/{PR1023_QA_RUN}"):
            return {"referenced_workflows": [{
                "path": "Synergie-ITCI/.github/.github/workflows/pr-qa.yml@main",
                "ref": "refs/heads/main", "sha": self.workflow_sha,
            }]}
        if path.endswith("/pulls/1023/files?per_page=100"):
            return self.files
        raise AssertionError(path)

    def test_exact_reviewed_source_and_two_image_kinds(self):
        self.assertEqual(
            RELEASES[1023],
            (PR1023_DASHBOARD_HEAD, PR1023_DASHBOARD_BASE,
             PR1023_DASHBOARD_MERGE, PR1023_QA_RELEASE, PR1023_QA_SHA),
        )
        self.assertEqual(kinds_for(self.manifest), ("api", "admin-web"))
        self.assertEqual(validate_request(self.manifest), PR1023_DASHBOARD_HEAD)
        policy = str(publisher_policy(("api", "admin-web")))
        self.assertIn("repository/synergie/fieldzilla/production/api", policy)
        self.assertIn("repository/synergie/fieldzilla/production/admin-web", policy)
        self.assertNotIn("production/worker", policy)
        with patch("issued_windows.verify_no_changed_sql") as sql:
            verify_pr1023_dashboard_image_scope(self.manifest, api=self.api)
        sql.assert_called_once()

    def test_rejects_changed_identity_scope_or_provenance(self):
        for mutation in (
            {"application": {"source_sha": "f" * 40}},
            {"base_sha": "f" * 40},
            {"qa_evidence": {**self.manifest["qa_evidence"], "policy_release": "pr-qa-v1-rc506"}},
            {"qa_evidence": {**self.manifest["qa_evidence"], "run_id": 1}},
            {"recipes": {"api": self.manifest["recipes"]["api"]}},
            {"existing_images": {"api": None}},
            {"review_authorizations": {"baseline": "invented", "sql": None}},
        ):
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                verify_pr1023_dashboard_image_scope({**self.manifest, **mutation}, api=self.api)
        self.files.append({"filename": "apps/mobile/src/changed.ts"})
        with self.assertRaisesRegex(ValueError, "file scope"):
            verify_pr1023_dashboard_image_scope(self.manifest, api=self.api)
        self.files.pop()
        self.pr["merge_commit_sha"] = "f" * 40
        with self.assertRaisesRegex(ValueError, "merge identity"):
            verify_pr1023_dashboard_image_scope(self.manifest, api=self.api)
        self.pr["merge_commit_sha"] = PR1023_DASHBOARD_MERGE
        self.workflow_sha = "f" * 40
        with self.assertRaisesRegex(ValueError, "QA workflow identity"):
            verify_pr1023_dashboard_image_scope(self.manifest, api=self.api)

    def test_candidate_builder_invokes_only_api_and_admin_recipes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            candidate = root / "candidate"
            recipes = {}
            for kind in ("api", "admin-web"):
                recipe = candidate / f"apps/{kind}/Dockerfile"
                recipe.parent.mkdir(parents=True)
                recipe.write_text("FROM scratch\n")
                recipes[kind] = {"sha256": hashlib.sha256(recipe.read_bytes()).hexdigest()}
            docker_config = root / "fieldzilla-candidate-docker-config"
            docker_config.mkdir()
            manifest = copy.deepcopy(self.manifest)
            manifest["recipes"] = recipes
            calls = []

            def command(args, **kwargs):
                calls.append(args)
                if args[:3] == ["git", "rev-parse", "HEAD"]:
                    return (PR1023_DASHBOARD_MERGE + "\n").encode()
                if args[:3] == ["git", "rev-parse", "HEAD^{tree}"]:
                    return b"tree\n"
                if args[:2] == ["git", "status"] or args[:3] == ["git", "ls-tree", "-r"]:
                    return b""
                if args[:3] == ["docker", "buildx", "build"]:
                    destination = next(arg[14:] for arg in args if arg.startswith("type=oci,dest="))
                    Path(destination).write_bytes(b"synthetic OCI")
                return b"version\n"

            with patch("candidate_images.command", side_effect=command), \
                 patch("candidate_images.verify_oci", return_value={"image_digest": "sha256:" + "c" * 64}), \
                 patch("candidate_images.verify_release"):
                metadata = build(
                    manifest, candidate, root / "output",
                    {"RUNNER_TEMP": str(root), "DOCKER_CONFIG": str(docker_config), "GITHUB_RUN_ID": "1"},
                )
            builds = [args for args in calls if args[:3] == ["docker", "buildx", "build"]]
            self.assertEqual(len(builds), 2)
            self.assertEqual(set(metadata["images"]), {"api", "admin-web"})
            self.assertTrue(all("worker" not in " ".join(args) for args in builds))


if __name__ == "__main__":
    unittest.main()
