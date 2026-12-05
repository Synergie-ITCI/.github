"""Run the staging and production stages of the four-stage release.

Reads facts from GitHub, asks release_gate whether to proceed, and drives the
host. GitHub deployment records hold the candidate, rehearsal and use of each
approval. Nothing here creates an approval.
"""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import release_aws  # noqa: E402
import release_gate  # noqa: E402
import release_override  # noqa: E402
import release_sql  # noqa: E402

STAGING_ENV = "release-staging"
PRODUCTION_ENV = "release-production"
MIGRATIONS = "database/migrations/"
DEPENDENCY_FILES = ("composer.json", "composer.lock")
OVERRIDE_ENV = "release-overrides"
RELEASE_INPUT = re.compile(r"([0-9a-f]{40}):([0-9a-f]{64})(:destructive)?")
RETRY_SECONDS = 5
# Repeating these cannot change the outcome. Install is never re-sent from here.
REPEATABLE = {"live", "preflight", "fetch", "applied", "backup", "restore"}
SHA = re.compile(r"[0-9a-f]{40}")
VERSION = re.compile(r"[0-9]{3}_[A-Za-z0-9_-]+")
# The Saksham runner expands this one name into a fixed list; it must not be passed.
UNRUNNABLE = {"015_mentor_training_session_topic"}


class Refused(Exception):
    pass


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


class Host:
    """The application host, driven only through its fixed SSM document."""

    def __init__(self, aws, environment):
        self.aws, self.environment = aws, environment
        self.migrations, self.artifact, self.label = [], None, "release"
        self.destructive, self.hold = False, False

    def run(self, action, **parameters):
        attempts = 3 if action in REPEATABLE else 1
        for attempt in range(1, attempts + 1):
            try:
                return self.aws.run({"Action": action, **parameters})
            except Exception as exc:
                print(f"host {action} failed (attempt {attempt} of {attempts}): {str(exc)[-400:]}")
                if attempt < attempts:
                    time.sleep(RETRY_SECONDS)
        raise RuntimeError(f"host {action} failed") from None

    def live(self):
        return self.run("live")

    def preflight(self):
        self.run("preflight")

    def fetch(self, sha, digest):
        """Give the host the stored artifact; it checks the digest before using it."""
        self.artifact = (sha, digest)
        self.run("fetch", Sha=sha, Digest=digest,
                 Url=self.aws.get_url(f"releases/{sha}/{digest}.bundle"))

    def applied(self):
        return set(self.run("applied").split())

    def backup(self):
        """Off-host database backup; true only if the stored bytes are the bytes dumped."""
        # db/ expires after the standard release retention; held/ is kept for longer by override.
        name = f"{'held' if self.hold else 'db'}/{self.environment}/{self.label}.sql.gz"
        digest, size = self.run("backup", Url=self.aws.put_url(name)).split()[-2:]
        self.backup_object, self.backup_digest = name, digest
        return int(size) > 0 and self.aws.digest(name) == (digest, int(size))

    def install(self, sha, digest):
        if self.artifact != (sha, digest):
            raise RuntimeError("the approved artifact is not on the host")
        report = self.run("install", Sha=sha, Migrations=" ".join(self.migrations),
                          Attempt=self.label, Loss="allowed" if self.destructive else "")
        if report:
            summary(report)

    def healthy(self):
        try:
            self.run("healthy")
        except RuntimeError:
            return False
        return True

    def restore(self, sha):
        self.run("restore", Sha=sha)


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True).stdout


def content_digest(repo, sha):
    """Identity of the exact files of a commit, used to name the rollback target."""
    return hashlib.sha256(git(repo, "ls-tree", "-r", "--full-tree", sha)).hexdigest()


def build_artifact(repo, sha, directory):
    """Bundle the commit once. Staging and production install these same bytes."""
    bundle = Path(directory) / "candidate.bundle"
    git(repo, "update-ref", "refs/release/candidate", sha)
    git(repo, "bundle", "create", str(bundle), "refs/release/candidate")
    return bundle, release_aws.sha256_file(bundle)


def tree_of(repo, ref):
    return git(repo, "rev-parse", f"{ref}^{{tree}}").decode().strip()


