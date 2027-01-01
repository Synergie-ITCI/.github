"""Round 4: no deployment without a complete fresh baseline or sufficient time; every post-cutover failure recovers."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import api_only_acceptance as acc  # noqa: E402
import api_only_runner as runner  # noqa: E402
from api_only_rollout import UnsafeRollout  # noqa: E402
from test_api_only_acceptance import A, GOOD, T, SeqProbe, StubReceipt  # noqa: E402


class Harness(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.manifest = {"acceptance": A, "source_sha": "s", "prior_api_task_definition": "api:90",
                         "admin_task_arn": "a", "worker_task_arn": "w"}
        self.orig = (runner.execute, runner.execute_recovery)
        runner.execute = lambda m, r, aws, *a, sleep=None, **kw: (self.calls.append("execute") or {"status": "DEPLOYED"})
        runner.execute_recovery = lambda m, r, aws, *a, sleep=None, **kw: (
            self.calls.append("rollback") or {"status": "PRIOR_API_RUNTIME_RESTORED"})

    def tearDown(self):
        runner.execute, runner.execute_recovery = self.orig

    def go(self, probe, receipt=None, budget=None):
        return runner.execute_with_acceptance(self.manifest, object(), receipt or StubReceipt(), object(), probe,
                                              sleep=lambda n: None, budget=budget)


class BaselineTests(Harness):
    def test_unmeasured_empty_or_missing_baselines_never_deploy(self):
        for name, base in {"empty": {}, "no data": {**GOOD, "p95_seconds": None}, "NaN": {**GOOD, "http_5xx": float("nan")},
                           "string": {**GOOD, "http_5xx": "0"}, "not a dict": None}.items():
            with self.subTest(case=name), self.assertRaises(UnsafeRollout):
                self.go(SeqProbe(GOOD, baseline=base))
        self.assertEqual(self.calls, [])

    def test_a_baseline_already_outside_thresholds_never_deploys(self):
        with self.assertRaises(UnsafeRollout):
            self.go(SeqProbe(GOOD, baseline={**GOOD, "http_5xx": 4}))
        self.assertEqual(self.calls, [])

    def test_a_failing_baseline_probe_never_deploys(self):
        def boom():
            raise UnsafeRollout("Log query did not complete")
        with self.assertRaises(UnsafeRollout):
            self.go(SeqProbe(GOOD, baseline=boom))
        self.assertEqual(self.calls, [])

    def test_measured_zero_is_distinct_from_no_data(self):
        self.assertEqual(acc.evaluate({**GOOD, "http_5xx": 0}, T), [])
        self.assertEqual(acc.evaluate({**GOOD, "http_5xx": None}, T), ["http_5xx: not measured"])


class PostCutoverFailureTests(Harness):
    def test_every_probe_failure_after_cutover_triggers_the_bounded_recovery(self):
        def raises():
            raise UnsafeRollout("Log query did not complete")

        def timeout():
            raise TimeoutError("read timed out")
        for name, after in {"query not complete": raises, "network timeout": timeout, "malformed": lambda: "oops",
                            "missing metrics": lambda: {}}.items():
            self.calls.clear()
            with self.subTest(case=name):
                out = self.go(SeqProbe(after))
                self.assertEqual(out["status"], "ACCEPTANCE_BREACH_PRIOR_API_RESTORED")
                self.assertEqual(self.calls, ["execute", "rollback"])

    def test_a_partial_rollout_failure_restores_the_prior_target_when_the_rollout_was_authorised(self):
        def failing(m, r, aws, *a, sleep=None, **kw):
            self.calls.append("execute")
            kw["state"]["candidate"] = "arn:aws:ecs:r:1:task-definition/api:9"    # v26 (N5): the API task definition WAS registered, so the API may have changed
            raise UnsafeRollout("API did not reach verified healthy new-host state")
        runner.execute = failing
        with self.assertRaisesRegex(UnsafeRollout, "prior API target was restored"):
            self.go(SeqProbe(GOOD))
        self.assertEqual(self.calls, ["execute", "rollback"])

    def test_a_rollout_that_never_started_is_not_followed_by_a_recovery(self):
        class NeverConsumed(StubReceipt):
            def verify(self):
                raise ValueError("No consumed rollout record for this run")

        def failing(m, r, aws, *a, sleep=None, **kw):
            self.calls.append("execute")
            raise UnsafeRollout("preflight refused")
        runner.execute = failing
        with self.assertRaisesRegex(UnsafeRollout, "preflight refused"):
            self.go(SeqProbe(GOOD), receipt=NeverConsumed())
        self.assertEqual(self.calls, ["execute"])


class TimeBudgetTests(Harness):
    NOW = 1_000_000.0
    NEED = acc.required_seconds(A)

    def budget(self, **over):
        values = dict(receipt_expires_at=self.NOW + self.NEED + 1, workflow_deadline=self.NOW + self.NEED + 1,
                      credentials_expire_at=self.NOW + self.NEED + 1)
        values.update(over)
        return lambda: acc.assert_time_budget(A, now=self.NOW, **values)

    def test_sufficient_time_allows_the_rollout(self):
        acc.assert_time_budget(A, now=self.NOW, receipt_expires_at=self.NOW + self.NEED, workflow_deadline=self.NOW + self.NEED,
                               credentials_expire_at=self.NOW + self.NEED)

    def test_each_insufficient_limit_stops_before_any_change(self):
        for field in ("receipt_expires_at", "workflow_deadline", "credentials_expire_at"):
            for bad in (self.NOW + self.NEED - 1, float("nan"), None, True):
                self.calls.clear()
                with self.subTest(field=field, value=bad), self.assertRaisesRegex(UnsafeRollout, "nothing was changed"):
                    self.go(SeqProbe(GOOD), budget=self.budget(**{field: bad}))
                self.assertEqual(self.calls, [])

    def test_the_longest_window_cannot_fit_a_45_minute_workflow(self):
        longest = {**A, "window_seconds": 3600}
        with self.assertRaises(UnsafeRollout):
            acc.assert_time_budget(longest, now=self.NOW, receipt_expires_at=self.NOW + 7200,
                                   workflow_deadline=self.NOW + 45 * 60, credentials_expire_at=self.NOW + 3600)

    def test_missing_budget_inputs_are_refused(self):
        with self.assertRaisesRegex(UnsafeRollout, "missing or malformed"):
            runner.time_budget(acceptance=A, expires_at="2026-12-25T10:00:00Z", env={}, now=lambda: self.NOW)


if __name__ == "__main__":
    unittest.main()
