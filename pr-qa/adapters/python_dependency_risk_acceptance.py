"""Fail-closed, time-limited acceptance of one recorded Python advisory for one repository.

``pip-audit`` always runs first and stays mandatory. Its failure becomes a visible warning
only when every vulnerability it reports is covered by an active record under
``policy/exceptions/python-advisory-*.json``. A record is bound to the exact repository,
package, affected installed version(s) and advisory identifier, not to any pull request, so
one reviewed record covers every PR of that repository until it expires.

A record applies only when all of these hold:

* its repository and the PR's base branch match (production branches only with an explicit
  production approval reference);
* the issue/expiry window is current and at most 30 days, and remediation is due by expiry;
* the approver is the sole authorised approver, with an approval reference and the required
  text fields, and the reachability evidence file matches its recorded digest;
* the installed package version is one of the recorded affected versions, and the advisory
  lists no fixed version (once any fix exists, remediation is required, not acceptance);
* the repository still passes the record's reachability guard (no source reaches the
  vulnerable functionality), so a change that starts to use it ends the acceptance.

Any finding no record covers, any malformed, expired, mismatched or unsupported record, and
any scanner output that cannot be read keep the original failure blocking.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .base import CheckResult, CommandOutcome, PRContext, warning

POLICY_DIRECTORY = Path(__file__).resolve().parents[2] / "policy/exceptions"
RECORD_GLOB = "python-advisory-*.json"
SCHEMA = "python-dependency-risk-acceptance/v1"
APPROVER = "SaurabhVermaIN"
MAX_WINDOW = timedelta(days=30)
PRODUCTION_BRANCHES = {"main", "master", "production"}
REQUIRED_TEXT_FIELDS = (
    "approval_reference",
    "reason",
    "residual_risk",
    "remediation_owner",
    "remediation",
)
AUDIT_COMMAND = ["pip-audit", "--format", "json", "--progress-spinner", "off"]
# Only paths PR-QA itself owns are skipped: the central framework checkouts (PR-QA rejects any
# consumer file under the first two), its technical baseline copy, git metadata and generated
# results. Nothing else is skipped, so Python under vendor/, build/, dist/, env/, virtualenvs or
# node_modules is still scanned and cannot hide consumer code.
SKIPPED_DIRECTORIES = frozenset({
    ".git", ".pr-qa-framework", ".pr-qa-release-resolver", ".pr-qa-technical-baseline", "pr-qa-results",
})
MAX_SCANNED_BYTES = 2_000_000


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _timestamp(value: Any) -> datetime:
    if not isinstance(value, str):
        raise ValueError("invalid timestamp")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp without timezone")
    return parsed


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _normalise(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _text_list(value: Any) -> list[str]:
    if not isinstance(value, list) or not value or not all(isinstance(item, str) and item.strip() for item in value):
        raise ValueError("expected a non-empty list of strings")
    return value


def valid_record(record: Any, directory: Path, now: datetime) -> dict[str, Any] | None:
    """The record when it is complete and current, otherwise None (fail closed)."""
    try:
        if not isinstance(record, dict) or record.get("schema") != SCHEMA:
            return None
        if record.get("approver") != APPROVER:
            return None
        if not all(isinstance(record.get(field), str) and record[field].strip() for field in REQUIRED_TEXT_FIELDS):
            return None
        for field in ("repository", "package", "advisory_id"):
            if not isinstance(record.get(field), str) or not record[field].strip():
                return None
        _text_list(record["affected_versions"])
        base_refs = _text_list(record["base_refs"])
        reaches_production = any(ref.lower() in PRODUCTION_BRANCHES for ref in base_refs)
        if reaches_production and not (
            isinstance(record.get("production_approval_reference"), str)
            and record["production_approval_reference"].strip()
        ):
            return None
        if not reaches_production and record.get("production_excluded") is not True:
            return None
        issued = _timestamp(record["issued_at"])
        expires = _timestamp(record["expires_at"])
        deadline = _timestamp(record["remediation_deadline"])
        if not issued <= now < expires or expires - issued > MAX_WINDOW or deadline > expires:
            return None
        evidence = directory / record["evidence_file"]
        if not evidence.is_file() or _digest(evidence) != record["evidence_sha256"]:
            return None
        guard = record["reachability_guard"]
        _text_list(guard["forbidden_patterns"])
        for pattern in guard["forbidden_patterns"]:
            re.compile(pattern)
        watch = record["patch_watch"]
        if watch.get("index") != "pypi" or _normalise(watch.get("package", "")) != _normalise(record["package"]):
            return None
        return record
    except (KeyError, TypeError, ValueError, OSError, re.error):
        return None


def load_records(directory: Path = POLICY_DIRECTORY, now: datetime | None = None) -> list[dict[str, Any]]:
    current = now or _now()
    records = []
    for path in sorted(directory.glob(RECORD_GLOB)):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        record = valid_record(raw, directory, current)
        if record is not None:
            records.append(record)
    return records


def _findings(report: dict[str, Any]) -> list[dict[str, Any]]:
    dependencies = report.get("dependencies")
    if not isinstance(dependencies, list):
        raise ValueError("invalid pip-audit report")
    found = []
    for dependency in dependencies:
        for vulnerability in dependency.get("vulns") or []:
            identifiers = {vulnerability["id"], *(vulnerability.get("aliases") or [])}
            if not all(isinstance(item, str) and item for item in identifiers):
                raise ValueError("invalid advisory identity")
            found.append({
                "package": _normalise(dependency["name"]),
                "version": dependency["version"],
                "ids": sorted(identifiers),
                "id": vulnerability["id"],
                "fix_versions": list(vulnerability.get("fix_versions") or []),
            })
    return sorted(found, key=lambda item: (item["package"], item["version"], item["id"]))


def _covers(record: dict[str, Any], finding: dict[str, Any]) -> bool:
    return (
        _normalise(record["package"]) == finding["package"]
        and finding["version"] in record["affected_versions"]
        and record["advisory_id"] in finding["ids"]
        and not finding["fix_versions"]
    )


def reachability_hits(root: Path, record: dict[str, Any]) -> list[str]:
    """Source lines that match the record's forbidden patterns (empty means still unreachable)."""
    patterns = [re.compile(pattern) for pattern in record["reachability_guard"]["forbidden_patterns"]]
    hits: list[str] = []
    for directory, names, files in os.walk(root):
        names[:] = sorted(name for name in names if name not in SKIPPED_DIRECTORIES)
        for file in sorted(files):
            if not file.endswith(".py"):
                continue
            path = Path(directory) / file
            relative = path.relative_to(root)
            try:
                if path.stat().st_size > MAX_SCANNED_BYTES:
                    hits.append(f"{relative}: file too large to verify")
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                hits.append(f"{relative}: unreadable")
                continue
            for number, line in enumerate(text.splitlines(), 1):
                if any(pattern.search(line) for pattern in patterns):
                    hits.append(f"{relative}:{number}")
    return hits


