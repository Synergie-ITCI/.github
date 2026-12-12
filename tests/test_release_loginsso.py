"""The LoginSSO adapter, its disclosure base, caller and roles.

End to end: real runner, real SSM document and host script, throwaway
repositories. Docker, MySQL and the health page are stand-ins with state.
"""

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

sys.path.insert(0, str(ROOT / "pr-qa"))
import pr_qa  # noqa: E402

REPOSITORY = "Synergie-ITCI/LoginSSO"
SCRIPT = ROOT / "tools" / "adapters" / "loginsso.sh"
M = "database/migrations/"
JUNE = sorted(loginsso.RECORD_ONLY)
AWARE = "2026_12_11_000001_add_admin_centre_fields_to_users_table"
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
    print(os.environ.get("ARCH", "x86_64")); done()
if args[:2] == ["compose", "version"]: done()
if args[0] == "build":
    label = args[args.index("--label") + 1].split("=")[1]
    context = Path(args[-1])
    files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in context.glob("database/migrations/*.php")}
    key = "sha256:" + hashlib.sha256(json.dumps([label, files]).encode()).hexdigest()
    data["images"][key] = {"commit": label, "files": files}
    data["tags"][args[args.index("-t") + 1]] = key
    done()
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
if args[0] == "exec":
    path = state / "laravel.log"; text = path.read_text() if path.exists() else ""
    if "wc -c" in args[-1]: print(len(text))
    else: sys.stdout.write(text[int(args[-1].split()[2].lstrip("+")) - 1:])
    done()
if args[0] == "compose":
    file = args[args.index("-f") + 1]
    if not Path(file).is_file(): done(1)
    if "run" in args:
        name = args[-1].split("/")[-1][:-4]
        path, db = database()
        db["runs"].append(name)
        if (state / "fail-migration").exists():
            path.write_text(json.dumps(db)); done(1)
        db["applied"].append(name)
        if name.startswith("2026_12_11_000001"): db["columns"].append("users.deactivated_at")
        path.write_text(json.dumps(db)); done()
    if "up" in args:
        data["container"] = {"image": image("loginsso-app:latest"), "compose": file, "running": True}; done()
done(64)
'''

STUB_MYSQL = r'''
import json, os, re, stat, sys
from pathlib import Path
path = Path(os.environ["DOCKER_STATE"]) / "db.json"
db = json.loads(path.read_text())
options = Path(sys.argv[1].split("=", 1)[1])
assert stat.S_IMODE(options.stat().st_mode) == 0o600 and r'password="p\"w\\d"' in options.read_text()
assert not any("p\"w" in a for a in sys.argv)
query = sys.argv[-1]
if query.startswith("SELECT migration"): print("\n".join(db["applied"]))
elif query.startswith("SELECT COUNT(*)"):
    table = re.search(r"table_name = '(\w+)'", query).group(1)
    column = re.search(r"column_name = '(\w+)'", query)
    wanted = f"{table}.{column.group(1)}" if column else f"{table}."
    print(sum(c == wanted if column else c.startswith(wanted) for c in db["columns"]))
