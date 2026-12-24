"""An image release whose own PR carries no change derives its scope from the verified baseline."""

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))

import image_publication  # noqa: E402
import issued_windows  # noqa: E402
from candidate_scope import verify_candidate_scope  # noqa: E402
from release_identity import derive_release  # noqa: E402

R = "repos/Synergie-ITCI/programme-management-platform/"
REPO = "Synergie-ITCI/programme-management-platform"


def sha(n):
    return f"{n:040x}"


BASELINE, BASE, SOURCE, CALLER, MEMBER = sha(1), sha(2), sha(3), sha(4), sha(5)
DIGEST = "sha256:" + "d" * 64


class Fake:
    def __init__(self, files=("apps/api/app/reporting.py",), qa=True, extra_commit=False, ancestor=True,
                 pr_files=(), truncated=False, tip_status=None):
        self.files, self.qa, self.extra_commit, self.ancestor = list(files), qa, extra_commit, ancestor
        self.pr_files, self.truncated, self.tip_status = list(pr_files), truncated, tip_status or {}

    def __call__(self, path):
        path = path.removeprefix(R)
        p, _, _q = path.partition("?")
        parts = p.split("/")
        if parts[0] == "compare":
            a, b = parts[1].split("...")
            if a == BASELINE and b in {BASE, CALLER}:
                status = self.tip_status.get(b, "ahead" if self.ancestor else "diverged")
                return {"status": status, "behind_by": 0 if status == "ahead" else 1,
                        "merge_base_commit": {"sha": BASELINE if self.ancestor else sha(99)}}
            if a == BASELINE and b == SOURCE:
                commits = [MEMBER] + ([sha(77)] if self.extra_commit else []) + [SOURCE]
                files = [{"filename": f} for f in self.files]
                if self.truncated:
                    files = [{"filename": f"f{i}"} for i in range(300)]
                return {"status": "ahead", "behind_by": 0, "total_commits": len(commits),
                        "commits": [{"sha": s} for s in commits], "files": files}
            raise AssertionError(path)
        if parts[0] == "pulls":
            n = int(parts[1])
            if n == 1366:
                if len(parts) == 2:
                    return {"head": {"sha": SOURCE, "repo": {"full_name": REPO}}, "base": {"ref": "main"}}
                if parts[2] == "commits":
                    return [{"sha": SOURCE}]
                if parts[2] == "files":
                    return [{"filename": f} for f in self.pr_files]
            if n == 1365:
                if len(parts) == 2:
                    return {"merged_at": "t", "merge_commit_sha": MEMBER,
                            "head": {"sha": sha(6), "repo": {"full_name": REPO}}}
                if parts[2] == "commits":
                    return [{"sha": sha(6)}]
                if parts[2] == "files":
                    return [{"filename": f} for f in self.files]
        if parts[0] == "commits" and parts[2] == "pulls":
            return [{"number": 1365, "merged_at": "t"}] if parts[1] == MEMBER else []
        if parts[0] == "commits" and parts[2] == "check-runs":
            ok = self.qa or parts[1] != sha(6)
            return {"check_runs": [{"name": name, "status": "completed", "completed_at": "2026-12-21T10:00:00Z",
                                    "id": 1, "conclusion": "success" if ok else "failure",
                                    "app": {"slug": "github-actions"}}
                                   for name in ("pr-qa / Pull Request Quality Assurance", "Architecture Governance")]}
        raise AssertionError(path)


def manifest(baseline=BASELINE):
    m = {"promotion_pr": 1366, "application": {"source_sha": SOURCE}, "base_sha": BASE, "caller_sha": CALLER,
         "scope": "production-images", "review_authorizations": {"baseline": None, "sql": "release:" + "0" * 64}}
    if baseline is not None:
        m["scope_baseline_sha"] = baseline
        m["scope_baseline_api_digest"] = DIGEST
    return m


