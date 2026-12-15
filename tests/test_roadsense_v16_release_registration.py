"""Bind the corrected SSM decode workflow to the protected v16 release."""

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class RoadSenseV16ReleaseRegistrationTests(unittest.TestCase):
    def test_exact_tag_and_narrow_deployment_scope(self):
        releases = json.loads((ROOT / "policy/framework-releases.json").read_text())["gate_d_workflow_releases"]
        self.assertEqual(releases["roadsense-gate-d-v16"], {
            "commit": "053cb259b56891340312623d0f93d669cf3be602",
            "tag_object": "7ff20d2fbb9eb2b20b6db127323e2bfcc818231d",
            "ruleset_id": 25809829,
            "ruleset_updated_at": "2026-12-15T23:08:02.112+05:30",
            "bypass_actors": [],
            "workflows": ["roadsense-controlled-release.yml"],
        })

    def test_complete_protected_ruleset_scope_has_one_live_timestamp(self):
        releases = json.loads((ROOT / "policy/framework-releases.json").read_text())["gate_d_workflow_releases"]
        scoped = {name: entry for name, entry in releases.items()
                  if entry.get("ruleset_id") == 25809829}
        self.assertEqual(set(scoped), {f"roadsense-gate-d-v{number}" for number in range(8, 17)})
        self.assertEqual({entry["ruleset_updated_at"] for entry in scoped.values()},
                         {"2026-12-15T23:08:02.112+05:30"})
        self.assertTrue(all(entry["bypass_actors"] == [] for entry in scoped.values()))


if __name__ == "__main__":
    unittest.main()
