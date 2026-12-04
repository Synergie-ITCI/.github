"""Gate C may promote only the already certified PR #129 staging tree."""

import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pr-qa'))
import pr_qa
from adapters.base import PRContext


class CertifiedPromotionTests(unittest.TestCase):
    def setUp(self):
        self.source = '47fa03fd71fc479322aa5bbf1ba16af1b6f3f8ef'
        self.head = '4913f74fb1d8aeaa5dbdbc0b160efe9a2dccbe09'
        self.base = 'bd11ad5390d3c4edcb368ded6d44e687249358d9'
        self.certified = json.loads((Path(__file__).resolve().parents[1] /
            'policy/scholarships-pr129-current-rollback.json').read_text())['files']
        self.paths = {
            '.github/workflows/scholarships-gate-d-release.yml',
            'application/controllers/home.php', 'application/models/applicantmodel.php',
            'application/views/home/ApplicationNewReg.php', 'composer.json',
            'database/migrations/2026_12_01_applicant_unique_aadhaar_per_year.sql',
            'deploy/GATE_D_OWNER_RECEIPT.md', 'deploy/gate-d-owner-receipt.py',
            'tests/application_duplicate_submission.php',
        }

    def verify(self, *, number=118, changed=None, altered=None, ancestor=True,
               staging=None):
        ctx = PRContext(repo=Path('/unused'), config={}, policy={},
                        changed_files=list(self.paths if changed is None else changed),
                        head_ref='staging', base_ref='main',
                        event={'pull_request': {'number': number,
                            'head': {'sha': self.head}, 'base': {'sha': self.base}}})
        def digest(repo, sha, rel):
            if altered == (sha, rel):
                return 'f' * 64
            return self.certified.get(rel, '0' * 64)
        with (patch.object(pr_qa, 'resolve_repository_name', return_value='Synergie-ITCI/scholarships'),
              patch.object(pr_qa, 'resolve_fresh_origin_staging_tip', return_value=staging or self.head),
              patch.object(pr_qa, 'resolve_fresh_origin_main_tip', return_value=self.base),
              patch.object(pr_qa, 'commit_is_ancestor', return_value=ancestor),
              patch.object(pr_qa, 'git_lines', return_value=list(self.paths)),
              patch.object(pr_qa, 'tree_file_sha256', side_effect=digest)):
            return pr_qa.exact_scholarships_pr118_certified_staging_promotion(ctx)

    def test_only_current_exact_certified_tree_passes(self):
        self.assertTrue(self.verify())
        self.assertFalse(self.verify(number=119))
        self.assertFalse(self.verify(changed=['extra.php']))
        self.assertFalse(self.verify(ancestor=False))
        self.assertFalse(self.verify(staging='a' * 40))
        self.assertFalse(self.verify(altered=(self.head, 'deploy/gate-d-owner-receipt.py')))
        self.assertFalse(self.verify(altered=(self.source, 'deploy/gate-d-owner-receipt.py')))


if __name__ == '__main__':
    unittest.main()
