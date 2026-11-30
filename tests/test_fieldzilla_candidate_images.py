"""Unpublished OCI candidate integrity and exact source binding."""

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
from candidate_images import BASE, HEAD, MERGE, QA_RELEASE, QA_SHA, OCI_IMAGE, digest, verify_oci, verify_release
from image_publication import SOURCE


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
    def test_builder_accepts_only_exact_pr913_review_and_merge(self):
        manifest = {
            "operation": "prepare", "scope": "production-images",
            "application": {"source_sha": HEAD}, "caller_sha": "b" * 40,
            "base_sha": BASE, "central_tag": "pr-qa-v1-rc459",
            "central_sha": "c" * 40, "promotion_pr": 913,
            "expires_at": "2026-11-30T12:00:00Z",
            "review_authorizations": {"baseline": "2a37d541-0d02-4aa4-a3fa-0f8c17beed22", "sql": "0b891788-b019-4508-8aef-b5f032499e71"},
            "qa_evidence": {"policy_release": QA_RELEASE, "policy_sha": QA_SHA,
                            "run_id": 1, "artifact_id": 1, "archive_sha256": "d" * 64},
            "recipes": {kind: {"path": "apps/" + kind + "/Dockerfile", "sha256": "e" * 64}
                        for kind in ("api", "admin-web")},
            "existing_images": {"api": None, "admin-web": None},
        }

        def api(path):
            if path.endswith("/pulls/913"):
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
