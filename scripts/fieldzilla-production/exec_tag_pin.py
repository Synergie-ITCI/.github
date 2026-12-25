"""Verify an immutable FieldZilla executor tag (fieldzilla-exec-vN) before a privileged run trusts it.

Executors are versioned separately from PR-QA releases. The check is invariant-based on purpose: it does not
pin a ruleset timestamp or fingerprint, so an unrelated, non-weakening ruleset edit cannot invalidate every
executor again, while any weakening (no update or deletion rule, bypass actor, not active, tag not covered,
excluded, repository scope widened) fails closed. The commit must be an exact governed main commit whose
required checks passed, and the tag must be annotated and resolve to exactly the commit the IAM trust and the
OIDC job_workflow_sha claim name.
"""

from __future__ import annotations

import argparse
import fnmatch
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "pr-qa"))
import release_pin as rp  # noqa: E402

NAMESPACE = "refs/tags/fieldzilla-exec-v*"
TAG_RE = re.compile(r"fieldzilla-exec-v[1-9][0-9]*")
RULESET_ID = 25061784


def verify_ruleset(tag: str, ruleset: dict) -> None:
    ref = f"refs/tags/{tag}"
    conditions = ruleset.get("conditions", {})
    ref_name = conditions.get("ref_name", {})
    repository = conditions.get("repository_name")
    rules = {rule.get("type") for rule in ruleset.get("rules", [])}
    checks = {
        "ruleset_id": ruleset.get("id") == RULESET_ID,
        "tag_target": ruleset.get("target") == "tag",
        "active": ruleset.get("enforcement") == "active",
        "namespace_included": NAMESPACE in ref_name.get("include", []),
        "tag_covered": any(fnmatch.fnmatchcase(ref, p) for p in ref_name.get("include", [])),
        "tag_not_excluded": not any(fnmatch.fnmatchcase(ref, p) for p in ref_name.get("exclude", [])),
        "update_delete_rules": {"update", "deletion"}.issubset(rules),
        "no_bypass": "bypass_actors" not in ruleset or ruleset["bypass_actors"] == [],
        "central_repository_only": repository is None or (
            repository.get("include") == [".github"] and repository.get("exclude") == []
            and repository.get("protected") is False),
    }
    failed = ", ".join(name for name, ok in checks.items() if not ok)
    if failed:
        raise ValueError(f"Executor tag protection verification failed: {failed}")


def verify_signed_creator(tag: str, annotated: dict, list_endpoint=rp.github_list, owner: str = "SaurabhVermaIN") -> None:
    """Authenticate who created the tag from its own signature instead of the events feed.

    GitHub verifies the tag signature against keys registered to an account that owns the tagger email. The tagger
    email must also be one the release owner has used on a GitHub-verified commit in this repository, so a tag
    signed by some other account's key (or unsigned) is refused. The events feed never records tag creations here,
    so it cannot be the evidence for executor v2 onward.
    """
    verification = annotated.get("verification", {})
    if verification.get("verified") is not True or verification.get("reason") != "valid":
        raise ValueError("Executor tag signature is not a valid GitHub-verified signature")
    email = str(annotated.get("tagger", {}).get("email", "")).lower()
    if not email:
        raise ValueError("Executor tag carries no tagger email")
    commits = list_endpoint(f"commits?author={owner}&per_page=50")
    owner_emails = {
        str(c.get("commit", {}).get("author", {}).get("email", "")).lower()
        for c in commits
        if c.get("author", {}).get("login") == owner and c.get("commit", {}).get("verification", {}).get("verified") is True
    }
    if email not in owner_emails:
        raise ValueError("Executor tag signer is not the release owner")


def requires_signature(tag: str) -> bool:
    """v1 predates signed tags (recorded residual); every later version must be owner-signed."""
    return int(tag.rsplit("-v", 1)[1]) >= 2


def verify_exec_tag(tag: str, commit: str, lookup=rp.github_json, list_endpoint=rp.github_list) -> None:
    if not TAG_RE.fullmatch(tag):
        raise ValueError("Executor tag name is not in the fieldzilla-exec-vN namespace")
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("Executor commit must be an exact 40-character SHA")
    ref = lookup(f"git/ref/tags/{tag}")
    if ref.get("ref") != f"refs/tags/{tag}" or ref.get("object", {}).get("type") != "tag":
        raise ValueError("Executor tag must be an annotated tag")
    annotated = lookup(f"git/tags/{ref['object']['sha']}")
    target = annotated.get("object", {})
    if annotated.get("tag") != tag or target.get("type") != "commit" or target.get("sha") != commit:
        raise ValueError("Executor tag does not resolve to the named commit")
    if requires_signature(tag):
        verify_signed_creator(tag, annotated, list_endpoint)
    rp.verify_release_eligibility(commit, lookup, list_endpoint)
    verify_ruleset(tag, lookup(f"rulesets/{RULESET_ID}"))


OWNER_LOGIN = "SaurabhVermaIN"


def preflight_exec_tag(tag: str, commit: str, lookup=rp.github_json, list_endpoint=rp.github_list) -> None:
    """Before the owner creates the tag: name is valid and unused, commit is governed, protection is intact."""
    if not TAG_RE.fullmatch(tag):
        raise ValueError("Executor tag name is not in the fieldzilla-exec-vN namespace")
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("Executor commit must be an exact 40-character SHA")
    try:
        lookup(f"git/ref/tags/{tag}")
    except rp.NotFound:  # only an authoritative 404 proves the name is unused; any other failure stops here
        pass
    else:
        raise ValueError("Executor tag name is already in use; names are never reused")
    rp.verify_release_eligibility(commit, lookup, list_endpoint)
    verify_ruleset(tag, lookup(f"rulesets/{RULESET_ID}"))


def verify_creator(tag: str, events: list, owner: str = OWNER_LOGIN) -> None:
    """The ruleset restricts update and deletion, not creation: confirm the owner created this exact name once."""
    created = [e for e in events if e.get("type") == "CreateEvent"
               and e.get("payload", {}).get("ref_type") == "tag" and e.get("payload", {}).get("ref") == tag]
    if len(created) != 1:
        raise ValueError(f"Expected exactly one creation event for {tag}, found {len(created)}")
    if created[0].get("actor", {}).get("login") != owner:
        raise ValueError("Executor tag was not created by the release owner")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--verify-bound", metavar="TAG")
    mode.add_argument("--preflight", metavar="TAG")
    mode.add_argument("--verify-creator", metavar="TAG")
    parser.add_argument("--commit")
    args = parser.parse_args()
    if args.verify_creator:
        events = [event for page in (1, 2, 3) for event in rp.github_list(f"events?per_page=100&page={page}")]
        verify_creator(args.verify_creator, events)
        print(f"Verified owner created {args.verify_creator}")
        return
    if not args.commit:
        parser.error("--commit is required")
    if args.preflight:
        preflight_exec_tag(args.preflight, args.commit)
        print(f"Preflight passed for {args.preflight} at {args.commit}")
        return
    verify_exec_tag(args.verify_bound, args.commit)
    print(f"Verified bound executor {args.verify_bound} at {args.commit}")


if __name__ == "__main__":
    main()
