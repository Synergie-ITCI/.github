"""The LoginSSO adapter: CI database rehearsal, disclosure base, caller and roles.

End to end: real runner, real rehearsal, real SSM document and host script,
throwaway repositories. Docker, MySQL and the health page are stand-ins with state.
"""

import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_release_run as base  # noqa: E402
from test_release_run import ROOT, authority, release_aws, run, sh, signed, trust  # noqa: E402
import loginsso  # noqa: E402
import loginsso_rehearsal as rehearsals  # noqa: E402
import release_approve  # noqa: E402

sys.path.insert(0, str(ROOT / "pr-qa"))
import pr_qa  # noqa: E402

REPOSITORY = "Synergie-ITCI/LoginSSO"
SCRIPT = ROOT / "tools" / "adapters" / "loginsso.sh"
M = "database/migrations/"
JUNE = sorted(loginsso.RECORD_ONLY)
AWARE = "2026_12_11_000001_add_admin_centre_fields_to_users_table"
FIRST = "2014_10_12_000000_create_users_table"
COLUMNS = ["users.id", "users.blocked_at", "project_user.id", "project_assignment_audits.id", "migrations.id"]
COMPOSE = "services:\n  app:\n    build:\n      context: .\n"
DOCKERFILE = ("FROM node:24@sha256:" + "a" * 64 + " AS frontend\n"
              "FROM php:8.4@sha256:" + "b" * 64 + " AS app\n"
              "COPY --from=composer:2@sha256:" + "c" * 64 + " /usr/bin/composer /usr/bin/composer\n"
              "COPY --from=frontend /app/public/build ./public/build\n")
EMERGENCY, SUPER = "breakglass@example.invalid", "owner@example.invalid"
SETTINGS = {"APP_NAME": "Synergie", "APP_KEY": "base64:x", "APP_ENV": "production", "APP_DEBUG": "false",
            "DB_DATABASE": "login_sso", "DB_USERNAME": "u", "DB_PASSWORD": 'p"w\\d', "SSO_EMERGENCY_ADMINS": EMERGENCY,
            "SSO_SUPER_ADMINS": f'"{SUPER}"', "MICROSOFT_REDIRECT_URI": "https://example.invalid/callback"}


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


# Stand-ins for the rehearsal inputs; the real ones name the schema and stay in the private repository.
REHEARSAL_INPUTS = {"seed.sql": "-- rehearsal.admin rows\n", "old-write.sql": "-- the previous code writes\n",
                    "probe.php": "<?php echo 'probe-ok';\n"}


# The stand-in database's schema, as the host script's listing query would return it.
LISTING = '''
def listing(db):
    lines = ["D\\tlatin1\\tlatin1_swedish_ci"]
    lines += [f"T\\t{t}\\tBASE TABLE\\tInnoDB\\tc" for t in {c.split(".")[0] for c in db["columns"]}]
    for column in db["columns"]:
        table, name = column.split(".")
        null = "NO" if column in db.get("required", []) else "YES"
        lines.append(f"C\\t{table}\\t{name}\\t1\\tint\\t{null}\\t~\\t\\t~")
    lines += [f"M\\t{name}" for name in db["applied"]]
    return sorted(lines)
'''
exec(LISTING)

STUB_DOCKER = r'''
import gzip, hashlib, json, os, sys
from pathlib import Path
state = Path(os.environ["DOCKER_STATE"]); state.mkdir(parents=True, exist_ok=True)
store = state / "docker.json"
data = json.loads(store.read_text()) if store.exists() else {"images": {}, "tags": {}, "container": None, "log": []}
args = sys.argv[1:]
data["log"].append(args)
def done(code=0):
    store.write_text(json.dumps(data)); sys.exit(code)
def image(ref):
    ref = data["tags"].get(ref, ref)
    if ref not in data["images"]: done(1)
    return ref
def database():
    path = state / "db.json"
    return path, json.loads(path.read_text())
if args[0] == "info":
    print("/var/lib/docker" if "DockerRootDir" in args[-1] else os.environ.get("ARCH", "x86_64")); done()
if args[:2] == ["compose", "version"]: done()
if args[0] == "rm": done()
if args[0] == "build":
    context = Path(args[-1])
    if "--label" in args:
        label = args[args.index("--label") + 1].split("=")[1]
        files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in context.glob("database/migrations/*.php")}
    else:  # the stand-in previous release
        lines = (context / "Dockerfile").read_text().splitlines()
        label = lines[1].split("=")[1]
        files = dict(data["images"][image(lines[0].split()[1])]["files"])
        files.pop(lines[2].rsplit("/", 1)[1], None)
    key = "sha256:" + hashlib.sha256(json.dumps([label, files]).encode()).hexdigest()
    data["images"][key] = {"commit": label, "files": files}
    data["tags"][args[args.index("-t") + 1]] = key
    done()
if args[0] == "run" and args[1] == "-d": done()
if args[0] == "run":
    ref, script = image(args[args.index("--entrypoint") + 2]), args[-1]
    files = data["images"][ref]["files"]
    if script.startswith("find "):
        print(os.environ.get("BAKED", ""))
    elif script.startswith("test -f "):
        done(0 if script.rsplit("/", 1)[1] in files else 1)
    else:
        for name, value in sorted(files.items()): print(f"{value}  {name}")
    done()
if args[0] == "save":
    ref = image(args[-1])
    Path(args[2]).write_text(json.dumps({"id": ref, "tag": args[-1], "image": data["images"][ref]})); done()
if args[0] == "load":
    loaded = json.loads(gzip.decompress(Path(args[-1]).read_bytes()))
    data["images"][loaded["id"]] = loaded["image"]; data["tags"][loaded["tag"]] = loaded["id"]; done()
if args[0] == "tag":
    data["tags"][args[2]] = image(args[1]); done()
if args[:2] == ["image", "inspect"]:
    ref = image(args[-1])
    print(ref if ".Id" in args[3] else data["images"][ref]["commit"] or "<no value>"); done()
box = data["container"]
if args[0] == "inspect":
    if not box: done(1)
    if ".Image" in args[2]: print(box["image"])
    elif "Running" in args[2]: print("true" if box["running"] else "false")
    else: print(box["compose"])
    done()
if args[0] == "logs":
    path = state / "container.log"; print(path.read_text() if path.exists() else ""); done()
if args[0] == "exec" and args[-1] == "php":  # the database probe inside the application
    sys.stdin.read()
    flag = state / "probe-fails"
    commit = data["images"][box["image"]]["commit"]
    if flag.exists() and flag.read_text() in ("", commit): done(1)
    print("probe-ok"); done()
if args[0] == "exec":
    path = state / "laravel.log"; text = path.read_text() if path.exists() else ""
    if "wc -c" in args[-1]: print(len(text))
    else: sys.stdout.write(text[int(args[-1].split()[2].lstrip("+")) - 1:])
    done()
if args[0] == "compose":
    file = args[args.index("-f") + 1]
    if not Path(file).is_file(): done(1)
    if "down" in args:
        data["container"] = None; done()
    if "run" in args:
        name = args[-1].split("/")[-1][:-4]
        path, db = database()
        db["runs"].append(name)
        if (state / "fail-migration").exists():
            path.write_text(json.dumps(db)); done(1)
        db["applied"].append(name)
        if name.startswith("2026_12_11_000001"): db["columns"].append("users.deactivated_at")
        if (state / "drops-column").exists(): db["columns"].remove("users.id")
        if (state / "requires-column").exists():
            db["columns"].append("users.needed"); db.setdefault("required", []).append("users.needed")
        if (state / "changes-rows").exists(): db["rows"] = "changed"
        path.write_text(json.dumps(db)); done()
    if "up" in args:
        data["container"] = {"image": image("loginsso-app:latest"), "compose": file, "running": True}; done()
done(64)
'''

