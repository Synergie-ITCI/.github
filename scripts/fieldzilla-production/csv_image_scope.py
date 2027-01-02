"""C5: per-release image-publication scope for the volunteer-CSV release (API and Admin images, one artifact).

Re-keyed 1 Jan 2027 (FZ03-FINAL-20270101-MERGE-03): the release is the ACTUAL reviewed merge on product main, PR #1434 (merge cb13c4cf, single-commit head cc00e9122, base 36f9221b),
never the open DRAFT #1428 (head a3acca39, "not for merge"). a3acca39 stays only as the REHEARSED identity: its `apps` and `scripts` subtrees are byte-identical to the release tree and the root
differs only by the 13 reviewed rehearsal files, so rehearsal evidence of a3acca39 applies by content (see tree_delta).

Verification is split so that no check needs a value the build itself produces (the former circularity):
  * verify_scope(phase="prebuild"): identity, merged-PR lineage, trees and blobs, migration bytes, audit authorization, QA evidence. Everything is known BEFORE the credentialless build.
  * verify_scope(phase="full") (default, used by every publication/prepare stage): the prebuild checks PLUS the post-build binding (artifact/run ids, archive and image digests, builder
    provenance, independent rehearsal run and receipt). release() and bind_expansion() (Gate D) still refuse while anything is unbound.

Mirrors the per-release image-scope verifiers in issued_windows.py but deliberately does NOT use the SQL-free
path: the release carries migration 0114, which alembic_risk classifies "enhanced", so an exact audited
migration authorization (policy/audited-migration-authorizations.json, activated in the immutable QA release)
is mandatory. Every identity that does not exist yet is None and makes release() refuse (fail closed).
"""
from __future__ import annotations

import copy
import hashlib
import re
from datetime import UTC, datetime, timedelta

from admin_release_entry import CSV_PR, ENTRY as ADMIN_ENTRY  # one source for the promotion PR number

