"""Narrow regression coverage for the reviewed Telemedicine staging assets."""

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pr-qa"))

import pr_qa as engine
import telemedicine_staging_assets_contract as contract


class TelemedicineStagingAssetContractTests(unittest.TestCase):
    def source(self):
        return dict(
            repository=contract.REPOSITORY,
            pr_number=contract.SOURCE_PR,
            base_ref=contract.SOURCE_BASE_REF,
            base_sha=contract.SOURCE_BASE_SHA,
            head_ref=contract.SOURCE_HEAD_REF,
            head_sha=contract.SOURCE_HEAD_SHA,
            changed_files=list(contract.REVIEWED_FILES),
            file_digests=dict(contract.REVIEWED_FILES),
            staging_workflow_safe=True,
        )

    def test_only_exact_reviewed_source_passes(self):
        self.assertEqual(contract.verify(**self.source()), [])
        for path in contract.REVIEWED_FILES:
            with self.subTest(path=path):
                changed = self.source()
                changed["file_digests"][path] = "0" * 64
                self.assertTrue(contract.verify(**changed))

    def test_production_workflow_and_unrelated_repository_fail(self):
        changed = self.source()
        changed["changed_files"].append(".github/workflows/production-deploy.yml")
        changed["file_digests"][".github/workflows/production-deploy.yml"] = "0" * 64
        self.assertTrue(contract.verify(**changed))
        changed = self.source()
        changed["repository"] = "Synergie-ITCI/other-application"
        self.assertTrue(contract.verify(**changed))

    def test_changed_head_base_or_workflow_shape_fails(self):
        for key, value in (("head_sha", "0" * 40), ("base_sha", "0" * 40),
                           ("staging_workflow_safe", False)):
            with self.subTest(key=key):
                changed = self.source()
                changed[key] = value
                self.assertTrue(contract.verify(**changed))

    def test_exact_development_to_staging_promotion_only(self):
        promotion = self.source()
        promotion.update(pr_number=contract.PROMOTION_PR, base_ref=contract.PROMOTION_BASE_REF,
                         base_sha=contract.PROMOTION_BASE_SHA,
                         head_ref=contract.PROMOTION_HEAD_REF, head_sha=contract.PROMOTION_HEAD_SHA,
                         direct_changed_files=list(contract.REVIEWED_FILES),
                         direct_file_digests=dict(contract.REVIEWED_FILES),
                         merge_tree_matches_head=True)
        # The three-dot PR view includes historical paths, but the merge changes
        # only the 13 reviewed current-tree paths.
        promotion["changed_files"].append(".github/workflows/production-deploy.yml")
        promotion["file_digests"][".github/workflows/production-deploy.yml"] = "0" * 64
        self.assertEqual(contract.verify(**promotion), [])
        for key, value in (("base_sha", "2" * 40), ("head_sha", "3" * 40),
                           ("pr_number", 92), ("merge_tree_matches_head", False)):
            with self.subTest(key=key):
                changed = dict(promotion, **{key: value})
                self.assertTrue(contract.verify(**changed))
        changed = dict(promotion, direct_file_digests=dict(promotion["direct_file_digests"]))
        changed["direct_file_digests"][contract.WORKFLOW] = "0" * 64
        self.assertTrue(contract.verify(**changed))
        changed = dict(promotion, direct_changed_files=promotion["direct_changed_files"] +
                       [".github/workflows/production-deploy.yml"])
        self.assertTrue(contract.verify(**changed))
        changed = dict(promotion, repository="Synergie-ITCI/other-application")
        self.assertTrue(contract.verify(**changed))

    def test_deployment_gate_keeps_other_repositories_on_existing_path(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workflow = root / contract.WORKFLOW
            workflow.parent.mkdir(parents=True)
            workflow.write_text("on:\n  push:\n    branches:\n      - staging\n"
                                "jobs:\n  stage:\n    environment: staging\n")
            for path in contract.REVIEWED_FILES:
                file = root / path
                file.parent.mkdir(parents=True, exist_ok=True)
                if path != contract.WORKFLOW:
                    file.write_text("reviewed fixture\n")
            source = self.source()
            ctx = SimpleNamespace(
                repo=root, policy={}, config={}, base_ref=source["base_ref"], head_ref=source["head_ref"],
                changed_files=source["changed_files"],
                event={"pull_request": {"number": source["pr_number"],
                                        "base": {"sha": source["base_sha"]},
                                        "head": {"sha": source["head_sha"]}}},
            )
            with (mock.patch.object(engine, "resolve_repository_name", return_value=contract.REPOSITORY),
                  mock.patch.object(engine, "baseline_active", return_value=False),
                  mock.patch.object(engine, "tree_file_sha256", side_effect=lambda repo, head, path: contract.REVIEWED_FILES.get(path, "0" * 64))):
                result = engine.gate_deployment_safety(ctx, {})[0]
                self.assertEqual(result.status, "WARNING", result)
                ctx.changed_files = source["changed_files"] + [".github/workflows/production-deploy.yml"]
                (root / ".github/workflows/production-deploy.yml").write_text(
                    "on:\n  push:\n    branches: [main]\n"
                    "jobs:\n  deploy:\n    steps:\n      - run: aws ssm send-command\n"
                )
                result = engine.gate_deployment_safety(ctx, {})[0]
                self.assertEqual(result.status, "FAIL")
            ctx.changed_files = [".github/workflows/production-deploy.yml"]
            with (mock.patch.object(engine, "resolve_repository_name", return_value="Synergie-ITCI/other-application"),
                  mock.patch.object(engine, "baseline_active", return_value=False)):
                result = engine.gate_deployment_safety(ctx, {})[0]
                self.assertEqual(result.status, "FAIL")

    def test_deployment_gate_uses_verified_promotion_result_tree(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for path in contract.REVIEWED_FILES:
                file = root / path
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text("reviewed fixture\n")
            (root / contract.WORKFLOW).write_text(
                "on:\n  push:\n    branches:\n      - staging\n"
                "jobs:\n  stage:\n    environment: staging\n"
            )
            historical = ".github/workflows/production-deploy.yml"
            (root / historical).write_text("historical fixture\n")
            ctx = SimpleNamespace(
                repo=root, policy={}, config={}, base_ref=contract.PROMOTION_BASE_REF,
                head_ref=contract.PROMOTION_HEAD_REF,
                changed_files=list(contract.REVIEWED_FILES) + [historical],
                event={"pull_request": {"number": contract.PROMOTION_PR,
                                        "base": {"sha": contract.PROMOTION_BASE_SHA},
                                        "head": {"sha": contract.PROMOTION_HEAD_SHA}}},
            )
            scope = (list(contract.REVIEWED_FILES), dict(contract.REVIEWED_FILES), True)
            with (mock.patch.object(engine, "resolve_repository_name", return_value=contract.REPOSITORY),
                  mock.patch.object(engine, "baseline_active", return_value=False),
                  mock.patch.object(engine, "tree_file_sha256", side_effect=lambda repo, head, path: contract.REVIEWED_FILES.get(path, "0" * 64)),
                  mock.patch.object(engine, "telemedicine_promotion_tip_scope", return_value=scope)):
                result = engine.gate_deployment_safety(ctx, {})[0]
                self.assertEqual(result.status, "WARNING", result)
            altered = (scope[0] + [historical], scope[1], True)
            with (mock.patch.object(engine, "resolve_repository_name", return_value=contract.REPOSITORY),
                  mock.patch.object(engine, "baseline_active", return_value=False),
                  mock.patch.object(engine, "tree_file_sha256", side_effect=lambda repo, head, path: contract.REVIEWED_FILES.get(path, "0" * 64)),
                  mock.patch.object(engine, "telemedicine_promotion_tip_scope", return_value=altered)):
                self.assertEqual(engine.gate_deployment_safety(ctx, {})[0].status, "FAIL")


if __name__ == "__main__":
    unittest.main()
