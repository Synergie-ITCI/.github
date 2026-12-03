"""Unpublished OCI candidate integrity and exact source binding."""

import hashlib
import io
import json
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))
from candidate_images import BASE, HEAD, MERGE, QA_RELEASE, QA_SHA, OCI_IMAGE, RELEASES, build, digest, verify_oci, verify_release
from image_publication import SOURCE, kinds_for, validate_request


def candidate(*, source=MERGE, architecture="arm64", tamper=False, directories=False):
    config = json.dumps(
        {
            "os": "linux",
            "architecture": architecture,
            "config": {
                "Labels": {
                    "org.opencontainers.image.revision": source,
                    "org.opencontainers.image.source": SOURCE,
                }
            },
        },
        separators=(",", ":"),
    ).encode()
    layer = b"synthetic-layer"
    manifest = json.dumps(
        {
            "schemaVersion": 2,
            "mediaType": OCI_IMAGE,
            "config": {
                "mediaType": "application/vnd.oci.image.config.v1+json",
                "digest": digest(config),
                "size": len(config),
            },
            "layers": [
                {
                    "mediaType": "application/vnd.oci.image.layer.v1.tar+gzip",
                    "digest": digest(layer),
                    "size": len(layer),
                }
            ],
        },
        separators=(",", ":"),
    ).encode()
    index = json.dumps(
        {
            "schemaVersion": 2,
            "manifests": [
                {
                    "mediaType": OCI_IMAGE,
                    "digest": digest(manifest),
                    "size": len(manifest),
                }
            ],
        },
        separators=(",", ":"),
    ).encode()
    files = {
        "oci-layout": b'{"imageLayoutVersion":"1.0.0"}',
        "index.json": index,
        "blobs/sha256/" + digest(config)[7:]: config,
        "blobs/sha256/" + digest(layer)[7:]: layer,
        "blobs/sha256/" + digest(manifest)[7:]: manifest,
    }
    if tamper:
        files["blobs/sha256/" + digest(layer)[7:]] = b"wrong-bytes"
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        if directories:
            for name in ("./", "blobs/", "blobs/sha256/"):
                info = tarfile.TarInfo(name)
                info.type = tarfile.DIRTYPE
                archive.addfile(info)
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return output.getvalue(), digest(manifest)


