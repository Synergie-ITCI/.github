"""A migration-bearing release is authorised from the exact reviewed chain, with no central record."""

import hashlib
import sys
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from issued_windows import verify_issued_windows  # noqa: E402
from migration_graph import Graph, parse_migration  # noqa: E402
from migration_release import derive_chain  # noqa: E402
from release_identity import derive_release, release_summary, verify_release_identity  # noqa: E402

SCOPE = {"release_pr": 9, "source_sha": "a" * 40, "base_sha": "b" * 40, "members": [{"pr": 9, "head_sha": "c" * 40, "files": ["f"], "commits": ["d" * 40]}], "files": ["f"]}


def scope_ok(*_a, **_k):
    return SCOPE


def identity(m, h, count=1, scope=scope_ok):
    return derive_release(m, api=None, scope_verifier=scope, chain_hooks=h, binding={"migration_count": count})


def verify(m, h, count=1, scope=scope_ok):
    return verify_release_identity(m, api=None, scope_verifier=scope, chain_hooks=h, binding={"migration_count": count})

NOW = datetime(2026, 12, 21, 22, 0, tzinfo=UTC)
A, B = "a" * 40, "b" * 40
V = "apps/api/alembic/versions/"


def src(rev, down, body=None):
    body = body if body is not None else (
        f'TABLE = "t_{rev}"\n\ndef upgrade():\n    op.create_table(TABLE, sa.Column("id", sa.Integer()))\n'
        '    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")\n\ndef downgrade():\n    op.drop_table(TABLE)\n')
    return f"{rev}_m.py", f'revision = "{rev}"\ndown_revision = {down!r}\n{body}'.encode()


FILES = dict(
    [src("20260730_0001", None), src("20260909_0041", "20260730_0001"),
     src("20261221_0110", "20260730_0001"), src("20261222_0111", "20261221_0110")])
FILES3 = dict(FILES, **dict([src("20261223_0112", "20261222_0111")]))
BEFORE = ["20260909_0041", "20261221_0110"]


def manifest(after, sql=None, before=BEFORE):
    m = {"scope": "production", "operation": "rollout", "promotion_pr": 9, "base_sha": B,
         "application": {"source_sha": A},
         "expires_at": (NOW + timedelta(hours=2)).isoformat().replace("+00:00", "Z"),
         "review_authorizations": {"baseline": None, "sql": sql},
         "database": {"name": "fieldzilla_production", "role": "pmp_fieldzilla_prod_migrator",
                      "before": before, "after": after}}
    return m


def hooks(files=FILES, changed=("20261222_0111_m.py",), base_has=(), data=None):
    graph = Graph([parse_migration(n, d) for n, d in files.items()])
    rows = [{"filename": V + n, "status": "added"} for n in changed]

    def read(_api, path, ref):
        name = path.rsplit("/", 1)[1]
        if ref == B and name not in base_has:
            raise ValueError("absent on base")
        return (data or files)[name]

    return dict(load=lambda *_: graph, read=read, files=lambda *_: rows)


AFTER = ["20260909_0041", "20261222_0111"]


