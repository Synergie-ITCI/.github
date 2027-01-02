"""v5 (review findings F1,F3,F4,F2,F7): dual-head ledger lists, no evidence without an expansion, rehearsal workflow pinned by blob and bound to a run artifact,
receipt measured with the real driver command. Pure, fail-closed verifier for ONE reviewed compatible schema expansion inside an API-only production rollout.

The API-only runner rejects every migration and ORM-mapping change because old and new API tasks and the Worker must overlap on
one schema. A migration may overlap safely only when it is an expansion that declares, in the migration source itself, every
running build as compatible. This module decides that from pinned evidence and never from the manifest's say-so alone. It does
not run a migration; the execution step (migration_step.py, central lock/statement timeouts imposed by the runner, never by the manifest) is separate.

v2: the manifest's claims are NOT trusted. running_api_head / running_worker_head are re-derived from the source trees of the already
runtime-verified running API and Worker builds, the database's recorded head is read separately, and a staging receipt (pinned by hash)
must show this exact migration/mapping blob set was really upgraded and downgraded against the running build digests with the lock
timeout the runner imposes. Static AST checks only add a denylist; they prove nothing about behaviour on their own.
"""

from __future__ import annotations

import ast
import re
from typing import Callable

import availability_proof
import migration_assurance
import migration_command

MIGRATION_PATH = re.compile(r"(^|/)(alembic|migrations?)/|\.sql$", re.IGNORECASE)
MAPPING_PATH = re.compile(r"^apps/api/app/modules/[^/]+/models(\.py|/)")
SHARED_PATH = re.compile(
    r"^apps/api/(app/main\.py|app/core/|app/modules/[^/]+/models(\.py|/)|app/shared/"
    r"|pyproject\.toml|Dockerfile|requirements[^/]*\.txt)")