class CandidateImagesTests(unittest.TestCase):
    def test_pr1005_request_builds_only_admin_from_exact_reviewed_merge(self):
        head, base, merge, qa_release, qa_sha = RELEASES[1005]
        self.assertEqual((head, base, merge, qa_release, qa_sha), (
            "235d86ffcadd8a631fb78b99bb53972bea773d6e",
            "0e2c70e4db13d4060a801d3db8bfd37fa8dd6cee",
            "7a789447796d3c1e026d7535a0f7742f2f8e4f55",
            "pr-qa-v1-rc500",
            "8f698fc846262d1e55f7683d387681ee81fdbb66",
        ))
        manifest = {
            "operation": "prepare", "scope": "production-images",
            "application": {"source_sha": head}, "caller_sha": "b" * 40,
            "base_sha": base, "central_tag": "pr-qa-v1-rc501",
            "central_sha": "c" * 40, "promotion_pr": 1005,
            "expires_at": "2026-12-04T18:00:00Z",
            "review_authorizations": {"baseline": "00000000-0000-0000-0000-000000000000", "sql": None},
            "qa_evidence": {"policy_release": qa_release, "policy_sha": qa_sha,
                            "run_id": 47049166076, "artifact_id": 15692780366,
                            "archive_sha256": "d" * 64},
            "recipes": {"admin-web": {"path": "apps/admin-web/Dockerfile", "sha256": "e" * 64}},
            "existing_images": {"admin-web": None},
        }
        self.assertEqual(kinds_for(manifest), ("admin-web",))
        self.assertEqual(validate_request(manifest), head)
        with self.assertRaises(ValueError):
            validate_request({**manifest, "recipes": {**manifest["recipes"], "api": {"path": "apps/api/Dockerfile", "sha256": "e" * 64}}})
        with self.assertRaises(ValueError):
            validate_request({**manifest, "existing_images": {"api": None, "admin-web": None}})

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            recipe = source / "apps/admin-web/Dockerfile"
            recipe.parent.mkdir(parents=True)
            recipe.write_bytes(b"FROM scratch\n")
            manifest["recipes"]["admin-web"]["sha256"] = hashlib.sha256(recipe.read_bytes()).hexdigest()
            config = root / "fieldzilla-candidate-docker-config"
            config.mkdir()
            commands = []

            def fake_command(argv, **_kwargs):
                commands.append(argv)
                if argv[:3] == ["git", "rev-parse", "HEAD"]:
                    return merge.encode()
                if argv[:3] == ["git", "status", "--porcelain"]:
                    return b""
                if argv[:3] == ["git", "rev-parse", "HEAD^{tree}"]:
                    return b"ffc812744349c43ba2e2edd3a3d33d06de1009b3"
                if argv[:2] == ["git", "ls-tree"]:
                    return b""
                if argv[:3] == ["docker", "buildx", "build"]:
                    Path(argv[argv.index("--output") + 1].removeprefix("type=oci,dest=")).write_bytes(b"candidate")
                return b"tool-version"

            environment = {"PATH": "/usr/bin", "HOME": str(root), "TMPDIR": str(root),
                           "RUNNER_TEMP": str(root), "DOCKER_CONFIG": str(config), "GITHUB_RUN_ID": "5"}
            with patch("candidate_images.command", side_effect=fake_command), \
                 patch("candidate_images.verify_oci", return_value={"image_digest": "sha256:" + "a" * 64}), \
                 patch("candidate_images.checksum", return_value="b" * 64), \
                 patch("candidate_images.verify_release"):
                metadata = build(manifest, source, root / "output", environment)
            self.assertEqual(set(metadata["images"]), {"admin-web"})
            builds = [argv for argv in commands if argv[:3] == ["docker", "buildx", "build"]]
            self.assertEqual(len(builds), 1)
            self.assertTrue(builds[0][-1].endswith("apps/admin-web"))

    def test_pr966_dashboard_candidate_is_bound_to_exact_review_and_merge(self):
        head, base, merge, qa_release, qa_sha = RELEASES[966]
        self.assertEqual(
            (head, base, merge, qa_release, qa_sha),
            (
                "44afd49d05d150b3dcd6808dd24724f0642b7392",
                "e217853031a90ae876736477be5abe5447e0b140",
                "03acee5f1f8f548f401a99d61f3d733d80edcda1",
                "pr-qa-v1-rc485",
                "79391122b5dce032ca7ffee15e0ae0800e15b86c",
            ),
        )
        manifest = {
            "operation": "prepare", "scope": "production-images",
            "application": {"source_sha": head}, "caller_sha": "b" * 40,
            "base_sha": base, "central_tag": "pr-qa-v1-rc486",
            "central_sha": "c" * 40, "promotion_pr": 966,
            "expires_at": "2026-12-02T18:00:00Z",
            "review_authorizations": {
                "baseline": "5e9d4256-426b-4b29-92e4-f26e75d8c038",
                "sql": None,
            },
            "qa_evidence": {"policy_release": qa_release, "policy_sha": qa_sha,
                            "run_id": 46826032759, "artifact_id": 1,
                            "archive_sha256": "d" * 64},
            "recipes": {kind: {"path": "apps/" + kind + "/Dockerfile", "sha256": "e" * 64}
                        for kind in ("api", "admin-web")},
            "existing_images": {"api": None, "admin-web": None},
        }
        artifact_name = f"fieldzilla-pr966-candidate-images-{merge}"

        def api(path):
            if path.endswith("/pulls/966"):
                return {"merge_commit_sha": merge}
            if path.endswith("/git/commits/" + head):
                return {"tree": {"sha": "f" * 40}}
            if path.endswith("/git/commits/" + merge):
                return {"tree": {"sha": "f" * 40}, "parents": [{"sha": base}, {"sha": head}]}
            raise AssertionError(path)

        environment = {"GITHUB_RUN_ATTEMPT": "1", "CANDIDATE_ARTIFACT_NAME": artifact_name}
        with patch("candidate_images.verify_candidate_image_context", return_value={}), \
             patch("candidate_images.verify_qa_policy_evidence", return_value={}), \
             patch("candidate_images.verify_issued_windows"), \
             patch("candidate_images.github_api", side_effect=api):
            verify_release(manifest, environment, "c" * 40)
            with self.assertRaises(ValueError):
                verify_release({**manifest, "application": {"source_sha": HEAD}},
                               environment, "c" * 40)
            with self.assertRaises(ValueError):
                verify_release(manifest, {**environment, "CANDIDATE_ARTIFACT_NAME": "wrong"},
                               "c" * 40)

    def test_pr957_is_bound_to_exact_reviewed_source_and_merge(self):
        head, base, merge, qa_release, qa_sha = RELEASES[957]
        self.assertEqual((head, base, merge), (
            "4762aa41fba978516817e5161f1f099c340be544",
            "31b23702172e7eb27682d8c577cb685a426a7a02",
            "c5104868b5b72e5eaa012e5cac38fd1719d7079f",
        ))
        self.assertEqual((qa_release, qa_sha), (
            "pr-qa-v1-rc479", "415895084b3073518ea46a6f1a4a301c9765c41c",
        ))
        manifest = {
            "operation": "prepare", "scope": "production-images",
            "application": {"source_sha": head}, "caller_sha": "b" * 40,
            "base_sha": base, "central_tag": "pr-qa-v1-rc478",
            "central_sha": "c" * 40, "promotion_pr": 957,
            "expires_at": "2026-12-03T09:00:00Z",
            "review_authorizations": {"baseline": "90862baa-fb43-4b6f-80a1-6cd7ee659f03", "sql": None},
            "qa_evidence": {"policy_release": qa_release, "policy_sha": qa_sha,
                            "run_id": 46717893407, "artifact_id": 15526161317,
                            "archive_sha256": "d" * 64},
            "recipes": {kind: {"path": "apps/" + kind + "/Dockerfile", "sha256": "e" * 64}
                        for kind in ("api", "admin-web")},
            "existing_images": {"api": None, "admin-web": None},
        }
        name = f"fieldzilla-pr957-candidate-images-{merge}"

        def api(path):
            if path.endswith("/pulls/957"):
                return {"merge_commit_sha": merge}
            if path.endswith("/git/commits/" + head):
                return {"tree": {"sha": "f" * 40}}
            if path.endswith("/git/commits/" + merge):
                return {"tree": {"sha": "f" * 40}, "parents": [{"sha": base}, {"sha": head}]}
            raise AssertionError(path)

        with patch("candidate_images.verify_candidate_image_context", return_value={}), \
             patch("candidate_images.verify_qa_policy_evidence", return_value={}), \
             patch("candidate_images.verify_issued_windows"), \
             patch("candidate_images.github_api", side_effect=api):
            verify_release(manifest, {"GITHUB_RUN_ATTEMPT": "1", "CANDIDATE_ARTIFACT_NAME": name}, "c" * 40)
            with self.assertRaises(ValueError):
                verify_release(manifest, {"GITHUB_RUN_ATTEMPT": "1", "CANDIDATE_ARTIFACT_NAME": "wrong"}, "c" * 40)
            with self.assertRaises(ValueError):
                verify_release({**manifest, "application": {"source_sha": HEAD}},
                               {"GITHUB_RUN_ATTEMPT": "1", "CANDIDATE_ARTIFACT_NAME": name}, "c" * 40)

    def test_builder_accepts_only_exact_pr929_review_merge_and_artifact_name(self):
        head, base, merge, qa_release, qa_sha = RELEASES[929]
        self.assertEqual((qa_release, qa_sha), (
            "pr-qa-v1-rc469", "0ed244f0ea555ea8b65f42d54eb9860dc7f121ba"
        ))
        manifest = {
            "operation": "prepare", "scope": "production-images",
            "application": {"source_sha": head}, "caller_sha": "b" * 40,
            "base_sha": base, "central_tag": "pr-qa-v1-rc469",
            "central_sha": "c" * 40, "promotion_pr": 929,
            "expires_at": "2026-12-01T09:00:00Z",
            "review_authorizations": {"baseline": "90862baa-fb43-4b6f-80a1-6cd7ee659f03", "sql": None},
            "qa_evidence": {"policy_release": qa_release, "policy_sha": qa_sha,
                            "run_id": 46512012301, "artifact_id": 15423193712,
                            "archive_sha256": "b0fd351f5b27575fb2a17c225c2d86c8832ae3ce147792d90e74d64d1b0b4880"},
            "recipes": {kind: {"path": "apps/" + kind + "/Dockerfile", "sha256": "e" * 64}
                        for kind in ("api", "admin-web")},
            "existing_images": {"api": None, "admin-web": None},
        }
        name = f"fieldzilla-pr929-candidate-images-{merge}"

        def api(path):
            if path.endswith("/pulls/929"):
                return {"merge_commit_sha": merge}
            if path.endswith("/git/commits/" + head):
                return {"tree": {"sha": "f" * 40}}
            if path.endswith("/git/commits/" + merge):
                return {"tree": {"sha": "f" * 40}, "parents": [{"sha": base}, {"sha": head}]}
            raise AssertionError(path)

        with patch("candidate_images.verify_candidate_image_context", return_value={}), \
             patch("candidate_images.verify_qa_policy_evidence", return_value={}), \
             patch("candidate_images.verify_issued_windows"), \
             patch("candidate_images.github_api", side_effect=api):
            verify_release(manifest, {"GITHUB_RUN_ATTEMPT": "1", "CANDIDATE_ARTIFACT_NAME": name}, "c" * 40)
            with self.assertRaises(ValueError):
                verify_release(manifest, {"GITHUB_RUN_ATTEMPT": "1", "CANDIDATE_ARTIFACT_NAME": "wrong"}, "c" * 40)
            with self.assertRaises(ValueError):
                verify_release({**manifest, "application": {"source_sha": HEAD}}, {"GITHUB_RUN_ATTEMPT": "1", "CANDIDATE_ARTIFACT_NAME": name}, "c" * 40)

    def test_builder_accepts_only_exact_pr923_review_merge_and_artifact_name(self):
        head, base, merge, qa_release, qa_sha = RELEASES[923]
        manifest = {
            "operation": "prepare", "scope": "production-images",
            "application": {"source_sha": head}, "caller_sha": "b" * 40,
            "base_sha": base, "central_tag": "pr-qa-v1-rc466",
            "central_sha": "c" * 40, "promotion_pr": 923,
            "expires_at": "2026-12-01T01:00:00Z",
            "review_authorizations": {"baseline": "0d3d30a3-4204-455e-b366-16b5e1d30376", "sql": None},
            "qa_evidence": {"policy_release": qa_release, "policy_sha": qa_sha,
                            "run_id": 1, "artifact_id": 1, "archive_sha256": "d" * 64},
            "recipes": {kind: {"path": "apps/" + kind + "/Dockerfile", "sha256": "e" * 64}
                        for kind in ("api", "admin-web")},
            "existing_images": {"api": None, "admin-web": None},
        }
        name = f"fieldzilla-pr923-candidate-images-{merge}"

        def api(path):
            if path.endswith("/pulls/923"):
                return {"merge_commit_sha": merge}
            if path.endswith("/git/commits/" + head):
                return {"tree": {"sha": "f" * 40}}
            if path.endswith("/git/commits/" + merge):
                return {"tree": {"sha": "f" * 40}, "parents": [{"sha": base}, {"sha": head}]}
            raise AssertionError(path)

        with patch("candidate_images.verify_candidate_image_context", return_value={}), \
             patch("candidate_images.verify_qa_policy_evidence", return_value={}), \
             patch("candidate_images.verify_issued_windows"), \
             patch("candidate_images.github_api", side_effect=api):
            verify_release(manifest, {"GITHUB_RUN_ATTEMPT": "1", "CANDIDATE_ARTIFACT_NAME": name}, "c" * 40)
            with self.assertRaises(ValueError):
                verify_release(manifest, {"GITHUB_RUN_ATTEMPT": "1", "CANDIDATE_ARTIFACT_NAME": "wrong"}, "c" * 40)
            with self.assertRaises(ValueError):
                verify_release({**manifest, "application": {"source_sha": HEAD}}, {"GITHUB_RUN_ATTEMPT": "1", "CANDIDATE_ARTIFACT_NAME": name}, "c" * 40)

    def test_builder_accepts_only_exact_pr915_review_and_merge(self):
        manifest = {
            "operation": "prepare", "scope": "production-images",
            "application": {"source_sha": HEAD}, "caller_sha": "b" * 40,
            "base_sha": BASE, "central_tag": "pr-qa-v1-rc461",
            "central_sha": "c" * 40, "promotion_pr": 915,
            "expires_at": "2026-11-30T12:00:00Z",
            "review_authorizations": {"baseline": "f9e28081-2e4d-498d-a4a4-8d1f27f3774a", "sql": "840ede90-5881-46b2-82ae-d3bf585b3abf"},
            "qa_evidence": {"policy_release": QA_RELEASE, "policy_sha": QA_SHA,
                            "run_id": 1, "artifact_id": 1, "archive_sha256": "d" * 64},
            "recipes": {kind: {"path": "apps/" + kind + "/Dockerfile", "sha256": "e" * 64}
                        for kind in ("api", "admin-web")},
            "existing_images": {"api": None, "admin-web": None},
        }

        def api(path):
            if path.endswith("/pulls/915"):
                return {"merge_commit_sha": MERGE}
            if path.endswith("/git/commits/" + HEAD):
                return {"tree": {"sha": "f" * 40}}
            if path.endswith("/git/commits/" + MERGE):
                return {"tree": {"sha": "f" * 40}, "parents": [{"sha": BASE}, {"sha": HEAD}]}
            raise AssertionError(path)

        with patch("candidate_images.verify_candidate_image_context", return_value={}), \
             patch("candidate_images.verify_qa_policy_evidence", return_value={}), \
             patch("candidate_images.verify_issued_windows"), \
             patch("candidate_images.github_api", side_effect=api):
            verify_release(manifest, {"GITHUB_RUN_ATTEMPT": "1"}, "c" * 40)
            for changed in (
                {"promotion_pr": 893},
                {"application": {"source_sha": "a" * 40}},
                {"base_sha": "a" * 40},
                {"qa_evidence": {**manifest["qa_evidence"], "policy_sha": "a" * 40}},
            ):
                with self.subTest(changed=changed), self.assertRaises(ValueError):
                    verify_release({**manifest, **changed}, {"GITHUB_RUN_ATTEMPT": "1"}, "c" * 40)

    def inspect(self, archive):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "api.oci.tar"
            path.write_bytes(archive)
            return verify_oci(path, MERGE)

    def test_exact_oci_manifest_and_arm64_source(self):
        archive, expected = candidate(directories=True)
        result = self.inspect(archive)
        self.assertEqual(result["image_digest"], expected)
        self.assertEqual(result["arm64_digest"], expected)

    def test_wrong_merge_label_architecture_and_blob_are_rejected(self):
        for kwargs in (
            {"source": "a" * 40},
            {"architecture": "amd64"},
            {"tamper": True},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.inspect(candidate(**kwargs)[0])


if __name__ == "__main__":
    unittest.main()
