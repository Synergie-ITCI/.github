"""The MobileKids consumer resolves only to the protected rc405 release."""

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pr-qa"))
from release_pin import resolve_consumer_release

REPO = "Synergie-ITCI/mobilekids.synergieinsights.in"


class MobileKidsQaSelectionTests(unittest.TestCase):
    def test_exact_consumer_selection(self):
        manifest = json.loads((ROOT / "policy/framework-releases.json").read_text())
        with patch("release_pin.verify_bound_release") as verify:
            release, entry = resolve_consumer_release(
                manifest, REPO
            )
        selection = manifest["consumer_release_selection"]
        # Inherits the organisation default; a repository override would be a deliberate, reviewed exception.
        self.assertNotIn(REPO, selection["repositories"])
        self.assertEqual(release, selection["default"]["release"])
        self.assertEqual(entry, {"commit": selection["default"]["commit"]})
        verify.assert_called_once()
        self.assertEqual(verify.call_args.args[:2], (release, entry["commit"]))


if __name__ == "__main__":
    unittest.main()
