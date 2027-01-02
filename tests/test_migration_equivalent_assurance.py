"""The alternative route is inert without exact reviewed evidence; R2 remains available."""
import base64
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/fieldzilla-production"))
import migration_assurance as assurance  # noqa: E402
import compatible_expansion  # noqa: E402
import csv_image_scope as scope  # noqa: E402
import migration_command  # noqa: E402
import migration_step  # noqa: E402


def record():
    return {
        "repository": "Synergie-ITCI/programme-management-platform", "promotion_pr": 1434,
        "release_head_sha": "a" * 40, "migration_path": "apps/api/alembic/versions/20261225_0114_volunteer_productivity_export.py",
        "migration_blob_sha": "b" * 40, "revision": "20261225_0114",
        "before": ["20260909_0041", "20261225_0113"], "after": ["20260909_0041", "20261225_0114"],
        "running_api_digest": "sha256:" + "c" * 64, "worker_digest": "sha256:" + "d" * 64,
        "source_manifest_path": "docs/fieldzilla-csv-assurance/source-manifest.sha256",
        "runtime_manifest_path": "docs/fieldzilla-csv-assurance/runtime-manifest.sha256",
        "source_manifest_sha256": "e" * 64, "runtime_manifest_sha256": "f" * 64,
        "staging_evidence_sha256": "0" * 64, "postgres_version": "16.16", "wrapper_sha256": "1" * 64,
        "checks": {name: True for name in assurance.REQUIRED_CHECKS}, "residual_risks": [],
        "review_pr": 1200,
    }


def evidence(row):
    return {"rehearsal_tier": assurance.ROUTE, "assurance_record_sha256": assurance.record_hash(row),
            "migration_path": row["migration_path"], "migration_blob_sha": row["migration_blob_sha"],
            "revision": row["revision"], "database_revisions_before": row["before"],
            "database_revisions_after": row["after"]}


def api_for(row, *, live=None, reviewed_head=None, owner_valid=True, tampered_report=False,
            self_review=False, ci_ok=True, missing_owner=False, duplicate_owner=False,
            edited_owner=False, edited_report=False, stale_owner=False, wrapped_base64=False,
            missing_owner_user=False, missing_ci_app=False, wrong_ci_workflow=False,
            wrong_report_user=False):
    live = [row] if live is None else live
    head = "8" * 40
    session = "457dce81-db7d-40c2-81ad-c1d71e506ac2"
    report_body = (f"SYNERGIE INDEPENDENT AI REVIEW pr=1200 head={head} reviewer=Claude "
                   f"session={session} verdict=PASS\n"
                   "Reviewed exact migration evidence, compatible recovery and residual operational risk.")
    digest = hashlib.sha256(report_body.encode()).hexdigest()
    owner_body = (f"SYNERGIE AI REVIEW ACCEPTED pr=1200 head={head} "
                  f"implementer={'Claude' if self_review else 'Codex'} reviewer=Claude "
                  f"session={session} review_comment_id=41 review_sha256={digest}")
    issue_url = "https://api.github.com/repos/Synergie-ITCI/.github/issues/1200"
    comments = [
        {"id": 41, "body": report_body + (" changed" if tampered_report else ""),
         "user": {"id": 1 if wrong_report_user else 52234089},
         "issue_url": issue_url, "created_at": "2027-01-02T10:00:00Z",
         "updated_at": "2027-01-02T10:02:00Z" if edited_report else "2027-01-02T10:00:00Z"},
        {"id": 42, "body": owner_body.replace(head, "7" * 40) if stale_owner else owner_body,
         "user": {"login": "SaurabhVermaIN", "id": 52234089 if owner_valid else 1},
         "issue_url": issue_url, "created_at": "2027-01-02T10:01:00Z",
         "updated_at": "2027-01-02T10:02:00Z" if edited_owner else "2027-01-02T10:01:00Z"},
    ]
    if missing_owner:
        comments.pop()
    if duplicate_owner:
        comments.append({**comments[-1], "id": 43})
    if missing_owner_user:
        comments[-1]["user"] = None

    def api(path):
        if path.endswith("/git/ref/heads/main"):
            return {"object": {"sha": "9" * 40}}
        if "/contents/" in path:
            contents = (live if "?ref=" + "9" * 40 in path else
                        ([row] if reviewed_head is None else reviewed_head))
            encoded = json.dumps(contents).encode()
            return {"type": "file", "encoding": "base64",
                    "content": (base64.encodebytes(encoded) if wrapped_base64 else base64.b64encode(encoded)).decode()}
        if path.endswith("/pulls/1200"):
            return {"state": "closed", "merged": True, "base": {"ref": "main"},
                    "head": {"sha": "8" * 40}, "merge_commit_sha": "7" * 40, "user": {"id": 11}}
        if "/compare/" in path:
            return {"status": "ahead", "behind_by": 0}
        if "/files?" in path:
            return [{"filename": assurance.POLICY_PATH}]
        if "/check-runs?" in path:
            rows = [
                {"id": index, "name": name, "head_sha": head, "status": "completed",
                 "conclusion": "success" if ci_ok else "failure",
                 "details_url": f"https://github.com/Synergie-ITCI/.github/actions/runs/{100 + index}/job/{200 + index}",
                 "app": None if missing_ci_app else {"slug": "github-actions"}}
                for index, name in enumerate(("pr-qa / Pull Request Quality Assurance", "Architecture Governance"), 1)
            ]
            return {"total_count": len(rows), "check_runs": rows}
        if "/actions/runs/" in path:
            return {"path": (".github/workflows/architecture-governance.yml" if path.endswith("/102") else
                             ".github/workflows/wrong.yml" if wrong_ci_workflow else
                             ".github/workflows/pr-qa-self.yml"),
                    "head_sha": head, "event": "pull_request", "status": "completed", "conclusion": "success"}
        if "/comments?" in path:
            return comments
        raise AssertionError(path)
    return api


