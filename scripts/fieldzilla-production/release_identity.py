"""The identity of a record-free release: derived scope + derived migration chain + database state.

`release:<sha256>` is stored in manifest.review_authorizations.sql. The manifest digest is what the
sole approver's Gate D approval binds, so the approval binds the exact scope, migration chain (revision,
path, file SHA-256, risk tier), database revisions, source and base. Nothing is taken on trust: the
verifier re-derives the identity from GitHub evidence and the reviewed code and compares.
"""

from __future__ import annotations

import hashlib
import json
import re

from candidate_scope import verify_candidate_scope
from migration_graph import verify_database_transition
from migration_release import derive_chain

PREFIX = "release:"
IDENTITY = re.compile(r"release:[0-9a-f]{64}")


def derive_release(manifest, *, api, scope_verifier=None, chain_hooks=None, ordinary=False, binding=None):
    """Return {identity, scope, chain, database}; raise if the release is not eligible."""
    hooks = chain_hooks or {}
    staged = manifest.get("scope") == "production-images"
    if staged:
        # The image stage publishes code only: it has no database. Its identity binds the derived
        # scope, source and base; the application stage binds the chain and database separately.
        chain = []
    elif ordinary:
        pending = verify_database_transition(manifest, api=api, **{k: v for k, v in hooks.items() if k == "load"})
        if pending:
            raise ValueError("Ordinary release declares no schema change but migrations are pending")
        chain = []
    else:
        chain, added = derive_chain(manifest, api=api, **hooks)
        binding = binding or {}
        if type(binding.get("migration_count")) is not int or binding["migration_count"] != len(added):
            raise ValueError("QA migration count differs from the migrations the PR adds")
    scope = (scope_verifier or verify_candidate_scope)(manifest, api=api)
    database = None if staged else {"before": sorted(manifest["database"]["before"]),
                                    "after": sorted(manifest["database"]["after"])}
    body = {"scope": scope, "chain": chain, "database": database,
            "source_sha": manifest["application"]["source_sha"], "base_sha": manifest["base_sha"],
            "promotion_pr": manifest["promotion_pr"]}
    digest = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {"identity": PREFIX + digest, "scope": scope, "chain": chain, "database": database}


def verify_release_identity(manifest, *, api, ordinary=False, binding=None, **hooks):
    expected = manifest.get("review_authorizations")
    if (
        not isinstance(expected, dict)
        or set(expected) != {"baseline", "sql"}
        or expected["baseline"] is not None
        or not isinstance(expected["sql"], str)
        or IDENTITY.fullmatch(expected["sql"]) is None
    ):
        raise ValueError("Record-free release must bind a derived release identity")
    derived = derive_release(manifest, api=api, ordinary=ordinary, binding=binding, **hooks)
    if derived["identity"] != expected["sql"]:
        raise ValueError("Approved release scope or migration chain differs from the one derived from the reviewed code")
    return derived


def release_summary(derived):
    """Markdown for the existing approval package: exactly what the approver is approving."""
    scope = derived["scope"]
    lines = ["## Release contents (derived, bound to your approval)", "",
             f"- Release PR #{scope['release_pr']}, source `{scope['source_sha'][:12]}`, base `{scope['base_sha'][:12]}`",
             ("- Database: not part of the image stage" if derived["database"] is None else
              f"- Database: `{', '.join(derived['database']['before'])}` -> `{', '.join(derived['database']['after'])}`"),
             "- Features included (each merged with required checks passing on its exact head):"]
    for member in scope["members"]:
        lines.append(f"  - PR #{member['pr']} head `{member['head_sha'][:12]}`: {len(member['files'])} files, {len(member['commits'])} commits")
    lines.append(f"- Files changed in total: {len(scope['files'])}")
    if derived["chain"]:
        lines.append("- Migrations, in order:")
        lines += [f"  - `{c['revision']}` risk **{c['risk']}** sha256 `{c['sha256'][:16]}`" for c in derived["chain"]]
    else:
        lines.append("- Migrations: none; the live database must already be at the heads of the reviewed code")
    lines.append(f"- Release identity: `{derived['identity']}`")
    return "\n".join(lines) + "\n"
