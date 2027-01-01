"""Staging receipt for ONE reviewed compatible schema expansion: the evidence compatible_expansion.verify requires, produced from real results.

Source-only draft. The receipt is built by the consumer-repository staging/QA run that has a real PostgreSQL (the central repository's own CI
deliberately has none), serialised canonically, pinned by SHA-256 in the manifest and carried as a run artifact (receipt.json). build() refuses anything
that is not an exact boolean from a measured step or a readback from the pinned in-image command. (v4's psycopg/PGOPTIONS lock probe was removed: it did not
exercise the production driver; the blocked-DDL measurement belongs to the rehearsal and must run the real command - see REHEARSAL-PROPOSAL.md.)"""
from __future__ import annotations

import hashlib
import json

import migration_command
from compatible_expansion import MAX_LOCK_TIMEOUT_MS, RECEIPT_KEYS, RECEIPT_KEYS_R1, STEPS_R1, TIER_R1, NotCompatible

STEPS = ("upgrade_ok", "api_ready_after_upgrade", "worker_task_continuity_after_upgrade", "old_api_image_redeploy_ready", "lock_blocked_ddl_failed_fast")


def build(*, run_id: int, candidate_head_sha: str, migration_blob_sha: str, mapping_blobs: dict, api_digest: str, worker_digest: str, lock_timeout_ms: int, results: dict,
          precheck: dict, command_sha256: str, availability: dict) -> dict:
    """`precheck` is the FZ_MIGRATION_PRECHECK object the pinned in-image command printed in the rehearsal (SHOW readback through asyncpg, server version, row count)."""
    if command_sha256 != migration_command.WRAPPER_SHA256:
        raise NotCompatible("the rehearsal did not run the pinned in-image migration command")
    try:
        migration_command.validate_precheck(precheck, table=str(precheck.get("table")) if isinstance(precheck, dict) else "", max_rows=10 ** 12)
    except ValueError as error:
        raise NotCompatible("the precheck readback is not the bounded asyncpg session measured by the command: %s" % error)
    if not migration_command.TABLE.match(str(precheck["table"])):
        raise NotCompatible("the precheck names no plain table")
    if set(results) != set(STEPS) or any(results[k] is not True and results[k] is not False for k in STEPS):
        raise NotCompatible("results must contain exactly the measured steps, each a boolean")
    r = {"run_id": run_id, "candidate_head_sha": candidate_head_sha, "environment": "staging", "postgres_server_version": precheck["server_version"], "driver": "asyncpg", "migration_command_sha256": command_sha256,
         "session_settings": dict(precheck["settings"]), "table_rows": {precheck["table"]: precheck["rows"]}, "table_rows_basis": precheck["rows_basis"], "table_relation_bytes": precheck["relation_bytes"], "migration_blob_sha": migration_blob_sha, "mapping_blobs": dict(mapping_blobs),
         "api_digest": api_digest, "worker_digest": worker_digest, "lock_timeout_ms": lock_timeout_ms, **{k: results[k] for k in STEPS}, "availability": availability}
    if set(r) != RECEIPT_KEYS: raise NotCompatible("receipt fields differ from the verifier's")
    if not (isinstance(lock_timeout_ms, int) and not isinstance(lock_timeout_ms, bool) and 1 <= lock_timeout_ms <= MAX_LOCK_TIMEOUT_MS):
        raise NotCompatible("lock_timeout_ms must be the bounded timeout the runner imposes")
    return r


def build_r1(*, run_id: int, candidate_head_sha: str, old_source_sha: str, migration_blob_sha: str, mapping_blobs: dict, lock_timeout_ms: int, results: dict, precheck: dict, command_sha256: str,
             dependency_versions: dict, ledger_before: list, ledger_after: list, database_superuser: bool) -> dict:
    """The R1 receipt (disposable PostgreSQL, OLD SOURCE). Truthfulness by construction: there is no digest field and no way to claim an image; the label is its own; every value is passed in
    from a measurement the rehearsal script made, and the same shape checks as the staging receipt apply to the precheck readback."""
    if command_sha256 != migration_command.LEGACY_WRAPPER_SHA256:
        raise NotCompatible("the rehearsal did not run the pinned in-image migration command")
    if not (isinstance(precheck, dict) and set(precheck) == migration_command.LEGACY_PRECHECK_KEYS and precheck["driver"] == "asyncpg"
            and precheck["settings"] == migration_command.EXPECTED_SETTINGS and isinstance(precheck["server_version"], str) and isinstance(precheck["rows"], int)
            and not isinstance(precheck["rows"], bool) and migration_command.TABLE.match(str(precheck["table"]))):
        raise NotCompatible("the precheck readback is not the bounded asyncpg session measured by the command")
    if set(results) != set(STEPS_R1) or any(results[k] is not True and results[k] is not False for k in STEPS_R1):
        raise NotCompatible("results must contain exactly the R1 measured steps, each a boolean")
    r = {"run_id": run_id, "candidate_head_sha": candidate_head_sha, "environment": TIER_R1, "postgres_server_version": precheck["server_version"], "driver": "asyncpg",
         "migration_command_sha256": command_sha256, "session_settings": dict(precheck["settings"]), "table_rows": {precheck["table"]: precheck["rows"]},
         "migration_blob_sha": migration_blob_sha, "mapping_blobs": dict(mapping_blobs), "lock_timeout_ms": lock_timeout_ms, "old_source_sha": old_source_sha, "images_measured": False,
         "dependency_versions": dict(dependency_versions), "ledger_before": list(ledger_before), "ledger_after": list(ledger_after), "database_superuser": database_superuser,
         **{k: results[k] for k in STEPS_R1}}
    if set(r) != RECEIPT_KEYS_R1: raise NotCompatible("receipt fields differ from the verifier's")
    if not (isinstance(lock_timeout_ms, int) and not isinstance(lock_timeout_ms, bool) and 1 <= lock_timeout_ms <= MAX_LOCK_TIMEOUT_MS):
        raise NotCompatible("lock_timeout_ms must be the bounded timeout the runner imposes")
    return r


def canonical(receipt: dict) -> bytes:
    return (json.dumps(receipt, sort_keys=True, separators=(",", ":")) + "\n").encode()


def receipt_sha256(receipt: dict) -> str:
    return hashlib.sha256(canonical(receipt)).hexdigest()
