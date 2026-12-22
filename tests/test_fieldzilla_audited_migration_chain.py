"""Exact ordered multi-migration review record: strict, generic, data-bound."""

import base64
import copy
import hashlib
import json
import sys
import unittest
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))
sys.path.insert(0, str(ROOT / "pr-qa"))
from baseline_authorization import schema_errors
from issued_windows import verify_issued_windows
from migration_authorization import validate_records
from qa_policy_evidence import (
    CHAIN_LIMIT,
    verify_independently_reviewed_migration,
)

SOURCE, BASE = "a" * 40, "b" * 40
DIRECTORY = "apps/api/alembic/versions/"
REVISIONS = [f"20261221_{n:04d}" for n in range(100, 109)]  # parent first
SCHEMA = json.loads((ROOT / "schemas/audited-migration-authorizations.schema.json").read_text())


def migration_bytes(index, extra=b""):
    return (
        f'revision: str = "{REVISIONS[index + 1]}"\n'
        f'down_revision: str = "{REVISIONS[index]}"\n'.encode() + extra
    )


class Fixture(unittest.TestCase):
    def setUp(self):
        self.paths = [f"{DIRECTORY}{REVISIONS[n + 1]}_step.py" for n in range(8)]
        self.source = {p: migration_bytes(n) for n, p in enumerate(self.paths)}
        self.base = dict(self.source)  # already integrated, as for PR #284
        self.files = []
        self.record = {
            "authorization_id": "22222222-2222-4222-8222-222222222222",
            "repository": "Synergie-ITCI/programme-management-platform",
            "repository_id": 1315697868,
            "pr_number": 712,
            "head_ref": "staging",
            "base_ref": "main",
            "expected_head_sha": SOURCE,
            "expected_base_sha": BASE,
            "migration_path": self.paths[-1],
            "migration_sha256": hashlib.sha256(self.source[self.paths[-1]]).hexdigest(),
            "delete_fingerprints": [],
            "migration_chain": [
                {
                    "migration_path": p,
                    "migration_sha256": hashlib.sha256(self.source[p]).hexdigest(),
                    "delete_fingerprints": [],
                }
                for p in self.paths
            ],
            "expected_database": {
                "before": ["20260909_0041", REVISIONS[0]],
                "after": ["20260909_0041", REVISIONS[8]],
            },
            "approved_reviewer": {"login": "SaurabhVermaIN", "id": 52234089},
            "issued_at": "2026-12-21T10:00:00Z",
            "expires_at": "2026-12-22T09:00:00Z",
            "purpose": "Synthetic chain fixture",
        }
        self.manifest = {
            "promotion_pr": 712,
            "application": {"source_sha": SOURCE},
            "base_sha": BASE,
            "expires_at": "2026-12-21T20:00:00Z",
            "review_authorizations": {
                "baseline": "11111111-1111-4111-8111-111111111111",
                "sql": self.record["authorization_id"],
            },
            "database": {
                "before": ["20260909_0041", REVISIONS[0]],
                "after": ["20260909_0041", REVISIONS[8]],
            },
        }

    def api(self, path):
        if "/contents/" in path:
            name, ref = path.split("/contents/", 1)[1].split("?ref=")
            store = self.source if ref == SOURCE else self.base if ref == BASE else {}
            if name not in store:
                raise AssertionError("unexpected content " + name)
            return {
                "type": "file", "encoding": "base64",
                "content": base64.b64encode(store[name]).decode(),
            }
        if "/pulls/712/files?" in path:
            return self.files
        raise AssertionError("Unexpected endpoint " + path)

    def refresh(self):
        """Recompute record hashes after a deliberate change to the files."""
        for item in self.record["migration_chain"]:
            item["migration_sha256"] = hashlib.sha256(self.source[item["migration_path"]]).hexdigest()
        self.record["migration_sha256"] = self.record["migration_chain"][-1]["migration_sha256"]

    def verify(self):
        verify_independently_reviewed_migration(
            self.manifest, api=self.api,
            policies={"policy/audited-migration-authorizations.json": [self.record]},
        )


