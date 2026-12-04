"""Fail-closed certification for the scoped MBDRI upload runtime."""

import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pr-qa'))
import scholarships_gate_d_contract as contract


HEAD = '1968f71e5d31518bc3f05db9ef0a6daa32bb0ffa'


class IsolatedUploadCertificationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        paths = json.loads(contract.GATE_D_ISOLATED_UPLOAD_MANIFEST.read_text())['files']
        for rel in paths:
            file = self.root / rel
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text('reviewed\n')
        (self.root / '.github/workflows/scholarships-gate-d-release.yml').write_text('\n'.join((
            'gate-d-owner-receipt.py consume',
            'aws-actions/configure-aws-credentials',
            'Document.DefaultVersion --output text)" = 3',
            'Document.LatestVersion --output text)" = 3',
            'scholarships-gate-d-runtime-certifier-v3.json',
            'Scholarships-GateD-Production-Command-v1 --document-version 3',
        )))
        (self.root / 'deploy/ssm-runtime-certifier-v3.sh').write_text('\n'.join((
            "socket = '/run/php/scholarships-php8.3-fpm.sock'",
            'jkcementypsscholarship.synergieinsights.in.conf',
            'systemctl is-active --quiet scholarships-php8.3-fpm',
        )))
        (self.root / 'deploy/mbdri-upload-runtime/pool.conf').write_text('\n'.join((
            'listen = /run/php/scholarships-php8.3-fpm.sock',
            'php_admin_value[upload_max_filesize] = 10M',
            'php_admin_value[post_max_size] = 220M',
            'pm.max_children = 4',
        )))
        (self.root / 'deploy/mbdri-upload-runtime/scholarships-php8.3-fpm.service').write_text(
            '--fpm-config /etc/scholarships-php-fpm/php-fpm.conf\n')
        self.files = {rel: hashlib.sha256((self.root / rel).read_bytes()).hexdigest()
                      for rel in paths}
        self.manifest = self.root / 'manifest.json'
        self.manifest.write_text(json.dumps({
            'repository': 'Synergie-ITCI/scholarships', 'pr_number': 125,
            'head_sha': HEAD, 'technical_certification_owner': 'SaurabhVermaIN',
            'removed_paths': [], 'files': self.files,
        }))

    def verify(self, *, head=HEAD, certified=True, controlled=True, changed=None):
        with (patch.object(contract, 'GATE_D_ISOLATED_UPLOAD_MANIFEST', self.manifest),
              patch.object(contract, '_owner_certified', return_value=certified)):
            return contract.verify_gate_d_isolated_upload(
                self.root, list(self.files) if changed is None else changed,
                head, [], controlled)

    def test_exact_scope_owner_and_runtime_boundaries(self):
        self.assertEqual(self.verify(), [])
        self.assertIn('identity changed', ' '.join(self.verify(head='a' * 40)))
        self.assertIn('scope changed', ' '.join(self.verify(changed=['other.php'])))
        self.assertIn('owner-led', ' '.join(self.verify(certified=False)))
        self.assertIn('protected Gate D', ' '.join(self.verify(controlled=False)))
        pool = self.root / 'deploy/mbdri-upload-runtime/pool.conf'
        pool.write_text(pool.read_text().replace('220M', '500M'))
        self.assertIn('certified file changed', ' '.join(self.verify()))

    def test_exact_staging_and_main_promotions(self):
        staging_additions = {
            'application/controllers/home.php',
            'application/models/applicantmodel.php',
            'application/views/home/ApplicationNewReg.php',
            'database/migrations/2026_12_01_applicant_unique_aadhaar_per_year.sql',
            'deploy/gate-d-owner-receipt.py',
            'tests/application_duplicate_submission.php',
            'tests/test_gate_d_owner_receipt.py',
        }
        for pr, base, branch in ((126, 'staging', 'release/mbdri-upload-runtime-staging'),
                                 (127, 'main', 'release/mbdri-upload-runtime-main')):
            with self.subTest(pr=pr):
                files = dict(self.files)
                if pr == 126:
                    for rel in staging_additions:
                        path = self.root / rel
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_text('reviewed\n')
                        files[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
                manifest = json.loads(self.manifest.read_text())
                manifest.update(pr_number=pr, base_ref=base, head_ref=branch,
                                files=files)
                self.manifest.write_text(json.dumps(manifest))
                with (patch.dict(contract.GATE_D_ISOLATED_UPLOAD_PROMOTION_MANIFESTS,
                                 {pr: self.manifest}),
                      patch.object(contract, '_owner_certified', return_value=True)):
                    def verify(base_ref=base, head_ref=branch, head=HEAD):
                        return contract.verify_gate_d_isolated_upload(
                            self.root, list(files), head, [], True,
                            pr_number=pr, base_ref=base_ref, head_ref=head_ref)

                    self.assertEqual(verify(), [])
                    if pr == 126:
                        self.assertIn('scope changed', ' '.join(
                            contract.verify_gate_d_isolated_upload(
                                self.root, list(self.files), HEAD, [], True,
                                pr_number=pr, base_ref=base, head_ref=branch)))
                    self.assertIn('identity changed', ' '.join(verify(base_ref='other')))
                    self.assertIn('identity changed', ' '.join(verify(head_ref='other')))
                    self.assertIn('identity changed', ' '.join(verify(head='a' * 40)))


if __name__ == '__main__':
    unittest.main()
