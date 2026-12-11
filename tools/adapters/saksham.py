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
# Edits to already-applied migrations that were reviewed and approved, pinned to the exact bytes before
# and after. Each is never re-run: the database keeps what it applied. Any other edit is still refused.
#   010/020: saksham #239 removed a leaked LoginSSO shared secret and made the insert a disabled
#   placeholder that never overwrites an existing row. Approved by Saurabh Verma, 11 Dec 2026 (option B).
REVIEWED_EDITS = {
    "010_sso_settings": (
        "033a014d56a67b8c8ee13f1dd0f9ed0de751d1727a186f4174632202d09b5665",
        "5c016baa8dbc2de25d73bbd62841b3224b37a4c2ebdca4ca493e5f74fb27c070",
    ),
    "020_reset_sso_settings": (
        "905d6d710aa9cc7093e297963328299c537e289a08a70dde4d83d19f7c03b568",
        "aaf6765c170b2d7e021c66a863d913ec7009928fcdcbeaf654154be2fbab0dc5",
    ),
}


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
            if not _reviewed_edit(repo, old, new, path, name, status):
                edited.append(name)
            continue
        raw = _git(repo, "show", f"{new}:{path}")
        added.append({"name": name, "sha256": hashlib.sha256(raw).hexdigest(),
                      "risk": sql_risk.unsafe_statements(raw.decode("utf-8", "replace")),
                      "runnable": bool(VERSION.fullmatch(name)) and name not in UNRUNNABLE})
    return added, edited


def _reviewed_edit(repo, old, new, path, name, status):
    """True only for a modification whose before and after bytes match a pinned reviewed edit."""
    pinned = REVIEWED_EDITS.get(name)
    if status != "M" or pinned is None:
        return False
    before = hashlib.sha256(_git(repo, "show", f"{old}:{path}")).hexdigest()
    after = hashlib.sha256(_git(repo, "show", f"{new}:{path}")).hexdigest()
    return (before, after) == pinned


def dependencies_changed(repo, old, new):
    """Installed packages are not part of the artifact, so a change to them cannot be released."""
    return bool(_git(repo, "diff", "--name-only", old, new, "--", *DEPENDENCY_FILES))
