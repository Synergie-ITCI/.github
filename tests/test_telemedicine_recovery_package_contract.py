"""Fail-closed scope for one reviewed recovery publication PR."""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pr-qa'))
import pr_qa as engine
import telemedicine_recovery_package_contract as contract


class TelemedicineRecoveryPackageContractTests(unittest.TestCase):
    def source(self):
        return dict(repository=contract.REPOSITORY, pr_number=contract.SOURCE_PR,
                    base_ref=contract.SOURCE_BASE_REF, base_sha=contract.SOURCE_BASE_SHA,
                    head_ref=contract.SOURCE_HEAD_REF, head_sha=contract.SOURCE_HEAD_SHA,
                    changed_files=list(contract.REVIEWED_FILES),
                    file_digests=dict(contract.REVIEWED_FILES))

    def test_exact_reviewed_pr_passes_and_altered_assets_fail(self):
        self.assertEqual(contract.verify(**self.source()), [])
        for path in contract.REVIEWED_FILES:
            with self.subTest(path=path):
                changed = self.source()
                changed['file_digests'][path] = '0' * 64
                self.assertTrue(contract.verify(**changed))

    def test_exact_tooling_only_main_pr_passes_without_release_authority(self):
        tooling = self.source()
        tooling.update(pr_number=contract.TOOLING_PR, base_ref=contract.TOOLING_BASE_REF,
                       base_sha=contract.TOOLING_BASE_SHA, head_ref=contract.TOOLING_HEAD_REF,
                       head_sha=contract.TOOLING_HEAD_SHA)
        self.assertEqual(contract.verify(**tooling), [])
        self.assertTrue(contract.verify(**dict(tooling, head_sha='0' * 40)))
        self.assertTrue(contract.verify(**dict(tooling, changed_files=tooling['changed_files'] +
                                               ['database/migrations/2026_12_18_000001_soft_delete_selected_products.php'])))

    def test_extra_production_workflow_or_other_repo_fails(self):
        for path in ('.github/workflows/production-deploy.yml',
                     '.github/workflows/unreviewed-publisher.yml'):
            changed = self.source()
            changed['changed_files'].append(path)
            changed['file_digests'][path] = '0' * 64
            self.assertTrue(contract.verify(**changed))
        changed = self.source()
        changed['repository'] = 'Synergie-ITCI/other-repo'
        self.assertTrue(contract.verify(**changed))

    def test_changed_head_or_base_fails(self):
        for key in ('head_sha', 'base_sha', 'head_ref'):
            changed = self.source()
            changed[key] = '0' * 40
            self.assertTrue(contract.verify(**changed))

    def test_deployment_gate_keeps_unrelated_workflows_on_existing_checks(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for path in contract.REVIEWED_FILES:
                target = root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text('reviewed fixture\n')
            source = self.source()
            ctx = SimpleNamespace(repo=root, policy={}, config={},
                base_ref=source['base_ref'], head_ref=source['head_ref'],
                changed_files=source['changed_files'],
                event={'pull_request': {'number': source['pr_number'],
                    'base': {'sha': source['base_sha']},
                    'head': {'sha': source['head_sha']}}})
            with (mock.patch.object(engine, 'resolve_repository_name', return_value=contract.REPOSITORY),
                  mock.patch.object(engine, 'baseline_active', return_value=False),
                  mock.patch.object(engine, 'tree_file_sha256',
                                    side_effect=lambda repo, head, path: contract.REVIEWED_FILES.get(path, '0' * 64))):
                self.assertEqual(engine.gate_deployment_safety(ctx, {})[0].status, 'WARNING')
                ctx.base_ref = contract.TOOLING_BASE_REF
                ctx.head_ref = contract.TOOLING_HEAD_REF
                ctx.event['pull_request'] = {'number': contract.TOOLING_PR,
                    'base': {'sha': contract.TOOLING_BASE_SHA},
                    'head': {'sha': contract.TOOLING_HEAD_SHA}}
                self.assertEqual(engine.gate_deployment_safety(ctx, {})[0].status, 'WARNING')
                ctx.changed_files += ['.github/workflows/production-deploy.yml']
                (root / '.github/workflows/production-deploy.yml').write_text(
                    'on:\n  push:\n    branches: [main]\njobs:\n  deploy:\n    steps:\n      - run: aws ssm send-command\n')
                self.assertEqual(engine.gate_deployment_safety(ctx, {})[0].status, 'FAIL')
            ctx.changed_files = ['.github/workflows/production-deploy.yml']
            with (mock.patch.object(engine, 'resolve_repository_name', return_value='Synergie-ITCI/other-repo'),
                  mock.patch.object(engine, 'baseline_active', return_value=False)):
                self.assertEqual(engine.gate_deployment_safety(ctx, {})[0].status, 'FAIL')


if __name__ == '__main__':
    unittest.main()
