"""Bind the registered RoadSense v13 release to reviewed immutable provenance."""

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class RoadSenseV13ReleaseRegistrationTests(unittest.TestCase):
    def test_exact_annotated_tag_and_protection(self):
        manifest = json.loads((ROOT / "policy/framework-releases.json").read_text())
        releases = manifest["gate_d_workflow_releases"]
        entry = releases["roadsense-gate-d-v13"]
        self.assertEqual(entry, {
            "commit": "ba1a1fff6cab742001a94fc111728c92d0eee822",
            "tag_object": "4533acd714745210ac13ca1a8024d542d57771db",
            "ruleset_id": 25809829,
            "ruleset_updated_at": "2026-12-15T19:33:15.598+05:30",
            "bypass_actors": [],
            "workflows": ["roadsense-build-release.yml", "roadsense-controlled-release.yml"],
        })
        for number in range(8, 16):
            self.assertEqual(releases[f"roadsense-gate-d-v{number}"]["ruleset_updated_at"],
                             entry["ruleset_updated_at"])


if __name__ == "__main__":
    unittest.main()
