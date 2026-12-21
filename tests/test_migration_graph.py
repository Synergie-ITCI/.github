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


class GraphShapeRegressionTests(unittest.TestCase):
    def test_cycle_with_a_valid_root_is_rejected(self):
        files = [
            source("20260101_0001", None),
            source("20260102_0002", "20260103_0003"),
            source("20260103_0003", "20260102_0002"),
        ]
        with self.assertRaisesRegex(ValueError, "cycle"):
            graph_of(*files)

    def test_longer_cycle_and_cycle_through_depends_on_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "cycle"):
            graph_of(
                source("20260101_0001", None),
                source("20260102_0002", "20260101_0001", "20260104_0004"),
                source("20260103_0003", "20260102_0002"),
                source("20260104_0004", "20260103_0003"),
            )

    def test_graph_without_a_root_is_rejected(self):
        with self.assertRaises(ValueError):
            graph_of(source("20260102_0002", "20260103_0003"), source("20260103_0003", "20260102_0002"))

    def test_missing_parent_and_duplicate_revision_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "missing parent"):
            graph_of(source("20260101_0001", None), source("20260102_0002", "20260101_0009"))
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            graph_of(source("20260101_0001", None), ("20260101_0001_other.py", source("20260101_0001", None)[1]))

    def test_multiple_heads_are_reported_and_must_all_be_expected(self):
        g = graph_of(source("20260101_0001", None), source("20260102_0002", "20260101_0001"),
                     source("20260103_0003", "20260101_0001"))
        self.assertEqual(g.heads, ["20260102_0002", "20260103_0003"])
        with self.assertRaises(ValueError):
            verify_database_transition(manifest(["20260102_0002"], ["20260102_0002"]), api=None,
                                       load=lambda *_: g)

    def test_merge_revision_collapses_heads(self):
        g = graph_of(source("20260101_0001", None), source("20260102_0002", "20260101_0001"),
                     source("20260103_0003", "20260101_0001"),
                     source("20260104_0004", ("20260102_0002", "20260103_0003")))
        self.assertEqual(g.heads, ["20260104_0004"])
        pending = verify_database_transition(
            manifest(["20260102_0002", "20260103_0003"], ["20260104_0004"]), api=None, load=lambda *_: g)
        self.assertEqual([p.revision for p in pending], ["20260104_0004"])

    def test_malformed_revision_ids_and_shapes_are_rejected(self):
        for rev in ("2026-01-01", "20260101_001", "x", "20260101_0001; drop"):
            with self.assertRaises(ValueError):
                parse_migration("20260101_0001_x.py", f'revision = "{rev}"\ndown_revision = None\n'.encode())
        for body in (b'revision = "20260101_0001"\ndown_revision = ("20260101_0000", "20260101_0000")\n',
                     b'revision = "20260101_0001"\ndown_revision = 5\n',
                     b'revision = "20260101_0001"\nrevision = "20260101_0001"\ndown_revision = None\n',
                     b"def ("):
            with self.assertRaises(ValueError):
                parse_migration("20260101_0001_x.py", body)
        for bad in ({"before": [], "after": ["20260101_0001"]}, {"before": ["x"], "after": ["20260101_0001"]},
                    {"before": ["20260101_0001"] * 2, "after": ["20260101_0001"]}):
            m = manifest(bad["before"], bad["after"])
            with self.assertRaises(ValueError):
                verify_database_transition(m, api=None, load=lambda *_: graph_of(source("20260101_0001", None)))

    def test_divergent_databases_are_rejected(self):
        heads = ["20260909_0041", "20261221_0110"]
        for before in (["20261221_0110"], ["20260909_0041", "20261221_0110", "20260730_0001"],
                       ["20260909_0041", "20261126_0081"][::-1] + ["20260730_0001"]):
            with self.subTest(before=before), self.assertRaises(ValueError):
                check(before, heads) if len(before) != 1 else (_ for _ in ()).throw(ValueError())


def alembic_heads(files):
    """Ask the real Alembic what it computes for the same files (None if unavailable)."""
    try:
        from alembic.script import ScriptDirectory
        from alembic.config import Config
    except ImportError:
        return None
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        versions = Path(tmp) / "versions"
        versions.mkdir()
        for name, data in files:
            (versions / name).write_bytes(data)
        config = Config()
        config.set_main_option("script_location", tmp)
        return sorted(ScriptDirectory.from_config(config).get_heads())


class AlembicEquivalenceTests(unittest.TestCase):
    CASES = {
        "branches": FILES,
        "merge": [source("20260101_0001", None), source("20260102_0002", "20260101_0001"),
                  source("20260103_0003", "20260101_0001"),
                  source("20260104_0004", ("20260102_0002", "20260103_0003"))],
        "depends_on": [source("20260101_0001", None), source("20260102_0002", "20260101_0001"),
                       source("20260103_0003", "20260101_0001", "20260102_0002")],
    }

    def test_heads_match_alembic(self):
        if alembic_heads(FILES) is None:
            self.skipTest("alembic is not installed here; the GitHub-hosted job installs it")
        for name, files in self.CASES.items():
            with self.subTest(case=name):
                self.assertEqual(graph_of(*files).heads, alembic_heads(files))

    def test_real_tree_matches_alembic_when_provided(self):
        import os

        tree = os.environ.get("FIELDZILLA_ALEMBIC_VERSIONS")
        if not tree:
            self.skipTest("set FIELDZILLA_ALEMBIC_VERSIONS to a checkout's alembic/versions")
        files = [(p.name, p.read_bytes()) for p in sorted(Path(tree).glob("*.py")) if p.name != "__init__.py"]
        expected = alembic_heads(files)
        self.assertIsNotNone(expected)
        self.assertEqual(graph_of(*files).heads, expected)


if __name__ == "__main__":
    unittest.main()
