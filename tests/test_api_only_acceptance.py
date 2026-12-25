"""Measured acceptance: thresholds are bound in the manifest; a breach restores only the approved prior target."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

import api_only_acceptance as acc  # noqa: E402
import api_only_runner as runner  # noqa: E402
from api_only_rollout import UnsafeRollout  # noqa: E402

T = {"max_5xx": 0, "max_error_log_lines": 0, "min_healthy_targets": 1, "max_p95_seconds": 5.0,
     "max_db_cpu_percent": 60.0}
GOOD = {"http_5xx": 0, "error_log_lines": 0, "healthy_targets": 1, "p95_seconds": 0.2, "db_cpu_percent": 9.0}
A = {"window_seconds": 1200, "interval_seconds": 60, "thresholds": T}


class Clock:
    def __init__(self):
        self.t = 0

    def __call__(self):
        return self.t

    def sleep(self, n):
        self.t += n


class ValidationTests(unittest.TestCase):
    def test_valid_section_passes(self):
        self.assertIs(acc.validate_acceptance(A), A)

    def test_bad_sections_are_refused(self):
        bad = [
            {**A, "window_seconds": 599}, {**A, "window_seconds": 3601}, {**A, "interval_seconds": 5},
            {**A, "interval_seconds": 700}, {**A, "extra": 1}, {**A, "thresholds": {**T, "max_5xx": -1}},
            {**A, "thresholds": {**T, "max_5xx": True}}, {**A, "thresholds": {**T, "max_5xx": 1.5}},
            {**A, "thresholds": {k: v for k, v in T.items() if k != "max_p95_seconds"}},
            {**A, "thresholds": {**T, "max_db_cpu_percent": 101.0}}, "text", None,
        ]
        for section in bad:
            with self.subTest(section=section), self.assertRaises(UnsafeRollout):
                acc.validate_acceptance(section)


class EvaluateTests(unittest.TestCase):
    def test_good_sample_has_no_breach(self):
        self.assertEqual(acc.evaluate(GOOD, T), [])

    def test_each_measure_breaches(self):
        for key, value in (("http_5xx", 1), ("error_log_lines", 1), ("healthy_targets", 0),
                           ("p95_seconds", 5.1), ("db_cpu_percent", 60.5)):
            with self.subTest(key=key):
                self.assertEqual(len(acc.evaluate({**GOOD, key: value}, T)), 1)

    def test_missing_nan_or_bool_measurement_fails_closed(self):
        for value in (None, float("nan"), True, "0"):
            with self.subTest(value=value):
                self.assertEqual(len(acc.evaluate({**GOOD, "http_5xx": value}, T)), 1)
        self.assertEqual(len(acc.evaluate({}, T)), 5)


class WindowTests(unittest.TestCase):
    def test_clean_window_is_accepted_only_after_full_duration(self):
        clock = Clock()
        out = acc.run_acceptance(A, lambda: GOOD, sleep=clock.sleep, clock=clock)
        self.assertTrue(out["accepted"])
        self.assertGreaterEqual(clock.t, 1200)

    def test_first_breach_stops_immediately(self):
        clock, calls = Clock(), []

        def probe():
            calls.append(clock.t)
            return {**GOOD, "http_5xx": 1} if clock.t >= 120 else GOOD

        out = acc.run_acceptance(A, probe, sleep=clock.sleep, clock=clock)
        self.assertFalse(out["accepted"])
        self.assertEqual(calls[-1], 120)


class SeqProbe:
    """Fresh clean baseline before cutover, then the given measurement (or failure) afterwards."""

    def __init__(self, after, baseline=GOOD):
        self.after, self._baseline = after, baseline

    def baseline(self):
        return self._baseline() if callable(self._baseline) else self._baseline

    def __call__(self):
        return self.after() if callable(self.after) else self.after


class StubReceipt:
    def preflight(self):
        pass

    def verify(self):
        pass


class OrchestrationTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.manifest = {"acceptance": A, "source_sha": "s", "prior_api_task_definition": "api:90",
                         "admin_task_arn": "a", "worker_task_arn": "w"}
        self.orig = (runner.execute, runner.execute_recovery)
        runner.execute = lambda m, r, aws, *a, sleep=None, **kw: (self.calls.append("execute") or {"status": "DEPLOYED"})
        runner.execute_recovery = lambda m, r, aws, *a, sleep=None, **kw: (
            self.calls.append(("rollback", m["prior_api_task_definition"])) or {"status": "PRIOR_API_RUNTIME_RESTORED"})

    def tearDown(self):
        runner.execute, runner.execute_recovery = self.orig

    def run_it(self, probe):
        clock = Clock()
        return runner.execute_with_acceptance(self.manifest, object(), StubReceipt(), object(), probe, sleep=clock.sleep)

    def test_accepted_release_never_rolls_back(self):
        # real clock would wait; patch the monotonic clock via a fast probe sequence instead
        orig = acc.run_acceptance
        acc.run_acceptance = lambda a, p, sleep=None, **kw: {"accepted": True, "breaches": [], "samples": []}
        try:
            out = self.run_it(lambda: GOOD)
        finally:
            acc.run_acceptance = orig
        self.assertEqual(out["status"], "API_RUNTIME_ACCEPTED_WITHIN_APPROVED_THRESHOLDS")
        self.assertEqual(self.calls, ["execute"])

    def test_breach_restores_only_the_approved_prior_target(self):
        out = self.run_it(SeqProbe({**GOOD, "http_5xx": 3}))
        self.assertEqual(out["status"], "ACCEPTANCE_BREACH_PRIOR_API_RESTORED")
        self.assertEqual(self.calls, ["execute", ("rollback", "api:90")])
        self.assertFalse(out["acceptance"]["accepted"])

    def test_manifest_without_acceptance_is_refused_before_any_change(self):
        del self.manifest["acceptance"]
        with self.assertRaises(UnsafeRollout):
            self.run_it(lambda: GOOD)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