STUB_MYSQL = r'''
import json, os, re, stat, sys
from pathlib import Path
path = Path(os.environ["DOCKER_STATE"]) / "db.json"
db = json.loads(path.read_text()) if path.exists() else {}
assert sys.argv[1].startswith("--defaults-file=")  # no other option file is read
assert "--default-character-set=utf8mb4" in sys.argv
assert not Path(os.environ["MYSQL_TEST_LOGIN_FILE"]).exists()
options = Path(sys.argv[1].split("=", 1)[1])
assert stat.S_IMODE(options.stat().st_mode) == 0o600
assert not any("password" in a.lower() and "=" in a and "defaults" not in a for a in sys.argv)
def save():
    path.write_text(json.dumps(db))
if "-e" not in sys.argv:  # a script on standard input
    script = sys.stdin.read()
    if script.startswith("-- loginsso-schema-snapshot"):
        columns = re.search(r"/\* test-columns: (.*?) \*/", script).group(1).split()
        applied = re.findall(r"\(\d+,'(\w+)',\d+\)", script)
        db = {"applied": applied, "columns": columns, "runs": [], "converted": 0}
    elif "rehearsal.admin" in script:
        db["seeded"] = True
    else:
        db["old_writes"] = db.get("old_writes", 0) + 1
    save(); sys.exit(0)
exec(LISTING_SOURCE)
query = sys.argv[-1]
if query == "SELECT 1" or query.startswith("DROP DATABASE"): sys.exit(0)
if query.startswith("SELECT 'D'"): print("\n".join(listing(db)))
elif query.startswith("SELECT migration"): print("\n".join(db["applied"]))
elif query.startswith("SELECT COUNT(*), IFNULL"): print(db.get("rows", "1\t1"))
elif "FROM admin_audit_events" in query: print(1)
elif query.startswith("SELECT COUNT(*)"):
    table = re.search(r"table_name = '(\w+)'", query).group(1)
    column = re.search(r"column_name = '(\w+)'", query)
    wanted = f"{table}.{column.group(1)}" if column else f"{table}."
    print(sum(c == wanted if column else c.startswith(wanted) for c in db["columns"]))
elif query.startswith("SELECT CONCAT"): print("\n".join(db["columns"]))
elif query.startswith("SELECT COALESCE(SUM"): print(1000)
elif query.startswith("SELECT table_name"): print("users")
elif query.startswith("SELECT blocked_at"): print(1 if db["converted"] else 0)
elif query.startswith("INSERT INTO migrations"): db["applied"].append(re.search(r"SELECT '(\w+)'", query).group(1))
elif query.startswith("UPDATE users SET deactivated_at"): db["left"] = True
elif query.startswith("UPDATE users SET blocked_at"): db["converted"] += 1
else: sys.exit(1)
save()
'''.replace("LISTING_SOURCE", repr(LISTING))

STUB_CURL = r'''
import json, os, sys
from pathlib import Path
if any(a.startswith("file://") for a in sys.argv[1:]):
    os.execv("/usr/bin/curl", ["curl", *sys.argv[1:]])
state = Path(os.environ["DOCKER_STATE"])
data = json.loads((state / "docker.json").read_text())
commit = data["images"][data["container"]["image"]]["commit"]
broken = state / "broken"
sys.exit(22 if broken.exists() and broken.read_text() == commit else 0)
'''

STUB_SHELL = {
    "mysqldump": ("case \"$1\" in --help|--defaults-file=*) ;; *) exit 9 ;; esac\n"
                  "echo 'CREATE TABLE `users` ('\n"
                  "case \"$*\" in *--default-character-set=utf8mb4*) printf '\\360\\237\\230\\200\\n' ;; *) echo '?' ;; esac\n"
                  "echo '-- Dump completed'"),
    "df": ("free=${FREE_KB:-99999999}; [ \"$2\" != /var/lib/docker ] || free=${DOCKER_FREE_KB:-$free}\n"
           "echo header; echo \"disk 1 1 $free 1% /\""),
    "flock": "exit 0",
    "runuser": "shift 3; exec \"$@\"",
}


def stubs(directory):
    directory.mkdir()
    for name, body in (("docker", STUB_DOCKER), ("mysql", STUB_MYSQL), ("curl", STUB_CURL)):
        (directory / name).write_text(f"#!{sys.executable} -I\n{body}")
    for name, body in STUB_SHELL.items():
        (directory / name).write_text(f"#!/bin/sh\n{body}\n")
    if not shutil.which("sha256sum"):
        (directory / "sha256sum").write_text('#!/bin/sh\nexec /usr/bin/shasum -a 256 "$@"\n')
    for path in directory.iterdir():
        path.chmod(0o755)


def snapshot_text(applied, columns=COLUMNS, fingerprint=None):
    fingerprint = fingerprint or digest("\n".join(listing({"applied": applied, "columns": columns})) + "\n")
    rows = ",".join(f"({n},'{name}',1)" for n, name in enumerate(applied, 1))
    return ("-- loginsso-schema-snapshot v1\n"
            f"-- fingerprint: {fingerprint}\n"
            "-- exported_at: 2026-12-12T00:00:00Z\n"
            "-- server_version: 5.7.42-log\n"
            "-- database_charset: latin1\n"
            "-- database_collation: latin1_swedish_ci\n"
            "-- sql_mode: NO_ENGINE_SUBSTITUTION\n"
            "-- explicit_defaults_for_timestamp: 0\n"
            "\n"
            f"CREATE TABLE `users` (`id` int /* test-columns: {' '.join(columns)} */);\n"
            f"INSERT INTO `migrations` VALUES {rows};\n")


class FakeAws(base.FakeAws):
    '''S3 as a directory; SSM by executing the real LoginSSO document.'''

    def __init__(self, store, env, environment, settings):
        self.store, self.env, self.sent = store, env, []
        self.document = release_aws.document(
            "loginsso", environment, "ubuntu", settings["APP_DIR"], settings["LOG_DIR"],
            settings["HEALTH_URL"], settings["WORK_DIR"])


