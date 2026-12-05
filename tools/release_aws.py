"""AWS side of the release: one artifact store and one fixed SSM document.

The workflow's role comes from GitHub OIDC. The host receives no AWS
credentials: it reads the artifact and writes the backup through short-lived URLs.
"""

import base64
import hashlib
import json
import re
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
URL_SECONDS = 1800
RETRY_SECONDS = 5
# Repeating these cannot change the outcome. Install is never re-sent from here.
REPEATABLE = {"live", "preflight", "fetch", "applied", "backup", "restore"}
PARAMETERS = {
    "Action": r"^(live|preflight|fetch|applied|backup|install|healthy|restore)$",
    "Sha": r"^([0-9a-f]{40})?$",
    "Url": r"^((https|file)://[A-Za-z0-9._~:/?&=%+-]+)?$",
    "Digest": r"^([0-9a-f]{64})?$",
    "Migrations": r"^([A-Za-z0-9][A-Za-z0-9._-]*( [A-Za-z0-9][A-Za-z0-9._-]*)*)?$",
    "Attempt": r"^([A-Za-z0-9-]{1,100})?$",
    "Loss": r"^(allowed)?$",
}


def document(adapter, environment, owner, app_dir, log_dir, health_url, work_dir, app_runner=""):
    """Build the fixed Command document for one application environment.

    Paths are baked in, so a caller can choose only the validated parameters.
    """
    values = {"APP_DIR": app_dir, "LOG_DIR": log_dir, "HEALTH_URL": health_url,
              "WORK_DIR": work_dir, "DEPLOY_ENV": environment}
    if app_runner:  # runs the application's own code as an unprivileged user
        values["APP_RUNNER"] = app_runner
    for value in [adapter, owner, *values.values()]:
        if not re.fullmatch(r"[A-Za-z0-9._:/-]+", value):
            raise ValueError(f"unsafe document setting: {value!r}")
    if environment not in ("staging", "production"):
        raise ValueError("unknown environment")
    script = (HERE / "adapters" / f"{adapter}.sh").read_bytes()
    exports = " ".join(f"{k}={v}" for k, v in values.items())
    lines = [
        "set -eu",
        'f="$(mktemp)"; trap \'rm -f "$f"\' EXIT',
        f"echo {base64.b64encode(script).decode()} | base64 -d > \"$f\"",
        'chmod 0644 "$f"',
        'a="{{ Action }}"; s="{{ Sha }}"; u="{{ Url }}"; d="{{ Digest }}"; m="{{ Migrations }}"; t="{{ Attempt }}"; l="{{ Loss }}"',
        'case "$a" in',
        '  fetch) set -- fetch "$s" "$u" "$d" ;;',
        '  backup) set -- backup "$u" ;;',
        '  install) set -- install "$s" "$t" "${l:--}" $m ;;',
        '  restore) set -- restore "$s" ;;',
        '  *) set -- "$a" ;;',
        "esac",
        f'runuser -u {owner} -- env {exports} bash "$f" "$@"',
    ]
    return {
        "schemaVersion": "2.2",
        "description": f"Synergie release: {adapter} {environment}. Fixed script; no free-form commands.",
        "parameters": {name: {"type": "String", "default": "", "allowedPattern": pattern}
                       for name, pattern in PARAMETERS.items()},
        "mainSteps": [{"action": "aws:runShellScript", "name": "release",
                       "inputs": {"timeoutSeconds": "1800", "runCommand": lines}}],
    }


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


