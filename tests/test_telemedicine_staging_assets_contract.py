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
                         head_ref=contract.PROMOTION_HEAD_REF, head_sha="1" * 40,
                         changed_files=list(contract.PROMOTION_FILES),
                         file_digests=dict(contract.PROMOTION_FILES))
        self.assertEqual(contract.verify(**promotion), [])
        promotion["base_sha"] = "2" * 40
        self.assertTrue(contract.verify(**promotion))

    def test_exact_one_file_staging_correction_only(self):
        correction = self.source()
        correction.update(pr_number=contract.CORRECTION_PR,
                          base_sha=contract.CORRECTION_BASE_SHA,
                          head_ref=contract.CORRECTION_HEAD_REF,
                          head_sha=contract.CORRECTION_HEAD_SHA,
                          changed_files=list(contract.CORRECTION_FILES),
                          file_digests=dict(contract.CORRECTION_FILES))
        self.assertEqual(contract.verify(**correction), [])
        for key, value in (("head_sha", "0" * 40), ("base_sha", "0" * 40),
                           ("repository", "Synergie-ITCI/other-application"),
                           ("staging_workflow_safe", False)):
            with self.subTest(key=key):
                self.assertTrue(contract.verify(**dict(correction, **{key: value})))
        altered = dict(correction, file_digests={contract.WORKFLOW: "0" * 64})
        self.assertTrue(contract.verify(**altered))
        altered = dict(correction, changed_files=[contract.WORKFLOW, ".github/workflows/production-deploy.yml"])
        self.assertTrue(contract.verify(**altered))

    def test_promotion_rejects_altered_assets_and_production_workflow(self):
        promotion = self.source()
        promotion.update(pr_number=contract.PROMOTION_PR, base_ref=contract.PROMOTION_BASE_REF,
                         base_sha=contract.PROMOTION_BASE_SHA,
                         head_ref=contract.PROMOTION_HEAD_REF, head_sha="1" * 40,
                         changed_files=list(contract.PROMOTION_FILES),
                         file_digests=dict(contract.PROMOTION_FILES))
        altered = dict(promotion, file_digests=dict(promotion["file_digests"]))
        altered["file_digests"][contract.WORKFLOW] = "0" * 64
        self.assertTrue(contract.verify(**altered))
        altered = dict(promotion, changed_files=promotion["changed_files"] +
                       [".github/workflows/production-deploy.yml"])
        self.assertTrue(contract.verify(**altered))
        self.assertTrue(contract.verify(**dict(promotion, pr_number=92)))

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

    def test_deployment_gate_accepts_only_reviewed_correction_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workflow = root / contract.WORKFLOW
            workflow.parent.mkdir(parents=True)
            workflow.write_text("on:\n  push:\n    branches:\n      - staging\n"
                                "jobs:\n  stage:\n    environment: staging\n")
            ctx = SimpleNamespace(
                repo=root, policy={}, config={}, base_ref=contract.SOURCE_BASE_REF,
                head_ref=contract.CORRECTION_HEAD_REF,
                changed_files=[contract.WORKFLOW],
                event={"pull_request": {"number": contract.CORRECTION_PR,
                                        "base": {"sha": contract.CORRECTION_BASE_SHA},
                                        "head": {"sha": contract.CORRECTION_HEAD_SHA}}},
            )
            with (mock.patch.object(engine, "resolve_repository_name", return_value=contract.REPOSITORY),
                  mock.patch.object(engine, "baseline_active", return_value=False),
                  mock.patch.object(engine, "tree_file_sha256", return_value=contract.CORRECTION_FILES[contract.WORKFLOW])):
                self.assertEqual(engine.gate_deployment_safety(ctx, {})[0].status, "WARNING")


if __name__ == "__main__":
    unittest.main()