def migrations_between(repo, old, new):
    """Return (added, edited) migration files from old to new, each with content digest."""
    added, edited = [], []
    lines = git(repo, "diff", "--name-status", "--no-renames", old, new, "--", MIGRATIONS)
    for line in lines.decode().splitlines():
        status, path = line.split("\t", 1)
        if not path.endswith(".sql"):
            continue
        name = path[len(MIGRATIONS):-4]
        if status != "A":
            edited.append(name)
            continue
        raw = git(repo, "show", f"{new}:{path}")
        added.append({"name": name, "sha256": hashlib.sha256(raw).hexdigest(),
                      "risk": release_sql.unsafe_statements(raw.decode("utf-8", "replace")),
                      "runnable": bool(VERSION.fullmatch(name)) and name not in UNRUNNABLE})
    return added, edited


def dependencies_changed(repo, old, new):
    return bool(git(repo, "diff", "--name-only", old, new, "--", *DEPENDENCY_FILES))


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
        "production_environment": environment == PRODUCTION_ENV})["id"]


def set_state(api, deployment, state):
    api.call(f"deployments/{deployment}/statuses", {"state": state, "auto_inactive": False})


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


# ---------- stage 2: staging ----------

def stage(api, repo, host, sha, url=""):
    if api.call("branches/staging")["commit"]["sha"] != sha:
        raise Refused("staging has already moved past this commit")
    host.preflight()
    previous = host.live()
    with tempfile.TemporaryDirectory() as temp:
        bundle, digest = build_artifact(repo, sha, temp)
        host.aws.put_artifact(f"releases/{sha}/{digest}.bundle", bundle)
    host.fetch(sha, digest)
    host.label = f"{sha}-{os.environ.get('GITHUB_RUN_ID', 'local')}"
    added, edited = migrations_between(repo, previous, sha)
    done = host.applied()
    pending = [m for m in added if m["name"] not in done]
    blocked = edited + [m["name"] for m in pending if not m["runnable"]]
    if blocked:
        raise Refused("staging cannot run these migrations safely: " + ", ".join(blocked))
    git(repo, "fetch", "-q", "origin", "main")
    disclosed = [{k: m[k] for k in ("name", "sha256", "risk")}
                 for m in migrations_between(repo, "origin/main", sha)[0]]
    candidate = {"repository": os.environ.get("GITHUB_REPOSITORY", ""), "sha": sha,
                 "tree": tree_of(repo, sha), "artifact_sha256": digest,
                 "migrations": disclosed}
    host.migrations = [m["name"] for m in pending]
    host.destructive = any(m["risk"] for m in pending)
    deployment = record(api, STAGING_ENV, sha, {"candidate": candidate, "applied": [
        {"name": m["name"], "sha256": m["sha256"]} for m in pending]})
    outcome, log = release_gate.deploy(candidate, previous, host)
    set_state(api, deployment, "success" if outcome == "deployed" else "failure")
    if outcome != "deployed":
        raise Refused(f"staging {outcome}: {'; '.join(log)}")
    suffix = ":destructive" if any(m["risk"] for m in disclosed) else ""
    summary("\n".join([
        "## Staging is healthy: ready for your acceptance",
        f"Test the application: {url}",
        f"Migrations: {', '.join(m['name'] for m in disclosed) or 'none'}",
        *disclose(disclosed),
        "To approve for production, run this workflow from `main` with:",
        f"`release = {sha}:{candidate['artifact_sha256']}{suffix}`"]))


# ---------- stages 3 and 4: approval and production ----------

def dispatch_approval(api, env):
    match = RELEASE_INPUT.fullmatch(env.get("RELEASE_INPUT", "").strip())
    if not match:
        raise Refused("release must be the value printed in the staging summary")
    run = api.call(f"actions/runs/{env['GITHUB_RUN_ID']}")
    return match.group(1), {
        "kind": "dispatch", "id": run["id"], "actor": run["triggering_actor"],
        "candidate_sha": match.group(1), "candidate_artifact_sha256": match.group(2),
        "run_attempt": run["run_attempt"], "event": run["event"],
        "accepts_destructive": bool(match.group(3)),
        "ref": "refs/heads/" + run["head_branch"], "at": run["created_at"]}, None