REPOSITORY = "Synergie-ITCI/programme-management-platform"
CENTRAL = "Synergie-ITCI/.github"
KINDS = ("api", "admin-web")
# N8: CANDIDATE_HEAD / CANDIDATE_TREE are the REHEARSED identity (what the rehearsal workflow literal and the receipt name; they are the DRAFT #1428 head and are never the release). The RELEASE head
# and merge tree are IDENTITY below and are related to the rehearsed identity by CONTENT, never by a main SHA (which would be circular): `apps` and `scripts` subtree ids are equal and the
# root tree differs only by the reviewed rehearsal files.
CANDIDATE_HEAD = "a3acca39d4add8e240471661c16a45825d6909eb"
CANDIDATE_TREE = "34ea7c40a5f4ff29e19af20248277b62fd1c031a"
APPS_TREE = "f76074d7938e6627fe4a5b7ca3881149d7a9d6ed"
SCRIPTS_TREE = "ec206261f468c4fd3e1ddf2e2b750b3aaaec0c1a"
# The MERGED release identity (derived from git and the GitHub PR record, not guessed): product PR #1434 "FZ-03 Gate C: exact release tree 63c30bbf", merged 2027-01-01T02:37:25Z.
# head cc00e912 is ONE commit on main 36f9221b; the merge cb13c4cf has parents [36f9221b, cc00e912] and the IDENTICAL tree f57b545b (which the builder, the runner and the audit row all require).
# Later main commits (#1436 v2 callers, the hosting build job) are NOT part of the release tree; Gate D checks them by gate_d_caller_delta.
IDENTITY = {
    "pr": CSV_PR,
    "head": "cc00e91228fdf1f1424e8e292bbeb9e5f73980b1",
    "base": "36f9221b817462d658eb153ee378d3f6c4aec169",
    "merge": "cb13c4cf6e67aae67350ea514c8ae10ef710b2fb",
    "tree": "f57b545b0f9382386284eb719d24fb07cb4fd324",
}
DRAFT_PR = 1428          # the open draft this release used to be keyed to; it is never a valid promotion identity
REHEARSAL_FILE_BLOBS = {         # the only tree difference allowed between the rehearsed tree and the release head/merge tree (all added, none modified or removed)
    ".github/workflows/fieldzilla-expansion-rehearsal.yml": "313d4ac095ade02f94e8343b08d789dc7ac940a0",
    ".github/rehearsal/run_rehearsal.py": "5aada94ded1ef5acdd388fa508c191911fd0e08c",    # v15: the blob product main actually carries (#1431). It is inert (workflow_dispatch only) and is NOT what the isolated Stage runs executed
    ".github/rehearsal/requirements-tooling.txt": "5e2d9dd43897d5e6f94d13467081e5cfd621e3a6",
    # v16/v18: the R2 (isolated AWS) workflow and its support files (all added). They reach product main in their OWN reviewed PR BEFORE the release PR, so they are in the release tree too.
    ".github/workflows/fieldzilla-expansion-r2.yml": "a557e653cf381e252e80b00bd80159ec8a01f04f",
    ".github/rehearsal/run_r2.py": "bce37f8e193d6a60f6e2d36152dc3417a82a0b75",
    ".github/rehearsal/availability_proof.py": "9cccbe4e608a07eef42754c033b408332cf5d5c2",
    ".github/rehearsal/run_r2_aws.py": "6468c2b38a793642a035ddf2e6a7a9f89c1ccd3f",
    ".github/rehearsal/image_identity.py": "dea05db205f827df6ab8867f6180b8ffbcea9f16",
    ".github/rehearsal/r2_scripts.py": "762ad351b3ed40a2c4cb30abcaba40a2c065ed6f",
    ".github/rehearsal/r2_template.py": "5e620d62c06ace81a3d0e15d9ff83d9122a3816f",
    ".github/rehearsal/r2_providers.py": "3c1b9716486b60162078b0b8deb7309a1a30a70d",
    ".github/rehearsal/r2_reaper.py": "fa1678470b90b974f0e3c66ded2bb5de7813979a",
    ".github/workflows/fieldzilla-expansion-r2-reaper.yml": "cb7beaaddde6dd60f30b71bb3a8d130b5c96e4b2",
}
# v15: EVIDENCE provenance, kept distinct from the release-tree pin above. The isolated Stage 0/1/2 runs executed this frozen v13 copy (blob and sha256 below); it is in NO release tree and is never compared with one.
FROZEN_STAGE_EVIDENCE_FILES = {".github/rehearsal/run_rehearsal.py": {"blob": "5c5a3acd229577b24e060013ced693fbf31558b6", "sha256": "58180d76f26311cc08a6ff5899469173a9f28f1442c27d8cfcf33ddcdcee4b85"}}
# The credentialless build binds the merged release tree, whose two production callers keep the certified v1 bytes.
# Gate D separately checks the exact protected-main caller and R2 preparation blobs after the product PRs merge.
# Nothing is tagged or re-pinned by these constants.
BUILD_EXECUTOR_TAG = "fieldzilla-exec-v1"
GATE_D_EXECUTOR_TAG = "fieldzilla-exec-v3"
CALLER_BLOBS = {            # path -> blob the rehearsed AND the release tree must hold at the build stage (the certified v1 callers, equal to main's)
    ".github/workflows/fieldzilla-production-accepted.yml": "a7e0039e594881330139dcd5fca1d0015dd3d4a3",
    ".github/workflows/fieldzilla-production-recover-accepted.yml": "48e5c66b16b83dc4c3b7187bf83905297a199a6f",
}
GATE_D_CALLER_REPIN = {     # path -> (v1 blob, required v2 blob at Gate D); literal tag v1 -> v2, 4 + 2 occurrences, same length
    ".github/workflows/fieldzilla-production-accepted.yml": ("a7e0039e594881330139dcd5fca1d0015dd3d4a3", "b376102cfb98f2fcb43c4fcb293e2581f5f74432"),
    ".github/workflows/fieldzilla-production-recover-accepted.yml": ("48e5c66b16b83dc4c3b7187bf83905297a199a6f", "3be1b162494d39cc3d5024e4005f1c6aa04e5786"),
}
GATE_D_PREPARED_FILES = {  # exact protected-main blobs from merged product PRs #1436 and #1437
    ".github/rehearsal/r2_scripts.py": ("modified", "7a5a0d0e7323cc15dca459345a75eacbcdb55dce"),
    ".github/rehearsal/run_r2.py": ("modified", "632d291ffd0ea35a6e7e4721594d0b6742b6ddcf"),
    ".github/workflows/fieldzilla-expansion-r2.yml": ("modified", "89928d1dd55e2ea8af10accf36e29a7f08697f65"),
    ".github/workflows/fieldzilla-production-publish-accepted.yml": ("added", "476ef3350cd9d3b2aaa9bbe2321663b25c93b694"),
}
SPAN_BASE = "4da40011c5384db15917138bd1adfb3341ac5b1a"   # source of the running API/worker build
MIGRATION_PATH = "apps/api/alembic/versions/20261225_0114_volunteer_productivity_export.py"
MIGRATION_BLOB = "b86d717777020cae924838e99021aac361c5ab60"
MIGRATION_SHA256 = "2f9c1e0812c65700f206661638a9c3518acb3eecf86394cfb0af64e99d72df51"
EXPECTED_DATABASE = {"before": ["20260909_0041", "20261225_0113"], "after": ["20260909_0041", "20261225_0114"]}
REVIEWER = {"login": "SaurabhVermaIN", "id": 52234089}
AUDIT_POLICY_PATH = "policy/audited-migration-authorizations.json"
SHA40 = re.compile(r"[0-9a-f]{40}")
SHA64 = re.compile(r"[0-9a-f]{64}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")

