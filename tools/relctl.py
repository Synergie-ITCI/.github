#!/usr/bin/env python3
"""Release helper shared by Claude and Codex. Reads GitHub; writes only local files.

GitHub and AWS are authoritative. Nothing here authorizes, approves, merges,
tags, dispatches or deploys.

  relctl.py preflight REPO            one-pass discovery at the start of a release
  relctl.py policy [--accept]         which policy documents changed since last read
  relctl.py record REPO KEY=VALUE...  append a ledger entry
  relctl.py show REPO                 print the ledger for a repository
  relctl.py verify                    check the ledger chain
  relctl.py qa REPO PR [--record]     can the PR's existing QA be reused?
  relctl.py compare REPO SOURCE DEST  real content difference between two branch tips
  relctl.py pr REPO N                 control status and duplicate check for one PR
  relctl.py rc REPO [--record]        selected QA release tag still matches its commit
  relctl.py provenance REPO SHA       branches, PRs, checks, tags and runs for a commit
  relctl.py graph REPO RELEASE        what can run now, from the ledger
  relctl.py ask REPO c|d [--rollback]  exact Gate C or D request, only if one is needed
  relctl.py metrics REPO YYYY-MM-DD   PR and workflow-run counts for pilot measurement
  relctl.py approval request --operation OP --manifest FILE --pr N
  relctl.py approval status  --operation OP --manifest FILE --pr N
"""

import argparse
import base64
import fcntl
import hashlib
import json
import re
import subprocess
import sys
import time
import types
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

ORG = "Synergie-ITCI"
CENTRAL = ORG + "/.github"
HOME = Path(__file__).resolve().parent
LEDGER = HOME / "state" / "ledger.jsonl"
POLICY_STATE = HOME / "state" / "policy.json"
APPROVALS = HOME / "state" / "approvals"
POLICIES = [
    "docs/company-branch-release-governance.md",
    "docs/gate-d-deployment-standard.md",
    "docs/executive-release-policy.md",
    "docs/audited-migration-authorization.md",
    "docs/application-recoverability-standard.md",
    "policy/framework-releases.json",
    "scripts/fieldzilla-production/execution_gate.py",
    "scripts/fieldzilla-production/approval_receipts.py",
]


def api(path, optional=False):
    for attempt in (1, 2, 3):  # reads only, so retrying a network failure is safe
        run = subprocess.run(["gh", "api", path], capture_output=True, text=True, timeout=90)
        if run.returncode == 0 or "HTTP " in run.stderr:
            break
        time.sleep(2 * attempt)
    if run.returncode != 0:
        if optional and "HTTP 404" in run.stderr:
            return None
        raise SystemExit("BLOCKED: cannot read %s: %s" % (path, run.stderr.strip()[:200]))
    return json.loads(run.stdout)


def repo_name(value):
    return value if "/" in value else "%s/%s" % (ORG, value)


def now():
    return datetime.now(timezone.utc).replace(microsecond=0)


def content(repo, path, ref="HEAD"):
    item = api("repos/%s/contents/%s?ref=%s" % (repo, path, ref), optional=True)
    if item is None:
        return None
    return base64.b64decode(item["content"]), item["sha"]


# ---------- ledger ----------

def entries():
    if not LEDGER.exists():
        return []
    return [json.loads(line) for line in LEDGER.read_text().splitlines() if line]