class LoginSsoCase(unittest.TestCase):
    '''A production host that runs the image built before this pipeline, and a CI runner.'''

    commit, quiet = base.ReleaseTests.commit, base.ReleaseTests.quiet

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.top = Path(temp.name).resolve()
        self.origin, self.work = self.top / "origin.git", self.top / "work"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True)
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.work)], check=True, capture_output=True)

        # The first live release: June migrations in their original form.
        first = {"docker-compose.yml": COMPOSE, "Dockerfile": DOCKERFILE, ".env.example": "APP_KEY=\n"}
        first.update({f"{M}{name}.php": f"<?php // {name} v1\n" for name in JUNE})
        self.old = self.commit(first, "main")
        sh(self.work, "push", "-q", "origin", "HEAD:staging")

        pins = {name: (digest(f"<?php // {name} v1\n"), digest(f"<?php // {name} v2\n")) for name in JUNE}
        script = SCRIPT.read_text()
        for name, (_, after) in pins.items():
            script = script.replace(loginsso.RECORD_ONLY[name][1], after)
        script = re.sub(r"EMERGENCY_ADMINS_SHA256=\w+", f"EMERGENCY_ADMINS_SHA256={digest(EMERGENCY)}", script)
        script = re.sub(r"SUPER_ADMINS_SHA256=\w+", f"SUPER_ADMINS_SHA256={digest(SUPER)}", script)
        self.assertIn("SECONDS + 90", script)
        script = script.replace("SECONDS + 90", "SECONDS + 1")  # do not wait out a release that is broken on purpose
        tooling = self.top / "tooling" / "adapters"
        tooling.mkdir(parents=True)
        (tooling / "loginsso.sh").write_text(script)
        stubs(self.top / "bin")

        path = f"{self.top / 'bin'}:{os.environ['PATH']}"
        self.ci = self.top / "runner-docker"
        for patcher in (mock.patch.object(release_aws, "HERE", self.top / "tooling"),
                        mock.patch.object(rehearsals, "HERE", tooling),
                        mock.patch.object(loginsso, "RECORD_ONLY", pins),
                        mock.patch.object(loginsso, "REHEARSAL_FILES",
                                          {name: digest(text) for name, text in REHEARSAL_INPUTS.items()}),
                        mock.patch.object(loginsso, "COMPOSE_SHA256", digest(COMPOSE)),
                        mock.patch.object(run, "RETRY_SECONDS", 0), mock.patch.object(release_aws, "RETRY_SECONDS", 0),
                        mock.patch.dict(os.environ, {"PATH": path, "DOCKER_STATE": str(self.ci),
                                                     "GITHUB_REPOSITORY": REPOSITORY,
                                                     "GITHUB_STEP_SUMMARY": str(self.top / "summary")})):
            patcher.start()
            self.addCleanup(patcher.stop)
        for name in run.CLOUD_CREDENTIALS:
            os.environ.pop(name, None)  # restored by the patched environment

        self.store, app, work, state = (self.top / name for name in ("s3", "app", "release", "state"))
        for folder in (app, work, state):
            folder.mkdir()
        (app / "docker-compose.yml").write_text(COMPOSE)
        self.settings = {"APP_DIR": str(app), "WORK_DIR": str(work), "LOG_DIR": str(self.top / "logs"),
                         "HEALTH_URL": "http://127.0.0.1:8001/login"}
        old_image = "sha256:" + "0" * 64
        (state / "docker.json").write_text(json.dumps({
            "images": {old_image: {"commit": None, "files": {f"{n}.php": pins[n][0] for n in JUNE}}},
            "tags": {"loginsso-app:latest": old_image}, "log": [],
            "container": {"image": old_image, "compose": str(app / "docker-compose.yml"), "running": True}}))
        (state / "db.json").write_text(json.dumps({"applied": [FIRST], "runs": [], "converted": 0,
                                                   "columns": COLUMNS}))
        (work / "unlabelled-image").write_text(f"{old_image} {self.old} {'d' * 64}\n")
        self.env = dict(os.environ, DOCKER_STATE=str(state))
        self.configure()
        self.production = release_aws.Host(FakeAws(self.store, self.env, "production", self.settings), "production")
        # The job that stores the release can only write to S3: any server contact fails the test.
        self.uploader = release_aws.Host(SimpleNamespace(put_artifact=self.production.aws.put_artifact), "staging")

        self.runner = self.top / "runner"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.runner)], check=True)
        self.api = base.Api(self.work, self.origin)
        trust(self)
        self.entry = dict(run.application(REPOSITORY, "loginsso"), bootstrap_live_sha=self.old)
        self.handed = self.top / "handed"

    def configure(self, **changes):
        values = dict(SETTINGS)
        values.update(changes)
        path = Path(self.settings["APP_DIR"]) / ".env.production"
        path.write_text("".join(f"{k}={v}\n" for k, v in values.items() if v is not None))
        path.chmod(0o600)

    def db(self):
        return json.loads((self.top / "state" / "db.json").read_text())

    def set_db(self, **changes):
        (self.top / "state" / "db.json").write_text(json.dumps(dict(self.db(), **changes)))

    def docker(self):
        return json.loads((self.top / "state" / "docker.json").read_text())

    def candidate(self, extra=None, promoted=True, snapshot=True):
        files = {f"{M}{name}.php": f"<?php // {name} v2\n" for name in JUNE}
        files[f"{M}{AWARE}.php"] = "<?php // admin fields\n"
        files.update({loginsso.REHEARSAL + name: text for name, text in REHEARSAL_INPUTS.items()})
        if snapshot:  # exported from what production has now
            db = self.db()
            files[loginsso.SNAPSHOT] = snapshot_text(db["applied"], db["columns"])
        files.update(extra or {})
        sha = self.commit(files, "staging")
        if promoted:  # main already contains the candidate, as it does for the first release
            sh(self.work, "push", "-q", "origin", "HEAD:main")
        sh(self.runner, "fetch", "-q", "origin")
        return sha

    def base(self):
        return run.disclosure_base(self.api, self.entry, run.PRODUCTION_ENV)

    def rehearse(self, sha, live_base=None):
        shutil.rmtree(self.handed, ignore_errors=True)
        self.quiet(run.rehearse, self.api, self.runner, loginsso, self.entry, sha, live_base or self.base(),
                   self.handed)
        return json.loads((self.handed / "rehearsal.json").read_text())

    def keep(self, sha, live_base=None):
        self.quiet(run.store_rehearsed, self.api, self.runner, self.uploader, loginsso, sha,
                   live_base or self.base(), self.handed)
        return [d for d in self.api.deployments if d["sha"] == sha][-1]["payload"]["candidate"]

    def built(self, sha):
        self.rehearse(sha)
        return self.keep(sha)

    def approve(self, candidate, **kwargs):
        self.api.tick()
        document = authority.approval_document(
            REPOSITORY, candidate["sha"], candidate["artifact_sha256"],
            any(m["risk"] for m in candidate["migrations"]), self.api.clock)
        self.api.run_id += 1
        env = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_RUN_ID": str(self.api.run_id),
               "AUTHORIZATION_INPUT": signed(self.owner, document), "GITHUB_REPOSITORY": REPOSITORY}
        kwargs.setdefault("live_base", self.base())
        return self.quiet(run.produce, self.api, self.runner, self.production, loginsso, env,
                          now=self.api.clock + timedelta(minutes=1), rehearsal=True, **kwargs)

    def live(self):
        return self.quiet(self.production.live)

    def host(self, *args, **extra):
        return subprocess.run(["bash", str(self.top / "tooling" / "adapters" / "loginsso.sh"), *args],
                              env=dict(self.env, DEPLOY_ENV="production", **self.settings, **extra),
                              capture_output=True, text=True)

    def records(self, environment=run.STAGING_ENV):
        return [d for d in self.api.deployments if d["environment"] == environment]


