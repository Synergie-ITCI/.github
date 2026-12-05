"""Executive Override: only the owner's signature, only the named release."""

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_release_run as base  # noqa: E402  (a module, so its tests are not collected twice)
from test_release_run import run  # noqa: E402
import release_override as override  # noqa: E402

REPOSITORY = "Synergie-ITCI/saksham"


def keypair(directory, name, passphrase=""):
    key = Path(directory) / name
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", passphrase, "-f", str(key)], check=True)
    return key


def signed(key, document):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "o.json"
        path.write_text(document)
        subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(key), "-n", override.NAMESPACE, str(path)],
                       check=True, capture_output=True)
        return override.pack(document, Path(f"{path}.sig").read_text())


class Keys:
    def make_keys(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.keys = Path(temp.name)
        self.owner = keypair(self.keys, "owner")
        self.signers = self.keys / "signers"
        public = Path(f"{self.owner}.pub").read_text()
        self.signers.write_text(f'# test\nexecutive namespaces="{override.NAMESPACE}" {public}')

    def document(self, commit="a" * 40, artifact="b" * 64, rules=(), uses=1, hours=1, now=None):
        return override.request(REPOSITORY, commit, artifact, list(rules), uses, hours, "urgent fix", now)


class SignatureTests(Keys, unittest.TestCase):
    def setUp(self):
        self.make_keys()

    def refused(self, value, text, repository=REPOSITORY, signers=None, **kwargs):
        with self.assertRaisesRegex(override.Invalid, text):
            override.verify(value, repository, signers or self.signers, **kwargs)

    def test_owner_signature_is_accepted(self):
        value = signed(self.owner, self.document(rules=["required-checks"]))
        self.assertEqual(override.verify(value, REPOSITORY, self.signers)["rules"], ["required-checks"])

    def test_everything_else_is_refused(self):
        document = self.document()
        value = signed(self.owner, document)
        self.refused(signed(keypair(self.keys, "agent"), document), "not the owner")
        envelope = signed(self.owner, document)
        import base64
        parts = json.loads(base64.b64decode(envelope))
        self.refused(override.pack(parts["document"].replace("a" * 40, "c" * 40), parts["signature"]),
                     "not the owner")
        self.refused(value, "different repository", repository="Synergie-ITCI/other")
        self.refused(value, "expired", now=datetime.now(timezone.utc) + timedelta(hours=2))
        self.refused("not-base64", "not a signed override")
        empty = self.keys / "empty"
        empty.write_text("# none registered\n")
        self.refused(value, "no executive signing key", signers=empty)
        self.refused(signed(self.owner, document.replace('"uses": 1', '"uses": 99')), "uses")
        self.refused(signed(self.owner, document.replace('"rules": []', '"rules": ["everything"]')), "unknown rule")

    def test_the_registry_in_this_repository_accepts_nothing_until_a_key_is_added(self):
        if any(l.strip() and not l.startswith("#") for l in override.SIGNERS.read_text().splitlines()):
            self.skipTest("a key is registered")
        with self.assertRaisesRegex(override.Invalid, "no executive signing key"):
            override.verify(signed(self.owner, self.document()), REPOSITORY)

    def test_signing_refuses_an_unprotected_key(self):
        path = self.keys / "o.json"
        path.write_text(self.document())
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaisesRegex(override.Invalid, "passphrase"):
            override.sign(path, self.owner)


class OverrideReleaseTests(Keys, base.ReleaseTests):
    def setUp(self):
        base.ReleaseTests.setUp(self)
        self.make_keys()
        patcher = mock.patch.object(override, "SIGNERS", self.signers)
        patcher.start()
        self.addCleanup(patcher.stop)

    def submit(self, value):
        self.api.run_id += 1
        env = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_RUN_ID": str(self.api.run_id),
               "OVERRIDE_INPUT": value, "GITHUB_REPOSITORY": REPOSITORY}
        return self.quiet(run.produce, self.api, self.runner, self.hosts["production"], env)

    def value(self, sha, digest, **kwargs):
        return signed(self.owner, self.document(sha, digest, **kwargs))

    def test_retry_after_rollback_without_another_approval(self):
        sha, digest = self.stage({"index.php": "v2"})
        real = self.hosts["production"].healthy
        checks = iter([False])
        self.hosts["production"].healthy = lambda: next(checks, None) is None and real()
        self.assertEqual(self.approve(f"{sha}:{digest}"), "rolled_back")
        value = self.value(sha, digest)
        self.assertEqual(self.submit(value), "deployed")
        self.assertEqual(self.live(), sha)
        with self.assertRaisesRegex(run.Refused, "no uses left"):
            self.submit(value)
        records = [d for d in self.api.deployments if d["environment"] == "release-overrides"]
        self.assertEqual(records[0]["payload"]["override"]["commit"], sha)
        self.assertEqual(records[0]["payload"]["override"]["repository"], REPOSITORY)

    def test_failed_check_is_waived_only_when_named_and_backup_can_be_held(self):
        sha, digest = self.stage({"index.php": "v2"})
        self.api.check = "failure"
        with self.assertRaisesRegex(run.Refused, "required check"):
            self.submit(self.value(sha, digest))
        self.assertEqual(self.submit(self.value(sha, digest, rules=["required-checks", "retain-backup"])),
                         "deployed")
        self.assertEqual(len(list((self.store / "held" / "production").glob("*.sql.gz"))), 1)

    def test_emergency_release_of_a_commit_staging_found_unhealthy(self):
        with self.assertRaises(run.Refused):
            self.stage({"index.php": "v2", "broken": "x"})
        staged = [d for d in self.api.deployments if d["environment"] == "release-staging"][-1]
        sha, digest = staged["sha"], staged["payload"]["candidate"]["artifact_sha256"]
        with self.assertRaisesRegex(run.Refused, "no healthy staging"):
            self.submit(self.value(sha, digest))
        # Waiving staging does not waive verification: the broken release is rolled back.
        self.assertEqual(self.submit(self.value(sha, digest, rules=["staging"])), "rolled_back")
        self.assertEqual(self.live(), self.old)

    def test_override_for_one_artifact_does_not_cover_another(self):
        sha, digest = self.stage({"index.php": "v2"})
        with self.assertRaisesRegex(run.Refused, "commit and artifact"):
            self.submit(self.value(sha, "c" * 64))
        self.assertEqual(self.live(), self.old)


# Run the inherited release tests once, in their own module.
for name in dir(base.ReleaseTests):
    if name.startswith("test_"):
        setattr(OverrideReleaseTests, name, None)


if __name__ == "__main__":
    unittest.main()
