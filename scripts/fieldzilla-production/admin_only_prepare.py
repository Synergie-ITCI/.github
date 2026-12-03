"""Prepare an exact Admin-only rollout manifest without AWS access."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

from admin_only_rollout import validate_manifest
from admin_only_runner import verify_source
from execution_artifact import _unique_object
from image_runner import AWS_CREDENTIAL_INPUTS


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    raw = os.environ.get("EXECUTION_MANIFEST", "").encode()
    expected = os.environ.get("MANIFEST_SHA256", "")
    caller = os.environ.get("CALLER_SHA", "")
    central = os.environ.get("CENTRAL_SHA", "")
    if (len(raw) > 64 * 1024 or not re.fullmatch(r"[0-9a-f]{64}", expected)
            or hashlib.sha256(raw).hexdigest() != expected):
        raise ValueError("Admin rollout manifest bytes or digest differ")
    if (not re.fullmatch(r"[0-9a-f]{40}", caller)
            or not re.fullmatch(r"[0-9a-f]{40}", central)
            or os.environ.get("GITHUB_REPOSITORY") != "Synergie-ITCI/programme-management-platform"
            or os.environ.get("GITHUB_REF") != "refs/heads/main"
            or os.environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
            or os.environ.get("GITHUB_RUN_ATTEMPT") != "1"
            or os.environ.get("GITHUB_SHA") != caller
            or any(os.environ.get(key) for key in AWS_CREDENTIAL_INPUTS)):
        raise ValueError("Prepared Admin rollout must come from a credential-free protected caller")
    checkout = Path(__file__).resolve().parents[2]
    actual = subprocess.run(["git", "rev-parse", "HEAD"], cwd=checkout,
                            capture_output=True, text=True, check=True).stdout.strip()
    if actual != central:
        raise ValueError("Immutable central release checkout differs")
    manifest = json.loads(raw, object_pairs_hook=_unique_object)
    validate_manifest(manifest)
    verify_source(manifest)
    with args.output.open("xb") as output:
        output.write(raw)
    print("Exact Admin-only rollout manifest prepared without AWS access")


if __name__ == "__main__":
    main()
