"""Volunteer-CSV release identity and the split pre-build / post-build verification (re-keyed from the open draft #1428 to the merged #1434).

The tests use a synthetic product repository built from the module's own reviewed constants; nothing here reads the network or a real checkout.
Each regression below is named after the defect it pins (C1-C7 of the 1 Jan 2027 binding-chain investigation).
"""

import base64
import copy
import json
import sys
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))
import admin_release_entry as entry_module  # noqa: E402
import candidate_images  # noqa: E402
import compatible_expansion  # noqa: E402
import csv_image_scope as c  # noqa: E402

NOW = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)
SOURCE = b"revision = 'x'\n"            # no upgrade(): alembic_risk classifies it "enhanced", which is what the audit path requires
AUDIT_ID = "11111111-2222-3333-4444-555555555555"
MAIN = "a" * 40
GH_REHEARSED, GH_RELEASE = "1" * 40, "2" * 40
ROOT_REHEARSED = c.CANDIDATE_TREE
OTHER_TOP = {"docs": "d" * 40, "infra": "e" * 40}


def sha(text):
    import hashlib

    return hashlib.sha256(text.encode()).hexdigest()


def bound(**extra):
    values = {
        "qa_release": "pr-qa-v1-rc999", "qa_sha": "b" * 40, "qa_run_id": 11, "qa_artifact_id": 12, "qa_archive_sha256": sha("qa"),
        "audit_authorization_id": AUDIT_ID,
        "builder_tag": "pr-qa-v1-rc998", "builder_sha": "c" * 40, "builder_caller": "d" * 40,
        "artifact_id": 21, "run_id": 22, "archive_sha256": sha("zip"),
        "api_image_digest": "sha256:" + sha("api"), "api_archive_sha256": sha("apiz"),
        "admin_image_digest": "sha256:" + sha("admin"), "admin_archive_sha256": sha("adminz"),
        "rehearsal_run_id": 31, "rehearsal_receipt_sha256": sha("receipt"), "rehearsal_tier": "rehearsal-ci-postgres",
        "staging_catalog_fingerprint": sha("catalog"),
    }
    values.update(extra)
    return values


def prebuild_only():
    return {key: (value if key in c.PREBUILD_KEYS else None) for key, value in bound().items()}


def admin_entry(pending):
    entry = copy.deepcopy(entry_module.ENTRY)
    entry.update(admin_digest=pending["admin_image_digest"], api_digest=pending["api_image_digest"])
    return entry


def tree_sha(name):
    return sha("tree:" + name)[:40]


