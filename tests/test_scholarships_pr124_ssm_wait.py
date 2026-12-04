"""Fail-closed exact-file certification for the bounded Gate D SSM wait."""

import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pr-qa'))
import scholarships_gate_d_contract as contract

HEAD = '993a9d2c7f2d13b36b59001211d10a27f85e4ef9'


class SsmWaitCertificationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        paths = json.loads(contract.GATE_D_SSM_WAIT_MANIFEST.read_text())['files']
        for rel in paths:
            file = self.root / rel
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text('reviewed\n')
        (self.root / '.github/workflows/scholarships-gate-d-release.yml').write_text('\n'.join((
            'gate-d-owner-receipt.py consume', 'aws-actions/configure-aws-credentials',
            'Scholarships-GateD-Production-Command-v1 --document-version 3',
            'aws ssm wait command-executed --command-id "$command_id"',
            'for attempt in {1..240}; do',
            'aws ssm get-command-invocation --command-id "$command_id"',
            'Pending|InProgress|Delayed) sleep 10',
            '*) echo "SSM command ended with status $status" >&2; exit 1',
            'test "$status" = Success',
            'grep -Fx "SCHOLARSHIPS_RELEASE_ACTIVE=$SOURCE_SHA"',
        )))
        self.files = {rel: hashlib.sha256((self.root / rel).read_bytes()).hexdigest()
                      for rel in paths}
        self.manifest = self.root / 'manifest.json'
        self.manifest.write_text(json.dumps({
            'repository': 'Synergie-ITCI/scholarships', 'pr_number': 124,
            'head_sha': HEAD, 'technical_certification_owner': 'SaurabhVermaIN',
            'removed_paths': [], 'files': self.files,
        }))

    def verify(self, *, head=HEAD, controlled=True, certified=True, changed=None):
        with (patch.object(contract, 'GATE_D_SSM_WAIT_MANIFEST', self.manifest),
              patch.object(contract, '_owner_certified', return_value=certified)):
            return contract.verify_gate_d_ssm_wait(
                self.root, list(self.files) if changed is None else changed,
                head, [], controlled)

    def test_exact_scope_and_controls(self):
        self.assertEqual(self.verify(), [])
        self.assertIn('identity changed', ' '.join(self.verify(head='a' * 40)))
        self.assertIn('changed-file scope', ' '.join(self.verify(changed=['extra.php'])))
        self.assertIn('owner-led', ' '.join(self.verify(certified=False)))
        self.assertIn('execution boundary', ' '.join(self.verify(controlled=False)))
        workflow = self.root / '.github/workflows/scholarships-gate-d-release.yml'
        workflow.write_text(workflow.read_text().replace('Pending|InProgress|Delayed', 'Pending'))
        self.assertIn('certified file changed', ' '.join(self.verify()))


if __name__ == '__main__':
    unittest.main()
