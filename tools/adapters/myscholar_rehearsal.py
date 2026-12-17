"""MyScholar database rehearsal, run in CI in place of a staging server.

The built archive is installed by the real host script (myscholar.sh) on a throwaway
MySQL 5.7.42 loaded from the production schema snapshot and synthetic rows, then
restored. Any failed step raises, and nothing is stored or released.
It needs Docker, a MySQL client, curl, flock and Python 3, and no cloud access.
"""

import hashlib
import http.server
import json
import os
import secrets
import shutil
import socketserver
import subprocess
import tarfile
import threading
import time
from pathlib import Path

import myscholar

HERE = Path(__file__).resolve().parent
INPUTS = HERE.parent.parent / "policy" / "myscholar-rehearsal"
MYSQL_IMAGE = "mysql:5.7.42@sha256:2eabad08824e3120dbec9096c276e3956e1922636c06fbb383ae9ea9c499bf43"
DATABASE = "myscholar_rehearsal"
CONTAINER = "myscholar-rehearsal-db"
# Taken from production on 17 December 2026 (62 tables, MySQL 5.7.42, latin1). The fingerprint is the
# SHA-256 of the sorted column definitions that FINGERPRINT_SQL below returns.
SNAPSHOT_SHA256 = "b5733ad40f7c0728f9e733289d09ac456182324f0c8d0b686faaa79a43c595f9"
SCHEMA_FINGERPRINT = "3d25289f869e7cb29f3416f824545f29f9e42c601fce839d0aac1501ed674d89"
SQL_MODE = "NO_ZERO_IN_DATE,NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO,NO_AUTO_CREATE_USER,NO_ENGINE_SUBSTITUTION"
FINGERPRINT_SQL = (
    "SET SESSION group_concat_max_len=100000000; SELECT SHA2(GROUP_CONCAT(CONCAT_WS('|',TABLE_NAME,COLUMN_NAME,"
    "COLUMN_TYPE,IS_NULLABLE,IFNULL(COLUMN_DEFAULT,'<null>'),IFNULL(CHARACTER_SET_NAME,''),IFNULL(COLLATION_NAME,'')) "
    "ORDER BY TABLE_NAME,COLUMN_NAME SEPARATOR '\\n'),256) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE()")
CLOUD = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN")
DB_WAIT_SECONDS = 180