def review_approval(api, env):
    """A developer's merged promotion: the owner's review of its head is the approval."""
    for pull in api.call(f"commits/{env['GITHUB_SHA']}/pulls"):
        if (pull.get("base", {}).get("ref") != "main" or not pull.get("merged_at")
                or pull.get("merge_commit_sha") != env["GITHUB_SHA"]
                or pull["user"]["login"] == release_gate.OWNER_LOGIN):
            continue
        head = pull["head"]["sha"]
        mine = [r for r in api.pages(f"pulls/{pull['number']}/reviews")
                if (r.get("user") or {}).get("login") == release_gate.OWNER_LOGIN
                and r.get("state") != "COMMENTED"]
        if mine and mine[-1]["state"] == "APPROVED" and mine[-1]["commit_id"] == head:
            review = mine[-1]
            return head, {"kind": "review", "id": review["id"], "actor": review["user"],
                          "state": review["state"], "commit_id": review["commit_id"],
                          "at": review["submitted_at"]}, pull
    return None, None, None


def override_approval(api, env):
    """A signed Executive Override is the authorization; nothing else is asked for."""
    try:
        override = release_override.verify(env["OVERRIDE_INPUT"], env.get("GITHUB_REPOSITORY", ""))
    except release_override.Invalid as exc:
        raise Refused(f"Executive Override rejected: {exc}") from None
    if env["GITHUB_EVENT_NAME"] != "workflow_dispatch":
        raise Refused("an Executive Override is submitted by running the workflow from main")
    record(api, OVERRIDE_ENV, override["commit"], {"override": override, "run_id": env["GITHUB_RUN_ID"]})
    summary("\n".join([
        f"## Executive Override {override['id']}",
        f"commit `{override['commit']}`; waived: {', '.join(override['rules']) or 'approval limits only'}",
        f"uses: {override['uses']}; valid until {override['not_after']}",
        f"reason: {override['reason']}"]))
    return override["commit"], {
        "kind": "override", "id": f"override:{override['id']}", "candidate_sha": override["commit"],
        "candidate_artifact_sha256": override["artifact_sha256"], "uses": override["uses"],
        "waive": override["rules"]}, None


def gather(api, repo, host, sha, approval, pull, env):
    staged = [r for r in records(api, STAGING_ENV)
              if r["state"] == "success" and r["payload"].get("candidate", {}).get("sha") == sha]
    waived = set(approval.get("waive", ()))
    if staged:
        candidate = staged[0]["payload"]["candidate"]
    elif "staging" in waived:
        git(repo, "fetch", "-q", "origin", "main")
        candidate = {"repository": env.get("GITHUB_REPOSITORY", ""), "sha": sha, "tree": tree_of(repo, sha),
                     "artifact_sha256": approval["candidate_artifact_sha256"],
                     "migrations": [{k: m[k] for k in ("name", "sha256", "risk")}
                                    for m in migrations_between(repo, "origin/main", sha)[0]]}
    else:
        raise Refused("this commit has no healthy staging deployment")
    if candidate["tree"] != tree_of(repo, sha):
        raise Refused("recorded candidate does not match the commit")
    production = records(api, PRODUCTION_ENV)
    live = host.live()
    last_good = next((r for r in production if r["state"] == "success"), None)
    recorded = last_good and "unrecorded-live" not in waived
    expected = last_good["payload"]["candidate"]["sha"] if recorded else live
    if not SHA.fullmatch(live):
        raise Refused("live production commit is unknown")
    host.fetch(sha, candidate["artifact_sha256"])
    git(repo, "fetch", "-q", "origin", "main")
    added, edited = migrations_between(repo, live, sha)
    done = host.applied()
    rules = api.call("rules/branches/main")
    required = sorted({c["context"] for r in rules if r["type"] == "required_status_checks"
                       for c in r["parameters"]["required_status_checks"]})
    results = {}
    for run in sorted(api.call(f"commits/{sha}/check-runs?per_page=100")["check_runs"],
                      key=lambda r: r.get("started_at") or ""):
        results[run["name"]] = run.get("conclusion")
    if env["GITHUB_EVENT_NAME"] == "push":
        merged_tree = tree_of(repo, env["GITHUB_SHA"])
    else:
        merged_tree = git(repo, "merge-tree", "--write-tree", "origin/main", sha).decode().split()[0]
    return {
        "candidate": candidate,
        "staging_branch_sha": api.call("branches/staging")["commit"]["sha"],
        "merged_main_tree": merged_tree,
        "staging": {"sha": sha, "artifact_sha256": candidate["artifact_sha256"], "healthy": bool(staged),
                    "verified_at": staged[0]["at"] if staged else None},
        "required_checks": required, "check_results": results, "approval": approval,
        "promotion_author": (pull or {}).get("user"),
        "consumed_approvals": [r["payload"].get("approval_id") for r in production],
        "production": {"live_sha": live, "rollback_sha": expected,
                       "rollback_artifact_sha256": content_digest(repo, live)},
        "database": {
            "pending": [m for m in added if m["name"] not in done],
            # Every attempt counts: this candidate is healthy on staging, so what it
            # needed has run there, possibly during an attempt that failed later.
            "rehearsed": [m for r in records(api, STAGING_ENV)
                          for m in r["payload"].get("applied", [])],
            "dependency_changes": dependencies_changed(repo, live, sha),
            "edited_applied": edited},
    }