# The exact 35-file span (path -> git blob at the candidate head) between the running source and the candidate.
CHANGED_BLOBS = {
    ".github/migration-plans/fieldzilla-volunteer-productivity-0114.json": "ac36d92f0df08c59d7b5e9ae0d97d626d62120b7",
    ".github/workflows/fieldzilla-production-accepted.yml": "a7e0039e594881330139dcd5fca1d0015dd3d4a3",    # v25: certified v1 caller, unchanged from the rehearsed tree
    ".github/workflows/fieldzilla-production-recover-accepted.yml": "48e5c66b16b83dc4c3b7187bf83905297a199a6f",    # v25: certified v1 caller, unchanged from the rehearsed tree
    "apps/admin-web/src/analytics/DashboardSetup.test.tsx": "eb3fad53a8a416070557223496fd2097dd77752a",
    "apps/admin-web/src/analytics/DashboardSetup.tsx": "685665cf5c14e819b136c65e4c9ff17b519a6666",
    "apps/admin-web/src/analytics/ExportConfiguration.tsx": "5e530bc56a465e8fb04edf1abc3f3ab43f9ebb46",
    "apps/admin-web/src/features.ts": "dde65302e1610c218c98fe51aec9a534d93c334e",
    "apps/api/alembic/versions/20261225_0114_volunteer_productivity_export.py": "b86d717777020cae924838e99021aac361c5ab60",
    "apps/api/app/modules/reporting/api.py": "de031bf8cd0c6ac171b9c1595a73828da620608a",
    "apps/api/app/modules/reporting/clinical_csv.py": "d5bfdd1dc9e3cf330ecaf48972760b28e1ed4adc",
    "apps/api/app/modules/reporting/dashboard_config.py": "2093d0eab50e148103e951d4cf9c060f9894f10c",
    "apps/api/app/modules/reporting/export_config.py": "ad209565dea16dd34962f93ad77cdb3a168824c6",
    "apps/api/app/modules/reporting/export_config_api.py": "1d0a75e5b63bf2f40b065abbfc3ce0e5112b33ea",
    "apps/api/app/modules/reporting/models.py": "bf3c2d56c6d045540fc40a16c59dd4a7e4832b45",
    "apps/api/app/modules/reporting/productivity.py": "a2c7a5d66004b555c0fcf9dd84f095699dccdc15",
    "apps/api/app/modules/reporting/repository.py": "38e8334ffba669ee7b6af1862ee6a035fd9c6c4e",
    "apps/api/app/modules/reporting/schemas.py": "74d1288ceaed4b307a3db1ed262f6f2af4dd9d21",
    "apps/api/app/modules/reporting/service.py": "556603e6b03957726be068177ad0291f423d5d83",
    "apps/api/tests/architecture/test_architecture_governance.py": "4f699724924903a7b94b5a174372ec4befd2bfa8",
    "apps/api/tests/architecture/test_case_identity_uniqueness.py": "67cd694168ae896b22e5a634ab2f7ff6d1f0d615",
    "apps/api/tests/architecture/test_dashboard_configuration_rls.py": "ed4ace995a5ce8d932f12c1037e4ab77aa3c3e1e",
    "apps/api/tests/architecture/test_dashboard_navigation_catalog_contract.py": "bc70216291cac52c6a1c881826a1778eec426f69",
    "apps/api/tests/architecture/test_development_form_scoped_otp_lineage.py": "e68d8ae28beffef6f9b44deb462dfc799d943d64",
    "apps/api/tests/architecture/test_export_configuration_http.py": "fcdf704b15312559fa3738811e1a5374046c818a",
    "apps/api/tests/architecture/test_managed_kms_field_encryption.py": "26758fc5f328750617f0192cb704ac1ed517f8de",
    "apps/api/tests/architecture/test_normalized_submissions.py": "066769f710bb4029b1ee126fc6b2137040baa31e",
    "apps/api/tests/architecture/test_p1l_audit_contracts.py": "9490ab514152b615acaee98e09c55fb5bb996c37",
    "apps/api/tests/architecture/test_phase1_delta_sync.py": "6b785cf7eeb183e837e19639c12611d0acf1402a",
    "apps/api/tests/architecture/test_phase1_incentives.py": "c43d1d1a6290779a03ed445a43ff829fb5bb9363",
    "apps/api/tests/architecture/test_report_export_dataset_guard.py": "04f69ce645938d7c6051173988db127f38b70759",
    "apps/api/tests/architecture/test_reporting_registration_productivity.py": "f229617996faf76eac6ea5e77d0b83deb7e09004",
    "apps/api/tests/architecture/test_submission_finalization_migration.py": "10464d0bb7f3550524615cc18b6ec828366de020",
    "apps/api/tests/architecture/test_submission_reviews_amendments.py": "a7509ebe4c461b7b8570728ec03b3a56cfab30fe",
    "apps/api/tests/unit/test_export_config.py": "722cd359a30e2cf1e6df77c3d77cc6f5b92a41fc",
    "docs/operations/configurable-exports.md": "2d1c6c29664facc4ec9362a7041ac3f3e7468f9e",
}

# Values that do not exist yet. Every one is None (fail closed) and is bound by a reviewed central commit by the named producer; none is a SHA of the release itself.
PREBUILD_KEYS = (        # known before the credentialless build; the build stage requires exactly these
    "qa_release", "qa_sha",                                                    # central QA release tag/commit that ACTIVATED the audit authorization (owner-merged central PR + tag)
    "qa_run_id", "qa_artifact_id", "qa_archive_sha256",                        # the PR-QA run/artifact for PR #1434 head/base (read from GitHub)
    "audit_authorization_id",                                                  # the time-bounded (<=24 h) audited authorization row (owner-issued, central PR)
)
POSTBUILD_KEYS = (       # produced by the build, the independent rehearsal or the publisher; only publication and Gate D require them
    "builder_tag", "builder_sha", "builder_caller",                            # central tag/commit that ran the build and the product main commit of the hosting caller
    "artifact_id", "run_id", "archive_sha256",                                 # the private candidate artifact and its build run
    "api_image_digest", "api_archive_sha256", "admin_image_digest", "admin_archive_sha256",
    "rehearsal_run_id", "rehearsal_receipt_sha256", "rehearsal_tier",
    "staging_catalog_fingerprint",                                             # v18: schema-only fingerprint of the staging class (catalog only, no data)
)
ASSURANCE_KEYS = ("assurance_record_sha256",)
PENDING = {key: None for key in PREBUILD_KEYS + POSTBUILD_KEYS + ASSURANCE_KEYS}
PHASES = ("prebuild", "full")


def missing(pending: dict = PENDING, keys: tuple = PREBUILD_KEYS + POSTBUILD_KEYS) -> list[str]:
    return [key for key in keys if pending.get(key) is None]


def _identity_ok(identity: dict) -> None:
    for key in ("head", "base", "merge", "tree"):
        if not SHA40.fullmatch(str(identity.get(key))):
            raise ValueError(f"{key} is not an exact SHA")
    if len({identity["base"], identity["head"], identity["merge"]}) != 3:
        raise ValueError("base, head and merge must be three different commits")
    if identity.get("pr") == DRAFT_PR or identity["head"] == CANDIDATE_HEAD:
        raise ValueError("The open draft identity is never a release identity")


