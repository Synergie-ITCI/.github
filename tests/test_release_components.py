"""Component releases cannot share approval or deployment records by accident."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import release_run  # noqa: E402
import release_approve  # noqa: E402
from types import SimpleNamespace


class Components(unittest.TestCase):
    def test_approval_reads_only_the_registered_component_tree(self):
        root, apps, target = "a" * 40, "b" * 40, "c" * 40
        responses = {
            "git/commits/" + "d" * 40: {"tree": {"sha": root}},
            "git/trees/" + root: {"tree": [{"path": "apps", "type": "tree", "sha": apps}]},
            "git/trees/" + apps: {"tree": [
                {"path": "admin-web", "type": "tree", "sha": target},
                {"path": "api", "type": "tree", "sha": "e" * 40}]},
        }
        api = mock.Mock()
        api.call.side_effect = responses.__getitem__
        self.assertEqual(release_approve.component_tree_api(api, "d" * 40, "admin"), target)
        with self.assertRaises(release_run.Refused):
            release_approve.component_tree_api(api, "d" * 40, "worker")

    def test_signed_approval_cannot_cross_component(self):
        registry = {"Synergie-ITCI/programme-management-platform": [
            {"application": "fieldzilla-admin", "environments": {
                "staging": "release-staging-fieldzilla-admin",
                "production": "release-production-fieldzilla-admin",
                "overrides": "release-overrides-fieldzilla-admin"}},
            {"application": "fieldzilla-api", "environments": {
                "staging": "release-staging-fieldzilla-api",
                "production": "release-production-fieldzilla-api",
                "overrides": "release-overrides-fieldzilla-api"}},
        ]}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "applications.json"
            path.write_text(json.dumps(registry))
            env = {"GITHUB_EVENT_NAME": "workflow_dispatch",
                   "GITHUB_REPOSITORY": "Synergie-ITCI/programme-management-platform",
                   "GITHUB_RUN_ID": "1", "APPLICATION": "fieldzilla-api",
                   "AUTHORIZATION_INPUT": "signed-placeholder"}
            signed = {"application": "fieldzilla-admin", "commit": "a" * 40,
                      "artifact_sha256": "b" * 64, "id": "test", "kind": "approval",
                      "issued_at": "2026-12-05T00:00:00Z", "rules": []}
            with mock.patch.object(release_run, "APPLICATIONS", path), mock.patch.object(
                    release_run.release_override, "verify", return_value=signed):
                with self.assertRaisesRegex(release_run.Refused, "does not name this component"):
                    release_run.authorization(None, env)

    def test_component_is_present_in_one_use_approval_document(self):
        from datetime import datetime, timezone
        document = release_run.release_override.approval_document(
            "Synergie-ITCI/programme-management-platform", "a" * 40, "b" * 64,
            False, now=datetime(2026, 12, 5, tzinfo=timezone.utc),
            application="fieldzilla-admin")
        self.assertEqual(json.loads(document)["application"], "fieldzilla-admin")

    def test_reviewed_component_merge_binds_exact_checked_tree(self):
        adapter = SimpleNamespace(COMPONENT="apps/admin-web")
        merge, parent, reviewed = "a" * 40, "b" * 40, "c" * 40
        def git(_repo, *args):
            if args[:3] == ("rev-list", "--parents", "-n"):
                return f"{merge} {parent} {reviewed}\n".encode()
            if args[:1] == ("rev-parse",):
                return ("d" * 40 + "\n").encode()
            raise AssertionError(args)
        with mock.patch.object(release_run, "git", side_effect=git):
            self.assertEqual(release_run.reviewed_head(adapter, Path("."), merge), reviewed)
        with mock.patch.object(release_run, "git", side_effect=[
            f"{merge} {parent} {reviewed}\n".encode(),
            ("d" * 40 + "\n").encode(),
            ("e" * 40 + "\n").encode(),
        ]):
            with self.assertRaisesRegex(release_run.Refused, "differs from the checked PR head"):
                release_run.reviewed_head(adapter, Path("."), merge)

    def test_component_source_rejects_unreviewed_single_parent_commit(self):
        adapter = SimpleNamespace(COMPONENT="apps/admin-web")
        with mock.patch.object(release_run, "git", return_value=("a" * 40 + " " + "b" * 40).encode()):
            with self.assertRaisesRegex(release_run.Refused, "two-parent merge"):
                release_run.reviewed_head(adapter, Path("."), "a" * 40)

    def test_registration_is_exact_and_saksham_remains_compatible(self):
        registry = {
            "Synergie-ITCI/saksham": {"application": "saksham", "adapter": "saksham"},
            "Synergie-ITCI/programme-management-platform": [
                {"application": "fieldzilla-admin", "adapter": "fieldzilla_admin", "environments":
                 {"staging": "release-staging-fieldzilla-admin", "production": "release-production-fieldzilla-admin",
                  "overrides": "release-overrides-fieldzilla-admin"}},
                {"application": "fieldzilla-api", "adapter": "fieldzilla_api", "environments":
                 {"staging": "release-staging-fieldzilla-api", "production": "release-production-fieldzilla-api",
                  "overrides": "release-overrides-fieldzilla-api"}},
            ],
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "applications.json"
            path.write_text(json.dumps(registry))
            with mock.patch.object(release_run, "APPLICATIONS", path):
                self.assertEqual(release_run.application("Synergie-ITCI/saksham", "saksham")["adapter"],
                                 "saksham")
                self.assertEqual(release_run.application("Synergie-ITCI/programme-management-platform",
                                                         "fieldzilla-api")["adapter"], "fieldzilla_api")
                with self.assertRaises(release_run.Refused):
                    release_run.application("Synergie-ITCI/programme-management-platform", "fieldzilla-worker")
                with self.assertRaises(release_run.Refused):
                    release_run.application("Synergie-ITCI/programme-management-platform")

    def test_component_environments_are_distinct(self):
        admin = {"environments": {"staging": "release-staging-fieldzilla-admin",
                                  "production": "release-production-fieldzilla-admin",
                                  "overrides": "release-overrides-fieldzilla-admin"}}
        api = {"environments": {"staging": "release-staging-fieldzilla-api",
                                "production": "release-production-fieldzilla-api",
                                "overrides": "release-overrides-fieldzilla-api"}}
        self.assertTrue(set(release_run.deployment_environments(admin)).isdisjoint(
            release_run.deployment_environments(api)))
        self.assertEqual(release_run.deployment_environments({}),
                         (release_run.STAGING_ENV, release_run.PRODUCTION_ENV,
                          release_run.OVERRIDE_ENV))
        with self.assertRaises(release_run.Refused):
            release_run.deployment_environments({"environments": {
                "staging": "release-staging-fieldzilla-api",
                "production": "release-staging-fieldzilla-api",
                "overrides": "release-overrides-fieldzilla-api"}})


if __name__ == "__main__":
    unittest.main()