class Product:
    """Just enough of the GitHub API for verify_scope, with the reviewed identity and a switchable defect."""

    def __init__(self, *, pending, migration_patch=None, audit_rows=None, **defects):
        self.pending, self.defects = pending, defects
        self.calls = []
        rehearsed_gh = {path: blob for path, blob in c.CALLER_BLOBS.items()}
        rehearsed_gh[".github/workflows/other.yml"] = "f" * 40
        release_gh = {**rehearsed_gh, **c.REHEARSAL_FILE_BLOBS}
        if defects.get("v2_callers_in_release"):
            release_gh.update({path: v2 for path, (_v1, v2) in c.GATE_D_CALLER_REPIN.items()})
        self.gh = {GH_REHEARSED: rehearsed_gh, GH_RELEASE: release_gh}
        self.migration = SOURCE + (b"#" if defects.get("migration_bytes") else b"")
        self.rows = audit_rows if audit_rows is not None else [self.row()]

    def row(self, **over):
        row = {
            "authorization_id": AUDIT_ID, "repository": c.REPOSITORY, "repository_id": 1315697868, "pr_number": c.CSV_PR, "base_ref": "main",
            "expected_head_sha": c.IDENTITY["head"], "expected_base_sha": c.IDENTITY["base"], "migration_path": c.MIGRATION_PATH,
            "migration_sha256": c.MIGRATION_SHA256, "delete_fingerprints": [], "expected_database": c.EXPECTED_DATABASE,
            "approved_reviewer": c.REVIEWER, "issued_at": "2027-01-02T10:00:00+00:00", "expires_at": "2027-01-03T09:00:00+00:00",
        }
        row.update(over)
        return row

    def manifest(self):
        return {
            "scope": "production-images", "operation": "prepare", "promotion_pr": c.CSV_PR, "application": {"source_sha": c.IDENTITY["head"]},
            "base_sha": c.IDENTITY["base"], "review_authorizations": {"baseline": None, "sql": AUDIT_ID},
            "existing_images": {"api": None, "admin-web": None}, "recipes": {"api": {}, "admin-web": {}},
            "qa_evidence": c.qa_evidence(self.pending), "expires_at": "2027-01-02T20:00:00+00:00",
        }

    def policies(self):
        return {c.AUDIT_POLICY_PATH: self.rows}

    def __call__(self, path):
        self.calls.append(path)
        repo, ident, d = f"repos/{c.REPOSITORY}/", c.IDENTITY, self.defects
        if path == repo + f"pulls/{c.CSV_PR}":
            if d.get("draft"):
                return {"state": "open", "draft": True, "merged": False, "head": {"sha": c.CANDIDATE_HEAD}, "base": {"sha": ident["base"], "ref": "main"}, "merge_commit_sha": None}
            return {"state": "closed", "draft": False, "merged": True, "head": {"sha": ident["head"]}, "base": {"sha": ident["base"], "ref": "main"}, "merge_commit_sha": ident["merge"]}
        if path == repo + f"compare/{ident['merge']}...main":
            return {"status": "diverged" if d.get("off_main") else "ahead"}
        if path == repo + f"git/commits/{ident['head']}":
            return {"tree": {"sha": ident["tree"]}, "parents": [{"sha": ident["base"]}]}
        if path == repo + f"git/commits/{ident['merge']}":
            return {"tree": {"sha": "9" * 40 if d.get("merge_tree") else ident["tree"]}, "parents": [{"sha": ident["base"]}, {"sha": ident["head"]}]}
        if path == repo + f"git/commits/{c.CANDIDATE_HEAD}":
            return {"tree": {"sha": c.CANDIDATE_TREE}, "parents": []}
        if path.startswith(repo + "git/trees/"):
            tree = path[len(repo + "git/trees/"):].split("?")[0]
            if tree in (c.CANDIDATE_TREE, ident["tree"], "9" * 40):
                gh = GH_REHEARSED if tree == c.CANDIDATE_TREE else GH_RELEASE
                top = {**OTHER_TOP, **({"smuggled": "5" * 40} if tree == "9" * 40 else {})}          # "9"*40: a merge tree with an entry the rehearsed tree does not have
                return {"truncated": False, "tree": [{"path": "apps", "sha": c.APPS_TREE}, {"path": "scripts", "sha": c.SCRIPTS_TREE}, {"path": ".github", "sha": gh},
                                                      *({"path": k, "sha": v} for k, v in top.items())]}
            if tree in self.gh:
                return {"truncated": False, "tree": [{"path": p[len(".github/"):], "type": "blob", "sha": b} for p, b in self.gh[tree].items()]}
        if path == repo + f"compare/{c.SPAN_BASE}...{ident['head']}":
            files = [{"filename": p, "status": "modified", "sha": b} for p, b in c.CHANGED_BLOBS.items()]
            files += [{"filename": p, "status": "added", "sha": b} for p, b in c.REHEARSAL_FILE_BLOBS.items()]
            if d.get("extra_file"):
                files.append({"filename": "apps/api/app/main.py", "status": "modified", "sha": "7" * 40})
            return {"status": "ahead", "behind_by": 0, "total_commits": 1, "files": files}
        if path == repo + f"contents/{c.MIGRATION_PATH}?ref={ident['head']}":
            return {"type": "file", "encoding": "base64", "content": base64.b64encode(self.migration).decode(), "sha": c.MIGRATION_BLOB}
        if path == f"repos/{c.CENTRAL}/git/ref/heads/main":
            return {"object": {"sha": MAIN}}
        if path == f"repos/{c.CENTRAL}/contents/{c.AUDIT_POLICY_PATH}?ref={MAIN}":
            return {"type": "file", "encoding": "base64", "content": base64.b64encode(json.dumps(self.rows).encode()).decode()}
        raise AssertionError("unexpected API read: " + path)


