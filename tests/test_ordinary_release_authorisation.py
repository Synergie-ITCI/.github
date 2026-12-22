"""An ordinary FieldZilla release needs no centrally issued record.

These tests cover the acceptance scenarios of the release-authorisation
simplification: what is accepted without a record, and that every exception
class (alignment, migration, workflow/governance change, wrong commit, other
repository, expired or over-long window, changed SQL) still fails closed.
"""

import copy
import json
import re
import sys
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

from issued_windows import (  # noqa: E402
    is_sql_free_update,
    legacy_sql_free_update,
    revisions_unchanged,
    verify_issued_windows,
    verify_ordinary_release_window,
)
from qa_policy_evidence import ordinary_release_proven  # noqa: E402

REPOSITORY = "Synergie-ITCI/programme-management-platform"
NOW = datetime(2026, 12, 21, 22, 0, tzinfo=UTC)
LIVE = ["20260909_0041", "20261221_0110"]  # not the old central constant


def binding(source, base):
    """Shape of a real passing QA report (FieldZilla #1318, ordinary mode)."""
    return {
        "requested": False, "authorized": False, "relaxed_checks": [],
        "repository": REPOSITORY, "source_sha": source, "destination_sha": base,
        "changed_files": 9, "additions": 249, "deletions": 22,
        "migration_count": 0, "binary_count": 0, "environment_files": [],
        "unsafe_environment_files": [], "workflow_changes": [], "governance_files": [],
    }


def summary(source, base, **over):
    value = {"repository": REPOSITORY, "overall_result": "PASS",
             "baseline_alignment": binding(source, base)}
    value.update(over)
    return value


def manifest(n, source, base, **over):
    value = {
        "scope": "production", "operation": "rollout", "promotion_pr": n,
        "base_sha": base, "application": {"source_sha": source},
        "expires_at": (NOW + timedelta(hours=2)).isoformat().replace("+00:00", "Z"),
        "review_authorizations": {"baseline": None, "sql": None},
        "database": {"name": "fieldzilla_production", "role": "pmp_fieldzilla_prod_migrator",
                     "before": LIVE, "after": LIVE},
    }
    value.update(over)
    if "review_authorizations" not in over:
        from release_identity import derive_release

        value["review_authorizations"] = {"baseline": None, "sql": derive_release(
            value, api=api_without_sql, ordinary=True, scope_verifier=lambda *_a, **_k: SCOPE)["identity"]}
    return value


SCOPE = {"release_pr": 1318, "members": [], "files": []}


def SCOPE_FN(*_a, **_k):
    return SCOPE

GRAPH = {
    "20260730_0001_a.py": ("20260730_0001", None),
    "20260909_0041_b.py": ("20260909_0041", "20260730_0001"),
    "20261126_0081_c.py": ("20261126_0081", "20260730_0001"),
    "20261221_0110_d.py": ("20261221_0110", "20261126_0081"),
}


def api_without_sql(path):
    """Serve the reviewed migration graph and a PR file list without SQL."""
    import base64

    if "/contents/apps/api/alembic/versions" in path:
        return [{"name": n, "type": "file", "sha": f"{i:040x}"} for i, n in enumerate(GRAPH)]
    if "/git/blobs/" in path:
        name = list(GRAPH)[int(path.rsplit("/", 1)[1], 16)]
        rev, down = GRAPH[name]
        text = f'revision = "{rev}"\ndown_revision = {down!r}\n'
        return {"encoding": "base64", "content": base64.b64encode(text.encode()).decode()}
    assert "/pulls/" in path and "/files" in path, path
    return [{"filename": "apps/admin-web/src/clinicalReviewStatus.ts"}]


A, B = "a" * 40, "b" * 40
C, D = "c" * 40, "d" * 40
MARK = {"__ordinary_release__": True}


class OrdinaryReleaseProofTests(unittest.TestCase):
    def proven(self, s=None, b=None, source=A, base=B):
        s = s or summary(source, base)
        return ordinary_release_proven(s, s["baseline_alignment"] if b is None else b,
                                       source=source, base=base)

    def test_clean_report_is_an_ordinary_release(self):
        self.assertTrue(self.proven())

    def test_every_exception_class_fails_closed(self):
        for key, value in (
            ("requested", True), ("authorized", True), ("relaxed_checks", ["size"]),
            ("migration_count", 1), ("migration_count", True), ("migration_count", None),
            ("workflow_changes", [".github/workflows/x.yml"]),
            ("governance_files", ["CODEOWNERS"]),
            ("unsafe_environment_files", [".env"]),
            ("source_sha", C), ("destination_sha", D),
        ):
            with self.subTest(key=key, value=value):
                s = summary(A, B)
                s["baseline_alignment"][key] = value
                self.assertFalse(self.proven(s))

    def test_missing_field_fails_closed(self):
        for key in ("requested", "migration_count", "workflow_changes", "governance_files",
                    "unsafe_environment_files", "relaxed_checks"):
            with self.subTest(key=key):
                s = summary(A, B)
                del s["baseline_alignment"][key]
                self.assertFalse(self.proven(s))

    def test_failed_report_or_other_repository_is_rejected(self):
        self.assertFalse(self.proven(summary(A, B, overall_result="FAIL")))
        self.assertFalse(self.proven(summary(A, B, repository="Synergie-ITCI/other")))
        self.assertFalse(ordinary_release_proven(None, {}, source=A, base=B))

    def test_changed_commit_is_rejected(self):
        s = summary(A, B)
        self.assertFalse(ordinary_release_proven(s, s["baseline_alignment"], source=C, base=B))
        self.assertFalse(ordinary_release_proven(s, s["baseline_alignment"], source=A, base=D))


