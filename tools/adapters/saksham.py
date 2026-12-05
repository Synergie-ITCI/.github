"""Saksham adapter, repository side: what a change means for this application.

The server side is saksham.sh. A different application supplies its own pair.
"""

import hashlib
import re
import subprocess
from pathlib import Path

import sql_risk

MIGRATIONS = "database/migrations/"
DEPENDENCY_FILES = ("composer.json", "composer.lock")
VERSION = re.compile(r"[0-9]{3}_[A-Za-z0-9_-]+")
# The Saksham runner expands this one name into a fixed list; it must not be passed.
UNRUNNABLE = {"015_mentor_training_session_topic"}


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True).stdout


def data_changes(repo, old, new):
    """Return (added, edited) data changes from old to new, each with digest and disclosed risk."""
    added, edited = [], []
    lines = _git(repo, "diff", "--name-status", "--no-renames", old, new, "--", MIGRATIONS)
    for line in lines.decode().splitlines():
        status, path = line.split("\t", 1)
        if not path.endswith(".sql"):
            continue
        name = path[len(MIGRATIONS):-4]
        if status != "A":
            edited.append(name)
            continue
        raw = _git(repo, "show", f"{new}:{path}")
        added.append({"name": name, "sha256": hashlib.sha256(raw).hexdigest(),
                      "risk": sql_risk.unsafe_statements(raw.decode("utf-8", "replace")),
                      "runnable": bool(VERSION.fullmatch(name)) and name not in UNRUNNABLE})
    return added, edited


def dependencies_changed(repo, old, new):
    """Installed packages are not part of the artifact, so a change to them cannot be released."""
    return bool(_git(repo, "diff", "--name-only", old, new, "--", *DEPENDENCY_FILES))