def run_facts(**over):
    facts = {
        "id": 31, "head_sha": "8" * 40, "status": "completed", "conclusion": "success", "run_attempt": 1, "event": "workflow_dispatch", "head_branch": "main", "on_main": True,
        "path": compatible_expansion.R1_WORKFLOW, "workflow_blob": compatible_expansion.REHEARSAL_WORKFLOWS[compatible_expansion.R1_WORKFLOW],
        "support_blobs": dict(compatible_expansion.REHEARSAL_SUPPORT_FILES), "workflow_names_candidate": c.CANDIDATE_HEAD,
    }
    facts.update(over)
    return facts


class Scope(unittest.TestCase):
    def setUp(self):
        self.enter = []
        self.migration_patch = [patch.object(c, "MIGRATION_SHA256", sha_of(SOURCE)), patch.object(c, "MIGRATION_BLOB", "3" * 40)]
        for p in self.migration_patch:
            p.start()
            self.addCleanup(p.stop)

    def verify(self, pending, phase="full", *, facts=None, **defects):
        product = Product(pending=pending, **defects)
        with patch("expansion_facts.rehearsal_run_facts", return_value=facts if facts is not None else run_facts()):
            c.verify_scope(product.manifest(), api=product, activated_policies=product.policies(), now=NOW, phase=phase, pending=pending, entry=admin_entry(bound()))
        return product


def sha_of(data):
    import hashlib

    return hashlib.sha256(data).hexdigest()


class IdentityTests(Scope):
    def test_identity_is_the_merged_pr_not_the_draft(self):  # C1
        self.assertEqual((c.CSV_PR, entry_module.CSV_PR), (1434, 1434))
        self.assertNotEqual(c.CSV_PR, c.DRAFT_PR)
        self.assertNotEqual(c.IDENTITY["head"], c.CANDIDATE_HEAD)
        self.assertEqual(c.IDENTITY["tree"], "f57b545b0f9382386284eb719d24fb07cb4fd324")
        self.assertEqual({k: entry_module.ENTRY[k + "_sha"] for k in ("head", "base", "merge")}, {k: c.IDENTITY[k] for k in ("head", "base", "merge")})
        self.assertEqual(c.build_tuple()[:3], (c.IDENTITY["head"], c.IDENTITY["base"], c.IDENTITY["merge"]))

    def test_draft_identity_is_refused_everywhere(self):  # C1
        for bad in ({**c.IDENTITY, "pr": c.DRAFT_PR}, {**c.IDENTITY, "head": c.CANDIDATE_HEAD}):
            with self.assertRaises(ValueError):
                c.prebuild_release(bound(), bad)
            with self.assertRaises(ValueError):
                c.build_tuple(bound(), bad)
        with self.assertRaisesRegex(ValueError, "merge identity differs"):
            self.verify(bound(), "prebuild", draft=True)

    def test_unmerged_lineage_and_wrong_trees_are_refused(self):
        with self.assertRaisesRegex(ValueError, "not on product main"):
            self.verify(bound(), "prebuild", off_main=True)
        with self.assertRaises(ValueError):
            self.verify(bound(), "prebuild", merge_tree=True)

    def test_candidate_images_registers_the_release_and_not_the_draft(self):  # C2
        self.assertIn(1434, candidate_images.RELEASES)
        self.assertNotIn(1428, candidate_images.RELEASES)
        head, base, merge, qa_release, qa_sha = candidate_images.RELEASES[1434]
        self.assertEqual((head, base, merge), (c.IDENTITY["head"], c.IDENTITY["base"], c.IDENTITY["merge"]))
        self.assertEqual((qa_release, qa_sha), (c.PENDING["qa_release"], c.PENDING["qa_sha"]))

    def test_candidate_build_refuses_while_qa_release_is_unbound(self):  # C2
        manifest = {"promotion_pr": 1434, "application": {"source_sha": c.IDENTITY["head"]}, "base_sha": c.IDENTITY["base"], "qa_evidence": {}}
        with patch("candidate_images.validate_request"), self.assertRaisesRegex(ValueError, "QA release is not bound"):
            candidate_images.verify_release(manifest, {}, "e" * 40)


