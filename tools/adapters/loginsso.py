"""LoginSSO adapter, repository side: what a change means, and how the release is built.

The server side is loginsso.sh. The image is built once, on the staging job's
runner, and staging and production load those same bytes; neither host builds.
"""

import gzip
import hashlib
import json
import re
import shutil
import subprocess
import tarfile
from pathlib import Path

MIGRATIONS = "database/migrations/"
VERSION = re.compile(r"[0-9]{4}_[0-9]{2}_[0-9]{2}_[0-9]{6}_[a-z0-9_]+")
# Schema that exists in production without a migrations row. Recorded, never run.
# Pinned: the file as the first live release has it, and as reviewed for release.
# loginsso.sh holds the same names and reviewed digests.
RECORD_ONLY = {
    "2026_06_11_000001_add_blocked_at_to_users_table": (
        "bf231912abb9ce95368bafab5205f41fe15135d7a90255bd05fb02c25dca9f3d",
        "43dfd682d3e57148bb9e9806b888f6056beea541f3a40666858690c9d010b975",
    ),
    "2026_06_17_000001_create_project_user_table": (
        "fe59a563fe943ed291cb15b3191b2373c23849449dca9e4ce905fe07631a63e6",
        "a24245fa4d51c6f26c54dad17daa9c848a9aa670de79d659b8da08359ea455ce",
    ),
    "2026_06_17_000002_create_project_assignment_audits_table": (
        "15cfc0ec06b375764a1230123e0b8731d750a23d56887d0120cc224c9c0f4494",
        "fc64cc8ec946be63273863d2bd55401587838fbff4d163458807110ad295d837",
    ),
}
RISK = "Laravel migration: not classified automatically; treat as possibly irreversible"
# The reviewed compose file. Production runs it, and staging may replace it with a
# host-owned one, so a change to it needs a central review.
COMPOSE_SHA256 = "06c7edcba1574adfcea16df1b226b9a51e93101f10644869f7d9165b999de302"
PINNED = re.compile(r"\S+@sha256:[0-9a-f]{64}")
PLATFORM = "linux/amd64"


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True).stdout


def _digest(repo, ref, path):
    return hashlib.sha256(_git(repo, "show", f"{ref}:{path}")).hexdigest()


def data_changes(repo, old, new):
    """Return (added, edited) migrations from old to new, each with digest and disclosed risk."""
    added, edited = [], []
    lines = _git(repo, "diff", "--name-status", "--no-renames", old, new, "--", MIGRATIONS)
    for line in lines.decode().splitlines():
        status, path = line.split("\t", 1)
        if not path.endswith(".php"):
            continue
        name = path[len(MIGRATIONS):-4]
        pinned = RECORD_ONLY.get(name)
        if status == "A":
            digest = _digest(repo, new, path)
            runnable = digest == pinned[1] if pinned else bool(VERSION.fullmatch(name))
        elif (status == "M" and pinned
              and (_digest(repo, old, path), _digest(repo, new, path)) == pinned):
            digest, runnable = pinned[1], True  # the reviewed skip-if-present edit
        else:
            edited.append(name)
            continue
        added.append({"name": name, "sha256": digest, "risk": [] if pinned and runnable else [RISK],
                      "runnable": runnable})
    return added, edited


def dependencies_changed(repo, old, new):
    """Installed packages are inside the built image, so they are part of the tested artifact."""
    return False


def unpinned_images(dockerfile):
    """Base images not fixed by digest; earlier build stages are not images."""
    stages, unpinned = set(), []
    for line in dockerfile.splitlines():
        words = line.split()
        if not words:
            continue
        if words[0].upper() == "FROM":
            images = [w for w in words[1:] if not w.startswith("--")]
            sources = images[:1]
            if len(images) == 3 and images[1].upper() == "AS":
                stages.add(images[2])
        else:
            sources = [w.split("=", 1)[1] for w in words[1:] if w.startswith("--from=")]
        unpinned += [s for s in sources if s not in stages and not s.isdigit() and not PINNED.fullmatch(s)]
    return unpinned


def _is_settings_file(path):
    name = path.rsplit("/", 1)[-1]
    return (name == ".env" or name.startswith(".env.")) and name != ".env.example"


def _docker(*args):
    """Build output belongs in the run log; only a requested answer is returned."""
    return subprocess.run(["docker", *args], check=True, stdout=subprocess.PIPE, text=True).stdout


def build_artifact(repo, sha, directory):
    """One archive: the image built from exactly this commit, its compose file and migration list."""
    directory = Path(directory)
    tracked = _git(repo, "ls-tree", "-r", "--name-only", sha).decode().splitlines()
    secrets = [path for path in tracked if _is_settings_file(path)]
    if secrets:
        raise RuntimeError("the commit tracks settings files: " + ", ".join(secrets))
    compose = _git(repo, "show", f"{sha}:docker-compose.yml")
    if hashlib.sha256(compose).hexdigest() != COMPOSE_SHA256:
        raise RuntimeError("docker-compose.yml differs from the reviewed file; it needs a central review")
    loose = unpinned_images(_git(repo, "show", f"{sha}:Dockerfile").decode())
    if loose:
        raise RuntimeError("base images must be pinned by digest: " + ", ".join(loose))

    context = directory / "context"  # only committed files, never the runner's working copy
    context.mkdir()
    source = directory / "source.tar"
    _git(repo, "archive", "--format=tar", "-o", str(source.resolve()), sha)
    subprocess.run(["tar", "-xf", str(source), "-C", str(context)], check=True)
    image = f"loginsso-release:{sha}"
    print(_docker("build", "--platform", PLATFORM, "--pull", "--label", f"org.synergie.commit={sha}",
                  "-t", image, str(context)))
    found = _docker("run", "--rm", "--network", "none", "--entrypoint", "sh", image, "-c",
                    "find /var/www/html -path /var/www/html/vendor -prune -o "
                    "\\( -name .env -o -name '.env.*' \\) ! -name .env.example -print").split()
    if found:
        raise RuntimeError("the image contains settings files: " + ", ".join(found))

    saved, packed = directory / "image.tar", directory / "image.tar.gz"
    _docker("save", "-o", str(saved), image)
    with open(saved, "rb") as plain, gzip.open(packed, "wb", compresslevel=6) as out:
        shutil.copyfileobj(plain, out, 1 << 20)
    saved.unlink()
    manifest = {"application": "loginsso", "sha": sha, "platform": PLATFORM, "migrations": [
        {"name": path[len(MIGRATIONS):-4], "sha256": _digest(repo, sha, path)}
        for path in tracked if path.startswith(MIGRATIONS) and path.endswith(".php")]}
    (directory / "release.json").write_text(json.dumps(manifest, indent=2, sort_keys=True))
    (directory / "docker-compose.yml").write_bytes(compose)

    bundle = directory / "release.tar"
    with tarfile.open(bundle, "w") as archive:
        for name in ("release.json", "docker-compose.yml", "image.tar.gz"):
            archive.add(directory / name, arcname=name)
    digest = hashlib.sha256()
    with open(bundle, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return bundle, digest.hexdigest()
