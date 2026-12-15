"""Bind the corrected RoadSense build workflow to its protected v14 tag."""

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class RoadSenseV14ReleaseRegistrationTests(unittest.TestCase):
    def test_exact_tag_and_narrow_build_scope(self):
        releases = json.loads((ROOT / "policy/framework-releases.json").read_text())["gate_d_workflow_releases"]
        self.assertEqual(releases["roadsense-gate-d-v14"], {
            "commit": "e385c83301d8f4a9bb0eeeeec59711ae93c74931",
            "tag_object": "795f7a98a8761423071317cf431cc038f703c755",
            "ruleset_id": 25809829,
            "ruleset_updated_at": "2026-12-15T18:30:34.134+05:30",
            "bypass_actors": [],
            "workflows": ["roadsense-build-release.yml"],
        })


if __name__ == "__main__":
    unittest.main()
