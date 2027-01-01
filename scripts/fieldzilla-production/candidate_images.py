"""Build exact reviewed merge trees as private, unpublished OCI candidates.

The reviewed PR head supplies QA evidence. Its merge commit has the identical
Git tree and is the only commit this short-lived builder accepts. No AWS
credential, production environment, or registry operation is allowed here.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
from pathlib import Path

from application_runner import github_api
from image_artifact import checksum
from image_publication import RECIPES, SOURCE, kinds_for, validate_request
from image_runner import AWS_CREDENTIAL_INPUTS, command
from issued_windows import verify_issued_windows
from qa_policy_evidence import verify_qa_policy_evidence
from rehearsal_context import verify_candidate_image_context
import csv_image_scope

MERGE = "b42e5db02451b11f25de95c5fd0cd3bb3442ff06"
HEAD = "a4488b59f7a58e92195abb6e1196a8a1bcb9240a"
BASE = "7a3d88fc734398de6aa0f75c564e2e847057cdf7"
QA_RELEASE = "pr-qa-v1-rc460"
QA_SHA = "5ac4941de808a23218be6d18cc9949432abd3f7e"
RELEASES = {
    915: (HEAD, BASE, MERGE, QA_RELEASE, QA_SHA),
    923: (
        "c02a430e18a7f1caaf9e8ace7d8a9a7e991b30e8",
        "05284504c9d14d8d909c66b6677b77828ef484aa",
        "8f1b1d0db144bdaa46d0175934cc22cf390bba7e",
        "pr-qa-v1-rc465",
        "dc332932a55536d5e22c5a37ff9c21ce8662b82f",
    ),
    929: (
        "62524b28e24605f68f63a6c4a6d51886f98bf179",
        "8438a407d843fa614d647bb0278bbc4d32fa1c83",
        "b9250ebec78cba1e547a871c181a32ea4fc7b9d6",
        "pr-qa-v1-rc469",
        "0ed244f0ea555ea8b65f42d54eb9860dc7f121ba",
    ),
    935: (
        "1d3808784bb680865b191270216bdf8adf9aee12",
        "afb04094cb244f3eb71e458e1905b99ba5846ef0",
        "c17b8bee0b9bdd8eed6acd57681411b20cfe6812",
        "pr-qa-v1-rc469",
        "0ed244f0ea555ea8b65f42d54eb9860dc7f121ba",
    ),
    938: (
        "3f59300c6168e4251e44c2657738fb0c4c94d3b6",
        "5780d538c7d7644a7a596b6caece4711c7cab695",
        "64146d2a964541e0a5cafd9e0074e1d09b0bd43f",
        "pr-qa-v1-rc473",
        "7a75dac6174d74068559630fd9f6c8f8c5adcf4b",
    ),
    957: (
        "4762aa41fba978516817e5161f1f099c340be544",
        "31b23702172e7eb27682d8c577cb685a426a7a02",
        "c5104868b5b72e5eaa012e5cac38fd1719d7079f",
        "pr-qa-v1-rc479",
        "415895084b3073518ea46a6f1a4a301c9765c41c",
    ),
    966: (
        "44afd49d05d150b3dcd6808dd24724f0642b7392",
        "e217853031a90ae876736477be5abe5447e0b140",
        "03acee5f1f8f548f401a99d61f3d733d80edcda1",
        "pr-qa-v1-rc485",
        "79391122b5dce032ca7ffee15e0ae0800e15b86c",
    ),
    983: (
        "a374e017873ee0ba2a230a6fea6577cbbc61df49",
        "caa81ac95920cec36fb9022d4d1418f458f15fea",
        "ac8444afe57952477ec3f19a6e7161e358c8be6d",
        "pr-qa-v1-rc489",
        "ade6d1dc69fa8a424a285e6964fa61fdeffb6a60",
    ),
    988: (
        "a3f0e75aa6bded702a8f8b3bbdd5c7b764d7218f",
        "da393efb0c28cd43384c5369a503394670cdd401",
        "0c9fca69552487169863e0044e762302cbdd6a45",
        "pr-qa-v1-rc493",
        "f7387fe9020328268323261f04b6a51eda33cec6",
    ),
    974: (
        "d87e6471d98bbcb5c72d5981dfdc516d01d54d57",
        "67c0a83b81b5c01043212ea0787fddac0ec9d7d2",
        "118203cc1d9ddf3c9c306c8fc28a82545555aefd",
        "pr-qa-v1-rc497",
        "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
    ),
    1007: (
        "3a4d4c18947bd5a866719bfd39cfbf1c7c73447d",
        "7a789447796d3c1e026d7535a0f7742f2f8e4f55",
        "3733b0568812462683b8131903a9495b7b8e6eb8",
        "pr-qa-v1-rc497",
        "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
    ),
    1005: (
        "235d86ffcadd8a631fb78b99bb53972bea773d6e",
        "0e2c70e4db13d4060a801d3db8bfd37fa8dd6cee",
        "7a789447796d3c1e026d7535a0f7742f2f8e4f55",
        "pr-qa-v1-rc500",
        "8f698fc846262d1e55f7683d387681ee81fdbb66",
    ),
    1023: (
        "d74bd2d55e3e66923b7759a77dac476550aea52f",
        "68c54e032df1d04030a677291756ca3c6cfbe4e0",
        "8b28ff26cba8e54ca61e156004621b46bb7c1156",
        "pr-qa-v1-rc497",
        "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
    ),
    1026: (
        "df3da189ef486f315b301c135ad5bdd122db3e34",
        "735a5f4165fd3baca8e7aa7cbe407175cecc0351",
        "0eeb6ecac6294f82f32f6ff6494dc12586994fac",
        "pr-qa-v1-rc497",
        "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
    ),
    1039: (
        "10c4563dfd72b8e0448409f19ddd28935d1db95d",
        "86741be9c9f7b6ab11e91f62188803357dede72e",
        "6201770cb73295c19c06e1ec7b590eb73f6a0acc",
        "pr-qa-v1-rc497",
        "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
    ),
    1042: (
        "330501a3d1a7b4fc79f7716450a1ffa34ab4b5e8",
        "6201770cb73295c19c06e1ec7b590eb73f6a0acc",
        "9179030ddfb34de96dc47709a0f7cba34c51d7c3",
        "pr-qa-v1-rc497",
        "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
    ),
    1051: (
        "e930f84ef0078053e25fd00f510446259b3ab05d",
        "ce7bc228d36127cdf3f9a1e53d39e598a6652d42",
        "02752949250793224bb60d4d56342be91e5b1fee",
        "pr-qa-v1-rc497",
        "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
    ),
    1048: (
        "a771d7f80fbbe43e20066fedf220a5256e5b4f89",
        "02752949250793224bb60d4d56342be91e5b1fee",
        "65c48ec6ea7428d046da15d2a8b7fdcda3bd2f7c",
        "pr-qa-v1-rc497",
        "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
    ),
    1059: (
        "28a2f7ee53fb5cb9cd61581509ecbcb1a009331f",
        "df352f70353d44d495b29437683775390b9fcfab",
        "7e9312cf32d395d48be4b1def39535d3b2e9a1a3",
        "pr-qa-v1-rc497",
        "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
    ),
    1049: (
        "059c4360628015ec16faf6e1370732b4412fac02",
        "4101ec0e5f0461b307a5cb6e1cd98c9e5e3d5b5f",
        "e2ed5a5f1ffcc3fc08842eb2f193316fae2d8524",
        "pr-qa-v1-rc497",
        "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
    ),
}
# The volunteer-CSV release is the merged PR #1434 (never the open draft #1428). Its QA fields stay None until the owner-produced QA release is bound in csv_image_scope.PENDING, so every
# manifest is refused (verify_release compares them) until then; head/base/merge are the constants proven from git.
RELEASES[csv_image_scope.CSV_PR] = csv_image_scope.build_tuple()
MAX_IMAGE = 4 * 1024**3
MAX_JSON = 1024 * 1024
OCI_IMAGE = "application/vnd.oci.image.manifest.v1+json"
OCI_INDEX = "application/vnd.oci.image.index.v1+json"


def digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def checked_json(data: bytes):
    if len(data) > MAX_JSON:
        raise ValueError("OCI metadata exceeds the bounded read")

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate OCI metadata key")
            result[key] = value
        return result

    return json.loads(data, object_pairs_hook=unique)


def verify_oci(path: Path, source: str) -> dict:
    """Hash every archive member and verify the single runnable ARM64 image."""
    if (
        not path.is_file()
        or path.is_symlink()
        or not 0 < path.stat().st_size <= MAX_IMAGE
    ):
        raise ValueError("OCI candidate size or file type differs")
    with tarfile.open(path, "r:") as archive:
        members = archive.getmembers()
        entries = {}
        for member in members:
            # BuildKit's OCI tar includes the standard layout directories. They
            # are inert; only exact named regular files are ever read.
            name = member.name.removeprefix("./")
            if member.isdir():
                if (
                    name.rstrip("/") not in {"", ".", "blobs", "blobs/sha256"}
                    or member.size
                ):
                    raise ValueError("OCI candidate contains an unexpected directory")
                continue
            if (
                not member.isfile()
                or member.size < 0
                or name not in {"oci-layout", "index.json"}
                and not re.fullmatch(r"blobs/sha256/[0-9a-f]{64}", name)
                or name in entries
            ):
                raise ValueError(
                    "OCI candidate contains unsupported or duplicate files"
                )
            entries[name] = member
        if len(entries) < 4 or not {"oci-layout", "index.json"} <= entries.keys():
            raise ValueError("OCI candidate entries are missing or duplicated")

        def read(name):
            member = entries.get(name)
            if member is None or member.size > MAX_JSON:
                raise ValueError("Required OCI metadata blob is missing or oversized")
            return archive.extractfile(member).read()

        if checked_json(read("oci-layout")) != {"imageLayoutVersion": "1.0.0"}:
            raise ValueError("OCI layout version differs")
        for name, member in entries.items():
            if not name.startswith("blobs/sha256/"):
                continue
            checksum = hashlib.sha256()
            with archive.extractfile(member) as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    checksum.update(block)
            if checksum.hexdigest() != name.rsplit("/", 1)[1]:
                raise ValueError("OCI blob checksum differs")
        index = checked_json(read("index.json"))
        roots = index.get("manifests") if isinstance(index, dict) else None
        if (
            not isinstance(index, dict)
            or index.get("schemaVersion") != 2
            or not isinstance(roots, list)
            or len(roots) != 1
        ):
            raise ValueError("OCI candidate must contain one exact root descriptor")
        root = roots[0]
        if not isinstance(root, dict) or not re.fullmatch(
            r"sha256:[0-9a-f]{64}", str(root.get("digest"))
        ):
            raise ValueError("OCI root digest is invalid")
        runnable = []

        def visit(descriptor, depth=0):
            if depth > 2 or not isinstance(descriptor, dict):
                raise ValueError("OCI manifest nesting differs")
            name = "blobs/sha256/" + str(descriptor.get("digest", "")).removeprefix(
                "sha256:"
            )
            raw = read(name)
            if digest(raw) != descriptor.get("digest") or len(raw) != descriptor.get(
                "size"
            ):
                raise ValueError("OCI descriptor does not bind its exact blob")
            body = checked_json(raw)
            if not isinstance(body, dict):
                raise TypeError("OCI descriptor body differs")
            media = descriptor.get("mediaType")
            if media == OCI_INDEX:
                if body.get("schemaVersion") != 2 or not isinstance(
                    body.get("manifests"), list
                ):
                    raise ValueError("Nested OCI index differs")
                for child in body["manifests"]:
                    visit(child, depth + 1)
            elif media == OCI_IMAGE:
                if body.get("schemaVersion") != 2 or not isinstance(
                    body.get("layers"), list
                ):
                    raise ValueError("OCI image manifest differs")
                for layer in body["layers"]:
                    if not isinstance(layer, dict):
                        raise TypeError("OCI layer descriptor differs")
                    layer_name = "blobs/sha256/" + str(
                        layer.get("digest", "")
                    ).removeprefix("sha256:")
                    if layer_name not in entries or entries[
                        layer_name
                    ].size != layer.get("size"):
                        raise ValueError(
                            "OCI image layer is missing or has the wrong size"
                        )
                config = body.get("config", {})
                config_raw = read(
                    "blobs/sha256/"
                    + str(config.get("digest", "")).removeprefix("sha256:")
                )
                if digest(config_raw) != config.get("digest") or len(
                    config_raw
                ) != config.get("size"):
                    raise ValueError("OCI image config differs")
                payload = checked_json(config_raw)
                labels = payload.get("config", {}).get("Labels", {}) or {}
                if (
                    payload.get("os") == "linux"
                    and payload.get("architecture") == "arm64"
                ):
                    if (
                        labels.get("org.opencontainers.image.revision") != source
                        or labels.get("org.opencontainers.image.source") != SOURCE
                    ):
                        raise ValueError("OCI image source labels differ")
                    runnable.append(descriptor["digest"])
            else:
                raise ValueError("Unsupported OCI descriptor media type")

        visit(root)
        if len(runnable) != 1:
            raise ValueError("OCI candidate must have one runnable ARM64 image")
    return {"image_digest": root["digest"], "arm64_digest": runnable[0]}


def verify_release(manifest, environment, central_sha):
    validate_request(manifest)
    identity = RELEASES.get(manifest.get("promotion_pr"))
    if identity is None:
        raise ValueError("Candidate build is outside the exact reviewed releases")
    head, base, merge, qa_release, qa_sha = identity
    if qa_release is None or qa_sha is None:
        raise ValueError("Candidate build QA release is not bound for this release")
    if (
        manifest["application"]["source_sha"] != head
        or manifest["base_sha"] != base
        or manifest["qa_evidence"]["policy_release"] != qa_release
        or manifest["qa_evidence"]["policy_sha"] != qa_sha
        or (environment.get("CANDIDATE_ARTIFACT_NAME") is not None and
            environment["CANDIDATE_ARTIFACT_NAME"] !=
            f"fieldzilla-pr{manifest['promotion_pr']}-candidate-images-{merge}")
        or any(environment.get(key) for key in AWS_CREDENTIAL_INPUTS)
        or environment.get("GITHUB_RUN_ATTEMPT") != "1"
    ):
        raise ValueError("Candidate build is outside the exact reviewed release")
    checks = verify_candidate_image_context(
        manifest=manifest,
        environment=environment,
        api=github_api,
        central_checkout_sha=central_sha,
    )
    policies = verify_qa_policy_evidence(manifest, checks=checks, api=github_api)
    # Build stage: only what exists before the build (csv_image_scope phase "prebuild"); artifact, digests, builder provenance and rehearsal are required by publication and Gate D.
    verify_issued_windows(manifest, api=github_api, activated_policies=policies, scope_phase="prebuild")
    pr = github_api(
        f"repos/Synergie-ITCI/programme-management-platform/pulls/{manifest['promotion_pr']}"
    )
    if pr.get("merge_commit_sha") != merge:
        raise ValueError("Approved merge SHA differs")
    commits = [
        github_api(
            "repos/Synergie-ITCI/programme-management-platform/git/commits/" + sha
        )
        for sha in (head, merge)
    ]
    parents = commits[1].get("parents", [])
    if (
        commits[0].get("tree", {}).get("sha") != commits[1].get("tree", {}).get("sha")
        or not isinstance(parents, list)
        or len(parents) != 2
        or parents[1].get("sha") != head
    ):
        raise ValueError("Merge tree differs from the exact QA-reviewed head")


def build(manifest, candidate: Path, output: Path, environment: dict):
    head, _, merge, _, _ = RELEASES[manifest["promotion_pr"]]
    if command(
        ["git", "rev-parse", "HEAD"], cwd=candidate
    ).decode().strip() != merge or command(
        ["git", "status", "--porcelain"], cwd=candidate
    ):
        raise ValueError("Candidate checkout is not the clean approved merge")
    output.mkdir(mode=0o700)
    toolchain = {
        "docker": command(["docker", "--version"]).decode().strip(),
        "buildx": command(["docker", "buildx", "version"]).decode().strip(),
    }
    metadata = {
        "merge_sha": merge,
        "reviewed_head_sha": head,
        "tree_sha": command(["git", "rev-parse", "HEAD^{tree}"], cwd=candidate)
        .decode()
        .strip(),
        "caller_sha": manifest["caller_sha"],
        "central_tag": manifest["central_tag"],
        "central_sha": manifest["central_sha"],
        "qa_evidence": manifest["qa_evidence"],
        "recipes": manifest["recipes"],
        "build_run_id": int(environment["GITHUB_RUN_ID"]),
        "build_attempt": 1,
        "platform": "linux/arm64",
        "toolchain": toolchain,
        "images": {},
    }
    build_environment = {
        key: environment[key]
        for key in ("PATH", "HOME", "TMPDIR")
        if key in environment
    }
    config = Path(environment["RUNNER_TEMP"]) / "fieldzilla-candidate-docker-config"
    if Path(environment.get("DOCKER_CONFIG", "")) != config or not config.is_dir():
        raise ValueError("Build requires the isolated credential-free Docker config")
    build_environment["DOCKER_CONFIG"] = str(config)
    if environment.get("BUILDX_BUILDER"):
        build_environment["BUILDX_BUILDER"] = environment["BUILDX_BUILDER"]
    for kind in kinds_for(manifest):
        recipe = candidate / RECIPES[kind]
        if (
            recipe.is_symlink()
            or hashlib.sha256(recipe.read_bytes()).hexdigest()
            != manifest["recipes"][kind]["sha256"]
        ):
            raise ValueError("Approved image recipe differs")
        tracked = command(
            ["git", "ls-tree", "-r", "HEAD", "--", "apps/" + kind], cwd=candidate
        ).splitlines()
        if any(row.startswith(b"120000 ") for row in tracked):
            raise ValueError("Candidate image context contains tracked symlinks")
        path = output / (kind + ".oci.tar")
        command(
            [
                "docker",
                "buildx",
                "build",
                "--platform",
                "linux/arm64",
                "--output",
                "type=oci,dest=" + str(path),
                "--label",
                "org.opencontainers.image.revision=" + merge,
                "--label",
                "org.opencontainers.image.source=" + SOURCE,
                "--file",
                str(recipe),
                str(candidate / "apps" / kind),
            ],
            env=build_environment,
            timeout=1800,
        )
        result = verify_oci(path, merge)
        metadata["images"][kind] = {
            **result,
            "archive_sha256": checksum(path),
            "archive_bytes": path.stat().st_size,
            "recipe_sha256": manifest["recipes"][kind]["sha256"],
        }
    # A revoked authorization or advanced caller must stop before artifact upload.
    verify_release(manifest, environment, manifest["central_sha"])
    with (output / "images.json").open("x") as handle:
        os.chmod(output / "images.json", 0o600)
        json.dump(metadata, handle, sort_keys=True, indent=2)
    return metadata


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--central-sha", required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    environment = dict(os.environ)
    raw = environment.get("EXECUTION_MANIFEST", "").encode()
    if hashlib.sha256(raw).hexdigest() != args.manifest_sha256 or len(raw) > 64 * 1024:
        raise ValueError("Exact bounded image request differs")
    manifest = checked_json(raw)
    central = Path(__file__).resolve().parents[2]
    if (
        command(["git", "rev-parse", "HEAD"], cwd=central).decode().strip()
        != args.central_sha
    ):
        raise ValueError("Executing central checkout differs")
    verify_release(manifest, environment, args.central_sha)
    build(manifest, args.candidate, args.output, environment)
    print("Exact reviewed OCI candidates built and verified without AWS or publication")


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
        print("Candidate image build blocked: " + str(error), file=sys.stderr)
        raise SystemExit(1) from error
