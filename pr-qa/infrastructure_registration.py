"""Exact-bound, expiring infrastructure registrations from protected central main.

Records live in policy/live-infrastructure-registrations.json. A record grants
only for one repository, pull request, base, head and complete change set, for at
most seven days. Removing it revokes it. Any read or validation failure grants
nothing. A record is not evidence of independent approval: `approved_by` is text
that whoever can merge central main writes.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from baseline_authorization import read_live_central_policy_file

POLICY_PATH = "policy/live-infrastructure-registrations.json"
CONSUMERS = {"Synergie-ITCI/programme-management-platform"}
APPROVERS = {"SaurabhVermaIN"}
MAX_LIFETIME = timedelta(days=7)
KEYS = {
    "repository", "pr_number", "base_ref", "expected_base_sha", "expected_head_sha",
    "issued_at", "expires_after", "approved_by", "paths", "file_sha256", "deleted_paths",
    "required_reviewers", "required_controls", "risk",
}


def _time(value: Any) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Registration time needs a timezone")
    return parsed


def _strings(value: Any) -> bool:
    return (isinstance(value, list) and all(isinstance(v, str) and v for v in value)
            and len(set(value)) == len(value))


def _matches(value: Any, length: int) -> bool:
    return isinstance(value, str) and re.fullmatch(rf"[0-9a-f]{{{length}}}", value) is not None


def _validate(record: Any) -> None:
    if not isinstance(record, dict) or set(record) != KEYS:
        raise ValueError("Registration has missing or unknown fields")
    if (record["repository"] not in CONSUMERS or record["base_ref"] != "main"
            or type(record["pr_number"]) is not int or record["pr_number"] < 1
            or record["approved_by"] not in APPROVERS):
        raise ValueError("Registration scope is not permitted")
    if not all(_matches(record[key], 40) for key in ("expected_base_sha", "expected_head_sha")):
        raise ValueError("Registration commit identity invalid")
    files = record["file_sha256"]
    if not isinstance(files, dict) or not files or not all(_matches(v, 64) for v in files.values()):
        raise ValueError("Registration digests invalid")
    if not all(_strings(record[key]) for key in
               ("paths", "deleted_paths", "required_reviewers", "required_controls")):
        raise ValueError("Registration lists invalid")
    if not (record["required_reviewers"] and record["required_controls"]
            and isinstance(record["risk"], str) and record["risk"]):
        raise ValueError("Registration review record incomplete")
    deleted = set(record["deleted_paths"])
    if (not record["paths"] or set(record["paths"]) - (set(files) | deleted)
            or set(files) & deleted
            or any(c in path for path in record["paths"] for c in "*?[")):
        raise ValueError("Registration paths must be literal and within the bound change")
    if not timedelta(0) < _time(record["expires_after"]) - _time(record["issued_at"]) <= MAX_LIFETIME:
        raise ValueError("Registration lifetime invalid")


def validate_records(records: Any) -> None:
    """One invalid record rejects the whole file."""
    if not isinstance(records, list):
        raise ValueError("Registrations must be a list")
    seen = set()
    for record in records:
        try:
            _validate(record)
        except (TypeError, OverflowError):
            raise ValueError("Registration malformed") from None
        identity = (record["repository"], record["pr_number"])
        if identity in seen:
            raise ValueError("Duplicate registration")
        seen.add(identity)


def read_live_registrations(token: str, main_sha: str | None = None) -> tuple[str, list[dict[str, Any]]]:
    main, records = read_live_central_policy_file(token, POLICY_PATH, main_sha)
    validate_records(records)
    return main, records


def current(record: dict[str, Any], now: datetime | None = None) -> bool:
    now = now or datetime.now(timezone.utc)
    return _time(record["issued_at"]) <= now < _time(record["expires_after"])


def _git(repo: Path, *args: str) -> bytes | None:
    done = subprocess.run(["git", *args], cwd=repo, capture_output=True, check=False)
    return done.stdout if done.returncode == 0 else None


def change_matches(repo: Path, record: dict[str, Any]) -> bool:
    """The complete committed diff, deletions and rename sources included, equals the record."""
    # Submodule changes must not be hidden by consumer-supplied .gitmodules settings.
    listing = _git(repo, "diff", "--name-status", "--no-renames", "--ignore-submodules=none",
                   "-z", f"{record['expected_base_sha']}...HEAD")
    if listing is None:
        return False
    try:
        parts = listing.decode("utf-8").split("\0")[:-1]
    except UnicodeError:
        return False
    changes = list(zip(parts[::2], parts[1::2]))
    present = {path for status, path in changes if status != "D"}
    deleted = {path for status, path in changes if status == "D"}
    if present != set(record["file_sha256"]) or deleted != set(record["deleted_paths"]):
        return False
    for path, digest in record["file_sha256"].items():
        blob = _git(repo, "cat-file", "blob", f"HEAD:{path}")
        if blob is None or hashlib.sha256(blob).hexdigest() != digest:
            return False
    return True
