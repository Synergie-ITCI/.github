"""Classify an Alembic migration as routine (additive) or enhanced-approval.

Same philosophy as tools/adapters/sql_risk.py: an allow-list. A migration is *routine* only if
every statement of upgrade() is something old application code can ignore and that destroys
nothing; anything not understood, destructive, irreversible or security-sensitive is *enhanced*
and keeps the existing audited, item-by-item central review. Pure static analysis (ast); the
migration is never imported or executed.

Routine statements (T = a table created by this same migration):
  op.create_table(T, ...)                        constraints inside are on the new table
  op.create_index(name, T, ...)                  on T only (an index on an existing table may fail)
  op.add_column(existing, Column(...))           only nullable or with a server_default, no
                                                 unique/primary/foreign key
  op.execute("ALTER TABLE T ENABLE|FORCE ROW LEVEL SECURITY")
  op.execute("CREATE POLICY ... ON T ...")       tenant isolation on the new table
  op.execute("CREATE TRIGGER ... ON T ...")
  op.execute("GRANT SELECT[, INSERT][, UPDATE] ON T|public.alembic_version TO nidaan_app")
  op.execute(declare_sql(..., older_builds_work=True))   schema-readiness declaration
The whole module must be understood, not only upgrade(): imports are limited to an allow-list,
module level may only hold imports, docstring, constants (no calls) and function definitions,
and every call anywhere in upgrade() (including nested arguments) must be an allow-listed
operation/constructor or a module-local *pure constructor* helper (a function whose body is a single
`return <allow-listed constructor>`). Unknown helpers, lambdas, comprehensions, starred unpacking,
dynamic attribute/`getattr`/`exec`-style calls, other imports and top-level side effects make the
migration enhanced.
Everything else (drop_*, alter_column, constraints on existing tables, bulk_insert, UPDATE,
DELETE, TRUNCATE, DROP, other GRANTs/REVOKE, DISABLE RLS, unresolved SQL) is enhanced.
"""

from __future__ import annotations

import ast
import re

APP_ROLE = "nidaan_app"
NAME = r"[A-Za-z_][A-Za-z0-9_]*"


