"""C3 (v5): the reviewed in-image migration command. Replaces the PGOPTIONS design (review finding F2).

Why: the product connects with asyncpg (postgresql+asyncpg, async alembic env.py). asyncpg 0.32 does not read PGOPTIONS, so a PGOPTIONS
variable on the ECS task never reached the server. This script is a fixed, SHA-256-pinned `python -c` body, exactly like the certified
DATABASE_ATTESTATION: it makes every asyncpg connection in the process (alembic's engine included, because SQLAlchemy resolves
`asyncpg.connect` at call time) send lock/statement/idle timeouts as startup server_settings, proves them with SHOW through the same
driver BEFORE any DDL, counts rows of the one table the reviewed migration validates, and only then runs exactly
`alembic upgrade <revision>` in-process (alembic.config.main: same cwd and alembic.ini semantics as the CLI). No downgrade, no head/range."""
from __future__ import annotations

import hashlib
import re

BOUNDS = {"lock_timeout": "5000", "statement_timeout": "120000", "idle_in_transaction_session_timeout": "30000"}   # ms strings (asyncpg server_settings)
EXPECTED_SETTINGS = {"lock_timeout": "5s", "statement_timeout": "2min", "idle_in_transaction_session_timeout": "30s"}  # SHOW output for BOUNDS
LOCK_TIMEOUT_MS = 5000
REV = re.compile(r"^[0-9]{8}_[0-9]{4}$")
TABLE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

LEGACY_WRAPPER_SOURCE = r'''import asyncio, json, os, sys
BOUNDS = {"lock_timeout": "5000", "statement_timeout": "120000", "idle_in_transaction_session_timeout": "30000"}
EXPECTED = {"lock_timeout": "5s", "statement_timeout": "2min", "idle_in_transaction_session_timeout": "30s"}
revision, table, max_rows = sys.argv[1], os.environ["FZ_ROW_TABLE"], int(os.environ["FZ_ROW_MAX"])
import asyncpg
_connect = asyncpg.connect
async def _bounded(*args, **kwargs):
    settings = dict(kwargs.pop("server_settings", None) or {})
    settings.update(BOUNDS)
    return await _connect(*args, server_settings=settings, **kwargs)
asyncpg.connect = _bounded
async def precheck():
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine
    engine = create_async_engine(os.environ["APP_DATABASE_URL"])
    try:
        async with engine.connect() as connection:
            shown = {name: (await connection.execute(text("SHOW " + name))).scalar_one() for name in BOUNDS}
            version = (await connection.execute(text("SHOW server_version"))).scalar_one()
            rows = (await connection.execute(text("SELECT count(*) FROM public." + table))).scalar_one()
            print("FZ_MIGRATION_PRECHECK=" + json.dumps({"settings": shown, "server_version": version, "driver": "asyncpg", "table": table, "rows": rows}), flush=True)
            if shown != EXPECTED or rows > max_rows:
                print("FZ_MIGRATION_PRECHECK_REFUSED", flush=True)
                sys.exit(3)
    finally:
        await engine.dispose()
asyncio.run(precheck())
from alembic.config import main
main(argv=["upgrade", revision])
print("FZ_MIGRATION_DONE=" + revision, flush=True)
'''
LEGACY_WRAPPER_SHA256 = hashlib.sha256(LEGACY_WRAPPER_SOURCE.encode()).hexdigest()      # the R1 rehearsal script embeds this exact text (information only; never staging or production)
WRAPPER_SOURCE = r'''import asyncio, json, os, sys
BOUNDS = {"lock_timeout": "5000", "statement_timeout": "120000", "idle_in_transaction_session_timeout": "30000"}
EXPECTED = {"lock_timeout": "5s", "statement_timeout": "2min", "idle_in_transaction_session_timeout": "30s"}
revision, table, max_rows = sys.argv[1], os.environ["FZ_ROW_TABLE"], int(os.environ["FZ_ROW_MAX"])
import asyncpg
_connect = asyncpg.connect
async def _bounded(*args, **kwargs):
    settings = dict(kwargs.pop("server_settings", None) or {})
    settings.update(BOUNDS)
    return await _connect(*args, server_settings=settings, **kwargs)
asyncpg.connect = _bounded
def refuse(reason):
    print("FZ_MIGRATION_PRECHECK_REFUSED=" + reason, flush=True)
    sys.exit(3)
async def precheck():
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine
    engine = create_async_engine(os.environ["APP_DATABASE_URL"])
    try:
        async with engine.connect() as connection:
            async def one(sql):
                return (await connection.execute(text(sql))).scalar_one()
            shown = {name: await one("SHOW " + name) for name in BOUNDS}
            version = await one("SHOW server_version")
            rel = "(SELECT c.oid FROM pg_catalog.pg_class c WHERE c.oid = 'public." + table + "'::pg_catalog.regclass)"
            shape = await one("SELECT c.relkind::text || ':' || c.relispartition::text || ':' || c.relhassubclass::text || ':' || (SELECT count(*) FROM pg_catalog.pg_inherits i WHERE i.inhparent = c.oid OR i.inhrelid = c.oid)::text || ':' || coalesce((SELECT a.amname FROM pg_catalog.pg_am a WHERE a.oid = c.relam), '') FROM pg_catalog.pg_class c WHERE c.oid = " + rel)
            if shape != "r:false:false:0:heap":
                refuse("not_a_plain_heap_table")
            rls = await one("SELECT c.relrowsecurity FROM pg_catalog.pg_class c WHERE c.oid = " + rel)
            forced = await one("SELECT c.relforcerowsecurity FROM pg_catalog.pg_class c WHERE c.oid = " + rel)
            owner = await one("SELECT pg_catalog.pg_get_userbyid(c.relowner) = current_user FROM pg_catalog.pg_class c WHERE c.oid = " + rel)
            size = await one("SELECT pg_catalog.pg_relation_size(" + rel + ")")
            block = int(await one("SHOW block_size"))
            privileged = await one("SELECT rolsuper OR rolbypassrls FROM pg_catalog.pg_roles WHERE rolname = current_user")
            for flag in (rls, forced, owner, privileged):
                if flag is not True and flag is not False:
                    refuse("catalog_unreadable")
            if not (isinstance(size, int) and not isinstance(size, bool) and size >= 0 and block >= 1024):
                refuse("size_unreadable")
            complete = (not rls) or privileged or (owner and not forced)
            if complete:
                rows, basis = await one("SELECT count(*) FROM public." + table), "exact_count"
            else:
                rows, basis = -(-size // block) * ((block - 24) // 28), "page_upper_bound"
            if not (isinstance(rows, int) and not isinstance(rows, bool) and rows >= 0):
                refuse("count_unreadable")
            print("FZ_MIGRATION_PRECHECK=" + json.dumps({"settings": shown, "server_version": version, "driver": "asyncpg", "table": table, "rows": rows, "rows_basis": basis, "relation_bytes": size}), flush=True)
            if shown != EXPECTED or rows > max_rows:
                print("FZ_MIGRATION_PRECHECK_REFUSED", flush=True)
                sys.exit(3)
    finally:
        await engine.dispose()
asyncio.run(precheck())
from alembic.config import main
main(argv=["upgrade", revision])
print("FZ_MIGRATION_DONE=" + revision, flush=True)
'''
WRAPPER_SHA256 = hashlib.sha256(WRAPPER_SOURCE.encode()).hexdigest()
BASES = ("exact_count", "page_upper_bound")
LEGACY_PRECHECK_KEYS = {"settings", "server_version", "driver", "table", "rows"}
PRECHECK_KEYS = LEGACY_PRECHECK_KEYS | {"rows_basis", "relation_bytes"}
BLOCK_SIZE, MAX_TUPLES_PER_PAGE = 8192, (8192 - 24) // 28          # 291; the standard PostgreSQL/RDS block size. A non-standard block size fails closed here (the bound would not match).


