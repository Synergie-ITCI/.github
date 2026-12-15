"""Bind the scoped RoadSense build role and workflow to one approved pair."""

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DATABASE = "5f26e3081b65b095389eeaeeb1871e27c001928138a71e1363a976a402731512"
MORTH_DATABASE = "8e9e74fa6c8a1008056c94234e519fb9c24b979eb13d8475080b0d67bc1f2fc6"
POLICY = "b864c6166a4bbc0abf751ee0e126194712f7609b246370a603ae40cf33d95a56"
MANIFEST = "86bead1e530031d45a686e4a6771a9af229e9507dd5ca9dbc055a96b66daf047"
INVENTORY = "3e3e61385f632a2a88a99cf146855e2f5f095eb72130345e1e7f624afe80f49e"
VERSION = "llxUjX.WIAcZoPCnuCoBuZ3OsAJnXiwk"
MORTH_VERSION = "IS5o9Ioe.bEcL2je1imaiuswUlw9h2.E"


class ScopedBuildTests(unittest.TestCase):
    def test_build_reads_only_the_two_approved_database_versions(self):
        policy = json.loads((ROOT / "iam/roadsense-build-policy.json").read_text())
        reads = [item for item in policy["Statement"] if item["Action"] == "s3:GetObjectVersion"]
        self.assertEqual({(item["Resource"].rsplit("/", 2)[-2],
                           item["Condition"]["StringEquals"]["s3:VersionId"])
                          for item in reads}, {(DATABASE, VERSION), (MORTH_DATABASE, MORTH_VERSION)})
        self.assertTrue(all(item["Effect"] == "Allow" and
                            item["Resource"].endswith("/road_safety_pilot.sqlite")
                            for item in reads))

    def test_build_checks_policy_inventory_and_database_before_image(self):
        workflow = (ROOT / ".github/workflows/roadsense-build-release.yml").read_text()
        for value in (DATABASE, MORTH_DATABASE, POLICY, MANIFEST, INVENTORY,
                      VERSION, MORTH_VERSION,
                      "2026-12-15-morth-2025-owner-approved-candidate-v1"):
            self.assertIn(value, workflow)
        self.assertIn("'231'", workflow)
        self.assertIn("'11'", workflow)
        self.assertLess(workflow.index("Validate publication policy before artifact access"),
                        workflow.index("Run complete historical regression suite"))
        self.assertLess(workflow.index("Run complete historical regression suite"),
                        workflow.index("Test exact candidate publication and Ask Data safeguards"))
        self.assertLess(workflow.index("Test exact candidate publication and Ask Data safeguards"),
                        workflow.index("Build and clean-load the exact linux/amd64 image"))

    def test_build_records_only_the_clean_loaded_configuration_id(self):
        workflow = (ROOT / ".github/workflows/roadsense-build-release.yml").read_text()
        steps = (
            "docker buildx build --platform linux/amd64 --provenance=false --load",
            "docker save \"$tag\" -o roadsense-image.tar",
            "tar -xOf roadsense-image.tar manifest.json",
            'config_id="sha256:${BASH_REMATCH[1]}"',
            'tar -xOf roadsense-image.tar "$config_path" | sha256sum',
            'docker image rm "$tag"',
            'docker load -i roadsense-image.tar',
            'test "$loaded_store_id" = "$build_store_id"',
            'printf \'%s\\n\' "$config_id" > image-id.txt',
            "Upload immutable image archive to versioned private S3",
        )
        positions = [workflow.index(step) for step in steps]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("'linux/amd64'", workflow)
        self.assertIn('"org.opencontainers.image.revision"', workflow)
        self.assertIn('"org.synergie.roadsense.database.sha256"', workflow)

    def test_build_oidc_trust_pins_immutable_v15_workflow(self):
        trust = json.loads((ROOT / "iam/roadsense-build-trust.json").read_text())
        self.assertEqual(
            trust["Statement"][0]["Condition"]["StringEquals"][
                "token.actions.githubusercontent.com:job_workflow_ref"],
            "Synergie-ITCI/.github/.github/workflows/roadsense-build-release.yml"
            "@refs/tags/roadsense-gate-d-v15",
        )


if __name__ == "__main__":
    unittest.main()
