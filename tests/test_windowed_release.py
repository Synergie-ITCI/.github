"""v39: migration grants and the API registration grant are separated by ABSOLUTE time inside one policy written once. DB-free, nothing touches AWS."""

import copy
import json
import sys
import unittest
from datetime import datetime, timedelta, UTC
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))
sys.path.insert(0, str(ROOT / "tests"))

import api_only_runner as runner  # noqa: E402
import migration_step as ms  # noqa: E402
import release_binder as rb  # noqa: E402
from test_release_binder import MTD, FakeIam, manifest, mig  # noqa: E402

NOW = datetime(2026, 12, 24, 19, 0, tzinfo=UTC)
EXP = "2026-12-24T20:59:00Z"          # 119 min after NOW: inside the bounded window
T1 = (NOW + timedelta(seconds=rb.BIND_TO_RUN_GAP_SECONDS + ms.MIGRATION_ALLOWANCE)).strftime(rb.STAMP)
T2 = (datetime.strptime(T1, rb.STAMP).replace(tzinfo=UTC) + timedelta(seconds=rb.SEPARATION_SECONDS)).strftime(rb.STAMP)


def active(statement, moment):
    """The aws:CurrentTime part of IAM condition evaluation for one statement at one instant."""
    cond = statement.get("Condition", {})
    lt = cond.get("DateLessThan", {}).get("aws:CurrentTime")
    gt = cond.get("DateGreaterThan", {}).get("aws:CurrentTime")
    return (lt is None or moment < rb._parse(lt)) and (gt is None or moment > rb._parse(gt))


class WindowTests(unittest.TestCase):
    def test_constants_are_in_sync_with_the_runner_gate(self):
        self.assertEqual((ms.REGISTER_SEPARATION_SECONDS, ms.BIND_TO_RUN_GAP_SECONDS), (rb.SEPARATION_SECONDS, rb.BIND_TO_RUN_GAP_SECONDS))

    def test_windows_are_derived_from_the_bind_time_and_the_migration_allowance(self):
        reg, run, pas = rb.render_bindings(mig(), EXP, now=NOW)
        self.assertEqual(run["Condition"]["DateLessThan"], {"aws:CurrentTime": T1})
        self.assertEqual(pas["Condition"]["DateLessThan"], {"aws:CurrentTime": T1})
        self.assertEqual(reg["Condition"]["DateGreaterThan"], {"aws:CurrentTime": T2})
        self.assertEqual(reg["Condition"]["DateLessThan"], {"aws:CurrentTime": EXP})
        self.assertEqual((datetime.strptime(T2, rb.STAMP) - datetime.strptime(T1, rb.STAMP)).seconds, rb.SEPARATION_SECONDS)

    def test_a_release_without_a_migration_is_unchanged(self):
        (reg,) = rb.render_bindings(manifest(), EXP, now=NOW)
        self.assertNotIn("DateGreaterThan", reg["Condition"])

    def test_the_migration_and_registration_grants_are_never_active_together_by_construction(self):
        reg, run, pas = rb.render_bindings(mig(), EXP, now=NOW)
        start = NOW
        skew = timedelta(seconds=rb.SEPARATION_SECONDS - 1)         # even if two AWS services' clocks disagree by almost the whole margin
        for second in range(0, 7300):
            t = start + timedelta(seconds=second)
            self.assertFalse((active(run, t) or active(pas, t)) and active(reg, t + skew), t)
            self.assertFalse((active(run, t + skew) or active(pas, t + skew)) and active(reg, t), t)
        self.assertTrue(active(run, NOW) and active(pas, NOW) and not active(reg, NOW))           # migration phase
        self.assertTrue(not active(run, rb._parse(T1) + timedelta(seconds=1)) and not active(reg, rb._parse(T1) + timedelta(seconds=1)))   # the gap: nothing
        self.assertTrue(active(reg, rb._parse(T2) + timedelta(seconds=1)) and not active(run, rb._parse(T2) + timedelta(seconds=1)))      # deploy phase

    def test_an_approval_window_too_short_for_migration_separation_and_deploy_is_refused(self):
        with self.assertRaises(rb.BinderRefusal):
            rb.render_bindings(mig(), "2026-12-24T19:59:00Z", now=NOW)

    def test_the_time_disjoint_invariant_is_checked_on_every_live_document(self):
        reg, run, pas = rb.render_bindings(mig(), EXP, now=NOW)
        base = copy.deepcopy(rb.static_statements())
        doc = lambda extra: {"Version": "2012-10-17", "Statement": base + extra}
        rb.live_state(doc([reg, run, pas]))
        early = copy.deepcopy(reg)
        early["Condition"]["DateGreaterThan"]["aws:CurrentTime"] = (rb._parse(T1) + timedelta(seconds=rb.SEPARATION_SECONDS - 1)).strftime(rb.STAMP)
        unbounded = copy.deepcopy(reg)
        del unbounded["Condition"]["DateGreaterThan"]
        skewed = copy.deepcopy(pas)
        skewed["Condition"]["DateLessThan"]["aws:CurrentTime"] = (rb._parse(T1) + timedelta(seconds=1)).strftime(rb.STAMP)
        for bad in ([early, run, pas], [unbounded, run, pas], [reg, run, skewed], [reg, run], [reg, pas], [run, pas], [reg, run, pas, copy.deepcopy(pas)]):
            with self.assertRaises(rb.BinderRefusal):
                rb.live_state(doc(bad))