def prebuild_release(pending: dict = PENDING, identity: dict = IDENTITY) -> dict:
    """Everything known before the build (merged identity + QA + audit id). Refuses while any pre-build value is unbound or malformed."""
    _identity_ok(identity)
    gone = missing(pending, PREBUILD_KEYS)
    if gone:
        raise ValueError("CSV image release has no eligible pre-build identity yet: " + ", ".join(gone))
    if not SHA40.fullmatch(str(pending["qa_sha"])) or not re.fullmatch(r"pr-qa-v1-rc[1-9][0-9]*", str(pending["qa_release"])):
        raise ValueError("qa_release/qa_sha is not an exact PR-QA release")
    if not SHA64.fullmatch(str(pending["qa_archive_sha256"])):
        raise ValueError("qa_archive_sha256 is not a SHA-256")
    for key in ("qa_run_id", "qa_artifact_id"):
        if type(pending[key]) is not int or pending[key] < 1:
            raise ValueError(f"{key} is not a positive integer")
    if not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", str(pending["audit_authorization_id"])):
        raise ValueError("audit_authorization_id is not an authorization id")
    return {"head": identity["head"], "base": identity["base"], "merge": identity["merge"], "tree": identity["tree"],
            "qa_release": pending["qa_release"], "qa_sha": pending["qa_sha"],
            "artifact_name": f"fieldzilla-pr{identity['pr']}-candidate-images-{identity['merge']}"}


def build_tuple(pending: dict = PENDING, identity: dict = IDENTITY) -> tuple:
    """The candidate_images.RELEASES row (head, base, merge, qa_release, qa_sha). QA fields stay None until bound; candidate_images.verify_release then refuses every manifest."""
    _identity_ok(identity)
    return (identity["head"], identity["base"], identity["merge"], pending.get("qa_release"), pending.get("qa_sha"))


def release(pending: dict = PENDING, identity: dict = IDENTITY) -> dict:
    """The RELEASES-shaped record for candidate_publication (PRE- plus POST-build); refuses while anything is unbound."""
    rel = prebuild_release(pending, identity)
    from migration_assurance import ROUTE
    equivalent = pending.get("rehearsal_tier") == ROUTE
    required = tuple(key for key in POSTBUILD_KEYS if not equivalent or key not in ("rehearsal_run_id", "rehearsal_receipt_sha256"))
    gone = missing(pending, required + (ASSURANCE_KEYS if equivalent else ()))
    if gone:
        raise ValueError("CSV image release has no eligible artifacts yet: " + ", ".join(gone))
    for key in ("builder_sha", "builder_caller"):
        if not SHA40.fullmatch(str(pending[key])):
            raise ValueError(f"{key} is not an exact SHA")
    if not re.fullmatch(r"pr-qa-v1-rc[1-9][0-9]*", str(pending["builder_tag"])):
        raise ValueError("builder_tag is not an exact PR-QA release")
    hashes = ("archive_sha256", "api_archive_sha256", "admin_archive_sha256", "staging_catalog_fingerprint")
    for key in hashes + (("assurance_record_sha256",) if equivalent else ("rehearsal_receipt_sha256",)):
        if not SHA64.fullmatch(str(pending[key])):
            raise ValueError(f"{key} is not a SHA-256")
    for key in ("api_image_digest", "admin_image_digest"):
        if not DIGEST.fullmatch(str(pending[key])):
            raise ValueError(f"{key} is not an immutable digest")
    for key in ("artifact_id", "run_id") + (() if equivalent else ("rehearsal_run_id",)):
        if type(pending[key]) is not int or pending[key] < 1:
            raise ValueError(f"{key} is not a positive integer")
    if pending["rehearsal_tier"] not in ("staging", "rehearsal-ci-postgres", ROUTE):
        raise ValueError("Unknown migration assurance route")
    if equivalent:
        from migration_assurance import bundled_rows, record_hash
        rows = [row for row in bundled_rows() if record_hash(row) == pending["assurance_record_sha256"]]
        if len(rows) != 1 or rows[0]["release_head_sha"] != identity["head"] or rows[0]["migration_blob_sha"] != MIGRATION_BLOB:
            raise ValueError("The exact equivalent-evidence record is unavailable; R2 remains required")
    if pending["api_image_digest"] == pending["admin_image_digest"]:
        raise ValueError("API and Admin images must be distinct")
    return {
        **rel, "rehearsed_head": CANDIDATE_HEAD,
        "builder_tag": pending["builder_tag"], "builder_sha": pending["builder_sha"], "builder_caller": pending["builder_caller"],
        "kinds": KINDS,
        "candidate": {
            "artifact_id": pending["artifact_id"], "run_id": pending["run_id"], "archive_sha256": pending["archive_sha256"],
            "images": {
                "api": {"image_digest": pending["api_image_digest"], "archive_sha256": pending["api_archive_sha256"]},
                "admin-web": {"image_digest": pending["admin_image_digest"], "archive_sha256": pending["admin_archive_sha256"]},
            },
        },
    }


def availability_artifact(pending: dict = PENDING) -> dict:
    """The build artifact R2 must consume: the SAME run, artifact id and zip digest the protected publisher will later be given (release() refuses while any is unbound)."""
    release(pending)
    return {"run_id": pending["run_id"], "artifact_id": pending["artifact_id"], "zip_sha256": pending["archive_sha256"]}


def qa_evidence(pending: dict = PENDING) -> dict:
    prebuild_release(pending)
    return {"policy_release": pending["qa_release"], "policy_sha": pending["qa_sha"], "run_id": pending["qa_run_id"],
            "artifact_id": pending["qa_artifact_id"], "archive_sha256": pending["qa_archive_sha256"]}