def _run(args, stdin=None, env=None, cwd=None):
    done = subprocess.run(args, input=stdin, env=env, cwd=cwd, capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(f"rehearsal step failed: {Path(args[0]).name} {' '.join(args[1:3])}: "
                           f"{(done.stderr or done.stdout)[-600:]}")
    return done.stdout


def _tree(root):
    """relative path -> sha256 of every file under root."""
    out = {}
    for path in sorted(Path(root).rglob("*")):
        if path.is_file():
            out[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def incompatibilities(before, after):
    """Why code written for the `before` schema could not use the `after` schema.

    Both are "table|column|type|nullable|default" lines. Only additions are allowed, and a new
    column on an earlier table must be nullable or have a default: the previous code's INSERT
    leaves it out. The one change to an existing column is the reviewed widening of a VARCHAR.
    """
    def parse(listing):
        return {tuple(line.split("|")[:2]): line.split("|")[2:] for line in listing.splitlines() if line}
    old, new = parse(before), parse(after)
    problems = []
    for key, value in old.items():
        if key not in new:
            problems.append(f"column {key[0]}.{key[1]} was removed")
        elif new[key] != value:
            widened = (key == ("Applicant", "IfYesReceivedHCLMyScholar") and value[0] == "varchar(50)"
                       and new[key][0] == "varchar(120)" and new[key][1:] == value[1:])
            if not widened:
                problems.append(f"column {key[0]}.{key[1]} changed from {value} to {new[key]}")
    tables = {k[0] for k in old}
    for key, value in new.items():
        if key not in old and key[0] in tables and value[1] != "YES" and value[2] == "<null>":
            problems.append(f"new column {key[0]}.{key[1]} is NOT NULL without a default")
    return problems


class Rehearsal:
    def __init__(self, directory):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.password = secrets.token_hex(16)
        self.port = None
        self.server = None

    def env(self):  # no login file of the runner's may override the options
        return {**os.environ, "MYSQL_PWD": self.password, "MYSQL_HOME": str(self.dir / "empty")}

    def sql(self, query, database=DATABASE):
        args = ["mysql", "--no-defaults", "-N", "--batch", "-h", "127.0.0.1", "-P", str(self.port), "-u", "root"]
        return _run(args + ([database] if database else []) + ["-e", query], env=self.env()).rstrip("\n")

    def load(self, text):
        args = ["mysql", "--no-defaults", "--batch", "-h", "127.0.0.1", "-P", str(self.port), "-u", "root", DATABASE]
        _run(args, stdin=text, env=self.env())

    def start_database(self):
        _run(["docker", "rm", "-f", CONTAINER])
        _run(["docker", "run", "-d", "--name", CONTAINER, "-e", f"MYSQL_ROOT_PASSWORD={self.password}",
              "-p", "127.0.0.1::3306", MYSQL_IMAGE, f"--sql-mode={SQL_MODE}",
              "--character-set-server=latin1", "--collation-server=latin1_swedish_ci"])
        self.port = _run(["docker", "port", CONTAINER, "3306/tcp"]).strip().rsplit(":", 1)[1]
        deadline = time.time() + DB_WAIT_SECONDS
        while time.time() < deadline:
            probe = subprocess.run(["mysql", "--no-defaults", "-h", "127.0.0.1", "-P", self.port, "-u", "root", "-N",
                                    "-e", "SELECT 1"], env=self.env(), capture_output=True, text=True)
            if probe.stdout.strip() == "1":
                break
            time.sleep(3)
        else:
            raise RuntimeError("the rehearsal database did not start")
        if self.sql("SELECT VERSION()", None)[:6] != "5.7.42":
            raise RuntimeError("the rehearsal database is not MySQL 5.7.42")
        self.sql(f"CREATE DATABASE {DATABASE} CHARACTER SET latin1 COLLATE latin1_swedish_ci", None)

    def host(self, *args, check=True):
        env = {**self.env(), "APP_DIR": str(self.app), "WORK_DIR": str(self.work), "LOG_DIR": str(self.logs),
               "HEALTH_URL": f"http://127.0.0.1:{self.http}/", "DEPLOY_ENV": "production",
               "MS_REHEARSAL": "1", "MS_DB_HOST": "127.0.0.1", "MS_DB_PORT": self.port, "MS_DB_USER": "root",
               "MS_DB_PASSWORD": self.password, "MS_DB_NAME": DATABASE}
        return _run(["bash", str(HERE / "myscholar.sh"), *args], env=env)

    def fingerprint(self):
        return self.sql(FINGERPRINT_SQL).strip()

    def columns(self):
        return self.sql(
            "SELECT CONCAT_WS('|',TABLE_NAME,COLUMN_NAME,COLUMN_TYPE,IS_NULLABLE,IFNULL(COLUMN_DEFAULT,'<null>')) "
            "FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME,COLUMN_NAME")

    def synthetic_row(self, table):
        """One row filling every NOT NULL column that has no default, with plain values."""
        rows = self.sql(
            "SELECT COLUMN_NAME, DATA_TYPE, EXTRA FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() "
            f"AND TABLE_NAME='{table}' AND IS_NULLABLE='NO' AND COLUMN_DEFAULT IS NULL").splitlines()
        names, values = [], []
        for line in rows:
            name, kind, extra = line.split("\t")
            if "auto_increment" in extra:
                continue
            names.append(f"`{name}`")
            if kind in ("int", "bigint", "smallint", "tinyint", "mediumint", "decimal", "float", "double"):
                values.append("1")
            elif kind in ("date",):
                values.append("'2026-01-01'")
            elif kind in ("datetime", "timestamp"):
                values.append("'2026-01-01 00:00:00'")
            elif kind in ("enum", "set"):
                values.append("1")
            else:
                values.append("'synthetic'")
        return f"INSERT INTO `{table}` ({','.join(names)}) VALUES ({','.join(values)})"

    def earlier_data(self, columns_before):
        """Checksum of the earlier columns of every earlier table."""
        out = {}
        tables = sorted({c.split("|")[0] for c in columns_before.splitlines()})
        for table in tables:
            cols = [c.split("|")[1] for c in columns_before.splitlines() if c.split("|")[0] == table]
            listing = ",".join(f"`{c}`" for c in cols)
            out[table] = self.sql(f"SELECT COUNT(*), SHA2(IFNULL(GROUP_CONCAT(CONCAT_WS('#',{listing}) "
                                  f"ORDER BY {listing} SEPARATOR '\\n'),''),256) FROM `{table}`")
        return out

    def run(self, sha, base, bundle, digest, snapshot, base_bundle, planned):
        for name in CLOUD:
            if os.environ.get(name):
                raise RuntimeError("the rehearsal must not hold cloud credentials")
        if hashlib.sha256(snapshot.encode()).hexdigest() != SNAPSHOT_SHA256:
            raise RuntimeError("the production schema snapshot is not the reviewed one")
        self.app, self.work, self.logs = self.dir / "docroot", self.dir / "work", self.dir / "logs"
        for folder in (self.work, self.logs, self.dir / "empty", self.dir / "web"):
            folder.mkdir(parents=True, exist_ok=True)
        (self.dir / "web" / "index.html").write_text("<html><body>MyScholar rehearsal</body></html>")

        # The previous release's files stand in for production's document root.
        with tarfile.open(base_bundle) as archive:
            manifest = json.load(archive.extractfile(myscholar.MANIFEST))
            for path in manifest["files"]:
                target = self.app / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.extractfile(path).read())
        for protected in ("application/config", "application/logs", "application/cache", "assets/uploads"):
            (self.app / protected).mkdir(parents=True, exist_ok=True)
        (self.app / "application/config/database.php").write_text("<?php // untouched by a release\n")
        marker = (self.app / "application/config/database.php").read_bytes()
        before_files = _tree(self.app)
        (self.work / "live.sha").write_text(base + "\n")

        handler = lambda *a, **k: http.server.SimpleHTTPRequestHandler(*a, directory=str(self.dir / "web"), **k)
        self.httpd = socketserver.TCPServer(("127.0.0.1", 0), handler)
        self.http = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

        self.start_database()
        self.load(snapshot)
        if self.fingerprint() != SCHEMA_FINGERPRINT:
            raise RuntimeError("the loaded snapshot does not have the fingerprint taken from production")
        self.sql(f"SET GLOBAL innodb_strict_mode = 1", None)
        for table in ("Applicant",):
            self.sql(self.synthetic_row(table))
        wide = "x" * 50
        self.sql(f"UPDATE Applicant SET IfYesReceivedHCLMyScholar = '{wide}' LIMIT 1")
        before = self.columns()
        rows = self.earlier_data(before)

        self.host("preflight")
        if self.host("live").strip() != base:
            raise RuntimeError("the recorded live commit is not the base")
        if self.host("applied").strip():
            raise RuntimeError("the host ledger is not empty before the first release")
        self.host("fetch", sha, Path(bundle).resolve().as_uri(), digest)
        names = [m["name"] for m in planned]
        upload = (self.dir / "backup.sql.gz")
        self.host("backup", upload.as_uri())
        if not upload.exists() or upload.stat().st_size == 0:
            raise RuntimeError("the backup was not written")
        self.host("install", sha, "rehearsal-1", "-", *names)

        steps = {name: "ran" for name in names}
        after = self.columns()
        problems = incompatibilities(before, after)
        if problems:
            raise RuntimeError("the migrated schema is not compatible with the previous one: " + "; ".join(problems))
        now = self.earlier_data(before)
        changed = [t for t in rows if rows[t] != now[t]]
        # The widening is the one change to a stored column's definition; its values must survive.
        if changed:
            raise RuntimeError("migrations changed existing rows of: " + ", ".join(changed))
        if self.sql("SELECT IfYesReceivedHCLMyScholar FROM Applicant LIMIT 1") != wide:
            raise RuntimeError("the widened column lost its value")
        if self.host("applied").split() != names:
            raise RuntimeError("the ledger does not list the migrations in order")
        if self.host("live").strip() != sha:
            raise RuntimeError("the new commit is not recorded as live")
        self.host("healthy")

        # Old code writes to the migrated schema; the files of a repeated release change nothing.
        self.sql(self.synthetic_row("Applicant"))
        self.host("fetch", sha, Path(bundle).resolve().as_uri(), digest)
        self.host("install", sha, "rehearsal-2", "-", *names)
        if self.host("applied").split() != names:
            raise RuntimeError("a repeated release changed the ledger")

        # Code rollback on the migrated database: files return, the schema stays.
        replaced_loginmodel = (self.app / "application/models/loginmodel.php")
        kept = replaced_loginmodel.read_bytes() if replaced_loginmodel.exists() else None
        self.host("restore", base)
        if self.host("live").strip() != base:
            raise RuntimeError("the previous release is not recorded after the restore")
        after_files = _tree(self.app)
        retained = set(myscholar.RETAINED_ON_RESTORE)
        differing = sorted(p for p in set(before_files) | set(after_files)
                           if before_files.get(p) != after_files.get(p) and p not in retained)
        if differing:
            raise RuntimeError("the restore did not return these files: " + ", ".join(differing[:10]))
        if (self.app / "application/config/database.php").read_bytes() != marker:
            raise RuntimeError("the release touched the settings file")
        if kept is not None and replaced_loginmodel.read_bytes() != kept:
            raise RuntimeError("the restore did not keep the current login model")
        if self.columns() != after:
            raise RuntimeError("the restore changed the schema")
        self.host("healthy")

        return {"version": 1, "result": "passed", "application": "myscholar", "sha": sha, "base": base,
                "artifact_sha256": digest, "snapshot_sha256": SNAPSHOT_SHA256, "schema_fingerprint": SCHEMA_FINGERPRINT,
                "mysql": MYSQL_IMAGE,
                "migrations": [{"name": m["name"], "sha256": m["sha256"], "step": steps[m["name"]]} for m in planned],
                "rollback": (f"code restored to {base} from the files the release saved, with the current login model "
                             "kept; the schema and its data stay. Rehearsed on the previous commit rebuilt from source, "
                             "not on the unmanaged bytes running before this pipeline")}

    def close(self):
        if getattr(self, "port", None):
            subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True, timeout=120)
        if getattr(self, "httpd", None):
            self.httpd.shutdown()
        shutil.rmtree(self.dir, ignore_errors=True)


def rehearse(repo, sha, base, bootstrap, artifact, digest, planned, directory):
    snapshot = (INPUTS / "schema-snapshot.sql").read_text()
    (Path(directory) / "base").mkdir(parents=True, exist_ok=True)
    base_bundle, _ = myscholar.build_artifact(repo, base, Path(directory) / "base")
    rehearsal = Rehearsal(Path(directory) / "rehearsal")
    try:
        return rehearsal.run(sha, base, artifact, digest, snapshot, base_bundle, planned)
    finally:
        rehearsal.close()
