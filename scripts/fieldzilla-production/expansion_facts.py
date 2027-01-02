"""Facts for compatible_expansion.verify that the runner derives itself (never from the manifest's say-so).

Source heads come from the source trees of the already runtime-verified running API and Worker builds (prior_source_sha and
worker_source_sha are proven against the live images by the existing snapshot). The database head and either an R2 receipt or
an independently reviewed equivalent-evidence record must be supplied by their own reviewed steps. Missing facts refuse."""
from __future__ import annotations

import base64
import re
import hashlib
import io
import json
import zipfile

import availability_proof
import migration_assurance
import migration_command
from compatible_expansion import NotCompatible, RECEIPT_ARTIFACT_NAME, schema_head
from staging_receipt import canonical

VERSIONS_DIR = "apps/api/alembic/versions"
MAX_FILES = 400


def versions_at(github_api, repository: str, sha: str) -> dict[str, str]:
    listing = github_api(f"repos/{repository}/contents/{VERSIONS_DIR}?ref={sha}")
    if not isinstance(listing, list) or not listing or len(listing) > MAX_FILES:
        raise NotCompatible("The migration directory listing is missing or too large to trust")
    out = {}
    for row in listing:
        if not str(row.get("name", "")).endswith(".py") or row.get("type") != "file": continue
        blob = github_api(f"repos/{repository}/contents/{row['path']}?ref={sha}")
        out[row["path"]] = base64.b64decode(blob.get("content", "")).decode()
    return out


CANDIDATE_LITERAL = re.compile(r'^\s*CANDIDATE_HEAD:\s*"([0-9a-f]{40})"\s*$', re.MULTILINE)


def rehearsal_run_facts(github_api, repository: str, run_id, main_branch: str = "main") -> dict:
    """The rehearsal run as GitHub reports it (not as the receipt claims it), option P: the run's OWN head commit must be on product main, and the workflow and its support
    files are read AT THAT HEAD (their blobs, and the candidate literal inside the workflow text). Shared by C2 (collect) and C5 (image scope)."""
    from compatible_expansion import REHEARSAL_SUPPORT_FILES
    if not isinstance(run_id, int) or isinstance(run_id, bool) or run_id <= 0:
        raise NotCompatible("The staging receipt names no run")
    run = github_api(f"repos/{repository}/actions/runs/{run_id}")
    if not isinstance(run, dict) or run.get("repository", {}).get("full_name") != repository:
        raise NotCompatible("The staging run is not in the product repository")
    head = run.get("head_sha")
    out = {k: run.get(k) for k in ("id", "head_sha", "head_branch", "conclusion", "run_attempt", "path", "event", "status")}
    if not (isinstance(head, str) and re.fullmatch(r"[0-9a-f]{40}", head) and isinstance(run.get("path"), str)):
        return dict(out, on_main=False, workflow_blob=None, support_blobs={}, workflow_names_candidate=None)
    cmp_ = github_api(f"repos/{repository}/compare/{head}...{main_branch}")
    out["on_main"] = bool(isinstance(cmp_, dict) and cmp_.get("status") in ("ahead", "identical") and cmp_.get("behind_by") == 0)   # main is at or ahead of the run head: the run head is an ancestor
    wf = github_api(f"repos/{repository}/contents/{run['path']}?ref={head}")
    out["workflow_blob"] = wf.get("sha") if isinstance(wf, dict) else None
    try:
        text = base64.b64decode(wf.get("content", "")).decode()
    except Exception:                                            # noqa: BLE001
        text = ""
    found = CANDIDATE_LITERAL.findall(text)
    out["workflow_names_candidate"] = found[0] if len(found) == 1 else None
    out["support_blobs"] = {path: (github_api(f"repos/{repository}/contents/{path}?ref={head}") or {}).get("sha") for path in sorted(REHEARSAL_SUPPORT_FILES)}
    return out


