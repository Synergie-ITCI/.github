"""The engine is independent of language, framework, database, hosting and agent."""

import hashlib
import json
import re
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_release_run as base  # noqa: E402
from test_release_run import REPOSITORY, ROOT, run, signed  # noqa: E402
import release_override as authority  # noqa: E402


class MemoryTarget:
    """A static site with no server, no database and no cloud: an artifact store and a pointer."""

    def __init__(self, live):
        self.current, self.stored, self.broken = live, {}, False
        self.migrations, self.destructive, self.hold, self.label = [], False, False, ""
        self.report, self.backup_object = "", "none: the application holds no state"

    def preflight(self):
        pass

    def live(self):
        return self.current

    def store(self, sha, digest, path):
        self.stored[sha] = Path(path).read_bytes()

    def fetch(self, sha, digest):
        if hashlib.sha256(self.stored[sha]).hexdigest() != digest:
            raise RuntimeError("artifact differs")

    def applied(self):
        return set()

    def backup(self):
        return True

    def install(self, sha, digest):
        self.current = sha

    def healthy(self):
        return not (self.broken and self.current != self.previous)

    def restore(self, sha):
        self.current = sha


STATIC = types.SimpleNamespace(data_changes=lambda repo, old, new: ([], []),
                               dependencies_changed=lambda repo, old, new: False)


class IndependenceTests(unittest.TestCase):
    commit, quiet = base.ReleaseTests.commit, base.ReleaseTests.quiet

    def setUp(self):
        base.ReleaseTests.setUp(self)
        self.site = MemoryTarget(self.old)

    def release(self, files):
        sha = self.commit(files, "staging")
        base.sh(self.runner, "fetch", "-q", "origin")
        self.quiet(run.stage, self.api, self.runner, self.site, STATIC, sha)
        digest = self.api.deployments[-1]["payload"]["candidate"]["artifact_sha256"]
        self.api.tick()
        value = signed(self.owner, authority.approval_document(REPOSITORY, sha, digest, False, self.api.clock))
        env = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_RUN_ID": "9", "AUTHORIZATION_INPUT": value,
               "GITHUB_REPOSITORY": REPOSITORY}
        return sha, env

    def produce(self, env):
        return self.quiet(run.produce, self.api, self.runner, self.site, STATIC, env, now=self.api.clock)

    def test_a_static_site_releases_through_the_same_engine(self):
        sha, env = self.release({"index.html": "v2"})
        self.site.current = self.old  # production is a separate pointer
        self.assertEqual(self.produce(env), "deployed")
        self.assertEqual(self.site.current, sha)

    def test_and_rolls_back_through_the_same_engine(self):
        sha, env = self.release({"index.html": "v2"})
        self.site.current, self.site.previous, self.site.broken = self.old, self.old, True
        self.assertEqual(self.produce(env), "rolled_back")
        self.assertEqual(self.site.current, self.old)

    def test_shared_code_names_no_application_or_technology(self):
        shared = ["tools/release_run.py", "tools/release_gate.py", "tools/release_override.py",
                  ".github/workflows/synergie-release.yml"]
        words = re.compile(r"(?i)saksham|php|mysql|composer|apache|fpm|django|node\.js|\.sql\b|ssm_document|managed_node")
        for name in shared:
            with self.subTest(name):
                self.assertEqual(words.findall((ROOT / name).read_text()), [])

    def test_no_decision_depends_on_which_agent_or_account_acts(self):
        for name in ("tools/release_run.py", "tools/release_gate.py", ".github/workflows/synergie-release.yml"):
            text = (ROOT / name).read_text()
            self.assertEqual(re.findall(r"(?i)github\.(triggering_)?actor|SaurabhVerma|claude|codex", text), [], name)

    def test_only_registered_applications_run(self):
        registry = json.loads((ROOT / "policy" / "release-applications.json").read_text())
        self.assertIn(REPOSITORY, registry)
        self.assertEqual(run.application(REPOSITORY, "saksham")["target"], "ssm-host")
        self.assertEqual(run.application("Synergie-ITCI/programme-management-platform",
                                         "fieldzilla-admin")["target"], "ecs")
        self.assertEqual(run.application("Synergie-ITCI/programme-management-platform",
                                         "fieldzilla-api")["target"], "ecs")
        for repository, name in (("Synergie-ITCI/other", None), (REPOSITORY, "other")):
            with self.assertRaises(run.Refused):
                run.application(repository, name)


if __name__ == "__main__":
    unittest.main()
