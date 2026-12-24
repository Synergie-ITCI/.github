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
    rp.verify_release_eligibility(commit, lookup, list_endpoint)
    verify_ruleset(tag, lookup(f"rulesets/{RULESET_ID}"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-bound", required=True, metavar="TAG")
    parser.add_argument("--commit", required=True)
    args = parser.parse_args()
    verify_exec_tag(args.verify_bound, args.commit)
    print(f"Verified bound executor {args.verify_bound} at {args.commit}")


if __name__ == "__main__":
    main()