class ScopeBaselineTests(unittest.TestCase):
    def test_scope_is_derived_from_the_baseline_and_bound(self):
        scope = verify_candidate_scope(manifest(), api=Fake())
        self.assertEqual(scope["baseline_sha"], BASELINE)
        self.assertEqual([m["pr"] for m in scope["members"]], [1365])
        self.assertEqual(scope["files"], ["apps/api/app/reporting.py"])
        self.assertEqual(scope["own_commits"], [SOURCE])

    def test_baseline_changes_the_release_identity(self):
        with_baseline = derive_release(dict(manifest(), qa_evidence={}), api=Fake(), ordinary=True)
        self.assertEqual(with_baseline["scope"]["baseline_sha"], BASELINE)
        self.assertIn("release:", with_baseline["identity"])
        other = dict(manifest(), scope_baseline_sha=sha(8))
        with self.assertRaises(Exception):
            derive_release(other, api=Fake(), ordinary=True)

    def test_without_a_baseline_an_empty_pr_is_still_refused_and_records_are_unchanged(self):
        with self.assertRaisesRegex(ValueError, "is empty"):
            issued_windows.verify_no_changed_sql(manifest(None), api=Fake())

    def test_baseline_must_precede_base_and_source(self):
        for bad in (SOURCE, BASE, "not-a-sha", sha(0xabc).upper()):
            with self.assertRaises(ValueError):
                verify_candidate_scope(manifest(bad), api=Fake())

    def test_baseline_that_is_not_an_ancestor_of_base_or_main_is_refused(self):
        with self.assertRaisesRegex(ValueError, "strict ancestor"):
            verify_candidate_scope(manifest(), api=Fake(ancestor=False))
        for tip in (BASE, CALLER):
            with self.assertRaisesRegex(ValueError, "strict ancestor"):
                verify_candidate_scope(manifest(), api=Fake(tip_status={tip: "behind"}))

    def test_unexplained_commit_in_the_span_is_refused(self):
        with self.assertRaisesRegex(ValueError, "not explained"):
            verify_candidate_scope(manifest(), api=Fake(extra_commit=True))

    def test_member_without_passing_required_checks_is_refused(self):
        with self.assertRaisesRegex(ValueError, "Required check"):
            verify_candidate_scope(manifest(), api=Fake(qa=False))

    def test_file_not_changed_by_a_reviewed_member_is_refused(self):
        class Extra(Fake):
            def __call__(self, path):
                data = super().__call__(path)
                if "compare/" + BASELINE + "..." + SOURCE in path:
                    data["files"].append({"filename": "apps/api/unreviewed.py"})
                return data

        with self.assertRaisesRegex(ValueError, "no approved member"):
            verify_candidate_scope(manifest(), api=Extra())

    def test_empty_or_truncated_baseline_file_evidence_is_refused(self):
        with self.assertRaisesRegex(ValueError, "no changed files"):
            verify_candidate_scope(manifest(), api=Fake(files=()))
        with self.assertRaisesRegex(ValueError, "unavailable or exceeds"):
            verify_candidate_scope(manifest(), api=Fake(truncated=True))

    def test_sql_or_migration_in_the_baseline_span_is_refused_for_publication(self):
        for name in ("apps/api/alembic/versions/x.py", "db/change.SQL"):
            with self.assertRaisesRegex(ValueError, "SQL"):
                issued_windows.verify_no_changed_sql(manifest(), api=Fake(files=(name,)))
        issued_windows.verify_no_changed_sql(manifest(), api=Fake())

    def test_sql_in_the_release_pr_itself_is_still_refused_with_a_baseline(self):
        with self.assertRaisesRegex(ValueError, "SQL"):
            issued_windows.verify_no_changed_sql(manifest(), api=Fake(pr_files=("db/x.sql",)))

    def test_baseline_without_a_named_digest_is_refused(self):
        m = manifest()
        del m["scope_baseline_api_digest"]
        with self.assertRaisesRegex(ValueError, "digest"):
            verify_candidate_scope(m, api=Fake())

    def test_registry_must_resolve_the_baseline_commit_to_the_named_digest(self):
        import hashlib
        import json as _json
        raw = _json.dumps({"schemaVersion": 2})
        real = "sha256:" + hashlib.sha256(raw.encode()).hexdigest()

        def publisher(manifest_, reply):
            p = object.__new__(image_publication.Publisher)
            p.manifest, p.kinds = manifest_, ("api", "admin-web")
            p.aws = lambda service, action, request: reply
            return p

        good = {"images": [{"imageManifest": raw, "imageId": {"imageTag": BASELINE, "imageDigest": real}}]}
        m = dict(manifest(), scope_baseline_api_digest=real)
        publisher(m, good).verify_baseline_image()
        publisher(manifest(None), {}).verify_baseline_image()  # no baseline: nothing to check
        for reply in (
            {"images": [], "failures": [{"failureCode": "ImageNotFound"}]},
            {"images": good["images"], "failures": [{"x": 1}]},
            {"images": [{"imageManifest": raw, "imageId": {"imageTag": BASELINE, "imageDigest": DIGEST}}]},
            {"images": [{"imageManifest": raw, "imageId": {"imageTag": sha(9), "imageDigest": real}}]},
        ):
            with self.assertRaises(ValueError):
                publisher(m, reply).verify_baseline_image()
        with self.assertRaises(ValueError):  # a different digest than the named one
            publisher(manifest(), good).verify_baseline_image()

    def test_request_accepts_only_an_exact_baseline_field(self):
        base = {
            "operation": "prepare", "scope": "production-images", "application": {"source_sha": SOURCE},
            "caller_sha": CALLER, "base_sha": BASE, "central_tag": "t", "central_sha": sha(9),
            "promotion_pr": 1366, "expires_at": "x", "review_authorizations": {"baseline": None, "sql": "s"},
            "qa_evidence": {}, "recipes": {k: {"path": image_publication.RECIPES[k], "sha256": "a" * 64}
                                           for k in image_publication.KINDS},
            "existing_images": {k: None for k in image_publication.KINDS},
        }
        image_publication.validate_request(base)
        image_publication.validate_request(dict(base, scope_baseline_sha=BASELINE, scope_baseline_api_digest=DIGEST))
        for bad in ("abc", "A" * 40, None, 5):
            with self.assertRaises(ValueError):
                image_publication.validate_request(
                    dict(base, scope_baseline_sha=bad, scope_baseline_api_digest=DIGEST))
        with self.assertRaises(ValueError):  # the commit and the digest travel together
            image_publication.validate_request(dict(base, scope_baseline_sha=BASELINE))
        with self.assertRaises(ValueError):
            image_publication.validate_request(dict(base, scope_baseline_api_digest=DIGEST))
        with self.assertRaises(ValueError):
            image_publication.validate_request(
                dict(base, scope_baseline_sha=BASELINE, scope_baseline_api_digest="sha256:short"))
        with self.assertRaises(ValueError):
            image_publication.validate_request(dict(copy.deepcopy(base), surprise=True))


if __name__ == "__main__":
    unittest.main()
