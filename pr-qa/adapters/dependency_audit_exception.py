"""Fail-closed, time-limited acceptance of recorded dependency advisories for one exact PR.

The regular Composer audit and Trivy scan always run first. An exception turns
their failure into a visible warning only when every recorded boundary still
holds: repository, PR number, base branch, exact head, dependency files pinned
by digest (lock files also unchanged by the PR), expiry, approval fields and evidence digest. Every observed finding must
already be recorded. A new advisory, a new vulnerable file or any secret
finding keeps the gate failing. Production is never in scope: the record must
name a non-production base branch and declare ``production_excluded``.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .base import CheckResult, CommandOutcome, PRContext, warning

EXCEPTION_DIRECTORY = Path(__file__).resolve().parents[2] / "policy/exceptions"
EXCEPTION_FILES = {
    ("Synergie-ITCI/LoginSSO", 18): EXCEPTION_DIRECTORY / "loginsso-pr18-dependency-audit.json",
}
MAX_WINDOW = timedelta(days=120)
PRODUCTION_BRANCHES = {"main", "master", "production"}
REQUIRED_TEXT_FIELDS = (
    "approver",
    "approval_reference",
    "reason",
    "residual_risk",
    "remediation_owner",
    "remediation",
)
TRIVY_COMMAND = ["trivy", "fs", "--severity", "HIGH,CRITICAL", "--format", "json", "."]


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


def _approved_manifest(ctx: PRContext) -> dict[str, Any] | None:
    """Return the record when the PR, head, files and time window all match."""
    event_pr = ctx.event.get("pull_request") or {}
    repository = (ctx.event.get("repository") or {}).get("full_name")
    number = event_pr.get("number")
    if type(number) is not int or not isinstance(repository, str):
        return None
    exception_file = EXCEPTION_FILES.get((repository, number))
    if exception_file is None or not exception_file.is_file():
        return None
    manifest = json.loads(exception_file.read_text(encoding="utf-8"))
    if manifest.get("repository") != repository or manifest.get("pr") != number:
        return None
    if manifest.get("production_excluded") is not True:
        return None
    base_ref = manifest.get("base_ref")
    if not isinstance(base_ref, str) or base_ref.lower() in PRODUCTION_BRANCHES:
        return None
    if (event_pr.get("base") or {}).get("ref") != base_ref:
        return None
    if not all(isinstance(manifest.get(field), str) and manifest[field].strip() for field in REQUIRED_TEXT_FIELDS):
        return None
    issued = _timestamp(manifest.get("issued_at"))
    expires = _timestamp(manifest.get("expires_at"))
    deadline = _timestamp(manifest.get("remediation_deadline"))
    now = _now()
    if not issued <= now < expires or expires - issued > MAX_WINDOW or deadline > expires:
        return None
    evidence = exception_file.parent / manifest["evidence_file"]
    if not evidence.is_file() or _digest(evidence) != manifest["evidence_sha256"]:
        return None
    head = (event_pr.get("head") or {}).get("sha")
    if head != manifest.get("head_sha"):
        return None
    actual_head = ctx.run(["git", "rev-parse", "HEAD"], cwd=ctx.repo)
    if not actual_head.ok or actual_head.stdout.strip() != head:
        return None
    dependency_digests = manifest["dependency_sha256"]
    if not isinstance(dependency_digests, dict) or not dependency_digests:
        return None
    unchanged = manifest["unchanged_in_pr"]
    if not isinstance(unchanged, list) or not unchanged or not set(unchanged) <= set(dependency_digests):
        return None
    if set(unchanged).intersection(ctx.changed_files):
        return None
    if any(_digest(ctx.repo / name) != digest for name, digest in dependency_digests.items()):
        return None
    return manifest


def _write_result(ctx: PRContext, name: str, manifest: dict[str, Any], scanner: str, observed: list[Any]) -> str:
    result = {
        "decision": "time-limited exception; dependencies remain vulnerable",
        "scanner": scanner,
        "repository": manifest["repository"],
        "pr": manifest["pr"],
        "base_ref": manifest["base_ref"],
        "head_sha": manifest["head_sha"],
        "approver": manifest["approver"],
        "approval_reference": manifest["approval_reference"],
        "remediation_owner": manifest["remediation_owner"],
        "remediation_deadline": manifest["remediation_deadline"],
        "expires_at": manifest["expires_at"],
        "production_excluded": True,
        "findings": observed,
    }
    output = ctx.repo / "pr-qa-results" / name
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return f"pr-qa-results/{name}"


def _composer_findings(report: dict[str, Any]) -> list[dict[str, str]]:
    advisories = report.get("advisories")
    if isinstance(advisories, list) and not advisories:
        advisories = {}
    if not isinstance(advisories, dict):
        raise ValueError("invalid composer audit report")
    if report.get("abandoned") not in (None, [], {}):
        raise ValueError("abandoned packages are not covered")
    findings = []
    for package, entries in advisories.items():
        items = entries.values() if isinstance(entries, dict) else entries
        for advisory in items:
            identifier = advisory["advisoryId"]
            if not isinstance(identifier, str) or not identifier:
                raise ValueError("invalid advisory identity")
            findings.append({"package": package, "id": identifier})
    return sorted(findings, key=lambda item: (item["package"], item["id"]))


def evaluate_composer_audit_exception(ctx: PRContext, root: Path, original: CommandOutcome) -> CheckResult | None:
    """None means the original Composer audit failure remains blocking."""
    if original.ok or original.skipped or original.timed_out:
        return None
    try:
        manifest = _approved_manifest(ctx)
        if manifest is None or ctx.rel(root) != manifest["composer_root"]:
            return None
        observed = _composer_findings(json.loads(original.stdout))
        approved = {(item["package"], item["id"]) for item in manifest["composer_advisories"]}
        if not observed or not {(item["package"], item["id"]) for item in observed} <= approved:
            return None
        report = _write_result(ctx, "dependency-exception-composer.json", manifest, "composer audit", observed)
        return warning(
            "Dependencies", "PHP/Laravel",
            f"{ctx.rel(root)}: Composer audit failed; {len(observed)} recorded advisories accepted for PR #{manifest['pr']} into "
            f"{manifest['base_ref']} only, until {manifest['expires_at']}. Not valid for production. Residual risk remains.",
            [f"Report: {report}; approver: {manifest['approver']}; remediation owner: {manifest['remediation_owner']}; "
             f"remediation deadline: {manifest['remediation_deadline']}"],
        )
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None


def _trivy_findings(report: dict[str, Any]) -> list[dict[str, str]]:
    findings = []
    for result in report.get("Results") or []:
        if result.get("Secrets") or result.get("Misconfigurations") or result.get("Licenses"):
            raise ValueError("only vulnerability findings can be covered")
        target = result["Target"]
        for vulnerability in result.get("Vulnerabilities") or []:
            findings.append({
                "target": target,
                "package": vulnerability["PkgName"],
                "id": vulnerability["VulnerabilityID"],
            })
    return sorted(findings, key=lambda item: (item["target"], item["package"], item["id"]))


def evaluate_trivy_exception(ctx: PRContext, original: CommandOutcome) -> CheckResult | None:
    """None means the original Trivy failure remains blocking."""
    if original.ok or original.skipped or original.timed_out:
        return None
    try:
        manifest = _approved_manifest(ctx)
        if manifest is None:
            return None
        scan = ctx.run(TRIVY_COMMAND, cwd=ctx.repo)
        if not scan.ok or scan.skipped:
            return None
        observed = _trivy_findings(json.loads(scan.stdout))
        approved = {(item["target"], item["package"], item["id"]) for item in manifest["trivy_findings"]}
        if not observed or not {(item["target"], item["package"], item["id"]) for item in observed} <= approved:
            return None
        report = _write_result(ctx, "dependency-exception-trivy.json", manifest, "trivy fs", observed)
        return warning(
            "Dependencies", "Docker",
            f"Trivy found high or critical vulnerabilities; {len(observed)} recorded findings accepted for PR #{manifest['pr']} into "
            f"{manifest['base_ref']} only, until {manifest['expires_at']}. Not valid for production. Residual risk remains.",
            [f"Report: {report}; approver: {manifest['approver']}; remediation owner: {manifest['remediation_owner']}; "
             f"remediation deadline: {manifest['remediation_deadline']}"],
        )
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None
