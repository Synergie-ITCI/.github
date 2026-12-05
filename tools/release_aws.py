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
PARAMETERS = {
    "Action": r"^(live|preflight|fetch|applied|backup|install|healthy|restore)$",
    "Sha": r"^([0-9a-f]{40})?$",
    "Url": r"^((https|file)://[A-Za-z0-9._~:/?&=%+-]+)?$",
    "Digest": r"^([0-9a-f]{64})?$",
    "Migrations": r"^([0-9]{3}_[A-Za-z0-9_-]+( [0-9]{3}_[A-Za-z0-9_-]+)*)?$",
    "Attempt": r"^([A-Za-z0-9-]{1,100})?$",
    "Loss": r"^(allowed)?$",
}


def document(environment, owner, app_dir, log_dir, health_url, work_dir, adapter="saksham"):
    """Build the fixed Command document for one application environment.

    Paths are baked in, so a caller can choose only the validated parameters.
    """
    values = {"APP_DIR": app_dir, "LOG_DIR": log_dir, "HEALTH_URL": health_url,
              "WORK_DIR": work_dir, "DEPLOY_ENV": environment}
    for value in [owner, *values.values()]:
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


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Print a fixed SSM document for review.")
    for name in ("environment", "owner", "app-dir", "log-dir", "health-url", "work-dir"):
        parser.add_argument(f"--{name}", required=True)
    args = parser.parse_args()
    print(json.dumps(document(args.environment, args.owner, args.app_dir, args.log_dir,
                              args.health_url, args.work_dir), indent=2))
