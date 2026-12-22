"""Only additive migrations are routine; everything destructive or not understood is enhanced."""

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from alembic_risk import classify  # noqa: E402


def mig(upgrade, head='import sqlalchemy as sa\nfrom alembic import op\nfrom app.core.schema_compatibility import declare_sql\nTABLE = "t_new"\n'):
    return (head + "\ndef upgrade():\n" + "".join("    " + line + "\n" for line in upgrade.splitlines())).encode()


ROUTINE = [
    'op.create_table(TABLE, sa.Column("id", sa.Integer()))',
    'op.create_table(TABLE, sa.Column("id", sa.Integer()))\nop.create_index("ix", TABLE, ["id"])',
    'op.add_column("existing", sa.Column("c", sa.String(), nullable=True))',
    'op.add_column("existing", sa.Column("c", sa.String(), nullable=False, server_default="x"))',
    'op.create_table(TABLE, sa.Column("id", sa.Integer()))\nop.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")\n'
    'op.execute(f"CREATE POLICY tenant_isolation ON {TABLE} USING (tenant_id = f()) WITH CHECK (tenant_id = f())")\n'
    'op.execute(f"GRANT SELECT, INSERT, UPDATE ON {TABLE} TO nidaan_app")',
    'op.execute(declare_sql(revision, down_revision, older_builds_work=True))',
]
ENHANCED = {
    "drop table": 'op.drop_table("x")',
    "drop column": 'op.drop_column("x", "c")',
    "alter column": 'op.alter_column("x", "c", nullable=False)',
    "not-null column no default": 'op.add_column("x", sa.Column("c", sa.String(), nullable=False))',
    "unique column": 'op.add_column("x", sa.Column("c", sa.String(), unique=True, nullable=True))',
    "index on existing table": 'op.create_index("ix", "existing", ["c"])',
    "constraint on existing": 'op.create_unique_constraint("u", "existing", ["c"])',
    "data delete": 'op.execute("DELETE FROM existing")',
    "data update": 'op.execute("UPDATE existing SET c = 1")',
    "truncate": 'op.execute("TRUNCATE existing")',
    "grant all": 'op.create_table(TABLE, sa.Column("id", sa.Integer()))\nop.execute(f"GRANT ALL ON {TABLE} TO nidaan_app")',
    "grant to other role": 'op.create_table(TABLE, sa.Column("id", sa.Integer()))\nop.execute(f"GRANT SELECT ON {TABLE} TO someone")',
    "grant on existing table": 'op.execute("GRANT SELECT ON existing TO nidaan_app")',
    "disable rls": 'op.execute("ALTER TABLE existing DISABLE ROW LEVEL SECURITY")',
    "policy on existing table": 'op.execute("CREATE POLICY p ON existing USING (true)")',
    "unresolved sql": 'op.execute(build_sql())',
    "older builds break": 'op.execute(declare_sql(revision, down_revision, older_builds_work=False))',
    "bulk insert": 'op.bulk_insert(t, [{"a": 1}])',
    "raw connection": 'op.get_bind().execute("select 1")',
}


HEAD = "import sqlalchemy as sa\nfrom alembic import op\n"
UP = "def upgrade():\n    op.create_table('t_new', sa.Column('id', sa.Integer()))\n"


def whole(text):
    return text.encode()


