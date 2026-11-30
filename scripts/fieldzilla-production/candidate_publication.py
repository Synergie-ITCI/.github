"""Approve and promote immutable PR #915 OCI archives without rebuilding them.

The candidate artifact is private to the application repository. Its exact
archive, inner image digests, build run, toolchain and QA identities are bound
in a separately prepared manifest before an owner publication comment exists.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

from application_runner import github_api
from approval_receipts import ApprovalReceipt
from candidate_images import verify_oci
from execution_artifact import _unique_object, read_manifest_artifact
from image_artifact import MAX_ARCHIVE, MAX_UNCOMPRESSED, checksum
from image_publication import (
    ACCOUNT,
    KINDS,
    REGION,
    REGISTRY,
    ROLE,
    validate_request,
)
from image_runner import AWS_CREDENTIAL_INPUTS, command, download
from issued_windows import verify_issued_windows
from qa_policy_evidence import verify_qa_policy_evidence
from rehearsal_context import verify_candidate_image_context

REPOSITORY = "Synergie-ITCI/programme-management-platform"
# Publication accepts only the independently verified PR #915 build artifact.
# A later reviewed manifest and separate owner approval remain mandatory.
MERGE = "b42e5db02451b11f25de95c5fd0cd3bb3442ff06"
HEAD = "a4488b59f7a58e92195abb6e1196a8a1bcb9240a"
BASE = "7a3d88fc734398de6aa0f75c564e2e847057cdf7"
QA_RELEASE = "pr-qa-v1-rc460"
QA_SHA = "5ac4941de808a23218be6d18cc9949432abd3f7e"
ARTIFACT_NAME = "fieldzilla-pr915-candidate-images-" + MERGE
TREE = "aeb229653700814486dc8a65da65b23cffb091d0"
BUILDER_TAG = "pr-qa-v1-rc461"
BUILDER_SHA = "0dbf53196a490e64275fb172d97feb17e71fd2a3"
BUILDER_CALLER = "ccfa347669690944f9c4b901a69da1dc14d94886"
FIELDS = {"artifact_id", "run_id", "archive_sha256", "images"}
CANDIDATE_ARTIFACT_ID = 15352123079
CANDIDATE_RUN_ID = 46364595396
CANDIDATE_ARCHIVE_SHA256 = (
    "dafc6f09fc72352bcc8f225128d7a0b2763b4afbe5389d0d5b55ace6d6313cba"
)
CANDIDATE_IMAGES = {
    "api": {
        "image_digest": "sha256:19f6f28148bb59feef7f1c13dc1a36bf7d8c82dfba0dab6a3653ad282cb0764c",
        "archive_sha256": "4c0362892b7ca695dede30dd608ad58c80d3d61470d29a18b5d91c700997fadc",
    },
    "admin-web": {
        "image_digest": "sha256:307b922e9b804a17b32c28ca1ff3e0119321deb07f0f092049a3d36ea706efe9",
        "archive_sha256": "33d1af711cb5d9fd142c87626bd4f3aaa8057c49e962bd374aa7b03a2cbbdf0b",
    },
}


def validate_manifest(manifest):
    if not isinstance(manifest, dict) or set(manifest) != {
        "operation",
        "scope",
        "application",
        "caller_sha",
        "base_sha",
        "central_tag",
        "central_sha",
        "promotion_pr",
        "expires_at",
        "review_authorizations",
        "qa_evidence",
        "recipes",
        "existing_images",
        "candidate_images",
    }:
        raise ValueError("Publication request must bind the candidate artifact")
    base = {key: value for key, value in manifest.items() if key != "candidate_images"}
    validate_request(base)
    candidate = manifest["candidate_images"]
    if (
        manifest["application"]["source_sha"] != HEAD
        or manifest["base_sha"] != BASE
        or manifest["promotion_pr"] != 915
        or manifest["qa_evidence"]["policy_release"] != QA_RELEASE
        or manifest["qa_evidence"]["policy_sha"] != QA_SHA
        or not isinstance(candidate, dict)
        or set(candidate) != FIELDS
        or any(
            type(candidate[key]) is not int or candidate[key] < 1
            for key in ("artifact_id", "run_id")
        )
        or not re.fullmatch(r"[0-9a-f]{64}", str(candidate["archive_sha256"]))
        or not isinstance(candidate["images"], dict)
        or set(candidate["images"]) != set(KINDS)
        or candidate != {
            "artifact_id": CANDIDATE_ARTIFACT_ID,
            "run_id": CANDIDATE_RUN_ID,
            "archive_sha256": CANDIDATE_ARCHIVE_SHA256,
            "images": CANDIDATE_IMAGES,
        }
    ):
        raise ValueError("Candidate release identity or artifact binding differs")
    for kind in KINDS:
        row = candidate["images"][kind]
        if (
            not isinstance(row, dict)
            or set(row) != {"image_digest", "archive_sha256"}
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", str(row["image_digest"]))
            or not re.fullmatch(r"[0-9a-f]{64}", str(row["archive_sha256"]))
        ):
            raise ValueError("Both exact OCI image and archive digests are required")
    return candidate


def verify_release(manifest, environment, central_sha):
    checks = verify_candidate_image_context(
        manifest=manifest,
        environment=environment,
        api=github_api,
        central_checkout_sha=central_sha,
    )
    policies = verify_qa_policy_evidence(manifest, checks=checks, api=github_api)
    verify_issued_windows(manifest, api=github_api, activated_policies=policies)
    pr = github_api(f"repos/{REPOSITORY}/pulls/915")
    if pr.get("merge_commit_sha") != MERGE:
        raise ValueError("Approved merge identity differs")


def artifact_metadata(candidate, caller_sha):
    artifact = github_api(
        f"repos/{REPOSITORY}/actions/artifacts/{candidate['artifact_id']}"
    )
    origin = artifact.get("workflow_run", {})
    if (
        artifact.get("id") != candidate["artifact_id"]
        or artifact.get("name") != ARTIFACT_NAME
        or artifact.get("expired") is not False
        or artifact.get("digest") != "sha256:" + candidate["archive_sha256"]
        or type(artifact.get("size_in_bytes")) is not int
        or not 0 < artifact["size_in_bytes"] <= MAX_ARCHIVE
        or origin.get("id") != candidate["run_id"]
        or origin.get("head_sha") != caller_sha
        or origin.get("head_branch") != "main"
        or origin.get("repository_id") != 1315697868
        or origin.get("head_repository_id") != 1315697868
    ):
        raise ValueError("Candidate artifact origin, digest or expiry differs")
    run = github_api(f"repos/{REPOSITORY}/actions/runs/{candidate['run_id']}")
    if (
        run.get("id") != candidate["run_id"]
        or run.get("head_sha") != caller_sha
        or run.get("event") != "workflow_dispatch"
        or run.get("run_attempt") != 1
        or run.get("status") != "completed"
        or run.get("conclusion") != "success"
        or run.get("path") != ".github/workflows/fieldzilla-production-hosting.yml"
    ):
        raise ValueError(
            "Candidate artifact is not from the governed successful main build"
        )
    return artifact


def extract_candidate(candidate, destination: Path, caller_sha: str):
    """Rehash the GitHub zip, every inner OCI archive, and image descriptors."""
    artifact_metadata(candidate, caller_sha)
    destination.mkdir(mode=0o700)
    archive_path = destination / "candidate.zip"
    download(
        f"repos/{REPOSITORY}/actions/artifacts/{candidate['artifact_id']}/zip",
        archive_path,
        MAX_ARCHIVE,
    )
    if checksum(archive_path) != candidate["archive_sha256"]:
        raise ValueError("Private candidate zip bytes differ")
    with zipfile.ZipFile(archive_path) as zipped:
        files = zipped.infolist()
        expected = {"api.oci.tar", "admin-web.oci.tar", "images.json"}
        if (
            len(files) != 3
            or {item.filename for item in files} != expected
            or sum(item.file_size for item in files) > MAX_UNCOMPRESSED
            or zipped.getinfo("images.json").file_size > 64 * 1024
            or any(item.is_dir() or item.flag_bits & 1 for item in files)
        ):
            raise ValueError("Candidate artifact packaging differs")
        metadata = json.loads(
            zipped.read("images.json"), object_pairs_hook=_unique_object
        )
        if (
            not isinstance(metadata, dict)
            or metadata.get("merge_sha") != MERGE
            or metadata.get("reviewed_head_sha") != HEAD
            or metadata.get("tree_sha") != TREE
            or metadata.get("caller_sha") != caller_sha
            or metadata.get("build_run_id") != candidate["run_id"]
            or metadata.get("build_attempt") != 1
            or metadata.get("platform") != "linux/arm64"
            or not isinstance(metadata.get("toolchain"), dict)
            or not isinstance(metadata.get("images"), dict)
            or set(metadata["images"]) != set(KINDS)
        ):
            raise ValueError("Candidate provenance manifest differs")
        for kind in KINDS:
            row = metadata["images"][kind]
            expected_row = candidate["images"][kind]
            if (
                row.get("image_digest") != expected_row["image_digest"]
                or row.get("archive_sha256") != expected_row["archive_sha256"]
                or row.get("archive_bytes")
                != zipped.getinfo(kind + ".oci.tar").file_size
            ):
                raise ValueError(
                    "Candidate manifest differs from approved image digests"
                )
            path = destination / (kind + ".oci.tar")
            with zipped.open(kind + ".oci.tar") as source, path.open("xb") as target:
                os.chmod(path, 0o600)
                for block in iter(lambda: source.read(1024 * 1024), b""):
                    target.write(block)
            if checksum(path) != expected_row["archive_sha256"]:
                raise ValueError("Exact candidate OCI archive differs")
            if verify_oci(path, MERGE)["image_digest"] != expected_row["image_digest"]:
                raise ValueError("Exact OCI descriptor differs")
    return metadata


def verify_builder(metadata, manifest):
    """A later publisher release must retain the exact original build identity."""
    if (
        metadata.get("central_tag") != BUILDER_TAG
        or metadata.get("central_sha") != BUILDER_SHA
        or metadata.get("caller_sha") != BUILDER_CALLER
        or metadata.get("qa_evidence") != manifest["qa_evidence"]
        or metadata.get("recipes") != manifest["recipes"]
    ):
        raise ValueError("Candidate build provenance differs from approved request")


def ecr_image_digest(kind):
    """Read exact tag identity using the publisher's existing read permission."""
    reply = json.loads(
        command(
            [
                "aws", "ecr", "batch-get-image", "--region", REGION,
                "--repository-name", "synergie/fieldzilla/production/" + kind,
                "--image-ids", "imageTag=" + MERGE, "--output", "json",
            ]
        )
    )
    images, failures = reply.get("images"), reply.get("failures")
    if (
        images == []
        and len(failures or []) == 1
        and failures[0].get("failureCode") == "ImageNotFound"
    ):
        return None
    if failures or not isinstance(images, list) or len(images) != 1:
        raise ValueError("ECR image tag readback is ambiguous")
    image_id = images[0].get("imageId", {})
    digest = image_id.get("imageDigest")
    if image_id.get("imageTag") != MERGE or not re.fullmatch(r"sha256:[0-9a-f]{64}", str(digest)):
        raise ValueError("ECR image tag identity differs")
    return digest


