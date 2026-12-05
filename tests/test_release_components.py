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


class Components(unittest.TestCase):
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
