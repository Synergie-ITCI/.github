"""PR 1020 builds only the reviewed API tree from its exact squash merge."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from candidate_images import RELEASES, verify_release
from image_publication import kinds_for


class Pr1020ApiCandidateTests(unittest.TestCase):
    def setUp(self):
        self.head, self.base, self.merge, self.qa_release, self.qa_sha = RELEASES[1020]
        self.manifest = {
            "promotion_pr": 1020,
            "application": {"source_sha": self.head},
            "base_sha": self.base,
            "qa_evidence": {
                "policy_release": self.qa_release,
                "policy_sha": self.qa_sha,
            },
        }
        self.environment = {
            "GITHUB_RUN_ATTEMPT": "1",
            "CANDIDATE_ARTIFACT_NAME": f"fieldzilla-pr1020-candidate-images-{self.merge}",
        }

    def verify(self, *, parents, merge_tree="reviewed-tree"):
        def api(path):
            if path.endswith("/pulls/1020"):
                return {"merge_commit_sha": self.merge}
            if path.endswith(self.head):
                return {"tree": {"sha": "reviewed-tree"}}
            if path.endswith(self.merge):
                return {"tree": {"sha": merge_tree}, "parents": parents}
            raise AssertionError(path)

        with (
            patch("candidate_images.validate_request"),
            patch("candidate_images.verify_candidate_image_context", return_value={}),
            patch("candidate_images.verify_qa_policy_evidence", return_value={}),
            patch("candidate_images.verify_issued_windows"),
            patch("candidate_images.github_api", side_effect=api),
        ):
            verify_release(self.manifest, self.environment, "a" * 40)

    def test_exact_squash_merge_is_api_only(self):
        self.assertEqual(kinds_for(self.manifest), ("api",))
        self.verify(parents=[{"sha": self.base}])

    def test_wrong_parent_or_tree_is_denied(self):
        for parents, tree in (
            ([{"sha": "0" * 40}], "reviewed-tree"),
            ([{"sha": self.base}, {"sha": self.head}], "reviewed-tree"),
            ([{"sha": self.base}], "different-tree"),
        ):
            with self.subTest(parents=parents, tree=tree):
                with self.assertRaisesRegex(ValueError, "Merge tree differs"):
                    self.verify(parents=parents, merge_tree=tree)


if __name__ == "__main__":
    unittest.main()
