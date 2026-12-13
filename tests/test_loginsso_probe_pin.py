"""The rehearsal probe LoginSSO commits is pinned to the reviewed bytes."""

import sys
from pathlib import Path
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "tools" / "adapters")]
import loginsso  # noqa: E402


class LoginssoProbePinTests(TestCase):
    def test_probe_digest_is_the_reviewed_file(self):
        self.assertEqual(loginsso.REHEARSAL_FILES["probe.php"],
                         "4901cde2847bfcbb49f368ba3df024a69454bfccd2d61d8f458d8c6c07656984")