class EquivalentAssuranceTests(unittest.TestCase):
    def test_no_record_keeps_production_closed(self):
        row = record()
        with self.assertRaisesRegex(migration_step.MigrationStop, "R2 remains required"):
            migration_step.require_certified_tier(evidence(row))

    def test_exact_reviewed_row_can_pass_the_early_gate(self):
        row = record()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "docs/fieldzilla-csv-assurance").mkdir(parents=True)
            (root / row["source_manifest_path"]).write_bytes(b"reviewed source manifest\n")
            (root / row["runtime_manifest_path"]).write_bytes(b"reviewed runtime manifest\n")
            row["source_manifest_sha256"] = hashlib.sha256((root / row["source_manifest_path"]).read_bytes()).hexdigest()
            row["runtime_manifest_sha256"] = hashlib.sha256((root / row["runtime_manifest_path"]).read_bytes()).hexdigest()
            path = root / "policy.json"
            path.write_text(json.dumps([row]))
            with patch.object(assurance, "POLICY_FILE", path), patch.object(assurance, "POLICY_ROOT", root):
                with self.assertRaisesRegex(migration_step.MigrationStop, "review readback"):
                    migration_step.require_certified_tier(evidence(row))
                migration_step.require_certified_tier(evidence(row), review_api=api_for(row))
                with self.assertRaisesRegex(migration_step.MigrationStop, "exact migration"):
                    migration_step.require_certified_tier({**evidence(row), "revision": "20261225_0113"}, review_api=api_for(row))
                (root / row["runtime_manifest_path"]).write_bytes(b"changed\n")
                with self.assertRaisesRegex(migration_step.MigrationStop, "bundled PostgreSQL manifest"):
                    migration_step.require_certified_tier(evidence(row), review_api=api_for(row))

    def test_uncertain_or_unresolved_risk_requires_r2(self):
        row = record()
        row["checks"]["worker_continuity_and_reporting_regression"] = None
        with self.assertRaisesRegex(assurance.AssuranceRefused, "uncertain"):
            assurance.validate_record(row)
        row = record()
        row["residual_risks"] = ["worker continuity unmeasured"]
        with self.assertRaisesRegex(assurance.AssuranceRefused, "Unresolved"):
            assurance.validate_record(row)

    def test_conflicting_records_cannot_select_an_easier_verdict(self):
        row = record()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "docs/fieldzilla-csv-assurance").mkdir(parents=True)
            for field, name in (("source_manifest_sha256", "source-manifest.sha256"),
                                ("runtime_manifest_sha256", "runtime-manifest.sha256")):
                path = root / "docs/fieldzilla-csv-assurance" / name
                path.write_bytes(name.encode())
                row[field] = hashlib.sha256(path.read_bytes()).hexdigest()
            other = {**row, "postgres_version": "16.15"}
            policy = root / "policy.json"
            policy.write_text(json.dumps([row, other]))
            with patch.object(assurance, "POLICY_FILE", policy), patch.object(assurance, "POLICY_ROOT", root):
                with self.assertRaisesRegex(assurance.AssuranceRefused, "conflicting"):
                    assurance.bundled_rows()

    def test_exact_owner_accepted_ai_review_and_live_row(self):
        row = record()
        assurance.verify_live_review(row, api_for(row))
        assurance.verify_live_review(row, api_for(row, wrapped_base64=True))
        with self.assertRaisesRegex(assurance.AssuranceRefused, "Owner AI review acceptance identity"):
            assurance.verify_live_review(row, api_for(row, owner_valid=False))
        with self.assertRaisesRegex(assurance.AssuranceRefused, "Owner AI review acceptance identity"):
            assurance.verify_live_review(row, api_for(row, missing_owner_user=True))
        with self.assertRaisesRegex(assurance.AssuranceRefused, "self-review"):
            assurance.verify_live_review(row, api_for(row, self_review=True))
        with self.assertRaisesRegex(assurance.AssuranceRefused, "body, hash"):
            assurance.verify_live_review(row, api_for(row, tampered_report=True))
        with self.assertRaisesRegex(assurance.AssuranceRefused, "body, hash"):
            assurance.verify_live_review(row, api_for(row, edited_report=True))
        with self.assertRaisesRegex(assurance.AssuranceRefused, "body, hash"):
            assurance.verify_live_review(row, api_for(row, wrong_report_user=True))
        with self.assertRaisesRegex(assurance.AssuranceRefused, "edit state"):
            assurance.verify_live_review(row, api_for(row, edited_owner=True))
        for options in ({"missing_owner": True}, {"duplicate_owner": True}, {"stale_owner": True}):
            with self.subTest(options=options), self.assertRaisesRegex(assurance.AssuranceRefused, "One exact-head"):
                assurance.verify_live_review(row, api_for(row, **options))
        with self.assertRaisesRegex(assurance.AssuranceRefused, "central CI"):
            assurance.verify_live_review(row, api_for(row, ci_ok=False))
        with self.assertRaisesRegex(assurance.AssuranceRefused, "central CI"):
            assurance.verify_live_review(row, api_for(row, missing_ci_app=True))
        with self.assertRaisesRegex(assurance.AssuranceRefused, "required workflow"):
            assurance.verify_live_review(row, api_for(row, wrong_ci_workflow=True))
        with self.assertRaisesRegex(assurance.AssuranceRefused, "removed"):
            assurance.verify_live_review(row, api_for(row, live=[]))
        with self.assertRaisesRegex(assurance.AssuranceRefused, "reviewed PR head"):
            assurance.verify_live_review(row, api_for(row, reviewed_head=[]))

    def test_r1_receipt_does_not_use_the_equivalent_route(self):
        with self.assertRaises(migration_step.MigrationStop):
            migration_step.require_certified_tier({"rehearsal_tier": "rehearsal-ci-postgres",
                                                    "acknowledged_residuals": []})

    def test_expansion_still_checks_exact_source_and_running_images(self):
        row = record()
        row["wrapper_sha256"] = migration_command.WRAPPER_SHA256
        e = {"migration_path": row["migration_path"], "migration_blob_sha": row["migration_blob_sha"],
             "revision": row["revision"], "down_revision": "20261225_0113",
             "running_api_head": "20261225_0113", "running_worker_head": "20261225_0113",
             "mapping_blobs": {}, "migration_task_definition": "arn:aws:ecs:ap-south-1:918870682888:task-definition/fieldzilla-production-migration:1",
             "database_name": "fieldzilla", "database_role": "migrator",
             "database_revisions_before": row["before"], "database_revisions_after": row["after"],
             "row_check": {"table": "report_exports", "max_rows": 100000},
             "rehearsal_tier": assurance.ROUTE, "acknowledged_residuals": [],
             "assurance_record_sha256": assurance.record_hash(row)}
        facts = {"api_schema_head": "20261225_0113", "worker_schema_head": "20261225_0113", "db_head": None,
                 "api_digest": row["running_api_digest"], "worker_digest": row["worker_digest"],
                 "api_source_sha": "a" * 40, "worker_source_sha": "a" * 40, "equivalent_record": row}
        source = """revision = '20261225_0114'\n""" \
                 "down_revision = '20261225_0113'\n_COMPATIBLE_BUILDS = ('20261225_0113',)\n" \
                 "def upgrade():\n    op.execute(_declare_sql())\n" \
                 "def downgrade():\n    withdraw_sql()\n"
        compatible_expansion.validate_evidence_shape(e)
        result = compatible_expansion.verify([row["migration_path"]], e, facts,
                                             lambda path: row["migration_blob_sha"], lambda path: source,
                                             head_sha=row["release_head_sha"], require_db=False)
        self.assertEqual(result["assurance_route"], assurance.ROUTE)
        with self.assertRaisesRegex(compatible_expansion.NotCompatible, "running builds"):
            compatible_expansion.verify([row["migration_path"]], e,
                                        {**facts, "api_digest": "sha256:" + "2" * 64},
                                        lambda path: row["migration_blob_sha"], lambda path: source,
                                        head_sha=row["release_head_sha"], require_db=False)

    def test_image_scope_binds_equivalent_record_without_a_fake_r2_run(self):
        row = record()
        row.update(release_head_sha=scope.IDENTITY["head"], migration_path=scope.MIGRATION_PATH,
                   migration_blob_sha=scope.MIGRATION_BLOB,
                   before=scope.EXPECTED_DATABASE["before"], after=scope.EXPECTED_DATABASE["after"])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "docs/fieldzilla-csv-assurance").mkdir(parents=True)
            for name, field in (("source-manifest.sha256", "source_manifest_sha256"),
                                ("runtime-manifest.sha256", "runtime_manifest_sha256")):
                path = root / "docs/fieldzilla-csv-assurance" / name
                path.write_bytes(name.encode())
                row[field] = hashlib.sha256(path.read_bytes()).hexdigest()
            policy = root / "policy.json"
            policy.write_text(json.dumps([row]))
            pending = dict(scope.PENDING)
            pending.update(qa_release="pr-qa-v1-rc601", qa_sha="a" * 40, qa_run_id=1, qa_artifact_id=2,
                           qa_archive_sha256="b" * 64, audit_authorization_id="11111111-2222-3333-4444-555555555555",
                           builder_tag="pr-qa-v1-rc601", builder_sha="c" * 40, builder_caller="d" * 40,
                           artifact_id=3, run_id=4, archive_sha256="e" * 64,
                           api_image_digest="sha256:" + "f" * 64, api_archive_sha256="1" * 64,
                           admin_image_digest="sha256:" + "2" * 64, admin_archive_sha256="3" * 64,
                           rehearsal_tier=assurance.ROUTE, assurance_record_sha256=assurance.record_hash(row),
                           staging_catalog_fingerprint="4" * 64)
            with patch.object(assurance, "POLICY_FILE", policy), patch.object(assurance, "POLICY_ROOT", root):
                self.assertEqual(scope.release(pending)["head"], scope.IDENTITY["head"])
                e = {**evidence(row), "running_api_head": scope.EXPECTED_DATABASE["before"][-1]}
                scope.bind_expansion(e, scope.IDENTITY["head"], pending)
                with self.assertRaisesRegex(ValueError, "not the one C5 binds"):
                    scope.bind_expansion({**e, "assurance_record_sha256": "0" * 64}, scope.IDENTITY["head"], pending)


if __name__ == "__main__":
    unittest.main()