class ImageStageTests(unittest.TestCase):
    """The image stage has no database; it binds scope, source and base with its own identity."""

    def images(self, sql=None):
        from release_identity import derive_release

        m = {"scope": "production-images", "operation": "prepare", "promotion_pr": 1318, "base_sha": B,
             "application": {"source_sha": A}, "expires_at": (NOW + timedelta(hours=2)).isoformat().replace("+00:00", "Z"),
             "review_authorizations": {"baseline": None, "sql": sql or "release:" + "0" * 64}}
        if sql is None:
            m["review_authorizations"]["sql"] = derive_release(
                m, api=api_without_sql, scope_verifier=SCOPE_FN)["identity"]
        return m

    def test_image_stage_is_authorised_without_a_record_and_without_a_database(self):
        m = self.images()
        verify_issued_windows(m, api=api_without_sql, activated_policies=dict(MARK), now=NOW, scope_verifier=SCOPE_FN)

    def test_image_stage_with_a_wrong_identity_or_a_changed_scope_is_refused(self):
        m = self.images()
        bad = dict(m, review_authorizations={"baseline": None, "sql": "release:" + "1" * 64})
        with self.assertRaisesRegex(ValueError, "differs"):
            verify_issued_windows(bad, api=api_without_sql, activated_policies=dict(MARK), now=NOW, scope_verifier=SCOPE_FN)
        other = dict(SCOPE, members=[{"pr": 7}])
        with self.assertRaisesRegex(ValueError, "differs"):
            verify_issued_windows(m, api=api_without_sql, activated_policies=dict(MARK), now=NOW,
                                  scope_verifier=lambda *_a, **_k: other)


class OrdinaryReleaseExecutionTests(unittest.TestCase):
    def run_window(self, m, policies=MARK, api=api_without_sql):
        return verify_issued_windows(
            m, api=api, activated_policies=policies, now=NOW, scope_verifier=lambda *_a, **_k: SCOPE
        )

    def test_routine_release_needs_no_record(self):
        self.assertIsNone(self.run_window(manifest(1318, A, B)))

    def test_two_successive_routine_releases_use_the_same_policy_without_changes(self):
        # No record, no new framework release and no selection change between them:
        # the very same (unchanged) policy object authorises both.
        policies = dict(MARK)
        snapshot = copy.deepcopy(policies)
        self.run_window(manifest(1318, A, B), policies)
        self.run_window(manifest(1319, C, A, base_sha=A), policies)
        self.assertEqual(policies, snapshot)

    def test_stale_or_unexpected_database_revisions_are_rejected(self):
        for revisions in (["20260909_0041", "20261126_0081"], ["20260909_0041"],
                          ["20260909_0041", "20269999_0001"]):
            m = manifest(1318, A, B)
            m["database"]["before"] = m["database"]["after"] = revisions
            with self.subTest(revisions=revisions), self.assertRaises(ValueError):
                self.run_window(m)

    def test_without_the_proof_the_record_requirement_stays(self):
        with self.assertRaisesRegex(ValueError, "Exact central review identities"):
            self.run_window(manifest(1318, A, B), policies={})

    def test_a_named_record_never_takes_the_ordinary_path(self):
        m = manifest(1318, A, B, review_authorizations={
            "baseline": "11111111-1111-1111-1111-111111111111", "sql": None})
        # A supplied record must validate against central main; here it is unavailable.
        with self.assertRaises(ValueError):
            self.run_window(m, api=lambda path: {"object": {"sha": "x"}} if "git/ref" in path
                            else api_without_sql(path))

    def test_expired_or_overlong_or_untimed_window_is_rejected(self):
        for label, expires in (
            ("past", (NOW - timedelta(minutes=1)).isoformat()),
            ("now", NOW.isoformat()),
            ("over 24h", (NOW + timedelta(hours=24, seconds=1)).isoformat()),
            ("no timezone", "2026-12-22T00:00:00"),
            ("garbage", "tomorrow"),
        ):
            with self.subTest(label):
                with self.assertRaises(ValueError):
                    self.run_window(manifest(1318, A, B, expires_at=expires))
        with self.assertRaises(ValueError):
            m = manifest(1318, A, B)
            del m["expires_at"]
            self.run_window(m)
        verify_ordinary_release_window(
            manifest(1318, A, B, expires_at=(NOW + timedelta(hours=24)).isoformat()), now=NOW)

    def test_changed_sql_or_migration_in_the_pr_still_needs_exact_review(self):
        for name in ("apps/api/alembic/versions/20261222_0111_x.py", "db/changes.SQL"):
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, "Changed SQL or migration"):
                    self.run_window(manifest(1318, A, B), api=lambda _path, n=name: [{"filename": n}])

    def test_a_schema_change_is_not_a_sql_free_release(self):
        m = manifest(1318, A, B)
        m["database"] = dict(m["database"], after=["20260909_0041", "20261222_0111"])
        self.assertFalse(is_sql_free_update(m))
        with self.assertRaisesRegex(ValueError, "SQL-free production rollout binding differs"):
            self.run_window(m)

    def test_empty_pr_evidence_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "changed-file evidence is empty"):
            self.run_window(manifest(1318, A, B), api=lambda _path: [])


