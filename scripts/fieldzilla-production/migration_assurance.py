"""Fail-closed equivalent evidence for one compatible, non-destructive migration.

R2 remains the default. A central protected PR may add an exact evidence record to
the immutable executor release; the same row must still exist on protected main.
The row binds the migration and both running images, identifies retained evidence,
and records independent review of each operational risk. This module never turns a
local PostgreSQL run into an R2 run or infers a pass from a missing measurement.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from pathlib import Path

CENTRAL = "Synergie-ITCI/.github"
POLICY_PATH = "policy/compatible-migration-assurance.json"
POLICY_ROOT = Path(__file__).resolve().parents[2]
POLICY_FILE = POLICY_ROOT / POLICY_PATH
ROUTE = "equivalent-postgres"
SHA40 = re.compile(r"[0-9a-f]{40}")
SHA64 = re.compile(r"[0-9a-f]{64}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
REQUIRED_CHECKS = (
    "real_postgres_migration_and_contention",
    "non_destructive_schema_and_exact_ledger",
    "bounded_lock_and_statement_timeout",
    "old_and_new_api_schema_compatibility",
    "worker_continuity_and_reporting_regression",
    "recovery_on_upgraded_schema_without_downgrade",
    "staging_acceptance_and_tenant_isolation",
)
RECORD_KEYS = {
    "repository", "promotion_pr", "release_head_sha", "migration_path", "migration_blob_sha",
    "revision", "before", "after", "running_api_digest", "worker_digest",
    "source_manifest_path", "source_manifest_sha256", "runtime_manifest_path", "runtime_manifest_sha256", "staging_evidence_sha256",
    "postgres_version", "wrapper_sha256", "checks", "residual_risks", "review_pr",
}


class AssuranceRefused(ValueError):
    pass


def need(ok: bool, reason: str) -> None:
    if not ok:
        raise AssuranceRefused(reason)


def canonical(row: dict) -> bytes:
    return (json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n").encode()


def record_hash(row: dict) -> str:
    return hashlib.sha256(canonical(row)).hexdigest()


def validate_record(row: dict) -> None:
    need(isinstance(row, dict) and set(row) == RECORD_KEYS, "Equivalent-evidence record has missing or unknown fields")
    need(row["repository"] == "Synergie-ITCI/programme-management-platform"
         and type(row["promotion_pr"]) is int and row["promotion_pr"] > 0,
         "Equivalent-evidence scope is not an exact product PR")
    need(bool(SHA40.fullmatch(str(row["release_head_sha"]))) and bool(SHA40.fullmatch(str(row["migration_blob_sha"]))),
         "Equivalent-evidence source SHA is invalid")
    need(isinstance(row["migration_path"], str) and re.fullmatch(r"apps/api/alembic/versions/[A-Za-z0-9_]+\.py", row["migration_path"]) is not None,
         "Equivalent-evidence migration path is invalid")
    need(isinstance(row["revision"], str) and re.fullmatch(r"[0-9]{8}_[0-9]{4}", row["revision"]) is not None,
         "Equivalent-evidence revision is invalid")
    for key in ("before", "after"):
        value = row[key]
        need(isinstance(value, list) and value and value == sorted(set(value))
             and all(isinstance(v, str) and re.fullmatch(r"[0-9]{8}_[0-9]{4}", v) for v in value),
             "Equivalent-evidence ledger is invalid")
    need(row["revision"] in row["after"] and row["revision"] not in row["before"]
         and len(row["before"]) == len(row["after"]), "Equivalent-evidence ledger transition is invalid")
    for key in ("running_api_digest", "worker_digest"):
        need(bool(DIGEST.fullmatch(str(row[key]))), "Equivalent-evidence running image digest is invalid")
    for key in ("source_manifest_sha256", "runtime_manifest_sha256", "staging_evidence_sha256", "wrapper_sha256"):
        need(bool(SHA64.fullmatch(str(row[key]))), "Equivalent-evidence hash is invalid: " + key)
    for key in ("source_manifest_path", "runtime_manifest_path"):
        need(isinstance(row[key], str) and re.fullmatch(r"docs/[a-z0-9-]+/[a-z0-9-]+\.sha256", row[key]) is not None,
             "Equivalent-evidence manifest path is outside the reviewed documents")
    need(row["source_manifest_path"] != row["runtime_manifest_path"], "The two manifests must be distinct")
    need(isinstance(row["postgres_version"], str) and re.fullmatch(r"[1-9][0-9]*\.[0-9]+", row["postgres_version"]) is not None,
         "Equivalent-evidence PostgreSQL version is invalid")
    need(isinstance(row["checks"], dict) and set(row["checks"]) == set(REQUIRED_CHECKS)
         and all(value is True for value in row["checks"].values()),
         "A required equivalent-evidence check is absent, uncertain or failed; R2 remains required")
    need(row["residual_risks"] == [], "Unresolved operational risk requires R2")
    need(type(row["review_pr"]) is int and row["review_pr"] > 0,
         "Equivalent-evidence review PR identity is invalid")


def bundled_rows() -> list[dict]:
    try:
        rows = json.loads(POLICY_FILE.read_text())
    except (OSError, ValueError):
        raise AssuranceRefused("Bundled equivalent-evidence policy is unavailable") from None
    need(isinstance(rows, list) and len(rows) <= 100, "Equivalent-evidence policy is invalid or too large")
    hashes, bindings = [], []
    for row in rows:
        validate_record(row)
        for field, path_field in (("source_manifest_sha256", "source_manifest_path"),
                                  ("runtime_manifest_sha256", "runtime_manifest_path")):
            path = POLICY_ROOT / row[path_field]
            try:
                actual = hashlib.sha256(path.read_bytes()).hexdigest()
            except OSError:
                actual = None
            need(actual == row[field], "The bundled PostgreSQL manifest differs from the reviewed evidence")
        hashes.append(record_hash(row))
        bindings.append((row["repository"], row["promotion_pr"], row["release_head_sha"], row["migration_path"]))
    need(len(hashes) == len(set(hashes)) and len(bindings) == len(set(bindings)),
         "Duplicate or conflicting equivalent-evidence records")
    return rows


def record_for(evidence: dict, *, rows: list[dict] | None = None) -> dict:
    need(isinstance(evidence, dict) and evidence.get("rehearsal_tier") == ROUTE,
         "The evidence does not select equivalent PostgreSQL assurance")
    wanted = evidence.get("assurance_record_sha256")
    need(isinstance(wanted, str) and SHA64.fullmatch(wanted) is not None,
         "The equivalent-evidence record hash is absent")
    pool = bundled_rows() if rows is None else rows
    matches = [row for row in pool if record_hash(row) == wanted]
    need(len(matches) == 1, "No unique reviewed equivalent-evidence record is bundled; R2 remains required")
    row = matches[0]
    validate_record(row)
    need(row["migration_path"] == evidence.get("migration_path")
         and row["migration_blob_sha"] == evidence.get("migration_blob_sha")
         and row["revision"] == evidence.get("revision")
         and row["before"] == evidence.get("database_revisions_before")
         and row["after"] == evidence.get("database_revisions_after"),
         "Equivalent-evidence record differs from the exact migration or ledger")
    return row


def verify_live_review(row: dict, api) -> None:
    """Require protected policy, exact-head CI and the owner's bound AI-review acceptance."""
    def policy_at(ref: str) -> list:
        content = api(f"repos/{CENTRAL}/contents/{POLICY_PATH}?ref={ref}")
        need(isinstance(content, dict) and content.get("type") == "file" and content.get("encoding") == "base64"
             and isinstance(content.get("content"), str) and len(content["content"]) < 250_000,
             "Equivalent-evidence policy is unavailable")
        try:
            value = json.loads(base64.b64decode(content["content"].replace("\n", ""), validate=True))
        except (ValueError, TypeError, binascii.Error):
            raise AssuranceRefused("Equivalent-evidence policy is unreadable") from None
        need(isinstance(value, list), "Equivalent-evidence policy is not a list")
        return value

    main = (api(f"repos/{CENTRAL}/git/ref/heads/main") or {}).get("object", {}).get("sha")
    need(isinstance(main, str) and SHA40.fullmatch(main) is not None, "Central main is unavailable")
    need([item for item in policy_at(main) if item == row] == [row],
         "Equivalent-evidence record was removed, changed or duplicated on central main")
    pr = api(f"repos/{CENTRAL}/pulls/{row['review_pr']}")
    need(isinstance(pr, dict) and pr.get("merged") is True and pr.get("state") == "closed"
         and pr.get("base", {}).get("ref") == "main"
         and isinstance(pr.get("head", {}).get("sha"), str)
         and SHA40.fullmatch(pr["head"]["sha"]) is not None
         and isinstance(pr.get("merge_commit_sha"), str)
         and SHA40.fullmatch(pr["merge_commit_sha"]) is not None,
         "Equivalent-evidence central review PR is not merged to main")
    compare = api(f"repos/{CENTRAL}/compare/{pr['merge_commit_sha']}...main")
    need(isinstance(compare, dict) and compare.get("status") in ("ahead", "identical")
         and compare.get("behind_by") == 0,
         "Equivalent-evidence review merge is not on central main")
    head = pr["head"]["sha"]
    need([item for item in policy_at(head) if item == row] == [row],
         "The exact reviewed PR head did not contain this evidence record")
    files = api(f"repos/{CENTRAL}/pulls/{row['review_pr']}/files?per_page=100")
    need(isinstance(files, list) and len(files) < 100
         and any(item.get("filename") == POLICY_PATH for item in files),
         "Equivalent-evidence review PR did not contain the policy record")
    checks = api(f"repos/{CENTRAL}/commits/{head}/check-runs?per_page=100")
    need(isinstance(checks, dict) and isinstance(checks.get("check_runs"), list)
         and type(checks.get("total_count")) is int
         and checks["total_count"] == len(checks["check_runs"]) < 100,
         "Exact-head central CI readback is incomplete")
    required = {"pr-qa / Pull Request Quality Assurance", "Architecture Governance"}
    latest = {}
    for check in checks["check_runs"]:
        if isinstance(check, dict) and check.get("name") in required:
            need(type(check.get("id")) is int and check["id"] > 0,
                 "Exact-head central CI identity is invalid")
            previous = latest.get(check["name"])
            if previous is None or check["id"] > previous["id"]:
                latest[check["name"]] = check
    need(set(latest) == required and all(
        check.get("head_sha") == head
        and check.get("status") == "completed"
        and check.get("conclusion") == "success"
        and (check.get("app") or {}).get("slug") == "github-actions"
        for check in latest.values()),
        "Required central CI did not pass at the exact evidence PR head")
    expected_workflows = {
        "pr-qa / Pull Request Quality Assurance": ".github/workflows/pr-qa-self.yml",
        "Architecture Governance": ".github/workflows/architecture-governance.yml",
    }
    for name, check in latest.items():
        details = check.get("details_url")
        match = re.fullmatch(
            r"https://github\.com/Synergie-ITCI/\.github/actions/runs/([1-9][0-9]*)/job/[1-9][0-9]*",
            details if isinstance(details, str) else "",
        )
        need(match is not None, "Central CI run identity is unavailable")
        run = api(f"repos/{CENTRAL}/actions/runs/{match[1]}")
        need(isinstance(run, dict)
             and run.get("path") == expected_workflows[name]
             and run.get("head_sha") == head
             and run.get("event") == "pull_request"
             and run.get("status") == "completed"
             and run.get("conclusion") == "success",
             "Central CI run did not execute the required workflow at the exact head")
    verify_bound_ai_review(row, head, api)