def bind_admin_entry(pending: dict = PENDING, entry: dict = ADMIN_ENTRY, identity: dict = IDENTITY) -> None:
    """C4 and C5 must name the same reviewed merge and the same two images (no unbound image)."""
    rel = release(pending, identity)
    images = rel["candidate"]["images"]
    if (entry.get("head_sha"), entry.get("base_sha"), entry.get("merge_sha")) != (rel["head"], rel["base"], rel["merge"]):
        raise ValueError("Admin-only entry and image release name different commits")
    if entry.get("admin_digest") != images["admin-web"]["image_digest"] or entry.get("api_digest") != images["api"]["image_digest"]:
        raise ValueError("Admin-only entry digests differ from the published candidate images")


def bind_expansion(evidence: dict, head_sha: str, pending: dict = PENDING, identity: dict = IDENTITY) -> None:
    """C2 <-> C5 shared binding: candidate, migration, ledger and exact R2 receipt or equivalent record must match C5's pin."""
    release(pending, identity)
    receipt = evidence.get("staging_receipt") or {}
    equivalent = pending.get("rehearsal_tier") == "equivalent-postgres"
    if (head_sha != identity["head"] or evidence.get("migration_path") != MIGRATION_PATH or evidence.get("migration_blob_sha") != MIGRATION_BLOB
            or evidence.get("database_revisions_before") != EXPECTED_DATABASE["before"] or evidence.get("database_revisions_after") != EXPECTED_DATABASE["after"]
            or evidence.get("revision") != EXPECTED_DATABASE["after"][-1] or evidence.get("running_api_head") != EXPECTED_DATABASE["before"][-1]
            or evidence.get("rehearsal_tier") != pending["rehearsal_tier"]
            or (equivalent and evidence.get("assurance_record_sha256") != pending["assurance_record_sha256"])
            or (not equivalent and (evidence.get("staging_receipt_sha256") != pending["rehearsal_receipt_sha256"] or receipt.get("run_id") != pending["rehearsal_run_id"]
                                     or receipt.get("candidate_head_sha") != CANDIDATE_HEAD or receipt.get("migration_blob_sha") != MIGRATION_BLOB))):
        raise ValueError("The API-only expansion evidence is not the one C5 binds to this candidate")
    if pending["rehearsal_tier"] not in ("staging", "rehearsal-ci-postgres", "equivalent-postgres"):
        raise ValueError("The migration assurance route is unknown")
    if pending["rehearsal_tier"] == "staging":
        # Image identity: the R2 availability proof must have measured the SAME api and admin image digests that the protected publication route publishes (PENDING), so the
        # tested image is the released image; the running-build digests are bound by compatible_expansion against the runner's own facts.
        digests = (receipt.get("availability") or {}).get("digests") if isinstance(receipt.get("availability"), dict) else None
        if not (isinstance(digests, dict) and digests.get("api") == pending["api_image_digest"] and digests.get("admin") == pending["admin_image_digest"]):
            raise ValueError("The R2 availability proof did not measure the image digests this release publishes")
        copy_proof = (receipt.get("availability") or {}).get("image_copy") if isinstance(receipt.get("availability"), dict) else None
        if not (isinstance(copy_proof, dict) and (copy_proof.get("api") or {}).get("archive_sha256") == pending["api_archive_sha256"]
                and (copy_proof.get("admin") or {}).get("archive_sha256") == pending["admin_archive_sha256"]):
            raise ValueError("The R2 image copy proof did not use the archives this release publishes")


def tree_delta(rehearsed_root: dict, actual_root: dict, rehearsed_github: dict, actual_github: dict, *, files: dict = REHEARSAL_FILE_BLOBS) -> None:
    """N8, pure: `*_root` map top-level name -> object sha; `*_github` map every blob path under .github -> blob sha (complete listings, not truncated).
    Allowed difference: apps and scripts subtree ids equal the pinned ones; every other top-level entry is identical except `.github`; inside `.github` the actual tree is the
    rehearsed one PLUS exactly the reviewed rehearsal files (added, pinned blobs). Anything else (other change, removal, modification, rename, extra file) raises ValueError."""
    if actual_root.get("apps") != APPS_TREE or actual_root.get("scripts") != SCRIPTS_TREE or rehearsed_root.get("apps") != APPS_TREE or rehearsed_root.get("scripts") != SCRIPTS_TREE:
        raise ValueError("The release apps/scripts subtrees are not the reviewed ones")
    other = lambda r: {k: v for k, v in r.items() if k != ".github"}
    if other(actual_root) != other(rehearsed_root) or ".github" not in actual_root:
        raise ValueError("The release tree differs from the rehearsed tree outside .github")
    if any(rehearsed_github.get(path) != blob for path, blob in CALLER_BLOBS.items()):
        raise ValueError("The rehearsed tree does not hold the reviewed caller workflows")
    expected = {**rehearsed_github, **files}
    if set(files) & set(rehearsed_github) or actual_github != expected:
        raise ValueError("The release .github tree differs from the rehearsed tree by something other than exactly the reviewed rehearsal files (the two certified v1 callers stay unchanged)")


GATE_D_HOSTING_PATH = ".github/workflows/fieldzilla-production-hosting.yml"
CANDIDATE_IMAGES_WORKFLOW = "Synergie-ITCI/.github/.github/workflows/fieldzilla-production-candidate-images.yml"
# Former GATE_D_HOSTING_BLOB (a pinned blob of the product hosting workflow) is REMOVED: that blob contains the build job's central tag/sha literals, and those are exactly the builder
# identity (builder_tag/builder_sha) that only exists after the central build release is cut, so the blob could never be known before it was needed (self-reference). The same intent is
# enforced without a circular value: the hosting workflow on the Gate D main must (1) be a `modified` file, (2) differ from its content at the reviewed merge by INSERTED lines only
# (no existing job, trigger or permission edited or removed), and (3) carry, for this release head, exactly the build job whose literals equal the bound builder/merge/artifact identity
# and a publication job of the same head. A different blob passing these checks carries the same bound literals, so this is not weaker than a blob pin for what the pin protected.
_JOB = re.compile(r"^  ([A-Za-z0-9_-]+):\s*$")