class BindTests(unittest.TestCase):
    def test_one_write_holds_both_time_separated_phases_and_reads_back(self):
        aws = FakeIam()
        out = rb.bind(aws, mig(), EXP, now=NOW)
        self.assertEqual(len(aws.writes), 1)                                  # no second write, no revoke, no wait: nothing to propagate between phases
        self.assertEqual((out["migration_until"], out["registration_not_before"]), (T1, T2))
        self.assertEqual([s["Sid"] for s in aws.doc["Statement"][-3:]], [rb.RELEASE_SID, rb.RUN_SID, rb.PASS_SID])
        self.assertEqual(rb.assert_binding_current(aws, mig(), now=NOW), EXP)
        self.assertEqual(rb.assert_binding_current(aws, mig(), now=NOW + timedelta(minutes=55)), EXP)     # the deploy-side check later in the same window
        with self.assertRaises(rb.BinderRefusal):
            rb.assert_binding_current(aws, mig(MTD.replace(":7", ":8")), now=NOW)
        with self.assertRaises(rb.BinderRefusal):
            rb.assert_binding_current(aws, manifest(), now=NOW)
        with self.assertRaises(rb.BinderRefusal):
            rb.assert_binding_current(aws, mig(), now=NOW + timedelta(hours=3))

    def test_a_tampered_window_is_refused_by_the_deploy_side_check(self):
        aws = FakeIam()
        rb.bind(aws, mig(), EXP, now=NOW)
        for sid, key in ((rb.RELEASE_SID, "DateGreaterThan"), (rb.RUN_SID, "DateLessThan")):
            doc = copy.deepcopy(aws.doc)
            st = [s for s in doc["Statement"] if s["Sid"] == sid][0]
            st["Condition"][key]["aws:CurrentTime"] = "2026-12-24T20:30:00Z"
            with self.assertRaises(rb.BinderRefusal):
                rb.assert_binding_current(FakeIam(statements=doc["Statement"]), mig(), now=NOW)

    def test_a_previous_live_statement_blocks_a_new_migration_binding_until_it_expired(self):
        aws = FakeIam()
        rb.bind(aws, mig(), EXP, now=NOW)
        with self.assertRaises(rb.BinderRefusal):
            rb.bind(aws, mig(), EXP, now=NOW + timedelta(minutes=5))
        later = NOW + timedelta(hours=2, minutes=5)
        rb.bind(aws, mig(), "2026-12-24T23:00:00Z", now=later)
        aws2 = FakeIam()
        rb.bind(aws2, manifest(), EXP, now=NOW)
        with self.assertRaises(rb.BinderRefusal):                             # even a live registration must not meet a new migration grant on a stale replica
            rb.bind(aws2, mig(), EXP, now=NOW + timedelta(minutes=5))

    def test_the_no_migration_release_rebinds_as_before(self):
        aws = FakeIam()
        rb.bind(aws, manifest(), EXP, now=NOW)
        rb.bind(aws, manifest(), EXP, now=NOW + timedelta(minutes=5))


class GateTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(ms, "_now_stamp", lambda: "2026-12-24T19:00:00Z")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.td = {"group": "/synergie/fieldzilla/production/migration", "prefix": "migration"}
        self.boundary = json.loads(rb.BOUNDARY_DOCUMENT.read_text())

    def aws(self, iam):
        def call(service, action, request):
            if action == "get-policy":
                return {"Policy": {"DefaultVersionId": "v1"}}
            if action == "get-policy-version":
                return {"PolicyVersion": {"Document": self.boundary}}
            return iam(service, action, request)
        return call

    def test_the_gate_accepts_the_time_separated_binding_and_refuses_overlapping_registrations(self):
        iam = FakeIam()
        rb.bind(iam, mig(), EXP, now=NOW)
        self.assertEqual(ms.iam_gate(self.aws(iam), {"migration_task_definition": MTD}, self.td)["run_task_resource"], MTD)
        for start in (None, T1, (rb._parse(T1) + timedelta(seconds=rb.SEPARATION_SECONDS - 1)).strftime(rb.STAMP)):
            doc = copy.deepcopy(iam.doc["Statement"])
            reg = [s for s in doc if s["Sid"] == rb.RELEASE_SID][0]
            if start is None:
                del reg["Condition"]["DateGreaterThan"]
            else:
                reg["Condition"]["DateGreaterThan"]["aws:CurrentTime"] = start
            with self.assertRaisesRegex(ms.MigrationStop, "RegisterTaskDefinition", msg=str(start)):
                ms.iam_gate(self.aws(FakeIam(statements=doc)), {"migration_task_definition": MTD}, self.td)
        wide = copy.deepcopy(iam.doc["Statement"]) + [{"Sid": "X", "Effect": "Allow", "Action": "ecs:Register*", "Resource": "*"}]
        with self.assertRaisesRegex(ms.MigrationStop, "RegisterTaskDefinition"):
            ms.iam_gate(self.aws(FakeIam(statements=wide)), {"migration_task_definition": MTD}, self.td)


