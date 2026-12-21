"""Independent release candidates: the release contains exactly the work that was approved.

An urgent fix must be able to ship without unrelated features that sit on staging, and an
unrelated feature must not ride along unnoticed. The release PR (base = main) is the unit.
The scope is *derived*, never supplied by the caller:

  1. every commit in base..source is listed by the GitHub compare API (bounded);
  2. each commit is mapped to the merged PR(s) that introduced it (commits/{sha}/pulls);
  3. each such PR must be merged, in this repository, and carry an APPROVED review by the
     sole approver on its exact merged head, with its own required QA check green;
  4. the set of PRs found must equal the scope the approver reviewed, declared in the
     release PR body as `Candidate-Scope: #A, #B`. Any commit not explained by an approved
     PR, or any extra/missing PR, rejects the candidate.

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
QUALITY = "PR QA / quality"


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
    declared = declared_scope(release.get("body"))
    found: set[int] = set()
    for sha in candidate_commits(api, base, source):
        owners = api(f"repos/{REPOSITORY}/commits/{sha}/pulls")
        merged = [
            row for row in owners if isinstance(row, dict) and row.get("merged_at") and row.get("number") != number
        ] if isinstance(owners, list) else []
        if not merged:
            raise ValueError("A candidate commit is not explained by an approved, merged PR")
        found.update(row["number"] for row in merged)
    if sorted(found) != declared:
        raise ValueError("Candidate contents differ from the scope the approver reviewed")
    for pr in sorted(found):
        verify_scope_member(api, pr)
    return declared


def verify_scope_member(api, number):
    pr = api(f"repos/{REPOSITORY}/pulls/{number}")
    head = pr.get("head", {})
    if not pr.get("merged_at") or head.get("repo", {}).get("full_name") != REPOSITORY:
        raise ValueError("Candidate member PR is not merged from this repository")
    reviews = api(f"repos/{REPOSITORY}/pulls/{number}/reviews?per_page=100")
    latest = {}
    for review in reviews if isinstance(reviews, list) else []:
        user = review.get("user") or {}
        if user.get("login") == APPROVER["login"] and user.get("id") == APPROVER["id"]:
            latest[user["id"]] = review
    final = latest.get(APPROVER["id"])
    if not final or final.get("state") != "APPROVED" or final.get("commit_id") != head.get("sha"):
        raise ValueError("Candidate member PR lacks the approver's exact-head approval")
    runs = api(f"repos/{REPOSITORY}/commits/{head['sha']}/check-runs?per_page=100")
    rows = [r for r in runs.get("check_runs", []) if r.get("name") == QUALITY] if isinstance(runs, dict) else []
    if not rows or any(r.get("conclusion") != "success" for r in rows):
        raise ValueError("Candidate member PR lacks a successful required QA check")