def _text(node, constants):
    """Resolve a string expression made of literals, module constants and f-string parts."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name) and node.id in constants:
        return constants[node.id]
    if isinstance(node, ast.JoinedStr):
        parts = [_text(v.value if isinstance(v, ast.FormattedValue) else v, constants) for v in node.values]
        return None if any(p is None for p in parts) else "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _text(node.left, constants), _text(node.right, constants)
        return None if left is None or right is None else left + right
    return None


ALLOWED_IMPORTS = {
    ("sqlalchemy", None, "sa"), ("alembic", "op", "op"), ("sqlalchemy.dialects", "postgresql", "postgresql"),
    ("collections.abc", "Sequence", "Sequence"), ("__future__", "annotations", "annotations"),
    ("app.core.schema_compatibility", "declare_sql", "declare_sql"),
}
TYPES = {"String", "Integer", "BigInteger", "SmallInteger", "Boolean", "Text", "DateTime", "Date", "Numeric",
         "Float", "LargeBinary", "JSON", "Time", "Interval"}
PG_TYPES = {"UUID", "JSONB", "ARRAY", "TIMESTAMP", "INET", "BYTEA", "TEXT", "CITEXT"}
ALLOWED_CALLS = (
    {"op.create_table", "op.create_index", "op.add_column", "op.execute", "declare_sql",
     "sa.Column", "sa.ForeignKeyConstraint", "sa.UniqueConstraint", "sa.CheckConstraint",
     "sa.PrimaryKeyConstraint", "sa.func.now", "sa.text", "sa.Identity"}
    | {f"sa.{t}" for t in TYPES} | {f"postgresql.{t}" for t in PG_TYPES}
)
FORBIDDEN_NODES = (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.Starred,
                   ast.NamedExpr, ast.Await, ast.Yield, ast.YieldFrom)


def _dotted(func):
    parts = []
    while isinstance(func, ast.Attribute):
        parts.append(func.attr)
        func = func.value
    if isinstance(func, ast.Name):
        parts.append(func.id)
        return ".".join(reversed(parts))
    return None


def _calls_understood(node, helpers, reasons):
    """Every call below node is allow-listed or a verified pure helper; no dynamic constructs."""
    for child in ast.walk(node):
        if isinstance(child, FORBIDDEN_NODES):
            reasons.append(f"line {child.lineno}: construct that cannot be safely understood")
        if isinstance(child, ast.Call):
            name = _dotted(child.func)
            if name is None or not (name in ALLOWED_CALLS or name in helpers):
                reasons.append(f"line {child.lineno}: call to {name or 'a dynamic expression'} is not recognised")
        if isinstance(child, ast.Name) and child.id in {"eval", "exec", "compile", "getattr", "__import__", "open", "globals"}:
            reasons.append(f"line {child.lineno}: use of {child.id}")


def _module_is_understood(tree, reasons):
    """Check imports, module-level statements and helper functions; return the pure helpers."""
    pure, functions = set(), {}
    for node in tree.body:
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            continue
        if isinstance(node, ast.Import):
            for a in node.names:
                if (a.name, None, a.asname or a.name) not in ALLOWED_IMPORTS:
                    reasons.append(f"line {node.lineno}: import of {a.name} is not on the allow-list")
        elif isinstance(node, ast.ImportFrom):
            for a in node.names:
                if node.level or (node.module, a.name, a.asname or a.name) not in ALLOWED_IMPORTS:
                    reasons.append(f"line {node.lineno}: import from {node.module} is not on the allow-list")
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            value = node.value
            if value is None or any(isinstance(n, (ast.Call, *FORBIDDEN_NODES)) for n in ast.walk(value)):
                reasons.append(f"line {node.lineno}: module-level value is not a constant")
        elif isinstance(node, ast.FunctionDef):
            functions[node.name] = node
            if node.decorator_list:
                reasons.append(f"line {node.lineno}: decorated function")
        else:
            reasons.append(f"line {node.lineno}: module-level statement is not understood")
    for name, fn in functions.items():
        if name in {"upgrade", "downgrade"}:
            continue
        body = [n for n in fn.body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
        if len(body) == 1 and isinstance(body[0], ast.Return) and body[0].value is not None:
            sub = []
            _calls_understood(body[0].value, pure, sub)
            if not sub and isinstance(body[0].value, ast.Call):
                pure.add(name)
                continue
        reasons.append(f"line {fn.lineno}: helper {name} is not a pure constructor")
    return pure, functions


def _keyword(call, name):
    return next((k.value for k in call.keywords if k.arg == name), None)


def _column_is_optional(call, constants):
    """sa.Column(...) added to an existing table: optional for old code."""
    text = ast.unparse(call)
    if re.search(r"primary_key\s*=\s*True|unique\s*=\s*True|ForeignKey|Identity|Computed", text):
        return False
    nullable = _keyword(call, "nullable")
    has_default = _keyword(call, "server_default") is not None
    return has_default or (isinstance(nullable, ast.Constant) and nullable.value is True)


def classify(source: bytes):
    """Return ("routine"|"enhanced", [reasons])."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return "enhanced", ["unparseable migration"]
    constants = {}
    upgrade = None
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            value = _text(node.value, constants)
            if value is not None:
                constants[node.targets[0].id] = value
        if isinstance(node, ast.FunctionDef) and node.name == "upgrade":
            upgrade = node
    if upgrade is None:
        return "enhanced", ["no upgrade() function"]
    reasons, created = [], set()
    helpers, functions = _module_is_understood(tree, reasons)
    if "downgrade" in functions and any(isinstance(n, FORBIDDEN_NODES) for n in ast.walk(functions["downgrade"])):
        reasons.append("downgrade() contains constructs that cannot be safely understood")
    _calls_understood(upgrade, helpers, reasons)
    calls = [n for n in ast.walk(upgrade) if isinstance(n, ast.Call)]
    for stmt in upgrade.body:
        if not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call)):
            reasons.append(f"line {stmt.lineno}: statement is not a single operation")
    ops = [c for c in calls if isinstance(c.func, ast.Attribute) and isinstance(c.func.value, ast.Name) and c.func.value.id == "op"]
    for call in ops:  # tables created first, so later statements may reference them
        if call.func.attr == "create_table" and call.args:
            name = _text(call.args[0], constants)
            if name is None:
                reasons.append(f"line {call.lineno}: unresolved table name")
            else:
                created.add(name)
    for call in ops:
        attr, line = call.func.attr, call.lineno
        args = call.args
        if attr == "create_table":
            continue
        if attr == "create_index":
            table = _text(args[1], constants) if len(args) > 1 else None
            if table not in created:
                reasons.append(f"line {line}: index on an existing table")
        elif attr == "add_column":
            col = args[1] if len(args) > 1 else None
            if not isinstance(col, ast.Call) or not _column_is_optional(col, constants):
                reasons.append(f"line {line}: added column is not optional")
        elif attr == "execute":
            sql = _text(args[0], constants) if args else None
            if sql is None:
                inner = args[0] if args else None
                ok = (isinstance(inner, ast.Call) and isinstance(inner.func, ast.Name) and inner.func.id == "declare_sql"
                      and all(isinstance(a, ast.Name) and a.id in {"revision", "down_revision"} for a in inner.args)
                      and isinstance(_keyword(inner, "older_builds_work"), ast.Constant)
                      and _keyword(inner, "older_builds_work").value is True)
                if not ok:
                    reasons.append(f"line {line}: SQL not statically understood")
            elif not _routine_sql(" ".join(sql.split()), created):
                reasons.append(f"line {line}: statement is not on the routine allow-list")
        else:
            reasons.append(f"line {line}: op.{attr} is not on the routine allow-list")
    for call in calls:  # any raw call outside op.* that could do work
        if isinstance(call.func, ast.Attribute) and call.func.attr in {"execute", "exec_driver_sql"} and not (
            isinstance(call.func.value, ast.Name) and call.func.value.id == "op"
        ):
            reasons.append(f"line {call.lineno}: direct database execution")
    return ("routine", []) if not reasons else ("enhanced", sorted(set(reasons)))


def _routine_sql(sql, created):
    table = rf"(?:{'|'.join(map(re.escape, created))})" if created else r"(?!x)x"
    patterns = (
        rf"ALTER TABLE {table} (?:ENABLE|FORCE) ROW LEVEL SECURITY",
        rf"CREATE POLICY {NAME} ON {table} USING \([^;]*\)(?: WITH CHECK \([^;]*\))?",
        rf"CREATE TRIGGER {NAME} AFTER INSERT OR UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION {NAME}\('[a-z_]+'\)",
        rf"GRANT SELECT(?:, INSERT)?(?:, UPDATE)? ON (?:{table}|public\.alembic_version) TO {APP_ROLE}",
    )
    return any(re.fullmatch(p, sql) for p in patterns) and not re.search(r"(?i)\b(DELETE FROM|DROP|TRUNCATE|REVOKE|DISABLE)\b", sql)