class PhaseTests(Scope):
    def test_unbound_scaffold_refuses_and_names_every_missing_value(self):  # scaffold (e)
        self.assertEqual(set(c.missing(c.PENDING)), set(c.PREBUILD_KEYS + c.POSTBUILD_KEYS))
        for call in (c.prebuild_release, c.release, c.qa_evidence):
            with self.assertRaises(ValueError):
                call()
        with self.assertRaises(ValueError):
            c.verify_scope({}, api=lambda path: {}, activated_policies={})
        self.assertIsNone(entry_module.ENTRY["admin_digest"])
        with self.assertRaises(entry_module.EntryError):
            entry_module.require_ready()

    def test_fully_synthetic_bound_set_is_accepted(self):
        pending = bound()
        self.verify(pending, "full")
        record = c.release(pending)
        self.assertEqual(record["merge"], c.IDENTITY["merge"])
        self.assertEqual(record["artifact_name"], "fieldzilla-pr1434-candidate-images-" + c.IDENTITY["merge"])
        c.bind_admin_entry(pending, admin_entry(pending))

    def test_prebuild_passes_without_any_post_build_value(self):  # C3 (circular build/binding)
        pending = prebuild_only()
        self.verify(pending, "prebuild")
        with self.assertRaisesRegex(ValueError, "no eligible artifacts yet"):
            self.verify(pending, "full")
        with self.assertRaises(ValueError):
            self.verify(pending, "no-such-phase")

    def test_prebuild_still_checks_everything_it_can(self):
        for defect in ({"migration_bytes": True}, {"extra_file": True}):
            with self.assertRaises(ValueError):
                self.verify(prebuild_only(), "prebuild", **defect)
        with self.assertRaisesRegex(ValueError, "not the one bound"):
            self.verify({**prebuild_only(), "audit_authorization_id": "99999999-2222-3333-4444-555555555555"}, "prebuild")
        product = Product(pending=prebuild_only())
        manifest = product.manifest()
        manifest["qa_evidence"] = {**manifest["qa_evidence"], "policy_sha": "0" * 40}
        with self.assertRaisesRegex(ValueError, "authority differs"):
            c.verify_scope(manifest, api=product, activated_policies=product.policies(), now=NOW, phase="prebuild", pending=prebuild_only())

    def test_build_stage_asks_only_for_the_prebuild_phase(self):  # C3
        manifest = {"promotion_pr": 1434, "application": {"source_sha": c.IDENTITY["head"]}, "base_sha": c.IDENTITY["base"], "qa_evidence": {"policy_release": "pr-qa-v1-rc999", "policy_sha": "b" * 40}}
        with patch.dict(candidate_images.RELEASES, {1434: (c.IDENTITY["head"], c.IDENTITY["base"], c.IDENTITY["merge"], "pr-qa-v1-rc999", "b" * 40)}), \
                patch("candidate_images.validate_request"), patch("candidate_images.verify_candidate_image_context"), patch("candidate_images.verify_qa_policy_evidence"), \
                patch("candidate_images.verify_issued_windows") as windows, patch("candidate_images.github_api", return_value={"merge_commit_sha": c.IDENTITY["merge"]}):
            try:
                candidate_images.verify_release(manifest, {"GITHUB_RUN_ATTEMPT": "1"}, "e" * 40)
            except ValueError:
                pass
        windows.assert_called_once()
        self.assertEqual(windows.call_args.kwargs["scope_phase"], "prebuild")

    def test_issued_windows_defaults_to_the_strict_phase(self):  # C3
        import issued_windows

        with patch("csv_image_scope.verify_scope") as scope:
            issued_windows.verify_issued_windows({"promotion_pr": 1434}, api=None, activated_policies={})
            issued_windows.verify_issued_windows({"promotion_pr": 1434}, api=None, activated_policies={}, scope_phase="prebuild")
        self.assertEqual([call.kwargs["phase"] for call in scope.call_args_list], ["full", "prebuild"])


