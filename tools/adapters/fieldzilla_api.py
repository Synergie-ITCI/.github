"""FieldZilla API component scope for ECS releases."""

import ast
import hashlib
import re
import subprocess

from fieldzilla_build import build


COMPONENT = "apps/api"
VERSIONS = "apps/api/alembic/versions/"
# A change to how migrations run is not a migration: it has no rehearsal here.
RUNTIME = ("apps/api/alembic/env.py", "apps/api/alembic.ini")
NAME = re.compile(r"(\d{8}_\d{4})_[a-z0-9_]+\.py")
# These leave a transaction-wrapped upgrade, so a failure could not be undone as a whole.
NOT_ATOMIC = re.compile(r"autocommit_block|\bconcurrently\b|\bcommit\b", re.IGNORECASE)
NOTABLE = re.compile(r"\b(drop_\w+|drop\s+\w+|truncate|delete\s+from|alter\s+table|alter_column|"
                     r"rename_\w+|update\s+\w+\s+set)\b", re.IGNORECASE)


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, check=True).stdout.decode()


def _assigned(tree):
    values = {}
    for node in tree.body:
        targets = node.targets if isinstance(node, ast.Assign) else (
            [node.target] if isinstance(node, ast.AnnAssign) else [])
        for target in targets:
            if isinstance(target, ast.Name) and isinstance(node.value, ast.Constant):
                values[target.id] = node.value.value
            elif isinstance(target, ast.Name):
                values[target.id] = ...  # not a literal
    return values


def _migration(path, raw):
    """Describe one new revision. Python cannot be classified as safe, so it is always disclosed."""
    match = NAME.fullmatch(path[len(VERSIONS):])
    source = raw.decode("utf-8", "replace")
    name = match.group(1) if match else path[len(VERSIONS):]
    try:
        values = _assigned(ast.parse(source))
    except (SyntaxError, ValueError):
        values = {}
    down = values.get("down_revision")
    runnable = bool(match and values.get("revision") == name and isinstance(down, str)
                    and values.get("depends_on") is None and values.get("branch_labels") is None
                    and not NOT_ATOMIC.search(source))
    notable = sorted({" ".join(found.lower().split()) for found in NOTABLE.findall(source)})
    return {"name": name, "sha256": hashlib.sha256(raw).hexdigest(), "runnable": runnable,
            "down": down if isinstance(down, str) else None,
            "risk": ["Python migration, not automatically classified",
                     "runs while the API is live and stays applied if the release rolls back"] + notable}


# A candidate shares the staging database with code that has not got its change,
# so only additions are accepted. This reads text; review still decides meaning.
BREAKING = re.compile(r"\b(drop_\w+|drop\s+(table|column|schema|type|constraint|index|view|function)|truncate\s|"
                      r"delete\s+from|update\s+[\w.{}]+\s+set|alter_column|alter\s+column|rename_\w+|rename\s+to|"
                      r"rename\s+column)\b", re.IGNORECASE)


def revisions(repo, sha):
    """Every revision in the released source, by name."""
    found = {}
    for path in _git(repo, "ls-tree", "--name-only", sha, VERSIONS).splitlines():
        if path.endswith(".py") and NAME.fullmatch(path[len(VERSIONS):]):
            item = _migration(path, _git(repo, "show", f"{sha}:{path}").encode())
            found[item["name"]] = item
    return found


def breaking_changes(repo, old, new):
    """Files added since old whose upgrade removes or rewrites something."""
    found = []
    for path in _git(repo, "diff", "--name-only", "--diff-filter=A", old, new, "--", VERSIONS).splitlines():
        source = _git(repo, "show", f"{new}:{path}")
        if path.endswith(".py"):
            tree = ast.parse(source)
            tree.body = [node for node in tree.body
                         if not (isinstance(node, ast.FunctionDef) and node.name == "downgrade")]
            if tree.body and isinstance(tree.body[0], ast.Expr):
                tree.body = tree.body[1:]  # the description is not code
            source = ast.unparse(tree)
        if BREAKING.search(source):
            found.append(path[len(VERSIONS):])
    return found


def data_changes(repo, old, new):
    """Return (added, edited). Added revisions must form one chain or none of them runs."""
    added, edited = [], []
    listing = _git(repo, "diff", "--name-status", "--no-renames", old, new, "--", VERSIONS, *RUNTIME)
    for line in listing.splitlines():
        status, path = line.split("\t", 1)
        if status == "A" and path.startswith(VERSIONS) and path.endswith(".py"):
            added.append(_migration(path, _git(repo, "show", f"{new}:{path}").encode()))
        elif not (path.startswith(VERSIONS) and not path.endswith(".py")):
            edited.append(path)
    names = {m["name"] for m in added}
    downs = [m["down"] for m in added]
    if added and (len([d for d in downs if d not in names]) != 1 or len(set(downs)) != len(downs)):
        for migration in added:
            migration["runnable"] = False
    return sorted(added, key=lambda m: m["name"]), edited


def dependencies_changed(repo, old, new):
    # The Docker build installs these dependencies inside the immutable image.
    return False


def build_artifact(repo, sha, directory):
    return build(repo, sha, directory, "fieldzilla-api")