def staging_artifact(github_api, repository: str, artifact_id, run_id) -> dict:
    """The run artifact that carries the receipt, as GitHub reports it, with the receipt re-read from the archive itself (one file, bounded size)."""
    if not isinstance(artifact_id, int) or isinstance(artifact_id, bool) or artifact_id <= 0:
        raise NotCompatible("The receipt names no artifact")
    meta = github_api(f"repos/{repository}/actions/artifacts/{artifact_id}")
    if not isinstance(meta, dict) or meta.get("size_in_bytes", 1 << 30) > 64 * 1024 or meta.get("workflow_run", {}).get("id") != run_id:
        raise NotCompatible("The receipt artifact is missing, oversized or from a different run")
    archive = github_api(f"repos/{repository}/actions/artifacts/{artifact_id}/zip")
    if not isinstance(archive, (bytes, bytearray)) or meta.get("digest") != "sha256:" + hashlib.sha256(archive).hexdigest():
        raise NotCompatible("The receipt artifact archive does not match the digest GitHub reports for it")      # N6: metadata digest is compared with the bytes actually read
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as z:
            names = z.namelist()
            if names != ["receipt.json"] or z.getinfo("receipt.json").file_size > 64 * 1024:
                raise NotCompatible("The receipt artifact must contain exactly one small receipt.json")
            receipt = json.loads(z.read("receipt.json"))
    except (zipfile.BadZipFile, ValueError, TypeError) as error:
        raise NotCompatible("The receipt artifact is not readable") from error
    return {"id": meta.get("id"), "digest": meta.get("digest"), "run_id": run_id, "name": meta.get("name"), "expired": meta.get("expired"),
            "receipt_sha256": hashlib.sha256(canonical(receipt)).hexdigest()}


API_PATHS = {"api": "apps/api/app/modules/reporting/api.py", "service": "apps/api/app/modules/reporting/service.py",
             "repository": "apps/api/app/modules/reporting/repository.py", "loop": "apps/api/app/worker/loop.py"}


PG_VERSION = "16.13"          # the staging-class server version (read-only audit 31 Dec 2026: staging RDS fieldzilla, PostgreSQL 16.13); the isolated copy must match it exactly


def availability_facts(github_api, repository: str, release_head_sha: str, *, candidate_digests: dict, candidate_archives: dict, running_api_digest: str, worker_digest: str,
                       ledger_before: list, ledger_final: list, candidate_artifact: dict, staging_catalog_fingerprint: str) -> dict:
    """Facts for the R2 availability proof, derived by the RUNNER from the release-head source (worker loop interval, class R request chain) and the digests it holds: the candidate
    api/admin digests are the ones C5 pins for the protected publication, so a proof about any other image cannot verify."""
    def text(path):
        blob = github_api(f"repos/{repository}/contents/{path}?ref={release_head_sha}")
        if not isinstance(blob, dict) or blob.get("encoding", "base64") != "base64":
            raise NotCompatible("A source file needed for the availability facts is unavailable")
        return base64.b64decode(blob.get("content", "")).decode()
    src = {k: text(v) for k, v in API_PATHS.items()}
    try:
        versions = versions_at(github_api, repository, release_head_sha)
        schema = {"chain_pre": availability_proof.chain_fingerprint(versions, list(ledger_before)), "chain_post": availability_proof.chain_fingerprint(versions, list(ledger_final)),
                  "staging_catalog_post": staging_catalog_fingerprint}
    except availability_proof.AvailabilityFailed as error:
        raise NotCompatible("The migration chain is not derivable from source: %s" % error) from None
    try:
        interval = availability_proof.derive_worker_loop_interval(src["loop"])
    except availability_proof.AvailabilityFailed as error:
        raise NotCompatible("Worker loop interval is not derivable from source: %s" % error) from None
    return {"digests": {"api": candidate_digests["api"], "admin": candidate_digests["admin"], "worker": worker_digest, "old_api": running_api_digest},
            "ledger_final": list(ledger_final), "ledger_before": list(ledger_before), "worker_loop_interval_s": interval,
            "archives": {"api": candidate_archives["api"], "admin": candidate_archives["admin"]}, "wrapper_sha256": migration_command.WRAPPER_SHA256, "pg_version": PG_VERSION,
            "class_r_source_ok": availability_proof.class_r_reads_report_exports(src["api"], src["service"], src["repository"]),
            "artifact": dict(candidate_artifact), "schema": schema}