def _jobs(text: str) -> dict:
    lines, jobs, current, in_jobs = text.splitlines(), {}, None, False
    for line in lines:
        if not in_jobs:
            in_jobs = line.rstrip() == "jobs:"
            continue
        found = _JOB.match(line)
        if found:
            current = found.group(1)
            if current in jobs:
                raise ValueError("Hosting workflow has a duplicate job")
            jobs[current] = []
        elif current is not None:
            jobs[current].append(line)
    return {name: "\n".join(body) for name, body in jobs.items()}


def hosting_release_jobs(text: str, rel: dict) -> None:
    """Pure: the product hosting workflow text carries this release's build job (exact literals) and a publication job for the same head, and nothing else names the head."""
    head, guard = rel["head"], "github.ref == 'refs/heads/main' && github.event_name == 'workflow_dispatch'"
    mine = {name: body for name, body in _jobs(text).items() if f"inputs.source_sha == '{head}'" in body}
    builds = {n: b for n, b in mine.items() if "inputs.mode == 'build-reviewed-candidates'" in b}
    publishes = {n: b for n, b in mine.items() if n not in builds}
    if len(builds) != 1 or not 1 <= len(publishes) <= 2:
        raise ValueError("Hosting workflow must carry exactly one build job and one or two publication jobs for the release head")
    (build,) = builds.values()
    uses = f"uses: {CANDIDATE_IMAGES_WORKFLOW}@{rel['builder_tag']}"
    literals = (guard, uses, "mode: build", f"workflow-tag: {rel['builder_tag']}", f"central-sha: {rel['builder_sha']}", "caller-sha: ${{ inputs.caller_sha }}",
                f"candidate-merge-sha: {rel['merge']}", f"candidate-artifact-name: {rel['artifact_name']}")
    for literal in literals:
        if build.count(literal) != 1:
            raise ValueError("Hosting build job does not carry the exact bound builder/merge/artifact literal: " + literal.split(":")[0])
    for body in publishes.values():
        if guard not in body or f"uses: {CANDIDATE_IMAGES_WORKFLOW}@pr-qa-v1-rc" not in body or not re.search(r"central-sha: [0-9a-f]{40}", body):
            raise ValueError("Hosting publication job is not the guarded pinned central publisher")


def hosting_insert_only(at_merge: str, at_caller: str) -> None:
    import difflib

    for tag, *_ in difflib.SequenceMatcher(None, at_merge.splitlines(), at_caller.splitlines(), autojunk=False).get_opcodes():
        if tag not in ("equal", "insert"):
            raise ValueError("Hosting workflow changed existing content at the merge (only inserted jobs are allowed)")


def gate_d_caller_delta(compare: dict, *, hosting_at_merge: str = "", hosting_at_caller: str = "", pending: dict = PENDING, identity: dict = IDENTITY) -> None:
    """Gate D accepts only the exact merged caller/R2 blobs and the inserted hosting build jobs.

    The hosting workflow has no precomputed blob because its builder tag is bound later;
    its complete old content must remain and its inserted jobs must match that binding.
    """
    files = compare.get("files")
    commits = compare.get("total_commits")
    if (compare.get("status") != "ahead" or not isinstance(files, list) or not 0 < len(files) < 300
            or not isinstance(commits, int) or isinstance(commits, bool) or not 0 < commits < 250):
        raise ValueError("Gate D requires the caller to be ahead of the reviewed merge by the fieldzilla-exec-v2 caller workflows only")
    got = {}
    for row in files:
        if row.get("previous_filename") or row.get("filename") in got:
            raise ValueError("Gate D caller delta contains a rename, removal, addition or duplicate")
        got[row["filename"]] = (row.get("status"), row.get("sha"))
    expected = {path: ("modified", v2) for path, (_v1, v2) in GATE_D_CALLER_REPIN.items()}
    expected.update(GATE_D_PREPARED_FILES)
    if not SHA40.fullmatch(str(got.get(GATE_D_HOSTING_PATH, (None, None))[1])):
        raise ValueError("Gate D hosting workflow blob is unavailable")
    expected[GATE_D_HOSTING_PATH] = ("modified", got.get(GATE_D_HOSTING_PATH, (None, None))[1])
    if got != expected:
        raise ValueError("Gate D caller delta differs from the exact reviewed preparation files and build-caller hosting workflow")
    if not (isinstance(hosting_at_merge, str) and hosting_at_merge and isinstance(hosting_at_caller, str) and hosting_at_caller):
        raise ValueError("Gate D build-caller (hosting workflow) text is not available")
    hosting_insert_only(hosting_at_merge, hosting_at_caller)
    hosting_release_jobs(hosting_at_caller, release(pending, identity))


def gate_d_caller_rule(github_blobs: dict) -> None:
    """Gate D main must hold the exact governed callers and merged preparation files."""
    for path, (_v1, v2) in GATE_D_CALLER_REPIN.items():
        if github_blobs.get(path) != v2:
            raise ValueError("Gate D requires the fieldzilla-exec-v2 caller workflows: " + path)
    for path, (_status, blob) in GATE_D_PREPARED_FILES.items():
        if github_blobs.get(path) != blob:
            raise ValueError("Gate D preparation file differs: " + path)


