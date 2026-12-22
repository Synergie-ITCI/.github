"""Adversarial checks of the governed SQL review boundary, without live mutation."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pr-qa"))
import migration_authorization as approval
import pr_qa as engine
from adapters.base import PRContext


class MigrationAuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name)
        self.rel = "database/reviewed.sql"
        (self.repo / "database").mkdir()
        self.sql = b"CREATE TABLE example(id uuid);\n" + b"\n".join(
            f"DELETE FROM private.guard_{i} WHERE tenant_id = p_tenant AND id = p_id;".encode()
            for i in range(5)
        )
        (self.repo / self.rel).write_bytes(self.sql)
        self.now = datetime.now(timezone.utc)
        self.reviewer = {"login": "SaurabhVermaIN", "id": 52234089}
        self.auth = {
            "authorization_id": "00000000-0000-4000-8000-000000000134",
            "repository": "Synergie-ITCI/example",
            "repository_id": 77,
            "pr_number": 134,
            "head_ref": "feature/normalized",
            "base_ref": "development",
            "expected_head_sha": "a" * 40,
            "expected_base_sha": "b" * 40,
            "migration_path": self.rel,
            "migration_sha256": hashlib.sha256(self.sql).hexdigest(),
            "delete_fingerprints": self.fingerprints(self.sql),
            "approved_reviewer": self.reviewer,
            "issued_at": (self.now - timedelta(minutes=1)).isoformat(),
            "expires_at": (self.now + timedelta(hours=1)).isoformat(),
            "purpose": "Audited runtime erasure definitions",
        }
        self.live = {"number": 134, "state": "open", "merged": False, "draft": False}
        for side in ("head", "base"):
            self.live[side] = {
                "sha": self.auth[f"expected_{side}_sha"],
                "ref": self.auth[f"{side}_ref"],
                "repo": {"id": 77, "full_name": self.auth["repository"]},
            }
        self.policy = json.loads((ROOT / "policy/pr-qa-policy.json").read_text())
        self.ctx = PRContext(
            repo=self.repo,
            config=copy.deepcopy(self.policy["defaults"]),
            policy=self.policy,
            changed_files=[self.rel],
            head_ref=self.auth["head_ref"],
            base_ref=self.auth["base_ref"],
            event={
                "repository": copy.deepcopy(self.live["base"]["repo"]),
                "pull_request": copy.deepcopy(self.live),
            },
        )
        self.records_path = self.repo / "authorizations.json"
        self.save()
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(approval, "AUTH_PATH", self.records_path).start()
        mock.patch.object(approval, "LEGACY_BUNDLED_BINDINGS", frozenset()).start()
        mock.patch.dict(
            os.environ,
            {
                "GITHUB_ACTIONS": "true",
                "GITHUB_EVENT_NAME": "pull_request",
                "GITHUB_REPOSITORY": self.auth["repository"],
                "GITHUB_REPOSITORY_ID": "77",
                "GITHUB_REF": "refs/pull/134/merge",
                "GITHUB_WORKSPACE": str(self.repo),
                "GH_TOKEN": "fixture",
            },
            clear=True,
        ).start()
        self.http = mock.patch.object(
            approval, "read_live_pr", return_value=self.live
        ).start()
        self.git = mock.patch.object(
            approval, "git_output", side_effect=self.git_result
        ).start()

    @staticmethod
    def fingerprints(data):
        return [
            {
                "line": data[: m.start()].count(b"\n") + 1,
                "sha256": hashlib.sha256(m.group()).hexdigest(),
            }
            for m in approval.DELETE.finditer(data)
        ]

    def git_result(self, repo, *args):
        return (
            (self.auth["expected_head_sha"] + "\n").encode()
            if args[0] == "rev-parse"
            else self.sql
        )

    def save(self):
        self.records_path.write_text(json.dumps([self.auth]))

    def gate(self):
        return engine.gate_database_safety(self.ctx)[0]

    def test_exact_approval_and_rechecks_allow_only_the_reviewed_file(self):
        for _ in range(2):
            self.assertEqual(self.gate().status, "WARNING")
        self.assertEqual(self.http.call_count, 2)
        self.assertTrue(engine.context_cache(self.ctx)["audited_migration_used"])
        extra = "database/other.sql"
        (self.repo / extra).write_text("DELETE FROM another_table;")
        self.ctx.changed_files.append(extra)
        self.assertEqual(self.gate().status, "FAIL")
        self.assertIn(extra, self.gate().details)

    def test_unmatched_repo_pr_and_absent_authorizations_keep_ordinary_gate(self):
        for field, value in [
            ("GITHUB_REPOSITORY", "other/repo"),
            ("GITHUB_REF", "refs/pull/135/merge"),
        ]:
            with self.subTest(field=field), mock.patch.dict(os.environ, {field: value}):
                self.assertEqual(self.gate().status, "FAIL")
        self.records_path.write_text("[]")
        self.assertEqual(self.gate().status, "FAIL")
        self.assertEqual(self.policy["minimum_thresholds"]["max_additions"], 5000)
        self.assertEqual(self.policy["minimum_thresholds"]["max_changed_files"], 200)
        self.ctx.changed_files = []
        self.assertEqual(self.gate().status, "PASS")

    def test_python_execution_review_cannot_grant_sql_qa_exception(self):
        self.auth["migration_path"] = "apps/api/alembic/versions/inherited.py"
        self.save()
        self.ctx.changed_files = ["deploy/production/hosting/prepare_application_manifest.py"]
        self.assertEqual(self.gate().status, "PASS")
        self.http.assert_not_called()

        (self.repo / self.rel).write_bytes(self.sql)
        self.ctx.changed_files.append(self.rel)
        self.assertEqual(self.gate().status, "FAIL")
        self.http.assert_not_called()

    def test_live_sql_review_and_legacy_compatibility(self):
        legacy_scope = (self.auth["repository_id"], self.auth["pr_number"])
        with mock.patch.object(approval, "LEGACY_BUNDLED_BINDINGS", frozenset({legacy_scope})), \
             mock.patch.dict(os.environ, {"PR_QA_LIVE_AUTHORIZATIONS": "true"}), \
             mock.patch.object(approval, "read_live_authorizations", return_value=("c" * 40, [])):
            self.assertEqual(self.gate().status, "WARNING")
        self.records_path.write_text("[]")
        with mock.patch.dict(os.environ, {"PR_QA_LIVE_AUTHORIZATIONS": "true"}), \
             mock.patch.object(approval, "read_live_authorizations", return_value=("c" * 40, [self.auth])):
            self.assertEqual(self.gate().status, "WARNING")
        self.assertEqual(self.gate().status, "FAIL")  # No live mode or bundled record.

    def test_one_snapshot_per_phase_and_fresh_final_revocation(self):
        self.records_path.write_text("[]")
        with mock.patch.dict(os.environ, {"PR_QA_LIVE_AUTHORIZATIONS": "true"}), \
             mock.patch.object(engine, "baseline_policy", wraps=engine.baseline_policy), \
             mock.patch("baseline_authorization.read_live_central_alignments",
                        return_value=("c" * 40, [])) as baseline_read, \
             mock.patch.object(approval, "read_live_authorizations",
                               side_effect=[("c" * 40, [self.auth]), ("d" * 40, [])]) as sql_read:
            engine.baseline_policy(self.ctx)
            self.assertEqual(self.gate().status, "WARNING")
            sql_read.assert_called_with("fixture", "c" * 40)
            baseline_read.assert_called_once_with("fixture", None)
            engine.refresh_authorization_snapshot(self.ctx)
            self.assertEqual(self.gate().status, "FAIL")
            sql_read.assert_called_with("fixture", None)

    def test_final_governance_rechecks_live_record_after_removal(self):
        self.records_path.write_text("[]")
        with mock.patch.dict(os.environ, {"PR_QA_LIVE_AUTHORIZATIONS": "true"}), \
             mock.patch.object(approval, "read_live_authorizations",
                               side_effect=[("c" * 40, [self.auth]), ("d" * 40, [])]) as lookup:
            self.assertEqual(self.gate().status, "WARNING")
            with mock.patch.object(engine, "run_if_enabled", return_value=[]), \
                 mock.patch.object(engine, "gate_release_drift", return_value=[]):
                final = engine.run_governance(self.ctx, [], mock.Mock())
            self.assertEqual(final[0].gate, "Migration Risk")
            self.assertEqual(final[0].status, "FAIL")
            self.assertEqual(lookup.call_count, 2)
            lookup.assert_called_with("fixture", None)

    def test_live_scope_cannot_shadow_then_reveal_bundled_record(self):
        legacy_scope = (self.auth["repository_id"], self.auth["pr_number"])
        with mock.patch.object(approval, "LEGACY_BUNDLED_BINDINGS", frozenset({legacy_scope})), \
             mock.patch.dict(os.environ, {"PR_QA_LIVE_AUTHORIZATIONS": "true"}), \
             mock.patch.object(approval, "read_live_authorizations",
                               return_value=("c" * 40, [self.auth])):
            self.assertEqual(self.gate().status, "FAIL")
        # A reissued bundled record for the same historical scope remains valid.
        rebound = {**self.auth,
                   "authorization_id": "00000000-0000-4000-8000-000000000136"}
        self.records_path.write_text(json.dumps([rebound]))
        with mock.patch.object(approval, "LEGACY_BUNDLED_BINDINGS", frozenset({legacy_scope})), \
             mock.patch.dict(os.environ, {"PR_QA_LIVE_AUTHORIZATIONS": "true"}), \
             mock.patch.object(approval, "read_live_authorizations",
                               return_value=("d" * 40, [])):
            self.assertEqual(self.gate().status, "WARNING")
        self.records_path.write_text("[]")
        with mock.patch.object(approval, "LEGACY_BUNDLED_BINDINGS", frozenset({legacy_scope})), \
             mock.patch.dict(os.environ, {"PR_QA_LIVE_AUTHORIZATIONS": "true"}), \
             mock.patch.object(approval, "read_live_authorizations",
                               return_value=("d" * 40, [self.auth])):
            self.assertEqual(self.gate().status, "FAIL")

        # A future executor bundle cannot add a fallback for a new live scope.
        self.records_path.write_text(json.dumps([rebound]))
        with mock.patch.dict(os.environ, {"PR_QA_LIVE_AUTHORIZATIONS": "true"}), \
             mock.patch.object(approval, "read_live_authorizations",
                               return_value=("e" * 40, [self.auth])):
            self.assertEqual(self.gate().status, "WARNING")
        with mock.patch.dict(os.environ, {"PR_QA_LIVE_AUTHORIZATIONS": "true"}), \
             mock.patch.object(approval, "read_live_authorizations",
                               return_value=("f" * 40, [])):
            self.assertEqual(self.gate().status, "FAIL")

    def test_live_sql_review_revocation_failure_and_conflict(self):
        self.records_path.write_text("[]")
        with mock.patch.dict(os.environ, {"PR_QA_LIVE_AUTHORIZATIONS": "true"}):
            for records in ([], [{**self.auth, "repository": "other/repo"}],
                            [{**self.auth, "pr_number": 135}]):
                with self.subTest(records=records), mock.patch.object(
                    approval, "read_live_authorizations", return_value=("c" * 40, records)
                ):
                    self.assertEqual(self.gate().status, "FAIL")
            with mock.patch.object(approval, "read_live_authorizations", side_effect=ValueError):
                outcome = self.gate()
                self.assertEqual(outcome.status, "FAIL")
                self.assertIn("lookup unavailable or invalid", " ".join(outcome.details))
                self.records_path.write_text(json.dumps([self.auth]))
                with mock.patch.object(approval, "LEGACY_BUNDLED_BINDINGS",
                                       frozenset({(self.auth["repository_id"], self.auth["pr_number"])})):
                    self.assertEqual(self.gate().status, "FAIL")
                self.records_path.write_text("[]")
            expired = {**self.auth, "expires_at": (self.now - timedelta(seconds=1)).isoformat()}
            with mock.patch.object(approval, "read_live_authorizations", return_value=("c" * 40, [expired])):
                self.assertEqual(self.gate().status, "FAIL")
            with mock.patch.object(approval, "read_live_authorizations", return_value=("c" * 40, [self.auth])):
                (self.repo / self.rel).write_bytes(self.sql + b"\n-- changed")
                self.assertEqual(self.gate().status, "FAIL")
                (self.repo / self.rel).write_bytes(self.sql)
                self.records_path.write_text(json.dumps([self.auth]))
                legacy_scope = (self.auth["repository_id"], self.auth["pr_number"])
                with mock.patch.object(approval, "LEGACY_BUNDLED_BINDINGS", frozenset({legacy_scope})):
                    self.assertEqual(self.gate().status, "FAIL")  # Conflicting bundled and live records.

    def test_live_sql_review_rejects_malformed_and_duplicate_records(self):
        with mock.patch.object(approval, "read_live_central_policy_file", return_value=("c" * 40, [self.auth])):
            self.assertEqual(approval.read_live_authorizations("fixture")[1], [self.auth])
        for records in ([{**self.auth, "unexpected": True}],
                        [{**self.auth, "governance": {"migration_sql_reviewers": [self.reviewer]}}],
                        [self.auth, self.auth],
                        [self.auth, {**self.auth, "repository_id": 78,
                                     "authorization_id": "00000000-0000-4000-8000-000000000135"}],
                        [{**self.auth, "repository_id": True}]):
            with self.subTest(records=records), mock.patch.object(
                approval, "read_live_central_policy_file", return_value=("c" * 40, records)
            ):
                with self.assertRaises(ValueError):
                    approval.read_live_authorizations("fixture")

    def test_all_live_binding_changes_and_stale_event_replay_fail(self):
        for field, value in [
            ("number", 135),
            ("number", True),
            ("state", "closed"),
            ("merged", True),
            ("merged", None),
            ("draft", True),
            ("head.sha", "c" * 40),
            ("base.sha", "d" * 40),
            ("head.ref", "feature/other"),
            ("base.ref", "main"),
            ("head.repo.id", 78),
            ("base.repo.id", 78),
            ("head.repo.full_name", "fork/repo"),
            ("base.repo.full_name", "other/repo"),
        ]:
            with self.subTest(field=field):
                changed = copy.deepcopy(self.live)
                parts = field.split(".")
                target = changed
                for part in parts[:-1]:
                    target = target[part]
                target[parts[-1]] = value
                self.http.return_value = changed
                self.assertEqual(self.gate().status, "FAIL")
        self.http.return_value = self.live

    def test_opt_in_live_binding_allows_only_identical_commit_trees(self):
        self.auth["binding_mode"] = "content_stable"
        self.records_path.write_text("[]")
        new_head, new_base = "c" * 40, "d" * 40
        for side, sha in (("head", new_head), ("base", new_base)):
            self.ctx.event["pull_request"][side]["sha"] = sha
            self.live[side]["sha"] = sha
        self.git.side_effect = lambda repo, *args: (
            (new_head + "\n").encode() if args == ("rev-parse", "HEAD")
            else ("e" * 40 + "\n").encode() if args[0] == "rev-parse"
            else self.sql
        )
        with mock.patch.dict(os.environ, {"PR_QA_LIVE_AUTHORIZATIONS": "true"}), mock.patch.object(
            approval, "read_live_authorizations", return_value=("e" * 40, [self.auth])
        ):
            self.assertEqual(self.gate().status, "WARNING")
            self.git.side_effect = lambda repo, *args: (
                (new_head + "\n").encode() if args == ("rev-parse", "HEAD")
                else ("f" * 40 + "\n").encode() if args == ("rev-parse", f"{new_base}^{{tree}}")
                else ("e" * 40 + "\n").encode() if args[0] == "rev-parse"
                else self.sql
            )
            self.assertEqual(self.gate().status, "FAIL")
            self.auth.pop("binding_mode")
            self.assertEqual(self.gate().status, "FAIL")

    def test_bundled_record_cannot_opt_into_content_stable_binding(self):
        self.auth["binding_mode"] = "content_stable"
        self.save()
        with self.assertRaises(ValueError):
            approval.load_authorizations()

    def test_live_api_unavailable_or_malformed_fails_closed(self):
        for value in [None, {}, [], {"number": 134}]:
            self.http.return_value = value
            self.assertEqual(self.gate().status, "FAIL")
        self.http.side_effect = ValueError("sensitive response must not escape")
        result = self.gate()
        self.assertEqual(result.status, "FAIL")
        self.assertNotIn("sensitive", str(result))

    def test_reviewer_schema_window_fingerprints_and_uuid_fail_closed(self):
        for field, value in [
            ("approved_reviewer", {"login": "other", "id": 52234089}),
            ("approved_reviewer", {"login": "SaurabhVermaIN", "id": 78}),
            ("issued_at", (self.now + timedelta(hours=1)).isoformat()),
            ("expires_at", (self.now - timedelta(seconds=1)).isoformat()),
            ("expires_at", (self.now + timedelta(hours=24)).isoformat()),
            ("issued_at", "2026-09-10T01:00:00"),
            ("expires_at", "invalid"),
            ("migration_sha256", "0" * 64),
            ("delete_fingerprints", []),
            ("authorization_id", "not-a-uuid"),
            ("unknown", True),
            ("repository_id", True),
            ("migration_path", "../outside.sql"),
        ]:
            with self.subTest(field=field):
                record = {**self.auth, field: value}
                self.records_path.write_text(json.dumps([record]))
                self.assertEqual(self.gate().status, "FAIL")
        self.records_path.write_text(json.dumps([self.auth, self.auth]))
        self.assertEqual(self.gate().status, "FAIL")

    def test_sql_changes_additional_delete_and_untracked_bytes_fail(self):
        for data in [
            self.sql + b"\n",
            self.sql + b"\nDELETE FROM other;",
            self.sql.replace(b"p_tenant", b"other"),
        ]:
            (self.repo / self.rel).write_bytes(data)
            self.assertEqual(self.gate().status, "FAIL")
        (self.repo / self.rel).write_bytes(self.sql)
        self.git.side_effect = lambda repo, *args: (
            b"c" * 40 if args[0] == "rev-parse" else self.sql
        )
        self.assertEqual(self.gate().status, "FAIL")
        self.git.side_effect = lambda repo, *args: (
            (self.auth["expected_head_sha"] + "\n").encode()
            if args[0] == "rev-parse"
            else b"different"
        )
        self.assertEqual(self.gate().status, "FAIL")

    def test_approved_deletes_do_not_mask_other_destructive_operations(self):
        for operation in [
            b"DROP TABLE other;",
            b"TRUNCATE other;",
            b"DROP DATABASE other;",
        ]:
            self.sql += b"\n" + operation
            (self.repo / self.rel).write_bytes(self.sql)
            self.auth["migration_sha256"] = hashlib.sha256(self.sql).hexdigest()
            self.save()
            self.assertEqual(self.gate().status, "FAIL")

    def test_event_and_execution_context_are_not_substitutes_for_live_identity(self):
        for key, value in [
            ("GITHUB_ACTIONS", "false"),
            ("GITHUB_EVENT_NAME", "workflow_dispatch"),
            ("GITHUB_REPOSITORY_ID", "78"),
            ("GITHUB_WORKSPACE", "/elsewhere"),
            ("GH_TOKEN", ""),
        ]:
            with self.subTest(key=key), mock.patch.dict(os.environ, {key: value}):
                self.assertEqual(self.gate().status, "FAIL")
        for field in ("head", "base"):
            self.ctx.event["pull_request"][field]["sha"] = "f" * 40
            self.assertEqual(self.gate().status, "FAIL")
            self.ctx.event["pull_request"] = copy.deepcopy(self.live)

    def test_final_governance_rechecks_and_rejects_post_validation_merge(self):
        self.assertEqual(self.gate().status, "WARNING")
        self.http.return_value = {**self.live, "merged": True, "state": "closed"}
        with (
            mock.patch.object(engine, "run_if_enabled", return_value=[]),
            mock.patch.object(engine, "gate_release_drift", return_value=[]),
        ):
            result = engine.run_governance(self.ctx, [], mock.Mock())
        self.assertEqual(result[0].gate, "Migration Risk")
        self.assertEqual(result[0].status, "FAIL")

    def test_final_governance_rejects_expiry_and_repository_reviewer_override(self):
        self.assertEqual(self.gate().status, "WARNING")
        self.auth["expires_at"] = (self.now - timedelta(seconds=1)).isoformat()
        self.save()
        with (
            mock.patch.object(engine, "run_if_enabled", return_value=[]),
            mock.patch.object(engine, "gate_release_drift", return_value=[]),
        ):
            self.assertEqual(
                engine.run_governance(self.ctx, [], mock.Mock())[0].status, "FAIL"
            )
        self.auth["expires_at"] = (self.now + timedelta(hours=1)).isoformat()
        self.auth["approved_reviewer"] = {"login": "unapproved", "id": 78}
        self.ctx.config["governance"] = {
            "migration_sql_reviewers": [self.auth["approved_reviewer"]]
        }
        self.save()
        self.assertEqual(self.gate().status, "FAIL")

    def test_expiry_during_live_lookup_fails_closed(self):
        with mock.patch.object(approval, "datetime", wraps=datetime) as clock:
            clock.now.side_effect = [self.now, self.now + timedelta(hours=2)]
            self.assertEqual(self.gate().status, "FAIL")

    def test_cleanup_rejects_previously_approved_open_pr(self):
        self.assertEqual(self.gate().status, "WARNING")
        self.records_path.write_text("[]")
        self.assertEqual(self.gate().status, "FAIL")

    def test_symlink_and_changed_statement_line_are_rejected(self):
        file = self.repo / self.rel
        file.unlink()
        target = self.repo / "outside.sql"
        target.write_bytes(self.sql)
        file.symlink_to(target)
        self.assertEqual(self.gate().status, "FAIL")
        file.unlink()
        file.write_bytes(self.sql)
        self.auth["delete_fingerprints"][0]["line"] += 1
        self.save()
        self.assertEqual(self.gate().status, "FAIL")


class BundledMigrationAuthorizationTests(unittest.TestCase):
    def test_bundled_record_is_strict_and_defaults_stay_ordinary(self):
        records = approval.load_authorizations()
        by_pr = {r["pr_number"]: r for r in records}

        # PR #118 — normalized submission migration 0038 (historical, may be expired)
        if 118 in by_pr:
            r = by_pr[118]
            self.assertEqual(r["repository_id"], 1315697868)
            self.assertEqual(r["expected_head_sha"], "bec5d1c7b2e1bc0afb8bb7db5ffd4b3240cea722")
            self.assertEqual(r["expected_base_sha"], "9743125067113b73209984a99e01982f7e7d9779")
            self.assertEqual(
                r["migration_sha256"],
                "56d29de95cd31ae88509757f414da89a679161761da07693605e0db1a631f773",
            )
            self.assertEqual([item["line"] for item in r["delete_fingerprints"]], [375, 388, 389, 390, 391])
            self.assertEqual(r["approved_reviewer"], {"login": "SaurabhVermaIN", "id": 52234089})

        # PR #241 — password management migration 0049
        self.assertIn(241, by_pr, "migration 0049 (PR #241) authorization must be present")
        r = by_pr[241]
        self.assertEqual(r["repository_id"], 1315697868)
        self.assertEqual(r["expected_head_sha"], "a89926624915444cb577002d6e26a8dde896a89a")
        self.assertEqual(r["expected_base_sha"], "ef924580fb690c1e8ec9dc0f27fa1d27b204c111")
        self.assertEqual(
            r["migration_sha256"],
            "06694f4a8181974f8f394d4e345fa7730c71494cdb276b987323bbfdb16c7958",
        )
        self.assertEqual([item["line"] for item in r["delete_fingerprints"]], [139, 143])
        self.assertEqual(r["approved_reviewer"], {"login": "SaurabhVermaIN", "id": 52234089})

        # PR712 has the same audited SQL bytes, but a new exact live binding.
        self.assertIn(712, by_pr)
        r = by_pr[712]
        self.assertEqual(r["authorization_id"], "ed89510b-7e1f-4a6c-85bb-c5411437bf0a")
        self.assertEqual(r["repository_id"], 1315697868)
        self.assertEqual(r["expected_head_sha"], "973bee62d487f4b5c1bd58b269e0a358492fd5bf")
        self.assertEqual(r["expected_base_sha"], "8ae3caaa067b3698713e514e1a834412781a93dc")
        self.assertEqual(r["migration_path"], "apps/api/alembic/sql/20260910_0038.sql")
        self.assertEqual(r["migration_sha256"], "56d29de95cd31ae88509757f414da89a679161761da07693605e0db1a631f773")
        self.assertEqual(r["delete_fingerprints"], by_pr[118]["delete_fingerprints"])
        self.assertEqual(r["approved_reviewer"], {"login": "SaurabhVermaIN", "id": 52234089})
        self.assertEqual(r["issued_at"], "2026-11-12T21:55:45Z")
        self.assertEqual(r["expires_at"], "2026-11-13T21:54:45Z")

        inherited = by_pr[787]
        self.assertEqual(inherited["expected_head_sha"], "a6e35a7ad36fbc21417a8575bb723a7948a5e8c7")
        self.assertEqual(inherited["expected_base_sha"], "739fd2759b949e3228affb69cd090b64613b159a")
        self.assertEqual(inherited["migration_sha256"], by_pr[786]["migration_sha256"])
        self.assertEqual(inherited["delete_fingerprints"], by_pr[786]["delete_fingerprints"])
        self.assertEqual(inherited["approved_reviewer"], by_pr[786]["approved_reviewer"])

        # No unknown PRs
        inherited_mother = by_pr[798]
        self.assertEqual(inherited_mother["expected_head_sha"], "ee2b975c9c5a4881d71c6cd46d17af4e2f33aeae")
        self.assertEqual(inherited_mother["expected_base_sha"], "4c31546a984e3bda42d52b11a2ce268989991eab")
        self.assertEqual(inherited_mother["migration_sha256"], "ce13743006d75236e47706abb27419388f85889d30a5bf94ae0bfd1c652ce5aa")
        self.assertEqual(inherited_mother["delete_fingerprints"], [])
        self.assertEqual(inherited_mother["approved_reviewer"], {"login": "SaurabhVermaIN", "id": 52234089})

        approved_835 = by_pr[835]
        self.assertEqual(approved_835["expected_head_sha"], "54069e56d92bfc4546d924c7963e23db4a24e439")
        self.assertEqual(approved_835["expected_base_sha"], "d63120d3a4664b163e5871aaf40eab6ad361af40")
        self.assertEqual(approved_835["migration_sha256"], "e2e6991cc2f2807942b8e37d9d0f2ae65087f084f3694805426dfdb66b88cf35")
        self.assertEqual(approved_835["delete_fingerprints"], [])
        approved_857 = by_pr[857]
        self.assertEqual(approved_857["expected_head_sha"], "e1c5f8ecdc4e5e791580cf0b5a81daf19f79a8f9")
        self.assertEqual(approved_857["expected_base_sha"], "601fd19e8fef1a93e3881cca0d0b28423d4d360b")
        self.assertEqual(approved_857["migration_sha256"], "1d0252e6d44e16f48d2974eff7bebb6b7d30f46098933681e4cdf6d1ad2da256")
        self.assertEqual(approved_857["delete_fingerprints"], [])
        approved_865 = by_pr[865]
        self.assertEqual(approved_865["expected_head_sha"], "5b7f9551b7f388e67578a06c784a0303ac63b8b9")
        self.assertEqual(approved_865["migration_sha256"], "49ae1d5be93654f0fa4a913bb4bd602658e5a963d2f09f5cbe43dad8e13fab60")
        self.assertEqual(approved_865["delete_fingerprints"], [])
        approved_872 = by_pr[872]
        self.assertEqual(approved_872["expected_head_sha"], "4c5d031e55a42173b51841f4f8144868b95a3e70")
        self.assertEqual(approved_872["expected_base_sha"], "fe7f17dd8febb7f72d01dc1d5803e2308e8bb1fc")
        self.assertEqual(approved_872["migration_sha256"], "d25364162ec3a44c8d1fd7c628170e33c1a46024de9731514007f449dd1d2d5f")
        self.assertEqual(approved_872["delete_fingerprints"], [])
        approved_913 = by_pr[913]
        self.assertEqual(approved_913["expected_head_sha"], "ae214e949b5247429ba44457048175de7b0d04fa")
        self.assertEqual(approved_913["expected_base_sha"], "7ddb93c056e9a72d44f97780777f20ae1793a333")
        self.assertEqual(approved_913["migration_sha256"], "383217777ed62d223dd267862c0b939d78f98d963a6c4726e333cac187541ab3")
        self.assertEqual(approved_913["delete_fingerprints"], [])
        approved_915 = by_pr[915]
        self.assertEqual(approved_915["expected_head_sha"], "a4488b59f7a58e92195abb6e1196a8a1bcb9240a")
        self.assertEqual(approved_915["migration_sha256"], "e4fcfdf0295f7e4e150d29d33aa931c273ffd9432f06fe0b006721ab86c57789")
        self.assertEqual(approved_915["delete_fingerprints"], [])
        known = {118, 241, 284, 712, 1348, 786, 787, 791, 798, 835, 857, 865, 872, 889, 913, 915, 935, 938}
        unknown = set(by_pr) - known
        self.assertFalse(unknown, f"unexpected migration authorization PRs: {unknown}")
        policy = json.loads((ROOT / "policy/pr-qa-policy.json").read_text())
        archived_policy = json.loads(
            subprocess.check_output(
                ["git", "show", "pr-qa-v1-rc192:policy/pr-qa-policy.json"],
                cwd=ROOT,
                text=True,
            )
        )
        baseline = archived_policy["one_time_baseline_alignment"]
        self.assertEqual(baseline["pr_number"], 118)
        self.assertEqual(baseline["repository_id"], 1315697868)
        self.assertEqual(
            baseline["expected_head_sha"],
            "bec5d1c7b2e1bc0afb8bb7db5ffd4b3240cea722",
        )
        self.assertEqual(
            baseline["expected_base_sha"],
            "9743125067113b73209984a99e01982f7e7d9779",
        )
        self.assertEqual(len(baseline["gitleaks_allowlist"]), 2)
        for limits in (policy["minimum_thresholds"], policy["defaults"]["thresholds"]):
            self.assertEqual(
                (limits["max_additions"], limits["max_changed_files"]), (5000, 200)
            )
