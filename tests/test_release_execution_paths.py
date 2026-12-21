"""End-to-end authorisation + execution paths, with fakes only (no AWS, no GitHub, no production).

Real code under test: qa-evidence markers -> verify_issued_windows (ordinary / migration route,
candidate scope, derived DB revisions) -> ContextBoundReceipt -> application_runner.execute_production.
Faked: the cloud engine and the one-use receipt store (their own behaviour is covered by
test_production_application_executor / test_production_approval_receipts).
"""

import sys
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))
sys.path.insert(0, str(ROOT / "tests"))

import test_generic_migration_release as gm  # noqa: E402
import test_ordinary_release_authorisation as od  # noqa: E402
from application_runner import ContextBoundReceipt, execute_production  # noqa: E402
from issued_windows import verify_issued_windows  # noqa: E402
from migration_release import chain_identity, derive_chain  # noqa: E402

NOW = od.NOW


class Receipt:
    """One-use Gate D receipt: valid only until consumed."""

    def __init__(self, approved=True):
        self.approved, self.consumed = approved, False

    def verify(self):
        if not self.approved or self.consumed:
            raise ValueError("Gate D approval is missing, used or replayed")

    def consume(self):
        self.verify()
        self.consumed = True


class Engine:
    log = []

    def __init__(self, manifest, *, aws, authorize, journal):
        self.authorize, self.fail_on = authorize, aws

    def _step(self, name):
        if self.fail_on == name:
            raise RuntimeError(f"{name} failed")
        Engine.log.append(name)

    def preflight(self):
        self.authorize()  # nothing is mutated before authority is proven
        self._step("preflight")

    def prepare(self): self._step("prepare")
    def attest_database(self, phase): self._step(f"attest_{phase}")
    def record(self, *a, **k): Engine.log.append("record")
    def migrate(self): self._step("migrate")
    def start(self): self._step("start")
    def wait_runtime(self): return {}
    def restore_worker(self): self._step("restore_worker")
    def wait_worker(self): return {}
    def close(self): Engine.log.append("closed")


def run(manifest, receipt, authority, fail_on=None):
    Engine.log = []
    bound = ContextBoundReceipt(receipt, authority)
    manifest = dict(manifest, prior_tasks={"api": "a", "admin-web": "b", "worker": "c"}, worker_digest="sha256:x")
    try:
        return execute_production(manifest, bound, None, aws=fail_on, executor=Engine)
    finally:
        pass


def ordinary_authority(manifest, scope_ok=True):
    def scope(*_a, **_k):
        if not scope_ok:
            raise ValueError("Candidate contains unapproved work")

    def authority():
        verify_issued_windows(manifest, api=od.api_without_sql, activated_policies=dict(od.MARK),
                              now=NOW, scope_verifier=scope)

    return authority