def verify_existing_images(manifest, candidate):
    existing = {}
    for kind in KINDS:
        expected = manifest["existing_images"][kind]
        approved = candidate["images"][kind]["image_digest"]
        actual = ecr_image_digest(kind)
        if expected is not None and expected != approved:
            raise ValueError("Recovery digest differs from approved candidate")
        if actual != expected:
            raise ValueError("Existing immutable image differs from recovery manifest")
        existing[kind] = actual
    return existing


def prepare(raw, manifest, environment, central_sha, output: Path):
    if any(environment.get(key) for key in AWS_CREDENTIAL_INPUTS):
        raise ValueError("Publication metadata preparation may not receive AWS")
    candidate = validate_manifest(manifest)
    verify_release(manifest, environment, central_sha)
    metadata = extract_candidate(
        candidate, output.parent / "checked-candidate", BUILDER_CALLER
    )
    verify_builder(metadata, manifest)
    with output.open("xb") as handle:
        os.chmod(output, 0o600)
        handle.write(raw)
    print("Exact candidate publication manifest prepared without AWS or approval")


def approved_receipt(raw, manifest, environment, comment_id):
    return ApprovalReceipt(
        api=github_api,
        raw_manifest=raw,
        operation="prepare",
        promotion_pr=915,
        comment_id=comment_id,
        expires_at=manifest["expires_at"],
        caller_sha=manifest["caller_sha"],
        run_id=environment["GITHUB_RUN_ID"],
        run_attempt=environment["GITHUB_RUN_ATTEMPT"],
    )


