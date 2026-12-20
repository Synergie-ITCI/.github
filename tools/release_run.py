"""Run the staging and production stages of the four-stage release.

The same engine for every application and every agent. It knows nothing about a
language, framework, database or hosting. An application supplies two things,
named in policy/release-applications.json:

adapter  data_changes(repo, old, new) -> (added, edited), dependencies_changed(repo, old, new),
         and optionally build_artifact(repo, sha, directory)
target   preflight, live, store, fetch, applied, backup, install, healthy, restore

Production starts only from an authorization signed by the Executive Release
Authority (see release_override). Nothing here creates one.
"""

import hashlib
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "adapters")]
import release_gate  # noqa: E402
import release_override  # noqa: E402

APPLICATIONS = HERE.parent / "policy" / "release-applications.json"
TARGETS = {"ssm-host": "release_aws", "ecs": "release_ecs"}  # target name -> module with from_settings()
STAGING_ENV = "release-staging"
PRODUCTION_ENV = "release-production"
OVERRIDE_ENV = "release-overrides"
RETRY_SECONDS = 5
# The rehearsal job runs application code and must hold none of these.
CLOUD_CREDENTIALS = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_WEB_IDENTITY_TOKEN_FILE",
                     "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", "ACTIONS_ID_TOKEN_REQUEST_TOKEN")
SHA = re.compile(r"[0-9a-f]{40}")


class Refused(Exception):
    pass


def application(repository, name=None):
    """The registration of an application enabled for this release process; fail closed."""
    entry = json.loads(APPLICATIONS.read_text()).get(repository)
    if isinstance(entry, list):
        if any(not isinstance(item, dict) or not item.get("environments") for item in entry):
            raise Refused("component registrations require explicit deployment environments")
        if len({item.get("application") for item in entry if isinstance(item, dict)}) != len(entry):
            raise Refused("component registrations must have unique application names")
        environments = [deployment_environments(item) for item in entry]
        if len(set(name for group in environments for name in group)) != 3 * len(entry):
            raise Refused("component deployment environments must be distinct")
        matches = [item for item in entry if isinstance(item, dict) and item.get("application") == name]
        entry = matches[0] if len(matches) == 1 else None
    if not isinstance(entry, dict) or (name is not None and entry.get("application") != name):
        raise Refused(f"{repository} is not registered for this release process")
    return entry


def has_staging_server(entry):
    """Only an explicit `"staging_server": false` registers an application without one."""
    return entry.get("staging_server", True) is not False


def rehearses_database(entry):
    """Only an explicit `"database_rehearsal": true` opts an application in. It replaces the
    staging server for database changes, so the registration must not also have one."""
    if entry.get("database_rehearsal") is not True:
        return False
    if has_staging_server(entry):
        raise Refused("a database rehearsal in CI is only for an application without a staging server")
    return True


def deployment_environments(entry):
    """Keep independent components in one repository from sharing deployment records."""
    environments = entry.get("environments", {})
    if not environments:
        return STAGING_ENV, PRODUCTION_ENV, OVERRIDE_ENV
    required = {"staging", "production", "overrides"}
    if set(environments) != required or any(
        not re.fullmatch(rf"release-{key}-[a-z0-9-]+", str(environments[key]))
        for key in required
    ) or len(set(environments.values())) != len(required):
        raise Refused("component deployment environments are missing or invalid")
    return (environments["staging"], environments["production"], environments["overrides"])


def load_adapter(entry):
    return importlib.import_module(entry["adapter"])


