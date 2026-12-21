"""Expected database revisions are derived from the reviewed migration graph."""

import base64
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from migration_graph import Graph, load_graph, parse_migration, verify_database_transition  # noqa: E402

SHA = "a" * 40


def source(rev, down, depends=None):
    text = f'revision = "{rev}"\ndown_revision = {down!r}\n'
    if depends:
        text += f"depends_on = {depends!r}\n"
    return f"{rev}_m.py", text.encode()


def graph_of(*files):
    return Graph([parse_migration(*item) for item in files])


# two heads, as in production: 0041 branch and 0110 line
FILES = [
    source("20260730_0001", None),
    source("20260909_0041", "20260730_0001"),
    source("20261126_0081", "20260730_0001"),
    source("20261221_0110", "20261126_0081"),
]


def manifest(before, after):
    return {
        "application": {"source_sha": SHA},
        "database": {"name": "d", "role": "r", "before": before, "after": after},
    }


def check(before, after, files=FILES):
    return verify_database_transition(
        manifest(before, after), api=None, load=lambda _api, _sha: graph_of(*files)
    )


class MigrationGraphTests(unittest.TestCase):
    def test_heads_and_migration_free_release(self):
        heads = ["20260909_0041", "20261221_0110"]
        self.assertEqual(graph_of(*FILES).heads, heads)
        self.assertEqual(check(heads, heads), [])

    def test_stale_expected_revisions_are_rejected(self):
        with self.assertRaises(ValueError):
            check(["20260909_0041", "20261126_0081"], ["20260909_0041", "20261126_0081"])

    def test_migration_free_claim_with_new_migration_is_rejected(self):
        files = FILES + [source("20261222_0111", "20261221_0110")]
        old = ["20260909_0041", "20261221_0110"]
        with self.assertRaises(ValueError):
            check(old, old, files)

    def test_approved_migration_advances_and_lists_pending(self):
        files = FILES + [source("20261222_0111", "20261221_0110")]
        pending = check(["20260909_0041", "20261221_0110"], ["20260909_0041", "20261222_0111"], files)
        self.assertEqual([p.revision for p in pending], ["20261222_0111"])

    def test_after_state_must_be_the_graph_heads(self):
        with self.assertRaises(ValueError):
            check(["20260909_0041", "20261126_0081"], ["20260909_0041", "20261221_0110"][:1] + ["20261126_0081"])

    def test_unknown_or_divergent_start_state_is_rejected(self):
        heads = ["20260909_0041", "20261221_0110"]
        with self.assertRaises(ValueError):
            check(["20260909_0041", "20269999_0001"], heads)
        with self.assertRaises(ValueError):  # ancestor listed beside its descendant
            check(["20261126_0081", "20261221_0110"], heads)

    def test_lagging_database_lists_every_pending_migration(self):
        pending = check(["20260909_0041"], ["20260909_0041", "20261221_0110"])
        self.assertEqual([p.revision for p in pending], ["20261126_0081", "20261221_0110"])

    def test_malformed_migrations_are_rejected(self):
        for name, data in (
            ("20260101_0001_x.py", b'revision = "20260101_0002"\ndown_revision = None\n'),
            ("20260101_0001_x.py", b'revision = "20260101_0001"\ndown_revision = compute()\n'),
            ("20260101_0001_x.py", b'revision = "20260101_0001"\n'),
            ("bad.py", b""),
        ):
            with self.assertRaises(ValueError):
                parse_migration(name, data)
        with self.assertRaises(ValueError):
            graph_of(source("20260101_0001", "20260101_0000"))

    def test_load_graph_reads_exact_commit_via_api(self):
        calls = []

        def api(path):
            calls.append(path)
            if "/contents/" in path:
                return [{"name": n, "type": "file", "sha": "b" * 39 + str(i)} for i, (n, _) in enumerate(FILES)]
            idx = int(path[-1])
            return {"encoding": "base64", "content": base64.b64encode(FILES[idx][1]).decode()}

        self.assertEqual(load_graph(api, SHA).heads, ["20260909_0041", "20261221_0110"])
        self.assertTrue(calls[0].endswith(f"?ref={SHA}"))
        with self.assertRaises(ValueError):
            load_graph(api, "main")


if __name__ == "__main__":
    unittest.main()
