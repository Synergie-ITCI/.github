"""VLS IPL adapter, repository side: what a change means for this application.

The server side is vlsipl.sh. VLS IPL records no applied database migrations,
so a database change cannot be run or verified by the release: it is reported as
not runnable and the release refuses it.
"""

import hashlib
import re
import subprocess

DATA_FOLDERS = ("db/", "application/migrations/")
DATA_SCRIPT = re.compile(r"scripts/(install|migrate|apply)[_-][^/]*\.php")
DEPENDENCY_FILES = ("composer.json", "composer.lock")
RISK = "database change: this release cannot run or verify it"


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True).stdout


def _is_data(path):
    return path.startswith(DATA_FOLDERS) or path.lower().endswith(".sql") or bool(DATA_SCRIPT.fullmatch(path))


def data_changes(repo, old, new):
    """Return (added, edited) data changes from old to new; none of them can run."""
    added, edited = [], []
    lines = _git(repo, "-c", "core.quotepath=false", "diff", "--name-status", "--no-renames", old, new)
    for line in lines.decode().splitlines():
        status, path = line.split("\t", 1)
        if not _is_data(path):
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