class ReleaseFlowTests(LoginSsoCase):
    def test_first_release_is_rehearsed_stored_and_installed_from_the_same_bytes(self):
        sha = self.candidate()
        note = self.rehearse(sha)
        self.assertEqual([(m["name"], m["step"]) for m in note["migrations"]],
                         [(n, "recorded") for n in JUNE] + [(AWARE, "ran")])
        self.assertEqual(note["artifact_sha256"], run.file_digest(self.handed / "release.tar"))
        self.assertEqual((note["base"], note["mysql"]), (self.old, rehearsals.MYSQL_IMAGE))
        self.assertIn("NOT rehearsed against the running image", note["rollback"])
        ci = json.loads((self.ci / "db.json").read_text())
        self.assertEqual((ci["runs"], ci["seeded"], ci["converted"], ci["old_writes"]), ([AWARE], True, 1, 1))
        self.assertIsNone(json.loads((self.ci / "docker.json").read_text())["container"])  # cleaned up
        self.assertEqual(self.db()["runs"], [])  # nothing touched production

        candidate = self.keep(sha)
        self.assertEqual([m["name"] for m in candidate["migrations"]], JUNE + [AWARE])
        self.assertEqual([bool(m["risk"]) for m in candidate["migrations"]], [False, False, False, True])
        self.assertIn("has not run on any server", (self.top / "summary").read_text())

        self.assertEqual(self.approve(candidate), "deployed")
        self.assertEqual(self.live(), sha)
        self.assertEqual(self.db()["runs"], [AWARE])
        self.assertTrue(set(JUNE + [AWARE]) <= set(self.db()["applied"]))
        self.assertEqual([c for c in self.docker()["log"] if c[0] == "build"], [])  # the host never builds
        ci_images = json.loads((self.ci / "docker.json").read_text())["images"]
        self.assertIn(self.docker()["container"]["image"], ci_images)
        saved = self.top / "release" / "rollback" / self.old
        self.assertEqual(sorted(p.name for p in saved.iterdir()), ["compose.yml", "env.production", "image-id"])
        self.assertEqual(len(list((self.store / "db" / "production").glob("*.backup.gz"))), 1)
        self.assertEqual(list((self.top / "release").glob("client.*")), [])
        self.assertEqual(self.base(), sha)  # the next release is measured from this record

    def test_the_entry_point_rehearses_then_stores(self):
        sha = self.candidate()
        env = {"GITHUB_TOKEN": "x", "GITHUB_SHA": sha, "APPLICATION": "loginsso", "TARGET_SETTINGS": "{}",
               "APP_CHECKOUT": str(self.runner), "REHEARSAL_DIR": str(self.handed)}
        for stage_name in ("rehearse", "staging"):
            with mock.patch.dict(os.environ, env), mock.patch.object(sys, "argv", ["release_run", stage_name]), \
                    mock.patch.object(run, "GitHub", return_value=self.api), \
                    mock.patch.object(run, "application", return_value=self.entry), \
                    mock.patch.object(release_aws, "from_settings", return_value=self.uploader):
                self.assertEqual(self.quiet(run.main), 0, (self.top / "summary").read_text())
        record = self.records()[-1]
        self.assertEqual([m["name"] for m in record["payload"]["candidate"]["migrations"]], JUNE + [AWARE])
        self.assertIs(record["payload"]["deployed_to_staging"], False)

    def test_a_later_release_rehearses_the_rollback_with_the_previous_code_rebuilt(self):
        self.assertEqual(self.approve(self.built(self.candidate())), "deployed")
        first = self.live()
        sha = self.candidate({f"{M}2027_01_01_000000_add_note.php": "<?php // note\n"})
        self.assertEqual(self.base(), first)
        note = self.rehearse(sha)
        self.assertEqual(note["rollback"],
                         f"rehearsed with a rebuild of the previous commit {first} from source, not the running bytes")
        candidate = self.keep(sha)
        self.assertEqual([m["name"] for m in candidate["migrations"]], ["2027_01_01_000000_add_note"])
        self.assertEqual(self.approve(candidate), "deployed")
        self.assertEqual(self.live(), sha)

    def test_nothing_is_released_without_the_snapshot(self):
        sha = self.candidate(snapshot=False)
        with self.assertRaisesRegex(RuntimeError, "snapshot is absent"):
            self.rehearse(sha)
        with self.assertRaisesRegex(run.Refused, "no rehearsal of this commit"):
            self.keep(sha)
        self.assertEqual((self.records(), self.store.exists()), ([], False))

    def test_a_snapshot_that_is_stale_or_not_faithful_stops_the_rehearsal(self):
        sha = self.candidate({loginsso.SNAPSHOT: snapshot_text([FIRST], fingerprint="1" * 64)})
        with self.assertRaisesRegex(RuntimeError, "fingerprint taken from production"):
            self.rehearse(sha)

    def test_rehearsal_inputs_must_be_present_and_as_reviewed(self):
        for name in REHEARSAL_INPUTS:
            path = loginsso.REHEARSAL + name
            for files, message in (({path: "-- weakened\n"}, "differs from the reviewed file"), (None, "is absent")):
                with self.subTest(name=name, message=message):
                    sh(self.work, "reset", "-q", "--hard", self.old)
                    sh(self.work, "push", "-q", "-f", "origin", "HEAD:staging", "HEAD:main")
                    sha = self.candidate(files or {}, promoted=False)
                    if files is None:
                        sh(self.work, "rm", "-q", path)
                        sh(self.work, "commit", "-q", "-m", "remove")
                        sh(self.work, "push", "-q", "origin", "HEAD:staging")
                        sh(self.runner, "fetch", "-q", "origin")
                        sha = sh(self.work, "rev-parse", "HEAD")
                    with self.assertRaisesRegex(RuntimeError, message):
                        self.rehearse(sha)
        self.assertEqual((self.records(), self.store.exists()), ([], False))

    def test_a_failed_rehearsal_stores_nothing(self):
        sha = self.candidate()
        self.ci.mkdir()
        for flag, text, message in (("fail-migration", "", "install"),
                                    ("drops-column", "", "column removed or changed|install"),
                                    ("requires-column", "", "previous code cannot fill: users.needed"),
                                    ("changes-rows", "", "changed existing rows"),
                                    ("probe-fails", "", "probe|php|exec"),
                                    ("broken", sha, "healthy")):
            with self.subTest(flag):
                (self.ci / flag).write_text(text)
                with self.assertRaisesRegex(RuntimeError, message):
                    self.rehearse(sha)
                (self.ci / flag).unlink()
                with self.assertRaisesRegex(run.Refused, "no rehearsal of this commit"):
                    self.keep(sha)
        self.assertEqual((self.records(), self.store.exists()), ([], False))

    def test_a_failed_restore_stops_the_rehearsal(self):
        sha = self.candidate()
        self.ci.mkdir()
        (self.ci / "broken").write_text(self.old)  # the restored release does not answer
        with self.assertRaisesRegex(RuntimeError, "healthy"):
            self.rehearse(sha)

    def test_the_rehearsal_refuses_cloud_credentials(self):
        sha = self.candidate()
        for name in run.CLOUD_CREDENTIALS:
            with self.subTest(name), mock.patch.dict(os.environ, {name: "x"}):
                with self.assertRaisesRegex(run.Refused, "must not hold cloud credentials"):
                    self.rehearse(sha)

    def test_only_a_record_of_these_bytes_and_migrations_is_stored(self):
        sha = self.candidate()
        note = self.rehearse(sha)
        path = self.handed / "rehearsal.json"
        for change in ({"result": "failed"}, {"sha": "1" * 40}, {"base": "1" * 40}, {"artifact_sha256": "1" * 64},
                       {"migrations": note["migrations"][1:]},
                       {"migrations": [dict(m, sha256="1" * 64) for m in note["migrations"]]}):
            with self.subTest(list(change)):
                path.write_text(json.dumps(dict(note, **change)))
                with self.assertRaisesRegex(run.Refused, "does not match"):
                    self.keep(sha)
        path.write_text(json.dumps(note))
        with open(self.handed / "release.tar", "ab") as out:
            out.write(b"x")
        with self.assertRaisesRegex(run.Refused, "does not match"):
            self.keep(sha)
        self.assertEqual(self.records(), [])

    def test_running_the_jobs_again_keeps_the_release_that_can_be_approved(self):
        sha = self.candidate()
        candidate = self.built(sha)
        self.keep(sha)  # the storing job again
        self.built(sha)  # every job again: a second build of the same commit
        self.assertEqual(len(self.records()), 1)
        # A later record that never finished does not hide the button.
        run.record(self.api, run.STAGING_ENV, sha, {"candidate": dict(candidate, artifact_sha256="1" * 64)})
        real = self.api.call

        def call(path, body=None, method=None):  # main already contains this candidate
            return {"commits": [], "ahead_by": 0} if path.startswith("compare/") else real(path, body, method)

        with mock.patch.object(self.api, "call", call):
            release = self.quiet(release_approve.waiting, self.api, REPOSITORY, "loginsso")
        self.assertEqual((release["artifact"], release["healthy"]), (candidate["artifact_sha256"], True))
        text = release_approve.describe(release)
        for words in ("NOT run on any server", "rehearsed in CI on synthetic rows", "NOT rehearsed against"):
            self.assertIn(words, text)
        self.assertEqual(self.approve(candidate), "deployed")

    def test_storing_again_after_the_upload_succeeded_still_records_it(self):
        sha = self.candidate()
        self.rehearse(sha)

        class Exists(Exception):
            response = {"Error": {"Code": "PreconditionFailed"}}

        uploader = mock.Mock()
        uploader.store.side_effect = Exists()
        self.quiet(run.store_rehearsed, self.api, self.runner, uploader, loginsso, sha, self.old, self.handed)
        self.assertEqual(len(self.records()), 1)
        uploader.store.side_effect = OSError("denied")
        self.api.deployments.clear()
        with self.assertRaises(OSError):
            self.quiet(run.store_rehearsed, self.api, self.runner, uploader, loginsso, sha, self.old, self.handed)
        self.assertEqual(self.records(), [])

    def test_a_drifted_production_schema_stops_before_the_approval_is_used(self):
        candidate = self.built(self.candidate())
        self.set_db(columns=COLUMNS + ["users.added_by_hand"])
        with self.assertRaisesRegex(RuntimeError, "host fetch failed"):
            self.approve(candidate)
        self.assertEqual((self.live(), self.db()["runs"], self.api.merged), (self.old, [], []))
        self.assertEqual(self.records(run.PRODUCTION_ENV), [])

    def test_the_schema_is_checked_again_before_anything_is_installed(self):
        sha = self.candidate()
        candidate = self.built(sha)
        self.quiet(self.production.fetch, sha, candidate["artifact_sha256"])
        self.set_db(applied=[FIRST, "2030_01_01_000000_run_by_hand"])
        done = self.host("install", sha, "a1", "allowed", *JUNE, AWARE)
        self.assertIn("differs from the snapshot", done.stderr)
        self.assertEqual((self.db()["runs"], self.live()), ([], self.old))

    def test_only_a_rehearsal_of_these_bytes_counts(self):
        sha = self.candidate()
        candidate = self.built(sha)
        approval = {"waive": ["staging"], "candidate_artifact_sha256": candidate["artifact_sha256"]}

        def facts():
            with mock.patch.object(self.production, "fetch"):
                return self.quiet(run.gather, self.api, self.runner, self.production, loginsso, sha, approval,
                                  {"GITHUB_REPOSITORY": REPOSITORY}, live_base=self.old, rehearsal=True)

        self.assertEqual([m["name"] for m in facts()["data"]["rehearsed"]], JUNE + [AWARE])
        self.records()[-1]["payload"]["rehearsal"]["artifact_sha256"] = "2" * 64  # a rehearsal of other bytes
        waived = facts()  # only an owner-signed waiver gets this far, and nothing counts as rehearsed
        self.assertEqual((waived["data"]["rehearsed"], waived["staging"]["healthy"]), ([], False))
        approval["waive"] = []
        with self.assertRaisesRegex(run.Refused, "no healthy staging deployment"):
            facts()

    def test_live_commit_other_than_the_disclosure_base_stops(self):
        candidate = self.built(self.candidate())
        with self.assertRaisesRegex(run.Refused, "were measured from"):
            self.approve(candidate, live_base="1" * 40)
        self.assertEqual((self.live(), self.api.merged, self.records(run.PRODUCTION_ENV)), (self.old, [], []))

    def test_production_must_run_the_commit_the_rehearsal_was_made_against(self):
        candidate = self.built(self.candidate())
        self.records()[-1]["payload"]["rehearsal"]["base"] = "1" * 40
        with self.assertRaisesRegex(run.Refused, "rehearsal was made against"):
            self.approve(candidate)
        self.assertEqual((self.live(), self.api.merged, self.records(run.PRODUCTION_ENV)), (self.old, [], []))

    def test_unhealthy_release_rolls_back_and_keeps_deactivated_accounts_out(self):
        sha = self.candidate()
        candidate = self.built(sha)
        (self.top / "state" / "broken").write_text(sha)
        self.assertEqual(self.approve(candidate), "rolled_back")
        self.assertEqual(self.live(), self.old)
        self.assertEqual(self.db()["converted"], 1)
        for _ in range(2):  # repeating the restore is harmless
            done = self.host("restore", self.old)
            self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual((self.live(), self.db()["converted"]), (self.old, 1))
        self.assertEqual(self.base(), self.old)


