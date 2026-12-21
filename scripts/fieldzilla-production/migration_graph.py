"""Derive the expected database revisions from the reviewed migration graph.

Database state must not be a changing constant in governance code, and a caller
must not be able to choose its own expected revisions. The expected "after" state
of a release is the set of heads of the Alembic graph in the exact reviewed source
commit (the commit whose required checks and Gate C already passed). Anything in
`before` must be a revision that graph knows, and the migrations still pending from
`before` are exactly those the reviewed record has to cover. The live database is
then attested against these values by the executor before any change.

Nothing here executes SQL or imports application code: migration files are parsed
as data (`ast`, literals only) with strict bounds, and any surprise raises.
"""

from __future__ import annotations

import ast
import base64
import re
from dataclasses import dataclass

from execution_gate import REPOSITORY

VERSIONS = "apps/api/alembic/versions"
MAX_FILES = 400
MAX_BYTES = 262144
REVISION = re.compile(r"[0-9]{8}_[0-9]{4}")
FILE = re.compile(r"([0-9]{8}_[0-9]{4})_[A-Za-z0-9_]+\.py")
FIELDS = ("revision", "down_revision", "depends_on")


@dataclass(frozen=True)
class Migration:
    revision: str
    path: str
    parents: tuple[str, ...]  # down_revision + depends_on (order of application)
    branch_parents: tuple[str, ...] = ()  # down_revision only (what defines a head)


def _ids(value, label):
    if value is None:
        return ()
    items = (value,) if isinstance(value, str) else value
    if (
        not isinstance(items, (tuple, list))
        or not all(isinstance(item, str) and REVISION.fullmatch(item) for item in items)
        or len(set(items)) != len(items)
    ):
        raise ValueError(f"Migration {label} is not a literal revision or tuple of them")
    return tuple(items)


def parse_migration(name: str, data: bytes) -> Migration:
    """Read one migration's identity from literal module assignments only."""
    match = FILE.fullmatch(name)
    if match is None or len(data) > MAX_BYTES:
        raise ValueError("Migration file name or size is outside the reviewed convention")
    try:
        tree = ast.parse(data)
    except (SyntaxError, ValueError) as error:
        raise ValueError("Migration file is not valid Python") from error
    found: dict[str, object] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            target, value = node.target, node.value
        else:
            continue
        if isinstance(target, ast.Name) and target.id in FIELDS:
            if target.id in found:
                raise ValueError(f"Migration assigns {target.id} more than once")
            try:
                found[target.id] = ast.literal_eval(value)
            except (ValueError, SyntaxError) as error:
                raise ValueError(f"Migration {target.id} is not a literal") from error
    revision = found.get("revision")
    if (
        not isinstance(revision, str)
        or REVISION.fullmatch(revision) is None
        or revision != match.group(1)
        or "down_revision" not in found
    ):
        raise ValueError("Migration revision differs from its file name or is missing")
    down = _ids(found["down_revision"], "down_revision")
    parents = down + _ids(found.get("depends_on"), "depends_on")
    if revision in parents or len(set(parents)) != len(parents):
        raise ValueError("Migration depends on itself or repeats a parent")
    return Migration(revision, f"{VERSIONS}/{name}", parents, down)