class GenericSqlFreeShapeTests(unittest.TestCase):
    def test_live_revisions_need_no_central_constant(self):
        self.assertTrue(is_sql_free_update(manifest(1318, A, B)))
        self.assertFalse(legacy_sql_free_update(manifest(1318, A, B)))

    def test_shape_violations_are_rejected(self):
        for path, value in (
            (("scope",), "production-rehearsal"), (("operation",), "recover"),
            (("promotion_pr",), True), (("promotion_pr",), 0), (("base_sha",), "xyz"),
            (("application", "source_sha"), B),
            (("review_authorizations", "sql"), "11111111-1111-1111-1111-111111111111"),
            (("review_authorizations", "baseline"), "not-a-uuid"),
            (("database", "name"), "other"), (("database", "role"), "superuser"),
            (("database", "before"), ["20260909_0041"]),
            (("database", "after"), ["20260909_0041", "20261221_0110", "20261222_0111"]),
        ):
            with self.subTest(path=path, value=value):
                changed = copy.deepcopy(manifest(1318, A, B, base_sha=B))
                changed["application"]["source_sha"] = A
                target = changed
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = value
                self.assertFalse(is_sql_free_update(changed))

    def test_revision_list_rules(self):
        good = {"before": LIVE, "after": list(LIVE)}
        self.assertTrue(revisions_unchanged(good))
        for bad in (
            {"before": [], "after": []}, {"before": LIVE + LIVE, "after": LIVE + LIVE},
            {"before": ["x"], "after": ["x"]}, {"before": LIVE, "after": LIVE[::-1]},
            {"before": "20260909_0041", "after": "20260909_0041"}, {"before": None, "after": None},
            {"before": [f"20260909_{i:04d}" for i in range(9)],
             "after": [f"20260909_{i:04d}" for i in range(9)]},
        ):
            with self.subTest(bad=bad):
                self.assertFalse(revisions_unchanged(bad))


class NoNewPerPrHandlerTests(unittest.TestCase):
    """The ladder of per-PR branches is frozen; a new release must not extend it."""

    @staticmethod
    def pr_numbers():
        found = set()
        condition = re.compile(r'promotion_pr"?\)?\s*(?:==|!=|not in|in)\s*([{(\[]?[0-9,\s]+[})\]]?)')
        for path in (ROOT / "scripts/fieldzilla-production").glob("*.py"):
            text = path.read_text()
            for match in condition.finditer(text):
                found.update(int(x) for x in re.findall(r"\d+", match.group(1)))
            found.update(int(x) for x in re.findall(r"(?m)^(?:SQL_FREE_)?PR(\d+)_", text))
            found.update(int(x) for x in re.findall(r"def verify_pr(\d+)_", text))
            found.update(int(x) for x in re.findall(r"(?m)^\s{4}(\d{3,4}): \(", text))
        return {n for n in found if n >= 100}

    def test_no_new_per_pr_branch(self):
        frozen = set(json.loads((ROOT / "tests/data/frozen_per_pr_handlers.json").read_text())["pr_numbers"])
        added = sorted(self.pr_numbers() - frozen)
        self.assertEqual(
            added, [],
            f"Per-PR handlers were added for {added}. Routine releases must use the generic "
            "path (docs/release-authorisation-architecture.md); do not add a PR number.",
        )

    def test_the_frozen_list_only_shrinks(self):
        frozen = set(json.loads((ROOT / "tests/data/frozen_per_pr_handlers.json").read_text())["pr_numbers"])
        self.assertLessEqual(len(frozen), 46)


if __name__ == "__main__":
    unittest.main()