class GitHub:
    def __init__(self, repository, token):
        self.base = f"https://api.github.com/repos/{repository}/"
        self.token = token

    def call(self, path, body=None, method=None):
        request = urllib.request.Request(
            self.base + path, method=method or ("POST" if body is not None else "GET"),
            data=None if body is None else json.dumps(body).encode(),
            headers={"Accept": "application/vnd.github+json",
                     "Authorization": f"Bearer {self.token}",
                     "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "synergie-release"})
        attempts = 3 if request.get_method() == "GET" else 1  # never repeat a write blindly
        for attempt in range(1, attempts + 1):
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    return json.loads(response.read() or b"null")
            except urllib.error.HTTPError as exc:
                if exc.code < 500 or attempt == attempts:
                    raise
            except urllib.error.URLError:
                if attempt == attempts:
                    raise
            time.sleep(RETRY_SECONDS)

    def pages(self, path):
        items, page = [], 1
        while True:
            batch = self.call(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
            items += batch
            if len(batch) < 100:
                return items
            page += 1


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True).stdout


def content_digest(repo, sha):
    """Identity of the exact files of a commit, used to name the rollback target."""
    return hashlib.sha256(git(repo, "ls-tree", "-r", "--full-tree", sha)).hexdigest()


def build_artifact(repo, sha, directory):
    """Default artifact: the commit bundled once. Staging and production install these same bytes."""
    bundle = Path(directory) / "candidate.bundle"
    git(repo, "update-ref", "refs/release/candidate", sha)
    git(repo, "bundle", "create", str(bundle), "refs/release/candidate")
    return bundle, hashlib.sha256(bundle.read_bytes()).hexdigest()


def tree_of(repo, ref):
    return git(repo, "rev-parse", f"{ref}^{{tree}}").decode().strip()


def release_tree(adapter, repo, ref):
    """The exact tree shipped by this application, or the full repository by default."""
    component = getattr(adapter, "COMPONENT", None)
    return git(repo, "rev-parse", f"{ref}:{component}").decode().strip() if component else tree_of(repo, ref)


def source_branch(adapter):
    """A component may stage a reviewed main commit without merging divergent trees."""
    return "main" if getattr(adapter, "COMPONENT", None) else "staging"


def reviewed_head(adapter, repo, sha):
    """Bind a component merge to its exact checked PR head, never stale checks."""
    if source_branch(adapter) != "main":
        return sha
    parents = git(repo, "rev-list", "--parents", "-n", "1", sha).decode().split()
    if len(parents) != 3:
        raise Refused("component source must be a reviewed two-parent merge commit")
    head = parents[2]
    if release_tree(adapter, repo, head) != release_tree(adapter, repo, sha):
        raise Refused("merged component differs from the checked PR head")
    return head


def disclosed_changes(adapter, repo, new, base="origin/main"):
    """Data changes base (normally main) does not yet have, as the approver sees them."""
    git(repo, "fetch", "-q", "origin", "main")
    return [{k: m[k] for k in ("name", "sha256", "risk")}
            for m in adapter.data_changes(repo, base, new)[0]]


def check_results(api, sha):
    """Conclusion of the newest run of each check on exactly this commit.

    A commit keeps every earlier run of a check, listed in no dependable order.
    Only the newest counts: one that has not finished has no conclusion, and a
    result recorded for another commit is not a result for this one.
    """
    latest, page = {}, 1
    while True:
        found = api.call(f"commits/{sha}/check-runs?filter=all&per_page=100&page={page}")["check_runs"]
        for check in found:
            name = check["name"]
            if check["head_sha"] == sha and (name not in latest or check["id"] > latest[name]["id"]):
                latest[name] = check
        if len(found) < 100:
            return {name: check["conclusion"] if check["status"] == "completed" else None
                    for name, check in latest.items()}
        page += 1


def records(api, environment):
    """Deployment records of one environment, newest first, with their latest state."""
    found = []
    for item in api.pages(f"deployments?environment={environment}"):
        payload = item.get("payload")
        if isinstance(payload, str):
            payload = json.loads(payload or "{}")
        if (item.get("creator") or {}).get("login") != "github-actions[bot]":
            continue  # only this workflow's records count
        statuses = api.call(f"deployments/{item['id']}/statuses?per_page=1")
        latest = statuses[0] if statuses else {}
        found.append({"id": item["id"], "sha": item.get("sha"), "payload": payload or {},
                      "state": latest.get("state"), "at": latest.get("created_at")})
    return sorted(found, key=lambda r: r["id"], reverse=True)


def record(api, environment, sha, payload):
    return api.call("deployments", {
        "ref": sha, "environment": environment, "payload": payload, "auto_merge": False,
        "required_contexts": [], "transient_environment": False,
        "production_environment": environment == PRODUCTION_ENV or environment.startswith("release-production-")})["id"]


def set_state(api, deployment, state):
    api.call(f"deployments/{deployment}/statuses", {"state": state, "auto_inactive": False})


def disclosure_base(api, entry, production_environment):
    """The commit production runs, for an application registered with `"disclose_from_live": true`.

    Its main can already contain the candidate, so comparing with main would disclose
    nothing. Read from this repository's production records, or the registered first
    value, so the staging job needs no access to production. None for everyone else.
    """
    if entry.get("disclose_from_live") is not True:
        return None
    last_good = next((r for r in records(api, production_environment) if r["state"] == "success"), None)
    sha = (last_good["payload"].get("candidate", {}).get("sha") if last_good
           else entry.get("bootstrap_live_sha"))
    if not SHA.fullmatch(str(sha)):
        raise Refused("the commit production runs is not known from the release records")
    return sha


def disclose(migrations):
    """The risk the approval accepts, in words the approver reads."""
    risky = [m for m in migrations if m["risk"]]
    if not risky:
        return []
    lines = ["**Destructive or irreversible database changes.** Rolling the code back will not undo them, "
             "and the database is never restored automatically."]
    for migration in risky:
        lines += [f"- `{migration['name']}`: " + "; ".join(f"`{s}`" for s in migration["risk"][:8])]
    return lines


def summary(text):
    print(text)
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a") as out:
            out.write(text + "\n")


def applied_to(host, added):
    """What the target already has. A target may opt out of asking when nothing was added."""
    if not added and getattr(host, "asks_only_about_changes", False):
        return set()
    return host.applied()


class SchemaLedger:
    """What governed releases applied to the real staging database, as deployment records."""

    def __init__(self, api, environment):
        self.api, self.environment, self._applied = api, environment, None

    def applied(self):
        if self._applied is None:
            self._applied = {}
            for item in records(self.api, self.environment):  # newest first
                if item["state"] == "success":
                    for entry in item["payload"].get("applied", []):
                        self._applied.setdefault(entry["name"], entry)
        return self._applied

    def begin(self, sha, applied, backup):
        return record(self.api, self.environment, sha, {
            "applied": applied, "backup": backup, "run_id": os.environ.get("GITHUB_RUN_ID"),
            "actor": os.environ.get("GITHUB_TRIGGERING_ACTOR")})

    def finish(self, entry, succeeded):
        set_state(self.api, entry, "success" if succeeded else "failure")
        self._applied = None


# ---------- stage 2 for an unmerged candidate ----------

def eligible_candidate(api, repo, adapter, registration, sha, env, schema_change):
    """Refuse unless an authorised person asked for this exact, reviewable, checked commit.

    Returns the facts for the audit record. Everything here is checked before
    anything is built.
    """
    if not registration:
        raise Refused("this application is not registered for candidate staging")
    if env.get("GITHUB_EVENT_NAME") != "workflow_dispatch" or env.get("GITHUB_REF") != "refs/heads/main":
        raise Refused("a candidate is staged only by dispatching the workflow from main")
    actors = {env.get("GITHUB_ACTOR"), env.get("GITHUB_TRIGGERING_ACTOR")}
    if not actors <= set(registration["actors"]):
        raise Refused("this account may not stage a candidate")
    if not SHA.fullmatch(sha):
        raise Refused("name the candidate by its full commit SHA")
    repository = env.get("GITHUB_REPOSITORY", "")
    pulls = [p for p in api.call(f"commits/{sha}/pulls")
             if p["state"] == "open" and p["base"]["ref"] == "main" and p["head"]["sha"] == sha
             and (p["head"]["repo"] or {}).get("full_name") == repository]
    if not pulls:
        raise Refused("the commit is not the head of an open pull request from this repository to main")
    rules = api.call("rules/branches/main")
    required = sorted({c["context"] for r in rules if r["type"] == "required_status_checks"
                       for c in r["parameters"]["required_status_checks"]})
    if not required:
        raise Refused("no required checks are known")
    results = check_results(api, sha)
    failed = [name for name in required if results.get(name) != "success"]
    if failed:
        raise Refused("required checks are not successful on this commit: " + ", ".join(failed))
    main = api.call("branches/main")["commit"]["sha"]
    git(repo, "fetch", "-q", "origin", main, sha)
    if subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", main, sha],
                      capture_output=True).returncode != 0:
        raise Refused("the candidate does not contain current main; update it first")
    if hasattr(adapter, "revisions"):
        added, edited = adapter.data_changes(repo, main, sha)
        if edited:
            raise Refused("a candidate may not change existing migrations: " + ", ".join(edited))
        if added and not schema_change:
            raise Refused("this candidate changes the staging database and that was not requested: "
                          + ", ".join(m["name"] for m in added))
        breaking = adapter.breaking_changes(repo, main, sha)
        if breaking:
            raise Refused("a candidate may only add to the database; merge these through main: "
                          + ", ".join(breaking))
    return {"kind": "candidate", "pr": pulls[0]["number"], "main": main,
            "actor": env.get("GITHUB_TRIGGERING_ACTOR")}


# ---------- stage 2: staging ----------

def build_only(api, repo, host, adapter, sha, staging_environment=STAGING_ENV):
    """For an application registered without a staging server: build and keep the release.

    Nothing is deployed and no server is contacted. Production later installs these
    stored bytes. A database change cannot be rehearsed, so it is refused.
    """
    if source_branch(adapter) != "staging":
        raise Refused("a component needs a staging deployment")
    if api.call("branches/staging")["commit"]["sha"] != sha:
        raise Refused("staging has already moved past this commit")
    git(repo, "fetch", "-q", "origin", "main")
    added, edited = adapter.data_changes(repo, "origin/main", sha)
    if added or edited:
        raise Refused("without a staging server a database change cannot be rehearsed: "
                      + ", ".join(edited + [m["name"] for m in added]))
    with tempfile.TemporaryDirectory() as temp:
        artifact, digest = getattr(adapter, "build_artifact", build_artifact)(repo, sha, temp)
        host.store(sha, digest, artifact)
    candidate = {"repository": os.environ.get("GITHUB_REPOSITORY", ""), "sha": sha,
                 "tree": release_tree(adapter, repo, sha), "artifact_sha256": digest, "migrations": []}
    deployment = record(api, staging_environment, sha,
                        {"candidate": candidate, "applied": [], "deployed_to_staging": False})
    set_state(api, deployment, "success")
    summary("\n".join([
        "## Release built: ready for your approval",
        "This application has no staging server: this version has not run on any server.",
        "**To release:** the Executive Release Authority opens the Approve for Production app "
        "(one button and a fingerprint). Open the staging -> main pull request now so its checks finish.",
        f"commit `{sha}`; artifact `{digest}`"]))


# ---------- stage 2 for an application that rehearses its database change in CI ----------

def planned_migrations(adapter, repo, base, sha):
    """The disclosed migrations from base to sha; refuse any that cannot be run safely."""
    added, edited = adapter.data_changes(repo, base, sha)
    blocked = edited + [m["name"] for m in added if not m["runnable"]]
    if blocked:
        raise Refused("these migrations cannot be run safely: " + ", ".join(blocked))
    return [{k: m[k] for k in ("name", "sha256", "risk")} for m in added]


def require_rehearsable(api, sha, base):
    if api.call("branches/staging")["commit"]["sha"] != sha:
        raise Refused("staging has already moved past this commit")
    if not base:
        raise Refused("a database rehearsal needs the commit production runs; register disclose_from_live")


def file_digest(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def rehearse(api, repo, adapter, entry, sha, base, directory):
    """Build once and rehearse the database change from those bytes. No cloud access.

    Leaves release.tar and rehearsal.json in directory for the job that stores them.
    """
    held = [name for name in CLOUD_CREDENTIALS if os.environ.get(name)]
    if held:
        raise Refused("the rehearsal must not hold cloud credentials: " + ", ".join(held))
    require_rehearsable(api, sha, base)
    planned = planned_migrations(adapter, repo, base, sha)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temp:
        artifact, digest = adapter.build_artifact(repo, sha, temp)
        record_ = adapter.rehearse(repo, sha, base, entry.get("bootstrap_live_sha"), artifact, digest, planned, temp)
        shutil.copyfile(artifact, directory / "release.tar")
    (directory / "rehearsal.json").write_text(json.dumps(record_, indent=2, sort_keys=True))
    summary("\n".join([
        "## Database rehearsal passed",
        f"A throwaway database from the production schema snapshot, synthetic rows. Rollback: {record_['rollback']}.",
        *[f"- `{m['name']}`: {m['step']}" for m in record_["migrations"]],
        f"commit `{sha}`; artifact `{digest}`"]))


def rehearsal_of(item):
    """The passed rehearsal of exactly the artifact a deployment record names, or None."""
    found = item["payload"].get("rehearsal") or {}
    digest = item["payload"].get("candidate", {}).get("artifact_sha256")
    return found if found.get("result") == "passed" and found.get("artifact_sha256") == digest else None


def ready(sha, digest, rollback):
    summary("\n".join([
        "## Release built and rehearsed: ready for your approval",
        "This application has no staging server: this version has not run on any server.",
        f"Its database change was rehearsed in CI on synthetic rows. Rollback: {rollback}.",
        "**To release:** the Executive Release Authority opens the Approve for Production app "
        "(one button and a fingerprint). Open the staging -> main pull request now so its checks finish.",
        f"commit `{sha}`; artifact `{digest}`"]))


def store_rehearsed(api, repo, host, adapter, sha, base, directory, staging_environment=STAGING_ENV):
    """Keep the rehearsed release. Nothing is deployed and no server is contacted."""
    require_rehearsable(api, sha, base)
    for item in records(api, staging_environment):
        earlier = rehearsal_of(item)
        if (item["state"] == "success" and earlier and earlier.get("base") == base
                and item["payload"]["candidate"].get("sha") == sha):
            # Running the job again must not replace what may already be approved.
            ready(sha, earlier["artifact_sha256"], earlier["rollback"])
            return
    artifact, note = Path(directory) / "release.tar", Path(directory) / "rehearsal.json"
    if not artifact.is_file() or not note.is_file():
        raise Refused("there is no rehearsal of this commit; nothing was stored")
    rehearsal = json.loads(note.read_text())
    digest = file_digest(artifact)
    planned = planned_migrations(adapter, repo, base, sha)
    pairs = [(m["name"], m["sha256"]) for m in planned]
    if ((rehearsal.get("result"), rehearsal.get("sha"), rehearsal.get("base"), rehearsal.get("artifact_sha256"))
            != ("passed", sha, base, digest)
            or [(m.get("name"), m.get("sha256")) for m in rehearsal.get("migrations", [])] != pairs):
        raise Refused("the rehearsal record does not match this commit, artifact and migrations")
    try:
        host.store(sha, digest, artifact)
    except Exception as exc:  # the key names the content, and the host checks the digest before use
        if getattr(exc, "response", {}).get("Error", {}).get("Code") != "PreconditionFailed":
            raise
    candidate = {"repository": os.environ.get("GITHUB_REPOSITORY", ""), "sha": sha,
                 "tree": release_tree(adapter, repo, sha), "artifact_sha256": digest, "migrations": planned}
    deployment = record(api, staging_environment, sha, {
        "candidate": candidate, "applied": [{"name": n, "sha256": h} for n, h in pairs],
        "rehearsal": rehearsal, "deployed_to_staging": False})
    set_state(api, deployment, "success")
    ready(sha, digest, rehearsal["rollback"])


def stored_digest(api, environment, sha):
    """The artifact an earlier attempt recorded for this commit, so it is not built twice."""
    return next((r["payload"]["candidate"]["artifact_sha256"] for r in records(api, environment)
                 if r["payload"].get("candidate", {}).get("sha") == sha), None)


def stage(api, repo, host, adapter, sha, url="", staging_environment=STAGING_ENV, live_base=None, audit=None):
    """audit is set only for a candidate, which eligible_candidate has already admitted."""
    if audit is None:
        branch = source_branch(adapter)
        if api.call(f"branches/{branch}")["commit"]["sha"] != sha:
            raise Refused(f"{branch} has already moved past this commit")
        reviewed_head(adapter, repo, sha)
    host.preflight()
    previous = host.live()
    digest = stored_digest(api, staging_environment, sha) if getattr(host, "reuses_artifact", False) else None
    if digest is None:
        with tempfile.TemporaryDirectory() as temp:
            artifact, digest = getattr(adapter, "build_artifact", build_artifact)(repo, sha, temp)
            host.store(sha, digest, artifact)
    host.fetch(sha, digest)
    host.label = f"{sha}-{os.environ.get('GITHUB_RUN_ID', 'local')}"
    # A target may measure data changes from what production runs, not what staging ran.
    base = host.data_base(previous) if hasattr(host, "data_base") else previous
    base = live_base or base
    added, edited = adapter.data_changes(repo, base, sha)
    done = applied_to(host, added)
    pending = [m for m in added if m["name"] not in done]
    blocked = edited + [m["name"] for m in pending if not m["runnable"]]
    if blocked:
        raise Refused("staging cannot run these migrations safely: " + ", ".join(blocked))
    # A component candidate is already on main, so comparing with main would disclose nothing.
    disclosed = ([{k: m[k] for k in ("name", "sha256", "risk")} for m in added]
                 if source_branch(adapter) == "main" else
                 disclosed_changes(adapter, repo, sha, live_base or "origin/main"))
    candidate = {"repository": os.environ.get("GITHUB_REPOSITORY", ""), "sha": sha,
                 "tree": release_tree(adapter, repo, sha), "artifact_sha256": digest,
                 "migrations": disclosed}
    host.migrations = [m["name"] for m in pending]
    host.destructive = any(m["risk"] for m in pending)
    payload = {"candidate": candidate, "applied": [], "previous": previous,
               "run_id": os.environ.get("GITHUB_RUN_ID"), **(audit or {})}
    if hasattr(host, "plan_schema") and hasattr(adapter, "revisions"):
        try:
            payload["schema"] = host.plan_schema(adapter.revisions(repo, sha), [m["name"] for m in added])
        except Exception:  # keep the artifact and the refusal on record; nothing was changed
            set_state(api, record(api, staging_environment, sha, payload), "failure")
            raise
    payload["applied"] = [{"name": m["name"], "sha256": m["sha256"]} for m in pending]
    deployment = record(api, staging_environment, sha, payload)
    outcome, log = release_gate.deploy(candidate, previous, host)
    if getattr(host, "report", ""):
        summary(host.report)
    set_state(api, deployment, "success" if outcome == "deployed" else "failure")
    if outcome != "deployed":
        raise Refused(f"staging {outcome}: {'; '.join(log)}")
    if audit is not None:
        summary("\n".join([
            "## Candidate is healthy on staging",
            f"Test the application: {url}",
            f"pull request #{audit['pr']}; commit `{sha}`; artifact `{candidate['artifact_sha256']}`",
            f"previous staging commit `{previous}`",
            "This is not release evidence. Merge the pull request, then stage main, before any production approval."]))
        return
    summary("\n".join([
        "## Staging is healthy: ready for your acceptance",
        f"Test the application: {url}",
        f"Migrations: {', '.join(m['name'] for m in disclosed) or 'none'}",
        *disclose(disclosed),
        "**To release:** the Executive Release Authority opens the Approve for Production app "
        "(one button and a fingerprint). Open the staging -> main pull request now so its checks finish.",
        f"commit `{sha}`; artifact `{candidate['artifact_sha256']}`"]))


# ---------- stages 3 and 4: approval and production ----------

def authorization(api, env, now=None, override_environment=OVERRIDE_ENV):
    """The signed value submitted to the workflow is the authorization, whoever submits it."""
    if env["GITHUB_EVENT_NAME"] != "workflow_dispatch":
        raise Refused("production starts only by running the workflow from main with an authorization")
    try:
        signed = release_override.verify(env.get("AUTHORIZATION_INPUT", ""),
                                         env.get("GITHUB_REPOSITORY", ""), now=now)
    except release_override.Invalid as exc:
        raise Refused(f"not authorized: {exc}") from None
    if isinstance(json.loads(APPLICATIONS.read_text()).get(env.get("GITHUB_REPOSITORY", "")), list):
        if signed.get("application") != env.get("APPLICATION"):
            raise Refused("signed authorization does not name this component")
    elif "application" in signed and signed["application"] != env.get("APPLICATION"):
        raise Refused("signed authorization names another application")
    approval = {"kind": "signed", "candidate_sha": signed["commit"], "at": signed["issued_at"],
                "candidate_artifact_sha256": signed["artifact_sha256"],
                "accepts_destructive": "destructive-migrations" in signed["rules"],
                "id": f"approval:{signed['id']}", "document": signed}
    if signed["kind"] == "override":
        approval.update(kind="override", id=f"override:{signed['id']}", uses=signed["uses"],
                        waive=signed["rules"])
        record(api, override_environment, signed["commit"], {"override": signed, "run_id": env["GITHUB_RUN_ID"]})
        summary("\n".join([
            f"## Executive Override {signed['id']}",
            f"commit `{signed['commit']}`; waived: {', '.join(signed['rules']) or 'approval limits only'}",
            f"uses: {signed['uses']}; valid until {signed['not_after']}",
            f"reason: {signed['reason']}"]))
    return signed["commit"], approval


def gather(api, repo, host, adapter, sha, approval, env,
           staging_environment=STAGING_ENV, production_environment=PRODUCTION_ENV, live_base=None,
           rehearsal=False):
    staged = [r for r in records(api, staging_environment)
              if r["state"] == "success" and r["payload"].get("candidate", {}).get("sha") == sha
              and (not rehearsal or rehearsal_of(r))]
    waived = set(approval.get("waive", ()))
    if staged:
        candidate = staged[0]["payload"]["candidate"]
    elif "staging" in waived:
        candidate = {"repository": env.get("GITHUB_REPOSITORY", ""), "sha": sha, "tree": release_tree(adapter, repo, sha),
                     "artifact_sha256": approval["candidate_artifact_sha256"],
                     "migrations": disclosed_changes(adapter, repo, sha, live_base or "origin/main")}
    else:
        raise Refused("this commit has no healthy staging deployment")
    if candidate["tree"] != release_tree(adapter, repo, sha):
        raise Refused("recorded candidate does not match the commit")
    production = records(api, production_environment)
    live = host.live()
    last_good = next((r for r in production if r["state"] == "success"), None)
    recorded = last_good and "unrecorded-live" not in waived
    expected = last_good["payload"]["candidate"]["sha"] if recorded else live
    if not SHA.fullmatch(live):
        raise Refused("live production commit is unknown")
    # Only the owner's signed waiver of an unrecorded live version may pass this.
    if live_base and live != live_base and "unrecorded-live" not in waived:
        raise Refused(f"production runs {live}, but database changes were measured from {live_base}; "
                      "the list shown to the approver may be wrong. Nothing was changed.")
    # Compatibility and rollback were proven against one commit only.
    if rehearsal and staged and "staging" not in waived and rehearsal_of(staged[0]).get("base") != live:
        raise Refused(f"the rehearsal was made against {rehearsal_of(staged[0]).get('base')}, but production runs "
                      f"{live}; run the release build again. Nothing was changed.")
    host.fetch(sha, candidate["artifact_sha256"])
    git(repo, "fetch", "-q", "origin", "main")
    added, edited = adapter.data_changes(repo, live, sha)
    done = applied_to(host, added)
    rules = api.call("rules/branches/main")
    required = sorted({c["context"] for r in rules if r["type"] == "required_status_checks"
                       for c in r["parameters"]["required_status_checks"]})
    results = check_results(api, reviewed_head(adapter, repo, sha))
    if source_branch(adapter) == "main":
        # The candidate is already merged. Only its component tree is eligible;
        # unrelated repository changes cannot be smuggled through this release.
        if subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", sha,
                           "origin/main"], capture_output=True).returncode != 0:
            raise Refused("candidate is no longer an ancestor of main")
        merged_tree = release_tree(adapter, repo, "origin/main")
    else:
        merged_tree = git(repo, "merge-tree", "--write-tree", "origin/main", sha).decode().split()[0]
    # Every attempt counts: this candidate is healthy on staging, so what it
    # needed has run there, possibly during an attempt that failed later.
    tried = records(api, staging_environment)
    if rehearsal:  # only a passed rehearsal of exactly these bytes counts
        tried = [r for r in tried if r["state"] == "success" and rehearsal_of(r)
                 and rehearsal_of(r).get("base") == live
                 and r["payload"]["candidate"]["artifact_sha256"] == candidate["artifact_sha256"]]
    return {
        "candidate": candidate,
        "staging_branch_sha": (sha if source_branch(adapter) == "main" else
                               api.call("branches/staging")["commit"]["sha"]),
        "merged_main_tree": merged_tree,
        "staging": {"sha": sha, "artifact_sha256": candidate["artifact_sha256"], "healthy": bool(staged),
                    "verified_at": staged[0]["at"] if staged else None},
        "required_checks": required, "check_results": results, "approval": approval,
        "consumed_approvals": [r["payload"].get("approval_id") for r in production],
        "production": {"live_sha": live, "rollback_sha": expected,
                       "rollback_artifact_sha256": (host.rollback_artifact_digest()
                                                    if hasattr(host, "rollback_artifact_digest")
                                                    else content_digest(repo, live))},
        "data": {
            "pending": [m for m in added if m["name"] not in done],
            "rehearsed": [m for r in tried for m in r["payload"].get("applied", [])],
            "dependency_changes": adapter.dependencies_changed(repo, live, sha),
            "edited_applied": edited},
    }


