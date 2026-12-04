"""Fail-closed exact-file certification for the MBDRI Gate D rollback rebind."""

import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pr-qa'))
import scholarships_gate_d_contract as contract

HEAD = '7e81fa9df2c6e86ac341bee91addc115d828ab9a'
CURRENT = 'b0eb81ecbf1a5fe0778a12e2be8cc49d1ec0ebed'
ARTIFACT = 'adbfc4503d52625124e4b44f653b8a1d89777c7987b1881e3df3b9fc13f3d202'


class MbdriUploadCertificationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        paths = json.loads(contract.GATE_D_MBDRI_UPLOAD_MANIFEST.read_text())['files']
        for rel in paths:
            file = self.root / rel
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text('reviewed\n')
        (self.root / '.github/workflows/scholarships-gate-d-release.yml').write_text('\n'.join((
            'gate-d-owner-receipt.py consume', 'aws-actions/configure-aws-credentials',
            f'test "$EXPECTED_CURRENT" = {CURRENT}',
            'Scholarships-GateD-Production-Command-v1 --document-version 3',
        )))
        (self.root / 'deploy/gate-d-owner-receipt.py').write_text('\n'.join((
            f"ROLLBACK_SOURCE = '{CURRENT}'", f"ROLLBACK_ARTIFACT = '{ARTIFACT}'",
            "OPERATION = 'gate-d-mbdri-upload-10mb'",
            "APPROVAL_PREFIX = 'SCHOLARSHIPS GATE D MBDRI UPLOAD APPROVED'",
            "'deployment_task': 'scholarships-gate-d-mbdri-upload-10mb'",
            "ROOT / 'scholarships-gate-d-production-command-v3.json'",
            'receipt.consume()',
        )))
        self.files = {rel: hashlib.sha256((self.root / rel).read_bytes()).hexdigest()
                      for rel in paths}
        self.manifest = self.root / 'manifest.json'
        self.manifest.write_text(json.dumps({
            'repository': 'Synergie-ITCI/scholarships', 'pr_number': 122,
            'head_sha': HEAD, 'technical_certification_owner': 'SaurabhVermaIN',
            'removed_paths': [], 'files': self.files,
        }))

    def verify(self, *, head=HEAD, controlled=True, certified=True, changed=None):
        with (patch.object(contract, 'GATE_D_MBDRI_UPLOAD_MANIFEST', self.manifest),
              patch.object(contract, '_owner_certified', return_value=certified)):
            return contract.verify_gate_d_mbdri_upload(
                self.root, list(self.files) if changed is None else changed,
                head, [], controlled)

    def test_exact_scope_and_controls(self):
        self.assertEqual(self.verify(), [])
        self.assertIn('identity changed', ' '.join(self.verify(head='a' * 40)))
        self.assertIn('changed-file scope', ' '.join(self.verify(changed=['extra.php'])))
        self.assertIn('owner-led', ' '.join(self.verify(certified=False)))
        self.assertIn('protected Gate D', ' '.join(self.verify(controlled=False)))
        receipt = self.root / 'deploy/gate-d-owner-receipt.py'
        receipt.write_text(receipt.read_text().replace(CURRENT, 'a' * 40))
        self.assertIn('certified file changed', ' '.join(self.verify()))


if __name__ == '__main__':
    unittest.main()
