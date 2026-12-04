"""PR #129's live-rollback rebind is exact and owner certified."""

import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pr-qa'))
import scholarships_gate_d_contract as contract

HEAD = '47fa03fd71fc479322aa5bbf1ba16af1b6f3f8ef'
SOURCE = '4c0dad80fae55878455f835c1995bbfbb536a93e'
ARTIFACT = '5375f5c0b6d8a5755bff11603af8b75b0fae369dd5d94a3b0d4ad357b21df28b'


class CurrentRollbackCertificationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.files = json.loads(contract.GATE_D_PR129_CURRENT_ROLLBACK_MANIFEST.read_text())['files']
        for rel in self.files:
            file = self.root / rel
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text('reviewed\n')
        (self.root / '.github/workflows/scholarships-gate-d-release.yml').write_text(
            'gate-d-owner-receipt.py consume\n'
            'aws-actions/configure-aws-credentials\n'
            f'test "$EXPECTED_CURRENT" = {SOURCE}\n'
            'Scholarships-GateD-Production-Command-v1 --document-version 3\n')
        (self.root / 'deploy/gate-d-owner-receipt.py').write_text(
            f"ROLLBACK_SOURCE = '{SOURCE}'\nROLLBACK_ARTIFACT = '{ARTIFACT}'\n")
        self.manifest = self.root / 'manifest.json'
        data = json.loads(contract.GATE_D_PR129_CURRENT_ROLLBACK_MANIFEST.read_text())
        data['files'] = {
            rel: hashlib.sha256((self.root / rel).read_bytes()).hexdigest()
            for rel in self.files
        }
        self.manifest.write_text(json.dumps(data))

    def verify(self, *, head=HEAD, changed=None, certified=True, controlled=True,
               base='staging'):
        with (patch.object(contract, 'GATE_D_PR129_CURRENT_ROLLBACK_MANIFEST', self.manifest),
              patch.object(contract, '_owner_certified', return_value=certified)):
            return contract.verify_gate_d_pr129_current_rollback(
                self.root, list(self.files) if changed is None else changed,
                head, [], controlled, base, 'codex/pr118-staging-main-reconcile')

    def test_exact_scope_owner_and_runtime_boundary(self):
        self.assertEqual(self.verify(), [])
        self.assertIn('identity changed', ' '.join(self.verify(head='a' * 40)))
        self.assertIn('identity changed', ' '.join(self.verify(base='main')))
        self.assertIn('scope changed', ' '.join(self.verify(changed=['extra.php'])))
        self.assertIn('owner-led', ' '.join(self.verify(certified=False)))
        self.assertIn('execution boundary', ' '.join(self.verify(controlled=False)))

    def test_changed_files_and_rollback_pin_fail_closed(self):
        receipt = self.root / 'deploy/gate-d-owner-receipt.py'
        receipt.write_text(receipt.read_text().replace(ARTIFACT, 'a' * 64))
        self.assertIn('certified file changed', ' '.join(self.verify()))
        data = json.loads(self.manifest.read_text())
        data['files']['deploy/gate-d-owner-receipt.py'] = hashlib.sha256(receipt.read_bytes()).hexdigest()
        self.manifest.write_text(json.dumps(data))
        self.assertIn('source or artifact changed', ' '.join(self.verify()))


if __name__ == '__main__':
    unittest.main()
