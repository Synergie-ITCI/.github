"""Muskaan adapter, repository side: what a change means for this application.

The server side is muskaan.sh. Muskaan uses CodeIgniter-style PHP migrations, one class per
file in application/migrations/, named NNN_name.php. The databases did not receive them in one
numbered sequence, so the release does not use CodeIgniter's version number: each applied
migration is recorded by name and file digest in the table `release_migrations` (created and
baselined once per database by the owner). The release runs a new migration only through the
application's `scripts/run_migrations.php <NNN_name>`, once, after a verified backup, and only
if the file matches this contract:

* added, never edited (an edit to an existing migration is always refused);
* named NNN_name.php;
* any database call that is not a plain read, table/column/index creation or insert,
  and any code that reaches outside the database, is disclosed as a risk the approval
  must accept (rolling code back never undoes it).
"""

import hashlib
import re
import subprocess

MIGRATIONS = "application/migrations/"
DEPENDENCY_FILES = ("composer.json", "composer.lock")
VERSION = re.compile(r"[0-9]{3}_[A-Za-z0-9_]+")
# Calls that only read or only add something the previous code can ignore.
LOW_RISK_CALLS = {
    "table_exists", "field_exists", "list_fields", "list_tables", "get", "get_where", "select", "from",
    "where", "where_in", "limit", "order_by", "count_all_results", "num_rows", "row", "row_array", "result",
    "result_array", "insert", "insert_batch", "add_field", "add_key", "create_table", "add_column",
    "trans_start", "trans_complete", "trans_status", "escape", "escape_str", "like", "join",
}
# A data or schema change that cannot be taken back, or code that reaches outside the database.
RISKY_CALLS = {
    "update": "updates existing rows; previous values are not kept",
    "update_batch": "updates existing rows; previous values are not kept",
    "delete": "deletes rows",
    "empty_table": "deletes every row",
    "truncate": "deletes every row",
    "drop_table": "drops a table",
    "drop_column": "drops a column",
    "modify_column": "changes a column",
    "rename_table": "renames a table",
    "set": "sets values for a write",
    "replace": "replaces rows",
}
OUTSIDE = re.compile(r"\b(exec|shell_exec|system|passthru|proc_open|popen|eval|file_put_contents|unlink|"
                     r"rename|rmdir|mkdir|curl_exec|file_get_contents|include|require|include_once|require_once)\s*\(")
DESTRUCTIVE_SQL = re.compile(r"\b(DROP|DELETE|TRUNCATE|UPDATE|ALTER|RENAME|REPLACE|GRANT|REVOKE)\b", re.I)
CALL = re.compile(r"->\s*([a-z_]+)\s*\(")


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True).stdout


def _code(source):
    """The PHP source without comments, so a risk cannot be hidden or invented in one."""
    source = re.sub(r"/\*.*?\*/", " ", source, flags=re.S)
    return re.sub(r"(?m)(^|\s)(//|#).*$", " ", source)


def risks(source):
    """Disclosed risks in one migration; empty only when every call is understood and low risk."""
    code, found = _code(source), []
    for call in sorted(set(CALL.findall(code))):
        if call in RISKY_CALLS:
            found.append(f"->{call}(): {RISKY_CALLS[call]}")
        elif call not in LOW_RISK_CALLS and call not in ("db", "dbforge", "load", "migration"):
            found.append(f"->{call}(): not understood by the release check")
    if OUTSIDE.search(code):
        found.append("calls code that reaches outside the database")
    for literal in re.findall(r"""['"]([^'"]*)['"]""", code):
        if DESTRUCTIVE_SQL.search(literal) and " " in literal.strip():
            found.append("raw SQL with a destructive or unreviewed statement")
            break
    return found


def data_changes(repo, old, new):
    """Return (added, edited) database changes from old to new, each with its digest and disclosed risk."""
    added, edited = [], []
    lines = _git(repo, "-c", "core.quotepath=false", "diff", "--name-status", "--no-renames", old, new)
    for line in lines.decode().splitlines():
        status, path = line.split("\t", 1)
        if not (path.startswith(MIGRATIONS) or path.lower().endswith(".sql")):
            continue
        if path.startswith(MIGRATIONS) and path.endswith("README.md"):
            continue
        if status != "A":
            edited.append(path)
            continue
        raw = _git(repo, "show", f"{new}:{path}")
        name = path[len(MIGRATIONS):-4] if path.startswith(MIGRATIONS) and path.endswith(".php") else path
        runnable = (path.startswith(MIGRATIONS) and path.endswith(".php") and bool(VERSION.fullmatch(name)))
        added.append({"name": name, "sha256": hashlib.sha256(raw).hexdigest(),
                      "risk": risks(raw.decode("utf-8", "replace")) if runnable else ["not a runnable migration file"],
                      "runnable": runnable})
    return sorted(added, key=lambda m: m["name"]), edited


def dependencies_changed(repo, old, new):
    """Installed packages are not part of the artifact, so a change to them cannot be released."""
    return bool(_git(repo, "diff", "--name-only", old, new, "--", *DEPENDENCY_FILES))
