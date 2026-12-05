"""PR-QA accepts the central release caller only byte for byte, pinned to its own commit."""

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pr-qa"))
import pr_qa as engine  # noqa: E402

PATH = ".github/workflows/deploy.yml"
TEMPLATE = ROOT / "examples" / "synergie-release-saksham-caller.yml"
ADMIN_PATH = ".github/workflows/fieldzilla-admin-release.yml"
API_PATH = ".github/workflows/fieldzilla-api-release.yml"


class SynergieReleaseCallerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name)
        (self.repo / PATH).parent.mkdir(parents=True)
        self.commit = engine.run_git(ROOT, ["rev-parse", "HEAD"]).strip()
        self.text = TEMPLATE.read_text(encoding="utf-8").replace("<commit>", self.commit)

    def classify(self, text, repository="Synergie-ITCI/saksham", path=PATH):
        (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
        (self.repo / path).write_text(text, encoding="utf-8")
        ctx = SimpleNamespace(repo=self.repo, config={}, policy={},
                              event={"repository": {"full_name": repository}})
        with mock.patch.object(engine, "is_approved_deployment_sensitive_asset", return_value=False):
            return engine.synergie_release_caller_details(ctx, path, text)

    def test_exact_caller_is_accepted(self):
        self.assertTrue(self.classify(self.text))

    def test_anything_else_is_refused(self):
        other_commit = self.text.replace(self.commit, "0" * 40)
        for text in (
            other_commit,
            self.text.replace(f"@{self.commit}", "@main"),
            self.text.replace("[staging]", "[staging, main]"),
            self.text.replace("authorization: ${{ inputs.authorization }}", "authorization: preset"),
            self.text.replace("id-token: write", "id-token: write\n  packages: write"),
            self.text + "\n  extra:\n    runs-on: self-hosted\n    steps:\n      - run: ssh host\n",
        ):
            with self.subTest(text=text[-60:]):
                self.assertFalse(self.classify(text))
        self.assertFalse(self.classify(self.text, repository="Synergie-ITCI/scholarships"))
        self.assertFalse(self.classify(self.text, path=".github/workflows/other.yml"))

    def test_unknown_engine_commit_fails_closed(self):
        with mock.patch.object(engine, "run_git", return_value=""):
            self.assertFalse(self.classify(self.text.replace(self.commit, "")))

    def test_component_callers_are_exact_and_isolated(self):
        repository = "Synergie-ITCI/programme-management-platform"
        for path, template in ((ADMIN_PATH, "synergie-release-fieldzilla-admin-caller.yml"),
                               (API_PATH, "synergie-release-fieldzilla-api-caller.yml")):
            with self.subTest(path=path):
                text = (ROOT / "examples" / template).read_text().replace("<commit>", self.commit)
                self.assertIn("  contents: write\n", text)
                self.assertIn("  pull-requests: write\n", text)
                self.assertFalse(self.classify(text.replace("  contents: write\n", "  contents: read\n"),
                                               repository=repository, path=path))
                self.assertTrue(self.classify(text, repository=repository, path=path))
                self.assertFalse(self.classify(text.replace(self.commit, "0" * 40),
                                               repository=repository, path=path))
                self.assertFalse(self.classify(text.replace("authorization: ${{ inputs.authorization }}",
                                                           "authorization: preset"),
                                               repository=repository, path=path))
                other = API_PATH if path == ADMIN_PATH else ADMIN_PATH
                self.assertFalse(self.classify(text, repository=repository, path=other))
        self.assertFalse(self.classify(self.text, repository=repository, path=PATH))


if __name__ == "__main__":
    unittest.main()
