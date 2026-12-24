"""Independent release candidates: the scope is derived, shown to the approver and bound.

An urgent fix must be able to ship without unrelated features that sit on staging, and nothing may
ride along unnoticed. No new approval syntax is introduced. The scope is *derived* from GitHub:

  0. commits that belong to the release PR itself (a direct candidate PR to main, the governed
     `candidate_sha` route) are covered by that PR itself (its own required checks, and later the Gate C/D approval of the manifest);
  1. every other commit in base..source is listed by the compare API (bounded);
  2. each commit is mapped to the merged PR(s) that introduced it (commits/{sha}/pulls) and must be
     an actual commit (or the merge commit) of that PR;
  3. each member PR must be merged from this repository and have every required check of the
     repository's rulesets (PR-QA and Architecture Governance) succeed, by github-actions, on its
     exact merged head (the same gate staging promotion already enforces);
  4. every file changed between base and source must be a file changed by a member PR;
  5. the release PR itself must be the exact candidate (head = source, base = main) with its
     required checks green on that exact head.
The human approval is not duplicated here: it is the existing Gate C/D approval over the manifest
digest, which now contains the identity of this derived scope.
The result (members, their heads, commits, files) is returned as a record.
release_identity hashes it into the identity stored in the manifest, so the existing Gate D receipt
(which binds the manifest digest) binds the exact scope; release_summary prints it in the approval
package. Any change to the candidate changes `source_sha` or a member head and so the identity.
Bundling is therefore never silent: unrelated approved work in the candidate appears in the scope the
approver sees, while unapproved work or an unexplained commit (for example a revert) is refused.

This module adds no approval mechanism and replaces no Gate C/D control.
"""

from __future__ import annotations

import re

from execution_gate import REPOSITORY

MAX_COMMITS = 300
REQUIRED_CHECKS = ("pr-qa / Pull Request Quality Assurance", "Architecture Governance")


def candidate_commits(api, base, source):
    shas, total = [], None
    for page in range(1, 4):
        data = api(f"repos/{REPOSITORY}/compare/{base}...{source}?per_page=100&page={page}")
        rows = data.get("commits") if isinstance(data, dict) else None
        total = data.get("total_commits") if isinstance(data, dict) else None
        if type(total) is not int or not isinstance(rows, list) or total > MAX_COMMITS:
            raise ValueError("Candidate commit list is unavailable or exceeds the bounded read")
        if data.get("status") not in {"ahead", "identical"} or data.get("behind_by") not in (0, None):
            raise ValueError("Candidate is not a descendant of its base")
        shas += [row.get("sha") for row in rows]
        if len(shas) >= total:
            break
    if len(shas) != total or any(not isinstance(s, str) or re.fullmatch(r"[0-9a-f]{40}", s) is None for s in shas):
        raise ValueError("Candidate commit list is malformed")
    return shas


def required_checks_pass(api, sha):
    """Every required check of the repository's main/staging rulesets succeeded on exactly this head."""
    runs = api(f"repos/{REPOSITORY}/commits/{sha}/check-runs?per_page=100")
    rows = runs.get("check_runs", []) if isinstance(runs, dict) else []
    for name in REQUIRED_CHECKS:
        named = [r for r in rows if r.get("name") == name and r.get("app", {}).get("slug") == "github-actions"]
        done = [r for r in named if r.get("status") == "completed"]
        latest = max(done, key=lambda r: (r.get("completed_at") or "", r.get("id") or 0), default=None)
        if latest is None or latest.get("conclusion") != "success" or len(done) != len(named) and any(
            (r.get("started_at") or "") > (latest.get("completed_at") or "") for r in named if r not in done
        ):
            raise ValueError(f"Required check '{name}' did not succeed on exact head {sha[:12]}")


SHA = re.compile(r"[0-9a-f]{40}")


def verify_scope_baseline(manifest, *, api):
    """Return the verified evidence baseline for a release whose own PR carries no change, else None.

    A promotion can be a verified identical-tree merge whose reviewed change reached main earlier, so
    base..source is empty. The scope is then derived from an explicit baseline instead: the exact commit
    that is live in production. The baseline is bound into the manifest (and so the identity and the
    owner receipt). It must be a strict ancestor of both the PR base and the protected main that
    executes the run. A baseline that is missing, equal to the source, diverged or ahead is refused.
    """
    baseline = manifest.get("scope_baseline_sha")
    if baseline is None:
        return None
    source, base, caller = manifest["application"]["source_sha"], manifest["base_sha"], manifest.get("caller_sha")
    if not all(isinstance(v, str) and SHA.fullmatch(v) for v in (baseline, source, base, caller or "")):
        raise ValueError("Scope baseline must be an exact commit")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", str(manifest.get("scope_baseline_api_digest"))):
        raise ValueError("Scope baseline must name the exact production API image digest")
    if baseline in {source, base}:
        raise ValueError("Scope baseline must precede the release base")
    for tip in (base, caller):
        data = api(f"repos/{REPOSITORY}/compare/{baseline}...{tip}?per_page=1")
        if (
            not isinstance(data, dict)
            or data.get("status") != "ahead"
            or data.get("behind_by") not in (0, None)
            or data.get("merge_base_commit", {}).get("sha") != baseline
        ):
            raise ValueError("Scope baseline is not a strict ancestor of the release base and protected main")
    return baseline