class PostBuildTests(Scope):
    def test_post_build_requires_matching_immutable_digests(self):
        base = bound()
        for key, value in (("api_image_digest", "sha256:" + "0" * 63), ("admin_image_digest", base["api_image_digest"]), ("api_archive_sha256", "xyz"),
                           ("builder_sha", "main"), ("rehearsal_tier", "local"), ("run_id", 0), ("artifact_id", True)):
            with self.assertRaises(ValueError, msg=key):
                c.release({**base, key: value})
        product = Product(pending=base)
        manifest = product.manifest()
        manifest["candidate_images"] = copy.deepcopy(c.release(base)["candidate"])
        with patch("expansion_facts.rehearsal_run_facts", return_value=run_facts()):
            c.verify_scope(manifest, api=product, activated_policies=product.policies(), now=NOW, pending=base, entry=admin_entry(base))
            manifest["candidate_images"]["images"]["api"]["image_digest"] = "sha256:" + "5" * 64
            with self.assertRaisesRegex(ValueError, "Candidate artifact or image digests differ"):
                c.verify_scope(manifest, api=product, activated_policies=product.policies(), now=NOW, pending=base, entry=admin_entry(base))

    def test_admin_entry_must_name_the_same_two_images(self):
        pending = bound()
        entry = admin_entry(pending)
        c.bind_admin_entry(pending, entry)
        for key in ("admin_digest", "api_digest"):
            with self.assertRaises(ValueError):
                c.bind_admin_entry(pending, {**entry, key: "sha256:" + "6" * 64})
        with self.assertRaises(ValueError):
            c.bind_admin_entry(pending, {**entry, "merge_sha": "7" * 40})

    def test_missing_or_wrong_rehearsal_is_refused(self):  # C6 (no rehearsal run has ever existed)
        with self.assertRaises(ValueError):
            c.release({**bound(), "rehearsal_run_id": None})
        for facts in ({}, run_facts(conclusion="failure"), run_facts(workflow_names_candidate="0" * 40), run_facts(support_blobs={}), run_facts(head_sha=c.CANDIDATE_HEAD)):
            with self.assertRaisesRegex(ValueError, "rehearsal"):
                self.verify(bound(), "full", facts=facts)

    def test_expansion_evidence_must_be_the_bound_one(self):
        pending = bound()
        receipt = {"run_id": pending["rehearsal_run_id"], "candidate_head_sha": c.CANDIDATE_HEAD, "migration_blob_sha": c.MIGRATION_BLOB}
        evidence = {"migration_path": c.MIGRATION_PATH, "migration_blob_sha": c.MIGRATION_BLOB, "database_revisions_before": c.EXPECTED_DATABASE["before"],
                    "database_revisions_after": c.EXPECTED_DATABASE["after"], "revision": c.EXPECTED_DATABASE["after"][-1], "running_api_head": c.EXPECTED_DATABASE["before"][-1],
                    "rehearsal_tier": pending["rehearsal_tier"], "staging_receipt_sha256": pending["rehearsal_receipt_sha256"], "staging_receipt": receipt}
        c.bind_expansion(evidence, c.IDENTITY["head"], pending)
        with self.assertRaises(ValueError):
            c.bind_expansion(evidence, c.CANDIDATE_HEAD, pending)         # the draft head is not the release head
        with self.assertRaises(ValueError):
            c.bind_expansion({**evidence, "staging_receipt_sha256": sha("other")}, c.IDENTITY["head"], pending)