def promote(api, repo, sha, candidate):
    """Merge the open staging -> main pull request at the approved head."""
    git(repo, "fetch", "-q", "origin", "main")
    if tree_of(repo, "origin/main") != candidate["tree"]:
        owner = os.environ.get("GITHUB_REPOSITORY", "Synergie-ITCI/saksham").split("/")[0]
        pulls = api.call(f"pulls?state=open&base=main&head={owner}:staging")
        if len(pulls) != 1 or pulls[0]["head"]["sha"] != sha:
            raise Refused("open one staging -> main pull request at the approved commit first")
        api.call(f"pulls/{pulls[0]['number']}/merge", {"sha": sha, "merge_method": "merge"}, "PUT")
        git(repo, "fetch", "-q", "origin", "main")
    if tree_of(repo, "origin/main") != candidate["tree"]:
        raise Refused("main does not contain exactly the tested content after the merge")


def produce(api, repo, host, env, now=None):
    if env.get("OVERRIDE_INPUT", "").strip():
        sha, approval, pull = override_approval(api, env)
    elif env["GITHUB_EVENT_NAME"] == "workflow_dispatch":
        sha, approval, pull = dispatch_approval(api, env)
    else:
        sha, approval, pull = review_approval(api, env)
        if sha is None:
            summary("No owner-reviewed promotion in this push; nothing deployed.")
            return "none"
    host.preflight()
    facts = gather(api, repo, host, sha, approval, pull, env)
    errors = release_gate.authorize(facts, now or datetime.now(timezone.utc))
    if errors:
        raise Refused("not authorized:\n- " + "\n- ".join(errors))
    candidate, rollback = facts["candidate"], facts["production"]["live_sha"]
    # Recording first consumes the approval, whatever happens next.
    deployment = record(api, PRODUCTION_ENV, sha, {
        "candidate": candidate, "approval_id": approval["id"], "approval_kind": approval["kind"],
        "rollback_sha": rollback})
    outcome = "refused"
    try:
        if env["GITHUB_EVENT_NAME"] == "workflow_dispatch":
            promote(api, repo, sha, candidate)
        pending = facts["database"]["pending"]
        host.migrations = [m["name"] for m in pending]
        host.destructive = any(m["risk"] for m in pending)
        host.hold = "retain-backup" in approval.get("waive", ())
        host.label = f"{sha}-{env.get('GITHUB_RUN_ID', 'local')}"
        for line in disclose(pending):
            summary(line)
        outcome, log = release_gate.deploy(candidate, rollback, host)
        for line in log:
            summary(line)
    finally:
        set_state(api, deployment, "success" if outcome == "deployed" else "failure")
    summary("\n".join([
        f"## Production: {outcome}",
        f"live commit `{sha if outcome == 'deployed' else host.live()}`; previous `{rollback}`",
        f"artifact `{candidate['artifact_sha256']}`",
        f"database backup `{getattr(host, 'backup_object', 'not taken')}`"]))
    return outcome


def main():
    env = os.environ
    stage_name = sys.argv[1]
    api = GitHub(env["GITHUB_REPOSITORY"], env["GITHUB_TOKEN"])
    aws = release_aws.Aws(env["AWS_REGION"], env["ARTIFACT_BUCKET"], env["ARTIFACT_PREFIX"],
                          env["MANAGED_NODE"], env["SSM_DOCUMENT"])
    host = Host(aws, "staging" if stage_name == "staging" else "production")
    repo = Path(env.get("APP_CHECKOUT", "."))
    try:
        if stage_name == "staging":
            stage(api, repo, host, env["GITHUB_SHA"], env.get("STAGING_URL", ""))
            return 0
        outcome = produce(api, repo, host, env)
        return {"deployed": 0, "none": 0, "refused": 1, "rolled_back": 1}.get(outcome, 2)
    except (Refused, RuntimeError, urllib.error.URLError, subprocess.SubprocessError) as exc:
        summary(f"## Stopped\n{exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
