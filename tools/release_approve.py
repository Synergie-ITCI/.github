"""One-action "Approve for Production" and Executive Override on the owner's Mac.

Open the app, read what will be released, press the button, touch the sensor.
The signing key is created once inside the Mac's Secure Enclave: it cannot be
copied, and every signature needs the owner's fingerprint. The signed value is
submitted with the owner's existing GitHub sign-in; the pipeline does the rest.
Anyone, including any agent, may open this app. Only a fingerprint approves.
"""

import getpass
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import release_override as authority  # noqa: E402
import release_run as run  # noqa: E402

TITLE = "Synergie Production Approval"
APPROVE, EXCEPTION, CANCEL = "Approve for Production", "Exception…", "Cancel"
KEY = Path.home() / ".ssh" / "synergie_executive"
PROVIDER = "/usr/lib/ssh-keychain.dylib"
LABEL = "synergie-executive"
INSTALLED = Path("/Library/Synergie/Approval")  # administrator-owned: agents cannot edit it
APP = "/Applications/Approve for Production.app"
FILES = ["tools/release_approve.py", "tools/release_override.py", "tools/release_run.py",
         "tools/release_gate.py", "policy/release-applications.json",
         "policy/executive-override-signers"]


# ---------- native dialogs; text is passed as data, never as script ----------

def osascript(script, *values):
    done = subprocess.run(["osascript", "-e", f"on run argv\n{script}\nend run", *values],
                          capture_output=True, text=True)
    return done.stdout.rstrip("\n") if done.returncode == 0 else None


class Dialogs:
    def ask(self, text, buttons, default=None):
        """The pressed button, or None if closed or cancelled."""
        names = ", ".join(f"item {i + 3} of argv" for i in range(len(buttons)))
        default_button = f" default button (item {len(buttons) + 3} of argv)" if default else ""
        return osascript(
            f"return button returned of (display dialog (item 1 of argv) with title (item 2 of argv) "
            f"buttons {{{names}}}{default_button})",
            text, TITLE, *buttons, *([default] if default else []))

    def tell(self, text):
        self.ask(text, ["OK"], "OK")

    def choose(self, prompt, options, many=False):
        multiple = " with multiple selections allowed" if many else ""
        out = osascript(
            "set picked to choose from list (items 3 thru -1 of argv) with title (item 2 of argv) "
            f"with prompt (item 1 of argv){multiple}\n"
            "if picked is false then error number -128\n"
            "set AppleScript's text item delimiters to linefeed\nreturn picked as text",
            prompt, TITLE, *options)
        return out.split("\n") if out else None

    def text(self, prompt):
        return osascript(
            "return text returned of (display dialog (item 1 of argv) with title (item 2 of argv) "
            "default answer \"\")", prompt, TITLE)

    def notify(self, text):
        osascript("display notification (item 1 of argv) with title (item 2 of argv)", text, TITLE)


# ---------- the key: created once, kept by the Secure Enclave ----------

def provider_environment():
    """ssh-keygen settings for the Mac's built-in Secure Enclave provider."""
    helper = Path(tempfile.mkdtemp()) / "no-pin.sh"  # the enclave has no PIN; Touch ID is the check
    helper.write_text("#!/bin/sh\necho\n")
    helper.chmod(0o700)
    return {"SSH_SK_PROVIDER": PROVIDER, "SSH_ASKPASS": str(helper), "SSH_ASKPASS_REQUIRE": "force"}


def identities(label):
    """Hashes of enclave identities carrying exactly this label."""
    out = subprocess.run(["sc_auth", "list-ctk-identities"], capture_output=True, text=True, check=True).stdout
    return [line.split()[1] for line in out.splitlines()[1:] if label in line.split()]


