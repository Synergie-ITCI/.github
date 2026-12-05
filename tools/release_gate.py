"""Four-stage release: the one production approval, and deploy with rollback.

Pure logic with no network access, knowing nothing about any application. The
runner supplies facts; nothing here approves, merges or dispatches.
Every check fails closed: a missing or unexpected fact is a refusal.
"""

import re
from datetime import datetime, timedelta, timezone

APPROVAL_LIFETIME = timedelta(hours=24)
CLOCK_SKEW = timedelta(minutes=5)
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"[0-9a-f]{64}")


def _time(value):
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.utcoffset() is None:
        raise ValueError("time without zone")
    return parsed


def _candidate_errors(c):
    errors = [f"candidate {k} is not a commit SHA" for k in ("sha", "tree")
              if not SHA.fullmatch(str(c.get(k, "")))]
    if not DIGEST.fullmatch(str(c.get("artifact_sha256", ""))):
        errors.append("candidate artifact digest is missing")
    if not c.get("repository"):
        errors.append("candidate repository is missing")
    return errors


def authorize(facts, now=None):
    """Return the reasons production must not start. An empty list means proceed."""
    try:
        return _authorize(facts, now or datetime.now(timezone.utc))
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        return [f"release facts are incomplete or malformed: {type(exc).__name__}"]


def _authorize(facts, now):
    c = facts["candidate"]
    errors = _candidate_errors(c)
    approval, staging, production = facts["approval"], facts["staging"], facts["production"]
    override = approval["kind"] == "override"
    # Only a verified Executive Override can waive a rule; see release_override.
    waived = set(approval["waive"]) if override else set()

    # The tested thing and the released thing must be identical.
    if facts["merged_main_tree"] != c["tree"]:
        errors.append("main would not contain exactly the tested content")
    if "staging" not in waived:
        if facts["staging_branch_sha"] != c["sha"]:
            errors.append("staging has moved since the candidate was built")
        if staging["artifact_sha256"] != c["artifact_sha256"] or staging["sha"] != c["sha"]:
            errors.append("staging did not run this artifact")
        if staging["healthy"] is not True:
            errors.append("staging health is not verified")
    if "required-checks" not in waived:
        required = facts["required_checks"]
        if not required:
            errors.append("no required checks are known")
        for name in required:
            if facts["check_results"].get(name) != "success":
                errors.append(f"required check not successful: {name}")

    errors += _override_errors(facts, c) if override else _approval_errors(facts, c, now)

    # Recovery.
    if not SHA.fullmatch(str(production["live_sha"])):
        errors.append("live production commit is unknown")
    if production["live_sha"] != production["rollback_sha"]:
        errors.append("rollback target is not what is live")
    if not DIGEST.fullmatch(str(production["rollback_artifact_sha256"])):
        errors.append("rollback artifact is not retained")
    accepted = "destructive-migrations" in waived if override else approval.get("accepts_destructive") is True
    return errors + _data_errors(facts["data"], c, accepted, waived)


def _override_errors(facts, c):
    """The signature, scope and expiry were verified already; bind it and count uses."""
    approval, errors = facts["approval"], []
    if (approval["candidate_sha"] != c["sha"]
            or approval["candidate_artifact_sha256"] != c["artifact_sha256"]):
        errors.append("override does not name this commit and artifact")
    if facts["consumed_approvals"].count(approval["id"]) >= approval["uses"]:
        errors.append("override has no uses left")
    return errors


def _approval_errors(facts, c, now):
    """The owner's signed approval of this commit and artifact, given after healthy staging.

    The signature was verified already. Which GitHub account or agent submitted it
    does not matter, and no GitHub review or workflow run counts without it.
    """
    approval, errors = facts["approval"], []
    if approval["kind"] != "signed":
        return ["unknown authorization kind"]
    if (approval["candidate_sha"] != c["sha"]
            or approval["candidate_artifact_sha256"] != c["artifact_sha256"]):
        errors.append("approval does not name this commit and artifact")
    given = _time(approval["at"])
    if given <= _time(facts["staging"]["verified_at"]):
        errors.append("approval predates the verified staging deployment")
    if not -CLOCK_SKEW <= now - given < APPROVAL_LIFETIME:
        errors.append("approval is expired or in the future")
    if approval["id"] in facts["consumed_approvals"]:
        errors.append("approval has already been used")
    return errors


def _data_errors(data, candidate, accepts_destructive, waived):
    """Every migration travels with the one approval if it can be run and recovered from.

    It must be disclosed, runnable and rehearsed on staging. A destructive or
    irreversible one must also be accepted in the approval that discloses it.
    """
    errors = []
    if data["dependency_changes"] is not False:
        errors.append("dependencies changed; they are not part of the tested artifact")
    if data["edited_applied"]:
        errors.append("an already applied migration was edited")
    disclosed = {(m["name"], m["sha256"]) for m in candidate["migrations"]}
    rehearsed = {(m["name"], m["sha256"]) for m in data["rehearsed"]}
    for migration in data["pending"]:
        key = (migration["name"], migration["sha256"])
        if migration["runnable"] is not True:
            errors.append(f"migration cannot be run safely on its own: {key[0]}")
        if key not in disclosed and "staging" not in waived:
            errors.append(f"migration was not disclosed with the candidate: {key[0]}")
        if key not in rehearsed and "unrehearsed-migrations" not in waived:
            errors.append(f"migration was not rehearsed on staging: {key[0]}")
        if migration["risk"] != [] and not accepts_destructive:
            errors.append(f"migration is destructive or irreversible and the approval does not accept it: {key[0]}")
    return errors


def deploy(candidate, rollback_sha, host, health_attempts=3):
    """Install the approved artifact; restore the previous release on any failure.

    host provides live(), backup(), install(sha, digest), healthy(), restore(sha).
    Returns (outcome, log): deployed | refused | rolled_back | rollback_failed.
    """
    log = []

    def healthy():
        return all(host.healthy() is True for _ in range(health_attempts))

    try:
        if host.live() != rollback_sha:
            return "refused", ["live release differs from the approved rollback target"]
        if host.backup() is not True:
            return "refused", ["backup was not verified"]
    except Exception as exc:  # nothing has been changed yet
        return "refused", [f"preflight failed: {type(exc).__name__}"]

    try:
        host.install(candidate["sha"], candidate["artifact_sha256"])
        if host.live() == candidate["sha"] and healthy():
            return "deployed", log
        log.append("deployed release failed identity or health verification")
    except BaseException as exc:  # includes cancellation part-way through
        log.append(f"install failed: {type(exc).__name__}")

    try:
        host.restore(rollback_sha)
        if host.live() == rollback_sha and healthy():
            return "rolled_back", log
        log.append("previous release did not verify after restore")
    except BaseException as exc:
        log.append(f"restore failed: {type(exc).__name__}")
    return "rollback_failed", log