def evaluate_python_audit_acceptance(
    ctx: PRContext,
    root: Path,
    original: CommandOutcome,
    *,
    directory: Path = POLICY_DIRECTORY,
    command: list[str] | None = None,
) -> CheckResult | None:
    """None means the original pip-audit failure remains blocking."""
    if original.ok or original.skipped or original.timed_out:
        return None
    try:
        repository = (ctx.event.get("repository") or {}).get("full_name")
        base_ref = ((ctx.event.get("pull_request") or {}).get("base") or {}).get("ref")
        if not isinstance(repository, str) or not isinstance(base_ref, str):
            return None
        records = [
            record for record in load_records(directory, _now())
            if record["repository"] == repository and base_ref in record["base_refs"]
        ]
        if not records:
            return None
        scan = ctx.run(command or AUDIT_COMMAND, cwd=root)
        # pip-audit exits 1 when it reports vulnerabilities; the report is still complete.
        if scan.skipped or scan.timed_out or not scan.stdout.strip():
            return None
        observed = _findings(json.loads(scan.stdout))
        if not observed:
            return None
        used: dict[str, dict[str, Any]] = {}
        for finding in observed:
            match = next((record for record in records if _covers(record, finding)), None)
            if match is None:
                return None
            used[match["advisory_id"]] = match
        for record in used.values():
            if reachability_hits(ctx.repo, record):
                return None
        # Never inside pr-qa-results/: that folder is uploaded as the final QA archive, and the
        # production executor accepts only the four reviewed report files there.
        report = ctx.repo / "pr-qa-evidence" / "dependency-exception-python.json"
        report.parent.mkdir(exist_ok=True)
        evidence = {
            "decision": "time-limited acceptance; dependencies remain vulnerable",
            "scanner": "pip-audit",
            "repository": repository,
            "base_ref": base_ref,
            "accepted": [
                {key: record[key] for key in (
                    "package", "advisory_id", "affected_versions", "approver", "approval_reference",
                    "remediation_owner", "remediation_deadline", "expires_at",
                )} for record in used.values()
            ],
            "findings": observed,
        }
        report.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
        # The final QA archive carries only the reviewed report files, so the same audit
        # evidence and its digest are preserved inside pr-quality-report.json as well.
        compact = json.dumps(evidence, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(compact.encode("utf-8")).hexdigest()
        first = next(iter(used.values()))
        return warning(
            "Dependencies", "Python",
            f"{ctx.rel(root)}: pip-audit failed; {len(observed)} recorded advisory finding(s) accepted for {repository} "
            f"into {base_ref} only, until {min(r['expires_at'] for r in used.values())}. Residual risk remains; "
            "remediate as soon as a fixed release exists.",
            [f"Evidence record sha256: {digest}", f"Evidence record: {compact}",
             f"Evidence file (local to this run, not part of the QA archive): pr-qa-evidence/dependency-exception-python.json; approver: {first['approver']}; "
             f"remediation owner: {first['remediation_owner']}; "
             f"remediation deadline: {min(r['remediation_deadline'] for r in used.values())}"],
        )
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None