class Graph:
    def __init__(self, migrations):
        self.revisions: dict[str, Migration] = {}
        for item in migrations:
            if item.revision in self.revisions:
                raise ValueError("Duplicate migration revision")
            self.revisions[item.revision] = item
        if not self.revisions:
            raise ValueError("Reviewed migration graph is empty")
        for item in self.revisions.values():
            if any(parent not in self.revisions for parent in item.parents):
                raise ValueError("Migration graph has a missing parent")
        self.heads = sorted(
            revision
            for revision in self.revisions
            if not any(revision in other.branch_parents for other in self.revisions.values())
        )
        self._require_acyclic()

    def _require_acyclic(self):
        """Kahn's algorithm: every revision must be orderable after all of its parents."""
        waiting = {rev: len(item.parents) for rev, item in self.revisions.items()}
        children: dict[str, list[str]] = {rev: [] for rev in self.revisions}
        for item in self.revisions.values():
            for parent in item.parents:
                children[parent].append(item.revision)
        ready = [rev for rev, count in waiting.items() if count == 0]
        ordered = 0
        while ready:
            rev = ready.pop()
            ordered += 1
            for child in children[rev]:
                waiting[child] -= 1
                if waiting[child] == 0:
                    ready.append(child)
        if ordered != len(self.revisions):
            raise ValueError("Migration graph has a cycle")
        if not any(count == 0 for count in (len(i.parents) for i in self.revisions.values())):
            raise ValueError("Migration graph has no root")

    def reachable(self, start):
        """The given revisions and everything they build on (graph is acyclic)."""
        seen, stack = set(), list(start)
        while stack:
            revision = stack.pop()
            if revision not in seen:
                seen.add(revision)
                stack.extend(self.revisions[revision].parents)
        return seen

    def branch_ancestors(self, revision):
        """Ancestors through down_revision only (the relation that defines Alembic heads)."""
        seen, stack = set(), list(self.revisions[revision].branch_parents)
        while stack:
            current = stack.pop()
            if current not in seen:
                seen.add(current)
                stack.extend(self.revisions[current].branch_parents)
        return seen

    def pending_from(self, before):
        done = self.reachable(set(before))
        return sorted(
            (item for item in self.revisions.values() if item.revision not in done),
            key=lambda item: item.revision,
        )


def load_graph(api, sha: str) -> Graph:
    """Build the graph of the exact reviewed commit through the GitHub API."""
    if re.fullmatch(r"[0-9a-f]{40}", str(sha)) is None:
        raise ValueError("Migration graph requires an exact commit")
    listing = api(f"repos/{REPOSITORY}/contents/{VERSIONS}?ref={sha}")
    if not isinstance(listing, list) or len(listing) > 1000:
        raise ValueError("Reviewed migration directory is unavailable")
    migrations = []
    for entry in listing:
        name = entry.get("name") if isinstance(entry, dict) else None
        if not isinstance(name, str) or not name.endswith(".py") or name == "__init__.py":
            continue
        blob = entry.get("sha")
        if entry.get("type") != "file" or re.fullmatch(r"[0-9a-f]{40}", str(blob)) is None:
            raise ValueError("Reviewed migration entry is malformed")
        if len(migrations) >= MAX_FILES:
            raise ValueError("Reviewed migration directory exceeds the bounded read")
        content = api(f"repos/{REPOSITORY}/git/blobs/{blob}")
        encoded = content.get("content") if isinstance(content, dict) else None
        if content.get("encoding") != "base64" or not isinstance(encoded, str) or len(encoded) > 400000:
            raise ValueError("Reviewed migration content is unavailable")
        migrations.append(
            parse_migration(name, base64.b64decode(encoded.replace("\n", ""), validate=True))
        )
    return Graph(migrations)


def verify_database_transition(manifest, *, api, load=load_graph):
    """Bind the manifest's database transition to the reviewed graph.

    Returns the migrations still pending from `before` (empty for a SQL-free release).
    Raises on any revision the reviewed graph does not explain.
    """
    database = manifest.get("database")
    source = manifest.get("application", {}).get("source_sha")
    if not isinstance(database, dict) or set(database) != {"name", "role", "before", "after"}:
        raise ValueError("Reviewed database transition is unavailable")
    before, after = database["before"], database["after"]
    for rows in (before, after):
        if (
            not isinstance(rows, list)
            or not 0 < len(rows) <= 8
            or len(set(rows)) != len(rows)
            or not all(isinstance(row, str) and REVISION.fullmatch(row) for row in rows)
        ):
            raise ValueError("Reviewed database revisions are malformed")
    graph = load(api, source)
    if sorted(after) != graph.heads:
        raise ValueError("Expected database revisions differ from the reviewed migration graph")
    unknown = [row for row in before if row not in graph.revisions]
    if unknown:
        raise ValueError("A starting database revision is not in the reviewed migration graph")
    for row in before:
        if any(row in graph.branch_ancestors(other) for other in before if other != row):
            raise ValueError("Starting database revisions are not independent heads")
    pending = graph.pending_from(before)
    if sorted(before) == sorted(after) and pending:
        raise ValueError("Migrations are pending although no schema change is declared")
    if sorted(before) != sorted(after) and not pending:
        raise ValueError("A schema change is declared but no migration is pending")
    return pending
