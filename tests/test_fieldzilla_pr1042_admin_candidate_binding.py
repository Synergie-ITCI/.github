"""The Owner v3 font release builds only its reviewed Admin source."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from candidate_images import RELEASES  # noqa: E402
from image_publication import kinds_for  # noqa: E402


class OwnerV3FontCandidateBindingTests(unittest.TestCase):
    def test_exact_reviewed_merge_identity(self):
        self.assertEqual(
            RELEASES[1042],
            (
                "330501a3d1a7b4fc79f7716450a1ffa34ab4b5e8",
                "6201770cb73295c19c06e1ec7b590eb73f6a0acc",
                "9179030ddfb34de96dc47709a0f7cba34c51d7c3",
                "pr-qa-v1-rc497",
                "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
            ),
        )

    def test_release_is_admin_only(self):
        self.assertEqual(kinds_for({"promotion_pr": 1042}), ("admin-web",))
        self.assertEqual(kinds_for({"promotion_pr": 1026}), ("api", "admin-web"))


if __name__ == "__main__":
    unittest.main()
