"""FZ-03: the pinned in-image migration wrapper must run on PostgreSQL 16.

Its precheck "shape" query concatenated the pg_class.relkind column (type "char") with an untyped literal.
PostgreSQL 16 rejects that (SQLSTATE 42725, operator is not unique: "char" || unknown), so the wrapper exited 1 at its precheck before any
lock or migration work (hosted proof run 53161077542; reproduced on PostgreSQL 16.16). The cast below is the whole correction.
"""

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "fieldzilla-production"))
import migration_command  # noqa: E402

# sha256 of WRAPPER_SOURCE after the correction; the previous (defective) text hashed to 35b3fceec8bd06aa9a44ea5db592d529467f85253fc1be387dda4c6abb9e6b85
CORRECTED_WRAPPER_SHA256 = "287e0f23fa518f22d4f436d222446fc4dcc88ba3bc55a35f899ee6865af8806e"


class WrapperSql(unittest.TestCase):
    def test_relkind_is_cast_before_concatenation(self):
        src = migration_command.WRAPPER_SOURCE
        self.assertEqual(src.count("c.relkind::text || ':'"), 1)
        self.assertIsNone(re.search(r"relkind\s*\|\|", src), "a bare relkind || ... is ambiguous on PostgreSQL 16")

    def test_no_other_char_column_is_concatenated_untyped(self):
        for column in ("relkind", "relpersistence", "relreplident", "attgenerated", "attidentity", "typtype", "contype", "confupdtype", "confdeltype"):
            self.assertIsNone(re.search(r"\b\w+\.%s\s*\|\|" % column, migration_command.WRAPPER_SOURCE), column)

    def test_pinned_hash_is_the_corrected_wrapper(self):
        self.assertEqual(migration_command.WRAPPER_SHA256, CORRECTED_WRAPPER_SHA256)
        self.assertNotEqual(migration_command.WRAPPER_SHA256, migration_command.LEGACY_WRAPPER_SHA256)


if __name__ == "__main__":
    unittest.main()
