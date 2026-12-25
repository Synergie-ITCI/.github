"""Wall-clock phase deadlines and receipt-expiry binding."""

import sys
import unittest
from datetime import datetime, timedelta, UTC
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

import api_only_acceptance as acc  # noqa: E402
import api_only_runner as runner  # noqa: E402
import release_binder as rb  # noqa: E402
from api_only_rollout import UnsafeRollout  # noqa: E402
from test_api_only_acceptance import A, GOOD  # noqa: E402
from test_release_binder import EXP, FakeIam, NOW, manifest  # noqa: E402


class Ticker:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def advance(self, n):
        self.t += n


class DeadlineTests(unittest.TestCase):
    def test_deadline_is_an_absolute_end_not_a_poll_entry_check(self):
        clock = Ticker()
        d = runner.Deadline(900, clock)
        self.assertEqual(d.remaining(), 900)
        clock.advance(901)
        self.assertTrue(d.expired())
        self.assertFalse(runner.Deadline(None, clock).expired())

    def test_every_aws_call_is_capped_by_the_time_left_and_none_starts_after_the_end(self):
        clock, seen = Ticker(), []

        class Inner:
            accepts_timeout = True

            def __call__(self, service, action, request, *, timeout=60):
                seen.append(timeout)
                clock.advance(timeout)       # a blocking call that uses its whole timeout
                return {}
        bounded = runner.BoundedAws(Inner(), runner.Deadline(100, clock))
        bounded("ecs", "describe-services", {})
        bounded("ecs", "describe-services", {})   # only 40 s left: the call is truncated to 40 s
        self.assertEqual(seen, [60, 40])
        with self.assertRaisesRegex(UnsafeRollout, "Phase deadline reached"):
            bounded("ecs", "describe-services", {})
        self.assertEqual(len(seen), 2)

    def test_blocking_overshoot_cannot_exceed_the_phase_end(self):
        """Pre-poll work of 400 s plus a final poll of 1,000 s no longer yields success at 1,400 s."""
        clock = Ticker()

        class Slow:
            accepts_timeout = True

            def __call__(self, service, action, request, *, timeout=60):
                clock.advance(min(timeout, 1000))
                return {}
        bounded = runner.BoundedAws(Slow(), runner.Deadline(900, clock))
        clock.advance(400)                         # snapshot/preflight/register/update already used 400 s
        with self.assertRaises(UnsafeRollout):
            for _ in range(100):
                bounded("ecs", "describe-services", {})
        self.assertLessEqual(clock.t, 900 + 1)

    def test_recovery_time_is_reserved_before_deploy_and_measurement(self):
        self.assertEqual(acc.required_seconds(A) - acc.RECOVERY_ALLOWANCE,
                         acc.ROLLOUT_ALLOWANCE + A["window_seconds"] + acc.MEASUREMENT_SLACK)

    def test_a_slow_probe_that_overruns_the_window_budget_is_a_breach(self):
        clock = Ticker()

        def slow_probe():
            clock.advance(A["window_seconds"] + acc.MEASUREMENT_SLACK + 1)
            return GOOD
        out = acc.run_acceptance(A, slow_probe, sleep=lambda n: None, clock=clock)
        self.assertFalse(out["accepted"])
        self.assertIn("measurement overran its time budget", out["breaches"])


class OrchestrationReserveTests(unittest.TestCase):
    def test_recovery_gets_the_reserved_tail_and_the_run_specific_candidate(self):
        from test_api_only_acceptance import StubReceipt, SeqProbe
        clock, seen = Ticker(), {}
        bounded = runner.BoundedAws(lambda s, a, r: {})
        manifest_ = {"acceptance": A, "source_sha": "s", "prior_api_task_definition": "api:44",
                     "admin_task_arn": "a", "worker_task_arn": "w"}
        orig = (runner.execute, runner.execute_recovery)

        def fake_execute(m, r, aws, *a, sleep=None, state=None, deadline=None, **kw):
            seen["rollout_remaining"] = deadline.remaining()
            state["candidate"] = "api:45"
            return {"status": "DEPLOYED", "api_task_definition": "api:45"}

        def fake_recovery(m, r, aws, candidate, *a, sleep=None, deadline=None, **kw):
            seen["candidate"], seen["recovery_remaining"] = candidate, deadline.remaining()
            seen["work_phase_end"] = work_end[0]
            return {"status": "PRIOR_API_RUNTIME_RESTORED"}
        work_end = [None]
        runner.execute, runner.execute_recovery = fake_execute, fake_recovery
        try:
            breach = {**GOOD, "http_5xx": 5}
            runner.execute_with_acceptance(manifest_, object(), StubReceipt(), bounded, SeqProbe(breach),
                                           sleep=lambda n: None, bounded=bounded, clock=clock)
        finally:
            runner.execute, runner.execute_recovery = orig
        total = acc.required_seconds(A)
        self.assertEqual(seen["candidate"], "api:45")
        self.assertEqual(seen["recovery_remaining"], total)                         # recovery runs against the run's absolute end
        self.assertLessEqual(seen["rollout_remaining"], acc.ROLLOUT_ALLOWANCE)       # rollout capped by its allowance
        self.assertLessEqual(seen["rollout_remaining"], total - acc.RECOVERY_ALLOWANCE)  # and never into the reserved tail


class ReceiptExpiryBindingTests(unittest.TestCase):
    def bound(self):
        iam = FakeIam()
        rb.bind(iam, manifest(), EXP, now=NOW)
        return iam

    def test_binding_must_expire_exactly_when_the_verified_receipt_does(self):
        iam = self.bound()
        rb.assert_binding_current(iam, manifest(), expires_at=EXP, now=NOW)
        later = (datetime(2026, 12, 24, 20, 45, tzinfo=UTC) + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        earlier = "2026-12-24T20:00:00Z"
        for other in (later, earlier, "garbage", None and ""):
            if other is None:
                continue
            with self.subTest(receipt_expiry=other), self.assertRaises(rb.BinderRefusal):
                rb.assert_binding_current(iam, manifest(), expires_at=other, now=NOW)

    def test_role_state_check_passes_the_receipt_expiry_through(self):
        iam = self.bound()
        rb.assert_role_state(iam, manifest(), "fieldzilla-exec-v1", expires_at=EXP, now=NOW)
        with self.assertRaises(rb.BinderRefusal):
            rb.assert_role_state(iam, manifest(), "fieldzilla-exec-v1", expires_at="2026-12-24T20:00:00Z", now=NOW)


if __name__ == "__main__":
    unittest.main()
