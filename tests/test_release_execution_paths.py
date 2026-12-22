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
from release_identity import derive_release  # noqa: E402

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
                              now=NOW, scope_verifier=(od.SCOPE_FN if scope_ok else scope))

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
        m = gm.manifest(self.AFTER)
        m["promotion_pr"], m["base_sha"], m["application"] = 1318, od.B, {"source_sha": od.A}
        self.ident = derive_release(m, api=None, scope_verifier=gm.scope_ok, chain_hooks=self.hooks,
                                    binding={"migration_count": 1})["identity"]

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
                now=gm.NOW, scope_verifier=(gm.scope_ok if scope_ok else scope), chain_hooks=self.hooks,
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
        m, r = self.manifest("release:" + "0" * 64), Receipt()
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


class RealReceiptBindsScope(unittest.TestCase):
    """The real ApprovalReceipt (GitHub comment protocol faked) binds the exact manifest, so the
    release identity inside it (scope, chain, database) is what the approval covers."""

    def setUp(self):
        import json

        from approval_receipts import ApprovalReceipt
        from execution_gate import approval_text, manifest_digest

        self.ApprovalReceipt = ApprovalReceipt
        m = od.manifest(1318, od.A, od.B)
        self.raw = json.dumps(m, sort_keys=True).encode()
        self.other_raw = json.dumps(
            dict(m, review_authorizations={"baseline": None, "sql": "release:" + "1" * 64}), sort_keys=True).encode()
        now = datetime.now(UTC)
        self.expiry = (now + timedelta(minutes=30)).isoformat()
        created = (now - timedelta(minutes=1)).isoformat()
        self.comment = {
            "id": 123, "user": {"login": "SaurabhVermaIN", "id": 52234089}, "author_association": "OWNER",
            "issue_url": "https://api.github.com/repos/Synergie-ITCI/programme-management-platform/issues/1318",
            "created_at": created, "updated_at": created,
            "body": approval_text("rollout", manifest_digest(self.raw), self.expiry),
        }
        self.rows, self.posts = [], 0

    def api(self, path, method="GET", payload=None):
        if "environments/" in path:
            return {"protection_rules": []}
        if path.endswith("issues/comments/123"):
            return self.comment
        if "deployments?" in path:
            return self.rows
        if method == "POST" and path.endswith("/deployments"):
            self.posts += 1
            row = {"id": self.posts, **payload}
            self.rows.append(row)
            return row
        raise AssertionError(path)

    def receipt(self, raw):
        return self.ApprovalReceipt(api=self.api, raw_manifest=raw, operation="rollout", promotion_pr=1318,
                                    comment_id=123, expires_at=self.expiry, caller_sha="a" * 40,
                                    run_id="456", run_attempt="1")

    def test_approval_of_one_scope_cannot_release_a_different_scope(self):
        with self.assertRaises(ValueError):
            self.receipt(self.other_raw).consume()
        self.assertEqual(self.posts, 0)

    def test_exact_manifest_consumes_once_and_runs_through_the_real_receipt(self):
        m = od.manifest(1318, od.A, od.B)
        receipt = self.receipt(self.raw)
        run(m, receipt, ordinary_authority(m))
        self.assertEqual(self.posts, 1)
        self.assertIn("start", Engine.log)
        with self.assertRaises(ValueError):
            self.receipt(self.raw).verify()  # replay by another run
        with self.assertRaises(ValueError):
            receipt.consume()


if __name__ == "__main__":
    unittest.main()