def promote(api, repo, sha, candidate, adapter=None):
    """Merge the open staging -> main pull request at the approved head."""
    git(repo, "fetch", "-q", "origin", "main")
    if adapter is not None and source_branch(adapter) == "main":
        if subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", sha,
                           "origin/main"], capture_output=True).returncode != 0:
            raise Refused("candidate is no longer an ancestor of main")
        if release_tree(adapter, repo, "origin/main") != candidate["tree"]:
            raise Refused("main component differs from the staged artifact")
        return
    if tree_of(repo, "origin/main") != candidate["tree"]:
        owner = candidate["repository"].split("/")[0]
        pulls = api.call(f"pulls?state=open&base=main&head={owner}:staging")
        if len(pulls) != 1 or pulls[0]["head"]["sha"] != sha:
            raise Refused("open one staging -> main pull request at the approved commit first")
        api.call(f"pulls/{pulls[0]['number']}/merge", {"sha": sha, "merge_method": "merge"}, "PUT")
        git(repo, "fetch", "-q", "origin", "main")
    if tree_of(repo, "origin/main") != candidate["tree"]:
        raise Refused("main does not contain exactly the tested content after the merge")


def produce(api, repo, host, adapter, env, now=None,
            staging_environment=STAGING_ENV, production_environment=PRODUCTION_ENV,
            override_environment=OVERRIDE_ENV, live_base=None, rehearsal=False):
    sha, approval = authorization(api, env, now, override_environment)
    host.preflight()
    facts = gather(api, repo, host, adapter, sha, approval, env,
                   staging_environment, production_environment, live_base, rehearsal)
    errors = release_gate.authorize(facts, now or datetime.now(timezone.utc))
    if errors:
        raise Refused("not authorized:\n- " + "\n- ".join(errors))
    candidate, rollback = facts["candidate"], facts["production"]["live_sha"]
    try:
        promote(api, repo, sha, candidate, adapter)
    except urllib.error.HTTPError as exc:
        # Nothing was deployed, so the authorization is not consumed.
        raise Refused(f"main could not be updated automatically (HTTP {exc.code}). Nothing was deployed and the "
                      f"authorization stays valid until it expires: merge the staging -> main pull request at "
                      f"{sha} with the usual merge access, then re-run this workflow run. No new approval.") from None
    # Recording consumes the approval before anything on the target changes.
    deployment = record(api, production_environment, sha, {
        "candidate": candidate, "approval_id": approval["id"], "approval_kind": approval["kind"],
        "authorization": approval["document"],
        "rollback_sha": rollback})
    outcome = "refused"
    try:
        pending = facts["data"]["pending"]
        host.migrations = [m["name"] for m in pending]
        host.destructive = any(m["risk"] for m in pending)
        host.hold = "retain-backup" in approval.get("waive", ())
        host.label = f"{sha}-{env.get('GITHUB_RUN_ID', 'local')}"
        for line in disclose(pending):
            summary(line)
        outcome, log = release_gate.deploy(candidate, rollback, host)
        for line in ([host.report] if getattr(host, "report", "") else []) + log:
            summary(line)
    finally:
        set_state(api, deployment, "success" if outcome == "deployed" else "failure")
    summary("\n".join([
        f"## Production: {outcome}",
        f"live commit `{sha if outcome == 'deployed' else host.live()}`; previous `{rollback}`",
        f"artifact `{candidate['artifact_sha256']}`",
        f"state backup `{getattr(host, 'backup_object', 'not taken')}`"]))
    return outcome