def verify_candidate_scope(manifest, *, api):
    """Derive and verify the candidate scope; return the record to be bound. Raise on anything unexplained."""
    number, source, base = manifest["promotion_pr"], manifest["application"]["source_sha"], manifest["base_sha"]
    baseline = verify_scope_baseline(manifest, api=api)
    start = baseline or base
    release = api(f"repos/{REPOSITORY}/pulls/{number}")
    if (
        release.get("head", {}).get("sha") != source
        or release.get("base", {}).get("ref") != "main"
        or release.get("head", {}).get("repo", {}).get("full_name") != REPOSITORY
    ):
        raise ValueError("Release PR is not the exact candidate")
    required_checks_pass(api, source)
    own = {c.get("sha") for c in _commits(api, number)}
    found: dict[int, set[str]] = {}
    own_commits: set[str] = set()
    for sha in candidate_commits(api, start, source):
        owners = api(f"repos/{REPOSITORY}/commits/{sha}/pulls")
        merged = [
            row for row in owners if isinstance(row, dict) and row.get("merged_at") and row.get("number") != number
        ] if isinstance(owners, list) else []
        if merged:
            for row in merged:
                found.setdefault(row["number"], set()).add(sha)
        elif sha in own:
            own_commits.add(sha)  # only the release PR itself introduces it
        else:
            raise ValueError("A candidate commit is not explained by an approved, merged PR")
    members, member_files = [], set()
    for pr, shas in sorted(found.items()):
        record = verify_scope_member(api, pr, shas)
        member_files |= set(record["files"])
        members.append(record)
    own_files = _files(api, number) if own_commits else set()
    files = candidate_files(api, start, source)
    if baseline is not None and not files:
        raise ValueError("Baseline scope derived no changed files")
    if files - member_files - own_files:
        raise ValueError("Candidate changes files that no approved member PR changed")
    record = {
        "release_pr": number, "base_sha": base, "source_sha": source,
        "own_commits": sorted(own_commits), "members": members, "files": sorted(files),
    }
    if baseline is not None:
        record["baseline_api_digest"] = manifest["scope_baseline_api_digest"]
        record["baseline_sha"] = baseline  # absent otherwise, so existing release identities are unchanged
    return record


def _commits(api, number):
    rows = []
    for page in range(1, 4):
        part = api(f"repos/{REPOSITORY}/pulls/{number}/commits?per_page=100&page={page}")
        if not isinstance(part, list):
            raise ValueError("PR commit list is unavailable")
        rows += part
        if len(part) < 100:
            return rows
    raise ValueError("PR commit list exceeds the bounded read")


def _files(api, number):
    names = set()
    for page in range(1, 11):
        rows = api(f"repos/{REPOSITORY}/pulls/{number}/files?per_page=100&page={page}")
        if not isinstance(rows, list):
            raise ValueError("Release PR file evidence is unavailable")
        for row in rows:
            names.add(row.get("filename"))
            if row.get("previous_filename"):
                names.add(row["previous_filename"])
        if len(rows) < 100:
            return names
    raise ValueError("Release PR file evidence exceeds bounded read")


def candidate_files(api, base, source):
    data = api(f"repos/{REPOSITORY}/compare/{base}...{source}?per_page=100")
    rows = data.get("files") if isinstance(data, dict) else None
    if not isinstance(rows, list) or len(rows) >= 300:
        raise ValueError("Candidate file list is unavailable or exceeds the bounded read")
    names = set()
    for row in rows:
        names.add(row.get("filename"))
        if row.get("previous_filename"):
            names.add(row["previous_filename"])
    return names


def verify_scope_member(api, number, shas):
    """Check one member PR; return its record (head, commits, files)."""
    pr = api(f"repos/{REPOSITORY}/pulls/{number}")
    head = pr.get("head", {})
    if not pr.get("merged_at") or head.get("repo", {}).get("full_name") != REPOSITORY:
        raise ValueError("Candidate member PR is not merged from this repository")
    required_checks_pass(api, head["sha"])
    own = {c.get("sha") for c in _commits(api, number)}
    own.add(pr.get("merge_commit_sha"))
    if not set(shas) <= own:
        raise ValueError("A candidate commit is not an actual commit of its member PR")
    files = set()
    for page in range(1, 11):
        rows = api(f"repos/{REPOSITORY}/pulls/{number}/files?per_page=100&page={page}")
        if not isinstance(rows, list):
            raise ValueError("Member PR file evidence is unavailable")
        for row in rows:
            files.add(row.get("filename"))
            if row.get("previous_filename"):
                files.add(row["previous_filename"])
        if len(rows) < 100:
            return {"pr": number, "head_sha": head["sha"],
                    "commits": sorted(shas), "files": sorted(files)}
    raise ValueError("Member PR file evidence exceeds bounded read")