def collect(manifest: dict, github_api, repository: str, release_head_sha: str = "", candidate_digests: dict | None = None, candidate_archives: dict | None = None, candidate_artifact: dict | None = None, staging_catalog_fingerprint: str | None = None) -> dict:
    """Source-time facts (database head is proven later, at execution, by check_db_state). The staging receipt is read from the manifest the
    owner approves by hash, canonicalised, hashed, and its run is re-read from GitHub. NotCompatible if the evidence is absent."""
    evidence = manifest.get("compatible_expansion")
    if isinstance(evidence, dict) and evidence.get("rehearsal_tier") == migration_assurance.ROUTE:
        try:
            row = migration_assurance.record_for(evidence)
            migration_assurance.need(row["repository"] == repository
                                     and row["promotion_pr"] == manifest.get("promotion_pr")
                                     and row["release_head_sha"] == manifest.get("head_sha")
                                     and row["running_api_digest"] == manifest.get("prior_api_digest")
                                     and row["worker_digest"] == manifest.get("worker_digest"),
                                     "Equivalent evidence differs from the exact release or running images")
            migration_assurance.verify_live_review(row, github_api)
        except migration_assurance.AssuranceRefused as error:
            raise NotCompatible(str(error)) from None
        return {"api_schema_head": schema_head(versions_at(github_api, repository, manifest["prior_source_sha"])),
                "worker_schema_head": schema_head(versions_at(github_api, repository, manifest["worker_source_sha"])),
                "api_source_sha": manifest["prior_source_sha"], "worker_source_sha": manifest["worker_source_sha"],
                "db_head": None, "api_digest": manifest["prior_api_digest"], "worker_digest": manifest["worker_digest"],
                "equivalent_record": row}
    if not isinstance(evidence, dict) or not isinstance(evidence.get("staging_receipt"), dict):
        raise NotCompatible("Runtime facts (source heads, digests, staging receipt and run) are missing: the expansion cannot be enabled")
    receipt = evidence["staging_receipt"]
    return {"api_schema_head": schema_head(versions_at(github_api, repository, manifest["prior_source_sha"])),
            "worker_schema_head": schema_head(versions_at(github_api, repository, manifest["worker_source_sha"])),
            "api_source_sha": manifest["prior_source_sha"], "worker_source_sha": manifest["worker_source_sha"],
            "db_head": None, "api_digest": manifest["prior_api_digest"], "worker_digest": manifest["worker_digest"],
            "staging_receipt": receipt, "staging_receipt_sha256": hashlib.sha256(canonical(receipt)).hexdigest(),
            "staging_run": rehearsal_run_facts(github_api, repository, receipt.get("run_id")),
            "staging_artifact": staging_artifact(github_api, repository, (evidence.get("staging_receipt_artifact") or {}).get("id"), receipt.get("run_id")),
            "availability_facts": (availability_facts(github_api, repository, release_head_sha, candidate_digests=candidate_digests, running_api_digest=manifest["prior_api_digest"],
                                                      worker_digest=manifest["worker_digest"], ledger_before=evidence.get("database_revisions_before"),
                                                      ledger_final=evidence.get("database_revisions_after"), candidate_archives=candidate_archives,
                                                      candidate_artifact=candidate_artifact, staging_catalog_fingerprint=staging_catalog_fingerprint)
                                   if release_head_sha and candidate_digests and candidate_archives and candidate_artifact and staging_catalog_fingerprint else None)}