elif query.startswith("SELECT CONCAT"): print("\n".join(db["columns"]))
elif query.startswith("SELECT COALESCE(SUM"): print(1000)
elif query.startswith("SELECT table_name"): print("users")
elif query.startswith("INSERT INTO migrations"): db["applied"].append(re.search(r"SELECT '(\w+)'", query).group(1))
elif query.startswith("UPDATE users SET blocked_at"): db["converted"] += 1
elif query != "SELECT 1": sys.exit(1)
path.write_text(json.dumps(db))
'''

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
    "mysqldump": "echo 'CREATE TABLE `users` ('; echo '-- Dump completed'",
    "df": "echo header; echo \"disk 1 1 ${FREE_KB:-99999999} 1% /\"",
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


class FakeAws(base.FakeAws):
    """S3 as a directory; SSM by executing the real LoginSSO document."""

    def __init__(self, store, env, environment, settings):
        self.store, self.env, self.sent = store, env, []
        self.document = release_aws.document(
            "loginsso", environment, "ubuntu", settings["APP_DIR"], settings["LOG_DIR"],
            settings["HEALTH_URL"], settings["WORK_DIR"])


class LoginSsoCase(unittest.TestCase):
    """A production and a staging host that run the image built before this pipeline."""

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
        (self.top / "tooling" / "adapters").mkdir(parents=True)
        (self.top / "tooling" / "adapters" / "loginsso.sh").write_text(script)
        stubs(self.top / "bin")

        path = f"{self.top / 'bin'}:{os.environ['PATH']}"
        for patcher in (mock.patch.object(release_aws, "HERE", self.top / "tooling"),
                        mock.patch.object(loginsso, "RECORD_ONLY", pins),
                        mock.patch.object(loginsso, "COMPOSE_SHA256", digest(COMPOSE)),
                        mock.patch.object(run, "RETRY_SECONDS", 0), mock.patch.object(release_aws, "RETRY_SECONDS", 0),
                        mock.patch.dict(os.environ, {"PATH": path, "DOCKER_STATE": str(self.top / "runner-docker"),
                                                     "GITHUB_REPOSITORY": REPOSITORY,
                                                     "GITHUB_STEP_SUMMARY": str(self.top / "summary")})):
            patcher.start()
            self.addCleanup(patcher.stop)

        self.store, self.hosts, self.env, self.settings = self.top / "s3", {}, {}, {}
        for environment in ("staging", "production"):
            app, work, state = (self.top / f"{kind}-{environment}" for kind in ("app", "release", "state"))
            for folder in (app, work, state):
                folder.mkdir()
            (app / "docker-compose.yml").write_text(COMPOSE)
            self.settings[environment] = {"APP_DIR": str(app), "WORK_DIR": str(work), "LOG_DIR": str(self.top / "logs"),
                                          "HEALTH_URL": "http://127.0.0.1:8001/login"}
            old_image = "sha256:" + "0" * 64
            (state / "docker.json").write_text(json.dumps({
                "images": {old_image: {"commit": None, "files": {f"{n}.php": pins[n][0] for n in JUNE}}},
                "tags": {"loginsso-app:latest": old_image}, "log": [],
                "container": {"image": old_image, "compose": str(app / "docker-compose.yml"), "running": True}}))
            (state / "db.json").write_text(json.dumps({
                "applied": ["2014_10_12_000000_create_users_table"], "runs": [], "converted": 0,
                "columns": ["users.id", "users.blocked_at", "project_user.id", "project_assignment_audits.id"]}))
            (work / "unlabelled-image").write_text(f"{old_image} {self.old} {'d' * 64}\n")
            self.env[environment] = dict(os.environ, DOCKER_STATE=str(state))
            self.configure(environment)
            aws = FakeAws(self.store, self.env[environment], environment, self.settings[environment])
            self.hosts[environment] = release_aws.Host(aws, environment)

        self.runner = self.top / "runner"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.runner)], check=True)
        self.api = base.Api(self.work, self.origin)
        trust(self)
        self.entry = dict(run.application(REPOSITORY, "loginsso"), bootstrap_live_sha=self.old)

    def configure(self, environment, **changes):
        values = dict(SETTINGS)
        if environment == "staging":
            values["MICROSOFT_REDIRECT_URI"] = "http://localhost:8001/auth/microsoft/callback"
        values.update(changes)
        path = Path(self.settings[environment]["APP_DIR"]) / ".env.production"
        path.write_text("".join(f"{k}={v}\n" for k, v in values.items() if v is not None))
        path.chmod(0o600)

    def db(self, environment="production"):
        return json.loads((self.top / f"state-{environment}" / "db.json").read_text())

    def docker(self, environment="production"):
        return json.loads((self.top / f"state-{environment}" / "docker.json").read_text())

    def candidate(self, extra=None, promoted=True):
        files = {f"{M}{name}.php": f"<?php // {name} v2\n" for name in JUNE}
        files[f"{M}{AWARE}.php"] = "<?php // admin fields\n"
        files.update(extra or {})
        sha = self.commit(files, "staging")
        if promoted:  # main already contains the candidate, as it does for the first release
            sh(self.work, "push", "-q", "origin", "HEAD:main")
        sh(self.runner, "fetch", "-q", "origin")
        return sha

    def base(self):
        return run.disclosure_base(self.api, self.entry, run.PRODUCTION_ENV)

    def stage(self, sha, **kwargs):
        kwargs.setdefault("live_base", self.base())
        self.quiet(run.stage, self.api, self.runner, self.hosts["staging"], loginsso, sha, **kwargs)
        return [d for d in self.api.deployments if d["sha"] == sha][-1]["payload"]["candidate"]

    def approve(self, candidate, **kwargs):
        self.api.tick()
        document = authority.approval_document(
            REPOSITORY, candidate["sha"], candidate["artifact_sha256"],
            any(m["risk"] for m in candidate["migrations"]), self.api.clock)
        self.api.run_id += 1
        env = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_RUN_ID": str(self.api.run_id),
               "AUTHORIZATION_INPUT": signed(self.owner, document), "GITHUB_REPOSITORY": REPOSITORY}
        kwargs.setdefault("live_base", self.base())
        return self.quiet(run.produce, self.api, self.runner, self.hosts["production"], loginsso, env,
                          now=self.api.clock + timedelta(minutes=1), **kwargs)

    def live(self, environment="production"):
        return self.quiet(self.hosts[environment].live)

    def host(self, environment, *args, **extra):
        settings = self.settings[environment]
        return subprocess.run(["bash", str(self.top / "tooling" / "adapters" / "loginsso.sh"), *args],
                              env=dict(self.env[environment], DEPLOY_ENV=environment, **settings, **extra),
                              capture_output=True, text=True)


class ReleaseFlowTests(LoginSsoCase):
    def test_first_release_discloses_from_production_records_june_and_runs_the_rest(self):
        sha = self.candidate()
        self.assertEqual(self.base(), self.old)
        candidate = self.stage(sha)
        self.assertEqual([m["name"] for m in candidate["migrations"]], JUNE + [AWARE])
        self.assertEqual([bool(m["risk"]) for m in candidate["migrations"]], [False, False, False, True])
        self.assertEqual(self.db("staging")["runs"], [AWARE])
        self.assertTrue(set(JUNE) <= set(self.db("staging")["applied"]))

        self.assertEqual(self.approve(candidate), "deployed")
        self.assertEqual(self.live(), sha)
        self.assertEqual(self.db()["runs"], [AWARE])
        self.assertTrue(set(JUNE + [AWARE]) <= set(self.db()["applied"]))
        self.assertIn("recorded without running", (self.top / "summary").read_text())
        # Staging and production loaded the same bytes; neither host built.
        for environment in ("staging", "production"):
            self.assertEqual([c for c in self.docker(environment)["log"] if c[0] == "build"], [])
        self.assertEqual(self.docker("staging")["container"]["image"], self.docker()["container"]["image"])
        # What was running can be found again by its commit.
        saved = self.top / "release-production" / "rollback" / self.old
        self.assertEqual(sorted(p.name for p in saved.iterdir()), ["compose.yml", "env.production", "image-id"])
        self.assertIn(f"loginsso-app:rollback-{self.old[:12]}", self.docker()["tags"])
        self.assertEqual(len(list((self.store / "db" / "production").glob("*.backup.gz"))), 1)
        self.assertEqual(list((self.top / "release-production").glob("client.*")), [])
        self.assertEqual(self.base(), sha)  # the next release is measured from this record

    def test_the_entry_point_measures_from_production(self):
        sha = self.candidate()
        env = {"GITHUB_TOKEN": "x", "GITHUB_SHA": sha, "APPLICATION": "loginsso", "TARGET_SETTINGS": "{}",
               "APP_CHECKOUT": str(self.runner)}
        with mock.patch.dict(os.environ, env), mock.patch.object(sys, "argv", ["release_run", "staging"]), \
                mock.patch.object(run, "GitHub", return_value=self.api), \
                mock.patch.object(run, "application", return_value=self.entry), \
                mock.patch.object(release_aws, "from_settings", return_value=self.hosts["staging"]):
            self.assertEqual(self.quiet(run.main), 0)
        candidate = self.api.deployments[-1]["payload"]["candidate"]
        self.assertEqual([m["name"] for m in candidate["migrations"]], JUNE + [AWARE])

    def test_comparing_with_main_would_disclose_nothing_and_be_refused(self):
        candidate = self.stage(self.candidate(), live_base=None)
        self.assertEqual(candidate["migrations"], [])

    def test_second_release_is_measured_from_the_first(self):
        self.assertEqual(self.approve(self.stage(self.candidate())), "deployed")
        first = self.live()
        sha = self.candidate({f"{M}2027_01_01_000000_add_note.php": "<?php // note\n"})
        self.assertEqual(self.base(), first)
        candidate = self.stage(sha)
        self.assertEqual([m["name"] for m in candidate["migrations"]], ["2027_01_01_000000_add_note"])
        self.assertEqual(self.approve(candidate), "deployed")
        self.assertEqual(self.live(), sha)

    def test_live_commit_other_than_the_disclosure_base_stops(self):
        candidate = self.stage(self.candidate())
        with self.assertRaisesRegex(run.Refused, "were measured from"):
            self.approve(candidate, live_base="1" * 40)
        self.assertEqual(self.live(), self.old)
        self.assertEqual(self.api.merged, [])
        self.assertEqual([d for d in self.api.deployments if d["environment"] == run.PRODUCTION_ENV], [])

    def test_waived_staging_uses_the_same_base(self):
        sha = self.candidate()
        candidate = self.stage(sha)
        self.api.deployments.clear()
        approval = {"waive": ["staging"], "candidate_artifact_sha256": candidate["artifact_sha256"]}
        facts = self.quiet(run.gather, self.api, self.runner, self.hosts["production"], loginsso, sha, approval,
                           {"GITHUB_REPOSITORY": REPOSITORY}, live_base=self.old)
        self.assertEqual(facts["candidate"]["migrations"], candidate["migrations"])

    def test_unhealthy_release_rolls_back_and_keeps_deactivated_accounts_out(self):
        sha = self.candidate()
        candidate = self.stage(sha)
        (self.top / "state-production" / "broken").write_text(sha)
        self.assertEqual(self.approve(candidate), "rolled_back")
        self.assertEqual(self.live(), self.old)
        self.assertEqual(self.db()["converted"], 1)
        for _ in range(2):  # repeating the restore is harmless
            done = self.host("production", "restore", self.old)
            self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual((self.live(), self.db()["converted"]), (self.old, 1))
        self.assertEqual(self.base(), self.old)


class HostScriptTests(LoginSsoCase):
    def setUp(self):
        super().setUp()
        self.sha = self.candidate()
        self.candidate_record = self.stage(self.sha)
        self.hosts["production"].fetch(self.sha, self.candidate_record["artifact_sha256"])
        self.pending = JUNE + [AWARE]

    def install(self, *migrations, attempt="a1", loss="allowed"):
        return self.host("production", "install", self.sha, attempt, loss, *migrations)

    def test_sending_install_twice_changes_nothing_more(self):
        for _ in range(2):
            done = self.install(*self.pending)
            self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.db()["runs"], [AWARE])
        saved = self.top / "release-production" / "rollback" / self.old / "image-id"
        self.assertEqual(saved.read_text().strip(), "sha256:" + "0" * 64)

    def test_a_second_build_of_the_running_commit_is_refused(self):
        self.assertEqual(self.install(*self.pending).returncode, 0)
        image_id = self.top / "release-production" / "releases" / self.sha / "image-id"
        state = self.top / "state-production" / "docker.json"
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
        (self.top / "state-production" / "fail-migration").write_text("")
        self.assertNotEqual(self.install(*self.pending).returncode, 0)
        done = self.install(*self.pending)
        self.assertIn("already ran partway", done.stderr)
        self.assertEqual(self.db()["runs"], [AWARE])
        self.assertEqual(self.host("production", "restore", self.old).returncode, 0)
        self.assertEqual(self.live(), self.old)
        self.assertEqual(self.docker()["tags"]["loginsso-app:latest"], "sha256:" + "0" * 64)

    def test_an_undisclosed_pending_migration_stops_before_any_change(self):
        done = self.install(*JUNE)
        self.assertIn("not part of this release", done.stderr)
        self.assertEqual(self.db()["runs"], [])
        self.assertNotIn(JUNE[0], self.db()["applied"])

    def test_record_only_needs_the_existing_schema_and_the_reviewed_file(self):
        path = self.top / "state-production" / "db.json"
        data = self.db()
        data["columns"].remove("project_user.id")
        path.write_text(json.dumps(data))
        self.assertIn("project_user does not exist", self.install(*self.pending).stderr)
        script = self.top / "tooling" / "adapters" / "loginsso.sh"
        script.write_text(script.read_text().replace(loginsso.RECORD_ONLY[JUNE[1]][1], "0" * 64))
        self.assertIn("differs from the reviewed file", self.install(*self.pending, attempt="a2").stderr)

    def test_an_unlabelled_image_counts_only_when_recorded(self):
        record = self.top / "release-production" / "unlabelled-image"
        good = record.read_text()
        for text in ("", good.replace("0" * 64, "1" * 64), f"{good.split()[0]} {self.old}\n"):
            record.write_text(text)
            self.assertNotEqual(self.host("production", "live").returncode, 0)
        record.write_text(good)
        self.assertEqual(self.host("production", "live").stdout.strip(), self.old)

    def test_preflight_requires_the_approved_configuration_and_never_prints_it(self):
        done = self.host("production", "preflight")
        self.assertEqual(done.returncode, 0, done.stderr)
        for change in ({"APP_ENV": "local"}, {"APP_DEBUG": "true"}, {"APP_KEY": ""},
                       {"SSO_SUPER_ADMINS": "other@example.invalid"}, {"SSO_EMERGENCY_ADMINS": None},
                       {"SSO_INVITE_DOMAINS": "example.invalid"}, {"ADMIN_MFA_MODE": "reauth"}):
            with self.subTest(change):
                self.configure("production", **change)
                done = self.host("production", "preflight")
                self.assertNotEqual(done.returncode, 0)
                self.assertIn(next(iter(change)), done.stderr)
                self.assertNotIn("example.invalid", done.stderr + done.stdout)
        self.configure("production")
        (Path(self.settings["production"]["APP_DIR"]) / ".env.production").chmod(0o664)
        self.assertIn("mode 600", self.host("production", "preflight").stderr)
        self.configure("production")
        for extra, text in (({"ARCH": "aarch64"}, "x86_64"), ({"FREE_KB": "100"}, "disk")):
            self.assertIn(text, self.host("production", "preflight", **extra).stderr)

    def test_staging_refuses_a_public_redirect_and_uses_its_own_compose_file(self):
        self.configure("staging", MICROSOFT_REDIRECT_URI=SETTINGS["MICROSOFT_REDIRECT_URI"])
        self.assertIn("localhost", self.host("staging", "preflight").stderr)
        for environment in ("staging", "production"):
            (Path(self.settings[environment]["APP_DIR"]) / "docker-compose.host.yml").write_text(COMPOSE)
        self.configure("staging")
        sha = self.candidate({"index.php": "next"})
        self.stage(sha)
        self.assertTrue(self.docker("staging")["container"]["compose"].endswith("docker-compose.host.yml"))
        self.assertEqual(self.install(*self.pending).returncode, 0)
        self.assertTrue(self.docker()["container"]["compose"].endswith(f"releases/{self.sha}/docker-compose.yml"))

    def test_health_fails_on_new_fatal_errors_only(self):
        log = self.top / "state-production" / "laravel.log"
        log.write_text("[2026-01-01 00:00:00] production.CRITICAL: before this release\n")
        self.assertEqual(self.install(*self.pending).returncode, 0)
        self.assertEqual(self.host("production", "healthy").returncode, 0)
        with log.open("a") as out:
            out.write("[2026-12-12 00:00:00] production.CRITICAL: now\n")
        self.assertIn("new fatal errors", self.host("production", "healthy").stderr)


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
        with mock.patch.dict(os.environ, {"BAKED": "/var/www/html/.env"}):
            with self.assertRaisesRegex(RuntimeError, "image contains settings"):
                self.build(self.candidate(promoted=False))

    def test_uncommitted_files_never_reach_the_image(self):
        sha = self.candidate()
        (self.runner / f"{M}2099_01_01_000000_stray.php").parent.mkdir(parents=True, exist_ok=True)
        (self.runner / f"{M}2099_01_01_000000_stray.php").write_text("<?php\n")
        self.build(sha)
        images = json.loads((self.top / "runner-docker" / "docker.json").read_text())["images"]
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
        self.assertEqual(flagged, [REPOSITORY])
        entry = run.application(REPOSITORY, "loginsso")
        self.assertEqual((entry["adapter"], entry["target"]), ("loginsso", "ssm-host"))
        self.assertTrue(run.has_staging_server(entry))
        self.assertEqual(run.deployment_environments(entry),
                         (run.STAGING_ENV, run.PRODUCTION_ENV, run.OVERRIDE_ENV))
        self.assertRegex(entry["bootstrap_live_sha"], r"\A91ddb83[0-9a-f]{33}\Z")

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

    def test_the_fixed_document_builds_for_both_environments(self):
        for environment in ("staging", "production"):
            built = release_aws.document("loginsso", environment, "ubuntu", "/home/ubuntu/LoginSSO",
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
        for environment, branch in (("staging", "staging"), ("production", "main")):
            trust_text, policy_text = (
                (ROOT / f"iam/synergie-release-loginsso-{environment}-{kind}.template.json").read_text()
                for kind in ("trust", "policy"))
            condition = json.loads(trust_text)["Statement"][0]["Condition"]["StringEquals"]
            prefix = "token.actions.githubusercontent.com:"
            self.assertEqual(condition[prefix + "sub"], f"repo:{REPOSITORY}:environment:loginsso-{environment}")
            self.assertEqual(condition[prefix + "ref"], f"refs/heads/{branch}")
            self.assertEqual(condition[prefix + "repository_id"], "1260072541")
            statements = {s["Sid"]: s for s in json.loads(policy_text)["Statement"]}
            self.assertEqual("s3:PutObject" in statements["Artifacts"]["Action"], environment == "staging")
            self.assertNotRegex(policy_text, "(?i)saksham")
            actions = {action for s in statements.values() if s["Effect"] == "Allow"
                       for action in ([s["Action"]] if isinstance(s["Action"], str) else s["Action"])}
            self.assertEqual(actions, {"ssm:SendCommand", "ssm:GetCommandInvocation", "s3:GetObject", "s3:PutObject"})
            # Production is a managed (hybrid) node; staging is an EC2 instance, with its own ARN service.
            host = ("arn:aws:ssm:ap-south-1:<ACCOUNT>:managed-instance/<MANAGED_NODE>" if environment == "production"
                    else "arn:aws:ec2:ap-south-1:<ACCOUNT>:instance/<LOGINSSO_STAGING_INSTANCE_ID_NOT_YET_CREATED>")
            self.assertEqual(statements["RunOnlyThisDocumentOnThisHost"]["Resource"], [
                f"arn:aws:ssm:ap-south-1:<ACCOUNT>:document/Synergie-Release-Loginsso-{environment.title()}", host])


if __name__ == "__main__":
    unittest.main()
