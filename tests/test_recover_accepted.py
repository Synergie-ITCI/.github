"""Owner-authorised recovery on the executor-tag trust: candidate discovered from live state, identity still verified."""

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

import api_only_rollout as rollout  # noqa: E402
import api_only_runner as runner  # noqa: E402
from test_recovery_state import Cluster, Receipt  # noqa: E402

WF = (ROOT / ".github/workflows/fieldzilla-production-api-only.yml").read_text()


def fallback(cluster, receipt):
    candidate = runner.discover_candidate(cluster, cluster.manifest)
    return runner.execute_recovery(cluster.manifest, receipt, cluster, candidate, sleep=lambda n: None,
                                   deadline=runner.Deadline(None)), candidate


class RecoverAcceptedTests(unittest.TestCase):
    def test_an_in_flight_candidate_is_discovered_verified_and_restored(self):
        c = Cluster()
        c.in_flight(targets=[(c.manifest["old_host"], "healthy"), (c.manifest["new_host"], "unhealthy")])
        receipt = Receipt()
        result, candidate = fallback(c, receipt)
        self.assertEqual((candidate, result["status"], receipt.consumed), (c.candidate, "PRIOR_API_RUNTIME_RESTORED", 1))

    def test_already_restored_discovers_nothing_and_consumes_nothing(self):
        c = Cluster()
        receipt = Receipt()
        result, candidate = fallback(c, receipt)
        self.assertEqual((candidate, receipt.consumed, c.updates), (None, 0, []))

    def test_a_discovered_definition_that_is_not_this_releases_is_refused(self):
        for name, mutate in {
                "wrong digest": lambda r: r["taskDefinition"]["containerDefinitions"][0].update(image=rollout.API_REPOSITORY + "@sha256:" + "0" * 64),
                "wrong source tag": lambda r: r["tags"].__setitem__(1, {"key": "source-sha", "value": "0" * 40})}.items():
            with self.subTest(case=name):
                c = Cluster()
                c.in_flight(targets=[(c.manifest["old_host"], "healthy")])
                mutate(c.candidate_record)
                receipt = Receipt()
                with self.assertRaises(rollout.UnsafeRollout):
                    fallback(c, receipt)
                self.assertEqual((receipt.consumed, c.updates), (0, []))


class FallbackJobTests(unittest.TestCase):
    start = WF.index("\n  api-only-recover-accepted:\n")
    nxt = re.search(r"\n  [a-z0-9-]+:\n", WF[start + 1:])
    job = WF[start:start + 1 + nxt.start()] if nxt else WF[start:]

    def test_job_is_reachable_only_through_the_executor_tag_and_its_own_mode(self):
        self.assertIn("inputs.mode == 'recover-accepted'", self.job)
        self.assertIn("fieldzilla-exec-v[1-9][0-9]*", self.job)
        self.assertNotIn("pr-qa-v1-rc", self.job)
        self.assertIn("exec_tag_pin.py --verify-bound", self.job)

    def test_it_uses_the_recover_receipt_modes_only_and_validates_before_aws(self):
        self.assertIn("api_only_runner.py validate-recover-accepted", self.job)
        self.assertIn("api_only_runner.py recover-accepted", self.job)
        for forbidden in ("execute-accepted", "validate-accepted ", "api_only_runner.py execute ", "deploy-accepted"):
            self.assertNotIn(forbidden, self.job)
        self.assertLess(self.job.index("validate-recover-accepted"), self.job.index("configure-aws-credentials"))

    def test_bounded_time_and_exact_oidc_identity(self):
        self.assertIn("timeout-minutes: 45", self.job)
        self.assertIn("role-duration-seconds: 3600", self.job)
        for needle in ("'job_workflow_ref': e['CENTRAL_WORKFLOW_REF']", "'ref': 'refs/heads/main', 'sha': e['CALLER_SHA']",
                       "'environment': 'synergie-app-production'"):
            self.assertIn(needle, self.job)

    def test_the_runner_modes_exist_and_use_the_standard_recover_comment(self):
        source = (ROOT / "scripts/fieldzilla-production/api_only_runner.py").read_text()
        self.assertIn('"validate-recover-accepted", "recover-accepted"', source)
        self.assertIn('load(args, operation="recover")', source)


if __name__ == "__main__":
    unittest.main()