# Option P (review v6 R1/R2): the rehearsal runs from a commit ON PRODUCT MAIN (the run's own head), never from the candidate. Both maps are path -> git blob sha AT THE RUN'S OWN HEAD;
# EMPTY until a rehearsal has run and the central pin PR fills them with the blobs that actually ran, so verify() refuses by construction.
R1_WORKFLOW = ".github/workflows/fieldzilla-expansion-rehearsal.yml"
R2_WORKFLOW = ".github/workflows/fieldzilla-expansion-r2.yml"
REHEARSAL_WORKFLOWS: dict = {R1_WORKFLOW: "313d4ac095ade02f94e8343b08d789dc7ac940a0", R2_WORKFLOW: "a557e653cf381e252e80b00bd80159ec8a01f04f"}       # the workflow files (v16: both reviewed pins)
REHEARSAL_WORKFLOW_TIERS: dict = {R1_WORKFLOW: "rehearsal-ci-postgres", R2_WORKFLOW: "staging"}   # a run counts only for the tier its workflow can measure: an R1 run can never certify R2
REHEARSAL_SUPPORT_FILES: dict = {".github/rehearsal/run_rehearsal.py": "5aada94ded1ef5acdd388fa508c191911fd0e08c", ".github/rehearsal/requirements-tooling.txt": "5e2d9dd43897d5e6f94d13467081e5cfd621e3a6", ".github/rehearsal/run_r2.py": "bce37f8e193d6a60f6e2d36152dc3417a82a0b75", ".github/rehearsal/availability_proof.py": "9cccbe4e608a07eef42754c033b408332cf5d5c2", ".github/rehearsal/run_r2_aws.py": "6468c2b38a793642a035ddf2e6a7a9f89c1ccd3f", ".github/rehearsal/image_identity.py": "dea05db205f827df6ab8867f6180b8ffbcea9f16", ".github/rehearsal/r2_scripts.py": "762ad351b3ed40a2c4cb30abcaba40a2c065ed6f", ".github/rehearsal/r2_template.py": "5e620d62c06ace81a3d0e15d9ff83d9122a3816f", ".github/rehearsal/r2_providers.py": "3c1b9716486b60162078b0b8deb7309a1a30a70d"}   # the script(s) the workflow executes: all must be pinned, a workflow that runs anything unpinned is refused
TIER_STAGING, TIER_R1 = "staging", "rehearsal-ci-postgres"
TIER_EQUIVALENT = migration_assurance.ROUTE
# What the disposable-PostgreSQL tier does NOT prove, acknowledged in the owner-approved manifest (evidence) and checked here byte for byte.
RESIDUALS_R1 = ["cloudwatch_ingestion_and_300s_heartbeat_wait", "dependency_set_not_image_resolved", "old_image_not_run", "pooler_and_rds_endpoint_not_exercised", "production_environment_controls_and_row_level_security_not_exercised"]
RECEIPT_ARTIFACT_NAME = "fz-staging-receipt"
MAX_LOCK_TIMEOUT_MS = migration_command.LOCK_TIMEOUT_MS   # imposed by the pinned in-image command through asyncpg server_settings (NOT PGOPTIONS), read back in the receipt; never from the manifest
REV = re.compile(r"^[0-9]{8}_[0-9]{4}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
DENIED_CALLS = {"drop_table", "drop_column", "alter_column", "rename_table", "drop_index", "execute_sql_file"}
DENIED_SQL = re.compile(r"\b(DROP\s+(TABLE|COLUMN|SCHEMA)|TRUNCATE|DELETE\s+FROM|ALTER\s+TABLE\s+\S+\s+RENAME)\b", re.IGNORECASE)
EVIDENCE_KEYS = {"migration_path", "migration_blob_sha", "revision", "down_revision", "running_api_head", "running_worker_head", "mapping_blobs", "staging_receipt_sha256",
                 "staging_receipt", "migration_task_definition", "database_name", "database_role",
                 "database_revisions_before", "database_revisions_after", "staging_receipt_artifact", "row_check", "rehearsal_tier", "acknowledged_residuals"}
EVIDENCE_KEYS_EQUIVALENT = (EVIDENCE_KEYS - {"staging_receipt_sha256", "staging_receipt", "staging_receipt_artifact"}) | {"assurance_record_sha256"}
FACT_KEYS = {"api_schema_head", "worker_schema_head", "db_head", "api_digest", "worker_digest", "staging_receipt", "staging_receipt_sha256", "staging_run", "staging_artifact", "api_source_sha", "worker_source_sha", "availability_facts"}
FACT_KEYS_EQUIVALENT = (FACT_KEYS - {"staging_receipt", "staging_receipt_sha256", "staging_run", "staging_artifact", "availability_facts"}) | {"equivalent_record"}
# Production never downgrades an append-only audit expansion, so the receipt proves the thing production relies on instead: the RUNNING builds
# (digests below) stay ready on the upgraded schema, the previous API image can be redeployed on it (image rollback), and a blocked DDL fails fast.
# real_postgres (a constant) is gone: the receipt now carries what the in-image command measured through the real driver.
RECEIPT_KEYS = {"run_id", "candidate_head_sha", "environment", "postgres_server_version", "driver", "migration_command_sha256", "session_settings", "table_rows", "table_rows_basis", "table_relation_bytes", "migration_blob_sha", "mapping_blobs",
                "api_digest", "worker_digest", "lock_timeout_ms", "upgrade_ok", "api_ready_after_upgrade", "worker_task_continuity_after_upgrade", "old_api_image_redeploy_ready", "lock_blocked_ddl_failed_fast", "availability"}
STEPS_STAGING = ("upgrade_ok", "api_ready_after_upgrade", "worker_task_continuity_after_upgrade", "old_api_image_redeploy_ready", "lock_blocked_ddl_failed_fast")
# R1: only what a disposable PostgreSQL run on the OLD SOURCE can truthfully measure. There are NO digest fields: nothing an image would carry is claimed, and the environment label is its own.
RECEIPT_KEYS_R1 = {"run_id", "candidate_head_sha", "environment", "postgres_server_version", "driver", "migration_command_sha256", "session_settings", "table_rows", "migration_blob_sha", "mapping_blobs",
                   "lock_timeout_ms", "old_source_sha", "images_measured", "dependency_versions", "ledger_before", "ledger_after", "database_superuser",
                   "upgrade_ok", "api_ready_after_upgrade", "worker_heartbeat_log_after_upgrade", "old_source_redeploy_ready", "lock_blocked_ddl_failed_fast", "row_gate_refused"}
STEPS_R1 = ("upgrade_ok", "api_ready_after_upgrade", "worker_heartbeat_log_after_upgrade", "old_source_redeploy_ready", "lock_blocked_ddl_failed_fast", "row_gate_refused")


def receipt_keys(tier):
    return RECEIPT_KEYS_R1 if tier == TIER_R1 else RECEIPT_KEYS


class NotCompatible(RuntimeError):
    pass


def _need(condition: bool, message: str) -> None:
    if not condition:
        raise NotCompatible(message)


def _module_constants(source: str) -> tuple[dict, ast.Module]:
    tree = ast.parse(source)
    consts = {}
    for node in tree.body:
        target = None
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target, value = node.target.id, node.value
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            target, value = node.targets[0].id, node.value
        if target is not None:
            try:
                consts[target] = ast.literal_eval(value)
            except (ValueError, TypeError):
                pass
    return consts, tree


def _calls(func: ast.FunctionDef) -> set[str]:
    names = set()
    for node in ast.walk(func):
        if isinstance(node, ast.Call):
            fn = node.func
            names.add(fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else "")
    return names


def validate_evidence_shape(e) -> None:
    """Shape only, for the manifest validator (the facts-bound checks happen in verify)."""
    _need(isinstance(e, dict), "compatible_expansion must be an object")
    equivalent = e.get("rehearsal_tier") == TIER_EQUIVALENT
    _need(set(e) == (EVIDENCE_KEYS_EQUIVALENT if equivalent else EVIDENCE_KEYS), "compatible_expansion has missing or unknown fields")
    for k in ("migration_blob_sha",):
        _need(re.fullmatch(r"[0-9a-f]{40}", str(e[k])) is not None, "%s must be a git blob sha" % k)
    if not equivalent:
        _need(re.fullmatch(r"[0-9a-f]{64}", str(e["staging_receipt_sha256"])) is not None, "staging_receipt_sha256 must be SHA-256")
    for k in ("revision", "down_revision", "running_api_head", "running_worker_head"):
        _need(isinstance(e[k], str) and REV.match(e[k]), "%s must be an exact revision id" % k)
    _need(isinstance(e["mapping_blobs"], dict) and all(MAPPING_PATH.search(str(p)) and re.fullmatch(r"[0-9a-f]{40}", str(b)) for p, b in e["mapping_blobs"].items()),
          "mapping_blobs must map ORM mapping paths to blob shas")
    _need(isinstance(e["migration_path"], str) and re.search(r"^apps/api/alembic/versions/[^/]+\.py$", e["migration_path"]) is not None, "migration_path must be one Alembic revision file")
    _need(re.fullmatch(r"arn:aws:ecs:ap-south-1:918870682888:task-definition/fieldzilla-production-migration:[1-9][0-9]*", str(e["migration_task_definition"])) is not None, "migration_task_definition must be an exact production migration revision")
    for k in ("database_name", "database_role"):
        _need(isinstance(e[k], str) and re.fullmatch(r"[A-Za-z0-9_]{1,63}", e[k]) is not None, "%s must be a plain identifier" % k)
    for k in ("database_revisions_before", "database_revisions_after"):
        _need(isinstance(e[k], list) and e[k] and e[k] == sorted(set(e[k])) and all(isinstance(x, str) and REV.match(x) for x in e[k]), "%s must be the sorted, distinct alembic_version rows" % k)
    if equivalent:
        _need(isinstance(e["assurance_record_sha256"], str) and SHA256.fullmatch(e["assurance_record_sha256"]) is not None,
              "Equivalent-evidence record hash is absent")
    else:
        a = e["staging_receipt_artifact"]
        _need(isinstance(a, dict) and set(a) == {"id", "digest"} and isinstance(a["id"], int) and not isinstance(a["id"], bool) and a["id"] > 0 and DIGEST.match(str(a["digest"])),
              "staging_receipt_artifact must name one run artifact by id and sha256 digest")
    rc = e["row_check"]
    _need(isinstance(rc, dict) and set(rc) == {"table", "max_rows"} and isinstance(rc["table"], str) and migration_command.TABLE.match(rc["table"]) and isinstance(rc["max_rows"], int)
          and not isinstance(rc["max_rows"], bool) and 0 <= rc["max_rows"] <= 10_000_000, "row_check must name one plain table and a bounded row count")
    _need(e["rehearsal_tier"] in (TIER_STAGING, TIER_R1, TIER_EQUIVALENT), "The migration assurance route is unknown")
    _need(e["acknowledged_residuals"] == (RESIDUALS_R1 if e["rehearsal_tier"] == TIER_R1 else []), "acknowledged_residuals must be exactly the residual list of the route")
    if not equivalent:
        _need(isinstance(e["staging_receipt"], dict) and set(e["staging_receipt"]) == receipt_keys(e["rehearsal_tier"]), "the embedded staging receipt has missing or unknown fields")


def check_db_state(evidence: dict, attestation: dict, *, phase: str) -> None:
    """Execution-phase proof from the read-only in-image attestation (identity, privilege, revisions). phase: 'before' (old head) or 'after' (new head)."""
    _need(isinstance(attestation, dict) and set(attestation) == {"database", "role", "superuser", "bypassrls", "revisions"}, "The database attestation has missing or unknown fields")
    _need(attestation["database"] == evidence["database_name"] and attestation["role"] == evidence["database_role"], "The database identity differs from the reviewed one")
    _need(attestation["superuser"] is False and attestation["bypassrls"] is False, "The migration role is privileged")
    # F1: production holds TWO alembic_version rows (a second, independent branch head). The whole ledger is compared, never a single head.
    want = evidence["database_revisions_before" if phase == "before" else "database_revisions_after"]
    _need(sorted(attestation["revisions"]) == want and len(attestation["revisions"]) == len(want), "The database revisions are %r, not exactly %r (%s)" % (attestation["revisions"], want, phase))


def _drop_constraints_are_recreated(func: ast.FunctionDef) -> bool:
    """Every op.drop_constraint(NAME, ...) must be paired with an op.create_check_constraint(NAME, ...)/create_unique_constraint in the same upgrade().
    Static only: it cannot prove the new constraint is wider; that stays with the rehearsal (existing rows validate) and the audited review."""
    def first(call):
        a = call.args[0] if call.args else next((k.value for k in call.keywords if k.arg == "constraint_name" or k.arg == "name"), None)
        return a.value if isinstance(a, ast.Constant) and isinstance(a.value, str) else None
    dropped, made = [], set()
    for node in ast.walk(func):
        if isinstance(node, ast.Call):
            fn = node.func.attr if isinstance(node.func, ast.Attribute) else node.func.id if isinstance(node.func, ast.Name) else ""
            if fn == "drop_constraint": dropped.append(first(node))
            if fn in ("create_check_constraint", "create_unique_constraint", "create_foreign_key", "create_primary_key"): made.add(first(node))
    return all(name is not None and name in made for name in dropped)


def schema_head(sources: dict[str, str]) -> str:
    """The single Alembic head of a versions directory: the revision no other revision names as its down_revision."""
    revs, downs = set(), set()
    for text in sources.values():
        c, _ = _module_constants(text)
        r, d = c.get("revision"), c.get("down_revision")
        _need(isinstance(r, str) and REV.match(r), "A revision file has no exact revision id")
        revs.add(r)
        for x in (d if isinstance(d, tuple) else (d,)):
            if x is not None: downs.add(x)
    heads = sorted(revs - downs)
    _need(len(heads) == 1, "The source tree does not have exactly one schema head")
    return heads[0]


def check_rehearsal_run(run, *, head_sha: str, run_id: int, tier: str) -> None:
    """One rehearsal-run check shared by C2 (verify) and C5 (image scope), option P. `run` is the FACTS record expansion_facts.rehearsal_run_facts built from GitHub:
    the run itself, plus - read at the RUN'S OWN head - the blobs of the workflow and of every pinned support file, whether that head is on product main, and whether the
    pinned workflow text names this candidate. The candidate head is NOT the run head (the run is a main commit); it is bound through the workflow literal and the receipt."""
    _need(isinstance(run, dict) and run.get("id") == run_id and isinstance(run.get("head_sha"), str) and re.fullmatch(r"[0-9a-f]{40}", run["head_sha"]) is not None, "The rehearsal run is missing or has no head commit")
    _need(head_sha != "" and re.fullmatch(r"[0-9a-f]{40}", head_sha) is not None, "The candidate head is missing")
    _need(run.get("head_sha") != head_sha, "The rehearsal run head must be a product-main commit, not the candidate itself")
    _need(run.get("status") == "completed" and run.get("conclusion") == "success" and run.get("run_attempt") == 1 and run.get("event") == "workflow_dispatch",
          "The rehearsal run is not a successful first-attempt manual dispatch")
    _need(run.get("head_branch") == "main" and run.get("on_main") is True, "The rehearsal run head is not on product main")
    path = run.get("path")
    _need(isinstance(path, str) and path in REHEARSAL_WORKFLOWS, "The rehearsal run is not from a certified rehearsal workflow path")
    _need(tier in (TIER_STAGING, TIER_R1) and REHEARSAL_WORKFLOW_TIERS.get(path) == tier, "The rehearsal run's workflow cannot measure the claimed tier (a tier must be named, and the workflow must be mapped to exactly it)")
    _need(run.get("workflow_blob") == REHEARSAL_WORKFLOWS[path], "The rehearsal workflow content differs from the certified blob")
    _need(REHEARSAL_SUPPORT_FILES and run.get("support_blobs") == REHEARSAL_SUPPORT_FILES, "The rehearsal support files differ from the certified blobs")
    _need(run.get("workflow_names_candidate") == head_sha, "The certified workflow does not name this exact candidate head")


def verify(span_paths: list[str], evidence: dict | None, facts: dict | None, blob_sha_at_head: Callable[[str], str], source_at_head: Callable[[str], str], *, head_sha: str = "", require_db: bool = True, rehearsed_head_sha: str = "") -> dict:
    """Returns {} when the span has no migration or mapping change (the existing rule stands), else the verified evidence.
    `facts` come from the runner's own runtime/source reads (never from the manifest). Raises NotCompatible on anything not exactly reviewed.
    N8: `head_sha` is the RELEASE head (blobs and source are read there); `rehearsed_head_sha` (default: the same) is the commit the rehearsal actually ran against. They may differ only when the
    caller (C5) has proven the release tree equals the rehearsed tree plus exactly the reviewed rehearsal files; the receipt and the workflow literal are bound to the rehearsed head."""
    migrations = sorted({p for p in span_paths if MIGRATION_PATH.search(p)})
    shared = sorted({p for p in span_paths if SHARED_PATH.search(p)})
    if not migrations and not shared:
        _need(evidence is None, "Expansion evidence was supplied but this span needs no expansion: refusing, so evidence can never drive a migration that was not verified")
        return {}
    _need(isinstance(evidence, dict), "A migration or mapping changed but the manifest carries no reviewed expansion evidence")
    e = evidence
    equivalent = e.get("rehearsal_tier") == TIER_EQUIVALENT
    _need(set(e) == (EVIDENCE_KEYS_EQUIVALENT if equivalent else EVIDENCE_KEYS), "Expansion evidence has missing or unknown fields")
    _need(isinstance(facts, dict) and set(facts) == (FACT_KEYS_EQUIVALENT if equivalent else FACT_KEYS), "Runtime facts are missing: the expansion cannot be enabled")
    _need(migrations == [e["migration_path"]], "The span must contain exactly the one reviewed migration")
    _need(re.search(r"/alembic/versions/[^/]+\.py$", e["migration_path"]) is not None, "The reviewed migration must be one Alembic revision file")
    for r in ("revision", "down_revision", "running_api_head", "running_worker_head"):
        _need(isinstance(e[r], str) and REV.match(e[r]), "Revision identifiers must be exact revision ids")
    _need(e["down_revision"] == e["running_api_head"], "The migration must build directly on the running API's schema head")
    # --- claims bound to facts the runner derived itself
    _need(e["running_api_head"] == facts["api_schema_head"], "Claimed running API head differs from the source tree of the running API build")
    _need(e["running_worker_head"] == facts["worker_schema_head"], "Claimed running Worker head differs from the source tree of the running Worker build")
    before, after = e["database_revisions_before"], e["database_revisions_after"]
    _need(e["running_api_head"] in before and e["revision"] in after and e["revision"] not in before and e["running_api_head"] not in after,
          "The ledger lists must move exactly the running API head to the new revision")
    _need(sorted((set(before) - {e["running_api_head"]}) | {e["revision"]}) == after and len(after) == len(before),
          "Every other alembic_version row must be preserved unchanged")
    if require_db:                                  # source-time callers pass require_db=False; the execution phase proves the database (check_db_state)
        _need(sorted(facts["db_head"] or []) == before, "The database ledger is not exactly the reviewed pre-state")
    for k in ("api_digest", "worker_digest"):
        _need(isinstance(facts[k], str) and DIGEST.match(facts[k]), "Running image digests must be exact")
    mapping = e["mapping_blobs"]
    _need(isinstance(mapping, dict), "mapping_blobs must be an object")
    _need(set(shared) == set(mapping), "Every shared-path change must be pinned, and nothing else")
    for path, blob in mapping.items():
        _need(MAPPING_PATH.search(path) is not None, "Only ORM mapping files may change in an overlap (never core, startup, dependencies or recipe)")
        _need(blob_sha_at_head(path) == blob, "A pinned mapping file differs from its reviewed blob")
    _need(blob_sha_at_head(e["migration_path"]) == e["migration_blob_sha"], "The migration differs from its reviewed blob")
    source = source_at_head(e["migration_path"])
    consts, tree = _module_constants(source)
    _need(consts.get("revision") == e["revision"] and consts.get("down_revision") == e["down_revision"], "Migration revision ids differ from the evidence")
    builds = consts.get("_COMPATIBLE_BUILDS")
    _need(isinstance(builds, tuple) and builds and all(isinstance(b, str) and REV.match(b) for b in builds), "The migration declares no compatible builds")
    _need(e["running_api_head"] in builds, "The migration does not declare the running API build compatible")
    _need(e["running_worker_head"] in builds, "The migration does not declare the running Worker build compatible")
    funcs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    _need("upgrade" in funcs and "downgrade" in funcs, "The migration needs upgrade and downgrade")
    _need("_declare_sql" in _calls(funcs["upgrade"]) or "declare_sql" in _calls(funcs["upgrade"]), "upgrade() must install the compatibility statement")
    _need("withdraw_sql" in _calls(funcs["downgrade"]), "downgrade() must withdraw the compatibility statement")
    _need(not (_calls(funcs["upgrade"]) & DENIED_CALLS), "upgrade() contains a destructive operation: not an expansion")
    _need(_drop_constraints_are_recreated(funcs["upgrade"]), "upgrade() drops a constraint it does not re-create in the same revision (F7: a non-widening constraint change is not an expansion)")
    for node in ast.walk(funcs["upgrade"]):
        _need(not (isinstance(node, ast.Constant) and isinstance(node.value, str) and DENIED_SQL.search(node.value)), "upgrade() contains destructive SQL: not an expansion")
    if equivalent:
        try:
            row = migration_assurance.record_for(e, rows=[facts["equivalent_record"]])
        except migration_assurance.AssuranceRefused as error:
            raise NotCompatible(str(error)) from None
        _need(row["release_head_sha"] == head_sha and row["running_api_digest"] == facts["api_digest"]
              and row["worker_digest"] == facts["worker_digest"] and row["wrapper_sha256"] == migration_command.WRAPPER_SHA256,
              "Equivalent evidence differs from the exact release, running builds or bounded command")
        return {"migration": e["migration_path"], "revision": e["revision"], "compatible_builds": list(builds),
                "mapping_files": sorted(mapping), "lock_timeout_ms": migration_command.LOCK_TIMEOUT_MS,
                "assurance_route": TIER_EQUIVALENT}
    # --- behavioural evidence: the staging receipt (pinned by hash) for exactly this blob set and these running digests
    r = facts["staging_receipt"]
    _need(SHA256.match(str(e["staging_receipt_sha256"])) is not None and e["staging_receipt_sha256"] == facts["staging_receipt_sha256"], "The staging receipt differs from its pinned hash")
    tier = e["rehearsal_tier"]
    _need(tier in (TIER_STAGING, TIER_R1) and e["acknowledged_residuals"] == (RESIDUALS_R1 if tier == TIER_R1 else []), "The rehearsal tier or its acknowledged residuals differ from the reviewed ones")
    _need(isinstance(r, dict) and set(r) == receipt_keys(tier), "The staging receipt has missing or unknown fields")
    _need(r["environment"] == tier and isinstance(r["postgres_server_version"], str) and re.fullmatch(r"[0-9]+(\.[0-9]+)*( .*)?", r["postgres_server_version"]) is not None
          and r["driver"] == "asyncpg", "The receipt must carry a measured PostgreSQL server version and the asyncpg driver")
    _need(r["migration_command_sha256"] == (migration_command.LEGACY_WRAPPER_SHA256 if tier == TIER_R1 else migration_command.WRAPPER_SHA256), "The receipt was not measured with the pinned in-image migration command for its tier")
    _need(r["session_settings"] == migration_command.EXPECTED_SETTINGS, "The receipt's SHOW readback is not the bounded lock/statement/idle settings")
    rc = e["row_check"]
    _need(isinstance(r["table_rows"], dict) and set(r["table_rows"]) == {rc["table"]} and isinstance(r["table_rows"][rc["table"]], int) and 0 <= r["table_rows"][rc["table"]] <= rc["max_rows"],
          "The receipt's measured row count is missing or above the reviewed bound")
    if tier != TIER_R1:           # N10: the count is only evidence with its basis; a bound must follow from the reported physical size; a count must not exceed what the size can hold
        n, b = r["table_rows"][rc["table"]], r["table_relation_bytes"]
        _need(r["table_rows_basis"] in migration_command.BASES and isinstance(b, int) and not isinstance(b, bool) and b >= 0, "The receipt's row basis or relation size is missing or unknown")
        _need((n == -(-b // migration_command.BLOCK_SIZE) * migration_command.MAX_TUPLES_PER_PAGE) if r["table_rows_basis"] == "page_upper_bound" else (n <= -(-b // migration_command.BLOCK_SIZE) * migration_command.MAX_TUPLES_PER_PAGE),
              "The receipt's row figure is inconsistent with its basis and the measured relation size")
    _need(isinstance(r["run_id"], int) and not isinstance(r["run_id"], bool) and r["run_id"] > 0, "The receipt names no staging run")
    rehearsed = rehearsed_head_sha or head_sha
    _need(head_sha != "" and rehearsed != "" and r["candidate_head_sha"] == rehearsed, "The staging rehearsal was not of this exact candidate head")
    _need(e["staging_receipt"] == r, "The embedded receipt differs from the one the runner verified")
    check_rehearsal_run(facts["staging_run"], head_sha=rehearsed, run_id=r["run_id"], tier=tier)
    art, want = facts["staging_artifact"], e["staging_receipt_artifact"]
    _need(isinstance(art, dict) and art.get("id") == want["id"] and art.get("digest") == want["digest"] and art.get("run_id") == r["run_id"] and art.get("name") == RECEIPT_ARTIFACT_NAME
          and art.get("expired") is False, "The receipt is not bound to an unexpired artifact of the rehearsal run")
    _need(art.get("receipt_sha256") == e["staging_receipt_sha256"], "The artifact's receipt content differs from the pinned receipt hash")
    _need(r["migration_blob_sha"] == e["migration_blob_sha"] and r["mapping_blobs"] == mapping, "The receipt covers different migration or mapping blobs")
    if tier == TIER_STAGING:
        _need(r["api_digest"] == facts["api_digest"] and r["worker_digest"] == facts["worker_digest"], "The receipt was recorded for different running builds")
        # R2 availability: the proof is verified against facts the RUNNER derived from the release-head source and the pinned running builds; image identity is bound here to the running
        # builds, and (in C5) to the digests the protected publication route will publish, so the tested image IS the released image.
        try:
            availability_proof.verify(r["availability"], facts["availability_facts"])
        except availability_proof.AvailabilityFailed as error:
            raise NotCompatible("The R2 availability proof is refused: %s" % error) from None
        dg = r["availability"]["digests"]
        _need(dg["old_api"] == facts["api_digest"] and dg["worker"] == facts["worker_digest"], "The availability proof measured different running builds")
        _need(facts["availability_facts"]["digests"] == dg and facts["availability_facts"]["ledger_final"] == e["database_revisions_after"], "The availability facts differ from the proof's digests or the reviewed ledger")
    else:
        # R1 never ran an image: it must say so, and the only identity it can claim is the SOURCE the running API and worker were built from.
        _need(r["images_measured"] is False and re.fullmatch(r"[0-9a-f]{40}", str(r["old_source_sha"])) is not None
              and r["old_source_sha"] == facts["api_source_sha"] == facts["worker_source_sha"], "The R1 receipt must name the running build's source and claim no image")
        _need(r["database_superuser"] is False and r["ledger_before"] == e["database_revisions_before"] and r["ledger_after"] == e["database_revisions_after"],
              "The R1 receipt's measured ledger transition or role privilege differs from the reviewed one")
        dv = r["dependency_versions"]
        _need(isinstance(dv, dict) and set(dv) == {"asyncpg", "sqlalchemy", "alembic"} and all(isinstance(v, str) and re.fullmatch(r"[0-9]+(\.[0-9]+)*", v) for v in dv.values()), "The R1 receipt lacks measured driver versions")
    lt = r["lock_timeout_ms"]
    _need(isinstance(lt, int) and not isinstance(lt, bool) and 1 <= lt <= MAX_LOCK_TIMEOUT_MS, "The receipt lacks a bounded lock timeout")
    for k in (STEPS_R1 if tier == TIER_R1 else STEPS_STAGING):
        _need(r[k] is True, "The staging receipt does not show %s" % k)
    return {"migration": e["migration_path"], "revision": e["revision"], "compatible_builds": list(builds),
            "mapping_files": sorted(mapping), "lock_timeout_ms": lt}
