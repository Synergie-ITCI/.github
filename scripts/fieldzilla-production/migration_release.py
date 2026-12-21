"""Generic authorisation of a migration-bearing release from the exact reviewed code.

Historically every migration release needed a centrally issued record (and so a central PR,
framework tag and consumer re-pin) that copied the migration hashes and database revisions.
Those facts are derivable: the pending chain is the difference between the live database
revisions and the Alembic graph at the exact reviewed source commit. This module derives
the chain, binds it to an identity (`chain:<sha256>`) stored in the manifest, and so in the
Gate D approval receipt that approves the manifest digest. The human sees and approves the
exact chain; nothing is trusted from the caller.

Checks (all fail closed): exact graph at the source commit; `before` known/independent and
`after` equal to the heads; pending chain is linear, non-empty and at most CHAIN_LIMIT;
every pending migration is either an *added* file in the exact PR or byte-identical on the
base commit; the PR touches no other alembic file (no edit/rename/delete of an applied
revision); only routine (additive) migrations per alembic_risk.classify; anything destructive, irreversible,
security-sensitive or not understood keeps the audited item-by-item central review; the QA report's migration count equals the number
of migrations the PR adds.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re

from execution_gate import REPOSITORY
from alembic_risk import classify
from migration_graph import Migration, load_graph, verify_database_transition

CHAIN_LIMIT = 16
PREFIX = "chain:"
IDENTITY = re.compile(r"chain:[0-9a-f]{64}")
DELETE = re.compile(rb"\bDELETE\s+FROM\b", re.IGNORECASE)
ALEMBIC = "apps/api/alembic/"


def _read(api, path, ref):
    content = api(f"repos/{REPOSITORY}/contents/{path}?ref={ref}")
    encoded = content.get("content") if isinstance(content, dict) else None
    if content.get("type") != "file" or content.get("encoding") != "base64" or not isinstance(encoded, str):
        raise ValueError("Exact migration content is unavailable")
    return base64.b64decode(encoded.replace("\n", ""), validate=True)


def pr_files(api, number):
    files = []
    for page in range(1, 11):
        rows = api(f"repos/{REPOSITORY}/pulls/{number}/files?per_page=100&page={page}")
        if not isinstance(rows, list) or len(rows) > 100 or any(not isinstance(r, dict) for r in rows):
            raise ValueError("Exact PR file evidence is unavailable")
        files.extend(rows)
        if len(rows) < 100:
            return files
    raise ValueError("Exact PR file evidence exceeds bounded read")


def chain_identity(chain):
    body = json.dumps(chain, sort_keys=True, separators=(",", ":")).encode()
    return PREFIX + hashlib.sha256(body).hexdigest()


def derive_chain(manifest, *, api, load=load_graph, read=_read, files=pr_files):
    """Return (chain, pending) for the manifest; raise if the release is not generic-eligible."""
    database = manifest["database"]
    source = manifest["application"]["source_sha"]
    graph = load(api, source)
    pending = verify_database_transition(manifest, api=api, load=lambda *_: graph)
    if not 1 <= len(pending) <= CHAIN_LIMIT:
        raise ValueError("A migration release needs between 1 and %d pending migrations" % CHAIN_LIMIT)
    order, applied = [], set(graph.reachable(set(database["before"])))
    remaining = {item.revision: item for item in pending}
    while remaining:
        ready = sorted(r for r, item in remaining.items() if all(p in applied for p in item.parents))
        if len(ready) != 1:
            raise ValueError("Pending migrations are not one linear chain")
        revision = ready[0]
        item = remaining.pop(revision)
        if len(item.parents) != 1:
            raise ValueError("A pending migration merges or depends on several revisions")
        applied.add(revision)
        order.append(item)
    changed = files(api, manifest["promotion_pr"])
    added = set()
    for row in changed:
        names = [row.get("filename"), row.get("previous_filename")]
        if any(isinstance(n, str) and n.startswith(ALEMBIC) for n in names):
            if row.get("status") != "added" or row.get("previous_filename") or row.get("filename") in added:
                raise ValueError("The PR edits, renames or removes an existing migration file")
            added.add(row["filename"])
    chain = []
    for item in order:
        data = read(api, item.path, source)
        tier, reasons = classify(data)
        if tier != "routine" or DELETE.search(data):
            raise ValueError(
                "Pending migration %s needs the enhanced audited review (%s)"
                % (item.revision, "; ".join(reasons[:3]) or "deletes data")
            )
        if item.path not in added:
            base = read(api, item.path, manifest["base_sha"])
            if base != data:
                raise ValueError("Pending migration is neither added by the PR nor identical on its base")
        chain.append({"revision": item.revision, "path": item.path,
                      "sha256": hashlib.sha256(data).hexdigest(), "risk": tier})
    unlisted = added - {item.path for item in order}
    if unlisted:
        raise ValueError("The PR adds a migration that is not in the pending chain")
    return chain, sorted(added)


def verify_generic_migration_release(manifest, *, api, binding, **hooks):
    """The release's chain identity must equal the one derived from the reviewed code."""
    expected = manifest.get("review_authorizations")
    if not isinstance(expected, dict) or set(expected) != {"baseline", "sql"} or expected["baseline"] is not None:
        raise ValueError("Generic migration release must not use a central baseline record")
    if not isinstance(expected["sql"], str) or IDENTITY.fullmatch(expected["sql"]) is None:
        raise ValueError("Generic migration release needs a chain identity")
    chain, added = derive_chain(manifest, api=api, **hooks)
    if chain_identity(chain) != expected["sql"]:
        raise ValueError("Approved migration chain differs from the chain derived from the reviewed code")
    if type(binding.get("migration_count")) is not int or binding["migration_count"] != len(added):
        raise ValueError("QA migration count differs from the migrations the PR adds")
    return chain