class GenericMigrationTests(unittest.TestCase):
    def good(self, **kw):
        h = hooks(**kw)
        chain, added = derive_chain(manifest(AFTER), api=None, **h)
        return chain, h

    def test_chain_is_derived_and_bound_with_scope_risk_and_database(self):
        chain, h = self.good()
        self.assertEqual([c["revision"] for c in chain], ["20261222_0111"])
        self.assertEqual(chain[0]["sha256"], hashlib.sha256(FILES["20261222_0111_m.py"]).hexdigest())
        self.assertEqual(chain[0]["risk"], "routine")
        derived = identity(manifest(AFTER), h)
        m = manifest(AFTER, derived["identity"])
        self.assertEqual(verify(m, h)["identity"], derived["identity"])
        text = release_summary(derived)
        self.assertIn("20261222_0111", text)
        self.assertIn("risk **routine**", text)
        self.assertIn(derived["identity"], text)

    def test_changed_scope_changes_the_identity_and_invalidates_the_approval(self):
        _chain, h = self.good()
        ident = identity(manifest(AFTER), h)["identity"]
        other = dict(SCOPE, members=SCOPE["members"] + [{"pr": 10, "head_sha": "e" * 40, "files": ["g"], "commits": []}])
        with self.assertRaisesRegex(ValueError, "differs"):
            verify(manifest(AFTER, ident), h, scope=lambda *_a, **_k: other)
        m = manifest(AFTER, ident)
        m["application"] = {"source_sha": "f" * 40}  # candidate changed after approval
        self.assertNotEqual(identity(m, h)["identity"], ident)

    def test_changed_identity_or_content_is_rejected(self):
        chain, h = self.good()
        for sql in ("release:" + "0" * 64, "chain:" + "0" * 64, None, "b8dda10f-97a2-4a59-add0-237fb70c78d3"):
            with self.subTest(sql=sql), self.assertRaises(ValueError):
                verify(manifest(AFTER, sql), h)
        altered = dict(FILES)
        altered["20261222_0111_m.py"] += b"# changed after approval\n"
        h2 = hooks(files=FILES, data=altered)
        ident = identity(manifest(AFTER), h)["identity"]
        with self.assertRaises(ValueError):
            verify(manifest(AFTER, ident), h2)

    def test_unapproved_extra_migration_or_edit_is_rejected(self):
        _chain, h0 = self.good()
        ident = identity(manifest(AFTER), h0)["identity"]
        with self.assertRaises(ValueError):  # extra added migration not in chain/after
            verify(manifest(AFTER, ident), hooks(changed=("20261222_0111_m.py", "20261223_0112_m.py")), count=2)
        h = hooks()
        rows = [{"filename": V + "20261222_0111_m.py", "status": "added"},
                {"filename": V + "20260909_0041_m.py", "status": "modified"}]
        h["files"] = lambda *_: rows
        with self.assertRaises(ValueError):
            verify(manifest(AFTER, ident), h)

    def test_qa_count_mismatch_and_delete_are_rejected(self):
        _chain, h = self.good()
        ident = identity(manifest(AFTER), h)["identity"]
        with self.assertRaises(ValueError):
            verify(manifest(AFTER, ident), h, count=0)
        bad = dict(FILES)
        bad["20261222_0111_m.py"] += b'\n    op.execute("DELETE FROM t")\n'
        with self.assertRaisesRegex(ValueError, "enhanced audited review"):
            derive_chain(manifest(AFTER), api=None, **hooks(files=bad))

    def test_unexpected_database_state_is_rejected(self):
        h = hooks()
        for before, after in ((["20260909_0041", "20269999_0001"], AFTER),
                              (BEFORE, ["20260909_0041", "20261223_0112"]),
                              (["20260909_0041"], AFTER)):
            with self.subTest(before=before), self.assertRaises(ValueError):
                derive_chain(manifest(after, before=before), api=None, **h)

    def test_multi_step_chain_in_order_and_integrated_migration(self):
        after = ["20260909_0041", "20261223_0112"]
        h = hooks(files=FILES3, changed=("20261223_0112_m.py",), base_has=("20261222_0111_m.py",))
        chain, _ = derive_chain(manifest(after), api=None, **h)
        self.assertEqual([c["revision"] for c in chain], ["20261222_0111", "20261223_0112"])
        h = hooks(files=FILES3, changed=("20261223_0112_m.py",))  # 0111 neither in PR nor on base
        with self.assertRaises(ValueError):
            derive_chain(manifest(after), api=None, **h)

    def test_migration_free_manifest_cannot_use_chain_route(self):
        with self.assertRaises(ValueError):
            derive_chain(manifest(BEFORE), api=None, **hooks())

    def test_route_requires_the_qa_proof_marker(self):
        with self.assertRaisesRegex(ValueError, "Exact central review identities"):
            verify_issued_windows(manifest(AFTER, "release:" + "0" * 64), api=lambda p: [],
                                  activated_policies={}, now=NOW)


if __name__ == "__main__":
    unittest.main()