class OrdinaryPath(unittest.TestCase):
    def manifest(self):
        return od.manifest(1318, od.A, od.B)

    def test_valid_release_consumes_the_approval_once_and_skips_migration(self):
        m, r = self.manifest(), Receipt()
        run(m, r, ordinary_authority(m))
        self.assertTrue(r.consumed)
        self.assertEqual(Engine.log[:6], ["preflight", "prepare", "attest_before", "attest_after", "record", "start"][:6])
        self.assertNotIn("migrate", Engine.log)
        self.assertEqual(Engine.log[-1], "closed")

    def test_replay_of_a_consumed_approval_is_rejected_before_any_mutation(self):
        m, r = self.manifest(), Receipt()
        run(m, r, ordinary_authority(m))
        with self.assertRaisesRegex(ValueError, "replayed"):
            run(m, r, ordinary_authority(m))
        self.assertNotIn("prepare", Engine.log)

    def test_no_human_approval_means_no_execution_even_with_valid_evidence(self):
        m = self.manifest()
        with self.assertRaisesRegex(ValueError, "Gate D"):
            run(m, Receipt(approved=False), ordinary_authority(m))
        self.assertEqual([x for x in Engine.log if x not in {"closed"}], [])

    def test_invalid_evidence_blocks_with_a_valid_approval(self):
        m = self.manifest()
        m["database"]["before"] = m["database"]["after"] = ["20260909_0041", "20261126_0081"]  # stale/unexpected
        r = Receipt()
        with self.assertRaises(ValueError):
            run(m, r, ordinary_authority(m))
        self.assertFalse(r.consumed)

    def test_unrelated_or_unapproved_work_in_the_candidate_is_rejected(self):
        m, r = self.manifest(), Receipt()
        with self.assertRaisesRegex(ValueError, "unapproved work"):
            run(m, r, ordinary_authority(m, scope_ok=False))
        self.assertFalse(r.consumed)

    def test_live_database_mismatch_stops_before_services_start(self):
        m, r = self.manifest(), Receipt()
        with self.assertRaisesRegex(RuntimeError, "attest_before"):
            run(m, r, ordinary_authority(m), fail_on="attest_before")
        self.assertNotIn("start", Engine.log)
        self.assertEqual(Engine.log[-1], "closed")

    def test_failure_after_prepare_closes_the_engine_and_never_starts_services(self):
        m = self.manifest()
        with self.assertRaises(RuntimeError):
            run(m, Receipt(), ordinary_authority(m), fail_on="attest_after")
        self.assertNotIn("start", Engine.log)


class MigrationPath(unittest.TestCase):
    AFTER = gm.AFTER

    def setUp(self):
        self.hooks = gm.hooks()
        chain, _ = derive_chain(gm.manifest(self.AFTER), api=None, **self.hooks)
        self.ident = chain_identity(chain)

    def manifest(self, sql=None):
        m = gm.manifest(self.AFTER, sql or self.ident)
        m["promotion_pr"], m["base_sha"], m["application"] = 1318, od.B, {"source_sha": od.A}
        return m

    def authority(self, m, count=1, scope_ok=True):
        def scope(*_a, **_k):
            if not scope_ok:
                raise ValueError("Candidate contains unapproved work")

        def authority():
            verify_issued_windows(
                m, api=None, activated_policies={"__generic_migration__": True, "__qa_binding__": {"migration_count": count}},
                now=gm.NOW, scope_verifier=scope, chain_hooks=self.hooks,
            )
        return authority

    def test_valid_chain_release_migrates_exactly_once_after_approval(self):
        m, r = self.manifest(), Receipt()
        run(m, r, self.authority(m))
        self.assertTrue(r.consumed)
        self.assertIn("migrate", Engine.log)
        self.assertLess(Engine.log.index("prepare"), Engine.log.index("migrate"))
        self.assertLess(Engine.log.index("migrate"), Engine.log.index("start"))

    def test_changed_chain_after_approval_is_rejected(self):
        m, r = self.manifest("chain:" + "0" * 64), Receipt()
        with self.assertRaisesRegex(ValueError, "differs"):
            run(m, r, self.authority(m))
        self.assertFalse(r.consumed)
        self.assertNotIn("migrate", Engine.log)

    def test_unapproved_extra_migration_database_mismatch_and_unrelated_work_are_rejected(self):
        m = self.manifest()
        for label, authority in (
            ("qa count differs", self.authority(m, count=2)),
            ("unrelated candidate", self.authority(m, scope_ok=False)),
        ):
            with self.subTest(label), self.assertRaises(ValueError):
                run(m, Receipt(), authority)
            self.assertNotIn("migrate", Engine.log)
        bad = self.manifest()
        bad["database"]["before"] = ["20260909_0041", "20269999_0001"]
        with self.assertRaises(ValueError):
            run(bad, Receipt(), self.authority(bad))

    def test_migration_failure_stops_before_start_and_does_not_roll_back_the_database(self):
        m = self.manifest()
        with self.assertRaisesRegex(RuntimeError, "migrate"):
            run(m, Receipt(), self.authority(m), fail_on="migrate")
        self.assertNotIn("start", Engine.log)
        self.assertNotIn("rollback_database", Engine.log)  # recovery is forward-only, see executor tests


if __name__ == "__main__":
    unittest.main()
