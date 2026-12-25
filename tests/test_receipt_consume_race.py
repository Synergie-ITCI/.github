"""Concurrent consumption of one owner approval: at most one consumer may ever proceed.

consume() is verify, POST a deployment record, then re-verify that exactly one record exists. It is not an
atomic create-if-absent, so these tests pin the property that matters: after any interleaving of two
consumers of the same approval, no more than one of them returns, and when both records land neither does.
The deployment workflow's concurrency group additionally serialises runs.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_linked_recovery_receipt import Hub, ar  # noqa: E402


class RacingHub(Hub):
    """Runs a hook just before the next record is created, to place another consumer's steps in the gap."""

    def __init__(self):
        super().__init__()
        self.before_post = []

    def __call__(self, path, method="GET", body=None):
        if path.endswith("/deployments") and method == "POST" and self.before_post:
            self.before_post.pop(0)()
        return super().__call__(path, method, body)


def attempt(receipt, outcomes, name):
    try:
        receipt.consume()
        outcomes[name] = "proceeded"
    except ValueError:
        outcomes[name] = "refused"


class ConsumeRaceTests(unittest.TestCase):
    def test_both_records_land_before_either_recheck_so_neither_proceeds(self):
        hub, out = RacingHub(), {}
        a, b = hub.receipt("rollout", run="777"), hub.receipt("rollout", run="778")
        hub.before_post.append(lambda: attempt_post_only(hub, b))
        attempt(a, out, "a")
        self.assertEqual(out["a"], "refused")
        self.assertEqual(len(hub.deployments), 2)

    def test_second_consumer_that_checks_after_the_first_record_is_refused(self):
        hub, out = RacingHub(), {}
        a, b = hub.receipt("rollout", run="777"), hub.receipt("rollout", run="778")
        attempt(a, out, "a")
        attempt(b, out, "b")
        self.assertEqual((out["a"], out["b"]), ("proceeded", "refused"))
        self.assertEqual(len(hub.deployments), 1)

    def test_nested_consumer_inside_the_gap_proceeds_only_if_alone_and_the_outer_one_is_refused(self):
        hub, out = RacingHub(), {}
        a, b = hub.receipt("rollout", run="777"), hub.receipt("rollout", run="778")
        hub.before_post.append(lambda: attempt(b, out, "b"))
        attempt(a, out, "a")
        self.assertEqual(out["a"], "refused")  # its own re-check sees two records
        self.assertNotEqual(list(out.values()), ["proceeded", "proceeded"])
        self.assertLessEqual(list(out.values()).count("proceeded"), 1)

    def test_recovery_marker_is_equally_single_use_under_interleaving(self):
        hub, out = RacingHub(), {}
        hub.receipt("rollout", run="777").consume()
        r1 = hub.receipt("recover", run="777", cls=ar.LinkedRecoveryReceipt)
        r2 = hub.receipt("recover", run="777", cls=ar.LinkedRecoveryReceipt)
        hub.before_post.append(lambda: attempt_post_only(hub, r2))
        attempt(r1, out, "r1")
        self.assertEqual(out["r1"], "refused")
        self.assertLessEqual(list(out.values()).count("proceeded"), 1)


def attempt_post_only(hub, receipt):
    """The other consumer passes its pre-check and creates its record, but has not re-checked yet."""
    receipt.verify()
    hub.deployments.append({"id": len(hub.deployments) + 1, "payload": {
        "authorization": receipt.marker, "manifest_sha256": receipt.digest, "operation": receipt.operation,
        "run_id": receipt.run, "run_attempt": 1, "caller_sha": receipt.caller}})


if __name__ == "__main__":
    unittest.main()
