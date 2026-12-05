"""Muskaan adapter, repository side: what a change means for this application.

The server side is muskaan.sh. The servers keep no record of applied database
migrations, so a database change cannot be run or verified by the release: it is
reported as not runnable and the release refuses it.
"""

import hashlib
import subprocess

DATA_FOLDER = "application/migrations/"
DEPENDENCY_FILES = ("composer.json", "composer.lock")
RISK = "database change: this release cannot run or verify it"


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True).stdout


def data_changes(repo, old, new):
    """Return (added, edited) data changes from old to new; none of them can run."""
    added, edited = [], []
    lines = _git(repo, "-c", "core.quotepath=false", "diff", "--name-status", "--no-renames", old, new)
    for line in lines.decode().splitlines():
        status, path = line.split("\t", 1)
        if not (path.startswith(DATA_FOLDER) or path.lower().endswith(".sql")):
            continue
        if status != "A":
            edited.append(path)
            continue
        raw = _git(repo, "show", f"{new}:{path}")
        added.append({"name": path, "sha256": hashlib.sha256(raw).hexdigest(), "risk": [RISK], "runnable": False})
    return sorted(added, key=lambda m: m["name"]), edited


def dependencies_changed(repo, old, new):
    """Installed packages are not part of the artifact, so a change to them cannot be released."""
    return bool(_git(repo, "diff", "--name-only", old, new, "--", *DEPENDENCY_FILES))