NOT_UNDERSTOOD = {
    "unknown helper as argument": HEAD + "def upgrade():\n    op.create_table('t', evil())\n",
    "nested call hidden in a default": HEAD + "def upgrade():\n    op.create_table('t', sa.Column('c', sa.String(), server_default=__import__('os').system('x')))\n",
    "nested executable call in a type": HEAD + "def upgrade():\n    op.create_table('t', sa.Column('c', sa.String(helper())))\n",
    "helper that mutates": HEAD + "def helper():\n    op.execute('DELETE FROM x')\n    return sa.Column('c', sa.Integer())\ndef upgrade():\n    op.create_table('t', helper())\n",
    "helper with several statements": HEAD + "def helper():\n    x = 1\n    return sa.Column('c', sa.Integer())\ndef upgrade():\n    op.create_table('t', helper())\n",
    "lambda": HEAD + "def upgrade():\n    op.create_table('t', (lambda: sa.Column('c', sa.Integer()))())\n",
    "comprehension": HEAD + "def upgrade():\n    op.create_table('t', *[sa.Column(n, sa.Integer()) for n in ('a',)])\n",
    "starred": HEAD + "def upgrade():\n    op.create_table('t', *cols)\n",
    "getattr dispatch": HEAD + "def upgrade():\n    getattr(op, 'drop_table')('x')\n",
    "exec": HEAD + "def upgrade():\n    exec('op.drop_table(1)')\n",
    "unknown import": "import os\n" + HEAD + UP,
    "unknown from-import": "from app.core.config import settings\n" + HEAD + UP,
    "relative import": "from . import x\n" + HEAD + UP,
    "module level call": HEAD + "op.execute('DELETE FROM x')\n" + UP,
    "module level side effect value": HEAD + "X = compute()\n" + UP,
    "module level conditional": HEAD + "if True:\n    pass\n" + UP,
    "class at module level": HEAD + "class A:\n    pass\n" + UP,
    "decorated helper": HEAD + "@deco\ndef h():\n    return sa.Column('c', sa.Integer())\n" + UP,
    "conditional operation": HEAD + "def upgrade():\n    if flag:\n        op.create_table('t', sa.Column('c', sa.Integer()))\n",
    "loop": HEAD + "def upgrade():\n    for n in names:\n        op.create_table(n, sa.Column('c', sa.Integer()))\n",
    "unresolved table name": HEAD + "def upgrade():\n    op.create_table(name_from_env(), sa.Column('c', sa.Integer()))\n",
    "declare_sql with unexpected argument": HEAD + "from app.core.schema_compatibility import declare_sql\ndef upgrade():\n    op.execute(declare_sql(other(), down_revision, older_builds_work=True))\n",
    "dangerous call in downgrade lambda": HEAD + UP + "def downgrade():\n    f = lambda: 1\n",
}


class RiskClassification(unittest.TestCase):
    def test_additive_migrations_are_routine(self):
        for body in ROUTINE:
            with self.subTest(body=body):
                self.assertEqual(classify(mig(body)), ("routine", []))

    def test_everything_else_needs_enhanced_review(self):
        for name, body in ENHANCED.items():
            with self.subTest(name=name):
                tier, reasons = classify(mig(body))
                self.assertEqual(tier, "enhanced")
                self.assertTrue(reasons)

    def test_code_that_cannot_be_safely_understood_is_never_routine(self):
        for name, text in NOT_UNDERSTOOD.items():
            with self.subTest(name=name):
                self.assertEqual(classify(whole(text))[0], "enhanced")

    def test_a_pure_local_constructor_helper_and_plain_module_are_routine(self):
        text = (HEAD + "from sqlalchemy.dialects import postgresql\nTABLE = 't_new'\n"
                "def _uuid(n, nullable=False):\n    return sa.Column(n, postgresql.UUID(as_uuid=True), nullable=nullable)\n"
                "def upgrade():\n    op.create_table(TABLE, _uuid('id'))\n    op.create_index('ix', TABLE, ['id'])\n"
                "def downgrade():\n    op.drop_table(TABLE)\n")
        self.assertEqual(classify(whole(text)), ("routine", []))

    def test_unparseable_or_missing_upgrade_is_enhanced(self):
        self.assertEqual(classify(b"def (")[0], "enhanced")
        self.assertEqual(classify(b"x = 1\n")[0], "enhanced")

    def test_real_migrations_match_expectation_when_provided(self):
        tree = os.environ.get("FIELDZILLA_ALEMBIC_VERSIONS")
        if not tree:
            self.skipTest("set FIELDZILLA_ALEMBIC_VERSIONS")
        tree = Path(tree)
        self.assertEqual(classify((tree / "20261221_0110_device_package_observation.py").read_bytes())[0], "routine")
        self.assertEqual(classify((tree / "20261220_0109_schema_readiness.py").read_bytes())[0], "enhanced")


if __name__ == "__main__":
    unittest.main()