class ChainVerifierTests(Fixture):
    def test_exact_chain_integrated_on_base_is_accepted(self):
        self.verify()

    def test_chain_added_by_the_pr_is_accepted(self):
        self.base = {}
        self.files = [{"filename": p, "status": "added"} for p in self.paths]
        self.verify()

    def test_extra_migration_in_the_pr_is_refused(self):
        self.files = [{"filename": DIRECTORY + "20261221_9999_extra.py", "status": "added"}]
        with self.assertRaisesRegex(ValueError, "outside the reviewed chain"):
            self.verify()

    def test_modified_or_renamed_chain_file_in_the_pr_is_refused(self):
        for row in (
            {"filename": self.paths[2], "status": "modified"},
            {"filename": self.paths[2], "status": "renamed", "previous_filename": DIRECTORY + "old.py"},
        ):
            self.files = [row]
            with self.assertRaisesRegex(ValueError, "outside the reviewed chain"):
                self.verify()

    def test_missing_migration_is_refused(self):
        for index in (0, 3, 7):
            with self.subTest(index=index):
                self.setUp()
                del self.record["migration_chain"][index]
                self.record["migration_path"] = self.record["migration_chain"][-1]["migration_path"]
                self.record["migration_sha256"] = self.record["migration_chain"][-1]["migration_sha256"]
                with self.assertRaises(ValueError):
                    self.verify()

    def test_single_item_chain_is_refused(self):
        self.record["migration_chain"] = self.record["migration_chain"][-1:]
        with self.assertRaisesRegex(ValueError, "malformed"):
            self.verify()

    def test_reordered_migrations_are_refused(self):
        chain = self.record["migration_chain"]
        chain[3], chain[4] = chain[4], chain[3]
        with self.assertRaisesRegex(ValueError, "ordered chain"):
            self.verify()

    def test_modified_migration_bytes_are_refused(self):
        self.source[self.paths[3]] += b"# changed\n"
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.verify()

    def test_pr_head_differing_from_integrated_base_is_refused(self):
        self.base[self.paths[3]] += b"# drift\n"
        with self.assertRaisesRegex(ValueError, "differs on its base"):
            self.verify()

    def test_delete_statements_need_exact_fingerprints(self):
        self.source[self.paths[1]] += b'op.execute("DELETE FROM things;")\n'
        self.base = dict(self.source)
        self.refresh()
        with self.assertRaisesRegex(ValueError, "DELETE"):
            self.verify()
        match = b'DELETE FROM things;'
        line = self.source[self.paths[1]][: self.source[self.paths[1]].index(match)].count(b"\n") + 1
        self.record["migration_chain"][1]["delete_fingerprints"] = [
            {"line": line, "sha256": hashlib.sha256(match).hexdigest()}
        ]
        self.verify()

    def test_depends_on_branch_dependency_is_refused(self):
        self.source[self.paths[1]] += b'depends_on = "20260101_0001"\n'
        self.base = dict(self.source)
        self.refresh()
        with self.assertRaisesRegex(ValueError, "single linear"):
            self.verify()

    def test_wrong_before_or_after_is_refused(self):
        for key, value in (
            ("before", ["20260909_0041", REVISIONS[1]]),
            ("after", ["20260909_0041", REVISIONS[7]]),
            ("after", ["20260909_0041", REVISIONS[8], "20260101_0001"]),
        ):
            with self.subTest(key=key, value=value):
                self.setUp()
                self.manifest["database"][key] = value
                with self.assertRaisesRegex(ValueError, "before/after"):
                    self.verify()

    def test_record_database_must_equal_the_manifest(self):
        self.record["expected_database"]["after"] = ["20260909_0041", REVISIONS[7]]
        with self.assertRaisesRegex(ValueError, "before/after"):
            self.verify()

    def test_chain_not_starting_at_before_is_refused(self):
        self.manifest["database"]["before"] = ["20260909_0041", "20261221_0050"]
        self.record["expected_database"]["before"] = ["20260909_0041", "20261221_0050"]
        with self.assertRaisesRegex(ValueError, "ordered chain"):
            self.verify()

    def test_chain_fields_are_required_together_and_bounded(self):
        del self.record["expected_database"]
        with self.assertRaisesRegex(ValueError, "malformed"):
            self.verify()
        self.setUp()
        self.record["migration_chain"] = self.record["migration_chain"] * 3
        self.assertGreater(len(self.record["migration_chain"]), CHAIN_LIMIT)
        with self.assertRaisesRegex(ValueError, "malformed"):
            self.verify()

    def test_top_level_identity_must_equal_the_final_chain_item(self):
        self.record["migration_sha256"] = "f" * 64
        with self.assertRaisesRegex(ValueError, "identity"):
            self.verify()