def validate_approved(
    raw, manifest, environment, central_sha, output: Path, comment_id: int
):
    if any(environment.get(key) for key in AWS_CREDENTIAL_INPUTS):
        raise ValueError("Candidate loading must precede AWS credentials")
    candidate = validate_manifest(manifest)
    verify_release(manifest, environment, central_sha)
    receipt = approved_receipt(raw, manifest, environment, comment_id)
    receipt.verify()
    metadata = extract_candidate(
        candidate, output / "checked-candidate", BUILDER_CALLER
    )
    verify_builder(metadata, manifest)
    with (output / "validated.json").open("x") as handle:
        os.chmod(output / "validated.json", 0o600)
        json.dump(
            {"request_sha256": hashlib.sha256(raw).hexdigest(), "metadata": metadata},
            handle,
        )
    print("Exact approved OCI candidates validated without AWS; not published")


def publish(raw, manifest, environment, central_sha, output: Path, comment_id: int):
    candidate = validate_manifest(manifest)
    verify_release(manifest, environment, central_sha)
    receipt = approved_receipt(raw, manifest, environment, comment_id)
    receipt.verify()
    validated = json.loads((output / "validated.json").read_text())
    metadata = validated.get("metadata", {})
    if (
        validated.get("request_sha256") != hashlib.sha256(raw).hexdigest()
        or metadata.get("recipes") != manifest["recipes"]
        or metadata.get("build_run_id") != candidate["run_id"]
    ):
        raise ValueError("Previously validated candidate differs")
    verify_builder(metadata, manifest)
    for kind in KINDS:
        path = output / "checked-candidate" / (kind + ".oci.tar")
        if (
            checksum(path) != candidate["images"][kind]["archive_sha256"]
            or verify_oci(path, MERGE)["image_digest"]
            != candidate["images"][kind]["image_digest"]
        ):
            raise ValueError("Loaded OCI artifact changed before publication")
    identity = json.loads(
        command(["aws", "sts", "get-caller-identity", "--output", "json"])
    )
    if identity.get("Account") != ACCOUNT or not re.fullmatch(
        rf"arn:aws:sts::{ACCOUNT}:assumed-role/{ROLE}/[A-Za-z0-9+=,.@_-]+",
        identity.get("Arn", ""),
    ):
        raise ValueError("Named image-only publisher role is required")
    for kind in KINDS:
        repository = "synergie/fieldzilla/production/" + kind
        reply = json.loads(
            command(
                [
                    "aws",
                    "ecr",
                    "describe-repositories",
                    "--region",
                    REGION,
                    "--repository-names",
                    repository,
                    "--output",
                    "json",
                ]
            )
        )
        rows = reply.get("repositories", [])
        if (
            len(rows) != 1
            or rows[0].get("imageTagMutability") != "IMMUTABLE"
            or rows[0].get("repositoryUri") != REGISTRY + "/" + kind
        ):
            raise ValueError("Named immutable ECR repository differs")
    existing = verify_existing_images(manifest, candidate)
    # The exact approval is consumed immediately before the first registry write.
    receipt.verify()
    receipt.consume()
    password = command(["aws", "ecr", "get-login-password", "--region", REGION])
    auth = output / "auth.json"
    auth_bytes = json.dumps(
        {
            "auths": {
                REGISTRY.split("/", 1)[0]: {
                    "auth": base64.b64encode(b"AWS:" + password.strip()).decode(),
                }
            },
        }
    ).encode()
    descriptor = os.open(auth, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(auth_bytes)
    published = {}
    try:
        for kind in KINDS:
            receipt.verify()
            expected = candidate["images"][kind]["image_digest"]
            if existing[kind] is None:
                digestfile = output / (kind + ".digest")
                command(
                    [
                        "skopeo", "copy", "--all", "--preserve-digests",
                        "--dest-authfile", str(auth), "--digestfile", str(digestfile),
                        "oci-archive:"
                        + str(output / "checked-candidate" / (kind + ".oci.tar")),
                        "docker://" + REGISTRY + "/" + kind + ":" + MERGE,
                    ],
                    timeout=900,
                )
                if digestfile.read_text().strip() != expected:
                    raise ValueError("Published digest differs from exact approved OCI artifact")
            if ecr_image_digest(kind) != expected:
                raise ValueError("ECR readback differs from approved image digest")
            published[kind] = expected
        output.joinpath("registry-receipt.json").write_text(
            json.dumps(
                {
                    "status": "EXACT_CANDIDATE_IMAGES_PUBLISHED_NOT_DEPLOYED",
                    "merge_sha": MERGE,
                    "candidate_artifact": candidate,
                    "digests": published,
                    "approval_receipt_id": receipt.receipt_id,
                },
                sort_keys=True,
            )
        )
    finally:
        auth.unlink(missing_ok=True)


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "validate", "publish"))
    parser.add_argument("--central-sha", required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--approval-comment-id", type=int)
    parser.add_argument("--artifact-id", type=int)
    parser.add_argument("--artifact-run-id", type=int)
    args = parser.parse_args()
    environment = dict(os.environ)
    raw = environment.get("EXECUTION_MANIFEST", "").encode()
    if len(raw) > 64 * 1024 or hashlib.sha256(raw).hexdigest() != args.manifest_sha256:
        raise ValueError("Exact publication manifest bytes differ")
    manifest = json.loads(raw, object_pairs_hook=_unique_object)
    central = Path(__file__).resolve().parents[2]
    if (
        command(["git", "rev-parse", "HEAD"], cwd=central).decode().strip()
        != args.central_sha
    ):
        raise ValueError("Executing immutable central source differs")
    if args.mode == "prepare":
        prepare(raw, manifest, environment, args.central_sha, args.output)
    else:
        if (
            not args.approval_comment_id
            or not args.artifact_id
            or not args.artifact_run_id
        ):
            raise ValueError(
                "Separate exact owner approval and prepared manifest artifact are required"
            )
        metadata = github_api(
            f"repos/{REPOSITORY}/actions/artifacts/{args.artifact_id}"
        )
        stored_raw, stored = read_manifest_artifact(
            metadata=metadata,
            archive=github_api(
                f"repos/{REPOSITORY}/actions/artifacts/{args.artifact_id}/zip"
            ),
            artifact_id=args.artifact_id,
            run_id=args.artifact_run_id,
            caller_sha=environment["GITHUB_SHA"],
            manifest_sha256=args.manifest_sha256,
        )
        if stored_raw != raw or stored != manifest:
            raise ValueError("Prepared publication manifest differs from exact request")
        if args.mode == "validate":
            args.output.mkdir(mode=0o700)
            validate_approved(
                raw,
                manifest,
                environment,
                args.central_sha,
                args.output,
                args.approval_comment_id,
            )
        else:
            publish(
                raw,
                manifest,
                environment,
                args.central_sha,
                args.output,
                args.approval_comment_id,
            )


if __name__ == "__main__":
    try:
        main()
    except (
        OSError,
        ValueError,
        RuntimeError,
        KeyError,
        TypeError,
        subprocess.TimeoutExpired,
    ) as error:
        print("Candidate publication blocked: " + str(error), file=sys.stderr)
        raise SystemExit(1) from error