def create_key(path, label):
    """A new non-exportable key that needs Touch ID for each use."""
    listed = subprocess.run(["sc_auth", "list-ctk-identities"], capture_output=True, text=True, check=True)
    if len(listed.stdout.strip().splitlines()) > 1:
        raise authority.Invalid("this Mac already has a Secure Enclave identity; remove or reuse it first")
    subprocess.run(["sc_auth", "create-ctk-identity", "-l", label, "-k", "p-256-ne", "-t", "bio"], check=True,
                   capture_output=True)
    with tempfile.TemporaryDirectory() as temp:
        done = subprocess.run(["ssh-keygen", "-w", PROVIDER, "-K", "-N", ""], cwd=temp, capture_output=True,
                              text=True, env=dict(os.environ, **provider_environment()), timeout=180)
        handle = Path(temp) / "id_ecdsa_sk_rk"
        if done.returncode or not handle.is_file():
            raise authority.Invalid(f"the key could not be prepared: {done.stderr.strip()[-200:]}")
        path.parent.mkdir(mode=0o700, exist_ok=True)
        shutil.move(str(handle), str(path))
        shutil.move(f"{handle}.pub", f"{path}.pub")
        path.chmod(0o600)


def fingerprint(path):
    done = subprocess.run(["ssh-keygen", "-lf", f"{path}.pub"], capture_output=True, text=True, check=True)
    return done.stdout.split()[1]


def sign_with(key):
    def sign(document):
        os.environ.update(provider_environment())
        return authority.sign_document(document, key)
    return sign


# ---------- what is waiting ----------

class GitHub(run.GitHub):
    """The release records, read with the owner's existing gh sign-in."""

    def __init__(self, repository):
        self.repository = repository

    def call(self, path, body=None, method=None):
        command = ["gh", "api", f"repos/{self.repository}/{path}", "-X", method or ("POST" if body else "GET")]
        if body is not None:
            command += ["--input", "-"]
        done = subprocess.run(command, input=json.dumps(body) if body is not None else None,
                              capture_output=True, text=True)
        if done.returncode:
            raise run.Refused(f"GitHub could not be read: {done.stderr.strip()[:200]}")
        return json.loads(done.stdout or "null")


def waiting(api, repository, name):
    """The release at the head of staging that is not yet in production, or None."""
    entry = run.application(repository, name)
    staging_environment, production_environment, _ = run.deployment_environments(entry)
    component = entry["target"] == "ecs"
    current = api.call("branches/main" if component else "branches/staging")["commit"]["sha"]
    staged = run.records(api, staging_environment)
    if component:
        tree = component_tree_api(api, current, entry["adapter"].removeprefix("fieldzilla_"))
        staged = [r for r in staged if r["state"] == "success"
                  and r["payload"].get("candidate", {}).get("tree") == tree
                  and api.call(f"compare/{r['sha']}...{current}").get("status") in ("ahead", "identical")]
        head = staged[0]["sha"] if staged else current
    else:
        head = current
        staged = [r for r in staged if r["sha"] == head]
        # A later unfinished record must not hide a release that was built and rehearsed.
        staged = [r for r in staged if r["state"] == "success" and run.rehearsal_of(r)] or staged
    if not staged or any(r["sha"] == head and r["state"] == "success"
                         for r in run.records(api, production_environment)):
        return None
    candidate = staged[0]["payload"]["candidate"]
    compare = None if component else api.call(f"compare/main...{head}")
    changes = ([f"Reviewed {name} component at merged main {head[:12]}"] if component else
               [c["commit"]["message"].split("\n")[0] for c in compare["commits"]
                if len(c.get("parents", [])) < 2])
    release = {"application": name, "repository": repository, "sha": head,
               "artifact": candidate["artifact_sha256"], "migrations": candidate["migrations"],
               "healthy": staged[0]["state"] == "success", "changes": changes, "problems": [],
               "staging_server": run.has_staging_server(entry),
               "component": isinstance(json.loads(run.APPLICATIONS.read_text())[repository], list)}
    if run.rehearsal_of(staged[0]):
        release["rollback"] = run.rehearsal_of(staged[0])["rollback"]
    if not release["healthy"]:
        release["problems"].append("staging did not pass its health check" if release["staging_server"]
                                   else "the release build did not finish")
    if compare and compare["ahead_by"]:
        release["problems"] += readiness(api, repository, head)
    return release


