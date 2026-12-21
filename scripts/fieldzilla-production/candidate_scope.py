"""Independent release candidates: the release contains exactly the work that was approved.

An urgent fix must be able to ship without unrelated features that sit on staging, and an
unrelated feature must not ride along unnoticed. The release PR (base = main) is the unit.
The scope is *derived*, never supplied by the caller:

  1. every commit in base..source is listed by the GitHub compare API (bounded);
  2. each commit is mapped to the merged PR(s) that introduced it (commits/{sha}/pulls);
  3. each such PR must be merged, in this repository, and carry an APPROVED review by the
     sole approver on its exact merged head, with its own required QA check green;
  4. the set of PRs found must equal the scope the approver declared. The declaration is a
     `Candidate-Scope: #A, #B` line in the body of the approver's own submitted APPROVED
     review of the release PR at its exact head (a submitted review cannot be edited), not
     in the editable PR description. Any commit not explained by an approved PR, or any
     extra/missing PR, rejects the candidate;
  5. every commit must be an actual commit of its member PR (or its merge commit), and every
     file changed between base and source must be a file changed by a member PR (candidate
     tree content), so nothing is smuggled in by a hand-made merge or squash.

A change to the candidate changes `source_sha`, which invalidates every exact-head approval
and the Gate D receipt (they bind that sha), so approval cannot survive an edit. Migrations
inside the candidate are checked by migration_release (chain must be exactly derived), so an
unapproved migration cannot appear. Reintegration is `git merge main` into staging
(no history rewrite), which keeps every PR, review and QA artifact addressable.

This module adds no approval mechanism: it only refuses candidates that contain
work nobody approved. It does not replace Gate C/D, CODEOWNERS or native review.
"""

from __future__ import annotations

import re

from execution_gate import REPOSITORY

APPROVER = {"login": "SaurabhVermaIN", "id": 52234089}
MAX_COMMITS = 300
SCOPE = re.compile(r"(?mi)^Candidate-Scope:[ \t]*(#[1-9][0-9]*(?:[ \t]*,[ \t]*#[1-9][0-9]*)*)[ \t]*$")
QUALITY = "pr-qa / Pull Request Quality Assurance"


def declared_scope(body):
    if not isinstance(body, str):
        raise ValueError("Release PR has no body")
    found = SCOPE.findall(body)
    if len(found) != 1:
        raise ValueError("Release PR must declare exactly one Candidate-Scope line")
    numbers = [int(n) for n in re.findall(r"#([0-9]+)", found[0])]
    if len(set(numbers)) != len(numbers):
        raise ValueError("Candidate-Scope repeats a PR")
    return sorted(numbers)


def candidate_commits(api, base, source):
    data = api(f"repos/{REPOSITORY}/compare/{base}...{source}?per_page=100")
    total = data.get("total_commits") if isinstance(data, dict) else None
    rows = data.get("commits") if isinstance(data, dict) else None
    if type(total) is not int or not isinstance(rows, list) or total > MAX_COMMITS or total != len(rows):
        raise ValueError("Candidate commit list is unavailable or exceeds the bounded read")
    if data.get("status") not in {"ahead", "identical"} or data.get("behind_by") not in (0, None):
        raise ValueError("Candidate is not a descendant of its base")
    shas = [row.get("sha") for row in rows]
    if any(not isinstance(s, str) or re.fullmatch(r"[0-9a-f]{40}", s) is None for s in shas):
        raise ValueError("Candidate commit list is malformed")
    return shas


def approver_review(api, number, head_sha):
    """The approver's latest submitted review on this PR; must approve exactly head_sha."""
    latest = None
    for page in range(1, 6):
        rows = api(f"repos/{REPOSITORY}/pulls/{number}/reviews?per_page=100&page={page}")
        if not isinstance(rows, list):
            raise ValueError("Review evidence is unavailable")
        for review in rows:
            user = review.get("user") or {}
            if (
                user.get("login") == APPROVER["login"]
                and user.get("id") == APPROVER["id"]
                and review.get("state") in {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}
            ):
                latest = review
        if len(rows) < 100:
            break
    if not latest or latest.get("state") != "APPROVED" or latest.get("commit_id") != head_sha:
        raise ValueError("PR lacks the approver's exact-head approval")
    return latest


def verify_candidate_scope(manifest, *, api):
    """Return the sorted PR numbers that make up the candidate; raise on anything unexplained."""
    number, source, base = manifest["promotion_pr"], manifest["application"]["source_sha"], manifest["base_sha"]
    release = api(f"repos/{REPOSITORY}/pulls/{number}")
    if (
        release.get("head", {}).get("sha") != source
        or release.get("base", {}).get("ref") != "main"
        or release.get("head", {}).get("repo", {}).get("full_name") != REPOSITORY
    ):
        raise ValueError("Release PR is not the exact candidate")
    declared = declared_scope(approver_review(api, number, source).get("body"))
    found: dict[int, set[str]] = {}
    commits = candidate_commits(api, base, source)
    for sha in commits:
        owners = api(f"repos/{REPOSITORY}/commits/{sha}/pulls")
        merged = [
            row for row in owners if isinstance(row, dict) and row.get("merged_at") and row.get("number") != number
        ] if isinstance(owners, list) else []
        if not merged:
            raise ValueError("A candidate commit is not explained by an approved, merged PR")
        for row in merged:
            found.setdefault(row["number"], set()).add(sha)
    if sorted(found) != declared:
        raise ValueError("Candidate contents differ from the scope the approver reviewed")
    member_files: set[str] = set()
    for pr, shas in sorted(found.items()):
        member_files |= verify_scope_member(api, pr, shas)
    stray = candidate_files(api, base, source) - member_files
    if stray:
        raise ValueError("Candidate changes files that no approved member PR changed")
    return declared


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
    """Check one member PR; return the files it changed."""
    pr = api(f"repos/{REPOSITORY}/pulls/{number}")
    head = pr.get("head", {})
    if not pr.get("merged_at") or head.get("repo", {}).get("full_name") != REPOSITORY:
        raise ValueError("Candidate member PR is not merged from this repository")
    approver_review(api, number, head.get("sha"))
    runs = api(f"repos/{REPOSITORY}/commits/{head['sha']}/check-runs?per_page=100")
    rows = [r for r in runs.get("check_runs", []) if r.get("name") == QUALITY] if isinstance(runs, dict) else []
    if not rows or any(
        r.get("conclusion") != "success" or r.get("app", {}).get("slug") != "github-actions" for r in rows
    ):
        raise ValueError("Candidate member PR lacks a successful required QA check")
    own = {c.get("sha") for c in api(f"repos/{REPOSITORY}/pulls/{number}/commits?per_page=100")}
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
            return files
    raise ValueError("Member PR file evidence exceeds bounded read")
