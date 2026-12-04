"""The responsive release builds only its reviewed Admin source."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from candidate_images import RELEASES  # noqa: E402
from image_publication import kinds_for  # noqa: E402


class ResponsiveAdminCandidateBindingTests(unittest.TestCase):
    def test_exact_reviewed_merge_identity(self):
        self.assertEqual(
            RELEASES[1039],
            (
                "10c4563dfd72b8e0448409f19ddd28935d1db95d",
                "86741be9c9f7b6ab11e91f62188803357dede72e",
                "6201770cb73295c19c06e1ec7b590eb73f6a0acc",
                "pr-qa-v1-rc497",
                "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
            ),
        )

    def test_release_is_admin_only(self):
        self.assertEqual(kinds_for({"promotion_pr": 1039}), ("admin-web",))
        self.assertEqual(kinds_for({"promotion_pr": 1026}), ("api", "admin-web"))


if __name__ == "__main__":
    unittest.main()