class HostScriptTests(LoginSsoCase):
    def setUp(self):
        super().setUp()
        self.sha = self.candidate()
        record = self.built(self.sha)
        self.quiet(self.production.fetch, self.sha, record["artifact_sha256"])
        self.pending = JUNE + [AWARE]

    def install(self, *migrations, attempt="a1", loss="allowed"):
        return self.host("install", self.sha, attempt, loss, *migrations)

    def accept_schema(self):
        '''Make the fetched release expect the database as it is now.'''
        (self.top / "release" / "releases" / self.sha / "schema-fingerprint").write_text(
            digest("\n".join(listing(self.db())) + "\n") + "\n")

    def test_sending_install_twice_changes_nothing_more(self):
        for _ in range(2):
            done = self.install(*self.pending)
            self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.db()["runs"], [AWARE])
        saved = self.top / "release" / "rollback" / self.old / "image-id"
        self.assertEqual(saved.read_text().strip(), "sha256:" + "0" * 64)

    def test_a_second_build_of_the_running_commit_is_refused(self):
        self.assertEqual(self.install(*self.pending).returncode, 0)
        image_id = self.top / "release" / "releases" / self.sha / "image-id"
        state = self.top / "state" / "docker.json"
        data = self.docker()
        data["images"]["sha256:" + "9" * 64] = data["images"][image_id.read_text().strip()]
        state.write_text(json.dumps(data))
        running = data["container"]["image"]
        image_id.write_text("sha256:" + "9" * 64 + "\n")
        for attempt in ("a2", "a1"):  # "Re-run jobs" sends the first attempt name again
            done = self.install(attempt=attempt)
            self.assertNotEqual(done.returncode, 0)
            self.assertIn("different build", done.stderr)
            self.assertEqual(self.docker()["container"]["image"], running)

    def test_a_partial_migration_is_never_run_again(self):
        (self.top / "state" / "fail-migration").write_text("")
        self.assertNotEqual(self.install(*self.pending).returncode, 0)
        done = self.install(*self.pending)
        self.assertIn("already ran partway", done.stderr)
        self.assertEqual(self.db()["runs"], [AWARE])
        self.assertEqual(self.host("restore", self.old).returncode, 0)
        self.assertEqual(self.live(), self.old)
        self.assertEqual(self.docker()["tags"]["loginsso-app:latest"], "sha256:" + "0" * 64)

    def test_an_undisclosed_pending_migration_stops_before_any_change(self):
        done = self.install(*JUNE)
        self.assertIn("not part of this release", done.stderr)
        self.assertEqual(self.db()["runs"], [])
        self.assertNotIn(JUNE[0], self.db()["applied"])

    def test_record_only_needs_the_existing_schema_and_the_reviewed_file(self):
        self.set_db(columns=[c for c in COLUMNS if c != "project_user.id"])
        self.accept_schema()
        self.assertIn("project_user does not exist", self.install(*self.pending).stderr)
        script = self.top / "tooling" / "adapters" / "loginsso.sh"
        script.write_text(script.read_text().replace(loginsso.RECORD_ONLY[JUNE[1]][1], "0" * 64))
        self.accept_schema()
        self.assertIn("differs from the reviewed file", self.install(*self.pending, attempt="a2").stderr)

    def test_an_unlabelled_image_counts_only_when_recorded(self):
        record = self.top / "release" / "unlabelled-image"
        good = record.read_text()
        for text in ("", good.replace("0" * 64, "1" * 64), f"{good.split()[0]} {self.old}\n"):
            record.write_text(text)
            self.assertNotEqual(self.host("live").returncode, 0)
        record.write_text(good)
        self.assertEqual(self.host("live").stdout.strip(), self.old)

    def test_preflight_requires_the_approved_configuration_and_never_prints_it(self):
        done = self.host("preflight")
        self.assertEqual(done.returncode, 0, done.stderr)
        for change in ({"APP_ENV": "local"}, {"APP_DEBUG": "true"}, {"APP_KEY": ""},
                       {"SSO_SUPER_ADMINS": "other@example.invalid"}, {"SSO_EMERGENCY_ADMINS": None},
                       {"SSO_INVITE_DOMAINS": "example.invalid"}, {"ADMIN_MFA_MODE": "reauth"}):
            with self.subTest(change):
                self.configure(**change)
                done = self.host("preflight")
                self.assertNotEqual(done.returncode, 0)
                self.assertIn(next(iter(change)), done.stderr)
                self.assertNotIn("example.invalid", done.stderr + done.stdout)
        self.configure()
        (Path(self.settings["APP_DIR"]) / ".env.production").chmod(0o664)
        self.assertIn("mode 600", self.host("preflight").stderr)
        self.configure()
        for extra, text in (({"ARCH": "aarch64"}, "x86_64"), ({"FREE_KB": "100"}, "disk"),
                            ({"DOCKER_FREE_KB": "100"}, "Docker data directory")):
            self.assertIn(text, self.host("preflight", **extra).stderr)

    def test_the_backup_keeps_four_byte_characters(self):
        copy = self.top / "backup.sql.gz"
        done = self.host("backup", copy.as_uri())
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("\U0001F600", gzip.decompress(copy.read_bytes()).decode("utf-8"))

    def test_health_fails_on_new_fatal_errors_only(self):
        log = self.top / "state" / "laravel.log"
        log.write_text("[2026-01-01 00:00:00] production.CRITICAL: before this release\n")
        self.assertEqual(self.install(*self.pending).returncode, 0)
        self.assertEqual(self.host("healthy").returncode, 0)
        with log.open("a") as out:
            out.write("[2026-12-12 00:00:00] production.CRITICAL: now\n")
        self.assertIn("new fatal errors", self.host("healthy").stderr)

    def test_the_document_offers_no_schema_reading_action(self):
        for action in ("listing", "fingerprint"):
            with self.assertRaisesRegex(RuntimeError, "parameter rejected"):
                self.production.aws.run({"Action": action})