def _tree_maps(api, commit_sha: str) -> tuple[dict, dict]:
    commit = api(f"repos/{REPOSITORY}/git/commits/{commit_sha}")
    root = api(f"repos/{REPOSITORY}/git/trees/{commit['tree']['sha']}")
    if root.get("truncated") or not isinstance(root.get("tree"), list):
        raise ValueError("A root tree listing is incomplete")
    top = {e["path"]: e["sha"] for e in root["tree"]}
    gh_sha = top.get(".github")
    if gh_sha is None:
        return top, {}
    sub = api(f"repos/{REPOSITORY}/git/trees/{gh_sha}?recursive=1")
    if sub.get("truncated") or not isinstance(sub.get("tree"), list):
        raise ValueError("The .github tree listing is incomplete")
    return top, {".github/" + e["path"]: e["sha"] for e in sub["tree"] if e.get("type") == "blob"}


def release_tree_rule(api, rel: dict, merge_tree: str, head_tree: str) -> None:
    """The head tree is the rehearsed tree or the rehearsed tree plus the rehearsal files (the head may or may not already contain them); the MERGE tree must be the latter."""
    r_root, r_gh = _tree_maps(api, CANDIDATE_HEAD)
    if api(f"repos/{REPOSITORY}/git/commits/{CANDIDATE_HEAD}")["tree"]["sha"] != CANDIDATE_TREE:
        raise ValueError("The rehearsed commit's tree is not the reviewed one")
    m_root, m_gh = _tree_maps(api, rel["merge"])
    tree_delta(r_root, m_root, r_gh, m_gh)
    if rel["head"] == CANDIDATE_HEAD:
        if head_tree != CANDIDATE_TREE:
            raise ValueError("CSV head tree differs from the reviewed tree")
    else:
        h_root, h_gh = _tree_maps(api, rel["head"])
        try:
            tree_delta(r_root, h_root, r_gh, h_gh)
        except ValueError:
            if (h_root, h_gh) != (r_root, r_gh):
                raise
    if merge_tree != rel["tree"]:
        raise ValueError("CSV merge tree is not the bound release tree")


def _blob_scope(api, head: str) -> None:
    compare = api(f"repos/{REPOSITORY}/compare/{SPAN_BASE}...{head}")
    files = compare.get("files", [])
    if not (compare.get("status") == "ahead" and compare.get("behind_by") == 0 and 0 < len(files) < 300
            and compare.get("total_commits", 0) < 250 and isinstance(files, list)):
        raise ValueError("CSV image span is not a complete forward span")
    got = {}
    for row in files:
        if row.get("previous_filename") or row.get("status") == "removed" or row.get("filename") in got:
            raise ValueError("CSV image span contains a rename, removal or duplicate")
        got[row["filename"]] = row.get("sha")
    extra = {k: v for k, v in got.items() if k in REHEARSAL_FILE_BLOBS}
    reviewed = {k: v for k, v in got.items() if k not in REHEARSAL_FILE_BLOBS}
    if reviewed != CHANGED_BLOBS or (extra and (head == CANDIDATE_HEAD or extra != REHEARSAL_FILE_BLOBS)):          # N8: only the seven reviewed rehearsal files may be added, and only when the head sits on a main that holds them
        raise ValueError("CSV image file scope or file content differs from the reviewed span")


