"""Executive Override: a scoped exception signed by the Executive Release Authority.

The signature is the authorization. The signing key is protected by a passphrase
that only the owner knows, so an agent can prepare a request and submit a signed
one, but cannot create one. Verification uses the public key registered in
policy/executive-override-signers at the pinned central commit.

    release_override.py request ...   print an override for the owner to read and sign
    release_override.py sign FILE     owner only: sign it and print the workflow input
    release_override.py verify VALUE  check a signed override
"""

import argparse
import base64
import json
import re
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

SIGNERS = Path(__file__).resolve().parents[1] / "policy" / "executive-override-signers"
NAMESPACE, PRINCIPAL = "synergie-release-override", "executive"
# What an override may waive. Naming no rule still replaces the approval, so it
# covers reusing an approval, extending validity (not_after) and retries (uses).
RULES = {
    "staging": "release without a healthy staging deployment of this commit (expedited or emergency)",
    "required-checks": "release although a required check did not succeed",
    "unrehearsed-migrations": "run migrations that did not run on staging",
    "destructive-migrations": "accept destructive or irreversible migrations",
    "unrecorded-live": "release although production differs from the last recorded release",
    "retain-backup": "keep this release's backup beyond the standard retention",
}
# Never waivable: the signature and its scope; the exact commit and artifact;
# main matching that content; a verified off-server backup before any change; no
# migration run twice; verification and code rollback afterwards.
FIELDS = {"id", "repository", "commit", "artifact_sha256", "rules", "uses", "not_after", "reason"}


class Invalid(Exception):
    pass


def _check(override, repository, now):
    if not isinstance(override, dict) or set(override) != FIELDS:
        raise Invalid("fields are missing or unexpected")
    patterns = {"id": r"[A-Za-z0-9-]{8,64}", "commit": r"[0-9a-f]{40}", "artifact_sha256": r"[0-9a-f]{64}"}
    for name, pattern in patterns.items():
        if not isinstance(override[name], str) or not re.fullmatch(pattern, override[name]):
            raise Invalid(f"{name} is malformed")
    if not repository or override["repository"] != repository:
        raise Invalid("it names a different repository")
    rules = override["rules"]
    if not isinstance(rules, list) or any(r not in RULES for r in rules):
        raise Invalid("it names an unknown rule")
    if type(override["uses"]) is not int or not 1 <= override["uses"] <= 10:
        raise Invalid("uses must be 1 to 10")
    if not str(override["reason"]).strip():
        raise Invalid("a reason is required")
    try:
        expires = datetime.fromisoformat(str(override["not_after"]).replace("Z", "+00:00"))
        expired = now >= expires
    except (ValueError, TypeError):
        raise Invalid("not_after must be a time with a zone") from None
    if expired:
        raise Invalid("it has expired")
    return override


def verify(packed, repository, signers=None, now=None):
    """Return the override if the owner signed exactly it and it is in scope."""
    signers = Path(signers or SIGNERS)
    if not signers.is_file() or not any(
            line.strip() and not line.startswith("#") for line in signers.read_text().splitlines()):
        raise Invalid("no executive signing key is registered")
    try:
        envelope = json.loads(base64.b64decode(packed.strip(), validate=True))
        document, signature = envelope["document"], envelope["signature"]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "signature"
            path.write_text(signature)
            done = subprocess.run(
                ["ssh-keygen", "-Y", "verify", "-f", str(signers), "-I", PRINCIPAL, "-n", NAMESPACE,
                 "-s", str(path)], input=document.encode(), capture_output=True, timeout=30)
    except (ValueError, KeyError, TypeError, AttributeError):
        raise Invalid("it is not a signed override") from None
    if done.returncode != 0:
        raise Invalid("the signature is not the owner's")
    return _check(json.loads(document), repository, now or datetime.now(timezone.utc))


def request(repository, commit, artifact, rules, uses, hours, reason, now=None):
    now = now or datetime.now(timezone.utc)
    override = {"id": str(uuid.uuid4()), "repository": repository, "commit": commit,
                "artifact_sha256": artifact, "rules": sorted(set(rules)), "uses": uses,
                "not_after": (now + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "reason": reason}
    _check(override, repository, now)
    return json.dumps(override, indent=2) + "\n"


def sign(path, key):
    document = Path(path).read_text()
    override = json.loads(document)
    _check(override, override.get("repository"), datetime.now(timezone.utc))
    if subprocess.run(["ssh-keygen", "-y", "-P", "", "-f", str(key)], capture_output=True).returncode == 0:
        raise Invalid("the signing key has no passphrase, so anything on this machine could use it")
    print(document, file=sys.stderr)
    for rule in override["rules"]:
        print(f"waives: {RULES[rule]}", file=sys.stderr)
    with tempfile.TemporaryDirectory() as temp:
        copy = Path(temp) / "override.json"
        copy.write_text(document)
        subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(key), "-n", NAMESPACE, str(copy)],
                       check=True, stdout=sys.stderr)
        return pack(document, Path(f"{copy}.sig").read_text())


def pack(document, signature):
    return base64.b64encode(json.dumps({"document": document, "signature": signature}).encode()).decode()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Executive Override")
    commands = parser.add_subparsers(dest="command", required=True)
    new = commands.add_parser("request")
    for name in ("repository", "commit", "artifact", "reason"):
        new.add_argument(f"--{name}", required=True)
    new.add_argument("--rule", action="append", default=[], choices=sorted(RULES))
    new.add_argument("--uses", type=int, default=1)
    new.add_argument("--hours", type=float, default=24)
    signing = commands.add_parser("sign")
    signing.add_argument("file")
    signing.add_argument("--key", default=str(Path.home() / ".ssh" / "synergie_override"))
    checking = commands.add_parser("verify")
    checking.add_argument("value")
    checking.add_argument("--repository", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "request":
            print(request(args.repository, args.commit, args.artifact, args.rule, args.uses,
                          args.hours, args.reason), end="")
        elif args.command == "sign":
            print(sign(args.file, args.key))
        else:
            print(json.dumps(verify(args.value, args.repository), indent=2))
    except Invalid as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
