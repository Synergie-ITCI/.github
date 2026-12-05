"""FieldZilla API component scope for ECS releases."""

import subprocess

from fieldzilla_build import build


COMPONENT = "apps/api"
MIGRATIONS = "apps/api/alembic/"


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, check=True).stdout.decode().strip()


def data_changes(repo, old, new):
    """Fail closed: migration releases require a separately reviewed data path."""
    changed = _git(repo, "diff", "--name-only", old, new, "--", MIGRATIONS)
    if changed:
        raise ValueError("API source changes migrations; ECS image-only release cannot run them")
    return [], []


def dependencies_changed(repo, old, new):
    # The Docker build installs these dependencies inside the immutable image.
    return False


def build_artifact(repo, sha, directory):
    return build(repo, sha, directory, "fieldzilla-api")