def main():
    env = os.environ
    stage_name = sys.argv[1]
    api = GitHub(env["GITHUB_REPOSITORY"], env["GITHUB_TOKEN"])
    repo = Path(env.get("APP_CHECKOUT", "."))
    try:
        entry = application(env["GITHUB_REPOSITORY"], env["APPLICATION"])
        staging_environment, production_environment, override_environment = deployment_environments(entry)
        adapter = load_adapter(entry)
        if stage_name == "rehearse":
            if not rehearses_database(entry):
                raise Refused("this application is not registered for a database rehearsal")
            rehearse(api, repo, adapter, entry, env["GITHUB_SHA"],
                     disclosure_base(api, entry, production_environment), env["REHEARSAL_DIR"])
            return 0
        target = importlib.import_module(TARGETS[entry["target"]])
        environment = "staging" if stage_name in ("staging", "candidate") else "production"
        host = target.from_settings(environment, json.loads(env["TARGET_SETTINGS"]))
        live_base = disclosure_base(api, entry, production_environment)
        if environment == "staging" and entry.get("schema_ledger"):
            host.ledger = SchemaLedger(api, entry["schema_ledger"])
        if stage_name == "candidate":
            registration = entry.get("candidate_staging")
            sha = env.get("CANDIDATE_SHA", "")
            audit = eligible_candidate(api, repo, adapter, registration, sha, env,
                                       env.get("SCHEMA_CHANGE") == "true")
            with tempfile.TemporaryDirectory() as temp:
                checkout = Path(temp) / "candidate"
                git(repo, "worktree", "add", "-q", "--detach", str(checkout), sha)
                stage(api, checkout, host, adapter, sha, env.get("STAGING_URL", ""),
                      registration["environment"], live_base, audit)
            return 0
        if stage_name == "staging":
            if rehearses_database(entry):
                store_rehearsed(api, repo, host, adapter, env["GITHUB_SHA"], live_base, env["REHEARSAL_DIR"],
                                staging_environment)
                return 0
            if not has_staging_server(entry):
                build_only(api, repo, host, adapter, env["GITHUB_SHA"], staging_environment)
                return 0
            stage(api, repo, host, adapter, env["GITHUB_SHA"], env.get("STAGING_URL", ""),
                  staging_environment, live_base)
            return 0
        outcome = produce(api, repo, host, adapter, env,
                          staging_environment=staging_environment,
                          production_environment=production_environment,
                          override_environment=override_environment, live_base=live_base,
                          rehearsal=rehearses_database(entry))
        return {"deployed": 0, "refused": 1, "rolled_back": 1}.get(outcome, 2)
    except (Refused, RuntimeError, KeyError, ValueError, urllib.error.URLError, subprocess.SubprocessError) as exc:
        summary(f"## Stopped\n{exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
