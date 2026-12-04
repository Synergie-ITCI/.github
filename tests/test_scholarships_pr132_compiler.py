"""Exact certification of the pre-OIDC SSM v4 compiler correction."""

import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pr-qa'))
import scholarships_gate_d_contract as contract


class CompilerCertificationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        data = json.loads(contract.GATE_D_PR132_COMPILER_MANIFEST.read_text())
        contents = {
            '.github/workflows/scholarships-gate-d-release.yml':
                'gate-d-owner-receipt.py consume\naws-actions/configure-aws-credentials\n'
                "['python3', 'deploy/compile-ssm-document-v4.py']\n"
                'Scholarships-GateD-Production-Command-v1 --document-version 4\n',
            'deploy/compile-ssm-document-v4.py':
                'bootstrap = ROOT / "ssm-bootstrap-v4.sh"\n',
            'tests/test_gate_d_owner_receipt.py': 'reviewed\n',
        }
        for rel, text in contents.items():
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        data['files'] = {rel: hashlib.sha256((self.root / rel).read_bytes()).hexdigest()
                         for rel in contents}
        self.manifest = self.root / 'manifest.json'
        self.manifest.write_text(json.dumps(data))
        self.files = list(contents)

    def verify(self, *, head=None, changed=None, certified=True, controlled=True):
        with (patch.object(contract, 'GATE_D_PR132_COMPILER_MANIFEST', self.manifest),
              patch.object(contract, '_owner_certified', return_value=certified)):
            return contract.verify_gate_d_pr132_compiler(
                self.root, self.files if changed is None else changed,
                head or '1988e99ccf043d1285a80fdc95b57edc54435532',
                [], controlled, 'main', 'codex/gate-d-v4-compiler-check')

    def test_positive_and_negative_boundaries(self):
        self.assertEqual(self.verify(), [])
        self.assertIn('identity changed', ' '.join(self.verify(head='a' * 40)))
        self.assertIn('scope differs', ' '.join(self.verify(changed=['extra.php'])))
        self.assertIn('owner-led', ' '.join(self.verify(certified=False)))
        self.assertIn('execution boundary', ' '.join(self.verify(controlled=False)))
        path = self.root / 'deploy/compile-ssm-document-v4.py'
        path.write_text('bootstrap = ROOT / "ssm-bootstrap-v2.sh"\n')
        self.assertIn('certified file changed', ' '.join(self.verify()))


if __name__ == '__main__':
    unittest.main()
