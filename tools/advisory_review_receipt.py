"""Validate a local advisory AI review receipt against an exact candidate.

This is report-only. It does not authenticate the named reviewer or grant approval.
"""

import re
from datetime import datetime


SHA = re.compile(r"^[0-9a-f]{40}$")
RISKS = {"LOW", "MEDIUM", "HIGH", "CRITICAL"}


def assess(receipt, candidate):
    if not isinstance(receipt, dict) or not isinstance(candidate, dict):
        return "REJECTED_MALFORMED_RECORD"
    required = ("repository", "base_sha", "head_sha", "policy_ref", "reviewed_paths", "reviewer_identity",
                "implementer_identity", "risk", "reviewed_at", "findings")
    if not all(k in receipt for k in required):
        return "REJECTED_MISSING_FIELDS"
    if not all(isinstance(receipt[k], str) and SHA.fullmatch(receipt[k])
               for k in ("base_sha", "head_sha")):
        return "REJECTED_INVALID_SHA"
    if receipt["repository"] != candidate.get("repository"):
        return "REJECTED_WRONG_REPOSITORY"
    if receipt["base_sha"] != candidate.get("base_sha") or receipt["head_sha"] != candidate.get("head_sha"):
        return "REJECTED_STALE_CANDIDATE"
    if (not isinstance(receipt["reviewer_identity"], str)
            or not isinstance(receipt["implementer_identity"], str)
            or not receipt["reviewer_identity"]
            or not receipt["implementer_identity"]
            or receipt["reviewer_identity"] == receipt["implementer_identity"]):
        return "REJECTED_SELF_REVIEW"
    if (receipt["risk"] not in RISKS or not isinstance(receipt["findings"], list)
            or not isinstance(receipt["policy_ref"], str) or not receipt["policy_ref"]
            or not isinstance(receipt["reviewed_paths"], list) or not receipt["reviewed_paths"]
            or any(not isinstance(path, str) or not path or path.startswith("/") or ".." in path.split("/")
                   for path in receipt["reviewed_paths"])):
        return "REJECTED_INVALID_SCOPE"
    try:
        observed = datetime.fromisoformat(receipt["reviewed_at"].replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return "REJECTED_INVALID_TIME"
    if observed.tzinfo is None:
        return "REJECTED_INVALID_TIME"
    return "ADVISORY_IDENTITY_UNVERIFIED"
