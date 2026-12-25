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
    def test_phase_deadline_expires_on_wall_clock_not_iteration_count(self):
        clock = Ticker()
        phase = runner.PhaseDeadline(900, clock)
        self.assertFalse(phase.expired())
        clock.advance(901)
        self.assertTrue(phase.expired())
        self.assertFalse(runner.PhaseDeadline(None, clock).expired())

    def test_deadlines_fit_inside_the_budget_allowances_with_reserve(self):
        self.assertLessEqual(runner.ROLLOUT_DEADLINE + 300, acc.ROLLOUT_ALLOWANCE)
        self.assertLessEqual(runner.RECOVERY_DEADLINE + 300, acc.RECOVERY_ALLOWANCE)

    def test_a_slow_probe_that_overruns_the_window_budget_is_a_breach(self):
        clock = Ticker()

        def slow_probe():
            clock.advance(A["window_seconds"] + acc.MEASUREMENT_SLACK + 1)
            return GOOD
        out = acc.run_acceptance(A, slow_probe, sleep=lambda n: None, clock=clock)
        self.assertFalse(out["accepted"])
        self.assertIn("measurement overran its time budget", out["breaches"])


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