class UnchangedBehaviourTests(Fixture):
    def test_single_migration_record_without_chain_fields_uses_the_old_path(self):
        path = self.paths[-1]
        record = {k: v for k, v in self.record.items() if k not in ("migration_chain", "expected_database")}
        manifest = copy.deepcopy(self.manifest)
        manifest["database"] = {"before": ["20260909_0041", REVISIONS[7]], "after": ["20260909_0041", REVISIONS[8]]}
        self.files = [{"filename": path, "status": "added"}]
        verify_independently_reviewed_migration(
            manifest, api=self.api,
            policies={"policy/audited-migration-authorizations.json": [record]},
        )
        # the old path still refuses a chain-shaped manifest for the same record
        with self.assertRaisesRegex(ValueError, "before/after"):
            verify_independently_reviewed_migration(
                self.manifest, api=self.api,
                policies={"policy/audited-migration-authorizations.json": [record]},
            )

    def test_committed_records_validate_and_carry_no_chain_fields(self):
        records = json.loads((ROOT / "policy/audited-migration-authorizations.json").read_text())
        validate_records(records)
        self.assertEqual(schema_errors(records, SCHEMA), [])
        # Only the exact FieldZilla release records (PR #284, PR #1348) may carry chain fields.
        self.assertFalse(any(
            ("migration_chain" in r or "expected_database" in r)
            and not (r.get("repository_id") == 1315697868 and r.get("pr_number") in (284, 1348))
            for r in records
        ))

    def test_schema_accepts_the_chain_record_and_rejects_unknown_chain_keys(self):
        self.assertEqual(schema_errors([self.record], SCHEMA), [])
        validate_records([self.record])
        bad = copy.deepcopy(self.record)
        bad["migration_chain"][0]["note"] = "x"
        self.assertTrue(schema_errors([bad], SCHEMA))
        bad = copy.deepcopy(self.record)
        bad["expected_database"]["extra"] = []
        self.assertTrue(schema_errors([bad], SCHEMA))

    def test_one_record_per_pr_remains_enforced(self):
        twin = copy.deepcopy(self.record)
        twin["authorization_id"] = "33333333-3333-4333-8333-333333333333"
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            validate_records([self.record, twin])


class WindowAndRepositoryBindingTests(Fixture):
    """The unchanged window/identity gate still governs chain records."""

    def setUp(self):
        super().setUp()
        self.now = datetime(2026, 12, 21, 12, tzinfo=UTC)
        self.baseline = {
            "authorization_id": self.manifest["review_authorizations"]["baseline"],
            "repository": self.record["repository"], "repository_id": 1315697868,
            "pr_number": 712, "base_ref": "main", "head_ref": "staging",
            "expected_head_sha": SOURCE, "expected_base_sha": BASE,
            "issued_at": "2026-12-21T10:00:00Z", "expires_after": "2026-12-22T09:00:00Z",
            "enabled": True, "allowed_effective_additions": 0, "allowed_changed_files": 0,
            "purpose": "Synthetic", "relaxations": [],
        }

    def issued(self, record):
        def api(path):
            if path.endswith("/git/ref/heads/main"):
                return {"object": {"sha": "c" * 40}}
            payload = (
                {"version": 1, "one_time_baseline_alignments": [self.baseline]}
                if "/pr-qa-policy.json" in path else [record]
            )
            return {"type": "file", "encoding": "base64",
                    "content": base64.b64encode(json.dumps(payload).encode()).decode()}
        verify_issued_windows(
            self.manifest, api=api, now=self.now,
            activated_policies={
                "policy/pr-qa-policy.json": {"version": 1, "one_time_baseline_alignments": [self.baseline]},
                "policy/audited-migration-authorizations.json": [record],
            },
        )

    def test_chain_record_passes_the_unchanged_window_and_binding_gate(self):
        self.issued(self.record)

    def test_expired_wrong_head_wrong_repository_records_are_refused(self):
        for key, value in (
            ("expires_at", "2026-12-21T11:00:00Z"),
            ("expected_head_sha", "d" * 40),
            ("expected_base_sha", "d" * 40),
            ("repository_id", 1),
            ("repository", "Synergie-ITCI/other-product"),
            ("pr_number", 713),
        ):
            with self.subTest(key=key):
                record = copy.deepcopy(self.record)
                record[key] = value
                with self.assertRaises(ValueError):
                    self.issued(record)

    def test_window_longer_than_24_hours_is_refused(self):
        record = copy.deepcopy(self.record)
        record["issued_at"] = "2026-12-20T10:00:00Z"
        record["expires_at"] = "2026-12-21T10:00:01Z"
        self.manifest["expires_at"] = "2026-12-21T12:30:00Z"
        self.baseline["issued_at"] = record["issued_at"]
        self.baseline["expires_after"] = "2026-12-21T13:00:00Z"
        self.now = datetime(2026, 12, 21, 12, tzinfo=UTC)
        with self.assertRaises(ValueError):
            self.issued(record)


if __name__ == "__main__":
    unittest.main()