def validate_precheck(pre, *, table: str, max_rows: int) -> None:
    """What the runner and the receipt builder apply to the printed readback of the CURRENT command. Raises ValueError. The bound basis is recomputed from the reported size, so a forged smaller `rows` is refused."""
    if not (isinstance(pre, dict) and set(pre) == PRECHECK_KEYS and pre["table"] == table and pre["driver"] == "asyncpg" and pre["settings"] == EXPECTED_SETTINGS and isinstance(pre["server_version"], str)):
        raise ValueError("the precheck readback has the wrong shape")
    for k in ("rows", "relation_bytes"):
        if not (isinstance(pre[k], int) and not isinstance(pre[k], bool) and pre[k] >= 0):
            raise ValueError("the precheck %s is not a non-negative integer" % k)
    if pre["rows_basis"] not in BASES:
        raise ValueError("the precheck row basis is unknown")
    if pre["rows_basis"] == "page_upper_bound" and pre["rows"] != -(-pre["relation_bytes"] // BLOCK_SIZE) * MAX_TUPLES_PER_PAGE:
        raise ValueError("the row bound does not follow from the reported relation size")
    if pre["rows"] > max_rows:
        raise ValueError("the measured or proven row bound is above the reviewed bound")


def argv(revision: str) -> list[str]:
    if not (isinstance(revision, str) and REV.match(revision)):
        raise ValueError("Only an exact revision id is allowed")
    return ["python", "-c", WRAPPER_SOURCE, revision]


def environment(table: str, max_rows: int) -> list[dict]:
    if not (isinstance(table, str) and TABLE.match(table) and isinstance(max_rows, int) and not isinstance(max_rows, bool) and 0 <= max_rows <= 10_000_000):
        raise ValueError("The row check must name one plain table and a bounded row count")
    return [{"name": "FZ_ROW_TABLE", "value": table}, {"name": "FZ_ROW_MAX", "value": str(max_rows)}]
