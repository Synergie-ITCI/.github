"""PR 1039 rollout is bound to the published Admin image and current services."""

import copy
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "fieldzilla-production"))
sys.path.insert(0, str(ROOT / "tests"))
import admin_only_rollout as admin  # noqa: E402
import admin_only_runner as runner  # noqa: E402
from test_fieldzilla_pr1026_deploy_binding import filter_admin_fixture  # noqa: E402


def responsive_fixture():
    manifest, snapshot, prior = filter_admin_fixture()
    manifest.update({
        "promotion_pr": 1039,
        "head_sha": admin.RESPONSIVE_HEAD,
        "source_sha": admin.RESPONSIVE_MERGE,
        "admin_digest": admin.RESPONSIVE_ADMIN_DIGEST,
        "prior_admin_digest": admin.RESPONSIVE_PRIOR_ADMIN_DIGEST,
        "prior_admin_task_definition": manifest["prior_admin_task_definition"].replace(":38", ":39"),
    })
    manifest["old_host"], manifest["new_host"] = manifest["new_host"], manifest["old_host"]
    manifest["api_host"] = manifest["old_host"]
    snapshot["services"][admin.ADMIN]["taskDefinition"] = manifest["prior_admin_task_definition"]
    snapshot["services"][admin.ADMIN]["deploymentConfiguration"] = {
        "minimumHealthyPercent": 100, "maximumPercent": 200,
        "deploymentCircuitBreaker": {"enable": True, "rollback": True},
    }
    snapshot["tasks"][admin.ADMIN]["taskDefinitionArn"] = manifest["prior_admin_task_definition"]
    snapshot["tasks"][admin.ADMIN]["containerInstanceArn"] = manifest["old_host"]
    snapshot["tasks"][admin.ADMIN]["containers"][0]["imageDigest"] = manifest["prior_admin_digest"]
    snapshot["admin_target_host"] = manifest["old_host"]
    snapshot["candidate_tag"] = manifest["source_sha"]
    snapshot["candidate_digest"] = manifest["admin_digest"]
    prior["taskDefinitionArn"] = manifest["prior_admin_task_definition"]
    prior["containerDefinitions"][0]["image"] = admin.ADMIN_REPOSITORY + "@" + manifest["prior_admin_digest"]
    return manifest, snapshot, prior


class ResponsiveAdminRolloutBindingTests(unittest.TestCase):
    def test_exact_release_and_unchanged_api_worker(self):
        manifest, snapshot, prior = responsive_fixture()
        admin.preflight(snapshot, manifest)
        request = admin.admin_task_request(prior, manifest)
        self.assertEqual(request["containerDefinitions"][0]["image"],
                         admin.ADMIN_REPOSITORY + "@" + admin.RESPONSIVE_ADMIN_DIGEST)
        wrong = copy.deepcopy(snapshot)
        wrong["services"][admin.API]["taskDefinition"] = wrong["services"][admin.API]["taskDefinition"].replace(":46", ":47")
        with self.assertRaises(admin.UnsafeRollout):
            admin.preflight(wrong, manifest)
        wrong = copy.deepcopy(snapshot)
        wrong["tasks"][admin.WORKER]["containerInstanceArn"] = manifest["old_host"]
        with self.assertRaises(admin.UnsafeRollout):
            admin.preflight(wrong, manifest)
        with self.assertRaises(admin.UnsafeRollout):
            admin.validate_manifest({**manifest, "prior_admin_digest": "sha256:" + "0" * 64})

    def test_exact_pr_source_and_checks(self):
        def github(path):
            if path.endswith("/pulls/1039"):
                return {"state": "closed", "merged": True,
                        "head": {"sha": admin.RESPONSIVE_HEAD},
                        "base": {"sha": runner.RESPONSIVE_BASE},
                        "merge_commit_sha": admin.RESPONSIVE_MERGE}
            if path.endswith("/git/commits/" + admin.RESPONSIVE_HEAD):
                return {"tree": {"sha": "same"}}
            if path.endswith("/git/commits/" + admin.RESPONSIVE_MERGE):
                return {"tree": {"sha": "same"}, "parents": [
                    {"sha": runner.RESPONSIVE_BASE}, {"sha": admin.RESPONSIVE_HEAD}]}
            return {"total_count": 2, "check_runs": [
                {"name": name, "head_sha": admin.RESPONSIVE_HEAD,
                 "status": "completed", "conclusion": "success", "id": index}
                for index, name in enumerate((
                    "Architecture Governance", "pr-qa / Pull Request Quality Assurance"), 1)
            ]}

        with patch.object(runner, "github_api", side_effect=github):
            runner.verify_source({"promotion_pr": 1039})

    def test_iam_changes_only_exact_release_registration_tags(self):
        old = json.loads((ROOT / "iam" / "fieldzilla-pr1026-admin-only-deploy-policy.json").read_text())
        new = json.loads((ROOT / "iam" / "fieldzilla-pr1039-admin-only-deploy-policy.json").read_text())
        old_registration = next(row for row in old["Statement"] if row["Sid"] == "RegisterOnlyExactAdminSource")
        new_registration = next(row for row in new["Statement"] if row["Sid"] == "RegisterOnlyExactAdminSource")
        old_tags = old_registration["Condition"]["StringEquals"]
        new_tags = new_registration["Condition"]["StringEquals"]
        self.assertEqual(new_tags["aws:RequestTag/source-sha"], admin.RESPONSIVE_MERGE)
        self.assertEqual(new_tags["aws:RequestTag/promotion-pr"], "1039")
        restored = copy.deepcopy(new)
        tags = next(row for row in restored["Statement"] if row["Sid"] == "RegisterOnlyExactAdminSource")["Condition"]["StringEquals"]
        tags.update(old_tags)
        self.assertEqual(restored, old)
        self.assertEqual(
            (ROOT / "iam" / "fieldzilla-pr1039-admin-only-deploy-trust.template.json").read_text(),
            (ROOT / "iam" / "fieldzilla-pr1026-admin-only-deploy-trust.template.json").read_text(),
        )


if __name__ == "__main__":
    unittest.main()