def _audit_row(manifest, *, api, activated_policies, now, source_bytes, pending: dict = PENDING, identity: dict = IDENTITY):
    from alembic_risk import classify

    kind, _ = classify(source_bytes)
    if kind != "enhanced":
        raise ValueError("Migration 0114 must remain classified enhanced and be audited")
    expected = manifest["review_authorizations"]
    if expected.get("baseline") is not None or not isinstance(expected.get("sql"), str) or not re.fullmatch(
            r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", expected["sql"]):
        raise ValueError("Enhanced migration approval must be one exact audited authorization")
    if expected["sql"] != pending["audit_authorization_id"]:
        raise ValueError("Audited authorization is not the one bound to this release")
    main = api(f"repos/{CENTRAL}/git/ref/heads/main").get("object", {}).get("sha", "")
    if not SHA40.fullmatch(main):
        raise ValueError("Live central policy source unavailable")
    content = api(f"repos/{CENTRAL}/contents/{AUDIT_POLICY_PATH}?ref={main}")
    import base64, json
    if content.get("type") != "file" or content.get("encoding") != "base64" or len(content.get("content", "")) > 1_500_000:
        raise ValueError("Live audited authorizations unavailable")
    rows = json.loads(base64.b64decode(content["content"]))
    matches = [row for row in rows if isinstance(row, dict) and row.get("authorization_id") == expected["sql"]]
    if len(matches) != 1:
        raise ValueError("Audited authorization is absent, revoked or ambiguous")
    row = matches[0]
    bundled = [item for item in activated_policies[AUDIT_POLICY_PATH] if item.get("authorization_id") == expected["sql"]]
    if bundled != [row]:
        raise ValueError("Live audited authorization differs from the activated immutable QA release")
    if "migration_chain" in row:
        raise ValueError("CSV release must bind the single 0114 migration")
    if (row.get("repository") != REPOSITORY or row.get("repository_id") != 1315697868 or row.get("pr_number") != identity["pr"]
            or row.get("base_ref") != "main" or row.get("expected_head_sha") != manifest["application"]["source_sha"]
            or row.get("expected_base_sha") != manifest["base_sha"] or row.get("migration_path") != MIGRATION_PATH
            or row.get("migration_sha256") != MIGRATION_SHA256 or row.get("delete_fingerprints") != []
            or row.get("expected_database") != EXPECTED_DATABASE or row.get("approved_reviewer") != REVIEWER):
        raise ValueError("Audited authorization does not bind this exact candidate, migration and database transition")
    now = now or datetime.now(UTC)
    end = datetime.fromisoformat(manifest["expires_at"])
    issued, expiry = datetime.fromisoformat(row["issued_at"]), datetime.fromisoformat(row["expires_at"])
    if any(t.utcoffset() is None for t in (now, end, issued, expiry)) or not (
            issued <= now < end <= expiry and timedelta(0) < expiry - issued <= timedelta(hours=24)):
        raise ValueError("Execution exceeds the audited authorization window")


def verify_scope(manifest, *, api, activated_policies, now=None, phase="full", pending: dict = PENDING, identity: dict = IDENTITY, entry: dict = ADMIN_ENTRY) -> None:
    """phase="prebuild": everything that exists before the credentialless build (the build stage, and only it, passes this).
    phase="full" (the default, so any caller that does not opt out is strict): prebuild PLUS the post-build binding. An unknown phase is refused."""
    if phase not in PHASES:
        raise ValueError("Unknown CSV verification phase")
    rel = prebuild_release(pending, identity)          # refuses while any pre-build identity is unbound
    evidence = qa_evidence(pending)
    if (manifest.get("scope") != "production-images" or manifest.get("operation") != "prepare"
            or manifest.get("promotion_pr") != identity["pr"]
            or manifest.get("application") != {"source_sha": rel["head"]}
            or manifest.get("base_sha") != rel["base"]
            or set(manifest.get("review_authorizations", {})) != {"baseline", "sql"}
            or manifest.get("existing_images") != {"api": None, "admin-web": None}
            or set(manifest.get("recipes", {})) != set(KINDS)
            or manifest.get("qa_evidence") != evidence
            or any(key in manifest for key in ("merge_metadata_recovery", "scope_baseline_sha", "scope_baseline_api_digest"))):
        raise ValueError("CSV image publication authority differs")
    pr = api(f"repos/{REPOSITORY}/pulls/{identity['pr']}")
    if (pr.get("draft") is True or pr.get("state") != "closed" or pr.get("merged") is not True or pr.get("base", {}).get("ref") != "main"
            or pr.get("head", {}).get("sha") != rel["head"] or pr.get("base", {}).get("sha") != rel["base"] or pr.get("merge_commit_sha") != rel["merge"]):
        raise ValueError("CSV reviewed merge identity differs")
    onto_main = api(f"repos/{REPOSITORY}/compare/{rel['merge']}...main")
    if onto_main.get("status") not in ("ahead", "identical"):
        raise ValueError("CSV reviewed merge is not on product main")
    head = api(f"repos/{REPOSITORY}/git/commits/{rel['head']}")
    merge = api(f"repos/{REPOSITORY}/git/commits/{rel['merge']}")
    if [p.get("sha") for p in merge.get("parents", [])] != [rel["base"], rel["head"]]:
        raise ValueError("CSV head and merge trees differ from the reviewed tree")
    release_tree_rule(api, rel, merge.get("tree", {}).get("sha"), head.get("tree", {}).get("sha"))          # N8: by content; the release head/tree are constants proven from git, never a circular main SHA
    _blob_scope(api, rel["head"])
    reply = api(f"repos/{REPOSITORY}/contents/{MIGRATION_PATH}?ref={rel['head']}")
    import base64
    encoded = reply.get("content", "")
    if reply.get("type") != "file" or reply.get("encoding") != "base64" or not isinstance(encoded, str) or len(encoded) > 65536:
        raise ValueError("Reviewed migration source is unavailable")
    data = base64.b64decode(encoded.replace("\n", ""), validate=True)
    if hashlib.sha256(data).hexdigest() != MIGRATION_SHA256 or reply.get("sha") != MIGRATION_BLOB:
        raise ValueError("Reviewed migration 0114 bytes differ")
    _audit_row(manifest, api=api, activated_policies=activated_policies, now=now, source_bytes=data, pending=pending, identity=identity)
    if phase == "prebuild":
        return
    full = release(pending, identity)                  # post-build: artifact/run ids, archives, immutable image digests, builder provenance, rehearsal binding
    bind_admin_entry(pending, entry, identity)
    if "candidate_images" in manifest and manifest["candidate_images"] != full["candidate"]:
        raise ValueError("Candidate artifact or image digests differ from the bound post-build identity")
    if pending["rehearsal_tier"] == "equivalent-postgres":
        from migration_assurance import AssuranceRefused, bundled_rows, record_hash, verify_live_review
        try:
            rows = [row for row in bundled_rows() if record_hash(row) == pending["assurance_record_sha256"]]
            if len(rows) != 1 or rows[0]["release_head_sha"] != identity["head"] or rows[0]["migration_blob_sha"] != MIGRATION_BLOB:
                raise AssuranceRefused("The equivalent evidence does not bind this exact release")
            verify_live_review(rows[0], api)
        except AssuranceRefused as error:
            raise ValueError("Equivalent PostgreSQL evidence is not independently certified: %s" % error) from None
    else:
        from compatible_expansion import NotCompatible, check_rehearsal_run
        from expansion_facts import rehearsal_run_facts
        try:                                              # the SAME facts and check C2 applies (option P: run head on product main; workflow and support-file blobs read at THAT head; candidate named in the workflow)
            check_rehearsal_run(rehearsal_run_facts(api, REPOSITORY, pending["rehearsal_run_id"]), head_sha=CANDIDATE_HEAD, run_id=pending["rehearsal_run_id"], tier=pending["rehearsal_tier"])
        except NotCompatible as error:
            raise ValueError("Independent staging rehearsal of this exact candidate is not bound: %s" % error) from None
