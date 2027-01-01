"""R2 volume comparability (DRAFT, source only): is the staging table large enough for the staging timing evidence to say anything about production?

Inputs are AGGREGATE SIZE ONLY: the staging relation size the pinned command measured (receipt `table_relation_bytes`, RLS-independent) and ONE owner-approved production aggregate (the table's physical size in bytes).
No row sample, tenant breakdown, identifier or content is accepted: any extra key is refused. Collecting the production figure is a separate owner-approved read (not requested here); until it is supplied, the
verdict is `no_reference` and the R2 receipt may not claim comparability.
Staging evidence stays staging evidence: `labels()` is constant, and nothing here can make a staging receipt satisfy production Gate D."""
from __future__ import annotations

REFERENCE_KEYS = {"table", "production_relation_bytes", "min_ratio_percent", "approved_aggregate_only"}
MAX_BYTES = 1 << 50


def _int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def labels() -> dict:
    return {"evidence_tier": "staging", "production_gate_d_evidence": False, "claim": "request-level availability and DDL hold time on staging at the stated volume ratio only"}


def check(staging_relation_bytes, reference, *, table: str) -> dict:
    """Returns {"verdict": "comparable"|"not_comparable"|"no_reference", "ratio_percent": int|None, ...labels}. Raises ValueError for any malformed or non-aggregate reference."""
    out = dict(labels())
    if reference is None:
        return {**out, "verdict": "no_reference", "ratio_percent": None}
    if not (isinstance(reference, dict) and set(reference) == REFERENCE_KEYS and reference["table"] == table and reference["approved_aggregate_only"] is True):
        raise ValueError("the production reference must be exactly the approved aggregate size (table, bytes, minimum ratio) and nothing else")
    prod, ratio = reference["production_relation_bytes"], reference["min_ratio_percent"]
    if not (_int(prod) and 0 < prod <= MAX_BYTES and _int(ratio) and 1 <= ratio <= 100):
        raise ValueError("the production size must be a positive byte count and the minimum ratio 1..100")
    if not (_int(staging_relation_bytes) and 0 <= staging_relation_bytes <= MAX_BYTES):
        raise ValueError("the staging relation size is not a measured byte count")
    achieved = staging_relation_bytes * 100 // prod
    return {**out, "verdict": "comparable" if staging_relation_bytes * 100 >= prod * ratio else "not_comparable", "ratio_percent": achieved, "min_ratio_percent": ratio}
