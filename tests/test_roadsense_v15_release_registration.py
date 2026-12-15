"""Bind the corrected archive config digest workflow to protected v15."""

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class RoadSenseV15ReleaseRegistrationTests(unittest.TestCase):
    def test_exact_tag_and_narrow_build_scope(self):
        releases = json.loads((ROOT / "policy/framework-releases.json").read_text())["gate_d_workflow_releases"]
        self.assertEqual(releases["roadsense-gate-d-v15"], {
            "commit": "2acd3338ad1f9b80cd2686dc0b5ba10a5cca68d9",
            "tag_object": "9c0d03ff13683e44c7feb7cfef425dc40a357ca3",
            "ruleset_id": 25809829,
            "ruleset_updated_at": "2026-12-15T23:08:02.112+05:30",
            "bypass_actors": [],
            "workflows": ["roadsense-build-release.yml"],
        })


if __name__ == "__main__":
    unittest.main()