class AuditWindowTests(Scope):
    def test_window_of_at_most_24_hours_containing_execution_passes(self):
        self.verify(prebuild_only(), "prebuild", audit_rows=None)

    def test_window_rules(self):
        cases = {
            "over 24 h": {"issued_at": "2027-01-02T09:00:00+00:00", "expires_at": "2027-01-03T09:00:01+00:00"},
            "not yet issued": {"issued_at": "2027-01-02T13:00:00+00:00", "expires_at": "2027-01-03T12:00:00+00:00"},
            "expired before the execution end": {"issued_at": "2027-01-02T00:00:00+00:00", "expires_at": "2027-01-02T19:00:00+00:00"},
            "no timezone": {"issued_at": "2027-01-02T10:00:00", "expires_at": "2027-01-03T09:00:00"},
        }
        for name, over in cases.items():
            product = Product(pending=prebuild_only())
            product.rows = [product.row(**over)]
            with self.assertRaisesRegex((ValueError, TypeError), "window|offset|aware|naive", msg=name):
                c.verify_scope(product.manifest(), api=product, activated_policies=product.policies(), now=NOW, phase="prebuild", pending=prebuild_only())
        product = Product(pending=prebuild_only())
        product.rows = [product.row(issued_at="2027-01-02T09:00:00+00:00", expires_at="2027-01-03T09:00:00+00:00")]
        c.verify_scope(product.manifest(), api=product, activated_policies=product.policies(), now=NOW, phase="prebuild", pending=prebuild_only())

    def test_row_must_bind_exact_head_base_migration_and_database(self):
        for over in ({"expected_head_sha": c.CANDIDATE_HEAD}, {"pr_number": 1428}, {"expected_base_sha": "0" * 40}, {"migration_sha256": "0" * 64},
                     {"expected_database": {"before": [], "after": []}}, {"approved_reviewer": {"login": "x", "id": 1}}):
            product = Product(pending=prebuild_only())
            product.rows = [product.row(**over)]
            with self.assertRaises(ValueError, msg=str(over)):
                c.verify_scope(product.manifest(), api=product, activated_policies=product.policies(), now=NOW, phase="prebuild", pending=prebuild_only())

    def test_live_row_must_equal_the_activated_qa_release_row(self):
        product = Product(pending=prebuild_only())
        with self.assertRaisesRegex(ValueError, "activated immutable QA release"):
            c.verify_scope(product.manifest(), api=product, activated_policies={c.AUDIT_POLICY_PATH: []}, now=NOW, phase="prebuild", pending=prebuild_only())
        product.rows = []
        with self.assertRaisesRegex(ValueError, "absent, revoked or ambiguous"):
            c.verify_scope(product.manifest(), api=product, activated_policies=product.policies(), now=NOW, phase="prebuild", pending=prebuild_only())

    def test_single_0114_review_refuses_chain_shape(self):
        product = Product(pending=prebuild_only())
        product.rows = [product.row(migration_chain=[{
            "migration_path": c.MIGRATION_PATH,
            "migration_sha256": c.MIGRATION_SHA256,
            "delete_fingerprints": [],
        }])]
        with self.assertRaisesRegex(ValueError, "single 0114 migration"):
            c.verify_scope(product.manifest(), api=product, activated_policies=product.policies(), now=NOW, phase="prebuild", pending=prebuild_only())