def entry_hash(entry):
    body = {k: v for k, v in entry.items() if k != "hash"}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def append(repo, fields, agent):
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    with open(LEDGER.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # two agents may write at once
        previous = entries()
        entry = {
            "at": now().isoformat(),
            "agent": agent,
            "repo": repo,
            "fields": fields,
            "prev": previous[-1]["hash"] if previous else "",
        }
        entry["hash"] = entry_hash(entry)
        with open(LEDGER, "a") as out:
            out.write(json.dumps(entry, sort_keys=True) + "\n")
    return entry


def verify_chain():
    prev = ""
    for number, entry in enumerate(entries(), 1):
        if entry["prev"] != prev or entry_hash(entry) != entry["hash"]:
            raise SystemExit("FAIL: ledger altered at line %d" % number)
        prev = entry["hash"]
    print("PASS: %d entries, chain intact" % len(entries()))


# ---------- discovery ----------

def head_checks(repo, sha):
    runs = api("repos/%s/commits/%s/check-runs?per_page=100" % (repo, sha))["check_runs"]
    latest = {}
    for run in sorted(runs, key=lambda r: r.get("started_at") or ""):
        latest[run["name"]] = run.get("conclusion") or run.get("status")
    return latest


def branch(repo, name):
    data = api("repos/%s/branches/%s" % (repo, name), optional=True)
    if data is None:
        return None
    commit = data["commit"]
    return {"sha": commit["sha"], "tree": commit["commit"]["tree"]["sha"]}


def required_checks(repo, name):
    rules = api("repos/%s/rules/branches/%s" % (repo, name), optional=True) or []
    found = []
    for rule in rules:
        for check in (rule.get("parameters") or {}).get("required_status_checks", []):
            found.append(check["context"])
    return sorted(set(found))


def pull_line(pull, result, need):
    unmet = ["%s (%s)" % (c, result.get(c, "absent")) for c in need if result.get(c) != "success"]
    bad = [k for k, v in result.items() if v not in ("success", "skipped", "neutral")]
    return "open #%d %s%s -> %s head %s required-unmet=%s other-failing=%s" % (
        pull["number"], "[draft] " if pull.get("draft") else "", pull["head"]["ref"],
        pull["base"]["ref"], pull["head"]["sha"][:10], unmet or "none",
        [k for k in bad if k not in need] or "none")


def preflight(repo):
    names = ["development", "staging", "main"]
    with ThreadPoolExecutor(8) as pool:
        branches = dict(zip(names, pool.map(lambda n: branch(repo, n), names)))
        rules = dict(zip(names, pool.map(lambda n: required_checks(repo, n), names)))
        pulls_job = pool.submit(api, "repos/%s/pulls?state=open&per_page=50" % repo)
        runs_job = pool.submit(api, "repos/%s/actions/runs?status=in_progress&per_page=20" % repo)
        caller_job = pool.submit(content, repo, ".github/workflows/pr-qa.yml")
        selection_job = pool.submit(content, CENTRAL, "policy/framework-releases.json")
        agents_job = pool.submit(content, repo, "AGENTS.md")
        pulls = pulls_job.result()
        checks = list(pool.map(lambda p: head_checks(repo, p["head"]["sha"]), pulls[:15]))

    print("# %s at %s" % (repo, now().isoformat()))
    for name, info in branches.items():
        if info:
            print("branch %-11s %s tree %s required=%s" % (
                name, info["sha"][:10], info["tree"][:10], rules[name] or "none"))
        else:
            print("branch %-11s absent" % name)
    for source, target in (("development", "staging"), ("staging", "main")):
        a, b = branches[source], branches[target]
        if not (a and b):
            continue
        if a["tree"] == b["tree"]:
            print("promotion %s -> %s: trees identical, no PR needed for content" % (source, target))
        else:
            ahead = api("repos/%s/compare/%s...%s" % (repo, target, source))["ahead_by"]
            if ahead == 0:
                print("promotion %s -> %s: nothing to promote, %s already contains %s"
                      % (source, target, target, source))
            else:
                print("promotion %s -> %s: trees differ, %d commits ahead (confirm content "
                      "with a tree diff before opening a PR)" % (source, target, ahead))
    for pull, result in zip(pulls, checks):
        base = pull["base"]["ref"]
        need = rules[base] if base in rules else required_checks(repo, base)
        print(pull_line(pull, result, need))
    if len(pulls) > len(checks):
        print("%d more open PRs not examined" % (len(pulls) - len(checks)))
    for run in runs_job.result()["workflow_runs"]:
        print("running: %s %s" % (run["name"], run["html_url"]))
    caller = caller_job.result()
    if caller:
        pins = [l.split("uses:")[1].strip() for l in caller[0].decode().splitlines()
                if "uses:" in l and CENTRAL in l]
        print("QA caller: %s" % (pins or "no central pin found"))
    selection = json.loads(selection_job.result()[0])["consumer_release_selection"]
    own = selection.get("repositories", {}).get(repo)
    print("central selection (%s): %s" % (
        "repository entry" if own else "default", json.dumps(own or selection.get("default"))))
    agents = agents_job.result()
    print("AGENTS.md: %s" % (agents[1][:10] if agents else "none"))


def policy(accept):
    with ThreadPoolExecutor(8) as pool:
        shas = dict(zip(POLICIES, pool.map(lambda p: content(CENTRAL, p)[1], POLICIES)))
    known = json.loads(POLICY_STATE.read_text()) if POLICY_STATE.exists() else {}
    for path, sha in shas.items():
        print("%-9s %s %s" % ("unchanged" if known.get(path) == sha else "READ", sha[:10], path))
    if accept:
        POLICY_STATE.parent.mkdir(parents=True, exist_ok=True)
        POLICY_STATE.write_text(json.dumps(shas, indent=1))
        print("recorded")


def qa(repo, number, record, agent):
    pull = api("repos/%s/pulls/%d" % (repo, number))
    head, base_ref = pull["head"]["sha"], pull["base"]["ref"]
    with ThreadPoolExecutor(4) as pool:
        checks_job = pool.submit(head_checks, repo, head)
        base_job = pool.submit(branch, repo, base_ref)
        need_job = pool.submit(required_checks, repo, base_ref)
    checks, base_now, need = checks_job.result(), base_job.result()["sha"], need_job.result()
    release = content(CENTRAL, "policy/framework-releases.json")[1]
    state = {"pr": number, "head": head, "base": base_now, "release_policy": release}

    reasons = []
    missing = [c for c in need if checks.get(c) != "success"]
    failing = [k for k, v in checks.items() if v not in ("success", "skipped", "neutral")]
    if not checks:
        reasons.append("no checks on this head")
    if missing:
        reasons.append("required not passing: %s" % missing)
    if failing:
        reasons.append("not passing: %s" % failing)
    prior = [e["fields"] for e in entries()
             if e["repo"] == repo and e["fields"].get("pr") == number and "head" in e["fields"]]
    if prior:
        for key in ("head", "base", "release_policy"):
            if prior[-1].get(key) != state[key]:
                reasons.append("%s changed since recorded evidence" % key)
    else:
        reasons.append("no earlier record to compare base and release against")

    print("head %s base %s required=%s" % (head[:10], base_now[:10], need or "none"))
    if reasons:
        print("REUSE NOT ESTABLISHED: " + "; ".join(reasons))
    else:
        print("REUSE OK: same head, base and release policy, required checks passing. "
              "The ruleset still decides.")
    if record and checks and not missing and not failing:
        state["checks"] = checks
        append(repo, state, agent)
        print("recorded")


# ---------- comparison, controls, provenance ----------

def tree_files(repo, sha):
    data = api("repos/%s/git/trees/%s?recursive=1" % (repo, sha))
    if data.get("truncated"):
        raise SystemExit("BLOCKED: tree too large for the API; compare in a local clone")
    return {t["path"]: (t["sha"], t["mode"]) for t in data["tree"] if t["type"] != "tree"}


def tree_diff(left, right):
    """Differences between two branch tips (not from their merge base)."""
    out = [("added", p) for p in right if p not in left]
    out += [("removed", p) for p in left if p not in right]
    out += [("changed", p) for p in left if p in right and left[p] != right[p]]
    return sorted(out, key=lambda item: item[1])


def compare(repo, source, dest):
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(lambda n: tree_files(repo, branch(repo, n)["tree"]), (dest, source))
    diff = tree_diff(a, b)
    if not diff:
        print("identical content: a %s -> %s PR would carry nothing" % (source, dest))
        return
    print("%d paths differ, %s tip vs %s tip (a merge may carry fewer):" % (len(diff), source, dest))
    for kind, path in diff[:60]:
        print("  %-7s %s" % (kind, path))
    if len(diff) > 60:
        print("  ... %d more" % (len(diff) - 60))


GATES = {"development": "Gate A: checks; no owner approval",
         "staging": "Gate B: self-service; no owner approval",
         "main": "Gate C: owner authorization for this exact release"}


def pr_controls(pull, checks, need, siblings, base_tree, head_tree):
    """Returns (status, text) rows. The tool never reports an owner gate as satisfied."""
    rows = []
    for name in need:
        result = checks.get(name, "absent")
        rows.append(("SATISFIED" if result == "success" else "MANDATORY", "%s: %s" % (name, result)))
    if pull.get("merged_at"):
        rows.append(("SATISFIED", "already merged as %s" % pull.get("merge_commit_sha", "")[:10]))
        return rows
    if pull.get("draft"):
        rows.append(("MANDATORY", "draft: mark ready before required checks can count"))
    if base_tree == head_tree:
        rows.append(("REDUNDANT", "head content equals base content"))
    for other in siblings:
        rows.append(("REDUNDANT", "possible duplicate: #%d %s" % (other["number"], other["why"])))
    if pull["base"]["ref"] in GATES:
        rows.append(("MANDATORY", GATES[pull["base"]["ref"]]))
    if pull.get("mergeable_state") in ("behind", "dirty"):
        rows.append(("CONDITIONAL", "branch is %s" % pull["mergeable_state"]))
    return rows


def duplicates(pull, others):
    found = []
    for other in others:
        if other["number"] == pull["number"] or other["base"]["ref"] != pull["base"]["ref"]:
            continue
        if other["head"]["sha"] == pull["head"]["sha"]:
            found.append({"number": other["number"], "why": "same head commit"})
        elif other["title"].strip().lower() == pull["title"].strip().lower():
            found.append({"number": other["number"], "why": "same title"})
    return found


def pr_status(repo, number):
    pull = api("repos/%s/pulls/%d" % (repo, number))
    base = pull["base"]["ref"]
    with ThreadPoolExecutor(5) as pool:
        checks = pool.submit(head_checks, repo, pull["head"]["sha"])
        need = pool.submit(required_checks, repo, base)
        others = pool.submit(api, "repos/%s/pulls?state=open&base=%s&per_page=100" % (repo, base))
        head = pool.submit(api, "repos/%s/git/commits/%s" % (repo, pull["head"]["sha"]))
        tip = pool.submit(branch, repo, base)
    print("%s #%d %s -> %s head %s" % (repo, number, pull["head"]["ref"], base, pull["head"]["sha"][:10]))
    for status, text in pr_controls(pull, checks.result(), need.result(),
                                    duplicates(pull, others.result()),
                                    tip.result()["tree"], head.result()["tree"]["sha"]):
        print("  %-11s %s" % (status, text))


def release_pin(repo, record, agent):
    """The selected QA release must still resolve to the declared commit."""
    selection = json.loads(content(CENTRAL, "policy/framework-releases.json")[0])
    selection = selection["consumer_release_selection"]
    chosen = selection.get("repositories", {}).get(repo) or selection["default"]
    tag, declared = chosen["release"], chosen["commit"]
    ref = api("repos/%s/git/ref/tags/%s" % (CENTRAL, tag))["object"]
    if ref["type"] == "tag":
        ref = api("repos/%s/git/tags/%s" % (CENTRAL, ref["sha"]))["object"]
    if ref["sha"] != declared:
        raise SystemExit("FAIL: %s resolves to %s, selection declares %s"
                         % (tag, ref["sha"], declared))
    for entry in entries():
        fields = entry["fields"]
        if fields.get("qa_release") == tag and fields.get("qa_commit", declared) != declared:
            raise SystemExit("FAIL: %s was recorded at %s: the tag has moved" % (tag, fields["qa_commit"]))
    print("PASS: %s = %s" % (tag, declared))
    if record:
        append(repo, {"qa_release": tag, "qa_commit": declared}, agent)


def provenance(repo, sha):
    with ThreadPoolExecutor(6) as pool:
        commit = pool.submit(api, "repos/%s/commits/%s" % (repo, sha))
        sha = commit.result()["sha"]
        checks = pool.submit(head_checks, repo, sha)
        pulls = pool.submit(api, "repos/%s/commits/%s/pulls" % (repo, sha))
        runs = pool.submit(api, "repos/%s/actions/runs?head_sha=%s&per_page=50" % (repo, sha))
        tags = pool.submit(api, "repos/%s/tags?per_page=100" % repo)
        contains = {name: pool.submit(api, "repos/%s/compare/%s...%s" % (repo, sha, name), True)
                    for name in ("development", "staging", "main")}
    print("commit %s" % sha)
    for name, job in contains.items():
        data = job.result()
        if data:
            print("  in %-11s %s" % (name, "yes" if data["status"] in ("ahead", "identical") else "no"))
    for pull in pulls.result():
        print("  PR #%d -> %s merged=%s" % (pull["number"], pull["base"]["ref"], pull["merged_at"]))
    print("  checks %s" % (checks.result() or "none"))
    print("  tags %s" % ([t["name"] for t in tags.result() if t["commit"]["sha"] == sha] or "none"))
    for run in runs.result()["workflow_runs"]:
        print("  run %s %s %s %s" % (run["name"], run["event"], run["conclusion"] or run["status"], run["html_url"]))


# step: (ledger key that proves it, steps it needs)
GRAPH = {
    "tests": ("tests", []),
    "dev": ("dev_sha", ["tests"]),
    "staging": ("staging_sha", ["dev"]),
    "staging_verified": ("staging_verified", ["staging"]),
    "rollback_plan": ("rollback_sha", []),
    "backup_plan": ("backup_plan", []),
    "host_preflight": ("host_preflight", []),
    "acceptance_checks": ("acceptance", []),
    "gate_c": ("gate_c", ["staging_verified"]),
    "main": ("main_sha", ["gate_c"]),
    "gate_d": ("gate_d", ["main", "rollback_plan", "backup_plan", "host_preflight", "acceptance_checks"]),
    "deploy": ("run", ["gate_d"]),
    "live_verified": ("live", ["deploy"]),
}
OWNER_STEPS = {"gate_c", "gate_d"}


def graph_state(fields, when):
    done = {step for step, (key, _) in GRAPH.items() if fields.get(key)}
    expires = fields.get("approval_expires")
    expired = bool(expires) and datetime.fromisoformat(expires) <= when
    ready = [s for s, (_, needs) in GRAPH.items() if s not in done and all(n in done for n in needs)]
    waiting = [s for s in GRAPH if s not in done and s not in ready]
    return done, ready, waiting, expired


def graph(repo, release):
    fields = {}
    for entry in entries():
        if entry["repo"] == repo and entry["fields"].get("release") == release:
            fields.update(entry["fields"])
    done, ready, waiting, expired = graph_state(fields, now())
    print("%s release %s" % (repo, release))
    print("  done:    %s" % (", ".join(s for s in GRAPH if s in done) or "nothing"))
    print("  run now, in parallel: %s" % (", ".join(s for s in ready if s not in OWNER_STEPS) or "none"))
    print("  needs Saurabh now:    %s" % (", ".join(s for s in ready if s in OWNER_STEPS) or "none"))
    print("  blocked: %s" % (", ".join(waiting) or "none"))
    if expired:
        print("  EXPIRED: recorded approval has lapsed; ask again")
    print("  (ledger only; re-verify live state before acting)")


def gate_request(repo, gate, sha, rollback, ledger_entries, when):
    """Return (needed, text). Never records or posts an approval."""
    mine = [e["fields"] for e in ledger_entries if e["repo"] == repo]
    if any(f.get("deploy_sha") == sha and f.get("run") for f in mine):
        return False, "%s is already deployed. Nothing to approve." % sha
    if gate == "c":
        if any(f.get("gate_c") == sha for f in mine):
            return False, "Gate C is already recorded for %s. Do not ask again." % sha
        return True, "Gate C confirmed for %s." % sha
    if any(f.get("gate_d") == sha and f.get("run") for f in mine):
        return False, "The Gate D approval for %s was used by a run. A new deployment needs a new approval." % sha
    if any(f.get("gate_d") == sha for f in mine):
        return False, "Gate D is recorded for %s and not yet used. Do not ask again." % sha
    name = repo.split("/")[1].upper()
    return True, ("Gate D approved: deploy %s to %s production, rollback %s. Reference: GATE-D-%s-%s-%s."
                  % (sha, repo.split("/")[1], rollback, name, when.strftime("%Y%m%d"), sha[:7]))


def approve_text(repo, gate, rollback, pr=None):
    if pr is not None and gate == "c":
        # Explicit release PR (for repositories whose promotion is a linear branch, not staging).
        # Same rules: it must be open, target main, and every required check must pass on its exact head.
        info = api("repos/%s/pulls/%d" % (repo, pr))
        if info["state"] != "open" or info["base"]["ref"] != "main":
            raise SystemExit("BLOCKED: PR #%d is not an open pull request into main" % pr)
        tip = info["head"]["sha"]
        print("Release PR #%d: %s head %s" % (pr, info["head"]["ref"], tip))
        source = {"sha": tip, "tree": api("repos/%s/git/commits/%s" % (repo, tip))["tree"]["sha"]}
    else:
        source = branch(repo, "staging" if gate == "c" else "main")
        tip = source["sha"]
    if gate == "c" and source["tree"] == branch(repo, "main")["tree"]:
        print("Nothing to release: the release source and main have identical content.")
        return
    if gate == "d":
        if not re.fullmatch(r"[0-9a-f]{40}", rollback or ""):
            raise SystemExit("BLOCKED: gate d needs --rollback with the live 40-character SHA")
        if api("repos/%s/compare/%s...%s" % (repo, rollback, tip))["status"] != "ahead":
            raise SystemExit("BLOCKED: rollback is not an earlier commit of main")
    need = required_checks(repo, "main")
    checks = head_checks(repo, tip)
    unmet = [c for c in need if checks.get(c) != "success"]
    needed, text = gate_request(repo, gate, tip, rollback, entries(), now())
    if needed and gate == "c" and unmet:
        raise SystemExit("BLOCKED: not ready to ask; required checks unmet on %s: %s" % (tip[:10], unmet))
    if gate == "d":
        registered = content(CENTRAL, "policy/release-applications.json")
        if registered is None:
            raise SystemExit("BLOCKED: central approval-app registry unavailable")
        applications = json.loads(registered[0])
        if not isinstance(applications, dict):
            raise SystemExit("BLOCKED: central approval-app registry invalid")
        if repo in applications:
            print("Check whether this exact release is already deployed or has a valid signed authorization. "
                  "If neither, use the signed Approve for Production app for this registered application. "
                  "Verify its installed configuration and exact release manifest; "
                  "a chat Gate D reply is not executable approval.")
            print("Confirm first that %s is what production runs now, and state backup, migration and impact."
                  % rollback[:10])
            return
    print(("Ask Saurabh to reply with:\n  " if needed else "") + text)
    if needed and gate == "d":
        print("Confirm first that %s is what production runs now, and state backup, migration and impact." % rollback[:10])


def summarize(pulls, runs, since):
    opened = [p for p in pulls if p["created_at"] >= since]
    merged = [p for p in pulls if (p.get("merged_at") or "") >= since]
    hours = sorted((datetime.fromisoformat(p["merged_at"]) - datetime.fromisoformat(p["created_at"]))
                   .total_seconds() / 3600 for p in merged)
    flows = {}
    for run in runs:
        total, failed, repeat = flows.get(run["name"], (0, 0, 0))
        flows[run["name"]] = (total + 1, failed + (run["conclusion"] == "failure"),
                              repeat + (run.get("run_attempt", 1) > 1))
    return len(opened), len(merged), hours[len(hours) // 2] if hours else None, flows


def metrics(repo, since):
    with ThreadPoolExecutor(2) as pool:
        pulls = pool.submit(api, "repos/%s/pulls?state=all&sort=updated&direction=desc&per_page=100" % repo)
        runs = pool.submit(api, "repos/%s/actions/runs?created=%%3E%%3D%s&per_page=100" % (repo, since))
    data = runs.result()
    opened, merged, median, flows = summarize(pulls.result(), data["workflow_runs"], since)
    print("%s since %s: PRs opened %d, merged %d, median open-to-merge %s"
          % (repo, since, opened, merged, "n/a" if median is None else "%.1f h" % median))
    for name, (total, failed, repeat) in sorted(flows.items(), key=lambda i: -i[1][0]):
        print("  %4d runs, %3d failed, %2d re-runs  %s" % (total, failed, repeat, name or "(unnamed)"))
    if data["total_count"] > len(data["workflow_runs"]):
        print("  NOTE: newest %d of %d runs only" % (len(data["workflow_runs"]), data["total_count"]))


# ---------- approvals ----------

def central_gate():
    source, sha = content(CENTRAL, "scripts/fieldzilla-production/execution_gate.py")
    module = types.ModuleType("execution_gate")
    exec(compile(source, "central:execution_gate.py", "exec"), module.__dict__)
    return module, sha


def approval(action, operation, manifest, number):
    gate, sha = central_gate()
    raw = Path(manifest).read_bytes()
    digest = gate.manifest_digest(raw)
    prefix = "FIELDZILLA EXECUTION APPROVED operation=%s manifest_sha256=%s expires_at=" % (
        operation, digest)

    comments, page = [], 1
    while True:
        batch = api("repos/%s/issues/%d/comments?per_page=100&page=%d" % (gate.REPOSITORY, number, page))
        comments += batch
        if len(batch) < 100:
            break
        page += 1
    deployments, page = [], 1
    while True:
        batch = api("repos/%s/deployments?environment=synergie-app-production&per_page=100&page=%d"
                    % (gate.REPOSITORY, page))
        deployments += batch
        if len(batch) < 100:
            break
        page += 1
    used = json.dumps([d.get("payload") for d in deployments])

    usable = []
    for comment in comments:
        body = comment.get("body") or ""
        if not body.startswith(prefix):
            continue
        expires = body[len(prefix):]
        try:
            gate.verify_comment(comment, operation=operation, raw_manifest=raw,
                                promotion_pr=number, expires_at=expires)
        except (ValueError, TypeError) as error:
            print("comment %s: not usable: %s" % (comment["id"], error))
            continue
        if "approval:%s" % comment["id"] in used:
            print("comment %s: CONSUMED" % comment["id"])
            continue
        usable.append((comment["id"], expires))

    for identity, expires in usable:
        print("comment %s: valid until %s, no consumption record found "
              "(the central workflow makes the final decision)" % (identity, expires))
    if action == "status":
        if not usable:
            print("no usable approval for this operation and manifest")
        return
    if usable:
        print("Not requesting another approval.")
        return

    expires = (now() + timedelta(minutes=115)).isoformat()
    text = gate.approval_text(operation, digest, expires)
    APPROVALS.mkdir(parents=True, exist_ok=True)
    path = APPROVALS / ("pr%d-%s-%s.txt" % (number, operation, digest[:12]))
    path.write_text(text)  # no trailing newline: the comment must match exactly
    print("central gate %s" % sha[:10])
    print("OWNER ONLY. Agents must not run this. To approve, Saurabh runs:")
    print("  gh pr comment %d --repo %s --body-file '%s'" % (number, gate.REPOSITORY, path))
    print("Text: " + text)


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--agent", default="unspecified", help="claude or codex")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("preflight").add_argument("repo")
    sub.add_parser("policy").add_argument("--accept", action="store_true")
    rec = sub.add_parser("record")
    rec.add_argument("repo")
    rec.add_argument("pairs", nargs="+")
    sub.add_parser("show").add_argument("repo")
    sub.add_parser("verify")
    check = sub.add_parser("qa")
    check.add_argument("repo")
    check.add_argument("pr", type=int)
    check.add_argument("--record", action="store_true")
    cmp_ = sub.add_parser("compare")
    for name in ("repo", "source", "dest"):
        cmp_.add_argument(name)
    one = sub.add_parser("pr")
    one.add_argument("repo")
    one.add_argument("pr", type=int)
    pin = sub.add_parser("rc")
    pin.add_argument("repo")
    pin.add_argument("--record", action="store_true")
    prov = sub.add_parser("provenance")
    prov.add_argument("repo")
    prov.add_argument("sha")
    gr = sub.add_parser("graph")
    gr.add_argument("repo")
    gr.add_argument("release")
    met = sub.add_parser("metrics")
    met.add_argument("repo")
    met.add_argument("since", help="YYYY-MM-DD (UTC)")
    ask = sub.add_parser("ask")
    ask.add_argument("repo")
    ask.add_argument("gate", choices=["c", "d"])
    ask.add_argument("--rollback")
    ask.add_argument("--pr", type=int, help="gate c: ask for this open PR into main instead of the staging tip")
    appr = sub.add_parser("approval")
    appr.add_argument("action", choices=["request", "status"])
    appr.add_argument("--operation", required=True)
    appr.add_argument("--manifest", required=True)
    appr.add_argument("--pr", type=int, required=True)
    args = parser.parse_args()

    if args.command == "preflight":
        preflight(repo_name(args.repo))
    elif args.command == "policy":
        policy(args.accept)
    elif args.command == "record":
        if any("=" not in p for p in args.pairs):
            sys.exit("each entry must be KEY=VALUE")
        append(repo_name(args.repo), dict(p.split("=", 1) for p in args.pairs), args.agent)
        print("recorded")
    elif args.command == "show":
        for e in entries():
            if e["repo"] == repo_name(args.repo):
                print(e["at"], e["agent"], json.dumps(e["fields"], sort_keys=True))
    elif args.command == "verify":
        verify_chain()
    elif args.command == "qa":
        qa(repo_name(args.repo), args.pr, args.record, args.agent)
    elif args.command == "compare":
        compare(repo_name(args.repo), args.source, args.dest)
    elif args.command == "pr":
        pr_status(repo_name(args.repo), args.pr)
    elif args.command == "rc":
        release_pin(repo_name(args.repo), args.record, args.agent)
    elif args.command == "provenance":
        provenance(repo_name(args.repo), args.sha)
    elif args.command == "graph":
        graph(repo_name(args.repo), args.release)
    elif args.command == "metrics":
        metrics(repo_name(args.repo), args.since)
    elif args.command == "ask":
        approve_text(repo_name(args.repo), args.gate, args.rollback, args.pr)
    else:
        approval(args.action, args.operation, args.manifest, args.pr)


if __name__ == "__main__":
    main()
