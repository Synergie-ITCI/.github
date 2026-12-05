"""Production authorization signed by the Executive Release Authority.

Two kinds, one mechanism. An approval is "Approve for Production" for one tested
commit and artifact. An override is a scoped exception to standard rules. The
signing key is protected by a passphrase only the owner knows, so an agent can
prepare and submit, but cannot authorize, whatever GitHub account it uses.
Verification uses the public key registered in
policy/executive-override-signers at the pinned central commit.

    release_override.py approve ...   owner only: sign an approval (and optionally submit it)
    release_override.py request ...   print an override for the owner to read and sign
    release_override.py sign FILE     owner only: sign it and print the workflow input
    release_override.py verify VALUE  check a signed authorization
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
FIELDS = {"kind", "id", "repository", "commit", "artifact_sha256", "rules", "uses", "issued_at",
          "not_after", "reason"}
APPROVAL_LIFETIME = timedelta(hours=24)
APPLICATIONS = Path(__file__).resolve().parents[1] / "policy" / "release-applications.json"


class Invalid(Exception):
    pass


def _check(override, repository, now):
    if not isinstance(override, dict) or set(override) not in (FIELDS, FIELDS | {"application"}):
        raise Invalid("fields are missing or unexpected")
    if "application" in override and not re.fullmatch(r"[a-z0-9-]{1,64}", str(override["application"])):
        raise Invalid("application is malformed")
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
        issued, expires = (datetime.fromisoformat(str(override[k]).replace("Z", "+00:00"))
                           for k in ("issued_at", "not_after"))
        expired, early = now >= expires, issued > now + timedelta(minutes=5)
    except (ValueError, TypeError):
        raise Invalid("issued_at and not_after must be times with a zone") from None
    if expired:
        raise Invalid("it has expired")
    if early:
        raise Invalid("it is dated in the future")
    if override["kind"] == "approval":
        if (override["uses"] != 1 or set(rules) - {"destructive-migrations"}
                or expires - issued > APPROVAL_LIFETIME):
            raise Invalid("an approval is single-use, lasts at most 24 hours and waives nothing")
    elif override["kind"] != "override":
        raise Invalid("unknown kind")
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


def request(repository, commit, artifact, rules, uses, hours, reason, now=None, kind="override",
            application=None):
    now = now or datetime.now(timezone.utc)
    stamp = "%Y-%m-%dT%H:%M:%SZ"
    override = {"kind": kind, "id": str(uuid.uuid4()), "repository": repository, "commit": commit,
                "artifact_sha256": artifact, "rules": sorted(set(rules)), "uses": uses,
                "issued_at": now.strftime(stamp), "not_after": (now + timedelta(hours=hours)).strftime(stamp),
                "reason": reason}
    if application is not None:
        override["application"] = application
    _check(override, repository, now)
    return json.dumps(override, indent=2) + "\n"


def approval_document(repository, commit, artifact, destructive, now=None, application=None):
    rules = ["destructive-migrations"] if destructive else []
    return request(repository, commit, artifact, rules, 1, 24, "Approve for Production", now,
                   kind="approval", application=application)


def submit(repository, value):
    """Run the application's release workflow with the signed value."""
    signed = verify(value, repository)
    entry = json.loads(APPLICATIONS.read_text())[repository]
    if isinstance(entry, list):
        matches = [item for item in entry if item["application"] == signed.get("application")]
        if len(matches) != 1:
            raise Invalid("authorization does not name exactly one registered component")
        entry = matches[0]
    elif "application" in signed and signed["application"] != entry["application"]:
        raise Invalid("authorization names another application")
    workflow = Path(entry["caller"]["path"]).name
    subprocess.run(["gh", "workflow", "run", workflow, "-R", repository, "--ref", "main",
                    "-f", f"authorization={value}"], check=True)


def sign(path, key):
    return sign_document(Path(path).read_text(), key)


def sign_document(document, key):
    override = json.loads(document)
    _check(override, override.get("repository"), datetime.now(timezone.utc))
    opened = subprocess.run(["ssh-keygen", "-y", "-P", "", "-f", str(key)], capture_output=True, text=True)
    # A hardware-bound key ("sk-") is only a pointer; the hardware asks for the owner each time.
    if opened.returncode == 0 and not opened.stdout.startswith("sk-"):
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
    parser = argparse.ArgumentParser(description="Production authorization")
    commands = parser.add_subparsers(dest="command", required=True)
    key = str(Path.home() / ".ssh" / "synergie_override")
    approving = commands.add_parser("approve")
    for name in ("repository", "commit", "artifact"):
        approving.add_argument(f"--{name}", required=True)
    approving.add_argument("--destructive", action="store_true")
    approving.add_argument("--submit", action="store_true")
    approving.add_argument("--key", default=key)
    new = commands.add_parser("request")
    for name in ("repository", "commit", "artifact", "reason"):
        new.add_argument(f"--{name}", required=True)
    new.add_argument("--rule", action="append", default=[], choices=sorted(RULES))
    new.add_argument("--uses", type=int, default=1)
    new.add_argument("--hours", type=float, default=24)
    signing = commands.add_parser("sign")
    signing.add_argument("file")
    signing.add_argument("--key", default=key)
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
        elif args.command == "approve":
            value = sign_document(
                approval_document(args.repository, args.commit, args.artifact, args.destructive), args.key)
            if args.submit:
                submit(args.repository, value)
                print("approved and submitted", file=sys.stderr)
            else:
                print(value)
        else:
            print(json.dumps(verify(args.value, args.repository), indent=2))
    except Invalid as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