def component_tree_api(api, sha, component):
    """Read the current component Git tree without requiring a local app checkout."""
    if component not in ("admin", "api"):
        raise run.Refused("unregistered component tree")
    name = "admin-web" if component == "admin" else "api"
    root = api.call(f"git/commits/{sha}")["tree"]["sha"]
    apps = next((item for item in api.call(f"git/trees/{root}")["tree"]
                 if item["path"] == "apps" and item["type"] == "tree"), None)
    if apps is None:
        raise run.Refused("merged source has no apps tree")
    target = next((item for item in api.call(f"git/trees/{apps['sha']}")["tree"]
                   if item["path"] == name and item["type"] == "tree"), None)
    if target is None:
        raise run.Refused("merged source has no registered component tree")
    return target["sha"]


def readiness(api, repository, head):
    """Open the promotion pull request if needed and report checks that are not green."""
    owner = repository.split("/")[0]
    pulls = api.call(f"pulls?state=open&base=main&head={owner}:staging")
    if not pulls:
        api.call("pulls", {"title": "Release: staging to main", "head": "staging", "base": "main",
                           "body": "Opened for production approval."})
        return ["the release pull request was just opened; its checks are running"]
    required = {c["context"] for r in api.call("rules/branches/main") if r["type"] == "required_status_checks"
                for c in r["parameters"]["required_status_checks"]}
    if not required:
        return ["no required checks are known for main"]
    results = run.check_results(api, head)
    return [f"required check not passed yet: {name}" for name in sorted(required) if results.get(name) != "success"]


def describe(release):
    lines = [f"{release['application']}", ""]
    lines += ["Changes:"] + [f"  • {c[:90]}" for c in release["changes"][:8]]
    if len(release["changes"]) > 8:
        lines.append(f"  … and {len(release['changes']) - 8} more")
    names = [m["name"] for m in release["migrations"]]
    lines += ["", f"Database changes: {', '.join(names) if names else 'none'}"]
    risky = run.disclose(release["migrations"])
    if risky:
        lines += ["", "⚠️ DESTRUCTIVE OR IRREVERSIBLE:"] + [s.replace("*", "").replace("`", "") for s in risky]
    if release.get("staging_server", True):
        lines += ["", "Staging: passed its health check" if release["healthy"] else "Staging: NOT healthy"]
    else:
        lines += ["", "No staging server: this version has NOT run on any server.",
                  "Production is health-checked and rolled back if the check fails."]
    if release.get("rollback"):
        lines += ["", "Database change: rehearsed in CI on synthetic rows.", f"Rollback: {release['rollback']}."]
    if release["problems"]:
        lines += ["", "Not ready:"] + [f"  • {p}" for p in release["problems"]]
    lines += ["", f"Version {release['sha'][:8]}"]
    return "\n".join(lines)


# ---------- the one action ----------

def component_of(release):
    """Only a component of a shared repository is named in what is signed. Other applications
    keep the original document, which the release tooling they are pinned to still accepts."""
    return release["application"] if release.get("component") else None


def exception_request(ui, release):
    labels = {text: rule for rule, text in authority.RULES.items()}
    picked = ui.choose("Which standard rules should this release set aside?", list(labels), many=True)
    if not picked:
        return None
    reason = ui.text("Why? (recorded with the release)")
    if not reason or not reason.strip():
        return None
    return authority.request(release["repository"], release["sha"], release["artifact"],
                             [labels[p] for p in picked], 1, 24, reason.strip(),
                             application=component_of(release))


def decide(ui, release, sign):
    """Show the release; return a signed value, or None if nothing was authorized."""
    buttons = [CANCEL, EXCEPTION] + ([] if release["problems"] else [APPROVE])
    choice = ui.ask(describe(release), buttons, None if release["problems"] else APPROVE)
    if choice == APPROVE:
        destructive = any(m["risk"] for m in release["migrations"])
        document = authority.approval_document(
            release["repository"], release["sha"], release["artifact"], destructive,
            application=component_of(release))
    elif choice == EXCEPTION:
        document = exception_request(ui, release)
    else:
        return None
    return sign(document) if document else None


