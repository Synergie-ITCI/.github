"""Build one FieldZilla ECS component at the exact checked source commit."""

import base64
import hashlib
import json
import re
import subprocess
from pathlib import Path


ACCOUNT = "918870682888"
REGION = "ap-south-1"
COMPONENTS = {
    "fieldzilla-admin": "apps/admin-web",
    "fieldzilla-api": "apps/api",
}


def build(repo, sha, directory, application):
    import boto3

    if application not in COMPONENTS or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("invalid FieldZilla build scope")
    path = COMPONENTS[application]
    head = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    if head != sha:
        raise ValueError("checkout does not match the exact reviewed commit")
    ecr = boto3.client("ecr", region_name=REGION)
    component = "admin-web" if application == "fieldzilla-admin" else "api"
    component_tree = subprocess.check_output(
        ["git", "-C", str(repo), "rev-parse", f"{sha}:{path}"], text=True).strip()
    repository = f"synergie/fieldzilla/staging/{component}"
    repo_info = ecr.describe_repositories(repositoryNames=[repository])["repositories"][0]
    if repo_info["imageTagMutability"] != "IMMUTABLE":
        raise ValueError("ECR source tags must be immutable")
    try:
        ecr.describe_images(repositoryName=repository, imageIds=[{"imageTag": sha}])
    except ecr.exceptions.ImageNotFoundException:
        pass
    else:
        raise ValueError("exact source tag already exists; verify and reuse its artifact")
    auth = ecr.get_authorization_token()["authorizationData"][0]
    secret = base64.b64decode(auth["authorizationToken"]).decode().split(":", 1)[1]
    registry = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com"
    subprocess.run(["docker", "login", "--username", "AWS", "--password-stdin", registry],
                   input=secret, text=True, stdout=subprocess.DEVNULL, check=True)
    metadata = Path(directory) / "image-metadata.json"
    subprocess.run(["docker", "buildx", "build", "--platform", "linux/arm64", "--push",
                    "--provenance=false", "--sbom=false", "--metadata-file", str(metadata),
                    "--label", f"org.opencontainers.image.revision={sha}",
                    "--label", f"in.synergie.component-tree={component_tree}",
                    "--tag", f"{registry}/{repository}:{sha}", str(repo / path)], check=True)
    image_digest = json.loads(metadata.read_text())["containerimage.digest"]
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image_digest):
        raise ValueError("build returned no immutable image digest")
    actual = ecr.describe_images(repositoryName=repository, imageIds=[{"imageTag": sha}])
    if (actual["imageDetails"][0]["imageDigest"] != image_digest
            or actual["imageDetails"][0].get("imageManifestMediaType")
            != "application/vnd.oci.image.manifest.v1+json"):
        raise ValueError("published ECR digest differs from the build metadata")
    manifest = {"application": application, "source_sha": sha,
                "repository": repository, "image_digest": image_digest}
    output = Path(directory) / "candidate.json"
    output.write_text(json.dumps(manifest, sort_keys=True, separators=(",", ":")) + "\n")
    return output, hashlib.sha256(output.read_bytes()).hexdigest()