def rows(*lines):
    return "".join("\t".join(line.split()) + "\n" for line in lines)


BEFORE = rows("T users BASE TABLE InnoDB c", "C users id 1 int NO ~ auto_increment ~",
              "C users email 2 varchar(9) NO ~ x c", "I users PRIMARY 1 id 0 ~ BTREE", "M first")


class CompatibilityTests(unittest.TestCase):
    def test_additions_that_old_code_can_ignore_are_compatible(self):
        after = BEFORE.replace("\temail\t2\t", "\temail\t3\t") + rows(
            "C users deactivated_at 2 timestamp YES ~ x ~", "C users version 4 int NO 1 x ~",
            "I users users_deactivated_at_index 1 deactivated_at 1 ~ BTREE",
            "F users invited_fk deactivated_at users id NO SET", "T audit BASE TABLE InnoDB c",
            "C audit code 1 int NO ~ x ~", "I audit code 1 code 0 ~ BTREE", "M second")
        self.assertEqual(rehearsals.incompatibilities(BEFORE, after), [])

    def test_anything_that_could_break_old_code_is_named(self):
        for after, text in ((BEFORE.replace("varchar(9)", "varchar(5)"), "column removed or changed: users.email"),
                            (BEFORE.replace(rows("C users email 2 varchar(9) NO ~ x c"), ""), "users.email"),
                            (BEFORE.replace(rows("T users BASE TABLE InnoDB c"), ""), "table removed or changed"),
                            (BEFORE.replace(rows("I users PRIMARY 1 id 0 ~ BTREE"), ""), "index removed"),
                            (BEFORE.replace(rows("M first"), ""), "recorded migration removed"),
                            (BEFORE + rows("C users needed 3 int NO ~ x ~"), "cannot fill: users.needed"),
                            (BEFORE + rows("I users u 1 email 0 ~ BTREE"), "unique index on existing columns: users.u"),
                            (BEFORE + rows("F users f email other id NO NO"), "constraint on an existing column"),
                            (BEFORE + rows("G users t BEFORE INSERT x"), "new trigger")):
            with self.subTest(text):
                self.assertIn(text, "; ".join(rehearsals.incompatibilities(BEFORE, after)))


    def test_unique_indexes_and_foreign_keys_the_previous_code_can_hit(self):
        new = lambda nullable, default, extra="": f"C\tusers\ttenant\t3\tint\t{nullable}\t{default}\t{extra}\t~\n"
        both = rows("I users u 1 email 0 ~ BTREE", "I users u 2 tenant 0 ~ BTREE")
        alone = rows("I users u 1 tenant 0 ~ BTREE")
        collide = "rows of the previous code can collide in: users.u"
        for added in (new("NO", "0") + both, new("YES", "0") + both, new("NO", "0") + alone,
                      new("YES", "x") + alone, new("YES", "~", "VIRTUAL GENERATED") + alone):
            with self.subTest(added=added):
                self.assertIn(collide, "; ".join(rehearsals.incompatibilities(BEFORE, BEFORE + added)))
        for added in (new("YES", "~") + both, new("YES", "~") + alone):
            with self.subTest(added=added):
                self.assertEqual(rehearsals.incompatibilities(BEFORE, BEFORE + added), [])
        child = "T\tnotes\tBASE TABLE\tInnoDB\tc\nF\tnotes\tfk\tuser_id\tusers\tid\tRESTRICT\t{}\n"
        for rule in ("RESTRICT", "NO ACTION"):
            self.assertIn("deleting from users: notes.user_id",
                          "; ".join(rehearsals.incompatibilities(BEFORE, BEFORE + child.format(rule))))
        for rule in ("CASCADE", "SET NULL"):
            self.assertEqual(rehearsals.incompatibilities(BEFORE, BEFORE + child.format(rule)), [])


