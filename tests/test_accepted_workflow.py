"""The shipped central workflow actually reaches the single-gate path, and only through the executor tag."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WF = (ROOT / ".github/workflows/fieldzilla-production-api-only.yml").read_text()


def job(name):
    start = WF.index(f"\n  {name}:\n")
    nxt = re.search(r"\n  [a-z0-9-]+:\n", WF[start + 1:])
    return WF[start:start + 1 + nxt.start()] if nxt else WF[start:]


class AcceptedJobTests(unittest.TestCase):
    accepted = job("api-only-accepted")
    legacy = job("api-only-overlap")

    def test_runs_only_for_its_own_mode_from_protected_main_dispatch(self):
        self.assertIn("inputs.mode == 'deploy-accepted'", self.accepted)
        self.assertIn("github.ref == 'refs/heads/main'", self.accepted)
        self.assertIn("environment: synergie-app-production", self.accepted)

    def test_requires_the_executor_tag_and_never_a_qa_release_tag(self):
        self.assertIn("fieldzilla-exec-v[1-9][0-9]*", self.accepted)
        self.assertNotIn("pr-qa-v1-rc", self.accepted)
        self.assertIn("exec_tag_pin.py --verify-bound", self.accepted)
        self.assertNotIn("release_pin.py --verify-bound", self.accepted)
        self.assertIn("pr-qa-v1-rc[1-9][0-9]*", self.legacy)          # legacy job unchanged, cannot accept executor tags
        self.assertNotIn("fieldzilla-exec-v", self.legacy)

    def test_oidc_identity_binds_the_exact_workflow_ref_sha_and_caller(self):
        for needle in ("'job_workflow_ref': e['CENTRAL_WORKFLOW_REF']", "'job_workflow_sha': tagged['sha']",
                       "'ref': 'refs/heads/main', 'sha': e['CALLER_SHA']", "'repository_id': '1315697868'",
                       "'environment': 'synergie-app-production'"):
            self.assertIn(needle, self.accepted)

    def test_uses_the_linked_validate_then_execute_modes_only(self):
        self.assertIn("api_only_runner.py validate-accepted", self.accepted)
        self.assertIn("api_only_runner.py execute-accepted", self.accepted)
        for old in ("api_only_runner.py execute ", "api_only_runner.py rollback", "validate-rollback"):
            self.assertNotIn(old, self.accepted)
        self.assertLess(self.accepted.index("validate-accepted"), self.accepted.index("configure-aws-credentials"))

    def test_time_budget_inputs_cover_the_session_and_the_job(self):
        self.assertIn("timeout-minutes: 135", self.accepted)
        self.assertIn("role-duration-seconds: 14400", self.accepted)
        self.assertIn("WORKFLOW_DEADLINE_EPOCH", self.accepted)
        self.assertIn("STS_EXPIRES_AT_EPOCH", self.accepted)
        self.assertLess(self.accepted.index("WORKFLOW_DEADLINE_EPOCH"), self.accepted.index("configure-aws-credentials"))
        self.assertLess(self.accepted.index("configure-aws-credentials"), self.accepted.index("STS_EXPIRES_AT_EPOCH"))

    def test_the_whole_workflow_shares_the_single_release_lock(self):
        header = WF[:WF.index("\njobs:")]
        self.assertIn("group: fieldzilla-production-hosting", header)
        self.assertIn("cancel-in-progress: false", header)

    def test_the_runner_wires_role_state_budget_and_acceptance_together(self):
        runner = (ROOT / "scripts/fieldzilla-production/api_only_runner.py").read_text()
        self.assertIn("assert_role_state(aws, manifest, tag, expires_at=args.expires_at)", runner)
        self.assertIn("time_budget(acceptance=", runner)
        self.assertIn("CloudWatchProbe(", runner)


if __name__ == "__main__":
    unittest.main()
