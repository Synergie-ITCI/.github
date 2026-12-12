"""LoginSSO database rehearsal, run in CI in place of a staging server.

The built release is installed by the real host script (loginsso.sh) on a
throwaway MySQL 5.7.42 loaded from the production schema snapshot and synthetic
rows, then restored. Any failed step raises, and nothing is stored or released.
It needs Docker, a MySQL client and flock, and no cloud access.
"""

import base64
import hashlib
import json
import os
import secrets
import subprocess
import tarfile
import time
from pathlib import Path

import loginsso

HERE = Path(__file__).resolve().parent
MYSQL_IMAGE = "mysql:5.7.42@sha256:2eabad08824e3120dbec9096c276e3956e1922636c06fbb383ae9ea9c499bf43"
DATABASE = "loginsso_rehearsal"
DB_CONTAINER = "loginsso-rehearsal-db"
APP = "loginsso-app-1"
HEALTH_URL = "http://127.0.0.1:8001/login"
AWARE = "2026_12_11_000001_add_admin_centre_fields_to_users_table"
AUDIT = "2026_12_11_000002_create_admin_audit_events_table"
RECONCILE = "2026_12_11_000004_reconcile_june_users_blocked_at_index"
DB_WAIT_SECONDS = 180


def _run(args, stdin=None, env=None):
    done = subprocess.run(args, input=stdin, env=env, capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(f"rehearsal step failed: {Path(args[0]).name} "
                           f"{' '.join(args[1:3])}: {(done.stderr or done.stdout)[-600:]}")
    return done.stdout


# ---------- what must hold between the schema before and after ----------

def _rows(listing):
    return [line.split("\t") for line in listing.splitlines() if line]


def incompatibilities(before, after):
    """Why code written for the `before` schema could not use the `after` schema.

    Only additions are allowed: nothing existing is removed or changed, and a new
    column, unique index, constraint or trigger on an existing table must not
    reject what the earlier code writes. A new unique index is safe only if it
    holds a new column the earlier code leaves NULL. A new foreign key must not
    stop the earlier code deleting a row of an earlier table.
    """
    before, after = _rows(before), _rows(after)

    def columns(rows):  # position is left out: adding a column in the middle moves later ones
        return {(r[1], r[2]): tuple(r[4:]) for r in rows if r[0] == "C"}

    def others(rows, kind):
        return {tuple(r) for r in rows if r[0] == kind}

    tables = {r[1] for r in before if r[0] == "T"}
    old, new, problems = columns(before), columns(after), []
    for kind, label in (("D", "database default"), ("T", "table"), ("I", "index"), ("F", "foreign key"),
                        ("G", "trigger"), ("R", "routine"), ("M", "recorded migration")):
        problems += [f"{label} removed or changed: {' '.join(row[1:3])}"
                     for row in sorted(others(before, kind) - others(after, kind))]
    for key, value in sorted(old.items()):
        if new.get(key) != value:
            problems.append(f"column removed or changed: {key[0]}.{key[1]}")
    for key, (_, nullable, default, extra, _collation) in sorted((k, v) for k, v in new.items() if k not in old):
        if key[0] in tables and nullable == "NO" and default == "~" and "auto_increment" not in extra:
            problems.append(f"new column the previous code cannot fill: {key[0]}.{key[1]}")
    def left_null(key):  # NULL in every row the earlier code writes, so never a duplicate
        if key in old or key not in new:
            return False
        _, nullable, default, extra, _collation = new[key]
        return nullable == "YES" and default == "~" and "GENERATED" not in extra.upper()

    had = {(r[1], r[2]) for r in before if r[0] in "IF"}
    indexed = {}
    for r in after:
        if r[0] == "I" and r[5] == "0" and r[1] in tables and (r[1], r[2]) not in had:
            indexed.setdefault((r[1], r[2]), []).append(r[4])
        if r[0] == "F" and r[1] in tables and (r[1], r[2]) not in had and (r[1], r[3]) in old:
            problems.append(f"new constraint on an existing column: {r[1]}.{r[3]}")
        if r[0] == "F" and (r[1], r[2]) not in had and r[4] in tables and r[7] in ("RESTRICT", "NO ACTION"):
            problems.append(f"new foreign key stops the previous code deleting from {r[4]}: {r[1]}.{r[3]}")
        if r[0] == "G" and r[1] in tables and tuple(r) not in others(before, "G"):
            problems.append(f"new trigger on an existing table: {r[1]}")
    for (table, name), parts in indexed.items():
        if all((table, c) in old for c in parts):
            problems.append(f"new unique index on existing columns: {table}.{name}")
        elif not any(left_null((table, c)) for c in parts):
            problems.append(f"new unique index that rows of the previous code can collide in: {table}.{name}")
    return problems


# ---------- the rehearsal ----------

class Rehearsal:
    def __init__(self, directory, port=3306):
        self.directory, self.port = Path(directory).resolve(), port
        self.app, self.work = self.directory / "app", self.directory / "work"
        for folder in (self.app, self.work, self.directory / "logs"):
            folder.mkdir(parents=True, exist_ok=True)
        self.password, self.files = secrets.token_hex(24), {}
        self.options = self.directory / "client.cnf"
        self._private(self.options, f"[client]\nhost=127.0.0.1\nport={port}\nprotocol=tcp\n"
                                    f"user=root\npassword={self.password}\n")

    @staticmethod
    def _private(path, text):
        path.touch(mode=0o600)
        path.chmod(0o600)
        path.write_text(text)

    def settings(self):
        values = {
            "APP_NAME": '"Synergie SSO"', "APP_ENV": "production", "APP_DEBUG": "false",
            "APP_KEY": "base64:" + base64.b64encode(secrets.token_bytes(32)).decode(),
            "APP_URL": "http://localhost:8001", "LOG_CHANNEL": "single", "CACHE_DRIVER": "file",
            "SESSION_DRIVER": "file", "QUEUE_CONNECTION": "sync", "DB_CONNECTION": "mysql",
            "DB_PORT": str(self.port), "DB_DATABASE": DATABASE, "DB_USERNAME": "root", "DB_PASSWORD": self.password,
            "MICROSOFT_TENANT": "11111111-1111-4111-8111-111111111111",
            "MICROSOFT_CLIENT_ID": "synthetic-client", "MICROSOFT_CLIENT_SECRET": "synthetic-secret",
            "MICROSOFT_REDIRECT_URI": "http://localhost:8001/auth/microsoft/callback",
            "SSO_SUPER_ADMINS": "rehearsal.admin@example.invalid",
            "SSO_EMERGENCY_ADMINS": "rehearsal.breakglass@example.invalid",
        }
        self._private(self.app / ".env.production", "".join(f"{k}={v}\n" for k, v in values.items()))

    def client_env(self):  # no login file of the runner's may override the options
        return dict(os.environ, MYSQL_TEST_LOGIN_FILE=str(self.directory / "no-login-file"))

    def sql(self, query, database=DATABASE):
        return _run(["mysql", f"--defaults-file={self.options}", "--default-character-set=utf8mb4",
                     "--batch", "--skip-column-names", database, "-e", query], env=self.client_env())

    def load(self, script):
        # --binary-mode: client commands such as \! in the file are not obeyed.
        _run(["mysql", f"--defaults-file={self.options}", "--binary-mode",
              "--default-character-set=utf8mb4", DATABASE], stdin=script, env=self.client_env())

    def start_database(self, header):
        subprocess.run(["docker", "rm", "-f", "-v", DB_CONTAINER], capture_output=True)
        _run(["docker", "run", "-d", "--name", DB_CONTAINER, "-p", f"{self.port}:3306",
              "-e", "MYSQL_ROOT_PASSWORD", MYSQL_IMAGE, f"--sql-mode={header['sql_mode']}",
              f"--explicit-defaults-for-timestamp={header['explicit_defaults_for_timestamp']}"],
             env=dict(os.environ, MYSQL_ROOT_PASSWORD=self.password))
        deadline = time.monotonic() + DB_WAIT_SECONDS
        while True:  # TCP answers only once first-time initialisation is over
            try:
                self.sql("SELECT 1", "mysql")
                break
            except RuntimeError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(2)
        self.sql(f"DROP DATABASE IF EXISTS {DATABASE}; CREATE DATABASE {DATABASE} CHARACTER SET "
                 f"{header['database_charset']} COLLATE {header['database_collation']}", "mysql")

    def host(self, *args):
        """The real host script, as the fixed document runs it on the server."""
        env = dict(os.environ, APP_DIR=str(self.app), WORK_DIR=str(self.work), HEALTH_URL=HEALTH_URL,
                   LOG_DIR=str(self.directory / "logs"), DEPLOY_ENV="rehearsal")
        return _run(["bash", str(HERE / "loginsso.sh"), *args], env=env)

    def compose(self, *args):
        return _run(["docker", "compose", "--project-name", "loginsso", "--project-directory", str(self.app),
                     "-f", str(self.app / "docker-compose.yml"), *args])

    def probe(self):
        out = _run(["docker", "exec", "-i", "-u", "www-data", APP, "php"],
                   stdin=self.files["probe.php"])
        if "probe-ok" not in out:
            raise RuntimeError("the application could not read and write the database: " + out[-400:])

    def data(self, listing):
        """Count and checksum of the earlier columns of every earlier table."""
        columns = {}
        for row in _rows(listing):
            if row[0] == "C" and row[1] != "migrations":
                columns.setdefault(row[1], []).append(row[2])
        values = {}
        for table, names in sorted(columns.items()):
            joined = ", ".join(f"IFNULL(`{name}`, '~')" for name in sorted(names))
            values[table] = self.sql(
                f"SELECT COUNT(*), IFNULL(SUM(CRC32(CONCAT_WS('#', {joined}))), 0) FROM `{table}`").strip()
        return values

    def close(self):
        if (self.app / "docker-compose.yml").exists():
            subprocess.run(["docker", "compose", "--project-name", "loginsso", "--project-directory", str(self.app),
                            "-f", str(self.app / "docker-compose.yml"), "down", "-v"], capture_output=True)
        subprocess.run(["docker", "rm", "-f", "-v", DB_CONTAINER], capture_output=True)

    def run(self, sha, base, bundle, digest, snapshot, compose, previous, migrations, rebuilt):
        """previous: the local image restored to; rebuilt: whether it is the previous commit's code."""
        if set(self.files) != set(loginsso.REHEARSAL_FILES):
            raise RuntimeError("the rehearsal inputs were not read")
        header = loginsso.parse_snapshot(snapshot)
        pending = [m["name"] for m in migrations]
        self.settings()
        (self.app / "docker-compose.yml").write_bytes(compose)
        self.start_database(header)
        self.load(snapshot)
        found = self.host("fingerprint").strip()
        if found != header["fingerprint"]:
            raise RuntimeError("the loaded snapshot does not have the fingerprint taken from production")
        self.load(self.files["seed.sql"])

        _run(["docker", "tag", previous, "loginsso-app:latest"])
        self.compose("up", "-d", "--no-build", "app")
        if rebuilt:  # the previous code works on the schema it was written for
            self.host("healthy")
            self.probe()
        before = self.host("listing")
        rows = self.data(before)

        # Install exactly as production does: record-only steps, then each migration.
        self.host("fetch", sha, Path(bundle).resolve().as_uri(), digest)
        report = self.host("install", sha, "rehearsal", "allowed", *pending)
        steps = {}
        for line in report.splitlines():
            for prefix, step in (("recorded without running: ", "recorded"), ("ran: ", "ran")):
                if line.startswith(prefix):
                    steps[line[len(prefix):]] = step

        after = self.host("listing")
        problems = incompatibilities(before, after)
        if problems:
            raise RuntimeError("the migrated schema is not compatible with the previous one: " + "; ".join(problems))
        changed = [table for table, value in self.data(before).items() if rows[table] != value]
        if changed:
            raise RuntimeError("migrations changed existing rows of: " + ", ".join(changed))
        applied = set(self.sql("SELECT migration FROM migrations").split())
        with tarfile.open(bundle) as archive:
            manifest = json.load(archive.extractfile("release.json"))
        missing = [m["name"] for m in manifest["migrations"] if m["name"] not in applied]
        if missing:
            raise RuntimeError("migrations of the image are not recorded: " + ", ".join(missing))
        if RECONCILE in pending and not any(r[0] == "I" and r[1] == "users" and r[4] == "blocked_at"
                                            for r in _rows(after)):
            raise RuntimeError("users.blocked_at has no index after the reconcile migration")
        if AUDIT in pending and self.sql("SELECT COUNT(*) FROM admin_audit_events "
                                         "WHERE action = 'project.registered_out_of_band'").strip() != "1":
            raise RuntimeError("the audit row for the hand-registered project was not written")
        self.host("healthy")
        self.probe()
        self.load(self.files["old-write.sql"])

        # Code rollback on the migrated database, including the account conversion.
        deactivation = any(r[0] == "C" and r[1:3] == ["users", "deactivated_at"] for r in _rows(after))
        if deactivation:
            self.sql("UPDATE users SET deactivated_at = NOW() WHERE email = 'rehearsal.leaver@example.invalid'")
        aware = subprocess.run(["docker", "run", "--rm", "--network", "none", "--entrypoint", "sh", previous, "-c",
                                f"test -f /var/www/html/database/migrations/{AWARE}.php"],
                               capture_output=True).returncode == 0
        self.host("restore", base)
        if self.host("live").strip() != base:
            raise RuntimeError("the previous release is not running after the restore")
        self.host("healthy")
        if deactivation and not aware and self.sql(
                "SELECT blocked_at IS NOT NULL FROM users WHERE email = 'rehearsal.leaver@example.invalid'"
        ).strip() != "1":
            raise RuntimeError("the restore did not block a deactivated account")
        if rebuilt:
            self.probe()

        rollback = (f"rehearsed with a rebuild of the previous commit {base} from source, not the running bytes"
                    if rebuilt else
                    f"NOT rehearsed against the running image of {base}. Only the restore steps were run, with a "
                    "stand-in made from the new image; old code on the new schema was checked by structure rules only")
        return {"version": 1, "result": "passed", "application": "loginsso", "sha": sha, "base": base,
                "artifact_sha256": digest,
                "snapshot_sha256": hashlib.sha256(snapshot.encode()).hexdigest(),
                "schema_fingerprint": header["fingerprint"], "mysql": MYSQL_IMAGE,
                "migrations": [{"name": m["name"], "sha256": m["sha256"],
                                "step": steps.get(m["name"], "already recorded")} for m in migrations],
                "rollback": rollback}


def stand_in(sha, base, directory):
    """A previous release to restore to when the running image cannot be had: the new
    image under the previous commit's label, without the deactivation code marker."""
    folder = Path(directory) / "stand-in"
    folder.mkdir()
    (folder / "Dockerfile").write_text(
        f"FROM loginsso-release:{sha}\nLABEL org.synergie.commit={base}\n"
        f"RUN rm -f /var/www/html/database/migrations/{AWARE}.php\n")
    image = f"loginsso-stand-in:{base}"
    _run(["docker", "build", "--platform", loginsso.PLATFORM, "-t", image, str(folder)])
    return image


def from_repository(repo, sha, base, bootstrap, artifact, digest, migrations, directory):
    """Take the snapshot, rehearsal inputs and compose file from the commit, then rehearse."""
    directory = Path(directory)
    snapshot = loginsso.read_snapshot(repo, sha)[0].decode()
    compose = loginsso._git(repo, "show", f"{sha}:docker-compose.yml")
    # The image built by hand before this pipeline cannot be rebuilt as it runs.
    rebuilt = base != bootstrap
    previous = loginsso.build_image(repo, base, directory) if rebuilt else stand_in(sha, base, directory)
    rehearsal = Rehearsal(directory / "rehearsal")
    rehearsal.files = loginsso.read_rehearsal_files(repo, sha)
    try:
        return rehearsal.run(sha, base, artifact, digest, snapshot, compose, previous, migrations, rebuilt)
    finally:
        rehearsal.close()