def follow(ui, repository, workflow, since):
    """Report the pipeline's own result. The release does not depend on this."""
    for _ in range(360):
        out = subprocess.run(["gh", "run", "list", "-R", repository, "--workflow", workflow, "--event",
                              "workflow_dispatch", "--limit", "1", "--json", "status,conclusion,createdAt,url"],
                             capture_output=True, text=True)
        runs = json.loads(out.stdout or "[]") if out.returncode == 0 else []
        if runs and runs[0]["createdAt"] >= since and runs[0]["status"] == "completed":
            worked = runs[0]["conclusion"] == "success"
            ui.notify("Production release succeeded" if worked else "Production release did NOT succeed")
            ui.tell(("Production is live and healthy." if worked else
                     "The release did not succeed. Production was rolled back or not changed; ask any agent "
                     "to report from the run.") + f"\n\n{runs[0]['url']}")
            return
        time.sleep(10)
    ui.tell("The release is still running. Check its run on GitHub.")


def self_check():
    """Fail unless this copy can load and read everything it needs to approve."""
    for repository, entries in json.loads(authority.APPLICATIONS.read_text()).items():
        for entry in entries if isinstance(entries, list) else [entries]:
            run.deployment_environments(run.application(repository, entry["application"]))
    if not any(line.strip() and not line.startswith("#") for line in authority.SIGNERS.read_text().splitlines()):
        raise authority.Invalid("no executive signing key is registered")
    return 0


def stage_source(source, directory):
    """Read the files as the owner into a folder the administrator step can read.

    macOS does not let that step read external or other protected volumes, even
    as root. Returns the digest of each file as read, for the step to verify.
    """
    digests = {}
    for name in FILES:
        data = (Path(source) / name).read_bytes()
        copy = Path(directory) / name
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(data)
        digests[name] = hashlib.sha256(data).hexdigest()
    return digests


def install_command(source, destination=INSTALLED, app=APP, owner="root:wheel", user=None, digests=None):
    """Shell script that replaces the protected copy of the app without risking the working one.

    The replacement is built and checked beside the working copy, then renamed
    into place. The working copy is kept until the new one passes the same check
    where it will run; any failure or interruption puts it back. A run that was
    killed part-way is put back by the next run before anything else.
    """
    quote = shlex.quote
    destination, app = Path(destination), Path(app)
    work = destination.parent
    incoming, previous, retired = work / ".incoming", work / ".previous", work / ".retired"
    files, bundle = incoming / destination.name, incoming / app.name
    old_files, old_bundle = previous / destination.name, previous / app.name
    launch = (f'do shell script "export PATH=/usr/bin:/bin:/usr/sbin:/opt/homebrew/bin; '
              f'/usr/bin/python3 -I -B {destination}/tools/release_approve.py"')
    as_user = f"sudo -u {quote(user)} " if user else ""  # never run the new code as root

    def check(directory):
        return f"{as_user}/usr/bin/python3 -I -B {quote(str(directory / 'tools' / 'release_approve.py'))} --self-check"

    def put_back(old, current):
        return (f"  if [ -e {quote(str(old))} ]; then rm -rf {quote(str(current))}; "
                f"mv {quote(str(old))} {quote(str(current))}; fi")

    def set_aside(current, old):
        return f"if [ -e {quote(str(current))} ]; then mv {quote(str(current))} {quote(str(old))}; fi"

    scratch = " ".join(quote(str(path)) for path in (incoming, previous, retired))
    steps = ["set -eu", "umask 022", "cd /",
             "restore() {", put_back(old_files, destination), put_back(old_bundle, app), "}",
             "restore",
             f"rm -rf {scratch}",
             "finish() {", "  status=$?", "  set +e", "  restore", f"  rm -rf {quote(str(incoming))}",
             f"  rmdir {quote(str(previous))} 2>/dev/null",
             "  exit $status", "}",
             "trap finish EXIT",
             "trap 'exit 1' HUP INT TERM",
             f"mkdir -p {quote(str(files / 'tools'))} {quote(str(files / 'policy'))} {quote(str(previous))}"]
    steps += [f"cp {quote(str(Path(source) / name))} {quote(str(files / name))}" for name in FILES]
    # Checked on the protected copy, so nothing can change between the check and the switch.
    steps += [f"printf '%s  %s\\n' {digest} {quote(str(files / name))} | /usr/bin/shasum -a 256 -c - >/dev/null"
              for name, digest in (digests or {}).items()]
    steps += [f"osacompile -o {quote(str(bundle))} -e {quote('with timeout of 3600 seconds')} -e {quote(launch)} "
              f"-e {quote('end timeout')}",
              f"test -d {quote(str(bundle))}"]
    if owner:
        steps.append(f"chown -R {quote(owner)} {quote(str(work))} {quote(str(bundle))}")
    steps += [f"chmod -R a+rX,go-w {quote(str(work))} {quote(str(bundle))}",
              check(files),
              set_aside(destination, old_files),
              f"mv {quote(str(files))} {quote(str(destination))}",
              set_aside(app, old_bundle),
              f"mv {quote(str(bundle))} {quote(str(app))}",
              check(destination),
              # One rename retires the old copy: from here it is never put back.
              f"mv {quote(str(previous))} {quote(str(retired))}",
              f"rm -rf {quote(str(retired))}"]
    return "\n".join(steps)


