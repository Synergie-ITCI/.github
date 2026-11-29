"""Unpublished OCI candidate integrity and exact source binding."""

import io
import json
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))
from candidate_images import MERGE, OCI_IMAGE, digest, verify_oci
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
