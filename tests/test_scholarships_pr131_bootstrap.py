"""PR #131's release-bootstrap exception remains exact and owner certified."""

import base64
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pr-qa'))
import scholarships_gate_d_contract as contract


class BootstrapCertificationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        data = json.loads(contract.GATE_D_PR131_BOOTSTRAP_MANIFEST.read_text())
        bootstrap = ('systemctl is-active --quiet scholarships-php8.3-fpm\n'
                     '[[ -S /run/php/scholarships-php8.3-fpm.sock ]]\n'
                     'modules=$(apache2ctl -M 2>/dev/null)\n')
        contents = {
            '.github/workflows/scholarships-gate-d-release.yml':
                'gate-d-owner-receipt.py consume\naws-actions/configure-aws-credentials\n'
                'Scholarships-GateD-Production-Command-v1 --document-version 4\n',
            'deploy/gate-d-owner-receipt.py':
                'scholarships-gate-d-production-command-v4.json\n',
            'deploy/scholarships-gate-d-production-command-v4.json':
                json.dumps({'mainSteps': [{'inputs': {'runCommand': [
                    base64.b64encode(b'#!/usr/bin/env bash\n' + b'# reviewed\n' * 20).decode() + ' '
                    + base64.b64encode(bootstrap.encode()).decode()]}}]}),
            'deploy/ssm-bootstrap-v4.sh': bootstrap,
            'tests/test_gate_d_contract.py': 'reviewed\n',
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
        with (patch.object(contract, 'GATE_D_PR131_BOOTSTRAP_MANIFEST', self.manifest),
              patch.object(contract, '_owner_certified', return_value=certified)):
            return contract.verify_gate_d_pr131_bootstrap(
                self.root, self.files if changed is None else changed,
                head or '3a50060ee567baabd4200eb99e781da90cc61d50',
                [], controlled, 'main', 'codex/gate-d-apache-module-check')

    def test_exact_positive_and_negative_boundaries(self):
        self.assertEqual(self.verify(), [])
        self.assertIn('identity changed', ' '.join(self.verify(head='a' * 40)))
        self.assertIn('scope differs', ' '.join(self.verify(changed=['extra.php'])))
        self.assertIn('owner-led', ' '.join(self.verify(certified=False)))
        self.assertIn('execution boundary', ' '.join(self.verify(controlled=False)))
        path = self.root / 'deploy/ssm-bootstrap-v4.sh'
        path.write_text(path.read_text().replace('scholarships-php8.3-fpm', 'php8.3-fpm'))
        self.assertIn('certified file changed', ' '.join(self.verify()))


if __name__ == '__main__':
    unittest.main()