def install():
    """Install or update; macOS asks the owner for the Mac password."""
    with tempfile.TemporaryDirectory(prefix="synergie-approval-", dir="/private/tmp") as staged:
        try:
            digests = stage_source(Path(__file__).resolve().parents[1], staged)
        except OSError as exc:
            print(f"Nothing was changed: the source could not be read. {exc}", file=sys.stderr)
            return 1
        done = subprocess.run(["osascript", "-e", "on run argv\ndo shell script (item 1 of argv) "
                               "with administrator privileges\nend run",
                               install_command(staged, user=getpass.getuser(), digests=digests)], cwd="/")
    if done.returncode:
        print("The approval app was not updated; the previous installation is unchanged.", file=sys.stderr)
    return done.returncode


def set_up(ui):
    """One-time: create the key and tell the owner what to compare before it is trusted."""
    if ui.ask("Set up your approval key? You do this once. It is created inside this Mac's secure chip, "
              "cannot be copied, and needs your fingerprint every time.",
              [CANCEL, "Create my key"], "Create my key") != "Create my key":
        return 0
    create_key(KEY, LABEL)
    ui.tell(f"Your key is ready. Fingerprint:\n\n{fingerprint(KEY)}\n\nNote it down, then ask any agent to "
            "register your approval key. Before you accept that change, check it shows this fingerprint.")
    return 0


def main(argv=None):
    arguments = sys.argv[1:] if argv is None else argv
    if arguments == ["--install"]:
        return install()
    if arguments == ["--self-check"]:
        return self_check()
    ui = Dialogs()
    try:
        if not KEY.is_file():
            return set_up(ui)
        registry = json.loads(authority.APPLICATIONS.read_text())
        found = []
        for repository, entries in registry.items():
            for entry in entries if isinstance(entries, list) else [entries]:
                release = waiting(GitHub(repository), repository, entry["application"])
                if release:
                    found.append(release)
        if not found:
            ui.tell("Nothing is waiting for approval.")
            return 0
        if len(found) > 1:
            names = {f"{r['application']} {r['sha'][:8]}": r for r in found}
            picked = ui.choose("Which release?", list(names))
            if not picked:
                return 0
            found = [names[picked[0]]]
        release = found[0]
        value = decide(ui, release, sign_with(KEY))
        if value is None:
            return 0
        since = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        authority.submit(release["repository"], value)
        ui.notify("Authorized. The release is running.")
        entries = registry[release["repository"]]
        entry = next(item for item in entries if item["application"] == release["application"]) \
            if isinstance(entries, list) else entries
        workflow = Path(entry["caller"]["path"]).name
        follow(ui, release["repository"], workflow, since)
        return 0
    except (authority.Invalid, run.Refused, subprocess.SubprocessError, KeyError, ValueError) as exc:
        ui.tell(f"Nothing was authorized or changed.\n\n{str(exc)[:600]}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
