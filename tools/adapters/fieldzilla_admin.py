"""FieldZilla Admin release scope.

The Admin is a separately built ECS component. A release of it never carries
API migrations, Worker code, or another component's dependency changes.
"""

import subprocess

from fieldzilla_build import build


COMPONENT = "apps/admin-web"


def _git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, check=True
    ).stdout.decode().strip()


def component_tree(repo, sha):
    """Git object ID of exactly the Admin build context at a reviewed commit."""
    return _git(repo, "rev-parse", f"{sha}:{COMPONENT}")


def data_changes(repo, old, new):
    """The Admin image has no database migration path."""
    return [], []


def dependencies_changed(repo, old, new):
    """npm dependencies are installed inside the tested immutable Docker image."""
    return False


def build_artifact(repo, sha, directory):
    return build(repo, sha, directory, "fieldzilla-admin")