class Aws:
    def __init__(self, region, bucket, prefix, node, document_name):
        import boto3
        from botocore.config import Config
        retries = {"mode": "standard", "max_attempts": 5}  # transient network failures only
        config = Config(signature_version="s3v4", s3={"addressing_style": "virtual"}, retries=retries)
        self.s3 = boto3.client("s3", region_name=region, config=config,
                               endpoint_url=f"https://s3.{region}.amazonaws.com")
        self.ssm = boto3.client("ssm", region_name=region, config=Config(retries=retries))
        self.bucket, self.prefix = bucket, prefix.strip("/")
        self.node, self.document_name = node, document_name

    def _key(self, name):
        return f"{self.prefix}/{name}"

    def put_artifact(self, name, path):
        """Create only: an artifact is never overwritten."""
        with open(path, "rb") as body:
            self.s3.put_object(Bucket=self.bucket, Key=self._key(name), Body=body, IfNoneMatch="*")

    def get_url(self, name):
        return self.s3.generate_presigned_url(
            "get_object", Params={"Bucket": self.bucket, "Key": self._key(name)}, ExpiresIn=URL_SECONDS)

    def put_url(self, name):
        return self.s3.generate_presigned_url(
            "put_object", Params={"Bucket": self.bucket, "Key": self._key(name)}, ExpiresIn=URL_SECONDS)

    def digest(self, name):
        """Read the stored object back and return (sha256, size) of its actual bytes."""
        body = self.s3.get_object(Bucket=self.bucket, Key=self._key(name))["Body"]
        digest, size = hashlib.sha256(), 0
        for block in iter(lambda: body.read(1 << 20), b""):
            digest.update(block)
            size += len(block)
        return digest.hexdigest(), size

    def run(self, parameters):
        command = self.ssm.send_command(
            InstanceIds=[self.node], DocumentName=self.document_name,
            Parameters={k: [v] for k, v in parameters.items()})["Command"]["CommandId"]
        for _ in range(720):
            time.sleep(3)
            try:
                result = self.ssm.get_command_invocation(CommandId=command, InstanceId=self.node)
            except self.ssm.exceptions.InvocationDoesNotExist:
                continue
            if result["Status"] not in ("Pending", "InProgress", "Delayed", "Cancelling"):
                break
        else:
            raise RuntimeError(f"SSM command did not finish: {command}")
        if result["Status"] != "Success":
            raise RuntimeError(f"SSM {result['Status']}: {result.get('StandardErrorContent', '')[-400:]}")
        return result["StandardOutputContent"].strip()


class Host:
    """Deployment target "ssm-host": a managed server driven only through its fixed SSM document."""

    def __init__(self, aws, environment):
        self.aws, self.environment = aws, environment
        self.migrations, self.artifact, self.label = [], None, "release"
        self.destructive, self.hold = False, False
        self.report, self.backup_object = "", "not taken"

    def run(self, action, **parameters):
        attempts = 3 if action in REPEATABLE else 1
        for attempt in range(1, attempts + 1):
            try:
                return self.aws.run({"Action": action, **parameters})
            except Exception as exc:
                print(f"host {action} failed (attempt {attempt} of {attempts}): {str(exc)[-400:]}")
                if attempt < attempts:
                    time.sleep(RETRY_SECONDS)
        raise RuntimeError(f"host {action} failed") from None

    def live(self):
        return self.run("live")

    def preflight(self):
        self.run("preflight")

    def store(self, sha, digest, path):
        """Keep the artifact built at staging; it is never overwritten."""
        self.aws.put_artifact(f"releases/{sha}/{digest}.bundle", path)

    def fetch(self, sha, digest):
        """Give the host the stored artifact; it checks the digest before using it."""
        self.artifact = (sha, digest)
        self.run("fetch", Sha=sha, Digest=digest,
                 Url=self.aws.get_url(f"releases/{sha}/{digest}.bundle"))

    def applied(self):
        return set(self.run("applied").split())

    def backup(self):
        """Off-host state backup; true only if the stored bytes are the bytes taken."""
        # db/ expires after the standard release retention; held/ is kept for longer by override.
        name = f"{'held' if self.hold else 'db'}/{self.environment}/{self.label}.backup.gz"
        digest, size = self.run("backup", Url=self.aws.put_url(name)).split()[-2:]
        self.backup_object, self.backup_digest = name, digest
        return int(size) > 0 and self.aws.digest(name) == (digest, int(size))

    def install(self, sha, digest):
        if self.artifact != (sha, digest):
            raise RuntimeError("the approved artifact is not on the host")
        report = self.run("install", Sha=sha, Migrations=" ".join(self.migrations),
                          Attempt=self.label, Loss="allowed" if self.destructive else "")
        self.report = report
        if report:
            print(report)

    def healthy(self):
        try:
            self.run("healthy")
        except RuntimeError:
            return False
        return True

    def restore(self, sha):
        self.run("restore", Sha=sha)


def from_settings(environment, settings):
    """Build the target from the workflow's settings for one environment."""
    aws = Aws(settings["region"], settings["bucket"], settings["prefix"], settings["node"], settings["document"])
    return Host(aws, environment)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Print a fixed SSM document for review.")
    for name in ("adapter", "environment", "owner", "app-dir", "log-dir", "health-url", "work-dir"):
        parser.add_argument(f"--{name}", required=True)
    parser.add_argument("--app-runner", default="")
    args = parser.parse_args()
    print(json.dumps(document(args.adapter, args.environment, args.owner, args.app_dir, args.log_dir,
                              args.health_url, args.work_dir, args.app_runner), indent=2))