class SnapshotTests(unittest.TestCase):
    def test_structure_and_migration_rows_only(self):
        good = snapshot_text([FIRST])
        self.assertEqual(loginsso.parse_snapshot(good)["server_version"], "5.7.42-log")
        for bad, text in ((good + "INSERT INTO `users` VALUES (1);\n", "data besides migration rows"),
                          (good + "  update users set id = 1;\n", "data besides migration rows"),
                          (good + "REPLACE INTO `migrations` VALUES (1);\n", "data besides"),
                          (good + "/*!50013 DEFINER=`a`@`b` */\n", "not sanitised"),
                          (good + "USE `login_sso`;\n", "not sanitised"),
                          (good.replace("5.7.42-log", "8.0.1"), "server_version"),
                          (good.replace("-- fingerprint: ", "-- finger: "), "fingerprint"),
                          (good.split("\n", 1)[1], "expected format"),
                          # data that does not start a line
                          (good + "SET @a=1; INSERT INTO `users` VALUES (1);\n", "data besides migration rows"),
                          (good + "CREATE TABLE `t` (`id` int); /*!40000 INSERT INTO `users` VALUES (1) */;\n",
                           "data besides"),
                          (good + "INSERT INTO `migrations` VALUES (1,'a',1); REPLACE INTO `users` VALUES (1);\n",
                           "data besides"),
                          (good + "INSERT INTO `migrations` VALUES (1,(SELECT `email` FROM `users`),1);\n",
                           "data besides"),
                          (good + "CREATE TABLE `copy` AS SELECT * FROM `users`;\n", "data besides"),
                          (good + "-- 1,person,secret\n", "data besides"),
                          (good + "/* 1,person,secret */\n", "data besides"),
                          (good + "SET @a='person at example';\n", "data besides"),
                          (good + "SELECT 'x';\n", "data besides"),
                          (good + "CREATE TABLE `t` (`a` varchar(9) DEFAULT 'open);\n", "unterminated")):
            with self.subTest(text):
                with self.assertRaisesRegex(RuntimeError, text):
                    loginsso.parse_snapshot(bad)

    def test_what_mysqldump_writes_is_accepted(self):
        dump = ("/*!40101 SET @OLD_CHARACTER_SET_CLIENT=@@CHARACTER_SET_CLIENT */;\n"
                "/*!40103 SET TIME_ZONE='+00:00' */;\n"
                "CREATE TABLE `t` (\n  `a` varchar(9) DEFAULT '; INSERT' COMMENT 'it''s -- text',\n"
                "  PRIMARY KEY (`a`)\n) ENGINE=InnoDB;\n"
                "/*!50001 DROP VIEW IF EXISTS `v`*/;\n"
                "/*!50001 CREATE ALGORITHM=UNDEFINED */\n/*!50013  SQL SECURITY DEFINER */\n"
                "/*!50001 VIEW `v` AS select `t`.`a` AS `a` from `t` */;\n"
                "DELIMITER ;;\n/*!50003 CREATE*/  /*!50003 TRIGGER `g` BEFORE INSERT ON `t` FOR EACH ROW\n"
                "BEGIN SET NEW.a = 'x'; END */;;\nDELIMITER ;\n"
                "/*!40000 ALTER TABLE `migrations` DISABLE KEYS */;\n"
                "INSERT INTO `migrations` VALUES (2,'b',1),(3,'c',2);\n")
        loginsso.parse_snapshot(snapshot_text([FIRST]) + dump)


class BuildAndChangeTests(LoginSsoCase):
    def build(self, sha):
        with tempfile.TemporaryDirectory() as temp:
            return self.quiet(loginsso.build_artifact, self.runner, sha, temp)[1]

    def test_build_refuses_what_must_not_ship(self):
        for files, text in (({".env.production": "APP_KEY=x\n"}, "tracks settings"),
                            ({"docker-compose.yml": COMPOSE + "    privileged: true\n"}, "central review"),
                            ({"Dockerfile": "FROM php:8.4-apache\n"}, "pinned by digest")):
            with self.subTest(text):
                sh(self.work, "reset", "-q", "--hard", self.old)
                sh(self.work, "push", "-q", "-f", "origin", "HEAD:staging")
                with self.assertRaisesRegex(RuntimeError, text):
                    self.build(self.candidate(files, promoted=False))
        sh(self.work, "reset", "-q", "--hard", self.old)
        sh(self.work, "push", "-q", "-f", "origin", "HEAD:staging")
        with self.assertRaisesRegex(RuntimeError, "snapshot is absent"):
            self.build(self.candidate(promoted=False, snapshot=False))
        sh(self.work, "reset", "-q", "--hard", self.old)
        sh(self.work, "push", "-q", "-f", "origin", "HEAD:staging")
        with mock.patch.dict(os.environ, {"BAKED": "/var/www/html/.env"}):
            with self.assertRaisesRegex(RuntimeError, "image contains settings"):
                self.build(self.candidate(promoted=False))

    def test_uncommitted_files_never_reach_the_image(self):
        sha = self.candidate()
        (self.runner / f"{M}2099_01_01_000000_stray.php").parent.mkdir(parents=True, exist_ok=True)
        (self.runner / f"{M}2099_01_01_000000_stray.php").write_text("<?php\n")
        self.build(sha)
        images = json.loads((self.ci / "docker.json").read_text())["images"]
        self.assertNotIn("2099_01_01_000000_stray.php", str(images))

    def test_only_the_reviewed_june_change_and_new_migrations_are_releasable(self):
        self.assertEqual(loginsso.data_changes(self.runner, self.old, self.old), ([], []))
        sha = self.candidate({f"{M}{JUNE[0]}.php": "<?php // tampered\n", f"{M}Bad-Name.php": "<?php\n"})
        added, edited = loginsso.data_changes(self.runner, self.old, sha)
        self.assertEqual(edited, [JUNE[0]])
        self.assertEqual({m["name"]: m["runnable"] for m in added},
                         {AWARE: True, JUNE[1]: True, JUNE[2]: True, "Bad-Name": False})
        # A June file added with other contents is neither recorded nor run.
        added, _ = loginsso.data_changes(self.runner, self.first_empty(), sha)
        self.assertEqual([m["runnable"] for m in added if m["name"] == JUNE[0]], [False])
        self.assertFalse(loginsso.dependencies_changed(self.runner, self.old, sha))

    def first_empty(self):
        return sh(self.runner, "hash-object", "-t", "tree", "/dev/null")