class CallerTests(unittest.TestCase):
    V3 = {path: v3 for path, (_v1, v3) in c.GATE_D_CALLER_REPIN.items()}

    def jobs(self, pending=None, *, builder_tag=None, extra=""):
        pending = pending or bound()
        rel = c.release(pending)
        guard = "github.ref == 'refs/heads/main' && github.event_name == 'workflow_dispatch'"
        uses = c.CANDIDATE_IMAGES_WORKFLOW
        build = f"""  build-csv:
    if: {guard} && inputs.mode == 'build-reviewed-candidates' && inputs.source_sha == '{rel['head']}'
    uses: {uses}@{builder_tag or rel['builder_tag']}
    with:
      mode: build
      workflow-tag: {rel['builder_tag']}
      central-sha: {rel['builder_sha']}
      caller-sha: ${{{{ inputs.caller_sha }}}}
      candidate-merge-sha: {rel['merge']}
      candidate-artifact-name: {rel['artifact_name']}
"""
        publish = f"""  publish-csv:
    if: {guard} && contains(fromJSON('["prepare-candidate-publication","publish-candidate-images"]'), inputs.mode) && inputs.source_sha == '{rel['head']}'
    uses: {uses}@pr-qa-v1-rc997
    with:
      workflow-tag: pr-qa-v1-rc997
      central-sha: {'9' * 40}
"""
        return build + publish + extra

    HEAD = "name: hosting\non:\n  workflow_dispatch: {}\njobs:\n  old-job:\n    if: github.ref == 'refs/heads/main'\n    uses: x/y/.github/workflows/z.yml@pr-qa-v1-rc1\n"

    def compare(self, **over):
        files = [{"filename": p, "status": "modified", "sha": b} for p, b in self.V3.items()]
        files.extend({"filename": p, "status": status, "sha": blob} for p, (status, blob) in c.GATE_D_PREPARED_FILES.items())
        files.append({"filename": c.GATE_D_HOSTING_PATH, "status": "modified", "sha": "4" * 40})
        return {"status": "ahead", "total_commits": 5, "files": files, **over}

    def delta(self, compare=None, merge=None, caller=None):
        merge = self.HEAD if merge is None else merge
        caller = merge + self.jobs() if caller is None else caller
        c.gate_d_caller_delta(compare or self.compare(), hosting_at_merge=merge, hosting_at_caller=caller, pending=bound())

    def test_exact_v3_callers_plus_bound_hosting_jobs_pass(self):
        self.delta()

    def test_v2_callers_cannot_activate_v3_assurance(self):
        old = {
            ".github/workflows/fieldzilla-production-accepted.yml": "b376102cfb98f2fcb43c4fcb293e2581f5f74432",
            ".github/workflows/fieldzilla-production-recover-accepted.yml": "3be1b162494d39cc3d5024e4005f1c6aa04e5786",
        }
        compare = self.compare()
        for row in compare["files"]:
            if row["filename"] in old:
                row["sha"] = old[row["filename"]]
        with self.assertRaisesRegex(ValueError, "Gate D caller delta differs"):
            self.delta(compare)
        with self.assertRaisesRegex(ValueError, "fieldzilla-exec-v3"):
            c.gate_d_caller_rule({**self.V3, **old, **{p: b for p, (_s, b) in c.GATE_D_PREPARED_FILES.items()}})

    def test_wrong_callers_are_refused(self):  # C4
        for mutate in (lambda f: f.pop(0), lambda f: f[0].update(sha=c.GATE_D_CALLER_REPIN[f[0]["filename"]][0]), lambda f: f[1].update(status="added"),
                       lambda f: f.append({"filename": "apps/api/app/main.py", "status": "modified", "sha": "1" * 40}), lambda f: f.pop(), lambda f: f.append(dict(f[0]))):
            compare = self.compare()
            mutate(compare["files"])
            with self.assertRaises(ValueError):
                self.delta(compare)
        for bad in ({"status": "identical"}, {"status": "diverged"}):
            with self.assertRaises(ValueError):
                self.delta(self.compare(**bad))

    def test_prepared_r2_and_publication_files_are_exact(self):
        for path, (status, _blob) in c.GATE_D_PREPARED_FILES.items():
            for change in ({"sha": "0" * 40}, {"status": "modified" if status == "added" else "added"}):
                compare = self.compare()
                next(row for row in compare["files"] if row["filename"] == path).update(change)
                with self.assertRaises(ValueError):
                    self.delta(compare)

    def test_v1_callers_build_and_v3_callers_gate_d_do_not_conflict(self):  # C4
        gh_v1 = dict(c.CALLER_BLOBS)
        with self.assertRaises(ValueError):
            c.gate_d_caller_rule(gh_v1)                                  # Gate D main must hold the v3 callers ...
        c.gate_d_caller_rule({**self.V3, **{p: blob for p, (_status, blob) in c.GATE_D_PREPARED_FILES.items()}})
        rehearsed = {**c.CALLER_BLOBS, ".github/workflows/other.yml": "f" * 40}
        c.tree_delta({"apps": c.APPS_TREE, "scripts": c.SCRIPTS_TREE, ".github": "1"}, {"apps": c.APPS_TREE, "scripts": c.SCRIPTS_TREE, ".github": "2"}, rehearsed, {**rehearsed, **c.REHEARSAL_FILE_BLOBS})
        with self.assertRaises(ValueError):                              # ... while the release TREE keeps the certified v1 bytes
            c.tree_delta({"apps": c.APPS_TREE, "scripts": c.SCRIPTS_TREE, ".github": "1"}, {"apps": c.APPS_TREE, "scripts": c.SCRIPTS_TREE, ".github": "2"}, rehearsed,
                         {**rehearsed, **c.REHEARSAL_FILE_BLOBS, **self.V3})

    def test_hosting_has_no_circular_blob_pin_and_is_content_checked(self):  # C7
        self.assertFalse(hasattr(c, "GATE_D_HOSTING_BLOB"))
        with self.assertRaises(ValueError):
            self.delta(merge=self.HEAD, caller=self.HEAD)                              # no build job for the release head
        with self.assertRaises(ValueError):
            self.delta(caller=self.HEAD + self.jobs(builder_tag="pr-qa-v1-rc1"))        # build job uses a central tag other than the bound builder
        with self.assertRaises(ValueError):
            self.delta(caller=(self.HEAD + self.jobs()).replace("central-sha: " + "c" * 40, "central-sha: " + "e" * 40))
        with self.assertRaises(ValueError):
            self.delta(caller=(self.HEAD + self.jobs()).replace("candidate-merge-sha: " + c.IDENTITY["merge"], "candidate-merge-sha: " + "e" * 40))
        with self.assertRaises(ValueError):
            self.delta(caller=(self.HEAD + self.jobs()).replace("mode: build", "mode: publish"))
        with self.assertRaises(ValueError):
            self.delta(merge="", caller="")
        with self.assertRaises(ValueError):                                               # an existing job edited at the same time
            self.delta(caller=(self.HEAD + self.jobs()).replace("uses: x/y/.github/workflows/z.yml@pr-qa-v1-rc1", "uses: x/y/.github/workflows/z.yml@pr-qa-v1-rc2"))
        with self.assertRaises(ValueError):                                               # two build jobs for the same head
            self.delta(caller=self.HEAD + self.jobs() + self.jobs().replace("build-csv", "build-csv-2"))