class RunnerTests(unittest.TestCase):
    def bound(self):
        aws = FakeIam()
        rb.bind(aws, mig(), EXP, now=NOW)
        return aws

    def test_the_migration_must_fit_inside_its_grant_before_anything_starts(self):
        aws = self.bound()
        t1 = rb._parse(T1).timestamp()
        runner.assert_migration_fits(aws, now=lambda: t1 - ms.MIGRATION_ALLOWANCE - 1)
        for late in (t1 - ms.MIGRATION_ALLOWANCE + 1, t1, t1 + 10):
            with self.assertRaises(runner.UnsafeRollout):
                runner.assert_migration_fits(aws, now=lambda late=late: late)
        plain = FakeIam()
        rb.bind(plain, manifest(), EXP, now=NOW)
        with self.assertRaises(runner.UnsafeRollout):
            runner.assert_migration_fits(plain, now=lambda: t1 - 10000)

    def test_the_wait_ends_just_after_the_registration_window_opens(self):
        aws, slept = self.bound(), []
        t2 = rb._parse(T2).timestamp()
        waited = runner.wait_for_registration_window(aws, sleep=slept.append, now=lambda: t2 - 100)
        self.assertEqual((waited, slept), (105, [105]))
        self.assertEqual(runner.wait_for_registration_window(aws, sleep=slept.append, now=lambda: t2 + 10), 0)
        plain = FakeIam()
        rb.bind(plain, manifest(), EXP, now=NOW)
        self.assertEqual(runner.wait_for_registration_window(plain, sleep=slept.append, now=lambda: 0), 0)
        with self.assertRaises(runner.UnsafeRollout):                       # would outlive the run's deadline: stop, prior API untouched
            runner.wait_for_registration_window(aws, sleep=slept.append, now=lambda: t2 - 100, deadline=runner.Deadline(time_left(50)))

    def test_the_run_budget_covers_the_migration_the_separation_and_the_bind_gap(self):
        self.assertEqual(runner.migration_extra({"compatible_expansion": {"x": 1}}), ms.MIGRATION_ALLOWANCE + rb.SEPARATION_SECONDS + rb.BIND_TO_RUN_GAP_SECONDS + 60)
        self.assertEqual(runner.migration_extra({}), 0)

    def test_execute_migrates_then_waits_then_registers_in_that_order_and_never_early(self):
        import contextlib
        order = []
        aws = self.bound()
        receipt = mock.Mock()
        receipt.consume = lambda: order.append("consume")

        def migrate(a, m, *, authorize, probe, sleep):
            order.append("migrate")
            authorize()
            return {"status": "upgraded", "head": "20261225_0114"}

        def begin(snapshot, manifest, prior, *, authorize, read_snapshot, aws, on_registered):
            order.append("register")
            raise runner.UnsafeRollout("stop after the first registration")

        with contextlib.ExitStack() as stack:
            for name, value in dict(require_certified=lambda m: None, snap=lambda a, m: {}, preflight=lambda s, m: None, is_generic=lambda m: True,
                                    expansion_result=lambda m: ({"revision": "20261225_0114"}, None, None), expansion_probe=lambda *a, **k: [],
                                    online_migrate=migrate, begin=begin,
                                    wait_for_registration_window=lambda a, **k: order.append("wait") or 0,
                                    assert_migration_fits=lambda a, **k: order.append("fits")).items():
                stack.enter_context(mock.patch.object(runner, name, value))
            wrapped = mock.MagicMock(side_effect=lambda svc, act, req=None: aws(svc, act, req) if svc == "iam" else {})
            manifest_ = dict(mig(), prior_api_task_definition="arn:prior")
            manifest_["compatible_expansion"] = dict(manifest_["compatible_expansion"], revision="20261225_0114")
            with self.assertRaises(runner.UnsafeRollout):
                runner.execute(manifest_, receipt, wrapped, deadline=runner.Deadline(None))
        self.assertEqual(order, ["fits", "migrate", "consume", "wait", "register"])


def time_left(seconds):
    import time
    return time.monotonic() + seconds


if __name__ == "__main__":
    unittest.main()