class RegistrationTests(unittest.TestCase):
    def test_only_loginsso_discloses_from_live(self):
        registry = json.loads(run.APPLICATIONS.read_text())
        flagged = [name for name, entry in registry.items()
                   for item in (entry if isinstance(entry, list) else [entry]) if "disclose_from_live" in item]
        self.assertEqual(flagged, [REPOSITORY, "Synergie-ITCI/myscholar"])
        entry = run.application(REPOSITORY, "loginsso")
        self.assertEqual((entry["adapter"], entry["target"]), ("loginsso", "ssm-host"))
        self.assertFalse(run.has_staging_server(entry))
        self.assertTrue(run.rehearses_database(entry))
        self.assertEqual(run.deployment_environments(entry),
                         (run.STAGING_ENV, run.PRODUCTION_ENV, run.OVERRIDE_ENV))
        self.assertRegex(entry["bootstrap_live_sha"], r"\A91ddb83[0-9a-f]{33}\Z")

    def test_only_loginsso_rehearses_and_only_without_a_staging_server(self):
        registry = json.loads(run.APPLICATIONS.read_text())
        opted = [name for name, entry in registry.items()
                 for item in (entry if isinstance(entry, list) else [entry]) if "database_rehearsal" in item]
        self.assertEqual(opted, [REPOSITORY, "Synergie-ITCI/myscholar"])
        for entry in ({}, {"database_rehearsal": "true"}, {"staging_server": False}):
            self.assertFalse(run.rehearses_database(entry))
        with self.assertRaisesRegex(run.Refused, "without a staging server"):
            run.rehearses_database({"database_rehearsal": True})
        for path in (ROOT / "examples").glob("synergie-release-*-caller.yml"):
            self.assertEqual("database_rehearsal" in path.read_text(), "loginsso" in path.name or "myscholar" in path.name, path.name)

    def test_the_rehearsal_job_has_no_cloud_access_and_gates_only_those_who_ask(self):
        workflow = (ROOT / ".github/workflows/synergie-release.yml").read_text()
        job = workflow.split("\n  rehearsal:\n", 1)[1].split("\n  staging:\n", 1)[0]
        for absent in ("id-token", "environment:", "aws", "secrets.", "role-to-assume"):
            self.assertNotIn(absent, job)
        self.assertIn("release_run.py rehearse", job)
        staging = workflow.split("\n  staging:\n", 1)[1].split("\n  production:\n", 1)[0]
        self.assertIn("needs: rehearsal", staging)
        self.assertIn("needs.rehearsal.result == 'skipped' && !inputs.database_rehearsal", staging)

    def test_other_applications_are_compared_with_main_and_read_no_records(self):
        api = SimpleNamespace()  # any call would fail
        for entry in ({}, {"disclose_from_live": "true"}, {"disclose_from_live": False}):
            self.assertIsNone(run.disclosure_base(api, entry, run.PRODUCTION_ENV))
        seen = []
        adapter = SimpleNamespace(data_changes=lambda repo, old, new: seen.append(old) or ([], []))
        with mock.patch.object(run, "git"):
            run.disclosed_changes(adapter, ".", "0" * 40)
        self.assertEqual(seen, ["origin/main"])

    def test_unreadable_live_record_fails_closed(self):
        entry = {"disclose_from_live": True}
        with mock.patch.object(run, "records", return_value=[]):
            with self.assertRaisesRegex(run.Refused, "not known"):
                run.disclosure_base(None, entry, run.PRODUCTION_ENV)
        found = [{"state": "failure", "payload": {"candidate": {"sha": "2" * 40}}},
                 {"state": "success", "payload": {"candidate": {"sha": "3" * 40}}}]
        with mock.patch.object(run, "records", return_value=found):
            self.assertEqual(run.disclosure_base(None, entry, run.PRODUCTION_ENV), "3" * 40)

    def test_script_and_adapter_pin_the_same_record_only_files(self):
        script = SCRIPT.read_text()
        for name, (_, after) in loginsso.RECORD_ONLY.items():
            self.assertIn(f"{name} {after} ", script)
        self.assertEqual(len(re.findall(r"^(?:RECORD_ONLY=\")?2026_06_\S+ [0-9a-f]{64} \S+", script, re.M)), 3)

    def test_the_fixed_document_builds_for_production(self):
        built = release_aws.document("loginsso", "production", "ubuntu", "/home/ubuntu/LoginSSO",
                                     "/home/ubuntu/LoginSSO/storage/logs", "http://127.0.0.1:8001/login",
                                     "/var/lib/synergie-release/loginsso")
        self.assertEqual(sorted(built["parameters"]), sorted(release_aws.PARAMETERS))
        self.assertLess(len(json.dumps(built)), 64000)

    def test_caller_is_accepted_only_byte_for_byte(self):
        commit = pr_qa.run_git(ROOT, ["rev-parse", "HEAD"]).strip()
        text = (ROOT / "examples/synergie-release-loginsso-caller.yml").read_text()
        self.assertIn("application: loginsso", text)
        self.assertIn("branches: [staging]", text)
        ctx = SimpleNamespace(repo=ROOT, config={}, policy={}, event={"repository": {"full_name": REPOSITORY}})
        path = ".github/workflows/deploy.yml"
        self.assertTrue(pr_qa.synergie_release_caller_details(ctx, path, text.replace("<commit>", commit)))
        self.assertFalse(pr_qa.synergie_release_caller_details(ctx, path, text.replace("<commit>", "0" * 40)))

    def test_roles_name_only_this_application(self):
        texts = {}
        for environment, branch in (("staging", "staging"), ("production", "main")):
            trust_text, policy_text = (
                (ROOT / f"iam/synergie-release-loginsso-{environment}-{kind}.template.json").read_text()
                for kind in ("trust", "policy"))
            condition = json.loads(trust_text)["Statement"][0]["Condition"]["StringEquals"]
            prefix = "token.actions.githubusercontent.com:"
            self.assertEqual(condition[prefix + "sub"], f"repo:{REPOSITORY}:environment:loginsso-{environment}")
            self.assertEqual(condition[prefix + "ref"], f"refs/heads/{branch}")
            self.assertEqual(condition[prefix + "repository_id"], "1260072541")
            self.assertNotRegex(policy_text, "(?i)saksham")
            texts[environment] = json.loads(policy_text)["Statement"]
        # The role a push to staging assumes can store a release and nothing else.
        self.assertEqual(texts["staging"], [{
            "Sid": "StoreTheBuiltReleaseOnly", "Effect": "Allow", "Action": "s3:PutObject",
            "Resource": "arn:aws:s3:::<BUCKET>/<PREFIX>/releases/*"}])
        statements = {s["Sid"]: s for s in texts["production"]}
        self.assertEqual(statements["Artifacts"]["Action"], ["s3:GetObject"])
        actions = {action for s in statements.values() if s["Effect"] == "Allow"
                   for action in ([s["Action"]] if isinstance(s["Action"], str) else s["Action"])}
        self.assertEqual(actions, {"ssm:SendCommand", "ssm:GetCommandInvocation", "s3:GetObject", "s3:PutObject"})
        self.assertEqual(statements["RunOnlyThisDocumentOnThisHost"]["Resource"], [
            "arn:aws:ssm:ap-south-1:<ACCOUNT>:document/Synergie-Release-Loginsso-Production",
            "arn:aws:ssm:ap-south-1:<ACCOUNT>:managed-instance/<MANAGED_NODE>"])


if __name__ == "__main__":
    unittest.main()