class PinTests(unittest.TestCase):
    def test_rehearsal_support_pins_agree_with_the_release_tree_pins(self):  # C5 (run_r2.py pin was stale at 49a818a5)
        for path, blob in compatible_expansion.REHEARSAL_SUPPORT_FILES.items():
            self.assertEqual(c.REHEARSAL_FILE_BLOBS[path], blob, path)
        for path, blob in compatible_expansion.REHEARSAL_WORKFLOWS.items():
            self.assertEqual(c.REHEARSAL_FILE_BLOBS[path], blob, path)
        self.assertEqual(compatible_expansion.REHEARSAL_SUPPORT_FILES[".github/rehearsal/run_r2.py"], "bce37f8e193d6a60f6e2d36152dc3417a82a0b75")

    def test_wrapper_pins(self):  # C5: central computes the hash; only the R2 tier measures the fixed production wrapper
        import migration_command

        self.assertEqual(migration_command.WRAPPER_SHA256, "287e0f23fa518f22d4f436d222446fc4dcc88ba3bc55a35f899ee6865af8806e")
        self.assertNotEqual(migration_command.WRAPPER_SHA256, migration_command.LEGACY_WRAPPER_SHA256)

    def test_changed_files_and_rehearsal_files_are_disjoint_and_pinned(self):
        self.assertEqual(len(c.CHANGED_BLOBS), 35)
        self.assertEqual(len(c.REHEARSAL_FILE_BLOBS), 13)
        self.assertFalse(set(c.CHANGED_BLOBS) & set(c.REHEARSAL_FILE_BLOBS))
        self.assertEqual(c.CHANGED_BLOBS[c.MIGRATION_PATH], c.MIGRATION_BLOB)


if __name__ == "__main__":
    unittest.main()