def verify_bound_ai_review(row: dict, head: str, api) -> None:
    """Read the existing GitHub comments; the owner, not the executor, accepts reviewer provenance."""
    root = f"repos/{CENTRAL}"
    issue_url = f"https://api.github.com/{root}/issues/{row['review_pr']}"
    comments = []
    for page in range(1, 11):
        batch = api(f"{root}/issues/{row['review_pr']}/comments?per_page=100&page={page}")
        need(isinstance(batch, list) and len(batch) <= 100, "AI review comments are unavailable")
        comments.extend(batch)
        if len(batch) < 100:
            break
    else:
        raise AssuranceRefused("AI review comment history exceeds bounded readback")

    prefix = f"SYNERGIE AI REVIEW ACCEPTED pr={row['review_pr']} head={head} "
    accepted = [item for item in comments if isinstance(item, dict)
                and isinstance(item.get("body"), str) and item["body"].startswith(prefix)]
    need(len(accepted) == 1, "One exact-head owner AI review acceptance is required")
    owner = accepted[0]
    need((owner.get("user") or {}).get("login") == "SaurabhVermaIN"
         and (owner.get("user") or {}).get("id") == 52234089
         and owner.get("issue_url") == issue_url
         and owner.get("created_at") == owner.get("updated_at"),
         "Owner AI review acceptance identity or edit state differs")
    pattern = (rf"{re.escape(prefix)}implementer=(Codex|Claude) "
               r"reviewer=(Claude|Codex|ChatGPT|Dot) "
               r"session=([A-Za-z0-9-]{8,128}) "
               r"review_comment_id=([1-9][0-9]*) review_sha256=([0-9a-f]{64})")
    match = re.fullmatch(pattern, owner["body"])
    need(match is not None and match[1] != match[2],
         "Independent AI reviewer provenance is absent or self-review")
    reviewer, session, comment_id, digest = match[2], match[3], int(match[4]), match[5]
    reports = [item for item in comments if isinstance(item, dict) and item.get("id") == comment_id]
    need(len(reports) == 1, "Bound independent AI review comment is absent")
    report = reports[0]
    report_prefix = (f"SYNERGIE INDEPENDENT AI REVIEW pr={row['review_pr']} head={head} "
                     f"reviewer={reviewer} session={session} verdict=PASS\n")
    body = report.get("body")
    need(isinstance(body, str) and body.startswith(report_prefix)
         and len(body) > len(report_prefix) + 40
         and hashlib.sha256(body.encode()).hexdigest() == digest
         and (report.get("user") or {}).get("id") == 52234089
         and report.get("issue_url") == issue_url
         and report.get("created_at") == report.get("updated_at")
         and isinstance(report.get("created_at"), str)
         and isinstance(owner.get("created_at"), str)
         and report["created_at"] <= owner["created_at"],
         "Independent AI review body, hash, scope or edit state differs")
