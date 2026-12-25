"""One owner comment authorises rollout and a bounded recovery; recovery is once-only and same-run only."""

import json
import sys
import unittest
from datetime import datetime, timedelta, UTC
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

import approval_receipts as ar  # noqa: E402
from execution_gate import OWNER, REPOSITORY, approval_text, manifest_digest  # noqa: E402

RAW = b'{"promotion_pr":1366}'
CALLER = "a" * 40
RUN = "777"
COMMENT = 5001


class Hub:
    def __init__(self):
        self.deployments = []
        now = datetime.now(UTC)
        self.expiry = (now + timedelta(minutes=100)).strftime("%Y-%m-%dT%H:%M:%SZ")
        created = (now - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.comment = {"id": COMMENT, "author_association": "OWNER", "created_at": created, "updated_at": created,
                        "user": {"login": OWNER["login"], "id": OWNER["id"]},
                        "issue_url": f"https://api.github.com/repos/{REPOSITORY}/issues/1366",
                        "body": approval_text("rollout", manifest_digest(RAW), self.expiry)}

    def __call__(self, path, method="GET", body=None):
        if path.endswith("/environments/synergie-app-production"):
            return {"protection_rules": []}
        if f"issues/comments/{COMMENT}" in path:
            return self.comment
        if "/deployments?" in path:
            return list(self.deployments)
        if path.endswith("/deployments") and method == "POST":
            row = {"id": len(self.deployments) + 1, "payload": body["payload"]}
            self.deployments.append(row)
            return row
        raise AssertionError(path)

    def receipt(self, operation, run=RUN, cls=ar.ApprovalReceipt, caller=CALLER):
        return cls(api=self, raw_manifest=RAW, operation=operation, promotion_pr=1366, comment_id=COMMENT,
                   expires_at=self.expiry, caller_sha=caller, run_id=run, run_attempt="1")


class LinkedRecoveryTests(unittest.TestCase):
    def test_one_comment_authorises_rollout_then_one_recovery_in_the_same_run(self):
        h = Hub()
        h.receipt("rollout").consume()
        recovery = h.receipt("recover", cls=ar.LinkedRecoveryReceipt)
        recovery.verify()
        recovery.consume()
        self.assertEqual([d["payload"]["operation"] for d in h.deployments], ["rollout", "recover"])

    def test_recovery_cannot_run_twice_even_in_the_same_run(self):
        h = Hub()
        h.receipt("rollout").consume()
        h.receipt("recover", cls=ar.LinkedRecoveryReceipt).consume()
        with self.assertRaisesRegex(ValueError, "already consumed"):
            h.receipt("recover", cls=ar.LinkedRecoveryReceipt).verify()

    def test_recovery_without_a_consumed_rollout_is_refused(self):
        h = Hub()
        with self.assertRaisesRegex(ValueError, "exactly one consumed rollout"):
            h.receipt("recover", cls=ar.LinkedRecoveryReceipt).verify()

    def test_recovery_from_a_different_run_or_caller_is_refused(self):
        h = Hub()
        h.receipt("rollout").consume()
        with self.assertRaisesRegex(ValueError, "not bound to this run"):
            h.receipt("recover", run="778", cls=ar.LinkedRecoveryReceipt).verify()
        with self.assertRaisesRegex(ValueError, "not bound to this run"):
            h.receipt("recover", caller="b" * 40, cls=ar.LinkedRecoveryReceipt).verify()

    def test_a_different_manifest_cannot_use_the_comment(self):
        h = Hub()
        h.receipt("rollout").consume()
        other = ar.LinkedRecoveryReceipt(api=h, raw_manifest=b'{"promotion_pr":1367}', operation="recover",
                                         promotion_pr=1366, comment_id=COMMENT, expires_at=h.expiry,
                                         caller_sha=CALLER, run_id=RUN, run_attempt="1")
        with self.assertRaises(ValueError):
            other.verify()

    def test_an_edited_or_wrong_operation_comment_is_refused(self):
        h = Hub()
        h.receipt("rollout").consume()
        h.comment["updated_at"] = "2099-01-01T00:00:00Z"
        with self.assertRaises(ValueError):
            h.receipt("recover", cls=ar.LinkedRecoveryReceipt).verify()
        h.comment["updated_at"] = h.comment["created_at"]
        h.comment["body"] = approval_text("prepare", manifest_digest(RAW), h.expiry)
        with self.assertRaises(ValueError):
            h.receipt("recover", cls=ar.LinkedRecoveryReceipt).verify()

    def test_only_the_recover_operation_can_be_linked(self):
        with self.assertRaises(ValueError):
            Hub().receipt("rollout", cls=ar.LinkedRecoveryReceipt)

    def test_a_standard_recover_receipt_still_needs_its_own_comment(self):
        h = Hub()
        h.receipt("rollout").consume()
        with self.assertRaises(ValueError):  # the old path is unchanged: comment says rollout, operation recover
            h.receipt("recover").verify()


if __name__ == "__main__":
    unittest.main()


class EndToEndWithRealReceipts(unittest.TestCase):
    """The real receipts drive the orchestration; only the ECS executions are stubbed, and they consume as the real ones do."""

    def setUp(self):
        import api_only_runner as runner
        self.runner, self.log = runner, []
        self.hub = Hub()
        self.rollout = self.hub.receipt("rollout")
        self.recovery = self.hub.receipt("recover", cls=ar.LinkedRecoveryReceipt)
        self.manifest = {"acceptance": {"window_seconds": 600, "interval_seconds": 60, "thresholds": {
            "max_5xx": 0, "max_error_log_lines": 0, "min_healthy_targets": 1, "max_p95_seconds": 5.0,
            "max_db_cpu_percent": 60.0}}, "prior_api_task_definition": "api:90", "source_sha": "s",
            "admin_task_arn": "a", "worker_task_arn": "w"}
        self.orig = (runner.execute, runner.execute_recovery)

        def fake_execute(m, receipt, aws, *a, sleep=None, **kw):
            receipt.consume()
            self.log.append("deploy")
            return {"status": "DEPLOYED"}

        def fake_rollback(m, receipt, aws, *a, sleep=None, **kw):
            receipt.consume()
            self.log.append(("restore", m["prior_api_task_definition"]))
            return {"status": "PRIOR_API_RUNTIME_RESTORED"}

        runner.execute, runner.execute_recovery = fake_execute, fake_rollback

    def tearDown(self):
        self.runner.execute, self.runner.execute_recovery = self.orig

    class Seq:
        def __init__(self, after, baseline):
            self.after, self.base = after, baseline

        def baseline(self):
            return self.base

        def __call__(self):
            return self.after

    def go(self, probe):
        if isinstance(probe, dict):
            probe = self.Seq(probe, self.GOOD)
        return self.runner.execute_with_acceptance(
            self.manifest, self.rollout, self.recovery, object(), probe, sleep=lambda n: None)

    GOOD = {"http_5xx": 0, "error_log_lines": 0, "healthy_targets": 1, "p95_seconds": 0.3, "db_cpu_percent": 8.0}

    def test_breach_consumes_rollout_then_recovery_once_and_restores_only_the_prior_target(self):
        out = self.go({**self.GOOD, "http_5xx": 2})
        self.assertEqual(out["status"], "ACCEPTANCE_BREACH_PRIOR_API_RESTORED")
        self.assertEqual(self.log, ["deploy", ("restore", "api:90")])
        self.assertEqual([d["payload"]["operation"] for d in self.hub.deployments], ["rollout", "recover"])
        with self.assertRaisesRegex(ValueError, "already consumed"):  # a second recovery from the same comment
            self.hub.receipt("recover", cls=ar.LinkedRecoveryReceipt).verify()

    def test_unused_recovery_leaves_no_recovery_record_when_accepted(self):
        import api_only_acceptance as acc
        orig = acc.run_acceptance
        acc.run_acceptance = lambda a, p, sleep=None, **kw: {"accepted": True, "breaches": [], "samples": []}
        try:
            self.go(lambda: self.GOOD)
        finally:
            acc.run_acceptance = orig
        self.assertEqual([d["payload"]["operation"] for d in self.hub.deployments], ["rollout"])

    def test_an_already_used_recovery_marker_stops_the_rollout_before_any_change(self):
        self.hub.receipt("rollout", run="555").consume()
        self.hub.deployments.append({"id": 99, "payload": {**self.hub.deployments[0]["payload"],
                                                           "authorization": self.hub.deployments[0]["payload"]["authorization"] + ":recover"}})
        with self.assertRaises(ValueError):
            self.go(lambda: self.GOOD)
        self.assertEqual(self.log, [])

    def test_unavailable_measurement_stops_the_rollout_before_any_change(self):
        def broken():
            raise RuntimeError("no CloudWatch access")
        with self.assertRaises(RuntimeError):
            self.go(broken)
        self.assertEqual(self.log, [])
        self.assertEqual(self.hub.deployments, [])

    def test_a_replayed_run_cannot_recover(self):
        self.go({**self.GOOD, "http_5xx": 2})
        replay = self.hub.receipt("recover", run="778", cls=ar.LinkedRecoveryReceipt)
        with self.assertRaises(ValueError):
            replay.verify()
