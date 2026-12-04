"""The performance release builds only its exact reviewed API and Admin merge."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from candidate_images import RELEASES  # noqa: E402
from image_publication import kinds_for  # noqa: E402


class PerformanceCandidateBindingTests(unittest.TestCase):
    def test_exact_reviewed_merge_identity(self):
        self.assertEqual(
            RELEASES[1051],
            (
                "e930f84ef0078053e25fd00f510446259b3ab05d",
                "ce7bc228d36127cdf3f9a1e53d39e598a6652d42",
                "02752949250793224bb60d4d56342be91e5b1fee",
                "pr-qa-v1-rc497",
                "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
            ),
        )

    def test_release_builds_api_and_admin(self):
        self.assertEqual(kinds_for({"promotion_pr": 1051}), ("api", "admin-web"))


if __name__ == "__main__":
    unittest.main()
