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


SIGNERS_PATH = "policy/executor-signers.json"
SSH_SIGNATURE_HEADER = "-----BEGIN SSH SIGNATURE-----"


def load_pinned_signers(lookup) -> tuple[str, list[str]]:
    """Pinned keys come from main, never from the tagged commit: a malicious executor cannot vouch for itself."""
    import base64
    import json

    document = lookup(f"contents/{SIGNERS_PATH}?ref=main")
    if document.get("encoding") != "base64":
        raise ValueError("Executor signer policy is unavailable")
    data = json.loads(base64.b64decode(document["content"]))
    keys = data.get("ssh_public_keys")
    principal = data.get("principal")
    if (
        data.get("schema") != 1
        or not isinstance(principal, str)
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", principal)
        or not isinstance(keys, list)
        or not all(isinstance(k, str) and re.fullmatch(r"(ssh-ed25519|ecdsa-sha2-nistp256|sk-ssh-ed25519@openssh\.com|sk-ecdsa-sha2-nistp256@openssh\.com) [A-Za-z0-9+/=]+", k) for k in keys)
    ):
        raise ValueError("Executor signer policy is malformed")
    if not keys:
        raise ValueError("No executor signing key is pinned; v2 and later executors cannot verify")
    return principal, keys


def verify_signed_creator(tag: str, tag_sha: str, annotated: dict, lookup, *, commit: str) -> None:
    """Authenticate the executor tag against a pinned owner SSH signing key, with no reliance on GitHub account state.

    The signed payload must be exactly this tag object (its git object id is recomputed from payload + signature),
    name this tag and exactly the requested commit, and carry an SSH signature in namespace `git` made by one of the keys pinned on main.
    An unsigned tag, another key, a tampered payload or a different tag name all fail closed.
    """
    import hashlib
    import subprocess
    import tempfile

    verification = annotated.get("verification", {})
    signature, payload = verification.get("signature"), verification.get("payload")
    if not isinstance(signature, str) or not isinstance(payload, str) or not signature.startswith(SSH_SIGNATURE_HEADER):
        raise ValueError("Executor tag has no SSH signature")
    body = payload.encode() + signature.encode()
    if hashlib.sha1(b"tag %d\0" % len(body) + body).hexdigest() != tag_sha:  # noqa: S324 (git object id, not a security hash)
        raise ValueError("Executor tag signature and payload do not belong to this tag object")
    fields = dict(line.split(" ", 1) for line in payload.split("\n\n", 1)[0].splitlines() if " " in line)
    if (
        fields.get("tag") != tag
        or fields.get("type") != "commit"
        or not re.fullmatch(r"[0-9a-f]{40}", commit)
        or fields.get("object") != commit
    ):
        raise ValueError("Executor tag signed payload differs from the tag or the requested commit")
    principal, keys = load_pinned_signers(lookup)
    with tempfile.TemporaryDirectory() as folder:
        folder_path = Path(folder)
        (folder_path / "allowed").write_text("".join(f'{principal} namespaces="git" {key}\n' for key in keys))
        (folder_path / "tag.sig").write_text(signature if signature.endswith("\n") else signature + "\n")
        result = subprocess.run(
            ["ssh-keygen", "-Y", "verify", "-f", str(folder_path / "allowed"), "-I", principal, "-n", "git",
             "-s", str(folder_path / "tag.sig")],
            input=payload.encode(), capture_output=True, timeout=30, check=False,
        )
    if result.returncode != 0:
        raise ValueError("Executor tag is not signed by a pinned owner key")


def requires_signature(tag: str) -> bool:
    """v1 predates signed tags (recorded residual); every later version must be owner-signed."""
    return int(tag.rsplit("-v", 1)[1]) >= 2


def verify_exec_tag(tag: str, commit: str, lookup=rp.github_json, list_endpoint=rp.github_list, *, require_signed: bool = False) -> None:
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
    if require_signed or requires_signature(tag):
        verify_signed_creator(tag, ref["object"]["sha"], annotated, lookup, commit=commit)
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
